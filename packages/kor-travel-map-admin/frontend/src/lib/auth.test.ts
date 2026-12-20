import { verifyAdminLogin } from "@/lib/password-rotation";
import { describe, expect, it } from "vitest";

import {
  sanitizeLocalPath,
  createSessionCookieValue,
  hashAdminPasswordForEnv,
  loginRateLimitBucket,
  requestHasSameOrigin,
  verifySessionCookieValue,
} from "./auth";

type AuthRequest = Parameters<typeof requestHasSameOrigin>[0];

const TRUST_PROXY_HEADERS_ENV = "KOR_TRAVEL_MAP_UI_TRUST_PROXY_HEADERS";
// 공용 isStrongSessionSecret는 한 글자 반복·예시 값을 약한 비밀로 거절한다.
const TEST_SESSION_SECRET = "map-admin-auth-test-session-secret-0001";

function requestWithHeaders(headers: Record<string, string>): AuthRequest {
  const normalized = new Map(
    Object.entries(headers).map(([key, value]) => [key.toLowerCase(), value]),
  );
  return {
    headers: {
      get(name: string) {
        return normalized.get(name.toLowerCase()) ?? null;
      },
    },
  };
}

describe("admin auth helpers", () => {
  it("X-Forwarded-For는 기본값에서 로그인 rate-limit 우회에 쓰이지 않는다", () => {
    const buckets = new Set(
      [0, 1, 2, 3, 4, 55].map((index) =>
        loginRateLimitBucket(
          requestWithHeaders({ "x-forwarded-for": `198.51.100.${index}` }),
          {},
        ),
      ),
    );

    // 신뢰 프록시가 없으면 모든 시도가 한 버킷(local)에 쌓여 XFF를 바꿔도 제한을 피하지 못한다.
    expect([...buckets]).toEqual(["local"]);
  });

  it("신뢰 proxy header opt-in 시 X-Forwarded-For 오른쪽 엔트리로 rate-limit을 묶는다", () => {
    const env = { [TRUST_PROXY_HEADERS_ENV]: "true" };
    const buckets = new Set(
      ["spoof-0", "spoof-1", "another-spoof"].map((spoof) =>
        loginRateLimitBucket(
          requestWithHeaders({ "x-forwarded-for": `${spoof}, 10.0.0.9` }),
          env,
        ),
      ),
    );

    expect([...buckets]).toEqual(["ip:10.0.0.9"]);
  });

  it("username이 달라도 비밀번호 검증 결과를 합쳐 invalid로 처리한다", async () => {
    const env = {
      KOR_TRAVEL_MAP_UI_ADMIN_USERNAME: "admin",
      KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH: await hashAdminPasswordForEnv("not-a-secret"),
      KOR_TRAVEL_MAP_UI_SESSION_SECRET: TEST_SESSION_SECRET,
    };

    await expect(
      verifyAdminLogin({ username: "not-admin", password: "not-a-secret" }, env),
    ).resolves.toBe("invalid");
  });

  it("direct HeaderReader의 headers 필드를 RequestLike 경계로 오인하지 않는다", async () => {
    const env = {
      KOR_TRAVEL_MAP_UI_ADMIN_USERNAME: "admin",
      KOR_TRAVEL_MAP_UI_SESSION_SECRET: "session-secret".repeat(3),
    };
    const source = {
      headers: { internal: true },
      get(name: string) {
        return name.toLowerCase() === "user-agent" ? "next-readonly-headers" : null;
      },
    };
    const now = 1_800_000_000_000;

    const cookie = await createSessionCookieValue(source, env, now);

    await expect(
      verifySessionCookieValue(cookie, env, now, source),
    ).resolves.toBe(true);
  });
});

describe("requestHasSameOrigin (CSRF origin check)", () => {
  // 프록시가 X-Forwarded-Proto를 안 보내 내부적으로 http로 보이는 요청을 모사.
  function req(origin: string | null): AuthRequest {
    const all: Record<string, string | null> = { origin };
    return {
      headers: { get: (n: string) => all[n.toLowerCase()] ?? null },
      url: "http://internal:12705/api/auth/login",
    };
  }
  const env = {
    KOR_TRAVEL_MAP_UI_PUBLIC_ORIGINS:
      "https://map.example.org, https://www.map.example.org",
  };

  it("Origin 헤더가 없으면 통과", () => {
    expect(requestHasSameOrigin(req(null), env)).toBe(true);
  });
  it("재구성된 same-origin이면 통과(화이트리스트 불필요)", () => {
    expect(requestHasSameOrigin(req("http://internal:12705"), env)).toBe(true);
  });
  it("프록시가 proto를 빼먹어도, 신뢰 공개 origin이면 통과", () => {
    expect(requestHasSameOrigin(req("https://map.example.org"), env)).toBe(true);
  });
  it("화이트리스트에 없는 외부 origin은 거부(CSRF 방어 유지)", () => {
    expect(requestHasSameOrigin(req("https://evil.example"), env)).toBe(false);
  });
  it("화이트리스트 미설정이면 헤더 기반 검사만(불일치 origin 거부)", () => {
    expect(requestHasSameOrigin(req("https://map.example.org"), {})).toBe(false);
  });
});

it.each(["/%09/attacker.test", "/%0a/attacker.test", "/%0d/attacker.test", "/%250a/attacker.test"])(
  "브라우저가 외부 origin으로 정규화하는 제어문자 redirect를 차단: %s", raw => {
    expect(sanitizeLocalPath(raw)).toBe("/");
    expect(new URL(sanitizeLocalPath(raw), "https://local.test").origin).toBe("https://local.test");
  },
);

it.each([100_000, 2_000_001])("Map 발급 해시 %i회 검증과 잘못된 반복 수 거부", async iterations => {
  const input = { username: " admin ", password: "검증용 문자열" };
  const hash = await hashAdminPasswordForEnv(input.password, new Uint8Array(16).fill(255), iterations);
  const verify = (value: string) => verifyAdminLogin(input, {
    KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH: value,
    KOR_TRAVEL_MAP_UI_SESSION_SECRET: TEST_SESSION_SECRET,
  });
  await expect(verify(hash)).resolves.toBe("ok");
  for (const invalid of ["99999", "4294967296"]) {
    await expect(verify(hash.replace(String(iterations), invalid))).resolves.toBe("invalid");
  }
});

describe("공용 admin-session 이관 호환", () => {
  async function hmac(payload: string, secret: string): Promise<string> {
    const key = await crypto.subtle.importKey(
      "raw",
      new TextEncoder().encode(secret),
      { name: "HMAC", hash: "SHA-256" },
      false,
      ["sign"],
    );
    const signature = new Uint8Array(
      await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(payload)),
    );
    return Buffer.from(signature).toString("base64url");
  }

  it("이관 전 Map 구현이 발급한 형식의 쿠키를 그대로 검증한다(재로그인 불필요)", async () => {
    const env = {
      KOR_TRAVEL_MAP_UI_ADMIN_USERNAME: "admin",
      KOR_TRAVEL_MAP_UI_SESSION_SECRET: TEST_SESSION_SECRET,
    };
    const userAgent = "legacy-browser/1.0";
    const source = requestWithHeaders({ "user-agent": userAgent });
    const iat = 1_800_000_000;
    // 이관 전 auth.ts의 createSessionCookieValue와 같은 필드 순서·서명이다.
    const payload = {
      aud: "kor-travel-map-admin",
      exp: iat + 8 * 60 * 60,
      fp: await hmac(`fingerprint:${userAgent}`, TEST_SESSION_SECRET),
      iat,
      sid: Buffer.from(new Uint8Array(32).fill(7)).toString("base64url"),
      sub: "admin",
      v: 1,
    };
    const payloadPart = Buffer.from(JSON.stringify(payload)).toString("base64url");
    const cookie = `${payloadPart}.${await hmac(payloadPart, TEST_SESSION_SECRET)}`;

    await expect(
      verifySessionCookieValue(cookie, env, (iat + 60) * 1000, source),
    ).resolves.toBe(true);
    // 다른 계정·다른 UA로는 통과하지 않는다(expectedSubject·fp 결박 유지).
    await expect(
      verifySessionCookieValue(
        cookie,
        { ...env, KOR_TRAVEL_MAP_UI_ADMIN_USERNAME: "other" },
        (iat + 60) * 1000,
        source,
      ),
    ).resolves.toBe(false);
    await expect(
      verifySessionCookieValue(
        cookie,
        env,
        (iat + 60) * 1000,
        requestWithHeaders({ "user-agent": "other-browser" }),
      ),
    ).resolves.toBe(false);
  });

  it("Sec-Fetch-Site: cross-site는 Origin이 없어도 거절한다", () => {
    expect(
      requestHasSameOrigin(requestWithHeaders({ "sec-fetch-site": "cross-site" }), {}),
    ).toBe(false);
  });
});
