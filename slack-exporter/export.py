"""Export Slack channel messages to JSON using environment configuration."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timedelta
from typing import Any

import fcntl
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field
from slack_sdk import WebClient

LOGGER = logging.getLogger(__name__)


class SlackExportSettings(BaseModel):
    """Environment-backed settings for Slack export.

    Attributes:
        slack_bot_token (str): Bot token used to authenticate with Slack.
        channel_ids (str): Comma-separated channel IDs to fetch messages from.
        output_root (str): Root folder for exported files.
        oldest_days (int): Fallback lookback window when no state exists.
        sleep_seconds (float): Sleep between API calls to avoid rate limits.
    """

    model_config = ConfigDict(populate_by_name=True)

    slack_bot_token: str = Field(..., alias="SLACK_BOT_TOKEN", min_length=1)
    channel_ids: str = Field(..., alias="SLACK_CHANNEL_ID", min_length=1)
    output_root: str = Field(default="output", alias="SLACK_OUTPUT_ROOT")
    oldest_days: int = Field(default=365, alias="SLACK_OLDEST_DAYS", ge=1)
    sleep_seconds: float = Field(default=1.2, alias="SLACK_SLEEP_SECONDS", gt=0.0)


class SlackExportState(BaseModel):
    """State for incremental Slack exports.

    Attributes:
        latest_ts (str | None): Latest message timestamp recorded.
    """

    latest_ts: str | None = None


def load_settings() -> SlackExportSettings:
    """Load settings from .env and environment variables.

    Returns:
        settings (SlackExportSettings): Validated Slack export settings.
    """

    load_dotenv()
    raw_settings = {
        "SLACK_BOT_TOKEN": os.getenv("SLACK_BOT_TOKEN"),
        "SLACK_CHANNEL_ID": os.getenv("SLACK_CHANNEL_ID"),
        "SLACK_OUTPUT_ROOT": os.getenv("SLACK_OUTPUT_ROOT", "output"),
        "SLACK_OLDEST_DAYS": os.getenv("SLACK_OLDEST_DAYS", "365"),
        "SLACK_SLEEP_SECONDS": os.getenv("SLACK_SLEEP_SECONDS", "1.2"),
    }
    return SlackExportSettings.model_validate(raw_settings)


def load_state(state_path: str) -> SlackExportState:
    """Load incremental export state from disk.

    Args:
        state_path (str): Path to the state file.
    Returns:
        state (SlackExportState): Parsed export state.
    """

    if not os.path.exists(state_path):
        return SlackExportState(latest_ts=None)

    with open(state_path, "r", encoding="utf-8") as file_handle:
        raw_state = json.load(file_handle)
    return SlackExportState.model_validate(raw_state)


def save_state(state_path: str, state: SlackExportState) -> None:
    """Persist incremental export state to disk.

    Args:
        state_path (str): Path to the state file.
        state (SlackExportState): Export state to save.
    """

    with open(state_path, "w", encoding="utf-8") as file_handle:
        json.dump(state.model_dump(), file_handle, ensure_ascii=False, indent=2)


def compute_oldest_timestamp(state: SlackExportState, oldest_days: int) -> str:
    """Compute the oldest timestamp for Slack history calls.

    Args:
        state (SlackExportState): Export state with latest timestamp.
        oldest_days (int): Fallback lookback window.
    Returns:
        oldest (str): Oldest timestamp to pass to Slack API.
    """

    if state.latest_ts:
        return state.latest_ts
    return str((datetime.now() - timedelta(days=oldest_days)).timestamp())


def export_channel_messages(
    settings: SlackExportSettings,
    state: SlackExportState,
    channel_id: str,
    existing_messages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Fetch messages from the configured Slack channel.

    Args:
        settings (SlackExportSettings): Validated Slack export settings.
        state (SlackExportState): Current export state.
        channel_id (str): Slack channel ID.
        existing_messages (list[dict[str, Any]]): Previously stored messages.
    Returns:
        messages (list[dict[str, Any]]): Collected Slack messages.
    """

    client = WebClient(token=settings.slack_bot_token)
    oldest = compute_oldest_timestamp(state, settings.oldest_days)
    all_messages: list[dict[str, Any]] = []
    cursor: str | None = None

    while True:
        time.sleep(settings.sleep_seconds)
        LOGGER.info(
            "Slack API request: conversations.history channel=%s cursor=%s",
            channel_id,
            cursor or "-",
        )
        response = client.conversations_history(
            channel=channel_id,
            cursor=cursor,
            oldest=oldest,
            limit=100,
        )
        all_messages.extend(response["messages"])
        if not response.get("has_more"):
            break
        cursor = response["response_metadata"]["next_cursor"]

    combined_messages = existing_messages + all_messages
    thread_roots = collect_thread_roots_with_missing_replies(combined_messages)
    if thread_roots:
        LOGGER.info(
            "Thread roots missing replies: channel=%s count=%s",
            channel_id,
            len(thread_roots),
        )
        thread_messages = collect_thread_replies(
            client, channel_id, thread_roots, settings.sleep_seconds
        )
        all_messages.extend(thread_messages)

    return all_messages


def collect_thread_roots_with_missing_replies(
    messages: list[dict[str, Any]]
) -> list[str]:
    """Collect thread root timestamps that are missing replies.

    Args:
        messages (list[dict[str, Any]]): Slack messages to inspect.
    Returns:
        thread_roots (list[str]): Thread root timestamps with missing replies.
    """

    expected_counts: dict[str, int] = {}
    actual_counts: dict[str, int] = {}
    seen_ts: set[str] = set()
    for message in messages:
        ts_value = message.get("ts")
        if ts_value is None:
            raise ValueError("Slack message missing ts while checking threads.")
        ts = str(ts_value)
        if ts in seen_ts:
            continue
        seen_ts.add(ts)
        reply_count = message.get("reply_count", 0)
        if reply_count:
            expected_counts[ts] = int(reply_count)
        thread_ts = message.get("thread_ts")
        if thread_ts is not None and str(thread_ts) != ts:
            root_ts = str(thread_ts)
            actual_counts[root_ts] = actual_counts.get(root_ts, 0) + 1

    thread_roots: list[str] = []
    for root_ts, expected in expected_counts.items():
        if actual_counts.get(root_ts, 0) < expected:
            thread_roots.append(root_ts)
    return thread_roots


def collect_thread_replies(
    client: WebClient,
    channel_id: str,
    thread_roots: list[str],
    sleep_seconds: float,
) -> list[dict[str, Any]]:
    """Collect thread replies for the provided root timestamps.

    Args:
        client (WebClient): Slack API client.
        channel_id (str): Slack channel ID.
        thread_roots (list[str]): Thread root timestamps.
        sleep_seconds (float): Sleep between API calls.
    Returns:
        replies (list[dict[str, Any]]): Thread replies including roots.
    """

    replies: list[dict[str, Any]] = []
    for thread_ts in thread_roots:
        replies.extend(
            fetch_thread_replies(client, channel_id, thread_ts, sleep_seconds)
        )
    return replies


def fetch_thread_replies(
    client: WebClient,
    channel_id: str,
    thread_ts: str,
    sleep_seconds: float,
) -> list[dict[str, Any]]:
    """Fetch replies for a specific thread root.

    Args:
        client (WebClient): Slack API client.
        channel_id (str): Slack channel ID.
        thread_ts (str): Thread root timestamp.
        sleep_seconds (float): Sleep between API calls.
    Returns:
        messages (list[dict[str, Any]]): Replies including the root message.
    """

    messages: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        time.sleep(sleep_seconds)
        LOGGER.info(
            "Slack API request: conversations.replies channel=%s thread_ts=%s cursor=%s",
            channel_id,
            thread_ts,
            cursor or "-",
        )
        response = client.conversations_replies(
            channel=channel_id,
            ts=thread_ts,
            cursor=cursor,
            limit=100,
        )
        messages.extend(response["messages"])
        if not response.get("has_more"):
            break
        cursor = response["response_metadata"]["next_cursor"]
    return messages


def sanitize_channel_name(channel_name: str) -> str:
    """Sanitize channel name for filesystem-safe paths.

    Args:
        channel_name (str): Raw channel name.
    Returns:
        safe_name (str): Sanitized channel name.
    """

    safe_name = channel_name.strip()
    if not safe_name:
        return "unknown"
    safe_name = safe_name.replace(os.sep, "_")
    safe_name = re.sub(r"\s+", "_", safe_name)
    return safe_name


def fetch_channel_names(
    slack_bot_token: str, channel_ids: list[str]
) -> dict[str, str]:
    """Fetch channel names for the provided IDs.

    Args:
        slack_bot_token (str): Bot token used for Slack API calls.
        channel_ids (list[str]): Channel IDs to resolve.
    Returns:
        channel_names (dict[str, str]): Map from channel ID to name.
    """

    client = WebClient(token=slack_bot_token)
    channel_names: dict[str, str] = {}
    for channel_id in channel_ids:
        LOGGER.info("Slack API request: conversations.info channel=%s", channel_id)
        response = client.conversations_info(channel=channel_id)
        channel = response.get("channel", {})
        channel_names[channel_id] = channel.get("name", channel_id)
    return channel_names


def save_messages(messages: list[dict[str, Any]], export_path: str) -> None:
    """Persist messages to disk as formatted JSON.

    Args:
        messages (list[dict[str, Any]]): Slack messages to write.
        export_path (str): Output file path.
    """

    with open(export_path, "w", encoding="utf-8") as file_handle:
        json.dump(messages, file_handle, ensure_ascii=False, indent=4)


def load_existing_messages(export_path: str) -> list[dict[str, Any]]:
    """Load existing messages from disk.

    Args:
        export_path (str): Existing export JSON path.
    Returns:
        messages (list[dict[str, Any]]): Existing Slack messages.
    """

    if not os.path.exists(export_path):
        return []
    with open(export_path, "r", encoding="utf-8") as file_handle:
        return json.load(file_handle)


def merge_messages(
    existing_messages: list[dict[str, Any]],
    new_messages: list[dict[str, Any]],
    latest_ts: str | None,
) -> list[dict[str, Any]]:
    """Merge existing and new messages with deduplication.

    Args:
        existing_messages (list[dict[str, Any]]): Messages already stored.
        new_messages (list[dict[str, Any]]): Newly fetched messages.
        latest_ts (str | None): Latest timestamp from previous state.
    Returns:
        merged (list[dict[str, Any]]): Deduplicated message list.
    """

    message_map: dict[str, dict[str, Any]] = {}
    for message in existing_messages:
        ts_value = message.get("ts")
        if ts_value is None:
            raise ValueError("Slack message missing ts in existing messages.")
        ts = str(ts_value)
        message_map[ts] = message

    for message in new_messages:
        ts_value = message.get("ts")
        if ts_value is None:
            raise ValueError("Slack message missing ts in new messages.")
        ts = str(ts_value)
        if should_skip_message(latest_ts, ts, message):
            continue
        message_map[ts] = message

    merged = list(message_map.values())
    merged.sort(key=lambda item: float(item.get("ts", 0.0)))
    return merged


def should_skip_message(
    latest_ts: str | None,
    message_ts: str,
    message: dict[str, Any],
) -> bool:
    """Determine whether a message should be skipped during merging.

    Args:
        latest_ts (str | None): Latest timestamp from the previous state.
        message_ts (str): Timestamp of the message being merged.
        message (dict[str, Any]): Slack message payload.
    Returns:
        should_skip (bool): True if the message should be skipped.
    """

    if not latest_ts:
        return False
    latest_value = float(latest_ts)
    current_value = float(message_ts)
    if current_value > latest_value:
        return False
    thread_ts = message.get("thread_ts")
    if thread_ts is not None and str(thread_ts) != message_ts:
        return False
    return True


def compute_latest_ts(messages: list[dict[str, Any]]) -> str | None:
    """Compute the latest timestamp from collected messages.

    Args:
        messages (list[dict[str, Any]]): Slack messages.
    Returns:
        latest_ts (str | None): Latest timestamp if available.
    """

    if not messages:
        return None
    return str(max(messages, key=lambda item: float(item.get("ts", 0.0)))["ts"])


def acquire_lock(lock_path: str) -> Any:
    """Acquire an exclusive lock to prevent concurrent runs.

    Args:
        lock_path (str): Path to the lock file.
    Returns:
        handle (Any): File handle holding the lock.
    """

    lock_handle = open(lock_path, "a", encoding="utf-8")
    fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    lock_handle.seek(0)
    lock_handle.truncate()
    lock_handle.write(f"pid={os.getpid()}\n")
    lock_handle.flush()
    return lock_handle


def parse_channel_ids(channel_ids: str) -> list[str]:
    """Parse comma-separated channel IDs.

    Args:
        channel_ids (str): Comma-separated channel IDs.
    Returns:
        parsed (list[str]): Cleaned channel IDs.
    """

    parsed_ids: list[str] = []
    for raw_id in channel_ids.split(","):
        cleaned = raw_id.strip()
        if cleaned:
            parsed_ids.append(cleaned)
    if not parsed_ids:
        raise ValueError("SLACK_CHANNEL_ID must include at least one channel ID.")
    return parsed_ids


def build_export_paths(
    settings: SlackExportSettings, channel_dir_name: str
) -> dict[str, str]:
    """Build export paths based on channel ID.

    Args:
        settings (SlackExportSettings): Export settings.
        channel_dir_name (str): Output directory name.
    Returns:
        paths (dict[str, str]): File paths for export artifacts.
    """

    channel_dir = os.path.join(settings.output_root, channel_dir_name)
    raw_dir = os.path.join(channel_dir, "raw")
    return {
        "channel_dir": channel_dir,
        "raw_dir": raw_dir,
        "export_path": os.path.join(raw_dir, "slack_logs.json"),
        "state_path": os.path.join(channel_dir, "slack_state.json"),
        "lock_path": os.path.join(raw_dir, "slack_export.lock"),
    }


def resolve_channel_dir_name(
    output_root: str, channel_id: str, channel_name: str
) -> str:
    """Resolve the directory name for a channel, reusing existing folders.

    Args:
        output_root (str): Root folder for outputs.
        channel_id (str): Slack channel ID.
        channel_name (str): Sanitized channel name.
    Returns:
        dir_name (str): Directory name to use.
    """

    suffix = f"__{channel_id}"
    if os.path.isdir(output_root):
        for entry in os.listdir(output_root):
            if entry.endswith(suffix):
                return entry
    return f"{channel_name}{suffix}"


def main() -> None:
    """Run the export flow end-to-end."""

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    settings = load_settings()
    channel_ids = parse_channel_ids(settings.channel_ids)
    LOGGER.info("Export start: channels=%s", ",".join(channel_ids))
    channel_names = fetch_channel_names(settings.slack_bot_token, channel_ids)
    total_messages = 0
    for channel_id in channel_ids:
        channel_name = sanitize_channel_name(channel_names.get(channel_id, channel_id))
        channel_dir_name = resolve_channel_dir_name(
            settings.output_root, channel_id, channel_name
        )
        paths = build_export_paths(settings, channel_dir_name)
        os.makedirs(paths["raw_dir"], exist_ok=True)
        LOGGER.info(
            "Channel start: id=%s name=%s dir=%s",
            channel_id,
            channel_name,
            paths["channel_dir"],
        )
        lock_handle = acquire_lock(paths["lock_path"])
        state = load_state(paths["state_path"])
        existing_messages = load_existing_messages(paths["export_path"])
        new_messages = export_channel_messages(
            settings, state, channel_id, existing_messages
        )
        merged_messages = merge_messages(existing_messages, new_messages, state.latest_ts)
        latest_ts = compute_latest_ts(merged_messages)
        save_messages(merged_messages, paths["export_path"])
        save_state(paths["state_path"], SlackExportState(latest_ts=latest_ts))
        lock_handle.close()
        total_messages += len(merged_messages)
        LOGGER.info(
            "Channel done: id=%s saved=%s latest_ts=%s",
            channel_id,
            len(merged_messages),
            latest_ts,
        )
    LOGGER.info("Export done: total_saved=%s", total_messages)


if __name__ == "__main__":
    main()
