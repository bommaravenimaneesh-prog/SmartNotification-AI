"""
config.py - Centralized Configuration Management
------------------------------------------------
Loads environment variables from .env and provides typed, validated settings
with sensible defaults for continuous monitoring.
"""

import os
import sys
from pathlib import Path
from typing import Optional

# Ensure UTF-8 output encoding on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

# Explicit path to the project root .env file
ENV_PATH: Path = Path(__file__).resolve().parent / ".env"

# Load .env file explicitly from the project root
try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=ENV_PATH)
except ImportError:
    pass


def get_env_str(key: str, default: str = "") -> str:
    """Reads a string from environment variables."""
    return os.getenv(key, default).strip()


def get_env_int(key: str, default: int, min_val: Optional[int] = None) -> int:
    """Reads an integer from environment variables with optional minimum validation."""
    raw = os.getenv(key)
    if not raw:
        return default
    try:
        val = int(raw.strip())
        if min_val is not None and val < min_val:
            return min_val
        return val
    except ValueError:
        return default


def get_env_bool(key: str, default: bool = False) -> bool:
    """Reads a boolean flag from environment variables."""
    raw = os.getenv(key)
    if not raw:
        return default
    return raw.strip().lower() in ("true", "1", "yes", "y", "on")


# --- Telegram Configuration ---
TELEGRAM_BOT_TOKEN: str = get_env_str("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID: str = get_env_str("TELEGRAM_CHAT_ID")

# --- Storage & Model Configuration ---
DATABASE_PATH: str = get_env_str("DATABASE_PATH", "notices.db")
MODEL_PATH: str = get_env_str("MODEL_PATH", "ssc_classifier.joblib")

# --- Polling & Scraper Behavior ---
# Sensible default: 300 seconds (5 minutes). Hard floor: 60 seconds to prevent rate-limiting.
CHECK_INTERVAL_SECONDS: int = get_env_int("CHECK_INTERVAL_SECONDS", default=300, min_val=60)
MAX_SCRAPER_RETRIES: int = get_env_int("MAX_SCRAPER_RETRIES", default=2, min_val=1)
REQUEST_TIMEOUT_SECONDS: int = get_env_int("REQUEST_TIMEOUT_SECONDS", default=45, min_val=10)
MAX_PAGES_TO_SCRAPE: int = get_env_int("MAX_PAGES_TO_SCRAPE", default=1, min_val=1)

# --- Baseline & Alert Settings ---
AUTO_BASELINE_FIRST_RUN: bool = get_env_bool("AUTO_BASELINE_FIRST_RUN", default=True)
SEND_STATUS_MESSAGES: bool = get_env_bool("SEND_STATUS_MESSAGES", default=get_env_bool("ENABLE_STATUS_MESSAGES", default=True))

# --- Logging & Process Lock Configuration ---
LOG_LEVEL: str = get_env_str("LOG_LEVEL", "INFO").upper()
LOG_FILE: str = get_env_str("LOG_FILE", "bot.log")
LOCK_FILE: str = get_env_str("LOCK_FILE", "bot.lock")
