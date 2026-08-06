/**
 * Runtime contract tests for the Max-Q WASM boundary.
 *
 * Embind may expose registered enum fields as `{ value: number }` handles.
 * The application boundary must collapse those handles before Page 1.9 or
 * the signature validator observes the result.
 *
 * @req SR-DSN-Q-ENVELOPE-001 Rule #13 Rule #14 Rule #50
 */
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import type { QEnvelopeWireResult } from "@/lib/wasm/types";
import { QEnvelopeVerdict, StructuralClass } from "@/lib/wasm/types";
import { validateVehicleControlAuthority } from "@/lib/workflowGateValidator";

const wasm = vi.hoisted(() => ({
  evaluateQEnvelope: vi.fn(),
  structuralClass: {
    Hobby: { value: 0 },
    Amateur: { value: 1 },
    Sounding: { value: 2 },
    Tactical: { value: 3 },
    Exotic: { value: 4 },
  },
}));

vi.mock("@/lib/wasm/jihad-core", () => ({
  getJihadCore: vi.fn(async () => ({
    evaluate_q_envelope: wasm.evaluateQEnvelope,
    StructuralClass: wasm.structuralClass,
  })),
}));

import {
  evaluateQEnvelope,
  evaluateQEnvelopeSync,
  warmUpQEnvelope,
} from "@/composers/qEnvelope";

function validWire(
  overrides: Partial<QEnvelopeWireResult> = {},
): QEnvelopeWireResult {
  return {
    max_q_pa: 125_000,
    q_threshold_pa: 200_000,
    margin_ratio: 0.375,
    verdict: { value: QEnvelopeVerdict.Safe },
    applied_class: { value: StructuralClass.Sounding },
    ...overrides,
  };
}

beforeAll(async () => {
  await warmUpQEnvelope();
});

beforeEach(() => {
  wasm.evaluateQEnvelope.mockReset();
});

describe("Max-Q WASM enum contract", () => {
  it("normalizes Embind enum handles in the asynchronous path", async () => {
    wasm.evaluateQEnvelope.mockReturnValue(validWire());

    const result = await evaluateQEnvelope(125_000, StructuralClass.Sounding);
    expect(result).toEqual({
      max_q_pa: 125_000,
      q_threshold_pa: 200_000,
      margin_ratio: 0.375,
      verdict: QEnvelopeVerdict.Safe,
      applied_class: StructuralClass.Sounding,
    });
    expect(wasm.evaluateQEnvelope).toHaveBeenCalledWith(
      125_000,
      wasm.structuralClass.Sounding,
    );
    expect(
      validateVehicleControlAuthority({
        maneuveringMargin: 0.5,
        authoritySaturated: false,
        qVerdict: result.verdict,
        qMarginRatio: result.margin_ratio,
        staticStabilityBand: "ok",
      }),
    ).toEqual({ ok: true });
  });

  it("normalizes Embind enum handles in the warmed synchronous path", () => {
    wasm.evaluateQEnvelope.mockReturnValue(
      validWire({
        verdict: { value: QEnvelopeVerdict.Danger },
        applied_class: { value: StructuralClass.Tactical },
      }),
    );

    const result = evaluateQEnvelopeSync(350_000, StructuralClass.Tactical);
    expect(result?.verdict).toBe(QEnvelopeVerdict.Danger);
    expect(result?.applied_class).toBe(StructuralClass.Tactical);
    expect(typeof result?.verdict).toBe("number");
    expect(typeof result?.applied_class).toBe("number");
    expect(wasm.evaluateQEnvelope).toHaveBeenCalledWith(
      350_000,
      wasm.structuralClass.Tactical,
    );
  });

  it("accepts numeric enum fields from compatible generated builds", async () => {
    wasm.evaluateQEnvelope.mockReturnValue(
      validWire({
        verdict: QEnvelopeVerdict.Marginal,
        applied_class: StructuralClass.Amateur,
      }),
    );

    const result = await evaluateQEnvelope(80_000, StructuralClass.Amateur);
    expect(result.verdict).toBe(QEnvelopeVerdict.Marginal);
    expect(result.applied_class).toBe(StructuralClass.Amateur);
  });

  it.each([
    [
      "verdict",
      validWire({ verdict: { value: 99 } as never }),
      /Invalid QEnvelopeVerdict/,
    ],
    [
      "class",
      validWire({ applied_class: { value: 99 } as never }),
      /Invalid StructuralClass/,
    ],
    [
      "enum shape",
      validWire({ verdict: {} as never }),
      /Invalid QEnvelopeVerdict/,
    ],
    ["max-Q", validWire({ max_q_pa: Number.NaN }), /max_q_pa/],
    [
      "threshold",
      validWire({ q_threshold_pa: Number.POSITIVE_INFINITY }),
      /q_threshold_pa/,
    ],
    ["margin", validWire({ margin_ratio: Number.NaN }), /margin_ratio/],
  ] as const)(
    "fails loudly on an invalid %s wire value",
    async (_name, wire, message) => {
      wasm.evaluateQEnvelope.mockReturnValue(wire);
      await expect(
        evaluateQEnvelope(125_000, StructuralClass.Sounding),
      ).rejects.toThrow(message);
    },
  );

  it("fails loudly instead of coercing an unknown structural-class input", async () => {
    wasm.evaluateQEnvelope.mockReturnValue(validWire());
    await expect(evaluateQEnvelope(125_000, 99 as never)).rejects.toThrow(
      /Invalid StructuralClass input/,
    );
    expect(wasm.evaluateQEnvelope).not.toHaveBeenCalled();
  });
});
