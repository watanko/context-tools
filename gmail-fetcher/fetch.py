"""Gmail fetcher - Fetch emails and save to local directory."""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import random
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from pydantic import BaseModel, ConfigDict, Field

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]

# Default rate limiting settings
DEFAULT_REQUEST_DELAY = 0.05  # 50ms between requests
DEFAULT_BATCH_SIZE = 50  # Pause after this many requests
DEFAULT_BATCH_PAUSE = 2.0  # Seconds to pause between batches

# Retry settings
MAX_RETRIES = 5
INITIAL_BACKOFF = 1.0
MAX_BACKOFF = 60.0

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


class GmailFetcherSettings(BaseModel):
    """Environment-backed settings for Gmail fetcher."""

    model_config = ConfigDict(populate_by_name=True)

    output_root: str = Field(
        default="/Users/watanabe/contexts/1_ports/12_gmail",
        alias="GMAIL_OUTPUT_ROOT",
    )
    request_delay: float = Field(
        default=DEFAULT_REQUEST_DELAY,
        alias="GMAIL_REQUEST_DELAY",
        gt=0.0,
    )
    batch_size: int = Field(
        default=DEFAULT_BATCH_SIZE,
        alias="GMAIL_BATCH_SIZE",
        ge=1,
    )
    batch_pause: float = Field(
        default=DEFAULT_BATCH_PAUSE,
        alias="GMAIL_BATCH_PAUSE",
        ge=0.0,
    )
    credentials_path: str = Field(
        default="credentials.json",
        alias="GMAIL_CREDENTIALS_PATH",
    )
    token_path: str = Field(
        default="token.json",
        alias="GMAIL_TOKEN_PATH",
    )
    oldest_days: int = Field(
        default=365,
        alias="GMAIL_OLDEST_DAYS",
        ge=1,
    )


class GmailFetcherState(BaseModel):
    """State for incremental Gmail fetching.

    Attributes:
        latest_ts (str | None): Latest message internalDate recorded.
    """

    latest_ts: str | None = None


def load_state(state_path: Path) -> GmailFetcherState:
    """Load incremental fetch state from disk."""
    if not state_path.exists():
        return GmailFetcherState(latest_ts=None)

    with open(state_path, "r", encoding="utf-8") as f:
        raw_state = json.load(f)
    return GmailFetcherState.model_validate(raw_state)


def save_state(state_path: Path, state: GmailFetcherState) -> None:
    """Persist incremental fetch state to disk."""
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(state.model_dump(), f, ensure_ascii=False, indent=2)


def compute_oldest_timestamp(state: GmailFetcherState, oldest_days: int) -> int | None:
    """Compute the oldest timestamp for Gmail query.

    Args:
        state (GmailFetcherState): Fetch state with latest timestamp.
        oldest_days (int): Fallback lookback window.
    Returns:
        oldest (int | None): Oldest timestamp in milliseconds, or None.
    """
    if state.latest_ts:
        return int(state.latest_ts)
    return int((datetime.now() - timedelta(days=oldest_days)).timestamp() * 1000)


def load_settings() -> GmailFetcherSettings:
    """Load settings from .env and environment variables."""
    load_dotenv()
    script_dir = str(Path(__file__).parent)
    raw_settings = {
        "GMAIL_OUTPUT_ROOT": os.getenv(
            "GMAIL_OUTPUT_ROOT", "/Users/watanabe/contexts/1_ports/12_gmail"
        ),
        "GMAIL_REQUEST_DELAY": os.getenv(
            "GMAIL_REQUEST_DELAY", str(DEFAULT_REQUEST_DELAY)
        ),
        "GMAIL_BATCH_SIZE": os.getenv("GMAIL_BATCH_SIZE", str(DEFAULT_BATCH_SIZE)),
        "GMAIL_BATCH_PAUSE": os.getenv("GMAIL_BATCH_PAUSE", str(DEFAULT_BATCH_PAUSE)),
        "GMAIL_CREDENTIALS_PATH": os.getenv(
            "GMAIL_CREDENTIALS_PATH", os.path.join(script_dir, "credentials.json")
        ),
        "GMAIL_TOKEN_PATH": os.getenv(
            "GMAIL_TOKEN_PATH", os.path.join(script_dir, "token.json")
        ),
        "GMAIL_OLDEST_DAYS": os.getenv("GMAIL_OLDEST_DAYS", "365"),
    }
    return GmailFetcherSettings.model_validate(raw_settings)


class RateLimiter:
    """Rate limiter with batch processing support."""

    def __init__(
        self,
        request_delay: float = DEFAULT_REQUEST_DELAY,
        batch_size: int = DEFAULT_BATCH_SIZE,
        batch_pause: float = DEFAULT_BATCH_PAUSE,
    ):
        self.request_delay = request_delay
        self.batch_size = batch_size
        self.batch_pause = batch_pause
        self.request_count = 0
        self.last_request_time = 0.0

    def wait(self) -> None:
        """Wait before making next request."""
        elapsed = time.time() - self.last_request_time
        if elapsed < self.request_delay:
            time.sleep(self.request_delay - elapsed)

        self.request_count += 1
        self.last_request_time = time.time()

        if self.request_count % self.batch_size == 0:
            logger.debug(f"Batch pause after {self.request_count} requests...")
            time.sleep(self.batch_pause)


def retry_with_backoff(func, *args, **kwargs):
    """Execute function with exponential backoff retry."""
    backoff = INITIAL_BACKOFF

    for attempt in range(MAX_RETRIES):
        try:
            return func(*args, **kwargs)
        except HttpError as e:
            if e.resp.status == 429:
                sleep_time = backoff + random.uniform(0, 1)
                logger.warning(
                    f"Rate limit exceeded. Retrying in {sleep_time:.1f}s "
                    f"(attempt {attempt + 1}/{MAX_RETRIES})"
                )
                time.sleep(sleep_time)
                backoff = min(backoff * 2, MAX_BACKOFF)
            elif e.resp.status in (500, 502, 503, 504):
                sleep_time = backoff + random.uniform(0, 1)
                logger.warning(
                    f"Server error {e.resp.status}. Retrying in {sleep_time:.1f}s "
                    f"(attempt {attempt + 1}/{MAX_RETRIES})"
                )
                time.sleep(sleep_time)
                backoff = min(backoff * 2, MAX_BACKOFF)
            else:
                raise
        except Exception:
            raise

    raise Exception(f"Max retries ({MAX_RETRIES}) exceeded")


def get_credentials(credentials_path: Path, token_path: Path) -> Credentials:
    """Get or refresh credentials."""
    creds = None

    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            logger.info("Refreshing expired credentials...")
            creds.refresh(Request())
        else:
            if not credentials_path.exists():
                logger.error(f"credentials.json not found: {credentials_path}")
                logger.error("Please download it from Google Cloud Console:")
                logger.error("  1. Go to https://console.cloud.google.com/")
                logger.error("  2. Create a project or select existing one")
                logger.error("  3. Enable Gmail API")
                logger.error("  4. Create OAuth 2.0 Client ID (Desktop app)")
                logger.error("  5. Download credentials.json")
                raise FileNotFoundError(f"credentials.json not found: {credentials_path}")

            logger.info("Starting OAuth flow...")
            flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), SCOPES)
            creds = flow.run_local_server(port=8080)

        token_path.write_text(creds.to_json())
        logger.info(f"Credentials saved to {token_path}")

    return creds


def fetch_messages(service, query: str, max_results: int, rate_limiter: RateLimiter) -> list[dict]:
    """Fetch message list matching query."""
    messages = []
    page_token = None

    while len(messages) < max_results:
        rate_limiter.wait()

        def do_list():
            return service.users().messages().list(
                userId="me",
                q=query,
                maxResults=min(100, max_results - len(messages)),
                pageToken=page_token,
            ).execute()

        result = retry_with_backoff(do_list)

        if "messages" in result:
            messages.extend(result["messages"])
            logger.debug(f"Fetched {len(messages)} message IDs so far...")

        page_token = result.get("nextPageToken")
        if not page_token:
            break

    return messages[:max_results]


def get_message_detail(service, msg_id: str, rate_limiter: RateLimiter) -> dict:
    """Get full message detail."""
    rate_limiter.wait()

    def do_get():
        return service.users().messages().get(
            userId="me",
            id=msg_id,
            format="full",
        ).execute()

    return retry_with_backoff(do_get)


def extract_message_info(msg: dict) -> dict:
    """Extract useful information from message."""
    headers = {h["name"]: h["value"] for h in msg["payload"]["headers"]}

    info = {
        "id": msg["id"],
        "threadId": msg["threadId"],
        "labelIds": msg.get("labelIds", []),
        "snippet": msg.get("snippet", ""),
        "internalDate": msg.get("internalDate"),
        "from": headers.get("From", ""),
        "to": headers.get("To", ""),
        "subject": headers.get("Subject", ""),
        "date": headers.get("Date", ""),
    }

    body = ""
    payload = msg["payload"]

    if "body" in payload and payload["body"].get("data"):
        body = base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", errors="replace")
    elif "parts" in payload:
        for part in payload["parts"]:
            if part["mimeType"] == "text/plain" and part["body"].get("data"):
                body = base64.urlsafe_b64decode(part["body"]["data"]).decode("utf-8", errors="replace")
                break

    info["body"] = body
    return info


def save_message(msg_info: dict, output_dir: Path) -> Path:
    """Save message to file."""
    date_str = ""
    if msg_info["internalDate"]:
        dt = datetime.fromtimestamp(int(msg_info["internalDate"]) / 1000)
        date_str = dt.strftime("%Y%m%d_%H%M%S")

    subject = msg_info["subject"][:50].replace("/", "_").replace("\\", "_").replace(":", "_")
    filename = f"{date_str}_{msg_info['id']}_{subject}.json"

    output_path = output_dir / filename
    output_path.write_text(json.dumps(msg_info, ensure_ascii=False, indent=2), encoding="utf-8")

    return output_path


def build_paths(output_root: str) -> dict[str, Path]:
    """Build output paths.

    Args:
        output_root (str): Root folder for exported files.
    Returns:
        paths (dict[str, Path]): File paths for export artifacts.
    """
    root = Path(output_root)
    raw_dir = root / "raw"
    return {
        "root": root,
        "raw_dir": raw_dir,
        "state_path": root / "gmail_state.json",
    }


def compute_latest_ts(messages: list[dict]) -> str | None:
    """Compute the latest internalDate from fetched messages.

    Args:
        messages (list[dict]): Fetched message info dicts.
    Returns:
        latest_ts (str | None): Latest internalDate if available.
    """
    if not messages:
        return None
    valid_messages = [m for m in messages if m.get("internalDate")]
    if not valid_messages:
        return None
    return str(max(int(m["internalDate"]) for m in valid_messages))


def get_existing_message_ids(raw_dir: Path) -> set[str]:
    """Get set of already saved message IDs.

    Args:
        raw_dir (Path): Directory containing JSON files.
    Returns:
        ids (set[str]): Set of message IDs.
    """
    ids = set()
    if not raw_dir.exists():
        return ids

    for json_file in raw_dir.glob("*.json"):
        try:
            with open(json_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                if "id" in data:
                    ids.add(data["id"])
        except Exception:
            pass
    return ids


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch Gmail messages")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be fetched without saving",
    )
    args = parser.parse_args()

    settings = load_settings()
    paths = build_paths(settings.output_root)
    paths["raw_dir"].mkdir(parents=True, exist_ok=True)

    # Load state for incremental fetching
    state = load_state(paths["state_path"])
    if state.latest_ts:
        logger.info(f"Incremental mode: fetching since {datetime.fromtimestamp(int(state.latest_ts) / 1000)}")

    # Initialize rate limiter
    rate_limiter = RateLimiter(
        request_delay=settings.request_delay,
        batch_size=settings.batch_size,
        batch_pause=settings.batch_pause,
    )

    # Get credentials and build service
    creds = get_credentials(Path(settings.credentials_path), Path(settings.token_path))
    service = build("gmail", "v1", credentials=creds)

    # Build query based on state
    oldest_ts = compute_oldest_timestamp(state, settings.oldest_days)
    oldest_date = datetime.fromtimestamp(oldest_ts / 1000)
    query = f"after:{oldest_date.strftime('%Y/%m/%d')}"

    # Get existing message IDs to skip duplicates
    existing_ids = get_existing_message_ids(paths["raw_dir"])
    logger.info(f"Found {len(existing_ids)} existing messages")

    # Fetch all messages matching query
    logger.info(f"Fetching messages (query: '{query}')")
    messages = fetch_messages(service, query, 10000, rate_limiter)
    logger.info(f"Found {len(messages)} messages from API")

    # Filter out already existing messages
    new_messages = [m for m in messages if m["id"] not in existing_ids]
    logger.info(f"New messages to fetch: {len(new_messages)}")

    if args.dry_run:
        logger.info("[DRY RUN] Would fetch and save messages")
        for msg in new_messages[:10]:
            detail = get_message_detail(service, msg["id"], rate_limiter)
            info = extract_message_info(detail)
            logger.info(f"  {info['date']} - {info['subject'][:60]}")
        if len(new_messages) > 10:
            logger.info(f"  ... and {len(new_messages) - 10} more")
        return

    # Fetch and save each new message
    success = 0
    saved_infos: list[dict] = []
    for i, msg in enumerate(new_messages):
        try:
            detail = get_message_detail(service, msg["id"], rate_limiter)
            info = extract_message_info(detail)
            save_message(info, paths["raw_dir"])
            saved_infos.append(info)
            success += 1

            if (i + 1) % 10 == 0:
                logger.info(f"  Progress: {i + 1}/{len(new_messages)}")

        except Exception as e:
            logger.error(f"  Failed to fetch message {msg['id']}: {e}")

    # Update state with latest timestamp
    if saved_infos:
        new_latest_ts = compute_latest_ts(saved_infos)
        if new_latest_ts:
            if state.latest_ts:
                new_latest_ts = str(max(int(state.latest_ts), int(new_latest_ts)))
            save_state(paths["state_path"], GmailFetcherState(latest_ts=new_latest_ts))
            logger.info(f"State saved: latest_ts={datetime.fromtimestamp(int(new_latest_ts) / 1000)}")

    logger.info(f"Done. Saved {success}/{len(new_messages)} new messages to {paths['raw_dir']}")


if __name__ == "__main__":
    main()
