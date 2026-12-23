import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { adminSession, requestHasSameOrigin, sanitizeLocalPath } from "./auth";

const SECRET = "map-admin-auth-test-session-secret-0001";

beforeEach(() => {
  vi.stubEnv("KOR_TRAVEL_MAP_UI_ADMIN_USERNAME", "admin");
  vi.stubEnv("KOR_TRAVEL_MAP_UI_SESSION_SECRET", SECRET);
  vi.stubEnv("KOR_TRAVEL_MAP_UI_PASSWORD_DB", undefined);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
});

describe("출처 판정", () => {
  // 앞단이 X-Forwarded-Proto를 넘기지 않아 안에서는 http로 보이는 요청이다.
  const fromOrigin = (origin?: string) => ({
    headers: new Headers(origin ? { origin } : {}),
    url: "http://internal:12705/api/auth/login",
  });

  it.each([
    ["Origin 없음", undefined, true],
    ["요청 주소와 같음", "http://internal:12705", true],
    ["설정한 공개 주소", "https://map.example.org", true],
    ["설정에 없는 주소", "https://other.example", false],
  ])("%s", (_name, origin, allowed) => {
    vi.stubEnv(
      "KOR_TRAVEL_MAP_UI_PUBLIC_ORIGINS",
      "https://map.example.org, https://www.map.example.org",
    );
    expect(requestHasSameOrigin(fromOrigin(origin))).toBe(allowed);
  });

  it("공개 주소를 설정하지 않으면 요청 주소만 본다", () => {
    vi.stubEnv("KOR_TRAVEL_MAP_UI_PUBLIC_ORIGINS", undefined);
    expect(requestHasSameOrigin(fromOrigin("https://map.example.org"))).toBe(false);
  });

  it("브라우저가 다른 사이트라고 알리면 Origin이 없어도 거절한다", () => {
    expect(
      requestHasSameOrigin({ headers: new Headers({ "sec-fetch-site": "cross-site" }) }),
    ).toBe(false);
  });
});

it.each(["/%09/other.test", "/%0a/other.test", "/%0d/other.test", "/%250a/other.test"])(
  "다른 사이트로 읽히는 이동 경로는 첫 화면으로 바꾼다: %s",
  (raw) => {
    expect(sanitizeLocalPath(raw)).toBe("/");
  },
);

describe("이전 버전이 발급한 세션", () => {
  async function hmac(payload: string): Promise<string> {
    const key = await crypto.subtle.importKey(
      "raw",
      new TextEncoder().encode(SECRET),
      { name: "HMAC", hash: "SHA-256" },
      false,
      ["sign"],
    );
    const signature = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(payload));
    return Buffer.from(signature).toString("base64url");
  }

  it("다시 로그인하지 않아도 되고, 계정이나 브라우저가 다르면 거절한다", async () => {
    const userAgent = "legacy-browser/1.0";
    const iat = 1_800_000_000;
    const payload = Buffer.from(
      JSON.stringify({
        aud: "kor-travel-map-admin",
        exp: iat + 8 * 60 * 60,
        fp: await hmac(`fingerprint:${userAgent}`),
        iat,
        sid: Buffer.from(new Uint8Array(32).fill(7)).toString("base64url"),
        sub: "admin",
        v: 1,
      }),
    ).toString("base64url");
    const cookie = `${payload}.${await hmac(payload)}`;
    const status = async (agent: string) =>
      (await adminSession.verify(cookie, new Headers({ "user-agent": agent }))).status;
    vi.useFakeTimers({ now: (iat + 60) * 1000, toFake: ["Date"] });

    expect(await status(userAgent)).toBe("valid");
    expect(await status("other-browser")).toBe("invalid");
    vi.stubEnv("KOR_TRAVEL_MAP_UI_ADMIN_USERNAME", "other");
    expect(await status(userAgent)).toBe("invalid");
  });
});
