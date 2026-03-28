from __future__ import annotations

"""
Generate a branded PDF from competitor analysis results.
Reads .tmp/analysis_result.json + brand.json.
Renders templates/report.html via Jinja2 → WeasyPrint → PDF.
Output: output/{company}_competitor_analysis_{timestamp}.pdf
"""

import argparse
import base64
import json
import mimetypes
import os
import re
import sys
from datetime import datetime, timezone

from dotenv import load_dotenv
from jinja2 import Environment, FileSystemLoader
from weasyprint import HTML

load_dotenv()


def load_analysis(path: str = ".tmp/analysis_result.json") -> dict:
    if not os.path.exists(path):
        print(f"ERROR: {path} not found. Run analyze_competitors.py first.", file=sys.stderr)
        sys.exit(1)
    with open(path) as f:
        return json.load(f)


def load_brand_config(path: str = "brand.json") -> dict:
    if not os.path.exists(path):
        print(f"ERROR: {path} not found.", file=sys.stderr)
        sys.exit(1)
    with open(path) as f:
        return json.load(f)


def encode_logo_base64(logo_path: str) -> str | None:
    """Encode logo file as a base64 data URI. Returns None if file missing."""
    if not logo_path or not os.path.exists(logo_path):
        print(f"WARNING: Logo not found at '{logo_path}'. Rendering without logo.", file=sys.stderr)
        return None

    mime, _ = mimetypes.guess_type(logo_path)
    if not mime:
        ext = os.path.splitext(logo_path)[1].lower()
        mime = {"png": "image/png", "svg": "image/svg+xml", "jpg": "image/jpeg",
                "jpeg": "image/jpeg", "gif": "image/gif"}.get(ext.lstrip("."), "image/png")

    with open(logo_path, "rb") as f:
        data = base64.b64encode(f.read()).decode("utf-8")

    return f"data:{mime};base64,{data}"


def build_css_variables(brand: dict) -> str:
    """Generate CSS :root block from brand config."""
    heading_font = brand.get("heading_font", "sans-serif")
    body_font = brand.get("body_font", "sans-serif")

    return f""":root {{
  --primary:      {brand.get("primary_color", "#1A2E4A")};
  --secondary:    {brand.get("secondary_color", "#00A8E8")};
  --accent:       {brand.get("accent_color", "#F5A623")};
  --bg:           {brand.get("background_color", "#FFFFFF")};
  --text:         {brand.get("text_color", "#2C2C2C")};
  --heading-font: '{heading_font}', sans-serif;
  --body-font:    '{body_font}', sans-serif;
}}"""


def render_html_template(
    analysis: dict,
    brand: dict,
    logo_data_uri: str | None,
    template_path: str = "templates/report.html",
) -> str:
    template_dir = os.path.dirname(os.path.abspath(template_path))
    template_name = os.path.basename(template_path)

    env = Environment(loader=FileSystemLoader(template_dir), autoescape=True)
    template = env.get_template(template_name)

    css_variables = build_css_variables(brand)

    return template.render(
        analysis=analysis,
        brand=brand,
        logo_data_uri=logo_data_uri,
        css_variables=css_variables,
    )


def build_output_filename(business_name: str, output_dir: str = "output") -> str:
    slug = re.sub(r"[^\w]+", "_", business_name.lower()).strip("_")
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    filename = f"{slug}_competitor_analysis_{timestamp}.pdf"
    return os.path.join(output_dir, filename)


def generate_pdf(html_content: str, output_path: str) -> str:
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    # base_url=os.getcwd() lets WeasyPrint resolve any relative asset paths
    HTML(string=html_content, base_url=os.getcwd()).write_pdf(output_path)
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate branded PDF from analysis JSON")
    parser.add_argument("--analysis", default=".tmp/analysis_result.json")
    parser.add_argument("--brand", default="brand.json")
    parser.add_argument("--template", default="templates/report.html")
    parser.add_argument("--output-dir", default="output")
    args = parser.parse_args()

    analysis = load_analysis(args.analysis)
    brand = load_brand_config(args.brand)

    logo_data_uri = encode_logo_base64(brand.get("logo_path", ""))

    print("Rendering HTML template...")
    html_content = render_html_template(analysis, brand, logo_data_uri, args.template)

    output_path = build_output_filename(analysis.get("business_name", "company"), args.output_dir)

    print(f"Generating PDF: {output_path}")
    generate_pdf(html_content, output_path)

    # Verify
    size_kb = os.path.getsize(output_path) / 1024
    if size_kb < 10:
        print(f"WARNING: PDF is suspiciously small ({size_kb:.1f}KB) — check for rendering errors.", file=sys.stderr)
    else:
        print(f"PDF generated successfully: {output_path} ({size_kb:.0f}KB)")


if __name__ == "__main__":
    main()
