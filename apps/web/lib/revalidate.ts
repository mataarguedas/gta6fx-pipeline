/** Shared-secret check for POST /api/revalidate (constant time; never logs the secret). */

import { createHash, timingSafeEqual } from "node:crypto";

export const SECRET_HEADER = "x-revalidate-secret";

/** Cache tag on every published-data read (lib/data.ts). */
export const BUNDLE_TAG = "bundle";

/** Constant-time comparison (hashing first makes the lengths equal). */
export function secretsMatch(given: string | null, expected: string | undefined): boolean {
  if (!given || !expected) return false;
  const a = createHash("sha256").update(given).digest();
  const b = createHash("sha256").update(expected).digest();
  return timingSafeEqual(a, b);
}
