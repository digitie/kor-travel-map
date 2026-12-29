import { randomBytes } from "node:crypto";

import { expect, type Page, test } from "@playwright/test";

import type { components } from "../src/api/types";
import { CAPABILITIES, fullMenuAccess } from "./menu-access";
import { installInertOpsLiveWebSocket } from "./ws-isolation";

/**
 * 관리자 계정 — 로그인과 계정 API는 실제 화면 서버와 비밀번호 저장소를 쓰고, 자료 API만 가로챈다.
 * 저장소는 `run-mocked-checkpoint.mjs`가 컨테이너 안에 만든다.
 */

type PoiCacheTargetListResponse = components["schemas"]["PoiCacheTargetListResponse"];

const NOW = "2026-12-24T00:00:00.000Z";
const TARGETS: PoiCacheTargetListResponse = {
  data: {
    items: [{
      coord: { lon: 126.978, lat: 37.5665 }, coord_key: "126.978000:37.566500", coord_precision_digits: 6,
      created_at: NOW, deleted_at: null, entity_tag: '"44444444-4444-4444-8444-444444444444:1"',
      external_system: "external-app", last_failed_at: null, last_refreshed_at: null, last_requested_at: null,
      last_seen_at: NOW, metadata: {}, name: "Mock target",
      nearby_url: "/features/nearby/by-target?external_system=external-app&target_key=mock-target-1",
      next_eligible_refresh_at: null, provider_overrides: {}, radius_km: 5, refresh_policy: "provider_default",
      scope_mode: "center_radius", status_url: "/v1/admin/poi-cache-targets/external-app/mock-target-1",
      target_id: "44444444-4444-4444-8444-444444444444", target_key: "mock-target-1", update_enabled: true, updated_at: NOW,
    }],
  },
  meta: { duration_ms: 1, page: { page_size: 100, next_cursor: null, total: null }, request_id: "e2e-accounts" },
};

async function mock(page: Page, identityRoles: string[]) {
  await installInertOpsLiveWebSocket(page, { mockCapabilities: true, identityRoles });
  await page.route("**/api/proxy/**", (route) => route.fulfill({ status: 503, json: { detail: "unmocked" } }));
  await page.route(CAPABILITIES, fullMenuAccess);
  await page.route("**/api/proxy/v1/admin/poi-cache-targets**", (route) => route.fulfill({ json: TARGETS }));
}

for (const [width, height] of [[1440, 1000], [390, 844]] as const) {
  test(`계정을 더하고 임시 비밀번호로 로그인해 새 비밀번호를 정한다 (${width}px)`, async ({ page, browser }, testInfo) => {
    const password = process.env.E2E_ADMIN_PASSWORD!;
    // 중지한 아이디도 다시 쓸 수 없다. 같은 로컬 저장소에서 반복 실행해도 충돌하지 않게 한다.
    const username = `reviewer-${width}-${randomBytes(5).toString("hex")}`;
    const shoot = (target: Page, name: string) =>
      target.screenshot({ animations: "disabled", path: testInfo.outputPath(`accounts-${width}-${name}.png`) });
    const fits = (target: Page) => target.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
    await page.setViewportSize({ width, height });
    await mock(page, ["admin", "operator"]);
    await page.goto("/admin/settings/credentials");
    const accounts = page.locator("[data-slot=admin-accounts]");
    const list = accounts.getByRole("list", { name: "관리자 계정 목록" });
    await expect(list).toContainText(process.env.E2E_ADMIN_USERNAME ?? "admin");
    await shoot(page, "1-list");

    await accounts.getByRole("button", { name: "계정 추가" }).click();
    const create = page.getByRole("dialog", { name: "계정 추가" });
    await create.getByLabel("아이디").fill(username);
    await expect(create.getByRole("checkbox", { name: "운영자" })).toBeChecked();
    await expect(create).toContainText("조회, 수집, 검수, 작업 실행");
    await shoot(page, "2-create");
    await create.getByLabel("내 비밀번호").fill(password);
    await create.getByRole("button", { name: "계정 추가" }).click();
    const issued = page.getByRole("dialog", { name: `${username}의 임시 비밀번호` });
    const temporary = await issued.getByLabel("임시 비밀번호", { exact: true }).inputValue();
    // 다른 창에 다녀와도 한 번만 보이는 임시 비밀번호가 남아 있어야 한다.
    await page.evaluate(() => {
      window.dispatchEvent(new Event("focus"));
      window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
    });
    await expect(page.getByRole("heading", { level: 2, name: "외부에 발급한 키", includeHidden: true })).toBeAttached();
    await expect(issued.getByLabel("임시 비밀번호", { exact: true })).toHaveValue(temporary);
    await issued.getByRole("button", { name: "전달했습니다" }).click();
    await expect(list.getByRole("listitem").filter({ hasText: username })).toContainText("비밀번호 변경 대기");
    await shoot(page, "3-added");
    expect(await fits(page)).toBe(true);

    const other = await browser.newContext({
      viewport: { width, height }, baseURL: new URL(page.url()).origin, storageState: { cookies: [], origins: [] },
    });
    try {
      const second = await other.newPage();
      await mock(second, ["operator"]);
      const next = randomBytes(12).toString("hex");
      await second.goto("/login?next=/admin/poi-cache-targets");
      await second.locator("[data-slot=login-username]").fill(username);
      await second.locator("[data-slot=login-password]").fill(temporary);
      await second.getByRole("button", { name: "로그인", exact: true }).click();
      await expect(second.getByRole("heading", { name: "새 비밀번호를 정하세요" })).toBeVisible();
      await shoot(second, "4-first-password");
      await second.goto("/admin/poi-cache-targets");
      await expect(second).toHaveURL(/\/password$/);
      await second.getByLabel("임시 비밀번호", { exact: true }).fill(temporary);
      await second.getByLabel("새 비밀번호", { exact: true }).fill(next);
      await second.getByLabel("새 비밀번호 확인", { exact: true }).fill(next);
      await second.locator("[data-slot=admin-first-password] button[type=submit]").click();
      await expect(second).toHaveURL(/\/$/);

      await second.goto("/admin/settings/credentials");
      await expect(second.getByRole("heading", { name: "내 비밀번호" })).toBeVisible();
      await expect(second.locator("[data-slot=admin-accounts]")).toHaveCount(0);
      await shoot(second, "5-operator");
      expect(await fits(second)).toBe(true);
      // 같은 화면에서 삭제 단추는 관리자에게만 보인다.
      await second.goto("/admin/poi-cache-targets");
      await expect(second.getByText("mock-target-1").first()).toBeVisible();
      await expect(second.getByRole("button", { name: "삭제", exact: true })).toHaveCount(0);

      await accounts.getByRole("button", { name: `${username} 관리` }).click();
      await page.getByRole("dialog", { name: username }).getByRole("button", { name: "사용 중지" }).click();
      const confirm = page.getByRole("dialog", { name: `${username} 계정을 사용 중지할까요?` });
      await shoot(page, "6-disable");
      await confirm.getByLabel("내 비밀번호").fill(password);
      await confirm.getByRole("button", { name: "사용 중지" }).click();
      await expect(confirm).toHaveCount(0);
      await second.goto("/admin/poi-cache-targets");
      await expect(second).toHaveURL(/\/login/);

      await page.goto("/admin/poi-cache-targets");
      await expect(page.getByRole("button", { name: "삭제", exact: true }).first()).toBeVisible();
    } finally {
      await other.close();
    }
  });
}
