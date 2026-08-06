# Stage-6 Probe Provenance Contract (J-HSH)

> **Authored 2026-06-21 — J-HSH Phase 1.** Rule #36 (Output Provenance),
> Rule #13 (Fail-Loud), Rule #2 (Hardware-First).
> Source audit: `HARDWARE_STAGE6_AUDIT.md` §1–§16, §22–§32, §50, §51.

## Why this contract exists

Before J-HSH, a Stage-6 wizard green checkmark could come from five
indistinguishable sources: a real hardware probe, a swallowed API error, a
hardcoded `passed=True`, a synthesised pass-window value, or a zero-test
"Mark PASS" button. The response shape carried no field that let the wizard,
the `hw_status.yaml` exporter, or the cert pack tell them apart. This
contract adds the one field that makes the difference visible: `source`.

## The `source` field

Every `/api/hardware/*` probe response carries a top-level `source`:

```python
ProbeSource = Literal["hardware", "synthetic"]
```

| `source` | Meaning | How it is reached |
|---|---|---|
| `hardware` | A real reading from the bridge daemon. | `bridge_service.is_alive()` returned true. A live bridge always wins. |
| `synthetic` | A deterministic dev fixture. Still runs the real C++ fits, but is tagged so the cert pack refuses to sign a tree containing it. | `?source=synthetic` query flag **or** the legacy `JIHAD_HW_PROBES_ALLOW_MOCK` env hatch. |

There is no third value. With **no bridge AND no synthetic opt-in**, the
endpoint returns **HTTP 503** (SR-HIL-015) — never an auto-greened mock that
masquerades as hardware.

### Resolution precedence (`_resolve_probe_source`)

1. `bridge_service.is_alive()` → `"hardware"`.
2. `?source=synthetic` → `"synthetic"` (request-scoped, honest dev path).
3. `JIHAD_HW_PROBES_ALLOW_MOCK` truthy → `"synthetic"` (legacy env hatch,
   now honestly labelled synthetic instead of masquerading as hardware).
4. otherwise → HTTP 503.

`?source=hardware` with no bridge still returns 503 — you cannot get a
hardware reading without hardware.

## Computed `passed` (Rule #13)

Calibration `passed` is **derived** from the post-fit `residual_rms` vs a
per-sensor threshold — never hardcoded `True` (audit §3/§12):

| Sensor | Threshold | Synthetic-fixture residual (observed) |
|---|---|---|
| gyro | 5.0e-3 rad/s | ~9.8e-5 |
| accel | 5.0e-2 m/s² | ~1.8e-4 |
| mag | 1.0e-1 (normalised) | ~1.6e-2 |
| pitot | 5.0 Pa | ~0.47 |
| baro | 5.0 Pa | ~0.49 |

A clean synthetic run passes; a garbage silicon reading whose fit residual
exceeds the threshold fails loudly with the residual + threshold in the
audit summary.

## Downstream obligations

- **Wizard (J-HSH Phase 2):** renders a `SOURCE: HARDWARE` / `SOURCE:
  SYNTHETIC — DEV ONLY` badge per probe; synthetic blocks wizard advancement
  to sign-off.
- **`hw_status.yaml` (J-HSH Phase 3):** emits `source` per probe.
- **Cert pack (J-HSH Phase 3):** refuses to sign if any probe in the tree
  has `source=synthetic`.
- **Risk aggregator (J-RAG):** scores `source` per signal.

## Compatibility

- The `source` field is **additive**; existing flat response bodies are
  unchanged.
- The legacy `JIHAD_HW_PROBES_ALLOW_MOCK` env hatch still works for offline
  dev, but its probes are now labelled `synthetic` (so they cannot reach a
  signed cert pack). Removing the env hatch entirely is tracked separately.
