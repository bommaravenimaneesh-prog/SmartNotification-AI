"""
telegram_bot.py - Telegram Notification Dispatcher
--------------------------------------------------
This module sends messages to your Telegram chat using HTTP requests
sent to the official Telegram Bot API via the 'requests' library.

Security Notice:
- Credentials are loaded from a local .env file.
- The bot token is NEVER printed, logged, or exposed in error messages.
"""

import os
import sys
from typing import Optional
from dotenv import load_dotenv
import requests

# Ensure UTF-8 output encoding on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

import config

def send_telegram_message(message: str, timeout: int = 15) -> bool:
    """
    Sends a message to your Telegram chat using the official Telegram Bot API.

    Parameters:
        message (str): The text message to send (supports HTML formatting).
        timeout (int): Timeout in seconds for the HTTP request.

    Returns:
        bool: True if Telegram confirms delivery, False otherwise.
    """
    # 1. Retrieve credentials securely from configuration / environment variables
    token = config.TELEGRAM_BOT_TOKEN
    chat_id = config.TELEGRAM_CHAT_ID

    if not token or token.strip() == "" or token == "your_telegram_bot_token_here":
        print("[Telegram Error] TELEGRAM_BOT_TOKEN is missing or not set in .env.")
        print("                 Please configure your token in your local .env file.")
        return False

    if not chat_id or chat_id.strip() == "" or chat_id == "your_telegram_chat_id_here":
        print("[Telegram Error] TELEGRAM_CHAT_ID is missing or not set in .env.")
        print("                 Please configure your chat ID in your local .env file.")
        return False

    token = token.strip()
    chat_id = chat_id.strip()

    # 2. Build the API endpoint (Token is never printed or logged)
    api_url = f"https://api.telegram.org/bot{token}/sendMessage"

    payload = {
        "chat_id": chat_id,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }

    # 3. Send HTTP POST request with timeout
    try:
        response = requests.post(api_url, json=payload, timeout=timeout)
    except requests.exceptions.Timeout:
        print("[Telegram Error] Request timed out while connecting to Telegram API (10s limit).")
        print("                 Please check your internet connection or proxy settings.")
        return False
    except requests.exceptions.ConnectionError:
        print("[Telegram Error] Network connection error. Unable to reach api.telegram.org.")
        print("                 Please verify your internet connection.")
        return False
    except requests.exceptions.RequestException as e:
        # Note: We do not print 'e' directly as standard exception strings could include the URL with the token
        print(f"[Telegram Error] HTTP request failed: {type(e).__name__}")
        return False

    # 4. Parse Telegram's JSON response
    try:
        data = response.json()
    except Exception:
        print(f"[Telegram Error] Invalid response received from Telegram (HTTP {response.status_code}).")
        return False

    # 5. Check Telegram's response success flag
    if data.get("ok") is True:
        print("[Telegram Success] Message delivered successfully!")
        return True

    # 6. Handle specific Telegram API error codes with helpful troubleshooting tips
    error_code = data.get("error_code")
    description = data.get("description", "Unknown error from Telegram")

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

    return False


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


def get_no_new_notices_status_message(interval_seconds: int = 300) -> str:
    """
    Builds the status message sent when a website check completes with no new notices.
    Matches requirement:
    ✅ SSC Website Check Complete
    No new SSC notifications found in this check.
    The next check is scheduled in approximately 5 minutes.
    """
    approx_mins = max(1, round(interval_seconds / 60))
    time_str = "5 minutes" if interval_seconds == 300 else f"{approx_mins} minutes"
    return (
        "✅ SSC Website Check Complete\n"
        "No new SSC notifications found in this check.\n"
        f"The next check is scheduled in approximately {time_str}."
    )


STATUS_CHECK_FAILED: str = (
    "⚠️ SSC Website Check Failed\n"
    "I could not verify the SSC website successfully. I will retry after the configured interval."
)



if __name__ == "__main__":
    print("Testing telegram_bot module...")
    # This will test loading configuration safely without exposing any secrets
    result = send_telegram_message("🤖 Test message from SSC AI Notification Bot setup!")
    if not result:
        print("\nNote: The test failed as expected if .env has not been configured with your real credentials yet.")
