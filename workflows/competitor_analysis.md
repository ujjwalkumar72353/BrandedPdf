# Workflow: Competitor Analysis → Branded PDF

## Objective

Given a business profile and brand assets, automatically discover top competitors, scrape their pricing pages, synthesize competitive intelligence using Claude, and render a professionally branded PDF report. Designed to run on a recurring schedule (weekly or monthly) with full idempotency.

---

## Required Inputs

Before running, ensure the following are in place:

| Item | Location | Notes |
|---|---|---|
| Business profile | `business_profile.json` | Fill in all fields — especially `industry`, `value_proposition`, and `target_market`. These drive search quality. |
| Brand config | `brand.json` | Hex colors, font names, logo path. |
| Company logo | `assets/logo.png` | PNG, SVG, or JPEG. If missing, PDF renders a text placeholder. |
| Tavily API key | `.env` → `TAVILY_API_KEY` | Get at tavily.com. Used for competitor discovery and JS-page extraction. |
| Anthropic API key | `.env` → `ANTHROPIC_API_KEY` | Used for the analysis synthesis step. |

### `business_profile.json` tips
- `known_competitors`: populate this array `[{"name": "Linear", "url": "https://linear.app"}]` if you already know your competitors. Discovery step will be skipped.
- `max_competitors_to_analyze`: keep at 4–8. Higher values increase scraping time and Claude API cost.
- `industry`: be specific — "B2B SaaS — async project management for engineering teams" beats "software".

### `brand.json` tips
- `font_source: "google"` — WeasyPrint fetches the font via CSS @import at render time (requires internet).
- `font_source: "local"` — font must be installed on the system. Use the exact system font name.
- All hex colors must be 6-digit with `#` prefix (e.g. `#1A2E4A`).

---

## Execution Steps

### Step 1 — Validate prerequisites
The orchestrator (`run_pipeline.py`) checks all required files and env vars before any API call is made. If validation fails, it exits with a clear error message. Fix the issues, then re-run.

### Step 2 — Discover competitors
**Tool:** `tools/discover_competitors.py`
**Output:** `.tmp/competitors_raw.json`

Builds 2–3 targeted Tavily search queries from the business profile. Deduplicates results, filters out review sites, content platforms, and the user's own domain. Attempts to construct pricing URLs by appending `/pricing` to each competitor's base domain.

**Cache behavior:** skipped if `.tmp/competitors_raw.json` is less than 24 hours old. Delete the file to force re-discovery.

**Run manually:**
```bash
python tools/discover_competitors.py
```

### Step 3 — Scrape pricing pages
**Tool:** `tools/scrape_pricing.py`
**Input:** `.tmp/competitors_raw.json`
**Output:** `.tmp/pricing_scraped.json`

For each competitor:
1. Tries common pricing URL patterns (`/pricing`, `/plans`, `/buy`, etc.)
2. Scrapes with `requests` + BeautifulSoup
3. If no pricing signals detected → retries with Tavily Extract (handles JS-rendered pages)
4. Truncates content to 3,000 characters to avoid Claude context overflow
5. 2-second polite delay between requests

**Cache behavior:** skipped if `.tmp/pricing_scraped.json` is less than 24 hours old.

**Run manually:**
```bash
python tools/scrape_pricing.py
```

### Step 4 — Analyze with Claude
**Tool:** `tools/analyze_competitors.py`
**Input:** `.tmp/pricing_scraped.json` + `business_profile.json`
**Output:** `.tmp/analysis_result.json`
**Model:** `claude-opus-4-5`

Sends all scraped competitor data in a single Claude API call. Returns a structured JSON analysis including:
- Executive summary
- Pricing landscape stats (lowest/highest price, dominant model, free tier prevalence)
- Per-competitor breakdown (tiers, models, positioning)
- Gaps and opportunities for your business
- Positioning recommendations
- Data warnings (missing pages, low confidence data, etc.)

**Always re-runs** (not cached) — analysis is cheap relative to its value and should reflect the latest scraped data.

**Run manually:**
```bash
python tools/analyze_competitors.py
```

### Step 5 — Generate branded PDF
**Tool:** `tools/generate_branded_pdf.py`
**Input:** `.tmp/analysis_result.json` + `brand.json`
**Output:** `output/{company}_competitor_analysis_{YYYYMMDD_HHMMSS}.pdf`

Renders `templates/report.html` (Jinja2 template) with brand tokens injected as CSS custom properties. Logo encoded as a base64 data URI for reliable embedding. WeasyPrint converts the HTML/CSS to a print-quality PDF.

**PDF structure:**
- Page 1: Cover (logo, report title, date, competitor count)
- Page 2: Executive summary + pricing landscape stat boxes
- Pages 3–N: Per-competitor deep dive (pricing table, positioning note, confidence indicator)
- Final page: Gaps & opportunities, positioning recommendations, data warnings

**Run manually:**
```bash
python tools/generate_branded_pdf.py
```

### Step 6 — Verify output
The orchestrator confirms the PDF exists in `output/` and is larger than 10KB. A near-zero-byte PDF indicates a silent WeasyPrint rendering failure.

### Step 7 — Notification
On macOS, a system notification fires on success: "Competitor Analysis Complete — report saved to output/".

---

## Full Pipeline Run

```bash
# Run the entire pipeline (recommended)
python tools/run_pipeline.py
```

The orchestrator handles caching, sequencing, error codes, and notifications automatically.

---

## Edge Cases

| Situation | Behavior |
|---|---|
| Competitor has no public pricing page | Marked `status: no_pricing_found`. Claude notes "pricing not publicly available" — report renders with a dashed placeholder box. |
| Pricing page is JS-rendered (Angular/React SPA) | `scrape_pricing.py` retries with Tavily Extract, which renders JS. Logged as `method: tavily_extract`. |
| Tavily returns fewer than 3 competitors | Warning logged. Pipeline continues with what was found. Add `known_competitors` to `business_profile.json` to supplement. |
| Tavily API rate limit (HTTP 429) | `TavilyClient` raises an exception. Pipeline exits with code 2. Wait 60 seconds and re-run, or check API key usage limits. |
| Claude context window exceeded | Won't happen with current setup — each competitor is capped at 3,000 chars, total prompt stays well under 200K tokens for up to 10 competitors. |
| WeasyPrint font not found | Falls back to system sans-serif. PDF renders but uses fallback font. Check `brand.json` font names — use exact Google Fonts names (e.g. `"Inter"`, `"Roboto"`, `"Open Sans"`). |
| Logo file missing | Warning logged. PDF renders with company name text in place of logo. |
| `output/` directory missing | Created automatically by `run_pipeline.py`. |
| Re-running after a PDF failure | Discovery and scraping steps are cached — won't burn API credits. Only the analysis and PDF steps re-run. |
| Competitor changes their pricing | Re-run the full pipeline. Force fresh scraping by deleting `.tmp/pricing_scraped.json` before running. |

---

## Expected Outputs

| File | Description |
|---|---|
| `.tmp/competitors_raw.json` | List of discovered competitors with URLs |
| `.tmp/pricing_scraped.json` | Raw scraped pricing content per competitor |
| `.tmp/analysis_result.json` | Structured Claude analysis (JSON) |
| `output/*.pdf` | Final branded PDF report (timestamped) |

---

## Scheduling (Recurring Reports)

### Option A — cron (simple, may miss if Mac is asleep)

```bash
crontab -e
```

Add one of these lines (use absolute path to your venv Python):

**Weekly — every Monday at 7:00 AM:**
```
0 7 * * 1 /path/to/venv/bin/python /Users/ujjwalkumar4876/Downloads/BrandedPdf/tools/run_pipeline.py >> /Users/ujjwalkumar4876/Downloads/BrandedPdf/.tmp/cron.log 2>&1
```

**Monthly — 1st of every month at 7:00 AM:**
```
0 7 1 * * /path/to/venv/bin/python /Users/ujjwalkumar4876/Downloads/BrandedPdf/tools/run_pipeline.py >> /Users/ujjwalkumar4876/Downloads/BrandedPdf/.tmp/cron.log 2>&1
```

**macOS cron gotchas:**
1. Always use absolute paths (cron runs with a minimal PATH).
2. Grant `cron` Full Disk Access: System Settings → Privacy & Security → Full Disk Access.
3. If the Mac is asleep when cron fires, the job is skipped (not queued).

### Option B — launchd (recommended for laptops — catches missed jobs on wake)

Create `~/Library/LaunchAgents/com.brandedpdf.competitor_analysis.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.brandedpdf.competitor_analysis</string>
  <key>ProgramArguments</key>
  <array>
    <string>/path/to/venv/bin/python</string>
    <string>/Users/ujjwalkumar4876/Downloads/BrandedPdf/tools/run_pipeline.py</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Weekday</key><integer>1</integer>
    <key>Hour</key><integer>7</integer>
    <key>Minute</key><integer>0</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>/Users/ujjwalkumar4876/Downloads/BrandedPdf/.tmp/launchd.log</string>
  <key>StandardErrorPath</key>
  <string>/Users/ujjwalkumar4876/Downloads/BrandedPdf/.tmp/launchd.log</string>
  <key>RunAtLoad</key>
  <false/>
</dict>
</plist>
```

Load it:
```bash
launchctl load ~/Library/LaunchAgents/com.brandedpdf.competitor_analysis.plist
```

---

## First-Time Setup

```bash
# 1. System dependencies (WeasyPrint needs these)
brew install pango libffi cairo gdk-pixbuf

# 2. Python environment
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# 3. Configure
#    - Fill in business_profile.json with your business details
#    - Fill in brand.json with your colors, fonts, company name
#    - Drop your logo at assets/logo.png
#    - Add TAVILY_API_KEY and ANTHROPIC_API_KEY to .env

# 4. Run
python tools/run_pipeline.py
```

---

## Customizing the Report Layout

The entire report design lives in `templates/report.html`. It's a standard HTML/CSS file with Jinja2 templating. To change the layout:
- Edit CSS variables in `brand.json` (colors, fonts) — no HTML changes needed
- Edit `templates/report.html` for structural changes (add sections, change table columns, etc.)
- The template uses WeasyPrint-compatible CSS: `@page` rules for margins, `page-break-inside: avoid` for cards, `position: running()` for the repeating footer

---

## Cost Reference

Approximate per-run cost at 6 competitors:

| Step | Cost |
|---|---|
| Tavily search (3 queries) | ~$0.03 |
| Tavily extract fallback (per JS page) | ~$0.01 each |
| Claude `claude-opus-4-5` analysis | ~$0.05–0.15 |
| WeasyPrint PDF generation | Free (local) |
| **Total** | **~$0.10–0.20/run** |

Monthly schedule: ~$1–2/month. Weekly: ~$4–8/month.
