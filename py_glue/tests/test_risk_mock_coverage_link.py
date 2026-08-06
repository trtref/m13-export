"""Canonical Stage-6 deep-link coverage for the hardware risk signal."""

from m13_py.server.risk.collectors.mock_coverage import assess_mock_coverage


REVIEW_LINK = "/stage/hardware/configurator?mode=review"


def test_all_mock_coverage_outcomes_link_to_unified_review_mode() -> None:
    cases = (
        {"inventory": "synthetic"},
        {"wiring": "legacy_pre_J_HSH"},
        {"inventory": "hardware", "wiring": "hardware"},
    )

    signals = [assess_mock_coverage(sources) for sources in cases]

    assert {signal.link for signal in signals} == {REVIEW_LINK}
    assert "evidence record" in signals[0].detail
    assert "evidence record" in signals[1].detail
    assert "real hardware" in signals[2].detail
