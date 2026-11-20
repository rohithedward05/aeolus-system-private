"""Repository Map (Symbols & Imports Index) for AEOLUS Builder.
Generates a concise index of classes, function signatures, and imports
using standard library `ast`, keeping prompt sizes well within budget.
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

DEFAULT_MAX_MAP_CHARS = 25_000  # Cap prompt size to prevent token exhaustion


def extract_file_outline(file_path: Path, code_text: str | None = None) -> str:
    """Extracts top-level imports, classes, and function signatures from Python source."""
    if code_text is None:
        try:
            code_text = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    try:
        tree = ast.parse(code_text, filename=str(file_path))
    except SyntaxError:
        return f"{file_path.name}: (syntax error during AST parsing)\n"

    lines = []
    lines.append(f"file: {file_path.as_posix() if hasattr(file_path, 'as_posix') else str(file_path)}")

    for node in tree.body:
        if isinstance(node, ast.Import):
            names = ", ".join(n.name for n in node.names)
            lines.append(f"  import {names}")
        elif isinstance(node, ast.ImportFrom):
            names = ", ".join(n.name for n in node.names)
            lines.append(f"  from {node.module or ''} import {names}")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = ast.unparse(node.args) if hasattr(ast, "unparse") else "..."
            returns = f" -> {ast.unparse(node.returns)}" if getattr(node, "returns", None) and hasattr(ast, "unparse") else ""
            lines.append(f"  def {node.name}({args}){returns}:")
            doc = ast.get_docstring(node)
            if doc:
                lines.append(f"    '''{doc.splitlines()[0][:80]}'''")
        elif isinstance(node, ast.ClassDef):
            bases = f"({', '.join(ast.unparse(b) for b in node.bases)})" if node.bases and hasattr(ast, "unparse") else ""
            lines.append(f"  class {node.name}{bases}:")
            for subnode in node.body:
                if isinstance(subnode, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    m_args = ast.unparse(subnode.args) if hasattr(ast, "unparse") else "..."
                    m_ret = f" -> {ast.unparse(subnode.returns)}" if getattr(subnode, "returns", None) and hasattr(ast, "unparse") else ""
                    lines.append(f"    def {subnode.name}({m_args}){m_ret}:")
                    m_doc = ast.get_docstring(subnode)
                    if m_doc:
                        lines.append(f"      '''{m_doc.splitlines()[0][:80]}'''")

    return "\n".join(lines)


def generate_repo_map(
    repo_root: Path,
    target_prefixes: tuple[str, ...] = (),
    max_chars: int = DEFAULT_MAX_MAP_CHARS,
    exclude_dirs: tuple[str, ...] = (".git", ".aeolus", "__pycache__", "tests", "specs")
) -> str:
    """Generates a prioritized symbols and signatures repository map.
    Prioritizes files matching target_prefixes first, then other package files.
    Caps output to max_chars to keep prompts compact.
    """
    root = Path(repo_root)
    if not root.is_dir():
        return ""

    py_files = []
    for p in sorted(root.rglob("*.py")):
        if any(ex in p.parts for ex in exclude_dirs):
            continue
        py_files.append(p)

    # Sort: target modules first, then others
    def sort_key(p: Path) -> tuple[int, str]:
        rel = p.relative_to(root).as_posix()
        is_target = 0 if target_prefixes and any(rel.startswith(t.rstrip("/")) for t in target_prefixes) else 1
        return (is_target, rel)

    sorted_files = sorted(py_files, key=sort_key)

    sections = []
    current_len = 0

    for f in sorted_files:
        rel_path = f.relative_to(root)
        outline = extract_file_outline(rel_path, f.read_text(encoding="utf-8", errors="replace"))
        if not outline:
            continue
        entry_len = len(outline) + 2
        if current_len + entry_len > max_chars:
            sections.append(f"\n... [Repo map truncated at {max_chars} chars; {len(sorted_files) - len(sections)} files omitted] ...")
            break
        sections.append(outline)
        current_len += entry_len

    return "\n\n".join(sections)
