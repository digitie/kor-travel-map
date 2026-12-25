import { expect, type Page, type Route } from "@playwright/test";

export const CAPABILITIES = "**/api/proxy/v1/ops/capabilities";

export function menuAccess(capabilities: string[]) {
  return async (route: Route) => {
    expect(route.request().method()).toBe("GET");
    await route.fulfill({
      json: {
        data: { ops_contract: 1, capabilities, topics: [], actions: [] },
        meta: { duration_ms: 1, request_id: "e2e-admin-shell" },
      },
    });
  };
}

export const fullMenuAccess = menuAccess([
  "live", "dagster", "failures", "resources", "overview", "datasets", "calls", "logs",
]);

/** 주요 메뉴를 연다. 좁거나 터치인 화면은 메뉴가 접혀 있어 버튼을 먼저 누르고, 넓은 화면은 그대로 쓴다. */
export async function openMainMenu(page: Page) {
  const rail = page.getByRole("navigation", { name: "주요 메뉴" });
  const button = page.getByRole("button", { name: "메뉴 열기", exact: true });
  await expect(rail.or(button).first()).toBeVisible();
  if (!(await button.isVisible())) return rail;
  const drawer = page.getByRole("dialog", { name: "주요 메뉴" });
  // hydration 전에 누른 클릭은 사라질 수 있다.
  await expect(async () => {
    if (!(await drawer.isVisible())) await button.click();
    await expect(drawer).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 10_000 });
  return drawer.getByRole("navigation", { name: "주요 메뉴" });
}

/** 서랍으로 연 주요 메뉴를 닫는다. 펼쳐진 메뉴(rail)면 할 일이 없다. */
export async function closeMainMenu(page: Page) {
  // 확인 창이 닫히는 동안에는 서랍이 접근성 트리에서 숨어 있어 includeHidden으로 본다.
  const drawer = page.getByRole("dialog", { name: "주요 메뉴", includeHidden: true });
  await expect(async () => {
    if (await drawer.isVisible()) await page.keyboard.press("Escape");
    await expect(drawer).toBeHidden({ timeout: 1_000 });
  }).toPass({ timeout: 10_000 });
}
