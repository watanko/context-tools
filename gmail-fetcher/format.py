"""Format Gmail JSON files into readable Markdown."""

from __future__ import annotations

import json
import logging
import os
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


class GmailFormatSettings(BaseModel):
    """Environment-backed settings for Gmail formatting.

    Attributes:
        output_root (str): Root folder for exported files.
    """

    model_config = ConfigDict(populate_by_name=True)

    output_root: str = Field(
        default="/Users/watanabe/contexts/1_ports/12_gmail",
        alias="GMAIL_OUTPUT_ROOT",
    )


def load_settings() -> GmailFormatSettings:
    """Load settings from .env and environment variables."""
    load_dotenv()
    raw_settings = {
        "GMAIL_OUTPUT_ROOT": os.getenv(
            "GMAIL_OUTPUT_ROOT", "/Users/watanabe/contexts/1_ports/12_gmail"
        ),
    }
    return GmailFormatSettings.model_validate(raw_settings)


@dataclass
class EmailMessage:
    """Parsed email message for formatting."""

    id: str
    thread_id: str
    timestamp: datetime
    sender: str
    to: str
    subject: str
    body: str
    labels: list[str]


def parse_sender(from_header: str) -> str:
    """Extract sender name or email from From header.

    Args:
        from_header (str): Raw From header value.
    Returns:
        sender (str): Parsed sender name or email.
    """
    if not from_header:
        return "unknown"

    match = re.match(r'^"?([^"<]+)"?\s*<([^>]+)>', from_header)
    if match:
        name = match.group(1).strip()
        if name:
            return name
        return match.group(2)

    match = re.match(r"^([^<]+)$", from_header.strip())
    if match:
        return match.group(1).strip()

    return from_header


def load_email(file_path: Path) -> EmailMessage | None:
    """Load email from JSON file.

    Args:
        file_path (Path): Path to JSON file.
    Returns:
        email (EmailMessage | None): Parsed email or None if failed.
    """
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        timestamp = datetime.now()
        if data.get("internalDate"):
            timestamp = datetime.fromtimestamp(int(data["internalDate"]) / 1000)

        return EmailMessage(
            id=data.get("id", ""),
            thread_id=data.get("threadId", ""),
            timestamp=timestamp,
            sender=parse_sender(data.get("from", "")),
            to=data.get("to", ""),
            subject=data.get("subject", "(no subject)"),
            body=data.get("body", ""),
            labels=data.get("labelIds", []),
        )
    except Exception as e:
        logger.warning(f"Failed to load {file_path}: {e}")
        return None


def escape_markdown(text: str) -> str:
    """Escape Markdown-sensitive characters.

    Args:
        text (str): Raw text.
    Returns:
        escaped (str): Markdown-escaped text.
    """
    escaped = text
    for symbol in ("\\", "`", "*", "_", "{", "}", "[", "]", "(", ")", "#", "+", "-", ".", "!", "|", ">"):
        escaped = escaped.replace(symbol, f"\\{symbol}")
    return escaped


def truncate_body(body: str, max_lines: int = 10) -> str:
    """Truncate body to max lines.

    Args:
        body (str): Full body text.
        max_lines (int): Maximum number of lines.
    Returns:
        truncated (str): Truncated body.
    """
    lines = body.split("\n")
    if len(lines) <= max_lines:
        return body
    return "\n".join(lines[:max_lines]) + f"\n... ({len(lines) - max_lines} lines omitted)"


def group_by_day(emails: list[EmailMessage]) -> dict[str, list[EmailMessage]]:
    """Group emails by day.

    Args:
        emails (list[EmailMessage]): Email messages.
    Returns:
        grouped (dict[str, list[EmailMessage]]): Emails grouped by date key.
    """
    grouped: dict[str, list[EmailMessage]] = defaultdict(list)
    for email in sorted(emails, key=lambda e: e.timestamp):
        grouped[email.timestamp.strftime("%Y-%m-%d")].append(email)
    return grouped


def format_markdown(emails: list[EmailMessage]) -> str:
    """Format emails as Markdown.

    Args:
        emails (list[EmailMessage]): Email messages.
    Returns:
        markdown (str): Formatted Markdown string.
    """
    if not emails:
        return "# Gmail\n\n(no messages)\n"

    grouped = group_by_day(emails)
    lines: list[str] = ["# Gmail"]

    start_date = min(emails, key=lambda e: e.timestamp).timestamp.date()
    end_date = max(emails, key=lambda e: e.timestamp).timestamp.date()
    lines.append(f"Period: {start_date} - {end_date}")
    lines.append(f"Total: {len(emails)} messages")

    for day, day_emails in grouped.items():
        lines.append("")
        lines.append(f"## {day}")

        for email in day_emails:
            time_label = email.timestamp.strftime("%H:%M")
            subject = escape_markdown(email.subject)
            sender = escape_markdown(email.sender)

            lines.append("")
            lines.append(f"### [{time_label}] {subject}")
            lines.append(f"From: {sender}")

            if email.body:
                truncated = truncate_body(email.body)
                lines.append("")
                lines.append("```")
                lines.append(truncated)
                lines.append("```")

    lines.append("")
    return "\n".join(lines)


def build_paths(output_root: str) -> dict[str, Path]:
    """Build input/output paths.

    Args:
        output_root (str): Root folder for exported files.
    Returns:
        paths (dict[str, Path]): Input and output file paths.
    """
    root = Path(output_root)
    return {
        "root": root,
        "raw_dir": root / "raw",
        "output_path": root / "gmail.md",
    }


def main() -> None:
    """Run the formatting pipeline."""
    import argparse

    parser = argparse.ArgumentParser(description="Format Gmail JSON to Markdown")
    parser.add_argument(
        "-o", "--output",
        type=str,
        default=None,
        help="Output directory (overrides GMAIL_OUTPUT_ROOT)",
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Enable debug logging",
    )
    args = parser.parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    settings = load_settings()
    output_root = args.output or settings.output_root

    paths = build_paths(output_root)

    if not paths["raw_dir"].exists():
        logger.error(f"Raw directory not found: {paths['raw_dir']}")
        logger.error("Run fetch.py first to download emails.")
        return

    json_files = list(paths["raw_dir"].glob("*.json"))
    logger.info(f"Found {len(json_files)} JSON files in {paths['raw_dir']}")

    emails: list[EmailMessage] = []
    for json_file in json_files:
        email = load_email(json_file)
        if email:
            emails.append(email)

    logger.info(f"Loaded {len(emails)} emails")

    markdown = format_markdown(emails)
    paths["output_path"].write_text(markdown, encoding="utf-8")

    logger.info(f"Saved formatted output to {paths['output_path']}")


if __name__ == "__main__":
    main()
