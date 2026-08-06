/**
 * Deterministic SHA-256 hashing for artifact content.
 * Uses Web Crypto API (available in all modern browsers + Node 19+).
 *
 * Real Ed25519 signing happens in §15.6 (auth + WebAuthn). For now `sign()`
 * returns a deterministic "soft signature" derived from the content hash
 * + the user's display name, so cascade invalidation has something to pin.
 */

export async function sha256(input: string): Promise<string> {
  return sha256Bytes(new TextEncoder().encode(input))
}

/** SHA-256 for portable artifact payloads without converting binary to text. */
export async function sha256Bytes(
  input: Blob | ArrayBuffer | ArrayBufferView,
): Promise<string> {
  const bytes = input instanceof Blob
    ? await blobArrayBuffer(input)
    : ArrayBuffer.isView(input)
      ? input.buffer.slice(input.byteOffset, input.byteOffset + input.byteLength)
      : input
  const buf = await crypto.subtle.digest('SHA-256', bytes)
  return bytesToHex(new Uint8Array(buf))
}

function blobArrayBuffer(blob: Blob): Promise<ArrayBuffer> {
  if (typeof blob.arrayBuffer === 'function') return blob.arrayBuffer()
  return new Promise<ArrayBuffer>((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(reader.error ?? new Error('Blob read failed'))
    reader.onload = () => {
      if (reader.result instanceof ArrayBuffer) resolve(reader.result)
      else reject(new TypeError('Blob reader returned non-binary data'))
    }
    reader.readAsArrayBuffer(blob)
  })
}

/** Stable JSON stringify with sorted keys (makes hash independent of key order). */
export function stableStringify(value: unknown): string {
  if (value === null || typeof value !== 'object') return JSON.stringify(value)
  if (Array.isArray(value)) return `[${value.map(stableStringify).join(',')}]`
  const obj = value as Record<string, unknown>
  const keys = Object.keys(obj).sort()
  return `{${keys.map((k) => `${JSON.stringify(k)}:${stableStringify(obj[k])}`).join(',')}}`
}

export async function hashArtifact(content: unknown): Promise<string> {
  return sha256(stableStringify(content))
}

/**
 * Local receipt fingerprint used only by server-owned atomic sign flows.
 * It is not authorization evidence; generic approvals persist the backend's
 * verified Ed25519 intent returned by `/api/approvals/challenge`.
 */
export async function softSign(contentHash: string, signedBy: string): Promise<string> {
  return sha256(`${signedBy}|${contentHash}|${new Date().toISOString().slice(0, 10)}`)
}

function bytesToHex(bytes: Uint8Array): string {
  let out = ''
  for (let i = 0; i < bytes.length; i++) out += bytes[i].toString(16).padStart(2, '0')
  return out
}
