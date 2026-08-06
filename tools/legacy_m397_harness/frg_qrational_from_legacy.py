#!/usr/bin/env python3
"""Convert legacy PILOT.CPP gain expressions into FRG catalog q-rationals.

The archived autopilots schedule every gain on the legacy dynamic-pressure
variable ``q`` (``q_v4``), which is NOT pascals: ``DynPress()`` forms it as
``V^2 / 2^(13.995 + h*1.45e-4)``, giving ``q_v4 ~= qbar_Pa * 1e-4``.

The FRG catalog stores each gain as a rational function of REAL qbar in Pa::

    K(qbar) = (num[0] + num[1]*qbar + num[2]*qbar^2 + ...)
            / (den[0] + den[1]*qbar + den[2]*qbar^2 + ...)

So a legacy expression written in ``q_v4`` is converted by substituting
``q_v4 = QV4_PER_PA * qbar`` into both polynomials, i.e. scaling the
coefficient of ``q_v4^k`` by ``QV4_PER_PA^k``.

Hand-converting dozens of literal chains is error-prone, so this module does it
symbolically from the literal legacy numbers and self-checks against the
coefficients already published in the raj catalog (Rule #59: the converter has
its own test).

Run ``python3 tools/legacy_m397_harness/frg_qrational_from_legacy.py --verify``
to execute the raj cross-check.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from fractions import Fraction
from typing import Sequence

# q_v4 = QV4_PER_PA * qbar_Pa. DynPress() divides by 2^(13.995 + h*1.45e-4);
# 2^13.995 = 16307.6..., and the catalog convention already in use for raj is
# the exact decimal 1e-4 (see rocket_properties.yaml den: [0.0, 0.0001]).
QV4_PER_PA = Fraction(1, 10_000)


@dataclass(frozen=True)
class Poly:
    """Polynomial in q_v4, ascending powers: c[0] + c[1]*q + c[2]*q^2 + ..."""

    coeffs: tuple[Fraction, ...]

    @staticmethod
    def of(*values: float | int | str | Fraction) -> "Poly":
        return Poly(tuple(Fraction(str(v)) for v in values))

    def __mul__(self, other: "Poly | float | int | str | Fraction") -> "Poly":
        if not isinstance(other, Poly):
            scale = Fraction(str(other))
            return Poly(tuple(c * scale for c in self.coeffs))
        out = [Fraction(0)] * (len(self.coeffs) + len(other.coeffs) - 1)
        for i, a in enumerate(self.coeffs):
            for j, b in enumerate(other.coeffs):
                out[i + j] += a * b
        return Poly(tuple(out))

    __rmul__ = __mul__

    def __add__(self, other: "Poly") -> "Poly":
        width = max(len(self.coeffs), len(other.coeffs))
        left = self.coeffs + (Fraction(0),) * (width - len(self.coeffs))
        right = other.coeffs + (Fraction(0),) * (width - len(other.coeffs))
        return Poly(tuple(a + b for a, b in zip(left, right)))

    def to_qbar(self) -> tuple[Fraction, ...]:
        """Substitute q_v4 = QV4_PER_PA * qbar."""
        return tuple(c * QV4_PER_PA**k for k, c in enumerate(self.coeffs))

    def eval_qv4(self, q: float) -> float:
        return sum(float(c) * q**k for k, c in enumerate(self.coeffs))


@dataclass(frozen=True)
class Rational:
    """A legacy gain K(q_v4) = scale * num(q_v4) / den(q_v4)."""

    num: Poly
    den: Poly
    scale: Fraction = Fraction(1)

    @staticmethod
    def over_q(*scale_factors: float | int | str, offset: float | int | str = 0,
               inverse_term: float | int | str = 0) -> "Rational":
        """The pervasive legacy shape ``A*B*C*(inverse_term/q + offset)``."""
        scale = Fraction(1)
        for factor in scale_factors:
            scale *= Fraction(str(factor))
        return Rational(
            num=Poly.of(inverse_term, offset),
            den=Poly.of(0, 1),
            scale=scale,
        )

    def catalog(self) -> tuple[list[float], list[float]]:
        num = (self.num * self.scale).to_qbar()
        den = self.den.to_qbar()
        return [float(c) for c in num], [float(c) for c in den]

    def eval_qv4(self, q: float) -> float:
        return float(self.scale) * self.num.eval_qv4(q) / self.den.eval_qv4(q)

    def eval_catalog(self, qbar_pa: float) -> float:
        num, den = self.catalog()
        top = sum(c * qbar_pa**k for k, c in enumerate(num))
        bottom = sum(c * qbar_pa**k for k, c in enumerate(den))
        return top / bottom


def render(name: str, rational: Rational) -> str:
    num, den = rational.catalog()
    fmt = lambda seq: "[" + ", ".join(f"{v:.17g}" for v in seq) + "]"
    return f"{name}_num: {fmt(num)}\n{name}_den: {fmt(den)}"


# ---------------------------------------------------------------------------
# Self-check: reproduce coefficients already published in the raj catalog from
# the legacy literal chains they were converted from.
# ---------------------------------------------------------------------------
_RAJ_CASES: Sequence[tuple[str, Rational, list[float], list[float]]] = (
    # raj rocket_properties.yaml boost_1 k_att, from v4 .555408*(4.5/q + .35)
    (
        "raj boost_1 k_att = 0.555408*(4.5/q + 0.35)",
        Rational.over_q("0.555408", inverse_term="4.5", offset="0.35"),
        [2.499336, 1.943928e-05],
        [0.0, 0.0001],
    ),
    # raj boost_1 low-q k_roll_att, from v4 0.45*(0.0687*q + 3)/q
    (
        "raj boost_1 k_roll_att = 0.45*(0.0687*q + 3.0)/q",
        Rational(num=Poly.of(3.0, 0.0687), den=Poly.of(0, 1), scale=Fraction("0.45")),
        [1.35, 3.0915e-06],
        [0.0, 0.0001],
    ),
    # raj boost_1 low-q k_roll_int, from v4 0.8*(0.094*q + 0.58)/q
    (
        "raj boost_1 k_roll_int = 0.8*(0.094*q + 0.58)/q",
        Rational(num=Poly.of(0.58, 0.094), den=Poly.of(0, 1), scale=Fraction("0.8")),
        [0.464, 7.52e-06],
        [0.0, 0.0001],
    ),
)


def verify() -> int:
    failures = 0
    for label, rational, want_num, want_den in _RAJ_CASES:
        got_num, got_den = rational.catalog()
        ok_num = len(got_num) == len(want_num) and all(
            abs(a - b) <= 1e-12 * max(1.0, abs(b)) for a, b in zip(got_num, want_num)
        )
        ok_den = len(got_den) == len(want_den) and all(
            abs(a - b) <= 1e-15 for a, b in zip(got_den, want_den)
        )
        # Independent check: the catalog form evaluated at real qbar must equal
        # the legacy form evaluated at the corresponding q_v4.
        residual = 0.0
        for qbar in (1.0e3, 1.0e4, 1.0e5, 5.0e5):
            legacy = rational.eval_qv4(qbar * float(QV4_PER_PA))
            catalog = rational.eval_catalog(qbar)
            residual = max(residual, abs(legacy - catalog) / max(1e-30, abs(legacy)))
        status = "OK " if (ok_num and ok_den and residual < 1e-12) else "FAIL"
        if status == "FAIL":
            failures += 1
        print(f"[{status}] {label}")
        print(f"        num {got_num}  (expected {want_num})")
        print(f"        den {got_den}  (expected {want_den})")
        print(f"        max relative legacy-vs-catalog residual {residual:.3e}")
    if failures:
        print(f"\n{failures} case(s) FAILED")
        return 1
    print(f"\nall {len(_RAJ_CASES)} raj cross-checks reproduced exactly")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true",
                        help="cross-check against published raj coefficients")
    args = parser.parse_args(argv)
    if args.verify:
        return verify()
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
