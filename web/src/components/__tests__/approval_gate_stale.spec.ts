// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// ApprovalGate stale-detection regression (server-sign false "stale" bug).
//
// Symptom (2026-05-30): every artifact sealed via a `serverSign` hook flipped
// its CTA to "Re-sign · payload changed" the instant it was signed, then
// refused to let the operator re-sign (the checkbox + button were disabled
// while approved) — a dead-end gate that looked like the signature was
// rejected when it had actually succeeded.
//
// Root cause (Rule #15): `isStale` compared the live CLIENT hash
// (`hashArtifact`, stableStringify SHA-256) against `artifactState.contentHash`,
// which for a server-sealed stage is the SERVER's canonical hash
// (`_draft_hash` over the Pydantic record). Two different functions over two
// different objects → never equal → permanent false "stale".
//
// Fix: stale detection compares the live client hash against the CLIENT hash
// captured at sign time (`signedPayloadHash`). The committed `contentHash`
// stays the server hash (for display + the cascade chain). Re-signing a
// genuinely-stale artifact is now reachable.
//
// @req SR-GOV-APPROVAL-FAILLOUD-001
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, flushPromises, type VueWrapper } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";

import ApprovalGate from "@/components/ApprovalGate.vue";
import * as approvalsApi from "@/api/approvals";
import { useDependenciesStore } from "@/stores/useDependenciesStore";
import { useI18n } from "@/i18n/useI18n";

// Deterministic, comparable hashes so the test controls exactly which value
// each side produces. `hashArtifact` (client) embeds the payload; the server
// hash returned by `serverSign` is a fixed, deliberately DIFFERENT string —
// reproducing the real "client hash ≠ server hash" condition.
vi.mock("@/lib/hash", () => ({
  hashArtifact: vi.fn(async (c: unknown) => `client:${JSON.stringify(c)}`),
  softSign: vi.fn(async () => "soft-signature"),
  sha256: vi.fn(async (s: string) => `sha:${s}`),
}));

// Strong-auth approval API — always confirms so the gate reaches commit.
vi.mock("@/api/approvals", () => ({
  requestChallenge: vi.fn(async () => ({
    challenge: "challenge-token",
    expiresAt: 1_700_000_000,
    assertion: "signed-intent",
  })),
  submitApproval: vi.fn(async () => ({ ok: true })),
}));

// The gate calls useRouter().push on auto-advance — stub it out.
vi.mock("vue-router", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

const SERVER_HASH = "SERVER_CANONICAL_HASH_2ab2b1bfc9";

let wrapper: VueWrapper | null = null;

function mountGate(payload: unknown): VueWrapper {
  return mount(ApprovalGate, {
    props: {
      stageId: "vehicle" as const,
      payload,
      pageNumber: "1.9",
      summary: "Vehicle definition",
      // Mirrors Page 1.9: the server returns its own canonical hash, which
      // differs from the in-browser client hash.
      serverSign: vi.fn(async () => ({ ok: true as const, hash: SERVER_HASH })),
    },
  });
}

function ctaText(w: VueWrapper): string {
  return w.find("button").text();
}

async function signOnce(w: VueWrapper): Promise<void> {
  await w.find('input[type="checkbox"]').setValue(true);
  await flushPromises();
  await w.find("button").trigger("click");
  await flushPromises();
}

beforeEach(() => {
  setActivePinia(createPinia());
  useI18n().setLocale("en");
  vi.clearAllMocks();
  try {
    localStorage.clear();
  } catch {
    /* jsdom noop */
  }
});

afterEach(() => {
  if (wrapper) {
    wrapper.unmount();
    wrapper = null;
  }
});

describe("ApprovalGate — server-sign stale detection (Rule #15 + Rule #16)", () => {
  it("does not create a second generic approval when the vehicle server owns approval", async () => {
    const serverSign = vi.fn(async () => ({
      ok: true as const,
      hash: SERVER_HASH,
    }));
    wrapper = mount(ApprovalGate, {
      props: {
        stageId: "vehicle" as const,
        payload: { name: "Atomic vehicle" },
        pageNumber: "1.9",
        summary: "Approve vehicle once",
        autoAdvance: false,
        serverSign,
        serverOwnsApproval: true,
      },
    });
    await flushPromises();
    await signOnce(wrapper);

    expect(serverSign).toHaveBeenCalledTimes(1);
    expect(approvalsApi.requestChallenge).not.toHaveBeenCalled();
    expect(approvalsApi.submitApproval).not.toHaveBeenCalled();
    const state = useDependenciesStore().get("vehicle");
    expect(state.status).toBe("approved");
    expect(state.contentHash).toBe(SERVER_HASH);
  });

  it("localizes stage labels and known invalidation reasons in Arabic", async () => {
    useI18n().setLocale("ar");
    const deps = useDependenciesStore();
    deps.commitArtifact("vehicle", "server-hash");
    deps.signArtifact("vehicle", "operator", "signature", "client:{}");
    deps.invalidateArtifact(
      "vehicle",
      "vehicle approval revoked: backend record is not signed",
    );

    wrapper = mountGate({});
    await flushPromises();

    const text = wrapper.text();
    expect(text).toContain("المَركَبَة");
    expect(text).toContain("أُبطِلَت موافَقَة المَركَبَة");
    expect(text).toContain("إعادَة تَوقيع السِجلّ");
    expect(text).not.toContain("Vehicle approval revoked");
    expect(text).not.toContain("backend record is not signed");
    expect(text).not.toContain("artifact");
    // Invalidation intentionally keeps the historical signer in the store,
    // but the current artifact is unsigned. The static "Signed by" row must
    // not present that historical actor as a current signature.
    expect(wrapper.get('[data-testid="approval-gate-signed-by"]').text()).toBe(
      "—",
    );
  });

  it('a freshly server-signed artifact is NOT stale (shows "Approved", not "Re-sign")', async () => {
    const payload = { name: "Qabthah1", frame: { length_m: 1.06 } };
    wrapper = mountGate(payload);
    await flushPromises();

    expect(ctaText(wrapper)).toBe("Sign & continue");

    await signOnce(wrapper);

    const deps = useDependenciesStore();
    const state = deps.get("vehicle");
    // The signature succeeded and committed the SERVER hash for display/chain.
    expect(state.status).toBe("approved");
    expect(state.contentHash).toBe(SERVER_HASH);
    // The stale-detection baseline is the CLIENT hash of what we signed.
    expect(state.signedPayloadHash).toBe(`client:${JSON.stringify(payload)}`);
    // The two hashes differ (the bug's trigger) — but the gate is NOT stale.
    expect(state.signedPayloadHash).not.toBe(state.contentHash);
    expect(approvalsApi.submitApproval).toHaveBeenCalledWith(
      expect.objectContaining({ artifactHash: SERVER_HASH }),
    );
    expect(ctaText(wrapper)).toBe("Approved");
  });

  it('an edit after signing flips to "Re-sign · payload changed" and re-enables the gate', async () => {
    const payload: { name: string; frame: { length_m: number } } = {
      name: "Qabthah1",
      frame: { length_m: 1.06 },
    };
    wrapper = mountGate(payload);
    await flushPromises();
    await signOnce(wrapper);
    expect(ctaText(wrapper)).toBe("Approved");
    // After a successful sign the acknowledgment is cleared (re-sign must be
    // re-acknowledged) and the checkbox is disabled while clean-approved.
    expect(
      (wrapper.find('input[type="checkbox"]').element as HTMLInputElement)
        .disabled,
    ).toBe(true);

    // Genuine post-sign edit → the live client hash now differs from the
    // baseline captured at sign time.
    await wrapper.setProps({
      payload: { name: "Qabthah1", frame: { length_m: 2.0 } },
    });
    await flushPromises();

    expect(ctaText(wrapper)).toBe("Re-sign · payload changed");
    // The dead-end is gone: the operator can re-acknowledge + re-sign.
    expect(
      (wrapper.find('input[type="checkbox"]').element as HTMLInputElement)
        .disabled,
    ).toBe(false);
  });

  it("an approved artifact loaded without a client baseline is treated as clean (not stale)", async () => {
    // Simulates an approval persisted before the fix shipped: status approved,
    // a server contentHash, but no signedPayloadHash. It must read "Approved",
    // not perpetually "Re-sign · payload changed".
    const deps = useDependenciesStore();
    const state = deps.get("vehicle");
    state.status = "approved";
    state.contentHash = SERVER_HASH;
    state.signedPayloadHash = null;
    state.approvedAt = new Date().toISOString();
    state.approvedBy = "operator";

    wrapper = mountGate({ name: "Qabthah1", frame: { length_m: 1.06 } });
    await flushPromises();

    expect(ctaText(wrapper)).toBe("Approved");
  });
});
