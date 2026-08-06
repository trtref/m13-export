#!/usr/bin/env python3
"""J-AUH Phase 4 — `signature_hex` backdoor-removal CI gate.

@req Rule #13 Rule #44 Rule #87
@req AGENTS.md §1 Rule #59 (gate has its own tests)

The §41 backdoor let a client hand the server a pre-baked Ed25519 signature
via the `signatureHex` / `signature_hex` request field, bypassing the rule
that the SERVER is the sole calibration signer (Axiom 3b / Rule #87). Phase 4
removed the field + branch. This gate keeps it removed: any *code* reference
(field declaration, attribute access) to `signature_hex` / `signatureHex` in
the server or web client is a violation.

Explanatory **comments** (the J-AUH Phase 4 markers that document the removal)
are allowed — only the code portion of each line is scanned. Test files and
the audit/plan docs are out of scope (they legitimately name the removed
field when asserting it is rejected).

Modes:
    --check   (default) exit 1 on any violation
    --report  advisory, always exit 0
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

_TOKENS = ("signature_hex", "signatureHex")

# Files scanned. The server signer + the TS client request type are the only
# production surfaces that ever carried the field.
_SCAN_TARGETS = (
    "py_glue/m13_py/server/calibration_flash.py",
    "web/src/api/calibration.ts",
)


def _code_portion(line: str, suffix: str) -> str:
    """Return the part of `line` before its first comment marker.

    `.py`  → strip from the first `#`.
    `.ts`/`.vue`/`.js` → strip from the first `//`.
    This is a deliberately simple heuristic: the forbidden field never appears
    inside a string literal in production code (the error messages that named
    it were removed in Phase 4), so a token surviving in the code portion is a
    real declaration / attribute access.
    """
    if suffix == ".py":
        marker = "#"
    else:
        marker = "//"
    idx = line.find(marker)
    return line if idx == -1 else line[:idx]


def _violations(root: Path) -> list[tuple[str, int, str]]:
    out: list[tuple[str, int, str]] = []
    for rel in _SCAN_TARGETS:
        path = root / rel
        if not path.exists():
            continue
        suffix = path.suffix
        for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = _code_portion(raw, suffix)
            if any(tok in code for tok in _TOKENS):
                out.append((rel, lineno, raw.strip()))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", default=True)
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--root", default=None)
    args = parser.parse_args(argv)

    root = Path(args.root) if args.root else Path(__file__).resolve().parents[1]
    violations = _violations(root)

    if not violations:
        print("Rule #87 / J-AUH Phase 4: no `signature_hex` code references — OK.")
        return 0

    print("Rule #87 / J-AUH Phase 4 VIOLATION — `signature_hex` backdoor re-introduced:")
    for rel, lineno, text in violations:
        print(f"  {rel}:{lineno}: {text}")
    print(
        "\nThe server is the SOLE calibration signer. Remove the field/attribute; "
        "the legitimate air-gapped flow is the deferred `/api/calibration/"
        "upload-presigned` endpoint (flight_director + compliance fingerprint "
        "allow-list), NOT a client-supplied `signatureHex`."
    )

    if args.report:
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
