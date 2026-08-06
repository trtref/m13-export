import { api } from "./client";

export interface CancellableRunTransportOptions {
  signal?: AbortSignal;
  operationGroup?: string;
  responseProfile?: "full" | "trajectory";
}

let runOperationSequence = 0;

export function createRunOperationId(prefix = "run"): string {
  const uuid = globalThis.crypto?.randomUUID?.();
  if (uuid) return `${prefix}-${uuid}`;
  runOperationSequence += 1;
  return `${prefix}-${Date.now().toString(36)}-${runOperationSequence.toString(36)}`;
}

/** POST an expensive run with a server-visible cancellation identity. */
export async function postCancellableRun<T>(
  path: string,
  body: unknown,
  opts?: CancellableRunTransportOptions,
  timeout = 120_000,
): Promise<T> {
  const operationId = createRunOperationId();
  let cancelRequest: Promise<void> | null = null;
  const requestNativeCancellation = (): Promise<void> => {
    if (cancelRequest !== null) return cancelRequest;
    cancelRequest = api
      .post(`/runs/${encodeURIComponent(operationId)}/cancel`, undefined, {
        timeout: 5_000,
      })
      .then(() => undefined);
    return cancelRequest;
  };
  const onAbort = (): void => {
    void requestNativeCancellation().catch(() => undefined);
  };
  opts?.signal?.addEventListener("abort", onAbort, { once: true });
  try {
    const response = await api.post<T>(path, body, {
      timeout,
      signal: opts?.signal,
      headers: {
        "X-Jihad-Run-Id": operationId,
        ...(opts?.operationGroup
          ? { "X-Jihad-Run-Group": opts.operationGroup }
          : {}),
        ...(opts?.responseProfile
          ? { "X-Jihad-Response-Profile": opts.responseProfile }
          : {}),
      },
    });
    return response.data;
  } catch (requestError) {
    if (opts?.signal?.aborted) {
      try {
        await requestNativeCancellation();
      } catch (cancelError) {
        throw new Error(
          `Simulation transport aborted but native cancellation failed: ${String(cancelError)}`,
          { cause: requestError },
        );
      }
    }
    throw requestError;
  } finally {
    opts?.signal?.removeEventListener("abort", onAbort);
  }
}
