from __future__ import annotations

"""
Orchestrator for the Competitor Analysis → Branded PDF pipeline.
Runs all steps in sequence. Safe to re-run — skips steps with fresh cached data.
Entry point for cron/launchd scheduling.

Exit codes:
  0 — success
  1 — prerequisites validation failed
  2 — discovery step failed
  3 — scraping step failed
  4 — analysis step failed
  5 — PDF generation step failed
  6 — output verification failed
"""

import json
import logging
import os
import subprocess
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).parent.parent.resolve()
load_dotenv(PROJECT_ROOT / ".env")
TOOLS_DIR = PROJECT_ROOT / "tools"
PYTHON = sys.executable

REQUIRED_ENV_VARS = ["TAVILY_API_KEY", "OPENAI_API_KEY"]
REQUIRED_FILES = ["business_profile.json", "brand.json"]

TMP_DIR = PROJECT_ROOT / ".tmp"
OUTPUT_DIR = PROJECT_ROOT / "output"

COMPETITORS_FILE = TMP_DIR / "competitors_raw.json"
SCRAPED_FILE = TMP_DIR / "pricing_scraped.json"
ANALYSIS_FILE = TMP_DIR / "analysis_result.json"

CACHE_TTL_HOURS = 24  # skip re-running steps if cache is fresher than this


def setup_logging() -> logging.Logger:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    return logging.getLogger("pipeline")


def validate_prerequisites(logger: logging.Logger) -> list[str]:
    errors: list[str] = []

    for var in REQUIRED_ENV_VARS:
        if not os.getenv(var):
            errors.append(f"Missing env var: {var} (add it to .env)")

    for fname in REQUIRED_FILES:
        fpath = PROJECT_ROOT / fname
        if not fpath.exists():
            errors.append(f"Missing required file: {fname}")

    # Check logo path from brand.json if file exists
    brand_path = PROJECT_ROOT / "brand.json"
    if brand_path.exists():
        try:
            brand = json.loads(brand_path.read_text())
            logo = brand.get("logo_path", "")
            if logo and not (PROJECT_ROOT / logo).exists():
                logger.warning(f"Logo file not found at '{logo}' — PDF will render without logo.")
        except Exception:
            errors.append("brand.json is not valid JSON")

    return errors


def ensure_directories() -> None:
    TMP_DIR.mkdir(exist_ok=True)
    OUTPUT_DIR.mkdir(exist_ok=True)


def is_cache_fresh(path: Path, ttl_hours: int = CACHE_TTL_HOURS) -> bool:
    """Return True if file exists and was modified within the TTL window."""
    if not path.exists():
        return False
    age = datetime.now(timezone.utc) - datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    return age < timedelta(hours=ttl_hours)


def run_step(script_name: str, step_label: str, logger: logging.Logger) -> bool:
    script_path = TOOLS_DIR / script_name
    logger.info(f"Running: {step_label}")

    env = os.environ.copy()
    # Ensure Homebrew libs are findable by WeasyPrint (needed on macOS system Python)
    homebrew_lib = "/opt/homebrew/lib"
    existing = env.get("DYLD_LIBRARY_PATH", "")
    env["DYLD_LIBRARY_PATH"] = f"{homebrew_lib}:{existing}" if existing else homebrew_lib

    result = subprocess.run(
        [PYTHON, str(script_path)],
        capture_output=True,
        text=True,
        cwd=str(PROJECT_ROOT),
        env=env,
    )

    if result.stdout:
        for line in result.stdout.strip().splitlines():
            logger.info(f"  {line}")
    if result.stderr:
        for line in result.stderr.strip().splitlines():
            logger.warning(f"  {line}")

    if result.returncode != 0:
        logger.error(f"{step_label} FAILED (exit {result.returncode})")
        return False

    return True


def verify_output(logger: logging.Logger) -> str | None:
    """Return path to newest PDF in output/, or None if missing/too small."""
    pdfs = sorted(OUTPUT_DIR.glob("*.pdf"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not pdfs:
        logger.error("No PDF found in output/ after generation step.")
        return None

    latest = pdfs[0]
    size_kb = latest.stat().st_size / 1024
    if size_kb < 10:
        logger.error(f"PDF {latest.name} is suspiciously small ({size_kb:.1f}KB) — likely a render failure.")
        return None

    logger.info(f"Output verified: {latest.name} ({size_kb:.0f}KB)")
    return str(latest)


def send_macos_notification(pdf_path: str, duration_seconds: float) -> None:
    """Fire a macOS notification on success. Silent fail if osascript unavailable."""
    try:
        title = "Competitor Analysis Complete"
        body = f"Report saved to {os.path.basename(pdf_path)} ({duration_seconds:.0f}s)"
        subprocess.run(
            ["osascript", "-e", f'display notification "{body}" with title "{title}"'],
            capture_output=True,
            timeout=5,
        )
    except Exception:
        pass


def main() -> None:
    logger = setup_logging()
    start_time = time.time()
    logger.info("=" * 60)
    logger.info("Competitor Analysis Pipeline — Starting")
    logger.info("=" * 60)

    # ── Step 0: Prerequisites ──────────────────────────────────
    errors = validate_prerequisites(logger)
    if errors:
        for e in errors:
            logger.error(e)
        logger.error("Fix the above issues, then re-run.")
        sys.exit(1)

    ensure_directories()

    # ── Step 1: Discover competitors ───────────────────────────
    if is_cache_fresh(COMPETITORS_FILE):
        logger.info(f"Discovery cache is fresh — skipping (delete {COMPETITORS_FILE.name} to force re-run)")
    else:
        if not run_step("discover_competitors.py", "Discover competitors", logger):
            sys.exit(2)

    # ── Step 2: Scrape pricing pages ───────────────────────────
    if is_cache_fresh(SCRAPED_FILE):
        logger.info(f"Scraping cache is fresh — skipping (delete {SCRAPED_FILE.name} to force re-run)")
    else:
        if not run_step("scrape_pricing.py", "Scrape pricing pages", logger):
            sys.exit(3)

    # ── Step 3: Analyze with Claude ────────────────────────────
    # Always re-run analysis (it's cheap relative to the value, and data may have changed)
    if not run_step("analyze_competitors.py", "Analyze with Claude", logger):
        sys.exit(4)

    # ── Step 4: Generate branded PDF ──────────────────────────
    if not run_step("generate_branded_pdf.py", "Generate branded PDF", logger):
        sys.exit(5)

    # ── Step 5: Verify output ──────────────────────────────────
    pdf_path = verify_output(logger)
    if not pdf_path:
        sys.exit(6)

    duration = time.time() - start_time
    logger.info(f"Pipeline complete in {duration:.1f}s — {pdf_path}")
    logger.info("=" * 60)

    send_macos_notification(pdf_path, duration)


if __name__ == "__main__":
    main()
