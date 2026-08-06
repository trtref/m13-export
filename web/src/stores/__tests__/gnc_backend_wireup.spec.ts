// SPDX-License-Identifier: Apache-2.0
//
// R7.1.1 — Vitest regression guard for the GNC backend wire-up
// (Fissure B closure).
//
// Locks four contracts:
//
//   1. When `useGncStore.draft.{navigation, control, allocation}` carry
//      a chosen backend AND `guidance.perPhase.terminal` is set, the
//      payload sent by `useSimStore.startMockRun()` carries those four
//      ids in `navigation_backend / guidance_backend / control_backend /
//      allocation_backend`. This is the actual Fissure B closure: the
//      operator's Stage 3 picks reach the server.
//
//   2. Guidance phase priority is `terminal > coast > boost` — matches
//      the priority chain that `build_chain_for_request()` collapses on
//      the server. The single-stage host Simulator runs one law for
//      the whole flight, so we need a single value.
//
//   3. When the operator has not yet touched Stage 3 (all sub-drafts
//      `null`), the wire payload carries `null` for every backend
//      field — the server falls through to its legacy open-loop path
//      (`sim.run()`) and the run stays bit-exact with pre-R7.1.1.
//
//   4. Mixing partial selections (e.g. only `control` set, no
//      `navigation`) forwards the set fields and leaves the rest
//      `null` — the server's chain builder applies passthrough
//      defaults for the missing legs.
//
// @req SR-CTL-WIRE-001 SR-CTL-WIRE-002 SR-CTL-WIRE-003
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setActivePinia, createPinia } from "pinia";

import { api } from "../../api/client";
import { useSimStore } from "../useSimStore";
import { useGncStore } from "../useGncStore";

beforeEach(() => {
  vi.restoreAllMocks();
  setActivePinia(createPinia());
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
});

afterEach(() => {
  vi.restoreAllMocks();
});

function mockRunResponse() {
  return {
    data: {
      preset: "single_stage_tactical",
      duration: 0,
      steps: 0,
      final_time: 0,
      max_altitude: 0,
      flight_phase_final: 0,
      history: [],
    },
  };
}

function lastPostBody(spy: {
  mock: { calls: unknown[][] };
}): Record<string, unknown> {
  const calls = spy.mock.calls;
  const call = calls[calls.length - 1] as unknown as [
    string,
    Record<string, unknown>,
  ];
  return call[1];
}

describe("GNC backend wire-up (Fissure B closure)", () => {
  it("forwards all four backend ids to /api/runs when Stage 3 is fully populated", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    const gnc = useGncStore();
    gnc.update({
      navigation: { backend: "ekf15", q: [], r: [] },
      guidance: { perPhase: { terminal: "pn" }, pnGain: 3 },
      control: { backend: "lqr", gains: { kp: 1, ki: 0, kd: 0 } },
      allocation: { backend: "fins", mixer: null },
    });

    const sim = useSimStore();
    await sim.startMockRun();

    const body = lastPostBody(spy);
    expect(body.navigation_backend).toBe("ekf15");
    expect(body.guidance_backend).toBe("pn");
    expect(body.control_backend).toBe("lqr");
    expect(body.allocation_backend).toBe("fins");
  });

  it("converts the legacy per-phase schedule into a guidance_program (J-GNC-FP)", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);
    const gnc = useGncStore();
    gnc.update({
      guidance: {
        perPhase: { boost: "pitch-program", coast: "lambert", terminal: "pn" },
        pnGain: 4,
      },
    });
    await useSimStore().startMockRun();
    const body = lastPostBody(spy);
    // The legacy boost/coast/terminal buckets are NO LONGER sent as
    // guidance_per_phase (the server now 422s a non-null value). They are
    // converted into an explicit guidance_program: boost→burnout,
    // coast→Terminal(11), terminal→manual (last segment runs to end-of-flight).
    expect(body.guidance_per_phase).toBeNull();
    expect(body.guidance_program).toEqual([
      { law_id: "pitch-program", guard: "burnout", guard_value: null },
      { law_id: "lambert", guard: "flight_phase_reached", guard_value: 11 },
      { law_id: "pn", guard: "manual", guard_value: null },
    ]);
    // guidance_backend still sent (collapsed) as the single-law fallback.
    expect(body.guidance_backend).toBe("pn");
  });

  it("forces the last converted segment to a terminal guard when no terminal bucket", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);
    const gnc = useGncStore();
    gnc.update({
      guidance: {
        perPhase: { boost: "pitch-program", coast: "pn" },
        pnGain: 4,
      },
    });
    await useSimStore().startMockRun();
    const body = lastPostBody(spy);
    // coast is the last present bucket, so its flight_phase_reached guard is
    // rewritten to `manual` (the server requires the last segment to run to
    // end-of-flight). No silent invalid program reaches the wire.
    expect(body.guidance_program).toEqual([
      { law_id: "pitch-program", guard: "burnout", guard_value: null },
      { law_id: "pn", guard: "manual", guard_value: null },
    ]);
    expect(body.guidance_per_phase).toBeNull();
  });

  it("sends guidance_per_phase=null and guidance_program=null when Stage 3 guidance is untouched", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);
    await useSimStore().startMockRun();
    expect(lastPostBody(spy).guidance_per_phase).toBeNull();
    expect(lastPostBody(spy).guidance_program).toBeNull();
  });

  it("prefers terminal > coast > boost for guidance phase priority", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    // Case A — only boost set.
    const gncA = useGncStore();
    gncA.update({
      guidance: { perPhase: { boost: "apn" }, pnGain: 3 },
    });
    await useSimStore().startMockRun();
    expect(lastPostBody(spy).guidance_backend).toBe("apn");

    // Case B — terminal beats boost.
    setActivePinia(createPinia());
    spy.mockClear();
    const gncB = useGncStore();
    gncB.update({
      guidance: {
        perPhase: { boost: "apn", terminal: "pn" },
        pnGain: 3,
      },
    });
    await useSimStore().startMockRun();
    expect(lastPostBody(spy).guidance_backend).toBe("pn");

    // Case C — coast beats boost when terminal is absent.
    setActivePinia(createPinia());
    spy.mockClear();
    const gncC = useGncStore();
    gncC.update({
      guidance: {
        perPhase: { boost: "apn", coast: "pn" },
        pnGain: 3,
      },
    });
    await useSimStore().startMockRun();
    expect(lastPostBody(spy).guidance_backend).toBe("pn");
  });

  it("defaults every backend field to null when Stage 3 is untouched", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    // Do NOT populate useGncStore — leave the freshGncDraft() defaults
    // (all sub-drafts null).
    const sim = useSimStore();
    await sim.startMockRun();

    const body = lastPostBody(spy);
    expect(body.navigation_backend).toBeNull();
    expect(body.guidance_backend).toBeNull();
    expect(body.control_backend).toBeNull();
    expect(body.allocation_backend).toBeNull();
  });

  it("forwards a partial selection (only control set) and leaves the rest null", async () => {
    const spy = vi
      .spyOn(api, "post")
      .mockResolvedValue(mockRunResponse() as never);

    const gnc = useGncStore();
    gnc.update({
      control: { backend: "three-loop", gains: { kp: 1, ki: 0, kd: 0 } },
    });

    const sim = useSimStore();
    await sim.startMockRun();

    const body = lastPostBody(spy);
    expect(body.control_backend).toBe("three-loop");
    // Server side applies passthrough/truth for the missing legs.
    expect(body.navigation_backend).toBeNull();
    expect(body.guidance_backend).toBeNull();
    expect(body.allocation_backend).toBeNull();
  });
});
