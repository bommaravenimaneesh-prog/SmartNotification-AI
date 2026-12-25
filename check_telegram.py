"""
check_telegram.py - Manual Live Telegram Connection Diagnostic Script
---------------------------------------------------------------------
Run manually (`python check_telegram.py`) to send a real test message.
Not collected by pytest because it requires .env credentials and contacts
the live Telegram Bot API.

This script verifies that:
1. python-dotenv and requests are installed.
2. The local .env file exists and contains credentials.
3. Your bot can reach Telegram API and deliver a direct message to your chat.

Security Reminder:
- Your bot token is kept private and will NEVER be printed on the screen.
"""

import os
import sys
from dotenv import load_dotenv

# Ensure UTF-8 output encoding on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

# Step 1: Load environment variables from .env
load_dotenv()

from telegram_bot import send_telegram_message


def run_test():
    print("=" * 60)
    print("[TEST] SSC AI Notification Bot - Telegram Connection Check")
    print("=" * 60)

    # Check for .env file presence
    if not os.path.exists(".env"):
        print("\n[!] Config Error: No '.env' file found!")
        print("    How to fix:")
        print("    1. Create your '.env' file by copying '.env.example':")
        print("       Copy-Item .env.example .env")
        print("    2. Open '.env' in your editor and enter your real credentials.")
        sys.exit(1)

    # Check variables without printing the token
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")

    if not token or token.strip() == "" or token == "your_telegram_bot_token_here":
        print("\n[!] Config Error: TELEGRAM_BOT_TOKEN is missing or set to placeholder.")
        print("    Please open '.env' and paste your token obtained from @BotFather.")
        sys.exit(1)

    if not chat_id or chat_id.strip() == "" or chat_id == "your_telegram_chat_id_here":
        print("\n[!] Config Error: TELEGRAM_CHAT_ID is missing or set to placeholder.")
        print("    Please open '.env' and paste your numeric Telegram Chat ID.")
        sys.exit(1)

    print("\n[+] Configuration loaded from .env:")
    print("    - TELEGRAM_BOT_TOKEN: [CONFIGURED - Hidden for security]")
    # Chat ID is safe to display (it's your public-facing user ID, not a secret token)
    print(f"    - TELEGRAM_CHAT_ID:   {chat_id}")

    test_message = (
        "📢 <b>SSC AI Notification Bot Connected!</b>\n\n"
        "Your Telegram connection is working successfully.\n"
        "You are now ready to receive automated SSC notifications."
    )

    print("\n[*] Attempting to send test message via Telegram Bot API...")
    success = send_telegram_message(test_message)

    print("-" * 60)
    if success:
        print("[SUCCESS] The test message was delivered! Please check your Telegram app.")
    else:
        print("[FAILED] The test message could not be delivered.")
        print("         Please review the troubleshooting suggestions above.")
    print("=" * 60)


if __name__ == "__main__":
    run_test()
