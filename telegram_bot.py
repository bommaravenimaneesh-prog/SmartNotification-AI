"""
telegram_bot.py - Telegram Notification Dispatcher
--------------------------------------------------
This module sends and edits messages in your Telegram chat using HTTP requests
sent to the official Telegram Bot API via the 'requests' library.

Security Notice:
- Credentials are loaded from environment variables / local .env file.
- The bot token is NEVER printed, logged, or exposed in error messages.
"""

import sys
from typing import Optional, Tuple
import requests

# Ensure UTF-8 output encoding on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

import config


def _get_credentials() -> Optional[Tuple[str, str]]:
    """Safely retrieves and validates Telegram credentials without exposing values."""
    token = config.TELEGRAM_BOT_TOKEN
    chat_id = config.TELEGRAM_CHAT_ID

    if not token or token.strip() == "" or token == "your_telegram_bot_token_here":
        print("[Telegram Error] TELEGRAM_BOT_TOKEN is missing or not set in .env.")
        print("                 Please configure your token in your local .env file.")
        return None

    if not chat_id or chat_id.strip() == "" or chat_id == "your_telegram_chat_id_here":
        print("[Telegram Error] TELEGRAM_CHAT_ID is missing or not set in .env.")
        print("                 Please configure your chat ID in your local .env file.")
        return None

    return token.strip(), chat_id.strip()


def _log_api_error(error_code, description: str) -> None:
    """Prints helpful troubleshooting tips without exposing secrets."""
    print(f"[Telegram Error] Telegram API responded with error code {error_code}: {description}")

    if error_code == 401:
        print("  -> Troubleshooting: Your TELEGRAM_BOT_TOKEN appears invalid or revoked.")
        print("     Verify the token given by @BotFather and update your .env file.")
    elif error_code == 400 and "chat not found" in description.lower():
        print("  -> Troubleshooting: Telegram could not find your Chat ID.")
        print("     Check your TELEGRAM_CHAT_ID in .env.")
        print("     Make sure you have started a chat with your bot by clicking /start in Telegram!")
    elif error_code == 403:
        print("  -> Troubleshooting: Bot was blocked or cannot initiate the conversation.")
        print("     Open your bot in Telegram and press 'Start' or send '/start' first.")
    else:
        print("  -> Troubleshooting: Check that your bot is active and parameters are correct.")


def send_telegram_message_with_id(message: str, timeout: int = 15) -> Optional[int]:
    """
    Sends a message to your Telegram chat and returns its message_id if confirmed.

    Returns:
        Optional[int]: Telegram message_id on success, None on failure.
    """
    creds = _get_credentials()
    if creds is None:
        return None
    token, chat_id = creds

    api_url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }

    try:
        response = requests.post(api_url, json=payload, timeout=timeout)
    except requests.exceptions.Timeout:
        print("[Telegram Error] Request timed out while connecting to Telegram API.")
        print("                 Please check your internet connection or proxy settings.")
        return None
    except requests.exceptions.ConnectionError:
        print("[Telegram Error] Network connection error. Unable to reach api.telegram.org.")
        print("                 Please verify your internet connection.")
        return None
    except requests.exceptions.RequestException as e:
        # Never print 'e' directly as it could include the URL with the token
        print(f"[Telegram Error] HTTP request failed: {type(e).__name__}")
        return None

    try:
        data = response.json()
    except Exception:
        print(f"[Telegram Error] Invalid response received from Telegram (HTTP {response.status_code}).")
        return None

    if data.get("ok") is True:
        print("[Telegram Success] Message delivered successfully!")
        result = data.get("result")
        if isinstance(result, dict) and isinstance(result.get("message_id"), int):
            return result["message_id"]
        return None

    _log_api_error(data.get("error_code"), data.get("description", "Unknown error from Telegram"))
    return None


def send_telegram_message(message: str, timeout: int = 15) -> bool:
    """
    Sends a message to your Telegram chat using the official Telegram Bot API.

    Returns:
        bool: True if Telegram confirms delivery, False otherwise.
    """
    creds = _get_credentials()
    if creds is None:
        return False
    token, chat_id = creds

    api_url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }

    try:
        response = requests.post(api_url, json=payload, timeout=timeout)
    except requests.exceptions.Timeout:
        print("[Telegram Error] Request timed out while connecting to Telegram API.")
        print("                 Please check your internet connection or proxy settings.")
        return False
    except requests.exceptions.ConnectionError:
        print("[Telegram Error] Network connection error. Unable to reach api.telegram.org.")
        print("                 Please verify your internet connection.")
        return False
    except requests.exceptions.RequestException as e:
        print(f"[Telegram Error] HTTP request failed: {type(e).__name__}")
        return False

    try:
        data = response.json()
    except Exception:
        print(f"[Telegram Error] Invalid response received from Telegram (HTTP {response.status_code}).")
        return False

    if data.get("ok") is True:
        print("[Telegram Success] Message delivered successfully!")
        return True

    _log_api_error(data.get("error_code"), data.get("description", "Unknown error from Telegram"))
    return False


def edit_telegram_message(message_id: int, message: str, timeout: int = 15) -> str:
    """
    Edits an existing Telegram message in place via editMessageText.

    Returns one of:
        - "edited": Message updated successfully.
        - "not_modified": Content was identical; no change needed (still healthy).
        - "not_found": Stored message no longer exists or cannot be edited.
        - "failed": Transient/network/auth error; do NOT send a replacement message.
    """
    creds = _get_credentials()
    if creds is None:
        return "failed"
    token, chat_id = creds

    api_url = f"https://api.telegram.org/bot{token}/editMessageText"
    payload = {
        "chat_id": chat_id,
        "message_id": int(message_id),
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }

    try:
        response = requests.post(api_url, json=payload, timeout=timeout)
    except requests.exceptions.Timeout:
        print("[Telegram Error] Request timed out while editing Telegram status message.")
        return "failed"
    except requests.exceptions.ConnectionError:
        print("[Telegram Error] Network connection error while editing Telegram status message.")
        return "failed"
    except requests.exceptions.RequestException as e:
        print(f"[Telegram Error] HTTP request failed while editing message: {type(e).__name__}")
        return "failed"

    try:
        data = response.json()
    except Exception:
        print(f"[Telegram Error] Invalid response received from Telegram (HTTP {response.status_code}).")
        return "failed"

    if data.get("ok") is True:
        print("[Telegram Success] Status message updated successfully!")
        return "edited"

    error_code = data.get("error_code")
    description = data.get("description", "Unknown error from Telegram")
    desc_lower = description.lower()

    if error_code == 400 and "message is not modified" in desc_lower:
        return "not_modified"

    if error_code == 400 and any(
        phrase in desc_lower
        for phrase in (
            "message to edit not found",
            "message can't be edited",
            "message_id_invalid",
        )
    ):
        print("[Telegram Warning] Stored status message can no longer be edited; will create a replacement.")
        return "not_found"

    _log_api_error(error_code, description)
    return "failed"


def format_notice_message(title: str, category: str, link: str, date: Optional[str] = None) -> str:
    """
    Formats the notification with an easy-to-read HTML template.
    """
    date_str = f"\n📅 <b>Date:</b> {date}" if date else ""
    return (
        f"📢 <b>New SSC Notification Detected!</b>\n\n"
        f"🏷️ <b>Category:</b> {category}\n"
        f"📝 <b>Title:</b> {title}"
        f"{date_str}\n\n"
        f"🔗 <a href='{link}'>Click here to view Notice</a>"
    )


def send_notice_alert(title: str, category: str, link: str, date: Optional[str] = None) -> bool:
    """
    Convenience function to format and send a notice alert.
    """
    message = format_notice_message(title=title, category=category, link=link, date=date)
    return send_telegram_message(message)


def get_no_new_notices_status_message(
    interval_seconds: int = 300,
    last_checked: Optional[str] = None,
) -> str:
    """
    Builds the status message shown when a website check completes with no new notices.
    """
    approx_mins = max(1, round(interval_seconds / 60))
    time_str = "5 minutes" if interval_seconds == 300 else f"{approx_mins} minutes"
    checked_line = f"\n🕒 Last checked: {last_checked}" if last_checked else ""
    return (
        "✅ SSC Website Check Complete\n"
        "No new SSC notifications found in this check.\n"
        f"The next check is scheduled in approximately {time_str}."
        f"{checked_line}"
    )


STATUS_CHECK_FAILED: str = (
    "⚠️ SSC Website Check Failed\n"
    "I could not verify the SSC website successfully. I will retry after the configured interval."
)


def get_check_failed_status_message(last_checked: Optional[str] = None) -> str:
    """Builds the status message shown when a website check fails."""
    checked_line = f"\n🕒 Last checked: {last_checked}" if last_checked else ""
    return f"{STATUS_CHECK_FAILED}{checked_line}"


def get_alerts_sent_status_message(
    dispatched: int,
    total: int,
    interval_seconds: int = 300,
    last_checked: Optional[str] = None,
) -> str:
    """Builds the status message shown after a cycle dispatches new/updated notice alerts."""
    approx_mins = max(1, round(interval_seconds / 60))
    time_str = "5 minutes" if interval_seconds == 300 else f"{approx_mins} minutes"
    checked_line = f"\n🕒 Last checked: {last_checked}" if last_checked else ""
    return (
        "✅ SSC Website Check Complete\n"
        f"Sent {dispatched}/{total} new/updated notification alert(s).\n"
        f"The next check is scheduled in approximately {time_str}."
        f"{checked_line}"
    )


if __name__ == "__main__":
    print("Testing telegram_bot module...")
    result = send_telegram_message("🤖 Test message from SSC AI Notification Bot setup!")
    if not result:
        print("\nNote: The test failed as expected if .env has not been configured with your real credentials yet.")
