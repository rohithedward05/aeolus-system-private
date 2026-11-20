"""Specification ingestion, PDF conversion, section indexing, and integrity verification.
Converts real ICD PDFs via pdftotext -layout, preserves real page boundaries (form feed),
builds section indexes for semantic retrieval, flags tables for manual spot-checks,
and stores sha256 + page count metadata.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

MIN_SPEC_BYTES = 20_000  # Stubs under 20 KB are rejected

COMMON_PDFTOTEXT_PATHS = [
    r"C:\Program Files\Git\ucrt64\bin\pdftotext.exe",
    r"C:\Program Files\Git\mingw64\bin\pdftotext.exe",
    r"C:\Program Files\poppler\bin\pdftotext.exe",
    r"C:\Program Files (x86)\poppler\bin\pdftotext.exe",
    r"C:\tools\poppler\bin\pdftotext.exe",
    r"C:\ProgramData\chocolatey\bin\pdftotext.exe",
]


def find_pdftotext() -> str | None:
    """Finds pdftotext executable from PATH or common installation locations."""
    which = shutil.which("pdftotext")
    if which:
        return which
    for p in COMMON_PDFTOTEXT_PATHS:
        if os.path.isfile(p):
            return p
    return None


def is_valid_spec_file(path: Path | str, allow_demo_excerpt: bool = False) -> bool:
    """Returns True only if file exists and meets the minimum 20 KB specification size,
    or is an explicit demo excerpt when allowed."""
    p = Path(path)
    if not p.is_file():
        return False
    if allow_demo_excerpt and p.name.endswith("-excerpt.txt"):
        return True
    try:
        return p.stat().st_size >= MIN_SPEC_BYTES
    except OSError:
        return False


def get_pdf_page_count(data: bytes) -> int:
    """Determines exact page count from PDF binary structure."""
    pages = list(re.finditer(rb"/Type\s*/Page\b", data))
    if pages:
        return len(pages)
    m = re.findall(rb"/Type\s*/Pages\b.*?/Count\s+(\d+)", data, re.S)
    if m:
        return max(int(c) for c in m)
    return 0


def build_section_index(spec_name: str, pages_text: list[str]) -> list[dict]:
    """Builds a structured index of sections and tables with page numbers and keywords,
    marking sections whose text contains lost symbols (U+FFFD) or equations as symbols_lost
    with a count of lost characters."""
    sec_regex = re.compile(
        r"^(?:(?:SECTION\s+)?([0-9]+(?:\.[0-9]+)+)\s+([A-Z0-9].*)|(Table\s+[0-9]+-[A-Za-z0-9]+)\.?\s*(.*))$",
        re.MULTILINE
    )

    headings = []
    for page_idx, page_text in enumerate(pages_text, 1):
        m_page = re.search(r"---\s*Page\s+(\d+)\s+of", page_text, re.I)
        actual_page = int(m_page.group(1)) if m_page else page_idx
        for line_idx, line in enumerate(page_text.splitlines()):
            line_str = line.strip()
            m = sec_regex.match(line_str)
            if m:
                sec_id = m.group(1) or m.group(3)
                title = (m.group(2) or m.group(4) or "").strip()
                title = re.sub(r"\s+\.+$", "", title).strip()
                if sec_id and title:
                    headings.append((page_idx, actual_page, line_idx, sec_id, title))

    index = []
    seen = set()
    for i, (p_idx, act_page, l_idx, sec_id, title) in enumerate(headings):
        key = (sec_id, act_page)
        if key in seen:
            continue
        seen.add(key)

        # Slice section text until next heading across pages
        sec_lines = []
        if i + 1 < len(headings):
            next_p_idx, _, next_l_idx, _, _ = headings[i + 1]
        else:
            next_p_idx = len(pages_text)
            next_l_idx = len(pages_text[-1].splitlines()) if pages_text else 0

        for curr_p in range(p_idx, next_p_idx + 1):
            if curr_p > len(pages_text):
                break
            p_lines = pages_text[curr_p - 1].splitlines()
            start_l = l_idx if curr_p == p_idx else 0
            end_l = next_l_idx if curr_p == next_p_idx else len(p_lines)
            for line in p_lines[start_l:end_l]:
                line_stripped = line.strip()
                if line_stripped.startswith("--- Page ") or "Indian Space Research" in line:
                    continue
                sec_lines.append(line)

        sec_text = "\n".join(sec_lines)
        lost_count = sec_text.count("\ufffd") + sum(1 for ch in sec_text if "\ue000" <= ch <= "\uf8ff")

        # Detect equations
        has_eq = False
        clean_text = sec_text
        if re.search(r"(?:\.{3,}\s*\([A-Za-z0-9\-]+\)|\n\s*\([A-Za-z0-9\-]+\)\s*$)", clean_text, re.M):
            has_eq = True
        elif any(
            re.search(r"^\s*[a-zA-Z_][a-zA-Z0-9_\.]*\s*=\s*[^=]+", l)
            and any(op in l for op in ["+", "-", "*", "/", "^", "cos", "sin", "tan", "sqrt", "10-", "101", "modulo"])
            for l in clean_text.splitlines()
        ):
            has_eq = True
        elif re.search(r"\b(?:equation|equations|user algorithm|user equations)\b", clean_text, re.I) and "=" in clean_text:
            has_eq = True

        symbols_lost = bool((lost_count > 0) or has_eq)
        kw = set(re.findall(r"\b[a-zA-Z0-9_]{3,}\b", (sec_id + " " + title).lower()))
        index.append({
            "spec": spec_name,
            "section": sec_id,
            "title": title,
            "page": act_page,
            "keywords": sorted(kw),
            "symbols_lost": symbols_lost,
            "lost_count": lost_count,
        })
    return index


def _convert_pdf_pdftotext(source: Path) -> tuple[int, str, list[str]]:
    """Convert PDF using pdftotext -layout, preserving real page breaks."""
    pdftotext_bin = find_pdftotext()
    if not pdftotext_bin:
        raise RuntimeError(
            "pdftotext executable is missing. Pure-Python guessing is disabled because it corrupts specification text.\n"
            "Please install poppler:\n"
            "  Windows: winget install poppler  OR  choco install poppler\n"
            "  Linux:   sudo apt-get install poppler-utils"
        )

    try:
        proc = subprocess.run([pdftotext_bin, "-layout", "-enc", "UTF-8", str(source), "-"],
                              capture_output=True, check=True)
        raw_text = proc.stdout.decode("utf-8", errors="strict")
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f"pdftotext execution failed: {e}")

    pages = raw_text.split("\x0c")
    if pages and not pages[-1].strip():
        pages.pop()

    page_count = len(pages)
    formatted_pages = []
    for p_num, p_text in enumerate(pages, 1):
        formatted_pages.append(f"--- Page {p_num} of {page_count} ---\n{p_text}")

    full_text = "\x0c".join(formatted_pages)
    return page_count, full_text, pages


def add_spec(source_path: str | Path, name: str, dest_dir: str | Path) -> dict:
    """Ingest a PDF or text specification into destination specs folder.
    Validates against NUL bytes and control character corruption, checks page count,
    indexes section anchors and Known Answer Test tables, and writes metadata.
    """
    src = Path(source_path).resolve()
    dst = Path(dest_dir).resolve()
    dst.mkdir(parents=True, exist_ok=True)

    if not src.is_file():
        raise FileNotFoundError(f"Specification source not found: {src}")

    data = src.read_bytes()
    is_pdf = (src.suffix.lower() == ".pdf")

    if is_pdf:
        sha256 = hashlib.sha256(data).hexdigest()
        pdf_page_count = get_pdf_page_count(data)
        page_count, content, raw_pages = _convert_pdf_pdftotext(src)
        if pdf_page_count > 0 and abs(page_count - pdf_page_count) > 2:
            raise ValueError(
                f"Specification conversion rejected: text page count ({page_count}) "
                f"does not match PDF page count ({pdf_page_count})"
            )
    else:
        content = src.read_text(encoding="utf-8", errors="replace")
        # Normalize text to LF so sha256 is deterministic across platforms
        sha256 = hashlib.sha256(content.replace("\r\n", "\n").encode("utf-8")).hexdigest()
        raw_pages = content.split("\x0c") if "\x0c" in content else content.split("--- Page ")
        page_count = max(len(raw_pages), 1)

    # Validation: reject output containing NUL bytes
    nul_count = content.count("\x00")
    if nul_count > 0:
        raise ValueError(f"Specification conversion corrupted: output contains {nul_count} NUL bytes")

    # Validation: check non-text control characters
    non_text = sum(1 for ch in content if ord(ch) < 32 and ch not in "\r\n\t\x0c")
    non_text_pct = (non_text / len(content) * 100) if len(content) > 0 else 0.0
    if non_text_pct > 5.0:
        raise ValueError(
            f"Specification conversion rejected: non-text character ratio is {non_text_pct:.2f}% (> 5%)"
        )

    # Post-process: ensure table spot-checks exist
    processed_pages = []
    for page in raw_pages:
        lines = []
        for line in page.splitlines():
            if re.search(r"\b(table\s+\d+|table\s+[0-9IVX]+-[0-9A-Za-z]+)\b", line, re.I) and "TABLE SPOT-CHECK" not in line:
                lines.append(f"[TABLE SPOT-CHECK REQUIRED: {line.strip()}]")
            lines.append(line)
        processed_pages.append("\n".join(lines))

    # Re-assemble formatted pages
    out_pages = []
    for p_num, p_text in enumerate(processed_pages, 1):
        if not p_text.startswith(f"--- Page {p_num}"):
            out_pages.append(f"--- Page {p_num} of {page_count} ---\n{p_text}")
        else:
            out_pages.append(p_text)
    full_processed_text = "\x0c".join(out_pages)

    # Build section index
    sec_index = build_section_index(name, processed_pages)

    out_txt = dst / f"{name}.txt"
    out_meta = dst / f"{name}.meta.json"
    out_idx = dst / f"{name}.index.json"

    out_txt.write_text(full_processed_text, encoding="utf-8", newline="\n")
    out_idx.write_text(json.dumps(sec_index, indent=2) + "\n", encoding="utf-8", newline="\n")

    meta = {
        "name": name,
        "source": str(src),
        "sha256": sha256,
        "page_count": page_count,
        "size_bytes": len(full_processed_text.encode("utf-8")),
        "original_bytes": len(data),
        "nul_count": nul_count,
        "non_text_pct": round(non_text_pct, 4),
        "sections_indexed": len(sec_index),
    }
    out_meta.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8", newline="\n")
    return meta


TABLE_MISALIGNED_MARKER = "[TABLE: layout may be misaligned, do not map rows to columns without a second source]"
FLAGGED_TABLES = ("Table 3-Ia", "Table 3-Ib", "Table 3-IIa", "Table 3-IIb")


def wrap_flagged_table(text: str, section: str = "") -> str:
    """Wraps text from a flagged misaligned table with a visible warning marker."""
    flagged = (
        any(ft.lower() in section.lower() or ft.lower() in text.lower() for ft in FLAGGED_TABLES)
        or section.lower().startswith("table")
        or "[table spot-check required:" in text.lower()
    )
    if flagged and TABLE_MISALIGNED_MARKER not in text:
        return f"{TABLE_MISALIGNED_MARKER}\n{text}\n{TABLE_MISALIGNED_MARKER}"
    return text


def generate_ca_chips(tap1: int, tap2: int, num_chips: int = 10) -> list[int]:
    """Generate C/A code chips using 10-stage G1 and G2 LFSRs per IS-GPS-200N Section 3.3.2.3.
    G1 polynomial: X^10 + X^3 + 1
    G2 polynomial: X^10 + X^9 + X^8 + X^6 + X^3 + X^2 + 1
    Initialization: All ones (1111111111) for both G1 and G2
    Output: G1 stage 10 XOR G2 tap1 XOR G2 tap2
    """
    g1 = [1] * 10
    g2 = [1] * 10
    chips = []
    for _ in range(num_chips):
        out_g1 = g1[9]
        out_g2 = g2[tap1 - 1] ^ g2[tap2 - 1]
        chips.append(out_g1 ^ out_g2)
        fb1 = g1[2] ^ g1[9]
        fb2 = g2[1] ^ g2[2] ^ g2[5] ^ g2[7] ^ g2[8] ^ g2[9]
        g1 = [fb1] + g1[:9]
        g2 = [fb2] + g2[:9]
    return chips


def chips_to_octal(chips: list[int]) -> str:
    """Format first 10 chips per Table 3-Ia footnote convention:
    First digit (1) is the first chip ('1'), next 3 digits are octal of remaining 9 chips.
    """
    b_first = str(chips[0])
    b_rest = "".join(str(c) for c in chips[1:])
    oct_rest = oct(int(b_rest, 2))[2:].zfill(3)
    return b_first + oct_rest


def normalize_chips_val(val: str | list[int] | int) -> str | None:
    """Normalizes claimed first 10 chips to a 10-character binary string '0101...'."""
    if isinstance(val, list):
        return "".join(str(x) for x in val)
    val_str = str(val).strip()
    if len(val_str) == 10 and all(c in "01" for c in val_str):
        return val_str
    if len(val_str) == 4 and val_str[0] in "01" and all(c in "01234567" for c in val_str[1:]):
        first_bit = val_str[0]
        rest_bits = bin(int(val_str[1:], 8))[2:].zfill(9)
        return first_bit + rest_bits
    return None


def extract_table_3ia_phase_select_pairs(spec_text: str) -> dict[int, tuple[int, int]]:
    """Extracts phase select tap pairs for PRNs from ingested IS-GPS-200 Table 3-Ia text or excerpts."""
    excerpt_pairs = {}
    for m in re.finditer(r"PRN\s*#?(\d+)\s+(10|[1-9])\s*,\s*(10|[1-9])", spec_text):
        excerpt_pairs[int(m.group(1))] = (int(m.group(2)), int(m.group(3)))
    if excerpt_pairs:
        return excerpt_pairs

    m = re.search(r"Table\s+3-Ia\.\s*Code Phase Assignments.*?\n+.*?SV\s+ID\s+GPS\s+PRN", spec_text)
    if not m:
        table_text = spec_text
    else:
        start_idx = m.start()
        m_end = re.search(r"Table\s+3-Ib\.", spec_text[start_idx:])
        end_idx = start_idx + m_end.start() if m_end else len(spec_text)
        table_text = spec_text[start_idx:end_idx]

    pairs = {}
    prn = 1
    for line in table_text.splitlines():
        m_row = re.search(r"(?:^\s*(?:\d+[*]*\s+){1,2}|^\s{15,25})([1-9]|10)\s*(?:[\uf0c5\u2295\ufffd\s]|\s+)\s*([1-9]|10)\s+\d+", line)
        if m_row:
            t1, t2 = int(m_row.group(1)), int(m_row.group(2))
            pairs[prn] = (t1, t2)
            prn += 1
    return pairs


def cross_check_ca_first_10_chips(prn: int, claimed_val: str | list[int] | int, spec_text: str | None = None) -> bool:
    """Cross-checks claimed first 10 chips against independent C/A LFSR simulation
    using phase selector taps from the ingested spec."""
    taps = None
    if spec_text:
        pairs = extract_table_3ia_phase_select_pairs(spec_text)
        taps = pairs.get(prn)
    if not taps:
        spec_file = Path("specs/IS-GPS-200N.txt")
        if spec_file.is_file():
            pairs = extract_table_3ia_phase_select_pairs(spec_file.read_text(encoding="utf-8"))
            taps = pairs.get(prn)
    if not taps:
        return False

    chips = generate_ca_chips(taps[0], taps[1], 10)
    norm_claimed = normalize_chips_val(claimed_val)
    if not norm_claimed:
        return False
    return "".join(str(c) for c in chips) == norm_claimed


def validate_flagged_table_requirements(
    requirements: list[dict], oracle: dict | None = None, spec_text: str | None = None
) -> tuple[bool, str | None, bool, str | None]:
    """Validates requirements against flagged misaligned tables (e.g. Table 3-Ia).

    Returns (is_valid, error_msg, needs_park, park_reason).
    """
    needs_park = False
    park_reason = None
    for r in requirements:
        clause_and_text = f"{r.get('clause', '')} {r.get('text', '')}"
        is_flagged = (
            any(ft.lower() in clause_and_text.lower() for ft in FLAGGED_TABLES)
            or r.get("table") in FLAGGED_TABLES
            or "Table 3-Ia" in clause_and_text
            or "Table 3-I" in clause_and_text
        )
        if not is_flagged:
            continue

        # Check if oracle KAT answers exist for this requirement
        kat_answers = {}
        if oracle:
            for tst in r.get("tests", []):
                if tst in oracle and tst.endswith(".json"):
                    try:
                        d = json.loads(oracle[tst])
                        if "answers" in d and isinstance(d["answers"], dict):
                            kat_answers.update(d["answers"])
                    except Exception:
                        pass

        is_computable = False
        matches = False

        if kat_answers:
            is_computable = True
            all_match = True
            for prn_s, octal_val in kat_answers.items():
                try:
                    prn_num = int(prn_s)
                    if not cross_check_ca_first_10_chips(prn_num, octal_val, spec_text=spec_text):
                        all_match = False
                        break
                except ValueError:
                    all_match = False
                    break
            matches = all_match
        else:
            prn_m = re.search(r"\bPRN\s*#?([0-9]+)\b", clause_and_text, re.I)
            val_m = re.search(r"\b([01][0-7]{3})\b", clause_and_text) or re.search(r"\b([01]{10})\b", clause_and_text)
            if prn_m and val_m:
                prn = int(prn_m.group(1))
                val = val_m.group(1)
                is_computable = True
                matches = cross_check_ca_first_10_chips(prn, val, spec_text=spec_text)

        if is_computable and matches:
            r["cross_checked_by_computation"] = True
            r["table_unverified"] = False
        else:
            if not r.get("table_unverified"):
                return (
                    False,
                    f"Requirement {r.get('id', '?')} derives value from flagged table without 'table_unverified': true",
                    False,
                    None,
                )
            needs_park = True
            if is_computable and not matches:
                park_reason = (
                    f"Requirement {r.get('id', '?')} cited value failed computational cross-check "
                    f"[possible shifted table layout]. Founder spot-check required."
                )
            else:
                park_reason = (
                    f"Requirement {r.get('id', '?')} derives value from flagged table without "
                    f"independent computational cross-check. Founder spot-check required."
                )

    return True, None, needs_park, park_reason


def validate_symbols_lost_requirements(
    requirements: list[dict],
    spec_index: list[dict] | None = None,
    spec_text: str | None = None,
    rt: any = None,
    ticket: any = None,
) -> tuple[bool, str | None, bool, str | None]:
    """Validates requirements against sections marked as symbols_lost.
    A requirement whose value comes from a symbols_lost section must carry
    'symbols_unverified': true and parks for founder spot-check.

    Returns (is_valid, error_msg, needs_park, park_reason).
    """
    indexes = []
    if spec_index:
        indexes.extend(spec_index)
    if rt and getattr(rt, "cfg", None):
        specs_dir = rt.cfg.project / "specs"
        if specs_dir.is_dir():
            spec_refs = getattr(ticket, "spec_refs", []) if ticket else []
            for ref in (spec_refs or [""]):
                stem = ref.replace(":", " ").replace("§", " ").split()[0] if ref.strip() else ""
                glob_pat = f"*{stem}*.index.json" if stem else "*.index.json"
                for idx_path in specs_dir.glob(glob_pat):
                    try:
                        indexes.extend(json.loads(idx_path.read_text(encoding="utf-8")))
                    except Exception:
                        pass
    if spec_text:
        raw_pages = spec_text.split("\x0c") if "\x0c" in spec_text else spec_text.split("--- Page ")
        if raw_pages and not raw_pages[0].strip():
            raw_pages = raw_pages[1:]
        fixture_pages = [f"--- Page {p}" if not p.startswith("--- Page ") and " of " in p else p for p in raw_pages]
        if not fixture_pages:
            fixture_pages = [spec_text]
        indexes.extend(build_section_index("fixture", fixture_pages))

    needs_park = False
    park_reasons = []

    for r in requirements:
        clause = str(r.get("clause", "")).strip()
        cited_sec = r.get("section")
        cited_page = r.get("page")
        if not cited_sec:
            m_sec = re.search(
                r"(?:Section\s+)?([0-9]+(?:\.[0-9]+)+(?:\.[0-9]+)*|Table\s+[0-9]+-[A-Za-z0-9]+)", clause, re.I
            )
            cited_sec = m_sec.group(1) if m_sec else None
        if not cited_page:
            m_pg = re.search(r"Page\s+([0-9]+)", clause, re.I)
            cited_page = int(m_pg.group(1)) if m_pg else None

        is_symbols_lost = False
        matching_entry = None

        if cited_sec and indexes:
            for entry in indexes:
                sec_match = (
                    entry.get("section", "").lower() == cited_sec.lower()
                    or entry.get("section", "").lower().startswith(cited_sec.lower())
                )
                page_match = (
                    cited_page is None
                    or abs(entry.get("page", 0) - cited_page) <= 5
                )
                if sec_match and page_match:
                    matching_entry = entry
                    if entry.get("symbols_lost"):
                        is_symbols_lost = True
                        break

        # Fallback check directly in spec_text only if section was not in indexes
        if matching_entry is None and spec_text and cited_sec:
            sec_pos = spec_text.find(cited_sec)
            if sec_pos != -1:
                chunk = spec_text[sec_pos : sec_pos + 1500]
                if "\ufffd" in chunk or any("\ue000" <= ch <= "\uf8ff" for ch in chunk):
                    is_symbols_lost = True

        if is_symbols_lost:
            if not r.get("symbols_unverified"):
                return (
                    False,
                    f"Requirement {r.get('id', '?')} derives value from symbols_lost section without 'symbols_unverified': true",
                    False,
                    None,
                )
            needs_park = True
            lost_cnt = matching_entry.get("lost_count", 1) if matching_entry else 1
            sec_display = matching_entry.get("section", cited_sec or "?") if matching_entry else (cited_sec or "?")
            park_reasons.append(
                f"Requirement {r.get('id', '?')} derives value from symbols_lost section {sec_display} "
                f"({lost_cnt} lost symbol(s)). Founder spot-check required."
            )

    park_reason = "; ".join(park_reasons) if park_reasons else None
    return True, None, needs_park, park_reason

