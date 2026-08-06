/**
 * Serialized WebGL render queue — ensures only one WebGL context exists
 * at a time across all RocketSnapshot instances, preventing the browser's
 * ~16 context limit from being hit.
 */
const _queue: (() => Promise<void>)[] = []
let _running = false

export async function enqueueRender(fn: () => Promise<void>): Promise<void> {
  return new Promise<void>((resolve) => {
    _queue.push(async () => {
      await fn()
      resolve()
    })
    if (!_running) drain()
  })
}

async function drain() {
  _running = true
  while (_queue.length > 0) {
    const next = _queue.shift()!
    await next()
  }
  _running = false
}
