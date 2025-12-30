"""Google Drive documents to Markdown converter."""

import argparse
import logging
import shutil
from pathlib import Path

from dotenv import load_dotenv
from markitdown import MarkItDown
from pydantic import BaseModel, ConfigDict, Field

SUPPORTED_EXTENSIONS = {".docx", ".xml", ".pdf"}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


class GDriveConverterSettings(BaseModel):
    """Environment-backed settings for gdrive-converter."""

    model_config = ConfigDict(populate_by_name=True)

    gdrive_root: str = Field(
        default="/Users/watanabe/contexts/1_ports/13_gdrive",
        alias="GDRIVE_ROOT",
    )
    from_raw: bool = Field(
        default=True,
        alias="GDRIVE_FROM_RAW",
    )


def load_settings() -> GDriveConverterSettings:
    """Load settings from environment variables."""
    load_dotenv()
    import os

    return GDriveConverterSettings(
        gdrive_root=os.getenv("GDRIVE_ROOT", "/Users/watanabe/contexts/1_ports/13_gdrive"),
        from_raw=os.getenv("GDRIVE_FROM_RAW", "true").lower() == "true",
    )


def convert_file(src: Path, dst: Path, md: MarkItDown) -> bool:
    """Convert a single file to markdown."""
    try:
        result = md.convert(str(src))
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(result.text_content, encoding="utf-8")
        return True
    except Exception as e:
        logger.error(f"Failed to convert {src}: {e}")
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert gdrive documents to markdown")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be done without making changes",
    )
    args = parser.parse_args()

    settings = load_settings()
    input_dir = Path(settings.gdrive_root)
    raw_dir = input_dir / "raw"
    formatted_dir = input_dir / "formatted"

    # Determine source directories
    if settings.from_raw:
        if not raw_dir.exists():
            logger.error(f"raw/ directory not found: {raw_dir}")
            return
        project_dirs = [d for d in raw_dir.iterdir() if d.is_dir()]
    else:
        project_dirs = [
            d for d in input_dir.iterdir()
            if d.is_dir() and d.name not in ("raw", "formatted")
        ]

    if not project_dirs:
        logger.warning("No project directories found.")
        return

    logger.info(f"Found {len(project_dirs)} project(s): {[d.name for d in project_dirs]}")

    if args.dry_run:
        logger.info("[DRY RUN] Would perform:")
        if not settings.from_raw:
            logger.info(f"  Create {raw_dir}")
        logger.info(f"  Create {formatted_dir}")
        for proj_dir in project_dirs:
            if not settings.from_raw:
                logger.info(f"  Move {proj_dir} -> {raw_dir / proj_dir.name}")
            for src in proj_dir.rglob("*"):
                if src.is_file() and src.suffix.lower() in SUPPORTED_EXTENSIONS:
                    rel = src.relative_to(proj_dir)
                    dst = formatted_dir / proj_dir.name / rel.with_suffix(".md")
                    logger.info(f"    Convert {rel} -> {dst.relative_to(formatted_dir)}")
        return

    # Create directories
    raw_dir.mkdir(exist_ok=True)
    formatted_dir.mkdir(exist_ok=True)

    md = MarkItDown()

    for proj_dir in project_dirs:
        proj_name = proj_dir.name
        logger.info(f"Processing: {proj_name}")

        # Collect files to convert
        files_to_convert: list[tuple[Path, Path]] = []
        for src in proj_dir.rglob("*"):
            if src.is_file() and src.suffix.lower() in SUPPORTED_EXTENSIONS:
                rel = src.relative_to(proj_dir)
                dst = formatted_dir / proj_name / rel.with_suffix(".md")
                files_to_convert.append((src, dst))

        logger.info(f"  Found {len(files_to_convert)} files to convert")

        # Convert files
        success = 0
        for src, dst in files_to_convert:
            logger.debug(f"  Converting: {src.relative_to(proj_dir)}")
            if convert_file(src, dst, md):
                success += 1

        logger.info(f"  Converted {success}/{len(files_to_convert)} files")

        # Move to raw (only if not already in raw)
        if not settings.from_raw:
            dest = raw_dir / proj_name
            if dest.exists():
                shutil.rmtree(dest)
            shutil.move(str(proj_dir), str(dest))
            logger.info(f"  Moved to: {dest}")

    logger.info("Done.")


if __name__ == "__main__":
    main()
