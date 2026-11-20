#!/usr/bin/env python3
"""scripts/spec_cite.py: Citations extractor from authoritative ingested ICD text and index.
Given a specification name and a regex pattern, prints every match with:
- PDF page number (from real form-feed breaks)
- Nearest preceding section heading (verified against text and section index)
- 200-character context window around the match
Stdlib-only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


def find_nearest_heading(page_text: str, match_pos: int, page_num: int, index_entries: list[dict]) -> tuple[str, str]:
    """Finds the nearest preceding section heading line before match_pos on page_num.
    Returns (section_id, heading_text).
    """
    # 1. Look backwards on the current page for an explicit heading pattern
    pre_text = page_text[:match_pos]
    lines = pre_text.splitlines()

    # Regex for numbered section heading: e.g. "5 IRNSS DATA STRUCTURE", "5.2 FEC ENCODING", "20.3.3.2 Handover Word (HOW)"
    # Section numbers are 1-2 digits per level, up to 5 levels (e.g. 1 to 30.3.3.2.1)
    heading_re = re.compile(r"^\s*([1-9]\d?(?:\.\d{1,3}){0,4})\s+([A-Z][A-Za-z0-9\-_\s,\.\(\)/]{2,80})$")

    for line in reversed(lines):
        line_clean = line.strip()
        m = heading_re.match(line_clean)
        if m:
            sec_num = m.group(1)
            title = m.group(2).strip()
            # Ignore false matches like dates or single numbers
            if not sec_num.endswith(".") and len(title) > 2 and not line_clean.startswith("Table") and not line_clean.startswith("Figure"):
                return sec_num, line_clean

    # 2. If no heading line on current page before match_pos, search the section index
    # Find all index entries at or before page_num
    candidate = None
    for entry in index_entries:
        if entry.get("page", 0) < page_num:
            candidate = entry
        elif entry.get("page", 0) == page_num:
            # Check if this heading appears before match_pos
            h_line = f"{entry.get('section', '')} {entry.get('title', '')}".strip()
            pos = page_text.find(entry.get("section", "___"))
            if pos != -1 and pos < match_pos:
                candidate = entry
            elif candidate is None:
                candidate = entry
        elif entry.get("page", 0) > page_num:
            break

    if candidate:
        return candidate.get("section", ""), f"{candidate.get('section', '')} {candidate.get('title', '')}".strip()

    return "Unknown", "Unknown Section"


def cite_spec(spec_name: str, pattern: str, specs_dir: Path | str = "specs", max_matches: int = 50) -> list[dict]:
    """Searches spec text for regex pattern and yields matches with page and heading."""
    s_dir = Path(specs_dir)
    # Resolve spec file
    if spec_name.endswith(".txt"):
        spec_path = Path(spec_name)
    else:
        spec_path = s_dir / f"{spec_name}.txt"

    if not spec_path.is_file():
        raise FileNotFoundError(f"Spec file not found: {spec_path}")

    # Resolve index file
    index_path = spec_path.with_name(spec_path.stem + ".index.json")
    index_entries = []
    if index_path.is_file():
        try:
            index_entries = json.loads(index_path.read_text(encoding="utf-8"))
        except Exception:
            index_entries = []

    content = spec_path.read_text(encoding="utf-8")
    pages = content.split("\x0c")

    regex = re.compile(pattern, re.IGNORECASE)
    results = []

    for page_num, page in enumerate(pages, 1):
        for m in regex.finditer(page):
            start_idx = m.start()
            end_idx = m.end()

            # Nearest preceding heading
            sec_num, heading_line = find_nearest_heading(page, start_idx, page_num, index_entries)

            # 200-char context window
            ctx_start = max(0, start_idx - 100)
            ctx_end = min(len(page), end_idx + 100)
            context = page[ctx_start:ctx_end].replace("\n", " ").replace("\r", " ").strip()
            # Collapse whitespace
            context = re.sub(r"\s+", " ", context)

            match_info = {
                "spec": spec_path.stem,
                "page": page_num,
                "section": sec_num,
                "heading": heading_line,
                "match": m.group(0),
                "context": context
            }
            results.append(match_info)
            if len(results) >= max_matches:
                return results

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Find authoritative citations in ingested ICD specifications.")
    parser.add_argument("spec", help="Specification name (e.g. IS-GPS-200N, IRNSS-SPS-ICD)")
    parser.add_argument("pattern", help="Regex pattern to search for (e.g. '25 bps', 'rate-1/2', '-158.5')")
    parser.add_argument("--specs-dir", default="specs", help="Directory containing specs")
    parser.add_argument("--max", type=int, default=20, help="Maximum matches to return")
    args = parser.parse_args()

    try:
        matches = cite_spec(args.spec, args.pattern, specs_dir=args.specs_dir, max_matches=args.max)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    if not matches:
        print(f"No matches found for pattern '{args.pattern}' in spec '{args.spec}'.")
        return 1

    print(f"Found {len(matches)} citation(s) for '{args.pattern}' in '{args.spec}':\n")
    for idx, m in enumerate(matches, 1):
        print(f"[{idx}] Page {m['page']} | Section {m['section']} | Heading: {m['heading']}")
        print(f"    Match:   {m['match']!r}")
        print(f"    Context: {m['context']}")
        print("-" * 70)

    return 0


if __name__ == "__main__":
    sys.exit(main())
