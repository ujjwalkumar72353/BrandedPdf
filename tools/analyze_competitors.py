from __future__ import annotations

"""
Analyze scraped competitor pricing data using OpenAI API.
Reads .tmp/pricing_scraped.json + business_profile.json.
Outputs structured analysis to .tmp/analysis_result.json.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone

from openai import OpenAI
from dotenv import load_dotenv

load_dotenv()

MODEL = "gpt-4o"
MAX_TOKENS = 4096


def load_scraped_data(path: str = ".tmp/pricing_scraped.json") -> dict:
    if not os.path.exists(path):
        print(f"ERROR: {path} not found. Run scrape_pricing.py first.", file=sys.stderr)
        sys.exit(1)
    with open(path) as f:
        return json.load(f)


def load_business_profile(path: str = "business_profile.json") -> dict:
    if not os.path.exists(path):
        print(f"ERROR: {path} not found.", file=sys.stderr)
        sys.exit(1)
    with open(path) as f:
        return json.load(f)


def build_analysis_prompt(scraped_data: dict, profile: dict) -> str:
    business_name = profile["business_name"]
    industry = profile["industry"]
    value_prop = profile["value_proposition"]
    target_market = profile["target_market"]
    description = profile["description"]

    competitors_block = ""
    for r in scraped_data["results"]:
        if r["status"] == "no_pricing_found":
            competitors_block += f"\n### {r['name']} ({r['url']})\nStatus: Pricing not publicly available.\n"
        else:
            truncation_note = " [content truncated]" if r.get("content_truncated") else ""
            competitors_block += (
                f"\n### {r['name']} ({r['pricing_url']})\n"
                f"Price signals detected: {', '.join(r['price_signals']) if r['price_signals'] else 'none'}\n"
                f"Page content{truncation_note}:\n{r['content']}\n"
            )

    now = datetime.now(timezone.utc)
    report_period = now.strftime("%B %Y")

    output_schema = """{
  "executive_summary": "2-3 sentences summarizing the competitive pricing landscape",
  "pricing_landscape": {
    "lowest_entry_price": "e.g. $0 (freemium) or $X/user/month",
    "highest_entry_price": "e.g. $X/user/month",
    "dominant_model": "e.g. per-seat SaaS, usage-based, flat-rate",
    "free_tier_prevalence": "e.g. 4 of 6 competitors offer free tiers"
  },
  "competitors": [
    {
      "name": "Competitor Name",
      "pricing_url": "https://...",
      "tiers": [
        {
          "name": "Free",
          "price": "$0",
          "price_per": "up to 250 members",
          "key_features": ["Feature 1", "Feature 2"]
        }
      ],
      "free_trial": true,
      "free_tier": false,
      "pricing_model": "e.g. freemium + per-seat",
      "annual_discount": "e.g. 20% or unknown",
      "enterprise_pricing": "e.g. contact sales or $X/user/month",
      "positioning_note": "1-2 sentences on how they position themselves in pricing/messaging",
      "pricing_transparency": "high | medium | low | none",
      "data_confidence": "high | medium | low"
    }
  ],
  "gaps_and_opportunities": [
    "Specific gap or opportunity identified from the competitive landscape"
  ],
  "positioning_recommendations": [
    "Specific recommendation for how the business should position or price relative to competitors"
  ],
  "data_warnings": [
    "Any caveats about data quality, JS-rendered pages, missing pricing, etc."
  ]
}"""

    return f"""You are a senior competitive analyst. Analyze the following competitor pricing data for {business_name} and return a structured JSON report.

## Business Context
- **Company**: {business_name}
- **Industry**: {industry}
- **Description**: {description}
- **Value Proposition**: {value_prop}
- **Target Market**: {target_market}
- **Report Period**: {report_period}

## Competitor Pricing Data
{competitors_block}

## Instructions
1. Analyze all competitor pricing data above.
2. For competitors with "Pricing not publicly available", set data_confidence to "low" and note it in data_warnings.
3. Extract pricing tiers where possible. If exact pricing is ambiguous, use your best interpretation from the signals and note confidence accordingly.
4. Identify gaps and opportunities specific to {business_name}'s positioning and target market.
5. Make positioning recommendations that are actionable and grounded in the data.

Return ONLY a valid JSON object matching this exact schema — no markdown, no explanation, no text before or after the JSON:

{output_schema}"""


def call_openai_api(prompt: str, api_key: str) -> str:
    client = OpenAI(api_key=api_key)
    response = client.chat.completions.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        messages=[{"role": "user", "content": prompt}],
        response_format={"type": "json_object"},
    )
    return response.choices[0].message.content


def parse_analysis_response(raw: str) -> dict:
    """Extract and parse JSON from Claude's response."""
    # Strip markdown code fences if present
    cleaned = re.sub(r"^```(?:json)?\s*", "", raw.strip(), flags=re.MULTILINE)
    cleaned = re.sub(r"\s*```$", "", cleaned.strip(), flags=re.MULTILINE)

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Try to extract the JSON object via regex as last resort
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise ValueError(f"Could not parse JSON from Claude response:\n{raw[:500]}")


def save_analysis(analysis: dict, profile: dict, output_path: str) -> None:
    now = datetime.now(timezone.utc)
    output = {
        "generated_at": now.isoformat(),
        "business_name": profile["business_name"],
        "report_period": now.strftime("%B %Y"),
        **analysis,
    }
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w") as f:
        json.dump(output, f, indent=2)
    print(f"Analysis saved to {output_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze competitor pricing with Claude")
    parser.add_argument("--scraped", default=".tmp/pricing_scraped.json")
    parser.add_argument("--profile", default="business_profile.json")
    parser.add_argument("--output", default=".tmp/analysis_result.json")
    args = parser.parse_args()

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        print("ERROR: OPENAI_API_KEY not set in .env", file=sys.stderr)
        sys.exit(1)

    scraped_data = load_scraped_data(args.scraped)
    profile = load_business_profile(args.profile)

    print(f"Analyzing {len(scraped_data['results'])} competitor(s) with OpenAI ({MODEL})...")
    prompt = build_analysis_prompt(scraped_data, profile)

    print("Calling OpenAI API...")
    raw_response = call_openai_api(prompt, api_key)

    print("Parsing response...")
    analysis = parse_analysis_response(raw_response)

    save_analysis(analysis, profile, args.output)
    print(f"Found {len(analysis.get('competitors', []))} competitors analyzed.")
    print(f"Gaps identified: {len(analysis.get('gaps_and_opportunities', []))}")
    print(f"Recommendations: {len(analysis.get('positioning_recommendations', []))}")


if __name__ == "__main__":
    main()
