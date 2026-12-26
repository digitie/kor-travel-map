import { expect, test, type Page, type Response } from "@playwright/test";

const TIMEOUT = 30_000;

function apiPath(response: Response): string {
  const pathname = new URL(response.url()).pathname;
  const path = pathname.startsWith("/api/proxy/")
    ? pathname.slice("/api/proxy".length)
    : pathname;
  return decodeURIComponent(path);
}

function waitForGet(page: Page, path: string): Promise<Response> {
  return page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && apiPath(response) === path,
    { timeout: TIMEOUT },
  );
}

async function expectPanel(page: Page, emptyText: string) {
  await expect(
    page.getByRole("columnheader", { name: "시각" }).or(
      page.getByText(emptyText),
    ).first(),
  ).toBeVisible({ timeout: TIMEOUT });
}

test.describe("로그·요청 타임라인 live canonical surface", () => {
  test("system/API 목록을 실제 REST 응답으로 렌더한다", async ({ page }) => {
    const consoleResponse = waitForGet(page, "/v1/ops/logs");
    const apiResponse = waitForGet(page, "/v1/ops/calls/inbound");

    await page.goto("/ops/logs");

    expect((await consoleResponse).ok()).toBeTruthy();
    await expect(
      page.getByRole("heading", { level: 1, name: "로그·요청 타임라인" }),
    ).toBeVisible({ timeout: TIMEOUT });
    await expect(page.getByLabel("로그 검색", { exact: true })).toBeVisible();
    await expect(page.getByRole("region", { name: "로그 목록" })).toHaveAttribute("aria-busy", "false");
    const systemResponse = page.waitForResponse((response) =>
      response.request().method() === "GET" &&
      apiPath(response) === "/v1/ops/logs" &&
      new URL(response.url()).searchParams.get("source") === "system",
    );
    await page.getByRole("tab", { name: "실시간 로그" }).click();
    expect((await systemResponse).ok()).toBeTruthy();
    await expect(page.getByRole("tab", { name: "시스템", exact: true })).toBeVisible();
    await expect(page.getByRole("tab", { name: "API 호출", exact: true })).toBeVisible();
    await expect(page.getByRole("tab", { name: "Job events" })).toHaveCount(0);
    await expectPanel(page, "조건에 맞는 로그가 없습니다.");

    await page.getByRole("tab", { name: "API 호출", exact: true }).click();
    expect((await apiResponse).ok()).toBeTruthy();
    await expectPanel(page, "기록된 인바운드 요청이 없습니다.");
  });

  test("필터와 페이지 크기를 GET-only 상태로 조작한다", async ({ page }) => {
    const initialInbound = waitForGet(page, "/v1/ops/calls/inbound");
    await page.goto("/ops/logs?tab=api");
    expect((await initialInbound).ok()).toBeTruthy();
    const inbound = page.getByRole("table", { name: "인바운드 요청" });
    await expect(inbound).toBeVisible({ timeout: TIMEOUT });
    await expect(inbound).not.toHaveAttribute("aria-busy", "true");
    await expect(
      page.getByRole("heading", { level: 1, name: "API 호출" }),
    ).toBeVisible({ timeout: TIMEOUT });
    await expect(page.getByRole("tab", { name: "API 호출", exact: true })).toHaveAttribute(
      "aria-selected",
      "true",
    );

    const resized = page.waitForResponse(
      (response) =>
        response.request().method() === "GET" &&
        apiPath(response) === "/v1/ops/calls/inbound" &&
        new URL(response.url()).searchParams.get("page_size") === "20",
      { timeout: TIMEOUT },
    );
    await page.getByLabel("쪽 크기").selectOption("20");
    const response = await resized;
    expect(response.ok()).toBeTruthy();
    await expect(page.getByLabel("쪽 크기")).toHaveValue("20");
    await page.getByRole("textbox", { name: "방식", exact: true }).fill("GET");
    await expect(page.getByRole("textbox", { name: "방식", exact: true })).toHaveValue("GET");

    await page.getByRole("tab", { name: "실시간 로그", exact: true }).click();
    await page.getByLabel("최소 수준").selectOption("ERROR");
    await expect(page.getByLabel("최소 수준")).toHaveValue("ERROR");
    await expectPanel(page, "조건에 맞는 로그가 없습니다.");
  });
});
