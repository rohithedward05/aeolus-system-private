"""Diff and search/replace patch application engine for AEOLUS Builder.
Supports:
1. Full file content replacement (for new or existing files).
2. Search/replace blocks:
   <<<<<<< SEARCH
   original lines
   =======
   replacement lines
   >>>>>>> REPLACE
3. Dict-based edits: {"edits": [{"search": "...", "replace": "..."}]}
4. Unified diff format: --- a/... +++ b/... @@ -1,5 +1,6 @@ ...
"""
from __future__ import annotations

import difflib
import re
from typing import Any


class PatchError(ValueError):
    """Raised when an edit or diff cannot be cleanly applied."""
    pass


def apply_search_replace_block(content: str, search: str, replace: str) -> str:
    """Applies a single search-and-replace block, tolerating line-ending differences."""
    if not search:
        raise PatchError("Search block cannot be empty")

    # Exact match attempt
    if search in content:
        return content.replace(search, replace, 1)

    # Normalize CRLF / LF
    norm_content = content.replace("\r\n", "\n")
    norm_search = search.replace("\r\n", "\n")
    norm_replace = replace.replace("\r\n", "\n")

    if norm_search in norm_content:
        res = norm_content.replace(norm_search, norm_replace, 1)
        # Restore CRLF if original content used it
        if "\r\n" in content:
            return res.replace("\n", "\r\n")
        return res

    # Flexible strip / whitespace match for leading/trailing blank lines
    stripped_search = norm_search.strip()
    if stripped_search in norm_content:
        res = norm_content.replace(stripped_search, norm_replace.strip(), 1)
        if "\r\n" in content:
            return res.replace("\n", "\r\n")
        return res

    raise PatchError(f"Search block not found in target content:\n{search[:200]}")


def parse_search_replace_blocks(patch_str: str) -> list[tuple[str, str]]:
    """Extracts (search, replace) pairs from <<<<<<< SEARCH ... ======= ... >>>>>>> REPLACE blocks."""
    pattern = re.compile(
        r"<<<<<<<\s*SEARCH[\r\n]+(.*?)[\r\n]+=======\s*[\r\n]+(.*?)[\r\n]+>>>>>>>\s*REPLACE",
        re.DOTALL
    )
    matches = pattern.findall(patch_str)
    return matches


def apply_unified_diff(content: str, diff_str: str) -> str:
    """Applies a standard unified diff string to content."""
    content_lines = content.splitlines(keepends=True)
    diff_lines = diff_str.splitlines(keepends=True)

    # Filter diff lines to hunks
    hunk_lines = []
    in_hunk = False
    for line in diff_lines:
        if line.startswith("@@"):
            in_hunk = True
        if in_hunk:
            hunk_lines.append(line)

    if not hunk_lines:
        raise PatchError("No valid unified diff hunks found in patch string")

    # Apply hunks using line matching
    out = []
    c_idx = 0
    h_idx = 0

    while h_idx < len(hunk_lines):
        hline = hunk_lines[h_idx]
        if hline.startswith("@@"):
            # Parse @@ -s,l +s,l @@
            m = re.match(r"@@\s*-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s*@@", hline)
            if not m:
                raise PatchError(f"Malformed hunk header: {hline}")
            orig_start = int(m.group(1)) - 1
            # Copy lines up to orig_start
            while c_idx < orig_start and c_idx < len(content_lines):
                out.append(content_lines[c_idx])
                c_idx += 1
            h_idx += 1
            continue

        prefix = hline[:1]
        line_content = hline[1:]

        if prefix == " ":
            # Context line
            if c_idx < len(content_lines):
                out.append(content_lines[c_idx])
                c_idx += 1
            h_idx += 1
        elif prefix == "-":
            # Deletion line - skip content line
            c_idx += 1
            h_idx += 1
        elif prefix == "+":
            # Addition line - insert into output
            out.append(line_content)
            h_idx += 1
        else:
            h_idx += 1

    # Copy remaining content lines
    while c_idx < len(content_lines):
        out.append(content_lines[c_idx])
        c_idx += 1

    return "".join(out)


def apply_file_patch(original_content: str | None, patch_val: Any) -> str | None:
    """Applies patch_val to original_content.
    - If patch_val is None: file is deleted (returns None).
    - If patch_val is dict:
      - 'edits' key: list of {'search': ..., 'replace': ...}
      - 'diff' key: unified diff or search-replace block string
    - If patch_val is str:
      - Contains <<<<<<< SEARCH: applies search/replace blocks
      - Starts with '---' or contains '@@ -': applies unified diff
      - Otherwise: full new content replacement
    """
    if patch_val is None:
        return None

    # Handle dict-based edits
    if isinstance(patch_val, dict):
        if original_content is None:
            raise PatchError("Cannot apply diff/edits to a non-existent file; full content is required for new files.")
        curr = original_content
        if "edits" in patch_val:
            for ed in patch_val["edits"]:
                search = ed.get("search", "")
                replace = ed.get("replace", "")
                curr = apply_search_replace_block(curr, search, replace)
            return curr
        elif "diff" in patch_val:
            diff_text = str(patch_val["diff"])
            if "<<<<<<< SEARCH" in diff_text:
                blocks = parse_search_replace_blocks(diff_text)
                for s, r in blocks:
                    curr = apply_search_replace_block(curr, s, r)
                return curr
            elif diff_text.startswith("---") or "@@ -" in diff_text:
                return apply_unified_diff(curr, diff_text)
            else:
                return diff_text
        else:
            raise PatchError(f"Unknown dict patch structure: {list(patch_val.keys())}")

    # Handle string-based patches
    if isinstance(patch_val, str):
        if original_content is not None:
            if "<<<<<<< SEARCH" in patch_val and ">>>>>>> REPLACE" in patch_val:
                blocks = parse_search_replace_blocks(patch_val)
                curr = original_content
                for s, r in blocks:
                    curr = apply_search_replace_block(curr, s, r)
                return curr
            elif patch_val.startswith("---") or ("\n@@ -" in patch_val or patch_val.startswith("@@ -")):
                return apply_unified_diff(original_content, patch_val)
        return patch_val

    raise PatchError(f"Unsupported patch value type: {type(patch_val).__name__}")
