import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/cache", () => ({ revalidateTag: vi.fn(), cacheLife: vi.fn(), cacheTag: vi.fn() }));

import { revalidateTag } from "next/cache";

import { POST } from "@/app/api/revalidate/route";
import { SECRET_HEADER, secretsMatch } from "@/lib/revalidate";

const post = (headers: Record<string, string> = {}) =>
  POST(new Request("http://localhost/api/revalidate", { method: "POST", headers, body: '{"tag":"bundle"}' }));

beforeEach(() => {
  vi.mocked(revalidateTag).mockClear();
  vi.unstubAllEnvs();
  vi.stubEnv("REVALIDATE_SECRET", "s3cret");
});

describe("POST /api/revalidate", () => {
  it("401 without a secret", async () => {
    const res = await post();
    expect(res.status).toBe(401);
    expect(revalidateTag).not.toHaveBeenCalled();
  });

  it("401 with the wrong secret", async () => {
    expect((await post({ [SECRET_HEADER]: "nope" })).status).toBe(401);
    expect(revalidateTag).not.toHaveBeenCalled();
  });

  it("401 when the server has no secret configured", async () => {
    vi.stubEnv("REVALIDATE_SECRET", "");
    expect((await post({ [SECRET_HEADER]: "" })).status).toBe(401);
  });

  it("200 and revalidates the bundle tag with the right secret", async () => {
    const res = await post({ [SECRET_HEADER]: "s3cret" });
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ revalidated: true, tag: "bundle" });
    expect(revalidateTag).toHaveBeenCalledWith("bundle", "max");
  });

  it("never echoes the secret", async () => {
    const res = await post({ [SECRET_HEADER]: "wrong-guess" });
    expect(await res.text()).not.toContain("wrong-guess");
  });
});

describe("secretsMatch", () => {
  it.each<[string | null, string | undefined, boolean]>([
    ["a", "a", true],
    ["a", "b", false],
    ["a", "aa", false],
    [null, "a", false],
    ["a", undefined, false],
    ["", "", false],
  ])("%j vs %j -> %s", (given, expected, want) => expect(secretsMatch(given, expected)).toBe(want));
});
