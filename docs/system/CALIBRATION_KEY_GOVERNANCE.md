# Calibration Key Governance

@req SR-CAL-001
@req SR-DEP-001

The calibration key is independent from the firmware/build signing key.
It signs only `CalibrationRecord` bytes for the writable CAL flash
partition. Recalibrating a board must not require rebuilding firmware,
and a build-signing key must not authorize post-flash sensor bias writes.

## Key Material

- Private seed: held by the lab calibration station only.
- Public key: committed as `docs/system/keys/calibration_public_ed25519.hex`.
- Firmware trust anchor: generated into `embedded/runtime/include/jihad/runtime/generated_calibration_public_key.hpp`.
- Server env: `JIHAD_CALIBRATION_SIGNING_KEY` as base64 raw 32-byte seed, or `JIHAD_CALIBRATION_SIGNING_KEY_FILE` as a raw seed file.
- Public-key pin: `JIHAD_CALIBRATION_PUBLIC_KEY_FILE`, defaulting to `docs/system/keys/calibration_public_ed25519.hex`.

## Provisioning

Run:

```bash
python tools/generate_calibration_keypair.py
```

The tool writes a gitignored private seed under `keys/*.priv`, writes the
public key hex under `docs/system/keys/`, and regenerates the firmware
header. Use `--force` only during an intentional key rotation.

## Verification Policy

- `POST /api/calibration/flash` signs the CAL record with the configured
  calibration private key or verifies the provided `signatureHex` against
  the configured public key before any flash attempt.
- The embedded loader verifies Ed25519 over the record payload bytes
  before returning `LoadResult::OK`.
- Structural K3 signatures are no longer accepted.
- If the private seed does not derive the configured public key, the
  backend fails closed and refuses to flash.

## Rotation

1. Generate a new keypair with `tools/generate_calibration_keypair.py --force`
   on the authorized lab station.
2. Commit the new public hex and generated firmware header.
3. Rebuild firmware so boards pin the new public key.
4. Archive the old public key with the calibration audit records that used it.
5. Reflash/recalibrate affected boards before arming.

## Loss Or Compromise

- Lost private seed: generate a new keypair and rebuild firmware before any
  further calibration writes.
- Suspected compromise: revoke lab station access, rotate the key, and
  require a fresh calibration record signed by the new key before arming.
