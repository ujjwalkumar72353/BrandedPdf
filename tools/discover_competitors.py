from __future__ import annotations

"""
Discover top competitors using Tavily search API.
Reads business_profile.json, builds targeted queries, deduplicates results.
Output: .tmp/competitors_raw.json
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

from dotenv import load_dotenv
from tavily import TavilyClient

load_dotenv()


def load_business_profile(profile_path: str = "business_profile.json") -> dict:
    if not os.path.exists(profile_path):
        print(f"ERROR: {profile_path} not found. Fill it in before running.", file=sys.stderr)
        sys.exit(1)
    with open(profile_path) as f:
        return json.load(f)


def build_search_queries(profile: dict) -> list[str]:
    name = profile["business_name"]
    industry = profile["industry"]
    target = profile["target_market"]
    website = profile.get("website_url", "")
    domain = urlparse(website).netloc if website else ""

    queries = [
        f"{name} competitors alternatives site:*.com -site:g2.com -site:capterra.com",
        f"LegalZoom RocketLawyer Avvo alternatives {industry} marketplace pricing",
    ]
    if domain:
        queries.append(f"alternatives to {domain} legal marketplace pricing")

    return queries


def search_tavily(query: str, client: TavilyClient, max_results: int = 6) -> list[dict]:
    try:
        response = client.search(query=query, max_results=max_results, search_depth="basic")
        return response.get("results", [])
    except Exception as e:
        print(f"WARNING: Tavily search failed for query '{query}': {e}", file=sys.stderr)
        return []


def extract_domain(url: str) -> str:
    try:
        parsed = urlparse(url)
        domain = parsed.netloc.lower()
        return domain.removeprefix("www.")
    except Exception:
        return url


def extract_competitors(
    all_results: list[dict],
    business_profile: dict,
    max_competitors: int,
) -> list[dict]:
    own_domain = extract_domain(business_profile.get("website_url", ""))
    seen_domains: set[str] = set()
    competitors: list[dict] = []

    # Check if user pre-seeded known competitors
    for c in business_profile.get("known_competitors", []):
        domain = extract_domain(c.get("url", ""))
        if domain and domain not in seen_domains and domain != own_domain:
            seen_domains.add(domain)
            base_url = c["url"].rstrip("/")
            competitors.append({
                "name": c.get("name", domain),
                "url": base_url,
                "pricing_url": f"{base_url}/pricing",
                "source_query": "known_competitor",
            })

    for result in all_results:
        if len(competitors) >= max_competitors:
            break

        url = result.get("url", "")
        domain = extract_domain(url)
        if not domain or domain == own_domain or domain in seen_domains:
            continue

        # Skip content/blog/news/review/directory sites that aren't products
        skip_keywords = ["reddit", "quora", "medium", "hackernews", "ycombinator",
                         "producthunt", "capterra", "g2.com", "getapp", "trustpilot",
                         "forbes", "techcrunch", "wikipedia", "softwarefinder", "lawnext",
                         "lawlytics", "lawmatics", "connectingjustice", "directory.",
                         "softwareadvice", "gartner", "pcmag", "techradar", "cnet"]
        if any(kw in domain for kw in skip_keywords):
            continue

        # Skip pages that are clearly list/blog posts (title contains "best", "top", "list of")
        title = result.get("title", "").lower()
        if any(kw in title for kw in ["best ", "top ", "list of", " apps for", " tools for", " software for"]):
            continue

        seen_domains.add(domain)
        parsed = urlparse(url)
        base_url = f"{parsed.scheme}://{parsed.netloc}"
        name = result.get("title", domain).split(" - ")[0].split(" | ")[0].strip()

        competitors.append({
            "name": name,
            "url": base_url,
            "pricing_url": f"{base_url}/pricing",
            "source_query": result.get("query", ""),
        })

    return competitors


def save_competitors(competitors: list[dict], output_path: str = ".tmp/competitors_raw.json") -> None:
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(competitors),
        "competitors": competitors,
    }
    with open(output_path, "w") as f:
        json.dump(data, f, indent=2)
    print(f"Saved {len(competitors)} competitors to {output_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Discover competitors via Tavily search")
    parser.add_argument("--profile", default="business_profile.json")
    parser.add_argument("--output", default=".tmp/competitors_raw.json")
    args = parser.parse_args()

    api_key = os.getenv("TAVILY_API_KEY")
    if not api_key:
        print("ERROR: TAVILY_API_KEY not set in .env", file=sys.stderr)
        sys.exit(1)

    profile = load_business_profile(args.profile)
    max_competitors = profile.get("max_competitors_to_analyze", 6)
    client = TavilyClient(api_key=api_key)

    # If user pre-seeded all competitors, skip search
    if len(profile.get("known_competitors", [])) >= max_competitors:
        print("Using known_competitors list — skipping search.")
        competitors = extract_competitors([], profile, max_competitors)
        save_competitors(competitors, args.output)
        return

    queries = build_search_queries(profile)
    all_results: list[dict] = []

    for i, query in enumerate(queries):
        print(f"Searching: {query}")
        results = search_tavily(query, client)
        # Tag each result with its source query for traceability
        for r in results:
            r["query"] = query
        all_results.extend(results)
        if i < len(queries) - 1:
            time.sleep(1)  # polite delay between queries

    competitors = extract_competitors(all_results, profile, max_competitors)

    if len(competitors) < 3:
        print(f"WARNING: Only found {len(competitors)} competitor(s). Consider adding known_competitors to business_profile.json.", file=sys.stderr)

    save_competitors(competitors, args.output)


if __name__ == "__main__":
    main()
