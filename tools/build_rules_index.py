#!/usr/bin/env python3
"""Generate the seven-principle AGENTS.md index from canonical rule files.

Reads each docs/system/RULES/rule_NN_*.md and extracts:
  - the rule number
  - the title (first '### Rule #N — Title' line)

``_PRINCIPLES.yaml`` controls navigation grouping only. It never changes
``rules_for_paths.py`` or rule enforcement.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from rule_principles import load_principles

ROOT = Path(__file__).resolve().parent.parent
AGENTS_PATH = ROOT / "AGENTS.md"
RULES_DIR = ROOT / "docs" / "system" / "RULES"
OVERRIDES_PATH = RULES_DIR / "_ESSENCE_OVERRIDES.yaml"
INDEX_BEGIN_MARKER = "<!-- BEGIN AUTO-GENERATED RULES INDEX -->"
INDEX_END_MARKER = "<!-- END AUTO-GENERATED RULES INDEX -->"


def _load_overrides() -> dict[int, str]:
    """Parse _ESSENCE_OVERRIDES.yaml manually (no PyYAML dependency for trivial shape)."""
    if not OVERRIDES_PATH.exists():
        return {}
    out: dict[int, str] = {}
    in_entries = False
    for line in OVERRIDES_PATH.read_text(encoding="utf-8").splitlines():
        s = line.rstrip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("entries:"):
            in_entries = True
            continue
        if not in_entries:
            continue
        if not s.startswith(" ") and not s.startswith("\t"):
            # left us out of entries block
            break
        # match `  N: "..."` or `  N: '...'`
        m = re.match(r"^\s+(\d+)\s*:\s*[\"'](.+?)[\"']\s*$", s, re.DOTALL)
        if m:
            out[int(m.group(1))] = m.group(2)
    return out


_OVERRIDES = _load_overrides()


def _get_override(num: int) -> str | None:
    return _OVERRIDES.get(num)


def extract_essence(path: Path, num: int) -> tuple[str, str]:
    """Return (title, one-line essence).

    Order of preference:
      1. Manual override in _ESSENCE_OVERRIDES.yaml (always wins)
      2. Long guillemet-wrapped statement (>= 40 chars)
      3. First non-meta blockquote line
      4. Short guillemet form (last resort)
    """
    # Check override first
    override = _get_override(num)
    if override:
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        body_start = 0
        for i, line in enumerate(lines):
            if line.startswith("### ") or line.startswith("قاعِدَة رَقم"):
                body_start = i
                break
        title_line = lines[body_start] if body_start < len(lines) else path.stem
        m = re.match(r"^###+\s*(?:Rule\s*#\d+|قاعِدَة\s*رَقم\s*[\u0660-\u0669\u06f0-\u06f9\d]+)\s*[—–\-]\s*(.+?)\s*$", title_line)
        title = m.group(1) if m else title_line.lstrip("# ").strip()
        return title, override

    text = path.read_text(encoding="utf-8")
    # Skip the 4-line extraction header
    lines = text.splitlines()
    body_start = 0
    for i, line in enumerate(lines):
        if line.startswith("### ") or line.startswith("قاعِدَة رَقم"):
            body_start = i
            break

    # Title
    title_line = lines[body_start] if body_start < len(lines) else path.stem
    # Extract title from "### Rule #N — Title" or "### قاعِدَة رَقم ن — Title"
    m = re.match(r"^###+\s*(?:Rule\s*#\d+|قاعِدَة\s*رَقم\s*[\u0660-\u0669\u06f0-\u06f9\d]+)\s*[—–\-]\s*(.+?)\s*$", title_line)
    title = m.group(1) if m else title_line.lstrip("# ").strip()

    # Essence preferences:
    #   1. Prefer the canonical rule statement wrapped in «...» guillemets
    #   2. Fall back to the first blockquote that isn't history/meta
    #   3. Skip lines that look like table rows, list items, or layer enumerations
    essence = ""
    guillemet_re = re.compile(r"[«“]\s*(.+?)\s*[»”]")
    history_prefixes = (
        "أُسِّسَت", "أُسِّسَ", "Founded", "Founded in",
        "بَعد", "بعد", "After", "After a",
        "مُلاحَظَة", "ملاحظة", "Note:", "Notes:",
    )
    meta_markers = (
        "founding instance", "cascade", "Rule-system",
        "rule-system", "meta-rule", "self-audit",
        "الـ rule", "الـ meta",
    )

    def is_skipworthy(content: str) -> bool:
        if not content or len(content) < 15:
            return True
        if content.startswith(history_prefixes):
            return True
        # skip layer enumerations like "8. Operations ..."
        if re.match(r"^\d+\.\s+\w", content):
            return True
        # skip table-row-ish lines
        if content.startswith("|") or content.startswith("`|"):
            return True
        # skip meta commentary about the rule system itself
        low = content.lower()
        if any(m.lower() in low for m in meta_markers) and len(content) > 80:
            return True
        return False

    candidates = []
    guillemet_short = None  # short guillemet text — used only if no long candidate
    for line in lines[body_start + 1:]:
        s = line.strip()
        if not s:
            continue
        if s.startswith("###") or s.startswith("##"):
            break
        if s.startswith(">"):
            content = s.lstrip("> ").strip()
            # Try to extract just the guillemet-wrapped part
            m = guillemet_re.search(content)
            if m:
                gm = m.group(1)
                if len(gm) >= 40:
                    candidates.append(gm)  # long guillemet = prefer immediately
                elif guillemet_short is None:
                    guillemet_short = gm  # stash short form as last resort
                continue
            if not is_skipworthy(content):
                candidates.append(content)

    if candidates:
        essence = candidates[0]
    elif guillemet_short is not None:
        essence = guillemet_short
    # Truncate
    if len(essence) > 200:
        essence = essence[:197].rstrip() + "…"

    # Truncate essence for compactness
    if len(essence) > 180:
        essence = essence[:177].rstrip() + "…"
    return title, essence


def render_index() -> str:
    """Render all canonical rules under exactly seven navigation principles."""
    files = sorted(RULES_DIR.glob("rule_*.md"))
    rows = {}
    for f in files:
        # parse number from filename
        m = re.match(r"rule_(\d+)_", f.name)
        if not m:
            continue
        num = int(m.group(1))
        title, essence = extract_essence(f, num)
        rows[num] = (title, essence, f.name)

    data = load_principles(ROOT)
    principles = data.get("principles", [])
    output = []
    classified = []
    for principle in principles:
        principle_id = principle["id"]
        title_ar = principle["title_ar"]
        title_en = principle["title_en"]
        summary_ar = principle["summary_ar"]
        output.append(f"### Principle {principle_id} — {title_ar} / {title_en}")
        output.append("")
        output.append(f"> {summary_ar}")
        output.append("")
        for num in principle["rules"]:
            if num not in rows:
                raise ValueError(
                    f"_PRINCIPLES.yaml references Rule #{num} without a file"
                )
            title, _, fname = rows[num]
            rel = f"docs/system/RULES/{fname}"
            output.append(f"- **Rule #{num} — {title}** · `{rel}`")
            classified.append(num)
        output.append("")

    if len(classified) != len(set(classified)):
        raise ValueError("_PRINCIPLES.yaml classifies a rule more than once")
    missing = sorted(set(rows) - set(classified))
    unknown = sorted(set(classified) - set(rows))
    if missing or unknown:
        raise ValueError(
            f"_PRINCIPLES.yaml coverage mismatch: missing={missing}, unknown={unknown}"
        )
    return "\n".join(output) + "\n"


def replace_agents_index(text: str, index: str) -> str:
    """Replace only the compact index block in AGENTS.md."""
    marker_start = text.find(INDEX_BEGIN_MARKER)
    marker_end = text.find(INDEX_END_MARKER, marker_start)
    if marker_start < 0 or marker_end < 0:
        raise ValueError("AGENTS.md compact-index markers were not found")
    start = marker_start + len(INDEX_BEGIN_MARKER)
    return text[:start] + "\n\n" + index.rstrip() + "\n\n" + text[marker_end:]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="update AGENTS.md index")
    mode.add_argument("--check", action="store_true", help="fail if index is stale")
    args = parser.parse_args()

    index = render_index()
    if not args.write and not args.check:
        print(index, end="")
        return 0

    current = AGENTS_PATH.read_text(encoding="utf-8")
    updated = replace_agents_index(current, index)
    if args.check:
        if current != updated:
            print("ERROR: AGENTS.md compact rule index is stale")
            return 1
        print("AGENTS.md compact rule index is current")
        return 0

    if current != updated:
        AGENTS_PATH.write_text(updated, encoding="utf-8")
        print("Updated AGENTS.md compact rule index")
    else:
        print("AGENTS.md compact rule index already current")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
