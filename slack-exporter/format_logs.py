"""Format Slack logs into a readable Markdown timeline."""

from __future__ import annotations

import json
import logging
import os
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field
from slack_sdk import WebClient

LOGGER = logging.getLogger(__name__)

class SlackFormatSettings(BaseModel):
    """Environment-backed settings for Slack log formatting.

    Attributes:
        slack_bot_token (str): Bot token used to fetch user names.
        channel_ids (str): Comma-separated channel IDs to resolve output paths.
        output_root (str): Root folder for formatted outputs.
        channel_label (str | None): Label to display in the header.
    """

    model_config = ConfigDict(populate_by_name=True)

    slack_bot_token: str = Field(..., alias="SLACK_BOT_TOKEN", min_length=1)
    channel_ids: str = Field(..., alias="SLACK_CHANNEL_ID", min_length=1)
    output_root: str = Field(default="output", alias="SLACK_OUTPUT_ROOT")
    channel_label: str | None = Field(default=None, alias="SLACK_CHANNEL_LABEL")


class SlackReaction(BaseModel):
    """Slack reaction payload.

    Attributes:
        name (str): Reaction emoji name.
        count (int): Reaction count.
    """

    name: str
    count: int


class SlackFile(BaseModel):
    """Slack file payload.

    Attributes:
        name (str | None): File name.
        url_private (str | None): Private URL for the file.
    """

    name: str | None = None
    url_private: str | None = None


class SlackMessage(BaseModel):
    """Slack message payload (subset).

    Attributes:
        ts (str): Message timestamp.
        text (str): Message text.
        user (str | None): User ID.
        username (str | None): Display name for bot messages.
        bot_id (str | None): Bot ID for bot messages.
        thread_ts (str | None): Thread root timestamp.
        reactions (list[SlackReaction]): Reactions for the message.
        files (list[SlackFile]): Files attached to the message.
    """

    model_config = ConfigDict(extra="allow")

    ts: str
    text: str = ""
    user: str | None = None
    username: str | None = None
    bot_id: str | None = None
    thread_ts: str | None = None
    reactions: list[SlackReaction] = Field(default_factory=list)
    files: list[SlackFile] = Field(default_factory=list)


@dataclass
class RenderedMessage:
    """A message pre-rendered for Markdown output.

    Attributes:
        ts (str): Original timestamp string.
        timestamp (datetime): Parsed timestamp.
        sender (str): Sender label.
        body (str): Rendered message body.
        is_thread_root (bool): Whether message is a thread root.
        thread_ts (str | None): Thread root timestamp.
    """

    ts: str
    timestamp: datetime
    sender: str
    body: str
    is_thread_root: bool
    thread_ts: str | None


def load_settings() -> SlackFormatSettings:
    """Load formatting settings from .env and environment variables.

    Returns:
        settings (SlackFormatSettings): Validated settings for formatting.
    """

    load_dotenv()
    raw_settings = {
        "SLACK_BOT_TOKEN": os.getenv("SLACK_BOT_TOKEN"),
        "SLACK_CHANNEL_ID": os.getenv("SLACK_CHANNEL_ID"),
        "SLACK_OUTPUT_ROOT": os.getenv("SLACK_OUTPUT_ROOT", "output"),
        "SLACK_CHANNEL_LABEL": os.getenv("SLACK_CHANNEL_LABEL"),
    }
    return SlackFormatSettings.model_validate(raw_settings)


def parse_messages(raw_messages: Iterable[dict[str, Any]]) -> list[SlackMessage]:
    """Parse raw Slack messages into typed models.

    Args:
        raw_messages (Iterable[dict[str, Any]]): Raw message payloads.
    Returns:
        messages (list[SlackMessage]): Parsed Slack messages.
    """

    parsed_messages: list[SlackMessage] = []
    for message in raw_messages:
        parsed_messages.append(SlackMessage.model_validate(message))
    return parsed_messages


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


def collect_user_ids(messages: Iterable[SlackMessage]) -> set[str]:
    """Collect user IDs from message payloads and mentions.

    Args:
        messages (Iterable[SlackMessage]): Parsed Slack messages.
    Returns:
        user_ids (set[str]): User IDs found in messages.
    """

    user_ids: set[str] = set()
    mention_pattern = re.compile(r"<@([A-Z0-9]+)(?:\|[^>]+)?>")
    for message in messages:
        if message.user:
            user_ids.add(message.user)
        for match in mention_pattern.finditer(message.text):
            user_ids.add(match.group(1))
    return user_ids


def resolve_sender(message: SlackMessage, user_map: dict[str, str]) -> str:
    """Resolve a human-friendly sender label.

    Args:
        message (SlackMessage): Slack message payload.
        user_map (dict[str, str]): Map from user ID to display name.
    Returns:
        sender (str): Sender label for rendering.
    """

    if message.username:
        return message.username
    if message.user and message.user in user_map:
        return user_map[message.user]
    profile = message.model_extra.get("user_profile") if message.model_extra else None
    if isinstance(profile, dict):
        display_name = profile.get("display_name") or profile.get("real_name")
        if display_name:
            return display_name
    if message.user:
        return message.user
    if message.bot_id:
        return f"bot:{message.bot_id}"
    return "unknown"


def render_extras(message: SlackMessage) -> str:
    """Render reactions and file indicators as a short suffix.

    Args:
        message (SlackMessage): Slack message payload.
    Returns:
        extras (str): Rendered suffix string.
    """

    reaction_chunks: list[str] = []
    for reaction in message.reactions:
        reaction_chunks.append(f":{reaction.name} x{reaction.count}")

    file_chunks: list[str] = []
    for file_item in message.files:
        if file_item.name:
            file_chunks.append(file_item.name)

    parts: list[str] = []
    if reaction_chunks:
        parts.append(" ".join(reaction_chunks))
    if file_chunks:
        parts.append(f"files: {', '.join(file_chunks)}")

    if not parts:
        return ""
    return f" ({' / '.join(parts)})"


def render_message(message: SlackMessage, user_map: dict[str, str]) -> RenderedMessage:
    """Convert a Slack message to a render-ready structure.

    Args:
        message (SlackMessage): Slack message payload.
        user_map (dict[str, str]): Map from user ID to display name.
    Returns:
        rendered (RenderedMessage): Rendered message structure.
    """

    timestamp = datetime.fromtimestamp(float(message.ts))
    sender = resolve_sender(message, user_map)
    extras = render_extras(message)
    resolved_text = replace_mentions(message.text.strip(), user_map)
    body = f"{escape_markdown(resolved_text)}{extras}".strip()
    is_thread_root = message.thread_ts == message.ts
    return RenderedMessage(
        ts=message.ts,
        timestamp=timestamp,
        sender=sender,
        body=body or "(本文なし)",
        is_thread_root=is_thread_root,
        thread_ts=message.thread_ts,
    )


def escape_markdown(text: str) -> str:
    """Escape Markdown-sensitive characters to keep output readable.

    Args:
        text (str): Raw message text.
    Returns:
        escaped (str): Markdown-escaped text.
    """

    escaped_text = text
    for symbol in ("\\", "`", "*", "_", "{", "}", "[", "]", "(", ")", "#", "+", "-", ".", "!", "|", ">"):
        escaped_text = escaped_text.replace(symbol, f"\\{symbol}")
    escaped_text = escaped_text.replace("\n", "<br>")
    return escaped_text


def replace_mentions(text: str, user_map: dict[str, str]) -> str:
    """Replace Slack user mentions with display names.

    Args:
        text (str): Raw message text.
        user_map (dict[str, str]): Map from user ID to display name.
    Returns:
        replaced (str): Message text with user IDs replaced.
    """

    def replace_match(match: re.Match[str]) -> str:
        user_id = match.group(1)
        label = user_map.get(user_id, user_id)
        return f"@{label}"

    pattern = re.compile(r"<@([A-Z0-9]+)(?:\|[^>]+)?>")
    return pattern.sub(replace_match, text)


def group_by_day(rendered_messages: list[RenderedMessage]) -> dict[str, list[RenderedMessage]]:
    """Group rendered messages by day.

    Args:
        rendered_messages (list[RenderedMessage]): Rendered messages.
    Returns:
        grouped (dict[str, list[RenderedMessage]]): Messages grouped by date key.
    """

    grouped: dict[str, list[RenderedMessage]] = defaultdict(list)
    for message in sorted(rendered_messages, key=lambda item: item.timestamp):
        grouped[message.timestamp.strftime("%Y-%m-%d")].append(message)
    return grouped


def split_threads(
    messages: list[RenderedMessage],
) -> tuple[list[RenderedMessage], dict[str, list[RenderedMessage]]]:
    """Split messages into main timeline and thread replies.

    Args:
        messages (list[RenderedMessage]): Rendered messages for a day.
    Returns:
        timeline (list[RenderedMessage]): Messages for the main timeline.
        threads (dict[str, list[RenderedMessage]]): Replies keyed by thread root timestamp.
    """

    timeline: list[RenderedMessage] = []
    threads: dict[str, list[RenderedMessage]] = defaultdict(list)

    for message in messages:
        if message.thread_ts and message.thread_ts != message.ts:
            threads[message.thread_ts].append(message)
        else:
            timeline.append(message)

    return timeline, threads


def format_markdown(
    messages: list[RenderedMessage], channel_label: str | None
) -> str:
    """Format rendered messages as Markdown.

    Args:
        messages (list[RenderedMessage]): Rendered messages.
        channel_label (str | None): Optional channel label.
    Returns:
        markdown (str): Formatted Markdown string.
    """

    grouped = group_by_day(messages)
    header_label = channel_label or "Slackログ"
    markdown_lines: list[str] = [f"# Slackログ（{header_label}）"]

    if messages:
        start_date = min(messages, key=lambda item: item.timestamp).timestamp.date()
        end_date = max(messages, key=lambda item: item.timestamp).timestamp.date()
        markdown_lines.append(f"期間: {start_date}〜{end_date}")
    else:
        markdown_lines.append("期間: -")

    for day, day_messages in grouped.items():
        markdown_lines.append("")
        markdown_lines.append(f"## {day}")
        timeline, threads = split_threads(day_messages)

        for message in timeline:
            time_label = message.timestamp.strftime("%H:%M")
            markdown_lines.append(f"[{time_label}] {message.sender}: {message.body}")

            if message.is_thread_root and message.ts in threads:
                markdown_lines.append("")
                markdown_lines.append(
                    f"### スレッド: {time_label} {message.sender}"
                )
                for reply in sorted(threads[message.ts], key=lambda item: item.timestamp):
                    reply_time = reply.timestamp.strftime("%H:%M")
                    markdown_lines.append(
                        f"[{reply_time}] {reply.sender}: {reply.body}"
                    )

    markdown_lines.append("")
    return "\n".join(markdown_lines)


def load_raw_messages(input_path: str) -> list[dict[str, Any]]:
    """Load raw Slack messages from JSON file.

    Args:
        input_path (str): Input JSON path.
    Returns:
        raw_messages (list[dict[str, Any]]): Raw message dicts.
    """

    with open(input_path, "r", encoding="utf-8") as file_handle:
        return json.load(file_handle)


def write_markdown(output_path: str, markdown: str) -> None:
    """Write Markdown output to disk.

    Args:
        output_path (str): Output Markdown path.
        markdown (str): Markdown contents.
    """

    with open(output_path, "w", encoding="utf-8") as file_handle:
        file_handle.write(markdown)


def build_format_paths(channel_dir_name: str, output_root: str) -> dict[str, str]:
    """Build input/output paths based on channel ID.

    Args:
        channel_dir_name (str): Output directory name.
        output_root (str): Root folder for exported files.
    Returns:
        paths (dict[str, str]): Input and output file paths.
    """

    channel_dir = os.path.join(output_root, channel_dir_name)
    raw_dir = os.path.join(channel_dir, "raw")
    return {
        "channel_dir": channel_dir,
        "raw_dir": raw_dir,
        "input_path": os.path.join(raw_dir, "slack_logs.json"),
        "output_path": os.path.join(channel_dir, "slack_logs.md"),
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


def fetch_user_map(slack_bot_token: str) -> dict[str, str]:
    """Fetch user ID to display name mappings from Slack.

    Args:
        slack_bot_token (str): Bot token used for Slack API calls.
    Returns:
        user_map (dict[str, str]): Map from user ID to display name.
    """

    client = WebClient(token=slack_bot_token)
    user_map: dict[str, str] = {}
    cursor: str | None = None

    while True:
        LOGGER.info("Slack API request: users.list cursor=%s", cursor or "-")
        response = client.users_list(cursor=cursor, limit=200)
        for member in response["members"]:
            profile = member.get("profile", {})
            display_name = (
                profile.get("display_name_normalized")
                or profile.get("real_name_normalized")
                or profile.get("display_name")
                or profile.get("real_name")
            )
            user_map[member["id"]] = display_name or member.get("name", member["id"])

        cursor = response.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break

    return user_map


def fill_missing_users(
    slack_bot_token: str, user_map: dict[str, str], user_ids: Iterable[str]
) -> dict[str, str]:
    """Fill missing users by querying Slack for specific IDs.

    Args:
        slack_bot_token (str): Bot token used for Slack API calls.
        user_map (dict[str, str]): Existing user ID to name mapping.
        user_ids (Iterable[str]): User IDs discovered in logs.
    Returns:
        user_map (dict[str, str]): Updated mapping with resolved users.
    """

    client = WebClient(token=slack_bot_token)
    for user_id in user_ids:
        if user_id in user_map:
            continue
        if not user_id.startswith(("U", "W")):
            continue
        LOGGER.info("Slack API request: users.info user=%s", user_id)
        response = client.users_info(user=user_id)
        member = response.get("user", {})
        profile = member.get("profile", {})
        display_name = (
            profile.get("display_name_normalized")
            or profile.get("real_name_normalized")
            or profile.get("display_name")
            or profile.get("real_name")
        )
        user_map[user_id] = display_name or member.get("name", user_id)
    return user_map


def main() -> None:
    """Run the formatting pipeline."""

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    settings = load_settings()
    user_map = fetch_user_map(settings.slack_bot_token)
    channel_ids = parse_channel_ids(settings.channel_ids)
    LOGGER.info("Format start: channels=%s", ",".join(channel_ids))
    channel_names = fetch_channel_names(settings.slack_bot_token, channel_ids)
    all_messages: list[SlackMessage] = []
    for channel_id in channel_ids:
        channel_name = sanitize_channel_name(channel_names.get(channel_id, channel_id))
        channel_dir_name = resolve_channel_dir_name(
            settings.output_root, channel_id, channel_name
        )
        paths = build_format_paths(channel_dir_name, settings.output_root)
        os.makedirs(paths["raw_dir"], exist_ok=True)
        LOGGER.info(
            "Channel load: id=%s name=%s input=%s",
            channel_id,
            channel_name,
            paths["input_path"],
        )
        raw_messages = load_raw_messages(paths["input_path"])
        all_messages.extend(parse_messages(raw_messages))

    user_ids = collect_user_ids(all_messages)
    user_map = fill_missing_users(settings.slack_bot_token, user_map, user_ids)

    for channel_id in channel_ids:
        channel_name = sanitize_channel_name(channel_names.get(channel_id, channel_id))
        channel_dir_name = resolve_channel_dir_name(
            settings.output_root, channel_id, channel_name
        )
        paths = build_format_paths(channel_dir_name, settings.output_root)
        raw_messages = load_raw_messages(paths["input_path"])
        parsed_messages = parse_messages(raw_messages)
        rendered_messages = [
            render_message(message, user_map) for message in parsed_messages
        ]
        label = settings.channel_label or channel_name
        markdown = format_markdown(rendered_messages, label)
        write_markdown(paths["output_path"], markdown)
        LOGGER.info(
            "Channel formatted: id=%s output=%s messages=%s",
            channel_id,
            paths["output_path"],
            len(rendered_messages),
        )
    LOGGER.info("Format done")


if __name__ == "__main__":
    main()
