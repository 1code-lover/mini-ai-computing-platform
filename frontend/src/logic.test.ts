import { afterEach, describe, expect, it, vi } from "vitest";
import { makeIdempotencyKey, validPageOffset } from "./logic";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("validPageOffset", () => {
  it("keeps an in-range page offset", () => {
    expect(validPageOffset(50, 120, 50)).toBe(50);
  });

  it("clamps to the last non-empty page when filter results shrink", () => {
    expect(validPageOffset(50, 50, 50)).toBe(0);
    expect(validPageOffset(100, 75, 50)).toBe(50);
  });

  it("returns zero for empty results, negative or non-aligned offsets", () => {
    expect(validPageOffset(50, 0, 50)).toBe(0);
    expect(validPageOffset(-10, 80, 50)).toBe(0);
    expect(validPageOffset(63, 200, 50)).toBe(50);
  });
});

describe("makeIdempotencyKey", () => {
  it("prefers native randomUUID when available", () => {
    vi.stubGlobal("crypto", { randomUUID: () => "00000000-0000-4000-8000-000000000001" });
    expect(makeIdempotencyKey()).toBe("00000000-0000-4000-8000-000000000001");
  });

  it("falls back to getRandomValues when randomUUID is unavailable or throws", () => {
    const fakeCrypto = {
      getRandomValues: (bytes: Uint8Array) => {
        bytes.forEach((_, index) => {
          bytes[index] = (index * 17 + 3) & 0xff;
        });
        return bytes;
      },
    };
    vi.stubGlobal("crypto", fakeCrypto);
    const key = makeIdempotencyKey();
    expect(key).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);

    vi.stubGlobal("crypto", {
      ...fakeCrypto,
      randomUUID: () => {
        throw new DOMException("requires secure context", "SecurityError");
      },
    });
    expect(makeIdempotencyKey()).toHaveLength(key.length);
  });

  it("still produces printable non-space keys when Web Crypto is absent", () => {
    vi.stubGlobal("crypto", undefined);
    const a = makeIdempotencyKey();
    const b = makeIdempotencyKey();
    expect(a).toMatch(/^idem-[\x21-\x7e]+$/);
    expect(a).not.toBe(b);
  });
});
