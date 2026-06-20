#!/usr/bin/env python3
"""
CES Power — Weekly Event Lead Generator
Runs 50 targeted web-search queries via the Anthropic API and aggregates
results into a single dated CSV of outdoor events requiring temporary power.

Usage:
    python3 ces_power_leadgen.py

Requirements:
    pip install anthropic
    export ANTHROPIC_API_KEY="sk-ant-..."

Output:
    ces_power_leads_YYYY-MM-DD.csv  (written to current directory)
"""

import anthropic
import csv
import io
import os
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

MODEL = "claude-sonnet-4-6"
MAX_TOKENS = 2048
RATE_LIMIT_DELAY = 2.5          # seconds between API calls (stay under rate limits)
OUTPUT_DIR = Path(".")          # where to write the CSV

CSV_HEADERS = [
    "Show Name",
    "Show Start Date",
    "Show End Date",
    "City",
    "State/Province",
    "Country",
    "Venue",
    "Promoter / Organizer",
    "Key Contact Name",
    "Key Contact Role / Type",
    "Key Contact Email",
    "Key Contact Phone",
    "Estimated or Permitted Attendance",
    "Key Bands / Acts / Headliners / Main Attraction",
    "Source URLs",
]

# ---------------------------------------------------------------------------
# Search query batches
# ---------------------------------------------------------------------------
# 50 queries across 5 categories x 10 geographic/temporal slices.
# Each query is designed to surface a distinct slice of the event universe
# so overlap is minimized and deduplication removes the rest.

QUERIES = [

    # ── MUSIC FESTIVALS ─────────────────────────────────────────────────────
    ("music", "Major outdoor music festivals July August 2026 Southeast US Florida Georgia Tennessee Alabama"),
    ("music", "Major outdoor music festivals July August 2026 Texas Oklahoma Arkansas Louisiana"),
    ("music", "Large outdoor music festivals June July 2026 Midwest Ohio Indiana Michigan Illinois Wisconsin"),
    ("music", "Outdoor music festivals summer 2026 Mountain West Colorado Utah Nevada Arizona New Mexico"),
    ("music", "Major outdoor music festivals summer 2026 Pacific Northwest Washington Oregon"),
    ("music", "Large music festivals summer 2026 California Los Angeles San Francisco Bay Area"),
    ("music", "Outdoor music festivals summer 2026 Northeast New York Pennsylvania New Jersey Massachusetts"),
    ("music", "Music festivals fall 2026 September October United States multi-day outdoor"),
    ("music", "Outdoor music festivals summer 2026 Canada Toronto Montreal Vancouver Calgary"),
    ("music", "EDM electronic music outdoor festivals 2026 United States multi-day camping"),

    # ── SPORTING EVENTS ─────────────────────────────────────────────────────
    ("sports", "PGA Tour golf tournaments hospitality tents 2026 schedule United States"),
    ("sports", "NASCAR Cup Series races 2026 schedule superspeedway oval outdoor events"),
    ("sports", "IndyCar IMSA sports car racing 2026 outdoor events United States Canada"),
    ("sports", "Major marathon races 2026 United States large outdoor events temporary infrastructure"),
    ("sports", "Professional bull riding rodeo events 2026 large outdoor arenas United States"),
    ("sports", "MotoGP Formula 1 racing 2026 United States outdoor broadcast infrastructure"),
    ("sports", "ESPN College GameDay outdoor stadium events 2026 football season"),
    ("sports", "Major triathlon ironman events 2026 United States outdoor temporary power needs"),
    ("sports", "X Games action sports outdoor events 2026 United States"),
    ("sports", "Large outdoor sporting events summer 2026 Canada stadium hospitality"),

    # ── FAIRS & CARNIVALS ───────────────────────────────────────────────────
    ("fairs", "State fair 2026 schedule attendance large outdoor United States Midwest South"),
    ("fairs", "State fair 2026 schedule attendance Northeast Mid-Atlantic United States"),
    ("fairs", "State fair 2026 schedule attendance Western United States Southwest"),
    ("fairs", "Large county fair 2026 multi-day outdoor generator power California Texas Florida"),
    ("fairs", "Air show 2026 schedule United States large outdoor event airshow"),
    ("fairs", "Large rodeo events 2026 United States Houston Calgary Cheyenne outdoor"),
    ("fairs", "Large carnival or midway outdoor events 2026 United States multi-day"),
    ("fairs", "Agricultural fair expo 2026 United States large outdoor multi-day event"),
    ("fairs", "Air show 2026 Canada United States military civilian airshow outdoor"),
    ("fairs", "Large outdoor festival food wine beer 2026 United States multi-day temporary power"),

    # ── BRANDED / CORPORATE / ACTIVATIONS ───────────────────────────────────
    ("branded", "Large outdoor corporate branded activations 2026 United States major cities"),
    ("branded", "NFL Super Bowl surrounding outdoor events activations 2026 temporary infrastructure"),
    ("branded", "NBA All-Star outdoor activations 2026 fan experience temporary power"),
    ("branded", "Outdoor brand activation events 2026 United States stadiums fairgrounds"),
    ("branded", "Large charity outdoor gala fundraiser events 2026 United States tents temporary power"),
    ("branded", "Comic Con fan convention outdoor activations 2026 United States major cities"),
    ("branded", "Large outdoor film or media production events 2026 United States"),
    ("branded", "Major esports gaming outdoor event 2026 United States arena activation"),
    ("branded", "Large outdoor marathon charity run event 2026 United States temporary tents power"),
    ("branded", "Major outdoor food festival culinary event 2026 United States multi-day"),

    # ── EMERGING / REGIONAL / SPECIALTY ─────────────────────────────────────
    ("specialty", "Large outdoor Renaissance faire festival 2026 United States multi-day"),
    ("specialty", "Hot air balloon festival 2026 United States large outdoor event"),
    ("specialty", "Large outdoor craft beer wine festival 2026 United States multi-day"),
    ("specialty", "Outdoor boat show marine event 2026 United States large temporary infrastructure"),
    ("specialty", "Large outdoor cultural heritage festival 2026 United States multi-day"),
    ("specialty", "Outdoor car show auto event 2026 United States large fairgrounds"),
    ("specialty", "Large outdoor fireworks display event 2026 United States fourth of july multi-day"),
    ("specialty", "Outdoor film festival 2026 United States large temporary infrastructure"),
    ("specialty", "Large outdoor religious gathering rally 2026 United States"),
    ("specialty", "Large outdoor trade show exhibition 2026 United States tents temporary power"),
]

# ---------------------------------------------------------------------------
# System prompt
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """You are a senior lead generation researcher for CES Power, a temporary power services company that supplies generators and power distribution to large outdoor events across the United States and Canada.

Your task: Given a search topic, use web search to find real, verified upcoming outdoor events that are likely to need temporary power solutions. Return results as a clean CSV only.

RULES:
- Only return events with start dates from today through 12 months from now.
- Only use public, verifiable sources. Include at least one real URL per event.
- Do NOT invent or fabricate any detail. If you cannot find a field, leave it blank.
- Never fabricate contact names, emails, or phone numbers.
- Aim for 10-20 events per response. More is better.
- Sort by event start date ascending.

CSV FORMAT — return ONLY a fenced CSV block, no preamble, no commentary:
```csv
Show Name,Show Start Date,Show End Date,City,State/Province,Country,Venue,Promoter / Organizer,Key Contact Name,Key Contact Role / Type,Key Contact Email,Key Contact Phone,Estimated or Permitted Attendance,Key Bands / Acts / Headliners / Main Attraction,Source URLs
```

FIELD RULES:
- Show Start Date / End Date: use MM/DD/YYYY format
- Source URLs: separate multiple URLs with | character
- Wrap any field containing commas in double quotes
- If a field is unknown, leave it empty (two consecutive commas)
- Country: use "USA" or "Canada"
- Attendance: numeric estimate only, no commas (e.g. 50000)

CONTACTS:
- Prefer named individuals with role + email from event/venue/promoter pages
- If no named contact, use best generic contact (events@venue.com, info@promoter.com)
- Label Key Contact Role / Type clearly (e.g. "Festival – Production", "Venue – Events Office")

Required fields to include a row: Show Name, at least one of (City+State or Venue), Source URLs."""

# ---------------------------------------------------------------------------
# Core functions
# ---------------------------------------------------------------------------

def extract_csv_block(text: str) -> str | None:
    """Extract the CSV content from a fenced code block."""
    match = re.search(r"```(?:csv)?\n(.*?)```", text, re.DOTALL)
    if match:
        return match.group(1).strip()
    # Fallback: look for header line
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.strip().startswith("Show Name,") or line.strip().startswith('"Show Name"'):
            return "\n".join(lines[i:]).strip()
    return None


def parse_csv_block(csv_text: str) -> list[dict]:
    """Parse a CSV string into a list of dicts, tolerating minor formatting issues."""
    rows = []
    try:
        reader = csv.DictReader(io.StringIO(csv_text))
        for row in reader:
            # Normalize keys — strip whitespace
            clean = {k.strip(): v.strip() if v else "" for k, v in row.items()}
            # Must have Show Name and at least one location indicator or Source URLs
            name = clean.get("Show Name", "").strip()
            source = clean.get("Source URLs", "").strip()
            city = clean.get("City", "").strip()
            venue = clean.get("Venue", "").strip()
            if name and source and (city or venue):
                rows.append(clean)
    except Exception as e:
        print(f"      ⚠ CSV parse error: {e}")
    return rows


def normalize_date(date_str: str) -> tuple[datetime | None, str]:
    """Try to parse a date string; return (datetime, original_string)."""
    if not date_str:
        return None, ""
    formats = ["%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d", "%B %d, %Y", "%b %d, %Y",
               "%d/%m/%Y", "%m-%d-%Y"]
    for fmt in formats:
        try:
            return datetime.strptime(date_str.strip(), fmt), date_str.strip()
        except ValueError:
            continue
    return None, date_str.strip()


def dedup_key(row: dict) -> str:
    """Generate a deduplication key from show name + city."""
    name = re.sub(r"\s+", " ", row.get("Show Name", "").lower().strip())
    city = re.sub(r"\s+", " ", row.get("City", "").lower().strip())
    return f"{name}||{city}"


def run_search_query(client: anthropic.Anthropic, category: str, query: str, query_num: int, total: int) -> list[dict]:
    """Run a single search query and return parsed rows."""
    print(f"  [{query_num:02d}/{total}] ({category}) {query[:80]}…")

    try:
        response = client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            tools=[{"type": "web_search_20250305", "name": "web_search"}],
            messages=[
                {
                    "role": "user",
                    "content": f"Find outdoor events needing temporary power for this search: {query}\n\nToday's date: {date.today().strftime('%B %d, %Y')}. Return only events within the next 12 months.",
                }
            ],
        )

        # Extract text from all content blocks
        full_text = ""
        for block in response.content:
            if hasattr(block, "text"):
                full_text += block.text

        csv_block = extract_csv_block(full_text)
        if not csv_block:
            print(f"      ⚠ No CSV block found in response")
            return []

        rows = parse_csv_block(csv_block)
        print(f"      ✓ {len(rows)} events extracted")
        return rows

    except anthropic.RateLimitError:
        print(f"      ⏳ Rate limited — waiting 30s…")
        time.sleep(30)
        return []
    except anthropic.APIError as e:
        print(f"      ✗ API error: {e}")
        return []
    except Exception as e:
        print(f"      ✗ Unexpected error: {e}")
        return []


def write_csv(rows: list[dict], output_path: Path) -> None:
    """Write final sorted, deduplicated rows to CSV."""
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_HEADERS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            # Fill in any missing headers with empty string
            clean_row = {h: row.get(h, "") for h in CSV_HEADERS}
            writer.writerow(clean_row)


def sort_rows(rows: list[dict]) -> list[dict]:
    """Sort rows by Show Start Date ascending; undated rows go to end."""
    def sort_key(row):
        dt, _ = normalize_date(row.get("Show Start Date", ""))
        return dt or datetime(9999, 12, 31)
    return sorted(rows, key=sort_key)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    print("=" * 65)
    print("  CES Power — Weekly Event Lead Generator")
    print(f"  Run date: {date.today().strftime('%A, %B %d, %Y')}")
    print("=" * 65)

    # Validate API key
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        print("\n❌  ANTHROPIC_API_KEY environment variable not set.")
        print("    Export it before running:")
        print("    export ANTHROPIC_API_KEY='sk-ant-...'")
        sys.exit(1)

    client = anthropic.Anthropic(api_key=api_key)

    all_rows: list[dict] = []
    seen_keys: set[str] = set()
    total_queries = len(QUERIES)
    total_raw = 0
    total_dupes = 0

    print(f"\nRunning {total_queries} search queries…\n")

    for i, (category, query) in enumerate(QUERIES, start=1):
        rows = run_search_query(client, category, query, i, total_queries)
        total_raw += len(rows)

        for row in rows:
            key = dedup_key(row)
            if key not in seen_keys:
                seen_keys.add(key)
                all_rows.append(row)
            else:
                total_dupes += 1

        # Respect rate limits between calls
        if i < total_queries:
            time.sleep(RATE_LIMIT_DELAY)

    # Sort and write
    print(f"\n{'─' * 65}")
    print(f"  Raw events collected : {total_raw}")
    print(f"  Duplicates removed   : {total_dupes}")
    print(f"  Unique events        : {len(all_rows)}")

    sorted_rows = sort_rows(all_rows)

    output_filename = f"ces_power_leads_{date.today().isoformat()}.csv"
    output_path = OUTPUT_DIR / output_filename
    write_csv(sorted_rows, output_path)

    print(f"  Output written to    : {output_path.resolve()}")
    print(f"{'─' * 65}\n")
    print("✅  Done. Open the CSV in Excel or import into your CRM.")
    print()


if __name__ == "__main__":
    main()
