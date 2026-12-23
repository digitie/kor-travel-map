import { pbkdf2Sync, randomBytes, randomUUID } from "node:crypto";
import { mkdtempSync, rmSync, unlinkSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { initializePasswordStore } from "@kor-travel/ui/admin-password-rotation";
import { NextRequest } from "next/server";
import { afterEach, expect, it, vi } from "vitest";

import { GET as apiProxy } from "../../proxy/[...path]/route";
import { POST as login } from "../login/route";
import { POST as logout } from "../logout/route";
import { GET, POST } from "./route";
import { proxy as pageGate } from "@/proxy";

const origin = "https://admin.test";
const actor = "operator-test";

function request(path: string, cookie = "", body?: object) {
  return new NextRequest(origin + "/api/auth/" + path, {
    headers: { cookie, origin, "content-type": "application/json" },
    method: body ? "POST" : "GET",
    body: body && JSON.stringify(body),
  });
}

const cookieOf = (response: Response) => response.headers.get("set-cookie")!.split(";")[0];

afterEach(() => vi.unstubAllEnvs());

it("관리자 세션과 Origin을 검증하고 교체 뒤 초기 해시로 돌아가지 않는다", async () => {
  const directory = mkdtempSync(join(tmpdir(), "rotation-"));
  const path = join(directory, "password.sqlite");
  const current = randomUUID();
  const next = randomUUID();
  const salt = randomBytes(16);
  const digest = pbkdf2Sync(current, salt, 100000, 32, "sha256");
  const hash = ["pbkdf2_sha256", 100000, salt.toString("base64url"), digest.toString("base64url")].join("$");
  vi.stubEnv("KOR_TRAVEL_MAP_UI_ADMIN_USERNAME", actor);
  vi.stubEnv("KOR_TRAVEL_MAP_ADMIN_SESSION_ROLES", "admin");
  vi.stubEnv("KOR_TRAVEL_MAP_UI_SESSION_SECRET", randomUUID() + randomUUID());
  vi.stubEnv("KOR_TRAVEL_MAP_UI_PUBLIC_ORIGINS", origin);
  vi.stubEnv("KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH", hash);
  vi.stubEnv("KOR_TRAVEL_MAP_UI_PASSWORD_DB", undefined);
  vi.stubEnv("KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET", undefined);
  vi.stubEnv("KOR_TRAVEL_MAP_API_INTERNAL_URL", "http://127.0.0.1:1");
  const signIn = (password: string) => login(request("login", "", { username: actor, password }));
  try {
    const session = await signIn(current);
    expect(session.status).toBe(200);
    let cookie = cookieOf(session);
    const otherDevice = cookieOf(await signIn(current));
    // 다른 기기가 화면을 열 때와 자료를 요청할 때를 따로 본다.
    const page = async (value: string) =>
      (await pageGate(new NextRequest(`${origin}/features`, { headers: { cookie: value } }))).headers.get("location");
    const data = async (value: string) =>
      (await apiProxy(new NextRequest(`${origin}/api/proxy/v1/admin/features`, { headers: { cookie: value } }), {
        params: Promise.resolve({ path: ["v1", "admin", "features"] }),
      })).status;
    expect(await page(otherDevice)).toBeNull();
    const read = () => GET(request("password", cookie));
    const off = await read();
    expect(off.status).toBe(200);
    expect(await off.json()).toEqual({ state: "unconfigured" });
    vi.stubEnv("KOR_TRAVEL_MAP_UI_PASSWORD_DB", path);
    expect((await signIn(current)).status).toBe(503);
    initializePasswordStore(path, actor);
    expect((await GET(request("password"))).status).toBe(401);
    vi.stubEnv("KOR_TRAVEL_MAP_UI_ADMIN_USERNAME", "other");
    expect((await read()).status).toBe(401);
    vi.stubEnv("KOR_TRAVEL_MAP_UI_ADMIN_USERNAME", actor);
    const change = (password = current, version = 0) => request("password", cookie, {
      current_password: password, new_password: next, expected_version: version,
    });
    vi.stubEnv("KOR_TRAVEL_MAP_ADMIN_SESSION_ROLES", "operator");
    expect((await POST(change())).status).toBe(403);
    vi.stubEnv("KOR_TRAVEL_MAP_ADMIN_SESSION_ROLES", "admin");
    const missing = change();
    missing.headers.delete("origin");
    expect((await POST(missing)).status).toBe(403);
    const cross = change();
    cross.headers.set("origin", "https://other.test");
    expect((await POST(cross)).status).toBe(403);
    expect(await (await read()).json()).toEqual({ version: 0 });
    expect(await page(otherDevice)).toBeNull();
    const changed = await POST(change());
    expect(await changed.json()).toEqual({ version: 1 });
    const before = cookie;
    cookie = cookieOf(changed);
    // 비밀번호를 바꾸면 바꾼 기기만 새 세션으로 이어지고, 옛 세션은 화면과 자료 요청에서 모두 끝난다.
    expect(await page(cookie)).toBeNull();
    for (const old of [before, otherDevice]) {
      expect(await page(old)).toContain("/login?next=");
      expect(await data(old)).toBe(401);
    }
    expect((await POST(change())).status).toBe(409);
    expect((await signIn(current)).status).toBe(401);
    vi.stubEnv("KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH", undefined);
    expect((await signIn(next)).status).toBe(200);
    for (let i = 0; i < 5; i++) {
      expect((await POST(change(randomUUID(), 1))).status).toBe(403);
    }
    expect((await POST(change(randomUUID(), 1))).status).toBe(429);
    await logout(request("logout", cookie, {}));
    expect((await read()).status).toBe(401);
    unlinkSync(path);
    vi.stubEnv("KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH", hash);
    expect((await signIn(current)).status).toBe(503);
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
}, 15000);
