#!/usr/bin/env python3
"""Generate the pinned Bosch BMI270 configuration blob translation unit.

The generated C++ file is committed to the repository, so firmware builds do
not require network access.  This helper exists only to make the provenance
and byte-for-byte regeneration of the vendor data auditable.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "embedded/boards/micoair-h743/bmi270_config_blob.cpp"
UPSTREAM_COMMIT = "41129fcfe39c583ee5462d79195741945d51c1fe"
UPSTREAM_URL = (
    "https://raw.githubusercontent.com/boschsensortec/"
    f"BMI270_SensorAPI/{UPSTREAM_COMMIT}/bmi270.c"
)
UPSTREAM_FILE_SHA256 = (
    "f6446867378bbcc90ea97ef6593555de8767ca20b799355c1b37c2cabb7b7b41"
)
BLOB_SHA256 = (
    "2d75e68e343a13ff99be98261dfbd99d9e8c6f267da9e3c5aeb883276ad178db"
)
BLOB_SIZE = 8192


def _download() -> bytes:
    with urllib.request.urlopen(UPSTREAM_URL, timeout=30) as response:
        source = response.read()
    digest = hashlib.sha256(source).hexdigest()
    if digest != UPSTREAM_FILE_SHA256:
        raise RuntimeError(
            "Bosch BMI270 source hash mismatch: "
            f"expected {UPSTREAM_FILE_SHA256}, got {digest}"
        )
    return source


def _extract(source: bytes) -> bytes:
    text = source.decode("utf-8")
    match = re.search(
        r"const uint8_t bmi270_config_file\[\] = \{(.*?)\};",
        text,
        re.DOTALL,
    )
    if match is None:
        raise RuntimeError("Bosch bmi270_config_file array not found")
    blob = bytes(
        int(token, 16)
        for token in re.findall(r"0x[0-9A-Fa-f]+", match.group(1))
    )
    digest = hashlib.sha256(blob).hexdigest()
    if len(blob) != BLOB_SIZE or digest != BLOB_SHA256:
        raise RuntimeError(
            "Bosch BMI270 blob identity mismatch: "
            f"size={len(blob)}, sha256={digest}"
        )
    return blob


def _render(blob: bytes) -> str:
    rows = []
    for offset in range(0, len(blob), 16):
        values = ", ".join(f"0x{value:02X}U" for value in blob[offset : offset + 16])
        rows.append(f"    {values},")
    body = "\n".join(rows)
    return f"""// SPDX-License-Identifier: BSD-3-Clause
// CATEGORY: flight_optional
// GENERATED FILE - DO NOT EDIT.
// Generator: tools/generate_micoair_bmi270_blob.py
// Source: {UPSTREAM_URL}
// Source SHA-256: {UPSTREAM_FILE_SHA256}
// Blob SHA-256: {BLOB_SHA256}
//
// Bosch Sensortec BMI270 SensorAPI is distributed under BSD-3-Clause.
// See https://github.com/boschsensortec/BMI270_SensorAPI/blob/{UPSTREAM_COMMIT}/LICENSE

#include <cstddef>
#include <cstdint>

namespace jihad::boards::micoair_h743 {{

extern const std::uint8_t kMicoAirBmi270ConfigBlob[] = {{
{body}
}};

extern const std::size_t kMicoAirBmi270ConfigBlobSize =
    sizeof(kMicoAirBmi270ConfigBlob);

static_assert(kMicoAirBmi270ConfigBlobSize == {BLOB_SIZE}U);

}}  // namespace jihad::boards::micoair_h743
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--check",
        action="store_true",
        help="fail if the committed generated file differs",
    )
    args = parser.parse_args()
    rendered = _render(_extract(_download()))
    if args.check:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding="ascii") != rendered:
            raise SystemExit(f"stale generated BMI270 blob: {OUTPUT}")
        return 0
    OUTPUT.write_text(rendered, encoding="ascii")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
