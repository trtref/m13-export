"""J-R7.36.8 — Bang-Bang RCS guidance params are surfaced end-to-end.

The factory now builds ``BangBangConfig`` from the operator's GuidanceParams
overrides (λ / U_max / ε, Wertz §18.6) instead of the bare default; each unset
field keeps the C++ default. Closes the bang-bang half of
``MOCK_DEBT::guidance-config-params-ui-reach``.
"""

from __future__ import annotations

import pytest

from m13_py.server.schemas import GuidanceParams

try:
    from m13_py.server.gnc_factories import _make_bang_bang_config, build_guidance_backend
    _HAVE = True
except Exception:  # pragma: no cover
    _HAVE = False

pytestmark = pytest.mark.skipif(not _HAVE, reason="pybind gnc unavailable")


def test_config_honors_overrides():
    cfg = _make_bang_bang_config(
        GuidanceParams(bang_bang_lambda=1.5, bang_bang_u_max_mps2=50.0,
                       bang_bang_epsilon=0.1))
    assert cfg.lambda_ == pytest.approx(1.5)
    assert cfg.U_max == pytest.approx(50.0)
    assert cfg.epsilon == pytest.approx(0.1)


def test_config_defaults_when_none_or_empty():
    for p in (None, GuidanceParams()):
        cfg = _make_bang_bang_config(p)
        assert cfg.lambda_ == pytest.approx(0.5)   # BangBangConfig C++ defaults
        assert cfg.U_max == pytest.approx(20.0)
        assert cfg.epsilon == pytest.approx(0.4)


def test_partial_override_keeps_other_defaults():
    cfg = _make_bang_bang_config(GuidanceParams(bang_bang_u_max_mps2=80.0))
    assert cfg.U_max == pytest.approx(80.0)
    assert cfg.lambda_ == pytest.approx(0.5)       # untouched → default
    assert cfg.epsilon == pytest.approx(0.4)


def test_factory_builds_bang_bang_with_params():
    # End-to-end: build_guidance_backend("bang-bang", params=...) dispatches via
    # _make_bang_bang_config (the override-honoring is proven by the unit tests
    # above; here we confirm the factory path accepts params + builds the law).
    law = build_guidance_backend(
        "bang-bang", params=GuidanceParams(bang_bang_u_max_mps2=42.0))
    assert law is not None


def test_schema_rejects_out_of_range():
    with pytest.raises(Exception):
        GuidanceParams(bang_bang_lambda=-1.0)   # gt=0.0
    with pytest.raises(Exception):
        GuidanceParams(bang_bang_u_max_mps2=999.0)  # le=200.0
