"""Rule #59 — unit tests for `tools/check_reference_naming.py`
(Rule #35 / Domain-Named Identifiers).

The gate flags code identifiers (file basenames, registry ids, scenario
names, declared symbols) that embed an author surname or chapter token
instead of the engineering concept. References belong in *citations*
(comments, SR text, meta.yaml::source), never in the *identity*.

The 5 mandatory test cases per Rule #59:
 1. negative — `zarchan_engagement_2d` (author surname token) flagged;
 `pn_ch2_engagement` (chapter token) flagged.
 2. positive — `engagement_2d` (concept-only) passes;
 `us_standard_1976` (canonical standard) passes; `naca_1135` passes.
 3. allow-list / waiver — `STANDARD_TOKENS` (us/standard/wmm/wgs84/...)
 never flagged; `MOCK_DEBT::reference_naming_debt::identifier: X`
 is honored.
 4. edge — substrings inside larger tokens (e.g. `sola` inside `console`
 or `isolate`) are NOT false-positives because the tokenizer splits
 on separators only.
 5. smoke — `_offending_token` runs on real identifiers; CLI exits with
 documented codes.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_reference_naming.py"


def _load_gate():
 spec = importlib.util.spec_from_file_location("check_reference_naming", GATE_PATH)
 assert spec is not None and spec.loader is not None
 mod = importlib.util.module_from_spec(spec)
 sys.modules[spec.name] = mod
 spec.loader.exec_module(mod)
 return mod


@pytest.fixture()
def gate():
 return _load_gate()


# ---------------------------------------------------------------------------
# 1. Negative — author surname / chapter token in identifier
# ---------------------------------------------------------------------------


def test_negative_author_surname_in_filename(gate) -> None:
 assert gate._offending_token("zarchan_engagement_2d.hpp") == "zarchan"


def test_negative_chapter_token_in_id(gate) -> None:
 """`ch2` (chapter 2) is a chapter token."""
 assert gate._offending_token("pn_ch2_engagement") == "ch2"


def test_negative_jackson_apl_caught(gate) -> None:
 """`jackson` is in AUTHOR_TOKENS. Note: `apl` is in STANDARD_TOKENS
 (Applied Physics Laboratory), so the chain offending token is
 `jackson`, not `apl`."""
 assert gate._offending_token("jackson_apl_mach3_alpha10") == "jackson"


def test_negative_bryson_ho_baseline(gate) -> None:
 """Both `bryson` and `ho` are AUTHOR_TOKENS. `_offending_token` returns
 the FIRST offender (the order depends on tokenization, which yields
 `bryson` first here)."""
 hit = gate._offending_token("bryson_ho_double_integrator")
 assert hit in {"bryson", "ho"}


def test_negative_listing_token_in_id(gate) -> None:
 assert gate._offending_token("foo_listing12_bar") == "listing12"


# ---------------------------------------------------------------------------
# 2. Positive — concept-only / canonical standards pass
# ---------------------------------------------------------------------------


def test_positive_concept_only_passes(gate) -> None:
 assert gate._offending_token("engagement_2d.hpp") is None
 assert gate._offending_token("pn_engagement") is None
 assert gate._offending_token("three_loop_mach3_alpha10") is None


def test_positive_us_standard_atmosphere_passes(gate) -> None:
 """`us`, `standard`, `atmosphere`, `1976` are all STANDARD_TOKENS."""
 assert gate._offending_token("us_standard_atmosphere_1976.csv") is None


def test_positive_wgs84_wmm_naca_pass(gate) -> None:
 names = ("wgs84_earth_model", "wmm_field_table", "naca_1135")
 results = {n: gate._offending_token(n) for n in names}
 assert all(v is None for v in results.values()), results


def test_positive_mil_std_iso_pass(gate) -> None:
 names = ("mil_std_1797a_envelope", "iso_8601_timestamp")
 results = {n: gate._offending_token(n) for n in names}
 assert all(v is None for v in results.values()), results


# ---------------------------------------------------------------------------
# 3. Allow-list / waiver — MOCK_DEBT loader + STANDARD_TOKENS pin
# ---------------------------------------------------------------------------


def test_allow_list_standard_tokens_complete(gate) -> None:
 """Pin the canonical standards set so a future edit can't accidentally
 remove (or surreptitiously add an author surname to) the allow-list."""
 must_include = {"us", "standard", "1976", "wmm", "wgs84", "naca",
 "noaa", "nima", "iso", "mil", "std", "do", "ieee", "rfc",
 "agard", "icao", "rtca", "nasa", "jpl", "apl"}
 assert must_include <= gate.STANDARD_TOKENS


def test_allow_list_author_tokens_pinned(gate) -> None:
 """Pin the AUTHOR_TOKENS set (must include the founding instances)."""
 must_include = {"zarchan", "bryson", "jackson", "markley",
 "stengel", "stevens"}
 assert must_include <= gate.AUTHOR_TOKENS


def test_allow_list_load_debt_returns_set(gate) -> None:
 """`_load_debt` returns a set of waived identifiers (possibly empty)."""
 waived = gate._load_debt()
 assert isinstance(waived, set)


# ---------------------------------------------------------------------------
# 4. Edge — substring false-positives, separator tokenization
# ---------------------------------------------------------------------------


def test_edge_substring_inside_larger_word_not_matched(gate) -> None:
 """`sola` is an AUTHOR_TOKEN but `console` / `isolate` / `solar` contain
 the substring without being the token. The tokenizer splits on
 separators only, so these pass."""
 assert gate._offending_token("console_logger") is None
 assert gate._offending_token("isolate_module") is None
 assert gate._offending_token("solar_array_v2") is None


def test_edge_camel_case_split_via_split_identifier(gate) -> None:
 """`_split_identifier` splits camelCase tokens so `ZarchanEngagement2DConfig`
 yields ['zarchan', 'engagement', '2', 'd', 'config'] — `zarchan` caught."""
 tokens = gate._split_identifier("ZarchanEngagement2DConfig")
 assert "zarchan" in tokens
 assert gate._offending(tokens) == "zarchan"


def test_edge_empty_string_no_tokens(gate) -> None:
 assert gate._tokens("") == []
 assert gate._offending([]) is None


def test_edge_chapter_regex_strictly_ch_plus_digits(gate) -> None:
 """`ch` alone is NOT a chapter token (would false-positive on `arch`,
 `match`). Only `ch<digits>` matches."""
 assert gate.CHAPTER_RE.match("ch2")
 assert gate.CHAPTER_RE.match("chapter5")
 assert gate.CHAPTER_RE.match("listing")
 assert not gate.CHAPTER_RE.match("ch")
 assert not gate.CHAPTER_RE.match("arch")


# ---------------------------------------------------------------------------
# 5. Smoke — live repo + CLI exit codes
# ---------------------------------------------------------------------------


def test_smoke_cli_returns_documented_exit_codes() -> None:
 result = subprocess.run(
 [sys.executable, str(GATE_PATH)],
 capture_output=True,
 text=True,
 cwd=str(REPO_ROOT),
 timeout=60,
 )
 assert result.returncode in (0, 1)
