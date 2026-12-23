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

type Credential = {
  name: string;
  label: string;
  env_var: string;
  consumer: "api" | "dagster";
  source: "db" | "env" | "none";
  status: { configured: boolean; hint: string | null; error: string | null };
  updated_at: string | null;
  updated_by: string | null;
};

function credential(name: string, label: string, consumer: "api" | "dagster", overrides: Partial<Credential> = {}): Credential {
  return {
    name, label, consumer, env_var: `KOR_TRAVEL_MAP_${name.toUpperCase()}`, source: "none",
    status: { configured: false, hint: null, error: null }, updated_at: null, updated_by: null, ...overrides,
  };
}

const CREDENTIALS = () => [
  credential("data_go_kr_service_key", "공공데이터포털 서비스 키", "dagster"),
  credential("seoul_open_data_api_key", "서울 열린데이터광장 인증키", "dagster"),
  credential("place_research_api_key", "장소 조사용 OpenAI API 키", "api", {
    source: "env", status: { configured: true, hint: "0000", error: null },
  }),
];

type CredentialState = {
  writable: boolean;
  items: Credential[];
  bodies: unknown[];
  fail?: { code: string; detail: string; status: number };
};

/** 키 상태를 서버처럼 바꾼다. 값은 응답에 싣지 않는다. `mockSettings` 뒤에 건다. */
async function mockCredentials(page: Page, state: CredentialState) {
  await page.route("**/api/proxy/v1/admin/settings", async (route) => {
    const request = route.request();
    if (request.method() === "PATCH") {
      const body = request.postDataJSON() as {
        provider_credentials?: Record<string, string>;
        clear_provider_credentials?: string[];
      };
      state.bodies.push(body);
      if (state.fail) {
        await json(route, state.fail, state.fail.status);
        return;
      }
      state.items = state.items.map((item) => {
        const value = body.provider_credentials?.[item.name];
        if (value) {
          return {
            ...item, source: "db", status: { configured: true, hint: value.slice(-4), error: null },
            updated_at: "2026-12-23T01:00:00+00:00", updated_by: "e2e-admin",
          };
        }
        return body.clear_provider_credentials?.includes(item.name)
          ? credential(item.name, item.label, item.consumer)
          : item;
      });
    }
    await json(route, {
      data: { writable: state.writable, provider_credentials: state.items },
      meta: { duration_ms: 1, request_id: "e2e-credentials" },
    });
  });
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
    if (request.method() === "GET" && path === "/v1/admin/settings") {
      await json(route, { data: { writable: true, provider_credentials: CREDENTIALS() }, meta });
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
    await expect(page.getByRole("heading", { level: 2, name: "로그인 기록" })).toBeVisible();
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

  for (const width of [390, 1280]) {
    test(`외부 서비스 키를 저장·교체·삭제하고 값은 화면에 남기지 않는다(${width}px)`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width, height: 900 });
      await installInertOpsLiveWebSocket(page, { mockCapabilities: true });
      await mockSettings(page, { keys: [KEY], authEventCalls: 0 });
      const state: CredentialState = { writable: true, items: CREDENTIALS(), bodies: [] };
      await mockCredentials(page, state);
      await page.goto("/admin/settings/credentials");

      const form = page.locator('[data-slot="secret-settings-form"]');
      const input = form.locator('input[name="data_go_kr_service_key"]');
      const save = form.getByRole("button", { name: "저장", exact: true });
      await expect(form.getByText("수집 서버의 환경 변수 KOR_TRAVEL_MAP_DATA_GO_KR_SERVICE_KEY를 씁니다")).toBeVisible();
      // API가 환경 변수를 볼 수 없는 키는 없는 것처럼 보이지 않게 저장 여부만 알린다.
      await expect(form.getByText("저장 안 함")).toHaveCount(2);
      for (const badge of await form.getByText("미설정").all()) await expect(badge).toBeHidden();
      await expect(input).toHaveAttribute("type", "password");
      for (const value of ["fake-first-value-1111", "fake-second-value-2222"]) {
        await input.fill(value);
        await save.click();
        await expect(form.getByText("저장했습니다.")).toBeVisible();
        await expect(input).toHaveValue("");
        await expect(form.getByText("관리 화면에서 저장한 값").first()).toBeVisible();
        await expect(form.getByText("저장 안 함")).toHaveCount(1);
        await expect(form).toContainText(value.slice(-4));
        expect(state.bodies.at(-1)).toEqual({ provider_credentials: { data_go_kr_service_key: value } });
        expect(await page.content()).not.toContain(value);
      }
      await page.screenshot({ path: testInfo.outputPath(`provider-credentials-${width}.png`), fullPage: true });
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

      await page.getByRole("button", { name: "공공데이터포털 서비스 키 저장한 값 삭제" }).click();
      const dialog = page.getByRole("alertdialog");
      await dialog.getByRole("button", { name: "취소" }).click();
      expect(state.bodies).toHaveLength(2);
      await page.getByRole("button", { name: "공공데이터포털 서비스 키 저장한 값 삭제" }).click();
      await dialog.getByRole("button", { name: "삭제", exact: true }).click();
      const cleared = page.getByText("공공데이터포털 서비스 키의 저장한 값을 삭제했습니다.");
      await expect(cleared).toBeVisible();
      await expect(cleared).toBeFocused();
      expect(state.bodies.at(-1)).toEqual({ clear_provider_credentials: ["data_go_kr_service_key"] });
      await expect(form.getByText("관리 화면에서 저장한 값")).toHaveCount(0);
    });
  }

  test("외부 서비스 키 저장이 실패하면 입력을 남기고 읽을 수 없는 키는 삭제만 할 수 있다", async ({ page }, testInfo) => {
    await installInertOpsLiveWebSocket(page, { mockCapabilities: true });
    await mockSettings(page, { keys: [KEY], authEventCalls: 0 });
    const items = CREDENTIALS();
    items[1] = { ...items[1], source: "db", status: { configured: true, hint: "9999", error: "SECRET_DECRYPT_FAILED" } };
    const reason = "공공데이터포털 서비스 키: 공백 없는 영문·숫자·기호 8~1024자로 입력하세요.";
    const state: CredentialState = {
      writable: true, items, bodies: [],
      fail: { code: "INVALID_PROVIDER_CREDENTIAL", detail: reason, status: 422 },
    };
    await mockCredentials(page, state);
    await page.goto("/admin/settings/credentials");

    const form = page.locator('[data-slot="secret-settings-form"]');
    const input = form.locator('input[name="data_go_kr_service_key"]');
    await input.fill("fake-first-value-1111");
    await form.getByRole("button", { name: "저장", exact: true }).click();
    await expect(form.getByText("저장하지 못했습니다. 다시 시도해 주세요.")).toBeVisible();
    await expect(page.getByRole("alert").filter({ hasText: reason })).toBeVisible();
    await expect(input).toHaveValue("fake-first-value-1111");
    // 서버가 이유를 주지 않은 실패에는 앞의 이유를 남기지 않는다.
    state.fail = { code: "INTERNAL_ERROR", detail: "내부 오류", status: 500 };
    await form.getByRole("button", { name: "저장", exact: true }).click();
    await expect(page.getByText(reason)).toHaveCount(0);
    await expect(page.getByText("내부 오류")).toHaveCount(0);
    state.fail = { code: "INVALID_PROVIDER_CREDENTIAL", detail: reason, status: 422 };
    await form.getByRole("button", { name: "저장", exact: true }).click();
    await expect(page.getByText(reason)).toBeVisible();

    await expect(form.locator('[data-slot="secret-field"][data-state="error"]')).toHaveCount(1);
    await expect(form.locator('input[name="seoul_open_data_api_key"]')).toBeDisabled();
    await page.screenshot({ path: testInfo.outputPath("provider-credentials-error.png"), fullPage: true });
    state.fail = undefined;
    await page.getByRole("button", { name: "서울 열린데이터광장 인증키 저장한 값 삭제" }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: "삭제", exact: true }).click();
    await expect(form.locator('[data-state="error"]')).toHaveCount(0);
    await expect(page.getByText(reason)).toHaveCount(0);
    state.fail = { code: "INVALID_PROVIDER_CREDENTIAL", detail: reason, status: 422 };
    await form.getByRole("button", { name: "저장", exact: true }).click();
    await expect(page.getByText(reason)).toBeVisible();
    await input.fill("fake-first-value-2222");
    await expect(page.getByText(reason)).toHaveCount(0);
    await expect(form.locator('input[name="seoul_open_data_api_key"]')).toBeEnabled();
  });

  test("암호화 key가 없거나 조회자면 외부 서비스 키를 바꿀 수 없다", async ({ page }) => {
    await installInertOpsLiveWebSocket(page, { mockCapabilities: true });
    await mockSettings(page, { keys: [KEY], authEventCalls: 0 });
    await mockCredentials(page, { writable: false, items: CREDENTIALS(), bodies: [] });
    await page.goto("/admin/settings/credentials");
    const form = page.locator('[data-slot="secret-settings-form"]');
    await expect(form).toContainText("암호화 키(KOR_TRAVEL_MAP_CREDENTIAL_ENCRYPTION_KEY)가 없어");
    await expect(form.locator("input")).toHaveCount(0);

    const viewer = await page.context().newPage();
    await installInertOpsLiveWebSocket(viewer, { mockCapabilities: true, identityRoles: ["viewer"] });
    await mockSettings(viewer, { keys: [KEY], authEventCalls: 0 });
    const items = CREDENTIALS();
    items[0] = { ...items[0], source: "db", status: { configured: true, hint: "1111", error: null } };
    await mockCredentials(viewer, { writable: true, items, bodies: [] });
    await viewer.goto("/admin/settings/credentials");
    const readOnly = viewer.locator('[data-slot="secret-settings-form"]');
    await expect(readOnly).toContainText("관리자만 변경할 수 있습니다.");
    await expect(readOnly.locator("input")).toHaveCount(0);
    await expect(viewer.getByRole("button", { name: /저장한 값 삭제/ })).toHaveCount(0);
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
