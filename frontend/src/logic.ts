export function validPageOffset(offset: number, total: number, pageSize: number): number {
  if (total <= 0 || pageSize <= 0) return 0;
  const aligned = Math.max(0, Math.floor(offset));
  const safeOffset = aligned - (aligned % pageSize);
  const lastPageOffset = Math.floor((total - 1) / pageSize) * pageSize;
  return Math.min(safeOffset, lastPageOffset);
}

export function makeIdempotencyKey(): string {
  try {
    const cryptoObj = globalThis.crypto;
    if (cryptoObj && typeof cryptoObj.randomUUID === "function") {
      return cryptoObj.randomUUID();
    }
  } catch {
    // Fall back to getRandomValues / timestamp below in non-secure browser contexts.
  }

  try {
    const cryptoObj = globalThis.crypto;
    if (cryptoObj && typeof cryptoObj.getRandomValues === "function") {
      const bytes = new Uint8Array(16);
      cryptoObj.getRandomValues(bytes);
      bytes[6] = (bytes[6] & 0x0f) | 0x40;
      bytes[8] = (bytes[8] & 0x3f) | 0x80;
      const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
      return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
    }
  } catch {
    // Final non-cryptographic fallback: idempotency keys only require uniqueness per client retry.
  }

  return `idem-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}`;
}
