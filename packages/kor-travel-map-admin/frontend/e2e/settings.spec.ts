import { expect, test, type Page, type Route } from "@playwright/test";

import { bffApiPath } from "./bff-api-path";
import { CAPABILITIES, fullMenuAccess } from "./menu-access";
import { installInertOpsLiveWebSocket } from "./ws-isolation";

/**
 * `/admin/settings` — 공용 `PublicApiKeyPanel`·`AuthEventTable` 채택(mocked).
 * - 폐기는 확인창을 거치고, 목록 새로 받기가 300ms보다 늦어도 포커스가 body로 빠지지 않는다.
 * - 관리자가 아닌 세션은 키를 만들거나 폐기할 수 없고 로그인 기록을 요청하지 않는다.
 * - `/v1/admin/me`의 `roles`가 없거나 틀리면(AC-17) 화면이 던지지 않고 최소 권한 + 다시 시도 안내로 남는다.
 */

type KeyRecord = {
  public_api_key_id: string;
  key_hint: string;
  state: "active" | "revoked";
  created_at: string;
  label: string | null;
  revoked_at: string | null;
};

const KEY: KeyRecord = {
  public_api_key_id: "pak_e2e_1",
  key_hint: "abc123",
  state: "active",
  created_at: "2026-12-17T01:00:00+00:00",
  label: "운영 연동",
  revoked_at: null,
};

async function json(route: Route, body: unknown, status = 200, delayMs = 0) {
  if (delayMs) await new Promise((resolve) => setTimeout(resolve, delayMs));
  await route.fulfill({ status, json: body });
}

async function mockSettings(page: Page, state: { keys: KeyRecord[]; authEventCalls: number; keyCalls?: number }) {
  await page.route("**/api/proxy/**", async (route) => {
    const request = route.request();
    const path = bffApiPath(request.url());
    const meta = { duration_ms: 1, request_id: "e2e-settings" };
    if (request.method() === "GET" && path === "/v1/admin/public-api-keys") {
      state.keyCalls = (state.keyCalls ?? 0) + 1;
      // 폐기 뒤 목록 새로 받기를 공용 패널의 포커스 보정 시간(300ms)보다 늦게 끝낸다.
      const revoked = state.keys.some((key) => key.state === "revoked");
      await json(route, { data: { items: state.keys }, meta }, 200, revoked ? 900 : 0);
      return;
    }
    if (request.method() === "GET" && path === "/v1/admin/auth-events") {
      state.authEventCalls += 1;
      await json(route, {
        data: {
          items: [{
            auth_event_id: "ae_1", event_type: "login", outcome: "denied",
            attempted_username: "intruder", reason: "e2e-denied-reason",
            client_ip: "10.0.0.9", user_agent: "e2e", created_at: "2026-12-17T02:00:00+00:00",
          }],
        },
        meta,
      });
      return;
    }
    if (request.method() === "POST" && path === "/v1/admin/public-api-keys") {
      const created: KeyRecord = { ...KEY, public_api_key_id: "pak_e2e_2", label: "새 키" };
      state.keys = [...state.keys, created];
      await json(route, { data: { key: "K".repeat(32), item: created }, meta });
      return;
    }
    if (request.method() === "POST" && path === `/v1/admin/public-api-keys/${KEY.public_api_key_id}/revoke`) {
      expect(request.headers()["idempotency-key"]).toBeTruthy();
      state.keys = state.keys.map((key) =>
        key.public_api_key_id === KEY.public_api_key_id
          ? { ...key, state: "revoked", revoked_at: "2026-12-17T03:00:00+00:00" }
          : key,
      );
      await json(route, { data: state.keys[0], meta });
      return;
    }
    await route.fulfill({ status: 503, json: { detail: "unmocked" } });
  });
  await page.route(CAPABILITIES, fullMenuAccess);
}

test.describe("/admin/settings", () => {
  test("관리자는 키를 만들고 폐기하며 포커스는 결과 안내에 남는다", async ({ page }) => {
    await installInertOpsLiveWebSocket(page, { mockCapabilities: true });
    const state = { keys: [KEY], authEventCalls: 0 };
    await mockSettings(page, state);
    await page.goto("/admin/settings");

    await expect(page.getByRole("heading", { level: 2, name: "공개 API 키" })).toBeVisible();
    await expect(page.getByRole("heading", { level: 2, name: "로그인 감사" })).toBeVisible();
    // 감사 outcome `denied`는 공용 행의 실패로 표시한다.
    const eventRow = page.locator('[data-slot="auth-event-row"]', { hasText: "e2e-denied-reason" });
    await expect(eventRow).toHaveAttribute("data-outcome", "failure");

    await page.getByPlaceholder("예: production-service").fill("새 키");
    await page.getByRole("button", { name: "랜덤 생성" }).click();
    await expect(page.locator('[data-slot="public-api-key-value"]')).toHaveText("K".repeat(32));

    const row = page.locator('[data-slot="public-api-key-row"]', { hasText: "운영 연동" });
    await row.getByRole("button", { name: "폐기" }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: "폐기", exact: true }).click();
    await expect(row).toHaveAttribute("data-state", "revoked");
    await expect(row).toContainText("폐기됨");
    await expect(page.getByText("공개 API 키를 폐기했습니다.")).toBeVisible();
    await page.waitForTimeout(500);
    const focused = await page.evaluate(() => ({
      body: document.activeElement === document.body,
      slot: document.activeElement?.getAttribute("data-slot") ?? null,
    }));
    expect(focused.body).toBe(false);
    expect(focused.slot).toBe("settings-notice");
  });

  test("조회자는 키를 쓰지 못하고 로그인 기록을 요청하지 않는다", async ({ page }) => {
    await installInertOpsLiveWebSocket(page, { mockCapabilities: true, identityRoles: ["viewer"] });
    const state = { keys: [KEY], authEventCalls: 0 };
    await mockSettings(page, state);
    await page.goto("/admin/settings");

    await expect(page.getByTestId("map-admin-identity")).toContainText("조회자");
    await expect(page.locator('[data-slot="public-api-key-row"]')).toHaveCount(1);
    await expect(page.getByRole("button", { name: "랜덤 생성" })).toBeDisabled();
    await expect(page.locator('[data-slot="public-api-key-revoke"]')).toHaveCount(0);
    await expect(page.getByText("로그인 기록은 관리자만 볼 수 있습니다.")).toBeVisible();
    expect(state.authEventCalls).toBe(0);
  });

  test("사용자 확인 실패 시 키와 로그인 기록을 요청하지 않고 재시도할 수 있다", async ({ page }) => {
    await installInertOpsLiveWebSocket(page, { mockCapabilities: true, identityRoles: null });
    const state = { keys: [KEY], authEventCalls: 0, keyCalls: 0 };
    await mockSettings(page, state);
    let restored = false;
    await page.route("**/api/proxy/v1/admin/me", async (route) => {
      if (restored) await json(route, { data: { actor: "e2e-admin", roles: ["admin"] }, meta: {} });
      else await json(route, { error: { code: "UNAVAILABLE" } }, 503);
    });
    await page.goto("/admin/settings");
    await expect(page.getByText("관리 권한을 확인하지 못했습니다.", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "랜덤 생성" })).toBeDisabled();
    expect([state.keyCalls, state.authEventCalls]).toEqual([0, 0]);
    restored = true;
    await page.getByRole("button", { name: "새로고침", exact: true }).first().click();
    await expect.poll(() => state.keyCalls).toBeGreaterThan(0);
    await expect.poll(() => state.authEventCalls).toBeGreaterThan(0);
  });

  test("다른 탭 로그아웃 뒤 같은 계정으로 돌아와도 이전 발급 값을 숨긴다", async ({ page }) => {
    await installInertOpsLiveWebSocket(page, { mockCapabilities: true, identityRoles: ["admin"] });
    const state = { keys: [KEY], authEventCalls: 0 };
    await mockSettings(page, state);
    await page.goto("/admin/settings");
    await page.getByRole("button", { name: "랜덤 생성" }).click();
    const value = page.locator('[data-slot="public-api-key-value"]');
    await expect(value).toHaveText("K".repeat(32));
    const before = state.authEventCalls;
    await page.evaluate(() => window.dispatchEvent(new StorageEvent("storage", { key: "ktm:admin-logout" })));
    await expect(value).toHaveCount(0);
    await page.getByRole("button", { name: "세션 다시 확인" }).click();
    await expect.poll(() => state.authEventCalls).toBeGreaterThan(before);
    await expect(value).toHaveCount(0);
  });

  test("발급 응답이 로그아웃보다 늦어도 이전 평문 키를 다시 열지 않는다", async ({ page }) => {
    await installInertOpsLiveWebSocket(page, { mockCapabilities: true });
    const state = { keys: [KEY], authEventCalls: 0 };
    await mockSettings(page, state);
    let finish!: () => void;
    const waiting = new Promise<void>((done) => { finish = done; });
    let started = false;
    await page.route("**/api/proxy/**", async route => {
      if (route.request().method() === "POST" && bffApiPath(route.request().url()) === "/v1/admin/public-api-keys") {
        started = true;
        await waiting;
      }
      await route.fallback();
    });
    await page.goto("/admin/settings");
    await page.getByRole("button", { name: "랜덤 생성" }).click();
    await expect.poll(() => started).toBe(true);
    await page.evaluate(() => window.dispatchEvent(new StorageEvent("storage", { key: "ktm:admin-logout" })));
    await page.getByRole("button", { name: "세션 다시 확인" }).click();
    await expect(page.getByRole("button", { name: "랜덤 생성" })).toBeEnabled();
    const late = page.waitForResponse(r => r.request().method() === "POST" && bffApiPath(r.url()) === "/v1/admin/public-api-keys");
    finish();
    await late;
    await expect(page.locator('[data-slot="public-api-key-value"]')).toHaveCount(0);
  });

  test("창 복귀 시 인증 결과를 기다리는 동안 이전 키와 조작을 즉시 숨긴다", async ({ page }) => {
    await installInertOpsLiveWebSocket(page, { mockCapabilities: true });
    await mockSettings(page, { keys: [KEY], authEventCalls: 0 });
    await page.goto("/admin/settings");
    const issue = page.getByRole("button", { name: "랜덤 생성" });
    await issue.click();
    const value = page.locator('[data-slot="public-api-key-value"]');
    await expect(value).toHaveText("K".repeat(32));
    let reject!: () => void;
    const delayed = new Promise<void>((done) => { reject = done; });
    await page.route("**/api/auth/session", async route => {
      await delayed;
      await route.fulfill({ status: 401 });
    }, { times: 1 });
    await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    await expect(value).toHaveCount(0);
    await expect(issue).toHaveCount(0);
    reject();
    await page.getByRole("button", { name: "세션 다시 확인" }).click();
    await expect(issue).toBeEnabled();
    await expect(value).toHaveCount(0);
  });

  for (const scenario of [
    { name: "최상위 null인", data: null },
    { name: "roles가 없는", data: { actor: "e2e-admin" } },
    { name: "roles가 배열이 아닌", data: { actor: "e2e-admin", roles: "admin" } },
  ]) {
    test(`${scenario.name} /v1/admin/me는 던지지 않고 권한 확인 불가·다시 시도 안내로 최소 권한이다`, async ({ page }) => {
      await installInertOpsLiveWebSocket(page, { mockCapabilities: true, identityRoles: null });
      const state = { keys: [KEY], authEventCalls: 0 };
      await mockSettings(page, state);
      let identityCalls = 0;
      // mockSettings 뒤에 건 route가 먼저 받는다.
      await page.route("**/api/proxy/v1/admin/me", async (route) => {
        identityCalls += 1;
        await json(route, scenario.data === null ? null : { data: scenario.data, meta: { duration_ms: 1, request_id: "e2e-me" } });
      });
      await page.goto("/admin/settings");

      await expect(page.getByRole("heading", { level: 2, name: "공개 API 키" })).toBeVisible();
      await expect(page.getByTestId("map-admin-identity")).toContainText("권한 확인 불가");
      const notice = page.getByTestId("map-admin-roles-notice");
      await expect(notice).toBeVisible();
      await expect(notice).toHaveAttribute("role", "alert");
      await expect(page.getByRole("button", { name: "랜덤 생성" })).toBeDisabled();
      await expect(page.locator('[data-slot="public-api-key-revoke"]')).toHaveCount(0);
      expect(state.authEventCalls).toBe(0);

      const before = identityCalls;
      await notice.getByRole("button", { name: "다시 시도" }).click();
      await expect.poll(() => identityCalls).toBeGreaterThan(before);
      await expect(notice).toBeVisible();
    });
  }
});
