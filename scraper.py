"""
scraper.py - Official SSC Portal Web Scraper Module
---------------------------------------------------
This module scrapes the official Staff Selection Commission website (https://ssc.gov.in/)
to extract the latest official notification records.

Reliability Enhancements:
- Retries: Attempts navigation up to MAX_SCRAPER_RETRIES with backoff.
- Pagination: Supports multi-page notice extraction when requested.
- Timeouts: Safe navigation limits preventing hanging browser sessions.
- Fingerprinting: Captures document sizes and paths for change detection.
- Domain Validation: Restricts all links strictly to ssc.gov.in.
"""

import os
import sys
import re
import time
from datetime import datetime
from typing import List, Dict, Any, Optional
from urllib.parse import urlparse

# Ensure UTF-8 output encoding on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

import config

SSC_HOMEPAGE_URL = "https://ssc.gov.in/"
ALLOWED_HOST = "ssc.gov.in"


def normalize_text(text: Optional[str]) -> str:
    """
    Cleans up whitespace and standardizes special Unicode punctuation.
    """
    if not text:
        return ""
    text = text.replace("\u2013", "-").replace("\u2014", "-")
    text = text.replace("\u2018", "'").replace("\u2019", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"\s+", " ", text).strip()


def parse_date(date_raw: Optional[str]) -> Optional[str]:
    """
    Normalizes raw ISO strings or text dates into 'Oct 12, 2026' format.
    """
    if not date_raw:
        return None
    date_clean = date_raw.strip()
    try:
        dt = datetime.fromisoformat(date_clean.replace("Z", "+00:00"))
        return dt.strftime("%b %d, %Y")
    except Exception:
        return normalize_text(date_clean)


def is_valid_ssc_url(url: Optional[str]) -> bool:
    """
    Validates that a URL belongs strictly to the legitimate 'ssc.gov.in' domain.
    """
    if not url:
        return False
    try:
        parsed = urlparse(url)
        host = (parsed.netloc or "").lower()
        return host == ALLOWED_HOST or host.endswith("." + ALLOWED_HOST)
    except Exception:
        return False


def build_document_url(rel_path: Optional[str]) -> Optional[str]:
    """
    Constructs the absolute document download URL for notice attachments on ssc.gov.in.
    """
    if not rel_path:
        return None
    clean_path = rel_path.replace("\\", "/").lstrip("/")
    full_url = f"https://ssc.gov.in/api/attachment/{clean_path}"
    return full_url if is_valid_ssc_url(full_url) else None


def fetch_notices(
    max_items: int = 15,
    max_pages: int = config.MAX_PAGES_TO_SCRAPE,
    timeout_ms: int = config.REQUEST_TIMEOUT_SECONDS * 1000,
    max_retries: int = config.MAX_SCRAPER_RETRIES
) -> List[Dict[str, Any]]:
    """
    Fetches the latest official notices from https://ssc.gov.in/ using Playwright.

    Parameters:
        max_items (int): Max total notices to return (default 15).
        max_pages (int): Number of Notice Board pages to traverse (default 1).
        timeout_ms (int): Navigation timeout in milliseconds.
        max_retries (int): Number of attempts if website times out.

    Returns:
        List[Dict[str, Any]]: Structured notice records.
    """
    try:
        from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError
        from bs4 import BeautifulSoup
    except ImportError as e:
        error_msg = f"Required libraries not installed ({e}). Please activate your virtual environment (.venv) or run: pip install -r requirements.txt"
        print(f"[Scraper Error] {error_msg}")
        raise RuntimeError(error_msg)

    notices: List[Dict[str, Any]] = []
    intercepted_api_records: List[Dict[str, Any]] = []

    for attempt in range(1, max_retries + 1):
        attempt_start = time.monotonic()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page()

                # Response listener for Angular notice-board API endpoints
                def handle_response(response):
                    if "portal/notice-boards" in response.url and response.status == 200:
                        try:
                            data = response.json()
                            records = data.get("data", [])
                            if isinstance(records, list):
                                intercepted_api_records.extend(records)
                        except Exception:
                            pass

                page.on("response", handle_response)

                # Navigate with timeout (using domcontentloaded avoids hanging on third-party tracking scripts)
                page.goto(SSC_HOMEPAGE_URL, timeout=timeout_ms, wait_until="domcontentloaded")

                # Wait for Notice Board component to render
                try:
                    page.wait_for_selector(".notice-board, .innerCard", timeout=15000)
                except Exception:
                    pass

                # Brief wait for background Angular API requests to settle
                page.wait_for_timeout(2000)

                # Handle pagination if more than 1 page is requested
                if max_pages > 1:
                    for page_num in range(2, max_pages + 1):
                        try:
                            # Look for page button with page number
                            selector = f".noticePagination span:text-is('{page_num}'), .noticePagination button:text-is('{page_num}')"
                            btn = page.locator(selector).first
                            if btn.is_visible(timeout=3000):
                                btn.click()
                                page.wait_for_timeout(2500)
                        except Exception:
                            break

                # Extract structured records from intercepted API data
                seen_ids = set()
                if intercepted_api_records:
                    for item in intercepted_api_records:
                        item_id = item.get("id") or ""
                        if item_id and item_id in seen_ids:
                            continue
                        seen_ids.add(item_id)

                        headline = normalize_text(item.get("headline"))
                        if not headline:
                            continue

                        pub_date = parse_date(item.get("createdAt"))
                        doc_url = None
                        doc_size = None
                        attachments = item.get("attachments", [])
                        if attachments and isinstance(attachments, list):
                            first_att = attachments[0]
                            doc_url = build_document_url(first_att.get("path"))
                            size_bytes = first_att.get("size")
                            if size_bytes:
                                doc_size = f"{size_bytes} bytes"

                        notice_url = doc_url if doc_url else SSC_HOMEPAGE_URL

                        notices.append({
                            "title": headline,
                            "publication_date": pub_date,
                            "official_notice_url": notice_url,
                            "document_url": doc_url,
                            "document_size": doc_size,
                            "source_page_url": SSC_HOMEPAGE_URL,
                        })
                        if len(notices) >= max_items:
                            break

                # Fallback: Parse rendered DOM using BeautifulSoup
                if not notices:
                    html = page.content()
                    soup = BeautifulSoup(html, "html.parser")
                    notice_board = soup.find(class_=lambda c: c and "notice-board" in c)
                    if notice_board:
                        cards = notice_board.find_all(class_=lambda c: c and "innerCard" in c)
                        for card in cards:
                            text_elem = card.find("p", class_="text")
                            title = normalize_text(text_elem.get_text()) if text_elem else ""
                            if not title:
                                continue

                            date_box = card.find("div", class_="dateBox")
                            date_str = normalize_text(date_box.get_text(" ")) if date_box else None

                            size_box = card.find("div", class_="rightSection2")
                            size_str = normalize_text(size_box.get_text()) if size_box else None

                            notices.append({
                                "title": title,
                                "publication_date": date_str,
                                "official_notice_url": SSC_HOMEPAGE_URL,
                                "document_url": None,
                                "document_size": size_str,
                                "source_page_url": SSC_HOMEPAGE_URL,
                            })
                            if len(notices) >= max_items:
                                break

                browser.close()
                return notices

        except PlaywrightTimeoutError as e:
            elapsed = time.monotonic() - attempt_start
            print(
                f"[Scraper Warning] Attempt {attempt}/{max_retries} timed out after "
                f"{elapsed:.2f}s reaching {SSC_HOMEPAGE_URL}: {e}"
            )
            if attempt < max_retries:
                time.sleep(5)
                continue
            print("[Scraper Warning] Playwright timed out reaching ssc.gov.in after multiple attempts.")
        except Exception as e:
            if attempt < max_retries:
                time.sleep(3)
                continue
            print(f"[Scraper Error] Scrape failed on attempt {attempt}: {e}")

    return notices


# Backward-compatible alias
def scrape_ssc_notices(max_items: int = 15) -> List[Dict[str, Any]]:
    return fetch_notices(max_items=max_items)


if __name__ == "__main__":
    print("Testing enhanced scraper...")
    data = fetch_notices(max_items=3)
    print(f"Extracted {len(data)} notices.")
