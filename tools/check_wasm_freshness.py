#!/usr/bin/env python3
"""Fail-closed freshness gate for the browser physics WebAssembly artifact."""

from __future__ import annotations

import argparse
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

from wasm_source_fingerprint import REPO_ROOT, compute_fingerprint


EXPECTED_TS = Path("web/src/lib/wasm/wasm-build-fingerprint.generated.ts")
PUBLIC_JS = Path("web/public/wasm/jihad_core.js")
PUBLIC_WASM = Path("web/public/wasm/jihad_core.wasm")
EXPECTED_RE = re.compile(
    r'EXPECTED_WASM_SOURCE_FINGERPRINT\s*=\s*["\']([0-9a-f]{64})["\']'
)
PROBE_MARKER = "JIHAD_WASM_FINGERPRINT="


def read_expected_fingerprint(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"expected fingerprint file is missing: {path}")
    match = EXPECTED_RE.search(path.read_text(encoding="utf-8"))
    if match is None:
        raise ValueError(f"no 64-hex expected fingerprint in {path}")
    return match.group(1)


def probe_public_module(js_path: Path) -> str:
    if not js_path.is_file():
        raise FileNotFoundError(f"published WASM loader is missing: {js_path}")
    script = """
const url = process.argv[1];
const imported = await import(url);
const core = await imported.default();
if (typeof core.physicsBuildFingerprint !== "function") {
  throw new Error("published WASM lacks physicsBuildFingerprint()");
}
process.stdout.write("JIHAD_WASM_FINGERPRINT=" + core.physicsBuildFingerprint());
"""
    result = subprocess.run(
        ["node", "--input-type=module", "-e", script, js_path.resolve().as_uri()],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(f"published WASM probe failed: {detail}")
    marker_index = result.stdout.rfind(PROBE_MARKER)
    if marker_index < 0:
        raise RuntimeError("published WASM probe returned no fingerprint marker")
    fingerprint = result.stdout[marker_index + len(PROBE_MARKER) :].strip()
    if re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None:
        raise ValueError(f"published WASM returned invalid fingerprint: {fingerprint!r}")
    return fingerprint


def run_audit(
    repo_root: Path = REPO_ROOT,
    probe: Callable[[Path], str] = probe_public_module,
) -> dict[str, object]:
    root = repo_root.resolve()
    issues: list[str] = []
    current = compute_fingerprint(root)

    try:
        expected = read_expected_fingerprint(root / EXPECTED_TS)
    except (FileNotFoundError, ValueError) as exc:
        expected = None
        issues.append(str(exc))

    for artifact in (PUBLIC_JS, PUBLIC_WASM):
        if not (root / artifact).is_file():
            issues.append(f"published WASM artifact is missing: {artifact}")

    embedded: str | None = None
    if (root / PUBLIC_JS).is_file() and (root / PUBLIC_WASM).is_file():
        try:
            embedded = probe(root / PUBLIC_JS)
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            issues.append(str(exc))

    if expected is not None and expected != current:
        issues.append(
            "generated browser fingerprint is stale: "
            f"expected={expected} current_source={current}"
        )
    if embedded is not None and embedded != current:
        issues.append(
            "published WASM is stale: "
            f"embedded={embedded} current_source={current}"
        )
    if expected is not None and embedded is not None and expected != embedded:
        issues.append(
            "browser loader/WASM fingerprint mismatch: "
            f"loader={expected} embedded={embedded}"
        )

    return {
        "issues": issues,
        "current": current,
        "expected": expected,
        "embedded": embedded,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--report", action="store_true")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)

    result = run_audit(args.root)
    issues = result["issues"]
    print(
        "WASM freshness: "
        f"source={result['current']} loader={result['expected']} "
        f"embedded={result['embedded']} issues={len(issues)}"
    )
    for issue in issues:
        print(f"F-WASM-STALE: {issue}")
    return 1 if args.check and issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
