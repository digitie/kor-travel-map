// @vitest-environment node

import { hashAdminPassword } from "@kor-travel/ui/admin-password";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { POST as login } from "@/app/api/auth/login/route";

const SECRET = "p".repeat(32);

beforeEach(() => {
  vi.stubEnv("KOR_TRAVEL_MAP_UI_ADMIN_USERNAME", "admin");
  vi.stubEnv("KOR_TRAVEL_MAP_UI_SESSION_SECRET", "map-admin-login-test-secret-00000001");
  vi.stubEnv("KOR_TRAVEL_MAP_UI_PASSWORD_DB", undefined);
  vi.stubEnv("KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET", SECRET);
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

function request(body: string, headers: Record<string, string> = {}) {
  return new Request("https://admin.test/api/auth/login", { method: "POST", body, headers });
}

function recorded(fetchMock: ReturnType<typeof vi.fn>, index = 0) {
  const [target, init] = fetchMock.mock.calls[index] as [URL, RequestInit];
  return {
    path: new URL(target).pathname,
    headers: new Headers(init.headers),
    body: JSON.parse(String(init.body)) as Record<string, unknown>,
  };
}

it("로그인하면 세션을 주고 내부 API에 기록한다", async () => {
  vi.stubEnv("KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH", ` ${await hashAdminPassword("검증용")} `);
  const fetchMock = vi.fn().mockResolvedValue({ ok: true });
  vi.stubGlobal("fetch", fetchMock);

  const response = await login(
    request(JSON.stringify({ username: " admin ", password: "검증용", next: "/features" }), {
      "x-request-id": "browser-made",
      "x-forwarded-for": "198.51.100.7",
    }),
  );

  expect(await response.json()).toEqual({ ok: true, next: "/features" });
  expect(response.headers.get("set-cookie")).toMatch(/^ktm_admin_session=.+HttpOnly; SameSite=Strict/);
  const record = recorded(fetchMock);
  expect(record.path).toBe("/v1/admin/auth-events");
  expect(record.headers.get("x-kor-travel-map-actor")).toBe("ui-auth");
  expect(record.headers.get("x-kor-travel-map-roles")).toBe("viewer,operator,admin");
  expect(record.headers.get("x-kor-travel-map-admin-proxy-secret")).toBe(SECRET);
  // 앞단을 신뢰하지 않으므로 브라우저가 보낸 주소와 요청 ID는 싣지 않는다.
  expect(record.body).toMatchObject({ outcome: "succeeded", client_ip: null, request_id: null });
});

it.each([
  ["새 이름", { KOR_TRAVEL_MAP_UI_TRUSTED_PROXY_HOPS: "1" }, "198.51.100.7"],
  ["옛 이름", { KOR_TRAVEL_MAP_UI_TRUST_PROXY_HEADERS: "true" }, "198.51.100.7"],
  [
    "새 이름의 0이 옛 이름보다 먼저",
    { KOR_TRAVEL_MAP_UI_TRUSTED_PROXY_HOPS: "0", KOR_TRAVEL_MAP_UI_TRUST_PROXY_HEADERS: "true" },
    null,
  ],
])("신뢰하는 앞단의 단 수: %s", async (_name, env, expected) => {
  for (const [name, value] of Object.entries(env)) vi.stubEnv(name, value);
  const fetchMock = vi.fn().mockResolvedValue({ ok: true });
  vi.stubGlobal("fetch", fetchMock);
  await login(request("{", { "x-forwarded-for": "spoofed, 198.51.100.7" }));
  expect(recorded(fetchMock).body.client_ip).toBe(expected);
});

it("읽을 수 없는 본문, 너무 큰 본문, 읽을 수 없는 비밀번호 설정을 구분한다", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true }));
  const attempt = JSON.stringify({ username: "admin", password: "검증용" });
  expect((await login(request("{"))).status).toBe(400);
  expect((await login(request(JSON.stringify({ username: "a".repeat(20_000) })))).status).toBe(413);
  for (const hash of [undefined, "검증용", "pbkdf2_sha256$1$잘림"]) {
    vi.stubEnv("KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH", hash);
    expect((await login(request(attempt))).status).toBe(503);
  }
});

it("기록하지 못해도 로그인은 진행하고 경고에 비밀을 남기지 않는다", async () => {
  vi.stubEnv("KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH", await hashAdminPassword("검증용"));
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 503 }));
  const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
  const response = await login(request(JSON.stringify({ username: "admin", password: "검증용" })));
  expect(response.status).toBe(200);
  const logged = JSON.stringify(warn.mock.calls);
  expect(logged).toContain("503");
  expect(logged).not.toContain(SECRET);
});
