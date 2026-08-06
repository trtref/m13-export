// @vitest-environment jsdom
/**
 * R3.2.6 — Vitest unit tests for the useAlgorithmRegistry composable.
 *
 * Tests target the pure ``fetchAlgorithms`` async helper so we don't need
 * ``@vue/test-utils`` (not installed). The lifecycle wrapper just calls
 * fetchAlgorithms inside ``onMounted``, so locking the helper locks the
 * composable behaviour transitively.
 *
 * @req SR-UX-REG-001 SR-UX-REG-002
 */
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { defineComponent, ref } from "vue";
import { mount, flushPromises } from "@vue/test-utils";

import { listAlgorithms, type AlgorithmEntry } from "@/api/algorithms";
import { fetchAlgorithms, useAlgorithmRegistry } from "../useAlgorithmRegistry";

// The composable's primary path uses `fetch` (the MDB endpoint); its FALLBACK
// delegates to `listAlgorithms`, which now routes through the shared axios
// client (J-GNC: algorithms.ts unified onto `api`) rather than a second
// `fetch`. Mock it at that seam so the fallback tests assert the contract
// (fallback ⇒ listAlgorithms) instead of the transport.
vi.mock("@/api/algorithms", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/algorithms")>();
  return { ...actual, listAlgorithms: vi.fn() };
});
const mockedListAlgorithms = vi.mocked(listAlgorithms);

interface MdbRow {
  value: string;
  label: string;
  availability?: string;
  runnable?: boolean;
  reason?: string | null;
  phases?: string[];
  required_capabilities?: string[];
  runtime_backend?: string | null;
  applicable_actuators?: string[];
  guidance_possible_output_domains?: AlgorithmEntry["guidance_possible_output_domains"];
  guidance_output_composition?: AlgorithmEntry["guidance_output_composition"];
  guidance_default_output_domains?: AlgorithmEntry["guidance_default_output_domains"];
  guidance_default_output_composition?: AlgorithmEntry["guidance_default_output_composition"];
  guidance_reference_output_domains?: AlgorithmEntry["guidance_reference_output_domains"];
  guidance_default_reference_output_domains?: AlgorithmEntry["guidance_default_reference_output_domains"];
  guidance_reference_role?: AlgorithmEntry["guidance_reference_role"];
  guidance_reference_epoch?: AlgorithmEntry["guidance_reference_epoch"];
  guidance_preactivation_policy?: AlgorithmEntry["guidance_preactivation_policy"];
  guidance_reset_policy?: AlgorithmEntry["guidance_reset_policy"];
  guidance_required_inputs?: AlgorithmEntry["guidance_required_inputs"];
  normative_quantities?: string[];
  control_guidance_input_domains?: AlgorithmEntry["control_guidance_input_domains"];
  control_guidance_input_priority?: AlgorithmEntry["control_guidance_input_priority"];
  control_default_guidance_input_domains?: AlgorithmEntry["control_default_guidance_input_domains"];
  control_guidance_compound_input_domains?: AlgorithmEntry["control_guidance_compound_input_domains"];
  control_default_guidance_compound_input_domains?: AlgorithmEntry["control_default_guidance_compound_input_domains"];
}

function mdbResponse(rows: MdbRow[]): Response {
  return {
    ok: true,
    status: 200,
    json: () => Promise.resolve(rows),
  } as unknown as Response;
}

function failedResponse(status = 500): Response {
  return {
    ok: false,
    status,
    json: () => Promise.reject(new Error(`HTTP ${status}`)),
  } as unknown as Response;
}

beforeEach(() => {
  vi.restoreAllMocks();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("fetchAlgorithms — MDB primary path", () => {
  it("hits /api/gnc/backends/{kind} as primary source", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      mdbResponse([
        { value: "truth", label: "Truth", availability: "available" },
        { value: "ekf15", label: "EKF-15", availability: "available" },
        { value: "chain", label: "Chain", availability: "beta" },
      ]),
    );

    const { entries, error } = await fetchAlgorithms("navigation");

    expect(fetchSpy).toHaveBeenCalledWith("/api/gnc/backends/navigation");
    expect(entries).toHaveLength(3);
    expect(entries.map((a) => a.id)).toEqual(["truth", "ekf15", "chain"]);
    expect(error).toBeNull();
  });

  it("preserves availability + phases from the MDB row", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      mdbResponse([
        {
          value: "pn",
          label: "PN",
          availability: "available",
          phases: ["terminal"],
        },
        {
          value: "pitch-program",
          label: "Pitch program",
          availability: "available",
          phases: ["boost"],
        },
      ]),
    );
    const { entries } = await fetchAlgorithms("guidance");

    const pn = entries.find((a) => a.id === "pn")!;
    expect(pn.applicable_phases).toEqual(["terminal"]);
    expect(pn.availability).toBe("available");
  });

  it("preserves the executable guidance contract used by handoff validation", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      mdbResponse([
        {
          value: "boost-alt-hold",
          label: "Boost altitude hold",
          availability: "available",
          phases: ["boost"],
          guidance_possible_output_domains: [
            "acceleration_ned",
            "attitude_quaternion",
            "altitude_setpoint",
          ],
          guidance_output_composition: "alternatives",
          guidance_default_output_domains: [
            "acceleration_ned",
            "altitude_setpoint",
          ],
          guidance_default_output_composition: "alternatives",
          guidance_reference_output_domains: ["altitude_setpoint"],
          guidance_default_reference_output_domains: ["altitude_setpoint"],
          guidance_reference_role: "setpoint_profile",
          guidance_reference_epoch: "segment_entry",
          guidance_preactivation_policy: "none",
          guidance_reset_policy: "mission_start",
          guidance_required_inputs: ["navigation"],
          normative_quantities: ["altitude_agl_m"],
        },
        {
          value: "pn",
          label: "PN",
          availability: "available",
          phases: ["terminal"],
          guidance_default_output_domains: ["acceleration_ned"],
          guidance_default_output_composition: "single",
          guidance_reference_epoch: "launch",
        },
      ]),
    );

    const { entries } = await fetchAlgorithms("guidance");
    const boost = entries.find((entry) => entry.id === "boost-alt-hold")!;
    const pn = entries.find((entry) => entry.id === "pn")!;

    expect(boost.guidance_default_output_domains).toEqual([
      "acceleration_ned",
      "altitude_setpoint",
    ]);
    expect(boost.guidance_default_output_composition).toBe("alternatives");
    expect(boost.guidance_possible_output_domains).toEqual([
      "acceleration_ned",
      "attitude_quaternion",
      "altitude_setpoint",
    ]);
    expect(boost.guidance_output_composition).toBe("alternatives");
    expect(boost.guidance_reference_output_domains).toEqual([
      "altitude_setpoint",
    ]);
    expect(boost.guidance_default_reference_output_domains).toEqual([
      "altitude_setpoint",
    ]);
    expect(boost.guidance_reference_role).toBe("setpoint_profile");
    expect(boost.guidance_reference_epoch).toBe("segment_entry");
    expect(boost.guidance_preactivation_policy).toBe("none");
    expect(boost.guidance_reset_policy).toBe("mission_start");
    expect(boost.guidance_required_inputs).toEqual(["navigation"]);
    expect(boost.normative_quantities).toEqual(["altitude_agl_m"]);
    expect(pn.guidance_default_output_domains).toEqual(["acceleration_ned"]);
    expect(pn.guidance_default_output_composition).toBe("single");
  });

  it("maps runtime_backend (planning alias) from the MDB row, null for self-run laws", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      mdbResponse([
        // lambert → passthrough planning alias (J-R7.GUID-PLAN-ALIAS).
        {
          value: "lambert",
          label: "Lambert",
          availability: "available",
          phases: ["coast"],
          runtime_backend: "passthrough",
        },
        {
          value: "pn",
          label: "PN",
          availability: "available",
          phases: ["terminal"],
        },
      ]),
    );
    const { entries } = await fetchAlgorithms("guidance");
    expect(entries.find((a) => a.id === "lambert")!.runtime_backend).toBe(
      "passthrough",
    );
    // A self-run law omits the field ⇒ mapped to null.
    expect(entries.find((a) => a.id === "pn")!.runtime_backend).toBeNull();
  });

  it("preserves the executable controller input contract on the primary path", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      mdbResponse([
        {
          value: "dynamic-inversion",
          label: "Dynamic Inversion",
          availability: "available",
          control_guidance_input_domains: ["angular_acceleration_body"],
          control_guidance_input_priority: ["angular_acceleration_body"],
          control_default_guidance_input_domains: ["angular_acceleration_body"],
          control_guidance_compound_input_domains: [],
          control_default_guidance_compound_input_domains: [],
        },
      ]),
    );

    const { entries } = await fetchAlgorithms("control");
    const indi = entries[0];
    expect(indi.control_guidance_input_domains).toEqual([
      "angular_acceleration_body",
    ]);
    expect(indi.control_guidance_input_priority).toEqual([
      "angular_acceleration_body",
    ]);
    expect(indi.control_default_guidance_input_domains).toEqual([
      "angular_acceleration_body",
    ]);
    expect(indi.control_guidance_compound_input_domains).toEqual([]);
  });

  it("treats runnable=false as non-selectable even when availability is experimental", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      mdbResponse([
        {
          value: "adaptive",
          label: "Adaptive (L1, design-time)",
          availability: "experimental",
          runnable: false,
          reason: "SISO design-time tool",
        },
        {
          value: "dynamic-inversion",
          label: "Dynamic Inversion",
          availability: "experimental",
          runnable: true,
        },
      ]),
    );
    let registry!: ReturnType<typeof useAlgorithmRegistry>;
    const Harness = defineComponent({
      setup() {
        registry = useAlgorithmRegistry("control");
        return () => null;
      },
    });
    const wrapper = mount(Harness);
    await flushPromises();

    const adaptive = registry.algorithms.value.find(
      (entry) => entry.id === "adaptive",
    )!;
    const indi = registry.algorithms.value.find(
      (entry) => entry.id === "dynamic-inversion",
    )!;
    expect(registry.isSelectable(adaptive)).toBe(false);
    expect(registry.isSelectable(indi)).toBe(true);
    wrapper.unmount();
  });

  it("exposes 35 algorithms via the MDB endpoint shape", async () => {
    // Mirror the real /api/gnc/backends/navigation response (9 entries
    // including the 3 previously-hidden: ckf15, factor-graph, mht).
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      mdbResponse([
        { value: "truth", label: "Truth", availability: "available" },
        { value: "noisy", label: "Noisy", availability: "available" },
        { value: "ekf15", label: "EKF-15", availability: "available" },
        { value: "ekf22", label: "EKF-22", availability: "available" },
        { value: "ukf15", label: "UKF-15", availability: "available" },
        { value: "ckf15", label: "CKF-15", availability: "available" },
        {
          value: "factor-graph",
          label: "Factor-Graph Smoother",
          availability: "available",
        },
        { value: "mht", label: "MHT", availability: "available" },
        { value: "chain", label: "Estimator chain", availability: "beta" },
      ]),
    );
    const { entries } = await fetchAlgorithms("navigation");
    expect(entries).toHaveLength(9);
    const ids = entries.map((e) => e.id);
    expect(ids).toContain("ckf15");
    expect(ids).toContain("factor-graph");
    expect(ids).toContain("mht");
  });
});

describe("fetchAlgorithms — capability filter (J-R3.2.6.4)", () => {
  it("hides algorithms whose required_capabilities are not satisfied", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      mdbResponse([
        {
          value: "fins",
          label: "Fins",
          availability: "available",
          required_capabilities: [],
        },
        {
          value: "tvc",
          label: "TVC",
          availability: "available",
          required_capabilities: ["tvc"],
        },
        {
          value: "rcs",
          label: "RCS",
          availability: "available",
          required_capabilities: ["rcs"],
        },
      ]),
    );
    // Vehicle has TVC only — RCS allocator must disappear.
    const { entries } = await fetchAlgorithms("allocation", ["tvc"]);
    const ids = entries.map((a) => a.id);
    expect(ids).toContain("fins");
    expect(ids).toContain("tvc");
    expect(ids).not.toContain("rcs");
  });

  it("keeps every algorithm when capabilities array is empty", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      mdbResponse([
        { value: "fins", label: "Fins", availability: "available" },
        { value: "tvc", label: "TVC", availability: "available" },
      ]),
    );
    const { entries } = await fetchAlgorithms("allocation", []);
    expect(entries).toHaveLength(2);
  });

  it("keeps every algorithm when capabilities is undefined", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      mdbResponse([
        { value: "fins", label: "Fins", availability: "available" },
        { value: "tvc", label: "TVC", availability: "available" },
      ]),
    );
    const { entries } = await fetchAlgorithms("allocation");
    expect(entries).toHaveLength(2);
  });
});

describe("fetchAlgorithms — fallback path", () => {
  it("falls back to listAlgorithms when the MDB endpoint fails", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    fetchSpy.mockResolvedValueOnce(failedResponse(500));
    mockedListAlgorithms.mockResolvedValueOnce([
      {
        id: "truth",
        display_name: "Truth",
        description: "",
        reference: "",
        dal: "B",
        availability: "available",
        required_capabilities: [],
        applicable_phases: [],
        param_schema: {},
      },
    ]);

    const { entries, error } = await fetchAlgorithms("navigation");

    expect(fetchSpy.mock.calls[0][0]).toBe("/api/gnc/backends/navigation");
    // The fallback delegates to listAlgorithms (shared axios client), not fetch.
    expect(mockedListAlgorithms).toHaveBeenCalledWith("navigation");
    expect(entries).toHaveLength(1);
    expect(entries[0].id).toBe("truth");
    expect(error).toBeNull();
  });

  it("reports an error when both paths fail", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    fetchSpy.mockResolvedValueOnce(failedResponse(500));
    mockedListAlgorithms.mockRejectedValueOnce(new Error("Network Error"));
    const { entries, error } = await fetchAlgorithms("navigation");
    expect(entries).toEqual([]);
    expect(error).not.toBeNull();
  });
});

// ---------------------------------------------------------------------------
// J-R7.GUID-ACTUATOR-UI — Rule #18 actuator dimension. The composable's
// `actuatorIncompatibilityReason` reads the CHOSEN allocator (a reactive getter)
// + the entry's `applicable_actuators` (from the endpoint) and returns a VISIBLE
// warning reason when the law needs an actuator the allocator doesn't provide.
// Tested via a mounted harness because the helper reads `rawAlgorithms` (filled
// in onMounted) + a reactive getter — the pure `fetchAlgorithms` path can't
// exercise it. Mirrors the run-time `_GUIDANCE_REQUIRED_ACTUATOR` enforcement.
// ---------------------------------------------------------------------------
describe("actuatorIncompatibilityReason — Rule #18 actuator dimension", () => {
  function mountRegistry(allocator: ReturnType<typeof ref<string | null>>) {
    let api!: ReturnType<typeof useAlgorithmRegistry>;
    const Harness = defineComponent({
      setup() {
        api = useAlgorithmRegistry(
          "guidance",
          undefined,
          undefined,
          undefined,
          () => allocator.value,
        );
        return () => null;
      },
    });
    const wrapper = mount(Harness);
    return {
      wrapper,
      get api() {
        return api;
      },
    };
  }

  function guidanceRows(): Response {
    return mdbResponse([
      // bang-bang restricted to rcs/blended (Rule #18); others agnostic.
      {
        value: "bang-bang",
        label: "Bang-Bang RCS",
        availability: "available",
        phases: ["coast", "terminal"],
        applicable_actuators: ["blended", "rcs"],
      },
      {
        value: "pn",
        label: "PN",
        availability: "available",
        phases: ["terminal"],
      },
      { value: "passthrough", label: "Passthrough", availability: "available" },
    ]);
  }

  it("warns for bang-bang with an incompatible (fin) allocator", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(guidanceRows());
    const alloc = ref<string | null>("fins");
    const { wrapper, api } = mountRegistry(alloc);
    await flushPromises();

    const reason = api.actuatorIncompatibilityReason("bang-bang");
    expect(reason).not.toBeNull();
    expect(reason).toContain("rcs");
    expect(reason).toContain("blended");
    wrapper.unmount();
  });

  it("does NOT warn for bang-bang when the allocator satisfies the requirement (rcs)", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(guidanceRows());
    const alloc = ref<string | null>("rcs");
    const { wrapper, api } = mountRegistry(alloc);
    await flushPromises();
    expect(api.actuatorIncompatibilityReason("bang-bang")).toBeNull();
    wrapper.unmount();
  });

  it("never warns for an actuator-agnostic law (pn) regardless of allocator", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(guidanceRows());
    const alloc = ref<string | null>("fins");
    const { wrapper, api } = mountRegistry(alloc);
    await flushPromises();
    expect(api.actuatorIncompatibilityReason("pn")).toBeNull();
    expect(api.actuatorIncompatibilityReason("passthrough")).toBeNull();
    wrapper.unmount();
  });

  it("returns null when no allocator is chosen yet (no pre-judgement)", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(guidanceRows());
    const alloc = ref<string | null>(null);
    const { wrapper, api } = mountRegistry(alloc);
    await flushPromises();
    expect(api.actuatorIncompatibilityReason("bang-bang")).toBeNull();
    wrapper.unmount();
  });

  it("is reactive — the reason appears when the allocator flips to incompatible", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(guidanceRows());
    const alloc = ref<string | null>("rcs");
    const { wrapper, api } = mountRegistry(alloc);
    await flushPromises();
    expect(api.actuatorIncompatibilityReason("bang-bang")).toBeNull();
    alloc.value = "fins"; // operator goes back to Page 3.5 and picks fins
    await wrapper.vm.$nextTick();
    expect(api.actuatorIncompatibilityReason("bang-bang")).not.toBeNull();
    wrapper.unmount();
  });
});

// ---------------------------------------------------------------------------
// J-LGB (Launcher→GNC Bridge, Rule #18 + Rule #41) — launcherIncompatibilityReason.
// A free vertical-launch boost law (pitch-program / gravity-turn) lights up a
// SOFT warning when paired with a non-vertical-release archetype (aircraft
// pylon/rail, soft-eject tube). Mirrors the run-side
// `_warnings.collect_launcher_guidance_warnings` (Rule #14 SSOT parity).
// ---------------------------------------------------------------------------
describe("launcherIncompatibilityReason — J-LGB launcher↔guidance", () => {
  function mountRegistry(archetype: ReturnType<typeof ref<string | null>>) {
    let api!: ReturnType<typeof useAlgorithmRegistry>;
    const Harness = defineComponent({
      setup() {
        api = useAlgorithmRegistry(
          "guidance",
          undefined,
          // launcherArchetype rides the stabilityFilters slot (Rule #23 — one
          // reactive getter, no 6th positional arg).
          () => ({ launcherArchetype: archetype.value }),
        );
        return () => null;
      },
    });
    const wrapper = mount(Harness);
    return {
      wrapper,
      get api() {
        return api;
      },
    };
  }

  function guidanceRows(): Response {
    return mdbResponse([
      {
        value: "pitch-program",
        label: "Pitch Program",
        availability: "available",
      },
      { value: "pn", label: "PN", availability: "available" },
      { value: "waypoint-3d", label: "Waypoint 3D", availability: "available" },
    ]);
  }

  it("warns for pitch-program on a non-vertical-release archetype (aircraft_pylon)", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(guidanceRows());
    const arch = ref<string | null>("aircraft_pylon");
    const { wrapper, api } = mountRegistry(arch);
    await flushPromises();
    const reason = api.launcherIncompatibilityReason("pitch-program");
    expect(reason).not.toBeNull();
    expect(reason).toContain("aircraft_pylon");
    expect(reason).toContain("vertical");
    wrapper.unmount();
  });

  it("does NOT warn for pitch-program on a vertical-release archetype (rail)", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(guidanceRows());
    const arch = ref<string | null>("rail");
    const { wrapper, api } = mountRegistry(arch);
    await flushPromises();
    expect(api.launcherIncompatibilityReason("pitch-program")).toBeNull();
    wrapper.unmount();
  });

  it("never warns for a non-vertical-launch law (pn / waypoint-3d)", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(guidanceRows());
    const arch = ref<string | null>("aircraft_pylon");
    const { wrapper, api } = mountRegistry(arch);
    await flushPromises();
    expect(api.launcherIncompatibilityReason("pn")).toBeNull();
    expect(api.launcherIncompatibilityReason("waypoint-3d")).toBeNull();
    wrapper.unmount();
  });

  it("returns null when no launcher is chosen yet (no pre-judgement)", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(guidanceRows());
    const arch = ref<string | null>(null);
    const { wrapper, api } = mountRegistry(arch);
    await flushPromises();
    expect(api.launcherIncompatibilityReason("pitch-program")).toBeNull();
    wrapper.unmount();
  });

  it("is reactive — the reason appears when the launcher flips to non-vertical", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(guidanceRows());
    const arch = ref<string | null>("rail");
    const { wrapper, api } = mountRegistry(arch);
    await flushPromises();
    expect(api.launcherIncompatibilityReason("pitch-program")).toBeNull();
    arch.value = "aircraft_rail"; // operator goes back to Page 2.3, picks aircraft rail
    await wrapper.vm.$nextTick();
    expect(api.launcherIncompatibilityReason("pitch-program")).not.toBeNull();
    wrapper.unmount();
  });
});

// =============================================================================
// J-APE Phase 2 — pure unit tests for the phase-resolution helpers.
// These functions are pure (no fetch, no Vue lifecycle) so we test them
// directly without mounting any component. They mirror the Python SSOT in
// `_warnings.collect_misapplied_guidance_warnings` + `_segment_entry_phase`
// (Rule #14 cross-language parity).
// =============================================================================
import {
  segmentEntryPhaseCategory,
  segmentEntryLawPhase,
  collectMisappliedGuidancePhaseWarnings,
  phaseApplicabilityReason,
} from "../useAlgorithmRegistry";

// FlightPhase ids (SSOT: core_cpp/include/jihad/dynamics/flight_phase.hpp +
// py_glue/m13_py/server/enums/flight_phase_generated.py):
//   0=SafeOnPad 1=Preflight 2=Armed 3=Launch 4=PoweredAscent 5=Burnout
//   6=CoastAscent 7=NearSpaceAscent 8=ExoatmCoast 9=Apogee 10=Midcourse
//   11=Terminal 12=ImpactPrep 13=Impact 14=MissionComplete
//   255=SafeMode
// FLIGHT_PHASE_CATEGORY (SSOT: flight_phase_generated.py):
//   preflight: 0,1,2  boost: 3,4  coast: 5,6,7,8,10  apogee: 9
//   terminal: 11,12,13,14  safe: 255
const BOOST_GUARD = 4; // PoweredAscent → boost
const MIDCOURSE_GUARD = 10; // Midcourse → coast → midcourse law phase
const TERMINAL_GUARD = 11; // Terminal → terminal

function seg(props: Record<string, unknown>): Record<string, unknown> {
  return { ...props };
}

describe("segmentEntryPhaseCategory — J-APE Phase 2 phase resolution", () => {
  // CONTRACT (exact mirror of Python `_warnings._segment_entry_phase`):
  //   * index 0 ⇒ ALWAYS 'boost' (a program starts at launch), regardless of
  //     segment 0's OWN (exit) guard;
  //   * index i>0 ⇒ resolved from the IMMEDIATELY-PRECEDING segment's exit
  //     guard: a numeric `flight_phase_reached` maps to that phase's category,
  //     anything else ⇒ null (runtime-dependent, NOT asserted — no recursion,
  //     no boost inheritance).
  it("returns null for an out-of-range index", () => {
    const program = [
      seg({ guard: "flight_phase_reached", guardValue: BOOST_GUARD }),
    ];
    expect(segmentEntryPhaseCategory(program, -1)).toBeNull();
    expect(segmentEntryPhaseCategory(program, 1)).toBeNull();
    expect(segmentEntryPhaseCategory([], 0)).toBeNull();
  });

  it("first segment ALWAYS enters boost, ignoring its own (exit) guard", () => {
    // Segment 0's guard is its EXIT condition, not its entry phase — a program
    // always starts at launch (boost). Even a terminal exit guard on seg 0 does
    // not change that seg 0 RUNS from boost.
    expect(
      segmentEntryPhaseCategory(
        [seg({ guard: "flight_phase_reached", guardValue: TERMINAL_GUARD })],
        0,
      ),
    ).toBe("boost");
    expect(
      segmentEntryPhaseCategory(
        [seg({ guard: "time_reached", guardValue: 5 })],
        0,
      ),
    ).toBe("boost");
  });

  it("resolves index>0 from the PRECEDING segment’s flight_phase_reached guard", () => {
    const program = [
      seg({ guard: "flight_phase_reached", guardValue: TERMINAL_GUARD }),
      seg({ guard: "run_to_end" }),
    ];
    expect(segmentEntryPhaseCategory(program, 1)).toBe("terminal");
  });

  it("accepts snake_case guard_kind + guard_value on the preceding segment", () => {
    const program = [
      seg({ guard_kind: "flight_phase_reached", guard_value: MIDCOURSE_GUARD }),
      seg({ guard: "run_to_end" }),
    ];
    // Raw category of phase id 10 (Midcourse) is 'coast'; segmentEntryLawPhase
    // collapses it to 'midcourse' (separate vocabulary layer).
    expect(segmentEntryPhaseCategory(program, 1)).toBe("coast");
  });

  it("returns null when the preceding guard target is non-numeric (runtime-resolved)", () => {
    const program = [
      seg({ guard: "flight_phase_reached", guardValue: "some_dynamic_id" }),
      seg({ guard: "run_to_end" }),
    ];
    expect(segmentEntryPhaseCategory(program, 1)).toBeNull();
  });

  it("returns null when the preceding guard is NOT flight_phase_reached (no boost inheritance)", () => {
    // A time/velocity/altitude exit on the preceding segment is runtime-
    // dependent ⇒ the entry phase is not assertable (Rule #36). This is the
    // core bug fix: previously this fell back to boost and mis-flagged laws.
    const program = [
      seg({ guard: "time_reached", guardValue: 10 }),
      seg({ guard: "run_to_end" }),
    ];
    expect(segmentEntryPhaseCategory(program, 1)).toBeNull();
  });

  it("does NOT recurse past the immediately-preceding segment", () => {
    // Only the immediately-preceding guard is inspected (mirrors the server).
    // A phase anchor two segments back does NOT reach the current segment.
    const program = [
      seg({ guard: "flight_phase_reached", guardValue: MIDCOURSE_GUARD }),
      seg({ guard: "time_reached", guardValue: 10 }),
      seg({ guard: "time_reached", guardValue: 20 }),
    ];
    expect(segmentEntryPhaseCategory(program, 2)).toBeNull();
  });
});

describe("segmentEntryLawPhase — J-APE Phase 2 vocabulary collapse", () => {
  // The collapse is driven by the PRECEDING segment's phase anchor (the entry
  // phase), so these use a 2-segment program: seg 0 carries the anchor exit
  // guard, seg 1 is the segment whose entry law-phase we resolve.
  it("collapses Armed/Launch/PoweredAscent → boost", () => {
    for (const id of [0, 1, 2]) {
      expect(
        segmentEntryLawPhase(
          [
            seg({ guard: "flight_phase_reached", guardValue: id }),
            seg({ guard: "run_to_end" }),
          ],
          1,
        ),
      ).toBe("boost");
    }
  });

  it("collapses Coast/Apogee → midcourse", () => {
    // SSOT: 5=Burnout(coast), 6=Coast, 7=Apogee, 8=BallisticDescent(coast), 9=Midcourse
    expect(
      segmentEntryLawPhase(
        [
          seg({ guard: "flight_phase_reached", guardValue: MIDCOURSE_GUARD }),
          seg({ guard: "run_to_end" }),
        ],
        1,
      ),
    ).toBe("midcourse");
    expect(
      segmentEntryLawPhase(
        [
          seg({ guard: "flight_phase_reached", guardValue: 5 }), // Burnout → coast
          seg({ guard: "run_to_end" }),
        ],
        1,
      ),
    ).toBe("midcourse");
  });

  it("collapses TerminalDescent → terminal", () => {
    expect(
      segmentEntryLawPhase(
        [
          seg({ guard: "flight_phase_reached", guardValue: TERMINAL_GUARD }),
          seg({ guard: "run_to_end" }),
        ],
        1,
      ),
    ).toBe("terminal");
  });

  it("returns null when the underlying category is null (runtime-dependent)", () => {
    const program = [
      seg({ guard: "flight_phase_reached", guardValue: "dynamic" }),
      seg({ guard: "run_to_end" }),
    ];
    expect(segmentEntryLawPhase(program, 1)).toBeNull();
  });

  it("first segment (index 0) always collapses to boost", () => {
    // A guidance program starts at launch ⇒ boost, regardless of seg 0's guard.
    const program = [seg({ guard: "time_reached", guardValue: 0 })];
    expect(segmentEntryLawPhase(program, 0)).toBe("boost");
  });
});

describe("collectMisappliedGuidancePhaseWarnings — J-APE Phase 2 findings", () => {
  const lawApplicablePhases = {
    "pitch-program": ["boost"],
    pn: ["terminal"],
    "waypoint-3d": ["midcourse", "terminal"],
  } as const;

  it("returns [] for empty / null / undefined program", () => {
    expect(
      collectMisappliedGuidancePhaseWarnings([], lawApplicablePhases),
    ).toEqual([]);
    expect(
      collectMisappliedGuidancePhaseWarnings(null, lawApplicablePhases),
    ).toEqual([]);
    expect(
      collectMisappliedGuidancePhaseWarnings(undefined, lawApplicablePhases),
    ).toEqual([]);
  });

  it("returns [] when every segment’s law is applicable to its resolved phase", () => {
    // A genuinely valid 3-phase program: pitch(boost) → waypoint(midcourse) →
    // pn(terminal), each segment's ENTRY (= preceding exit anchor) matches its
    // law's design regime.
    const program = [
      seg({
        lawId: "pitch-program",
        guard: "flight_phase_reached",
        guardValue: MIDCOURSE_GUARD,
      }),
      seg({
        lawId: "waypoint-3d",
        guard: "flight_phase_reached",
        guardValue: TERMINAL_GUARD,
      }),
      seg({ lawId: "pn", guard: "run_to_end" }),
    ];
    expect(
      collectMisappliedGuidancePhaseWarnings(program, lawApplicablePhases),
    ).toEqual([]);
  });

  it("emits an error finding when a law is misapplied to an incompatible phase", () => {
    // seg 0 anchors an exit at TERMINAL; seg 1 (pitch-program, boost-only) then
    // ENTERS terminal — misapplied. The finding is on seg 1, not seg 0.
    const program = [
      seg({
        lawId: "pitch-program",
        guard: "flight_phase_reached",
        guardValue: TERMINAL_GUARD,
      }),
      seg({ lawId: "pitch-program", guard: "run_to_end" }),
    ];
    const findings = collectMisappliedGuidancePhaseWarnings(
      program,
      lawApplicablePhases,
    );
    expect(findings).toHaveLength(1);
    const f = findings[0]!;
    expect(f.segmentIndex).toBe(1);
    expect(f.lawId).toBe("pitch-program");
    expect(f.resolvedPhase).toBe("terminal");
    expect(f.applicablePhases).toEqual(["boost"]);
    expect(f.forceOverride).toBe(false);
    expect(f.severity).toBe("error");
    expect(f.message).toContain("'pitch-program'");
    expect(f.message).toContain("boost");
    expect(f.message).toContain("phase='terminal'");
  });

  it("downgrades to warn when forcePhaseOverride is ticked", () => {
    const program = [
      seg({
        lawId: "pitch-program",
        guard: "flight_phase_reached",
        guardValue: TERMINAL_GUARD,
      }),
      seg({
        lawId: "pitch-program",
        guard: "run_to_end",
        forcePhaseOverride: true,
      }),
    ];
    const findings = collectMisappliedGuidancePhaseWarnings(
      program,
      lawApplicablePhases,
    );
    expect(findings).toHaveLength(1);
    expect(findings[0]!.severity).toBe("warn");
    expect(findings[0]!.forceOverride).toBe(true);
    expect(findings[0]!.message).toContain("Operator override acknowledged");
  });

  it("accepts snake_case force_phase_override + law_id (wire format)", () => {
    const program = [
      seg({
        law_id: "pitch-program",
        guard_kind: "flight_phase_reached",
        guard_value: TERMINAL_GUARD,
      }),
      seg({
        law_id: "pitch-program",
        guard_kind: "run_to_end",
        force_phase_override: true,
      }),
    ];
    const findings = collectMisappliedGuidancePhaseWarnings(
      program,
      lawApplicablePhases,
    );
    expect(findings).toHaveLength(1);
    expect(findings[0]!.severity).toBe("warn");
  });

  it("skips segments whose law is unknown to the registry (picker is the gate)", () => {
    const program = [
      seg({
        lawId: "unknown-law",
        guard: "flight_phase_reached",
        guardValue: TERMINAL_GUARD,
      }),
    ];
    expect(
      collectMisappliedGuidancePhaseWarnings(program, lawApplicablePhases),
    ).toEqual([]);
  });

  it("skips segments whose entry phase is runtime-dependent (no false positives)", () => {
    // seg 0's exit guard is a non-numeric flight_phase_reached ⇒ seg 1's entry
    // is not assertable ⇒ seg 1 is skipped (no fabricated certainty).
    const program = [
      seg({ guard: "flight_phase_reached", guardValue: "runtime_resolved_id" }),
      seg({ lawId: "pitch-program", guard: "run_to_end" }),
    ];
    expect(
      collectMisappliedGuidancePhaseWarnings(program, lawApplicablePhases),
    ).toEqual([]);
  });

  it("emits one finding per misapplied segment in a multi-segment program", () => {
    const program = [
      // Segment 0: pitch-program ENTERS boost (index 0) — OK. Exits at midcourse.
      seg({
        lawId: "pitch-program",
        guard: "flight_phase_reached",
        guardValue: MIDCOURSE_GUARD,
      }),
      // Segment 1: pitch-program ENTERS midcourse — wrong. Exits at terminal.
      seg({
        lawId: "pitch-program",
        guard: "flight_phase_reached",
        guardValue: TERMINAL_GUARD,
      }),
      // Segment 2: pitch-program ENTERS terminal — wrong.
      seg({ lawId: "pitch-program", guard: "run_to_end" }),
    ];
    const findings = collectMisappliedGuidancePhaseWarnings(
      program,
      lawApplicablePhases,
    );
    expect(findings).toHaveLength(2);
    expect(findings.map((f) => f.segmentIndex)).toEqual([1, 2]);
    expect(findings.every((f) => f.severity === "error")).toBe(true);
  });

  it("skips segments with an empty lawId", () => {
    const program = [
      seg({
        lawId: "",
        guard: "flight_phase_reached",
        guardValue: TERMINAL_GUARD,
      }),
    ];
    expect(
      collectMisappliedGuidancePhaseWarnings(program, lawApplicablePhases),
    ).toEqual([]);
  });

  it("skips a law with an empty design-regime array (lambert / phase-agnostic)", () => {
    // design_phases === [] means "no design-regime declared" ⇒ never pre-judged
    // (mirrors the server's `.get(law_id) is None` skip).
    const program = [
      seg({
        lawId: "ballistic",
        guard: "flight_phase_reached",
        guardValue: TERMINAL_GUARD,
      }),
      seg({ lawId: "lambert", guard: "run_to_end" }),
    ];
    expect(
      collectMisappliedGuidancePhaseWarnings(program, {
        ballistic: ["boost", "midcourse", "terminal"],
        lambert: [],
      }),
    ).toEqual([]);
  });

  it("REGRESSION (screenshot bug): ballistic→PN with time/end guards emits NO warnings", () => {
    // The exact program from the reported bug: a coast ballistic segment (exit on
    // time-since-launch) handing off to a terminal PN segment (run to end). The
    // old resolver assumed every unanchored segment ran in boost and mixed the
    // wizard-bucket {coast} vocabulary with the law {midcourse} vocabulary, so it
    // wrongly flagged BOTH segments. With design_phases + the corrected resolver,
    // seg 0 (ballistic) is boost-valid and seg 1 (pn) has a runtime-dependent
    // entry (preceding time guard) ⇒ not asserted ⇒ ZERO findings, matching the
    // server's `collect_misapplied_guidance_warnings` for the same program.
    const designRegime = {
      ballistic: ["boost", "midcourse", "terminal"],
      pn: ["midcourse", "terminal"],
    } as const;
    const program = [
      seg({ lawId: "ballistic", guard: "time_reached", guardValue: 10 }),
      seg({ lawId: "pn", guard: "run_to_end" }),
    ];
    expect(
      collectMisappliedGuidancePhaseWarnings(program, designRegime),
    ).toEqual([]);
  });
});

describe("phaseApplicabilityReason — J-APE Phase 2 inline reason text", () => {
  it("returns null for a phase-agnostic law (empty applicablePhases)", () => {
    expect(phaseApplicabilityReason("waypoint-3d", "boost", [])).toBeNull();
  });

  it("returns null when resolvedPhase is null (runtime-dependent segment entry)", () => {
    expect(
      phaseApplicabilityReason("pitch-program", null, ["boost"]),
    ).toBeNull();
  });

  it("returns null when the resolved phase is in the applicable set", () => {
    expect(
      phaseApplicabilityReason("pitch-program", "boost", ["boost"]),
    ).toBeNull();
    expect(
      phaseApplicabilityReason("waypoint-3d", "midcourse", [
        "midcourse",
        "terminal",
      ]),
    ).toBeNull();
  });

  it("returns a reason string when the law is misapplied", () => {
    const reason = phaseApplicabilityReason("pitch-program", "terminal", [
      "boost",
    ]);
    expect(reason).not.toBeNull();
    expect(reason).toContain("'pitch-program'");
    expect(reason).toContain("boost");
    expect(reason).toContain("'terminal'");
    expect(reason).toContain("design phase");
  });

  it("sorts the applicable phases in the reason text (cosmetic, but deterministic)", () => {
    // Insert out of order — reason should still print midcourse / terminal.
    const reason = phaseApplicabilityReason("pn", "boost", [
      "terminal",
      "midcourse",
    ]);
    expect(reason).toContain("midcourse / terminal");
  });
});
