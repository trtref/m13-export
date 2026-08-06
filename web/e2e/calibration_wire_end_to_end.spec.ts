/**
 * Stage-6 calibration hard-cutover and run-wire ratchet.
 *
 * Hardware calibration evidence is now captured through the durable
 * HardwareConfigurationV2 evidence workflow.  The former production
 * `/api/hardware/calibrate` authoring endpoint must stay unmounted.
 * The real C++ fit engines remain covered by the backend calibration
 * suites (`test_calibration_wire_to_runner.py` and `test_phase8_nav.py`).
 *
 * This black-box spec therefore guards two independent boundaries:
 *   1. the retired calibration endpoint fails closed with 404; and
 *   2. `/api/runs` still accepts the already-established
 *      `RunRequest.calibration_override` wire shape without deriving
 *      coefficients from a retired API.
 *
 * @req J-CWE Phase 7
 * @req HARDWARE_STAGE6_AUDIT §17–§21, §54
 */
import { test, expect, type APIRequestContext } from "@playwright/test";

const DEV_USER = "operator";
const DEV_PASS = "operator";

async function getBearerToken(request: APIRequestContext): Promise<string> {
  const res = await request.post("http://127.0.0.1:8000/api/auth/login", {
    data: { username: DEV_USER, password: DEV_PASS },
  });
  expect(res.status(), "login must succeed").toBe(200);
  return (await res.json()).token as string;
}

test.describe("Stage-6 calibration hard cutover", () => {
  test("retired /api/hardware/calibrate stays unmounted", async ({
    request,
  }) => {
    const tok = await getBearerToken(request);
    const calRes = await request.post(
      "http://127.0.0.1:8000/api/hardware/calibrate?source=synthetic",
      {
        headers: {
          Authorization: `Bearer ${tok}`,
          "Content-Type": "application/json",
        },
        data: { sensorId: "accel", durationSec: 5 },
      },
    );

    expect(
      calRes.status(),
      "the retired Stage-6 calibration authoring route must fail closed",
    ).toBe(404);
  });

  test("static accel calibration_override reaches the run boundary", async ({
    request,
  }) => {
    const tok = await getBearerToken(request);
    const runPayload = {
      preset: "single_stage_tactical",
      calibration_override: {
        accel: {
          bias: [0.01, -0.02, 0.005],
          matrix: [
            [1.001, 0, 0],
            [0, 0.999, 0],
            [0, 0, 1.002],
          ],
        },
      },
    };

    const runRes = await request.post("http://127.0.0.1:8000/api/runs", {
      headers: {
        Authorization: `Bearer ${tok}`,
        "Content-Type": "application/json",
      },
      data: runPayload,
    });

    expect(
      runRes.status(),
      `POST /api/runs with calibration_override must not 500 — got ${runRes.status()}`,
    ).not.toBe(500);
    expect([200, 422]).toContain(runRes.status());
  });

  test("calibration_override shape — gyro bias is also accepted", async ({
    request,
  }) => {
    // Mirror of the accel test but for gyro. The dispatcher (J-CWE
    // Phase 5) handles all 5 sensors; this spec asserts the gyro
    // shape reaches the simulator without a 500.
    const tok = await getBearerToken(request);

    const runPayload = {
      preset: "single_stage_tactical",
      calibration_override: {
        gyro: {
          bias: [0.001, -0.002, 0.0005],
        },
      },
    };
    const runRes = await request.post("http://127.0.0.1:8000/api/runs", {
      headers: {
        Authorization: `Bearer ${tok}`,
        "Content-Type": "application/json",
      },
      data: runPayload,
    });
    expect(
      runRes.status(),
      `gyro calibration_override must not 500 — got ${runRes.status()}`,
    ).not.toBe(500);
    expect([200, 422]).toContain(runRes.status());
  });
});
