#!/usr/bin/env python3
"""
graphify.py — Dependency graph tool for SQLSense.

Walks backend/ (Python) and frontend/src/ (TypeScript/TSX), extracts intra-project
imports, builds a directed dependency graph, and provides three CLI modes:

  --build             Regenerate docs/graph.json and docs/graph.mmd
  --impact <path>     Show dependents and blast radius for a file
  --changed           Show blast radius of all uncommitted changes

Stdlib only. No external dependencies.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
FRONTEND_SRC = ROOT / "frontend" / "src"
GRAPH_JSON = ROOT / "docs" / "graph.json"
GRAPH_MMD = ROOT / "docs" / "graph.mmd"

TS_IMPORT_RE = re.compile(
    r"""(?:import\s+.*?\s+from\s+['"]([^'"]+)['"]"""       # import X from '...'
    r"""|import\s*\(\s*['"]([^'"]+)['"]\s*\)"""              # import('...')
    r"""|from\s+['"]([^'"]+)['"]\s+import)""",               # from '...' import  (rare in TS, but handle)
    re.MULTILINE,
)


# ---------------------------------------------------------------------------
# Python import extraction
# ---------------------------------------------------------------------------

def _resolve_py_import(module_parts: list[str], from_file: Path) -> Path | None:
    """Resolve a dotted Python import to a file path within the project."""
    # Only resolve imports that start with a known top-level package
    if not module_parts:
        return None

    # Try as a module file: backend/agent/graph.py
    candidate = ROOT / Path(*module_parts).with_suffix(".py")
    if candidate.exists():
        return candidate

    # Try as a package: backend/agent/__init__.py
    candidate = ROOT / Path(*module_parts) / "__init__.py"
    if candidate.exists():
        return candidate

    return None


def extract_py_imports(filepath: Path) -> list[str]:
    """Extract intra-project imports from a Python file using the ast module."""
    try:
        source = filepath.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(filepath))
    except (SyntaxError, UnicodeDecodeError):
        return []

    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                resolved = _resolve_py_import(parts, filepath)
                if resolved:
                    imports.append(str(resolved.relative_to(ROOT)))
        elif isinstance(node, ast.ImportFrom):
            if node.module is None:
                continue
            parts = node.module.split(".")

            # Handle relative imports
            if node.level and node.level > 0:
                # Relative import: go up `level` directories from the file
                base = filepath.parent
                for _ in range(node.level - 1):
                    base = base.parent
                rel_parts = list(base.relative_to(ROOT).parts) + parts
                resolved = _resolve_py_import(rel_parts, filepath)
            else:
                resolved = _resolve_py_import(parts, filepath)

            if resolved:
                imports.append(str(resolved.relative_to(ROOT)))

    return imports


# ---------------------------------------------------------------------------
# TypeScript/TSX import extraction
# ---------------------------------------------------------------------------

def _resolve_ts_import(raw: str, from_file: Path) -> Path | None:
    """Resolve a TypeScript import specifier to a file path."""
    # Skip node_modules / bare specifiers
    if not raw.startswith(".") and not raw.startswith("@/"):
        return None

    if raw.startswith("@/"):
        # @/ alias -> frontend/src/
        base = FRONTEND_SRC
        rel = raw[2:]  # strip '@/'
    else:
        base = from_file.parent
        rel = raw

    target = (base / rel).resolve()

    # Try exact, then with extensions, then as directory index
    extensions = ["", ".ts", ".tsx", ".js", ".jsx"]
    for ext in extensions:
        candidate = target.with_suffix(ext) if ext else target
        if candidate.is_file():
            try:
                return candidate.relative_to(ROOT)
            except ValueError:
                return None

    # Directory index
    for idx in ["index.ts", "index.tsx", "index.js", "index.jsx"]:
        candidate = target / idx
        if candidate.is_file():
            try:
                return candidate.relative_to(ROOT)
            except ValueError:
                return None

    return None


def extract_ts_imports(filepath: Path) -> list[str]:
    """Extract intra-project imports from a TypeScript/TSX file."""
    try:
        source = filepath.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return []

    imports: list[str] = []
    for match in TS_IMPORT_RE.finditer(source):
        raw = match.group(1) or match.group(2) or match.group(3)
        if raw:
            resolved = _resolve_ts_import(raw, filepath)
            if resolved:
                imports.append(str(resolved))
    return imports


# ---------------------------------------------------------------------------
# Graph building
# ---------------------------------------------------------------------------

def build_graph() -> tuple[set[str], dict[str, list[str]]]:
    """Walk the project and build the dependency graph.

    Returns:
        (nodes, edges) where edges maps file -> list of files it imports.
    """
    nodes: set[str] = set()
    edges: dict[str, list[str]] = defaultdict(list)

    # Python files in backend/ and tests/
    for search_dir in [BACKEND_DIR, ROOT / "tests", ROOT / "evals", ROOT / "tools"]:
        if not search_dir.exists():
            continue
        for pyfile in search_dir.rglob("*.py"):
            rel = str(pyfile.relative_to(ROOT))
            nodes.add(rel)
            for dep in extract_py_imports(pyfile):
                nodes.add(dep)
                edges[rel].append(dep)

    # TypeScript/TSX files in frontend/src/
    if FRONTEND_SRC.exists():
        for ext in ("*.ts", "*.tsx"):
            for tsfile in FRONTEND_SRC.rglob(ext):
                rel = str(tsfile.relative_to(ROOT))
                nodes.add(rel)
                for dep in extract_ts_imports(tsfile):
                    nodes.add(dep)
                    edges[rel].append(dep)

    return nodes, dict(edges)


def write_graph(nodes: set[str], edges: dict[str, list[str]]) -> None:
    """Write graph.json and graph.mmd to docs/."""
    GRAPH_JSON.parent.mkdir(parents=True, exist_ok=True)

    # graph.json
    edge_list = []
    for src, dsts in sorted(edges.items()):
        for dst in sorted(dsts):
            edge_list.append({"from": src, "to": dst})

    data = {"nodes": sorted(nodes), "edges": edge_list}
    GRAPH_JSON.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    # graph.mmd — Mermaid graph LR
    def mmd_id(path: str) -> str:
        """Sanitize a file path into a valid Mermaid node ID."""
        return path.replace("/", "_").replace(".", "_").replace("-", "_")

    lines = ["graph LR"]
    written_nodes: set[str] = set()

    for src, dsts in sorted(edges.items()):
        src_id = mmd_id(src)
        if src_id not in written_nodes:
            lines.append(f"    {src_id}[\"{src}\"]")
            written_nodes.add(src_id)
        for dst in sorted(dsts):
            dst_id = mmd_id(dst)
            if dst_id not in written_nodes:
                lines.append(f"    {dst_id}[\"{dst}\"]")
                written_nodes.add(dst_id)
            lines.append(f"    {src_id} --> {dst_id}")

    # Add orphan nodes (no edges)
    for node in sorted(nodes):
        nid = mmd_id(node)
        if nid not in written_nodes:
            lines.append(f"    {nid}[\"{node}\"]")
            written_nodes.add(nid)

    GRAPH_MMD.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Impact analysis
# ---------------------------------------------------------------------------

def compute_reverse_edges(edges: dict[str, list[str]]) -> dict[str, list[str]]:
    """Build the reverse dependency map: file -> list of files that import it."""
    rev: dict[str, list[str]] = defaultdict(list)
    for src, dsts in edges.items():
        for dst in dsts:
            rev[dst].append(src)
    return dict(rev)


def transitive_dependents(target: str, reverse_edges: dict[str, list[str]]) -> set[str]:
    """Compute the full transitive set of dependents (blast radius)."""
    visited: set[str] = set()
    stack = [target]
    while stack:
        node = stack.pop()
        for dep in reverse_edges.get(node, []):
            if dep not in visited:
                visited.add(dep)
                stack.append(dep)
    return visited


def find_test_files(blast_radius: set[str], nodes: set[str]) -> list[str]:
    """Find test files whose path or imports touch the blast radius."""
    test_files: set[str] = set()

    # Any file in tests/ directory
    for node in nodes:
        if node.startswith("tests/") or "/test_" in node or node.endswith("_test.py"):
            # Check if this test file is in the blast radius or imports something in it
            if node in blast_radius:
                test_files.add(node)

    # Also check: test files that directly import any file in the blast radius
    # (even if not themselves in the blast radius)
    _, edges = build_graph()
    for node in nodes:
        if node.startswith("tests/") or "/test_" in node or node.endswith("_test.py"):
            for dep in edges.get(node, []):
                if dep in blast_radius or dep == list(blast_radius)[0] if blast_radius else False:
                    test_files.add(node)

    return sorted(test_files)


def print_impact(target_path: str) -> None:
    """Print the impact analysis for a single file."""
    # Normalize path
    try:
        target = str(Path(target_path).resolve().relative_to(ROOT))
    except ValueError:
        # Path might already be relative
        target = target_path.replace("\\", "/")

    nodes, edges = build_graph()
    reverse_edges = compute_reverse_edges(edges)

    # DEPENDS ON (direct imports)
    direct_deps = sorted(edges.get(target, []))

    # DEPENDED BY (direct dependents)
    direct_dependents = sorted(reverse_edges.get(target, []))

    # BLAST RADIUS (transitive dependents)
    blast = transitive_dependents(target, reverse_edges)

    # TESTS
    tests = find_test_files(blast | {target}, nodes)

    # Print
    print(f"\n{'='*60}")
    print(f"  IMPACT ANALYSIS: {target}")
    print(f"{'='*60}\n")

    print("DEPENDS ON    (direct imports)")
    if direct_deps:
        for d in direct_deps:
            print(f"  {d}")
    else:
        print("  (none)")

    print()
    print("DEPENDED BY   (direct dependents)")
    if direct_dependents:
        for d in direct_dependents:
            print(f"  {d}")
    else:
        print("  (none)")

    print()
    print("BLAST RADIUS  (transitive dependents)")
    if blast:
        for d in sorted(blast):
            print(f"  {d}")
    else:
        print("  (none)")

    print()
    print("TESTS")
    if tests:
        for t in tests:
            print(f"  {t}")
    else:
        print("  (none)")

    print()


# ---------------------------------------------------------------------------
# Changed files analysis
# ---------------------------------------------------------------------------

def get_changed_files() -> list[str]:
    """Get list of changed files from git diff + untracked."""
    changed: set[str] = set()

    try:
        # Staged + unstaged changes
        result = subprocess.run(
            ["git", "diff", "--name-only", "HEAD"],
            capture_output=True, text=True, cwd=str(ROOT)
        )
        if result.returncode == 0:
            for line in result.stdout.strip().splitlines():
                if line.strip():
                    changed.add(line.strip())

        # Untracked files
        result = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard"],
            capture_output=True, text=True, cwd=str(ROOT)
        )
        if result.returncode == 0:
            for line in result.stdout.strip().splitlines():
                if line.strip():
                    changed.add(line.strip())
    except FileNotFoundError:
        print("WARNING: git not found, cannot determine changed files.", file=sys.stderr)
        return []

    return sorted(changed)


def print_changed() -> None:
    """Print the union blast radius of all changed files."""
    changed = get_changed_files()

    if not changed:
        print("\nNo changed files detected.\n")
        return

    nodes, edges = build_graph()
    reverse_edges = compute_reverse_edges(edges)

    # Union blast radius
    total_blast: set[str] = set()
    for f in changed:
        blast = transitive_dependents(f, reverse_edges)
        total_blast |= blast

    # Remove the changed files themselves from blast to show only affected others
    affected = total_blast - set(changed)

    print(f"\n{'='*60}")
    print(f"  CHANGED FILES BLAST RADIUS")
    print(f"{'='*60}\n")

    print(f"CHANGED ({len(changed)} files)")
    for f in changed:
        print(f"  {f}")

    print()
    print(f"BLAST RADIUS ({len(affected)} additional files affected)")
    if affected:
        for f in sorted(affected):
            print(f"  {f}")
    else:
        print("  (none)")

    print()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="SQLSense dependency graph tool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""\
Examples:
  python tools/graphify.py --build
  python tools/graphify.py --impact backend/agent/graph.py
  python tools/graphify.py --changed
""",
    )
    parser.add_argument("--build", action="store_true",
                        help="Regenerate docs/graph.json and docs/graph.mmd")
    parser.add_argument("--impact", metavar="PATH",
                        help="Show impact analysis for a file")
    parser.add_argument("--changed", action="store_true",
                        help="Show blast radius of all uncommitted changes")

    args = parser.parse_args()

    if not any([args.build, args.impact, args.changed]):
        parser.print_help()
        sys.exit(0)

    if args.build:
        nodes, edges = build_graph()
        write_graph(nodes, edges)
        print(f"Graph written: {len(nodes)} nodes, {sum(len(v) for v in edges.values())} edges")
        print(f"  {GRAPH_JSON}")
        print(f"  {GRAPH_MMD}")

    if args.impact:
        print_impact(args.impact)

    if args.changed:
        print_changed()


if __name__ == "__main__":
    main()
