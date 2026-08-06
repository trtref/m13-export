/**
 * Proxy-safe deep clone for Vue reactive drafts.
 *
 * `structuredClone` throws `DataCloneError` ("could not be cloned") on a Vue
 * reactive Proxy — V8 refuses to clone Proxy exotic objects (verified:
 * `structuredClone(new Proxy({}, {}))` throws). Every wizard mutator that did
 * `structuredClone(store.draft.*)` therefore hard-crashed at runtime on the
 * first click. This was invisible to the source-text component tests because
 * the component is never mounted (Rule #31 L1 handler-execution blind spot).
 *
 * The wizard drafts are pure data (null / number / string / boolean / nested
 * plain objects + arrays — no functions, Dates, Maps, or `undefined` in
 * required slots), so a JSON round-trip is a lossless, proxy-safe deep clone.
 * Same idiom as the (pre-existing) `useScenarioStore._deepClone`.
 *
 * Do NOT use `structuredClone` on reactive state anywhere in `web/src` — the
 * CI gate `tools/check_no_structured_clone_on_reactive.py` (Rule #31
 * enforcement) forbids it and steers every call here.
 */
export function deepClone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}
