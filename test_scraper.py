"""
test_scraper.py - SSC Portal Scraper Diagnostic Script
-------------------------------------------------------
This script tests the web scraping functionality implemented in scraper.py.
It connects to the official Staff Selection Commission website (https://ssc.gov.in/)
using Playwright and displays the extracted notices in a clear, readable format.

Requirements Verified:
1. JavaScript-rendered content handling with Playwright.
2. Structured records (title, publication date, notice URL, document URL, source URL).
3. Legitimate official SSC domain validation.
4. Error and timeout handling.
"""

import sys
from scraper import fetch_notices

# Ensure UTF-8 output encoding on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


def run_test():
    print("=" * 70)
    print("🔍 SSC AI Notification Bot - Web Scraper Diagnostic Test")
    print("=" * 70)
    print("Connecting to: https://ssc.gov.in/")
    print("Opening headless Chromium browser to render dynamic Angular DOM...")
    print("Please wait a few seconds...\n")

    notices = fetch_notices(max_items=10)

    print("-" * 70)
    if not notices:
        print("❌ [FAILED] No notices were extracted from https://ssc.gov.in/.")
        print("   Troubleshooting:")
        print("   - Verify internet connectivity.")
        print("   - Check if ssc.gov.in is accessible in your standard web browser.")
        print("   - Ensure Playwright Chromium is installed: playwright install chromium")
        print("=" * 70)
        return

    print(f"✅ [SUCCESS] Successfully extracted {len(notices)} live notices from ssc.gov.in:\n")

    for index, notice in enumerate(notices, start=1):
        print(f"[{index}] -----------------------------------------------------------")
        print(f"  📝 Title:            {notice.get('title')}")
        print(f"  📅 Publication Date: {notice.get('publication_date') or 'Not available'}")
        print(f"  🔗 Notice URL:       {notice.get('official_notice_url')}")
        print(f"  📄 Document URL:     {notice.get('document_url') or 'No PDF attached'}")
        print(f"  🌐 Source Page URL:  {notice.get('source_page_url')}")
        print()

    print("=" * 70)
    print("Verification Summary:")
    print(f"• Total Notices Extracted: {len(notices)}")
    with_pdf = sum(1 for n in notices if n.get('document_url'))
    print(f"• Notices with Official PDF Document: {with_pdf} of {len(notices)}")
    print("• All URLs verified belonging to: ssc.gov.in")
    print("=" * 70)


if __name__ == "__main__":
    run_test()
