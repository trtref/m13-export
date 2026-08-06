// SPDX-License-Identifier: Apache-2.0
//
// J-FRG — editable-surface closure for the fused-reserve authoring surface.
//
// Two orphan directions are possible on this surface, and both are silent:
//
//   * DEAD CONTROL (Rule #111) — the operator can edit a field that the wire
//     strips, so the edit is accepted and then discarded.
//   * ORPHAN FIELD (Rule #47 / #49 / #113) — a catalog ships a gain channel or
//     a pressure regime that reaches the run but has no page in the authoring
//     card, so it influences the flight with no control and no disclosure.
//
// These tests close both directions against the SHIPPED catalogs, so a future
// catalog or composer edit cannot reopen either one unnoticed.
//
// @req Rule #47 Rule #49 Rule #111 Rule #113
import { readFileSync, readdirSync, existsSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

import { buildFrgCatalogBaseline } from "@/composers/frgCatalogBaseline";
import { buildFrgRuntimeParams } from "@/composers/frgRuntimeParams";
import {
  FRG_BAND_META_KEYS,
  FRG_PHASE_META_KEYS,
  FRG_PROFILE_GAIN_NAMES,
  FRG_PROFILE_META_KEYS,
  FRG_PROFILE_SUPERSEDED_DRAFT_KEYS,
  FRG_REGIMES_BY_PHASE,
  FRG_STAGE_MACHINE_KEYS,
} from "@/composers/frgSurfaceContract";
import type { FrgParamsDraft } from "@/types/gnc";

const MODELS_DIR = "public/data/rocket_models";

type Catalog = Record<string, unknown>;

interface Fixture {
  id: string;
  raw: Catalog;
  source: Parameters<typeof buildFrgCatalogBaseline>[0];
}

/** Every shipped catalog that carries a fused-reserve control profile. */
function fusedReserveCatalogs(): Fixture[] {
  const out: Fixture[] = [];
  for (const id of readdirSync(MODELS_DIR)) {
    const file = join(MODELS_DIR, id, "rocket_properties.json");
    if (!existsSync(file)) continue;
    const raw = JSON.parse(readFileSync(file, "utf8")) as Catalog;
    if (raw.frg_control_profile == null) continue;
    const guidance = (raw.frg_guidance ?? {}) as Catalog;
    const schedule = (raw.frg_gain_schedule ?? {}) as Catalog;
    out.push({
      id,
      raw,
      source: {
        frg_gain_schedule: schedule,
        frg_control_profile: raw.frg_control_profile,
        frg_terminal_guidance: guidance.terminal,
        frg_stage_machine: guidance.stage_machine,
        frg_saturation: schedule.saturation ?? guidance.saturation,
      } as Fixture["source"],
    });
  }
  return out;
}

/** Every independent scalar cell, arrays expanded element by element. */
function leaves(node: unknown, path: string, out: string[]): void {
  if (Array.isArray(node)) {
    if (node.length === 0) out.push(path);
    else node.forEach((v, i) => leaves(v, `${path}[${i}]`, out));
    return;
  }
  if (node !== null && typeof node === "object") {
    for (const [k, v] of Object.entries(node as Catalog)) {
      leaves(v, `${path}.${k}`, out);
    }
    return;
  }
  out.push(path);
}

function leafList(node: unknown): string[] {
  const out: string[] = [];
  leaves(node, "frg_params", out);
  return out;
}

const CATALOGS = fusedReserveCatalogs();

describe("FRG editable-surface closure", () => {
  it("finds at least one fused-reserve catalog to check", () => {
    expect(CATALOGS.length).toBeGreaterThan(0);
  });

  describe.each(CATALOGS.map((c) => [c.id, c] as const))("%s", (_id, fixture) => {
    const baseline = buildFrgCatalogBaseline(fixture.source, null);

    it("has no dead control: every editable cell survives to the run wire", () => {
      const wire = buildFrgRuntimeParams(baseline);
      const survived = new Set(leafList(wire));
      const dropped = leafList(baseline).filter((p) => !survived.has(p));
      expect(dropped).toEqual([]);
    });

    it("does not publish superseded blocks alongside an enabled profile", () => {
      if (baseline.control_profile?.enabled !== true) return;
      for (const key of FRG_PROFILE_SUPERSEDED_DRAFT_KEYS) {
        expect(baseline[key]).toBeUndefined();
      }
    });

    it("scrubs superseded blocks inherited from a stale saved draft", () => {
      if (fixture.raw.frg_control_profile == null) return;
      const stale = {
        phases: { boost_1: { form: "none", q_floor_pa: 1 } },
        rate_filter: { alpha_roll: 0.5, alpha_pitch: 0.5, alpha_yaw: 0.5 },
        roll_loop: { k_p_qinv: 1, k_i_qinv: 1, q_floor_pa: 1 },
        accel_feedback: { alpha: 0.5, gain: 1 },
      } as unknown as FrgParamsDraft;
      const rebuilt = buildFrgCatalogBaseline(fixture.source, stale);
      if (rebuilt.control_profile?.enabled !== true) return;
      for (const key of FRG_PROFILE_SUPERSEDED_DRAFT_KEYS) {
        expect(rebuilt[key]).toBeUndefined();
      }
      const wire = buildFrgRuntimeParams(rebuilt);
      for (const key of FRG_PROFILE_SUPERSEDED_DRAFT_KEYS) {
        expect(wire?.[key]).toBeUndefined();
      }
    });

    it("has no orphan regime: every catalog regime has an authoring page", () => {
      const gains = baseline.control_profile?.regime_gains ?? {};
      const orphans: string[] = [];
      for (const [phase, regimes] of Object.entries(gains)) {
        const authorable = FRG_REGIMES_BY_PHASE[phase];
        if (authorable == null) {
          orphans.push(`${phase}: phase has no authoring page`);
          continue;
        }
        for (const regime of Object.keys(regimes ?? {})) {
          if (!authorable.includes(regime as never)) {
            orphans.push(`${phase}.${regime}`);
          }
        }
      }
      expect(orphans).toEqual([]);
    });

    it("has no orphan gain channel: every catalog channel is authorable", () => {
      const authorable = new Set<string>();
      for (const name of FRG_PROFILE_GAIN_NAMES) {
        authorable.add(`${name}_num`);
        authorable.add(`${name}_den`);
      }
      // Non-gain band keys are authored by dedicated controls, not by the
      // channel table; they are enumerated in the shared contract so a NEW
      // band key still fails this test.
      const bandMeta = new Set<string>(FRG_BAND_META_KEYS);
      const orphans: string[] = [];
      const gains = baseline.control_profile?.regime_gains ?? {};
      for (const [phase, regimes] of Object.entries(gains)) {
        for (const [regime, bands] of Object.entries(regimes ?? {})) {
          for (const band of (bands ?? []) as unknown as Catalog[]) {
            for (const key of Object.keys(band)) {
              if (!authorable.has(key) && !bandMeta.has(key)) {
                orphans.push(`${phase}.${regime}.${key}`);
              }
            }
          }
        }
      }
      expect([...new Set(orphans)]).toEqual([]);
    });

    it("has no orphan profile key: every catalog profile key is accounted for", () => {
      // The band test above closes the REGIME-BAND surface. Nothing closed the
      // PROFILE surface, so a top-level `frg_control_profile` key could ship
      // with no operator control and no test would fail. Asserted against the
      // RAW catalog rather than the composed baseline, because a key the
      // composer silently drops is exactly the case that must fail here
      // (Rule #47 / #49 / #113).
      const profileMeta = new Set<string>(FRG_PROFILE_META_KEYS);
      const raw = fixture.raw["frg_control_profile"] as Catalog | undefined;
      if (raw == null) return;
      const orphans = Object.keys(raw).filter((key) => !profileMeta.has(key));
      expect(orphans).toEqual([]);
    });

    it("has no orphan phase key: every catalog phase key is accounted for", () => {
      // The last of the three FRG surfaces to be closed. A key under
      // `phases.<phase>` decides how that phase's control loops behave -- the
      // per-axis inner-rate gates live here -- so an ungated key means the
      // operator cannot see or change something that alters the executed law.
      const phaseMeta = new Set<string>(FRG_PHASE_META_KEYS);
      const raw = fixture.raw["frg_control_profile"] as Catalog | undefined;
      const phases = (raw?.["phases"] ?? {}) as Record<string, Catalog>;
      const orphans: string[] = [];
      for (const [phase, page] of Object.entries(phases)) {
        for (const key of Object.keys(page ?? {})) {
          if (!phaseMeta.has(key)) orphans.push(`${phase}.${key}`);
        }
      }
      expect([...new Set(orphans)]).toEqual([]);
    });

    it("publishes the phase-machine block and keeps every key authorable", () => {
      // Optional by runtime contract, but WHEN the catalog ships it the
      // operator must be able to author it: otherwise per-phase gains are
      // editable while the boundary that selects them is not
      // (Rule #47 / #49 / #113).
      const shipped = fixture.source.frg_stage_machine;
      if (shipped == null) {
        expect(baseline.stage_machine).toBeUndefined();
        return;
      }
      const sm = baseline.stage_machine;
      expect(sm).toBeDefined();
      const authorable = new Set<string>(FRG_STAGE_MACHINE_KEYS);
      expect(Object.keys(sm ?? {}).filter((k) => !authorable.has(k))).toEqual(
        [],
      );
      // and it must survive to the wire
      const wire = buildFrgRuntimeParams(baseline);
      expect(wire?.stage_machine).toEqual(sm);
    });
  });

  // Rule #59 — the gate must be able to fail. Each check is re-run against a
  // deliberately broken catalog derived from a real one; if any of these stops
  // detecting its defect, the corresponding check above has become decorative.
  describe("self-test: the closure checks have teeth", () => {
    const fixture = CATALOGS[0];

    function mutatedProfile(mutate: (profile: Catalog) => void): Catalog {
      const profile = JSON.parse(
        JSON.stringify(fixture.raw.frg_control_profile),
      ) as Catalog;
      mutate(profile);
      return profile;
    }

    function baselineOf(profile: Catalog) {
      return buildFrgCatalogBaseline(
        { ...fixture.source, frg_control_profile: profile } as unknown as Fixture["source"],
        null,
      );
    }

    it("detects an unauthorable gain channel", () => {
      const profile = mutatedProfile((p) => {
        const gains = p.regime_gains as Catalog;
        const phase = Object.keys(gains)[0];
        const regimes = gains[phase] as Catalog;
        const regime = Object.keys(regimes)[0];
        (regimes[regime] as unknown as Catalog[])[0].k_unknown_channel_num = [1];
      });
      const bands = baselineOf(profile).control_profile?.regime_gains ?? {};
      const authorable = new Set<string>(FRG_BAND_META_KEYS);
      for (const name of FRG_PROFILE_GAIN_NAMES) {
        authorable.add(`${name}_num`);
        authorable.add(`${name}_den`);
      }
      const keys = new Set<string>();
      for (const regimes of Object.values(bands)) {
        for (const list of Object.values(regimes ?? {})) {
          for (const band of (list ?? []) as unknown as Catalog[]) {
            Object.keys(band).forEach((k) => keys.add(k));
          }
        }
      }
      expect([...keys].filter((k) => !authorable.has(k))).toEqual([
        "k_unknown_channel_num",
      ]);
    });

    it("detects a pressure regime with no authoring page", () => {
      const profile = mutatedProfile((p) => {
        const gains = p.regime_gains as Catalog;
        const phase = Object.keys(gains)[0];
        const regimes = gains[phase] as Catalog;
        regimes.unmapped_regime = regimes[Object.keys(regimes)[0]];
      });
      const gains = baselineOf(profile).control_profile?.regime_gains ?? {};
      const orphans: string[] = [];
      for (const [phase, regimes] of Object.entries(gains)) {
        const authorable = FRG_REGIMES_BY_PHASE[phase] ?? [];
        for (const regime of Object.keys(regimes ?? {})) {
          if (!authorable.includes(regime as never)) orphans.push(regime);
        }
      }
      expect(orphans).toEqual(["unmapped_regime"]);
    });

    it("detects a draft key the wire would silently strip", () => {
      // A profile-enabled draft that still carries a superseded block is the
      // exact dead-control shape the first check must catch.
      const withDead = {
        ...buildFrgCatalogBaseline(fixture.source, null),
        roll_loop: { k_p_qinv: 1, k_i_qinv: 1, q_floor_pa: 1 },
      } as unknown as FrgParamsDraft;
      const survived = new Set(leafList(buildFrgRuntimeParams(withDead)));
      const dropped = leafList(withDead).filter((p) => !survived.has(p));
      expect(dropped.length).toBeGreaterThan(0);
      expect(dropped.every((p) => p.startsWith("frg_params.roll_loop"))).toBe(
        true,
      );
    });
  });
});
