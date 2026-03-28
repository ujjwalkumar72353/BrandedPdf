from __future__ import annotations

"""
Scrape competitor pricing pages.
Reads .tmp/competitors_raw.json, scrapes each pricing URL.
Falls back to Tavily extract for JS-rendered pages.
Output: .tmp/pricing_scraped.json
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

load_dotenv()

MAX_CONTENT_CHARS = 3000
REQUEST_TIMEOUT = 10
DELAY_BETWEEN_REQUESTS = 2

PRICE_PATTERNS = re.compile(
    r"\$[\d,]+(?:\.\d{2})?(?:\s?/\s?(?:mo|month|yr|year|user|seat|month\/user|user\/month))?"
    r"|free\s+(?:plan|tier|forever|trial)"
    r"|per\s+(?:user|seat|month|year)"
    r"|(?:starter|basic|pro|business|enterprise|team|growth|scale|unlimited)\s+plan"
    r"|contact\s+(?:us|sales)"
    r"|custom\s+pricing",
    re.IGNORECASE,
)

PRICING_PATH_CANDIDATES = ["/pricing", "/plans", "/pricing-plans", "/buy", "/subscription"]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


def discover_pricing_url(base_url: str) -> str:
    """Try common pricing URL patterns; return first that responds with 200."""
    for path in PRICING_PATH_CANDIDATES:
        url = base_url.rstrip("/") + path
        try:
            resp = requests.head(url, headers=HEADERS, timeout=REQUEST_TIMEOUT, allow_redirects=True)
            if resp.status_code == 200:
                return url
        except Exception:
            continue
    return base_url  # fall back to homepage


def scrape_with_requests(url: str) -> dict:
    """Fetch URL and extract text content with BeautifulSoup."""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as e:
        return {"method": "requests", "url": url, "content": "", "error": str(e)}

    soup = BeautifulSoup(resp.text, "lxml")

    # Remove noise
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "aside"]):
        tag.decompose()

    # Prefer main content areas
    main = soup.find("main") or soup.find("article") or soup.find(id="pricing") or soup.body
    content = main.get_text(separator=" ", strip=True) if main else ""

    return {"method": "requests", "url": url, "content": content, "error": None}


def scrape_with_tavily_extract(url: str, api_key: str) -> dict:
    """Use Tavily's extract endpoint for JS-rendered pages."""
    try:
        from tavily import TavilyClient
        client = TavilyClient(api_key=api_key)
        response = client.extract(urls=[url])
        results = response.get("results", [])
        content = results[0].get("raw_content", "") if results else ""
        return {"method": "tavily_extract", "url": url, "content": content, "error": None}
    except Exception as e:
        return {"method": "tavily_extract", "url": url, "content": "", "error": str(e)}


def detect_pricing_page(content: str) -> bool:
    """Return True if content contains recognizable pricing signals."""
    return bool(PRICE_PATTERNS.search(content))


def extract_price_signals(content: str) -> list[str]:
    """Return list of unique price signal matches found in content."""
    matches = PRICE_PATTERNS.findall(content)
    seen: set[str] = set()
    signals: list[str] = []
    for m in matches:
        normalized = m.strip()
        if normalized and normalized.lower() not in seen:
            seen.add(normalized.lower())
            signals.append(normalized)
    return signals[:20]  # cap at 20 to keep JSON clean


def truncate(content: str, max_chars: int = MAX_CONTENT_CHARS) -> tuple[str, bool]:
    if len(content) <= max_chars:
        return content, False
    return content[:max_chars], True


def scrape_competitor(competitor: dict, tavily_api_key: str) -> dict:
    """Full scrape pipeline for one competitor."""
    name = competitor["name"]
    base_url = competitor["url"]
    hint_pricing_url = competitor.get("pricing_url", "")

    print(f"  Scraping: {name} ({base_url})")

    # Step 1: find the pricing URL
    pricing_url = discover_pricing_url(base_url)
    if hint_pricing_url and hint_pricing_url != pricing_url:
        # also try the hinted URL
        try:
            resp = requests.head(hint_pricing_url, headers=HEADERS, timeout=REQUEST_TIMEOUT, allow_redirects=True)
            if resp.status_code == 200:
                pricing_url = hint_pricing_url
        except Exception:
            pass

    # Step 2: try requests first
    result = scrape_with_requests(pricing_url)
    content = result["content"]

    # Step 3: if no pricing signals detected and we have Tavily key, try extract
    if not detect_pricing_page(content) and tavily_api_key:
        print(f"    No pricing signals via requests — trying Tavily extract...")
        fallback = scrape_with_tavily_extract(pricing_url, tavily_api_key)
        if detect_pricing_page(fallback["content"]):
            result = fallback
            content = result["content"]

    content_truncated, was_truncated = truncate(content)
    price_signals = extract_price_signals(content)
    has_pricing = detect_pricing_page(content)

    return {
        "name": name,
        "url": base_url,
        "pricing_url": pricing_url,
        "status": "success" if has_pricing else "no_pricing_found",
        "method": result["method"],
        "content": content_truncated,
        "price_signals": price_signals,
        "scraped_at": datetime.now(timezone.utc).isoformat(),
        "content_truncated": was_truncated,
        "error": result.get("error"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Scrape competitor pricing pages")
    parser.add_argument("--input", default=".tmp/competitors_raw.json")
    parser.add_argument("--output", default=".tmp/pricing_scraped.json")
    args = parser.parse_args()

    if not os.path.exists(args.input):
        print(f"ERROR: {args.input} not found. Run discover_competitors.py first.", file=sys.stderr)
        sys.exit(1)

    tavily_api_key = os.getenv("TAVILY_API_KEY", "")

    with open(args.input) as f:
        raw = json.load(f)

    competitors = raw.get("competitors", [])
    if not competitors:
        print("ERROR: No competitors found in input file.", file=sys.stderr)
        sys.exit(1)

    print(f"Scraping {len(competitors)} competitor(s)...")
    results: list[dict] = []

    for i, competitor in enumerate(competitors):
        result = scrape_competitor(competitor, tavily_api_key)
        results.append(result)
        if result["status"] == "no_pricing_found":
            print(f"    WARNING: No pricing data found for {competitor['name']}")
        if i < len(competitors) - 1:
            time.sleep(DELAY_BETWEEN_REQUESTS)

    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "results": results,
    }

    os.makedirs(os.path.dirname(args.output), exist_ok=True)
    with open(args.output, "w") as f:
        json.dump(output, f, indent=2)

    success_count = sum(1 for r in results if r["status"] == "success")
    print(f"\nScraping complete: {success_count}/{len(results)} competitors had pricing data.")
    print(f"Saved to {args.output}")


if __name__ == "__main__":
    main()
