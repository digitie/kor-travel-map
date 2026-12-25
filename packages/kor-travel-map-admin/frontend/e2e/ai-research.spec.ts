import { test, expect, type Page } from "@playwright/test";
import type { Place } from "../src/api/place-research";
import { closeMainMenu, fullMenuAccess, openMainMenu } from "./menu-access";

async function mockResearch(page: Page) {
  const now = "2026-12-17T02:00:00Z";
  const place: Place = {
    feature_id: "84b3c218-a31a-4fb2-bc9c-9036236bfb6f",
    revision: 6,
    status: "completed",
    name: "솔숲 한옥",
    category: "숙박",
    photos: [
      {
        photo_id: "f117b57f-bec4-47a5-a10d-82b94e32020e",
        content_type: "image/png",
        source_url: "https://example.org/photo",
        caption: "솔숲 한옥 마당 · 테스트 사진",
      },
    ],
    requested_at: now,
    updated_at: now,
    completed_at: now,
    error_code: null,
    result: {
      opening_hours: {
        partial: true,
        timezone: "Asia/Seoul",
        periods: [
          { open: { day: 5, time: "2000" }, close: { day: 6, time: "0200" } },
        ],
      },
      description: "마당을 따라 한옥 세 채가 자리한 숙소입니다.",
      review_summary: "조용한 마당과 산책로에 대한 호평이 많습니다.",
      closed: false,
      prices: [{ name: "온돌방", price: "120,000원" }],
    },
  };
  let items = [place];
  const actions: string[] = [];
  const root = "/api/proxy/v1/admin/ai-research";
  const detail = root + "/" + place.feature_id;
  const photo = detail + "/photos/" + place.photos[0].photo_id;
  await page.route("**/api/proxy/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    // 셸 rail 하단 AdminIdentity는 모든 화면에서 현재 세션(`GET /v1/admin/me`)을 읽는다.
    // capabilities 모양으로 답하면 roles가 없어 셸 렌더가 깨진다.
    if (req.method() === "GET" && path === "/api/proxy/v1/admin/me")
      return route.fulfill({
        json: {
          data: { actor: "e2e-admin", roles: ["viewer", "operator", "admin"] },
          meta: { duration_ms: 1, request_id: "e2e-admin-me" },
        },
      });
    // 셸 메뉴는 capabilities 응답 뒤 운영 그룹을 다시 짠다. 전체 조회 권한을 주고, 메뉴를 누르는
    // 시험은 그 재배치가 끝난 뒤(권한 링크가 보인 뒤) 누른다(`openSettledMenu`).
    if (req.method() === "GET" && path === "/api/proxy/v1/ops/capabilities")
      return fullMenuAccess(route);
    if (!path.startsWith(root)) {
      // 그 밖의 셸·이웃 화면 조회는 모양이 틀린 200 대신 명시적 503으로 닫는다(모양이 틀린 200은
      // `/me`처럼 셸 렌더를 깨뜨린다). 조사 API 밖 쓰기는 이 시험에서 일어나면 안 된다.
      if (req.method() !== "GET")
        throw new Error(`AI 장소 조사 spec에서 예상하지 않은 BFF 요청: ${req.method()} ${path}`);
      return route.fulfill({
        status: 503,
        contentType: "application/problem+json",
        body: JSON.stringify({
          type: "https://kor-travel-map/errors/service-unavailable",
          title: "mocked backend unavailable",
          status: 503,
          detail: "mocked backend unavailable",
          code: "SERVICE_UNAVAILABLE",
          request_id: "e2e-ai-research-backend-unavailable",
        }),
      });
    }
    if (req.method() === "GET" && path === photo)
      return route.fulfill({
        contentType: "image/png",
        body: Buffer.from(
          "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
          "base64",
        ),
      });
    if (req.method() === "GET" && path === root)
      return route.fulfill({ json: { data: { items, total: items.length } } });
    expect(req.headers()["if-match"]).toBe('"' + place.revision + '"');
    expect(place.status).toBe("completed");
    actions.push(req.method() + " " + path);
    if (req.method() === "DELETE" && path === detail) {
      items = [];
      return route.fulfill({
        json: { data: { feature_id: place.feature_id, deleted: true } },
      });
    }
    if (req.method() === "PATCH" && path === detail)
      place.result = { ...place.result, ...req.postDataJSON().result };
    else if (req.method() === "POST" && path === detail + "/refresh")
      place.status = "queued";
    else if (req.method() === "DELETE" && path === photo) place.photos = [];
    else throw new Error("예상하지 않은 조사 요청");
    place.revision++;
    return route.fulfill({
      status: req.method() === "POST" ? 202 : 200,
      json: { data: place },
    });
  });
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  const confirm = (name: string) =>
    page
      .getByRole("alertdialog")
      .getByRole("button", { name, exact: true })
      .click();
  return { place, actions, button, confirm, detail, photo };
}

test("요청한 장소의 결과를 수정하고 재조사와 삭제를 확인한다", async ({
  page,
}, info) => {
  const { place, actions, button, confirm, detail, photo } = await mockResearch(page);
  await page.goto("/admin/ai-research");
  const description = page.getByLabel("장소 설명");
  const remove = button("사진 삭제");
  const refresh = button("다시 조사");
  const save = button("수정 저장");
  const deleteResult = button("조사 결과 삭제");
  await expect(description).toHaveValue(place.result.description!);
  const friday = page.getByRole("button", {
    name: /금요일 20:00 – 다음 날 02:00/,
  });
  await expect(friday).toBeVisible();
  await expect(remove).toBeEnabled();
  await page.screenshot({ path: info.outputPath("research.png") });

  await description.fill("저장하지 않은 설명");
  await expect(remove).toBeDisabled();
  await expect(refresh).toBeDisabled();
  await expect(deleteResult).toBeDisabled();
  await button("새로고침").click();
  await confirm("취소");
  await expect(description).toHaveValue("저장하지 않은 설명");
  await button("수정 취소").click();
  await confirm("수정 내용 버리기");
  await expect(description).toHaveValue(place.result.description!);
  await expect(remove).toBeEnabled();
  expect(actions).toEqual([]);

  await friday.click();
  const hours = page.getByLabel("금요일 1구간 시작");
  await hours.fill("");
  await expect(remove).toBeDisabled();
  await button("검색").click();
  await confirm("취소");
  await expect(hours).toHaveValue("");
  await button("수정 취소").click();
  await confirm("수정 내용 버리기");
  await expect(friday).toBeVisible();
  await friday.click();
  await hours.fill("19:30");
  await expect(
    page.getByRole("button", { name: /금요일 19:30 – 다음 날 02:00/ }),
  ).toBeVisible();
  await page
    .locator('[data-slot="opening-hours-editor"]')
    .screenshot({ path: info.outputPath("hours.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  await page
    .locator('[data-slot="opening-hours-editor"]')
    .screenshot({ path: info.outputPath("hours-mobile.png") });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await page.setViewportSize({ width: 1360, height: 900 });

  await description.fill("직접 수정한 설명");
  await save.click();
  await expect.poll(() => place.result.description).toBe("직접 수정한 설명");
  await expect(refresh).toBeEnabled();
  expect(place.result.opening_hours?.periods?.[0]?.open.time).toBe("1930");
  await refresh.click();
  await confirm("다시 조사");
  await expect(
    page.getByRole("button", { name: /솔숲 한옥.*대기/ }),
  ).toBeVisible();
  for (const control of [remove, refresh, save, deleteResult])
    await expect(control).toBeDisabled();

  place.status = "running";
  place.revision++;
  await button("새로고침").click();
  await expect(
    page.getByRole("button", { name: /솔숲 한옥.*조사 중/ }),
  ).toBeVisible();
  await expect(remove).toBeDisabled();
  await expect(description).toHaveValue("직접 수정한 설명");

  place.status = "completed";
  place.revision++;
  place.result.description = "재조사한 설명";
  await button("새로고침").click();
  await expect(description).toHaveValue("재조사한 설명");
  await remove.click();
  await confirm("사진 삭제");
  await expect(remove).toHaveCount(0);
  await expect(description).toHaveValue("재조사한 설명");
  await deleteResult.click();
  await confirm("결과 삭제");
  await expect(
    page.getByText("조건에 맞는 조사 요청이 없습니다."),
  ).toBeVisible();
  expect(actions).toEqual([
    "PATCH " + detail,
    "POST " + detail + "/refresh",
    "DELETE " + photo,
    "DELETE " + detail,
  ]);
});

test("메뉴·로고·로그아웃과 브라우저 새로고침을 취소하면 미저장 초안을 유지한다", async ({
  page,
}) => {
  const { button, confirm, actions } = await mockResearch(page);
  await page.goto("/admin/ai-research");
  const description = page.getByLabel("장소 설명");
  await description.fill("떠나기 전 초안");
  const home = page.getByRole("link", { name: "홈", exact: true });
  for (const trigger of [
    home,
    page.getByRole("link", { name: "kor-travel-map", exact: true }),
    button("로그아웃"),
  ]) {
    await openMainMenu(page);
    await trigger.click();
    await confirm("취소");
    await expect(description).toHaveValue("떠나기 전 초안");
  }
  await closeMainMenu(page);

  const warning = page.waitForEvent("dialog");
  // 취소한 탐색은 load 이벤트가 없으므로 브라우저에서 직접 새로고침한다.
  await page.evaluate(() => { window.setTimeout(() => location.reload(), 0); });
  const dialog = await warning;
  expect(dialog.type()).toBe("beforeunload");
  await dialog.dismiss();
  await expect(description).toHaveValue("떠나기 전 초안");
  expect(actions).toEqual([]);

  await button("수정 저장").click();
  await expect(button("다시 조사")).toBeEnabled();
  await openMainMenu(page);
  await home.click();
  await expect(page).toHaveURL(/\/$/);
  expect(actions).toHaveLength(1);
});

test("모바일 메뉴 이동은 미완성 영업시간도 보호하고 폐기 확인 뒤에만 이동한다", async ({
  page,
}) => {
  const { button, confirm, actions } = await mockResearch(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/admin/ai-research");
  await page.getByRole("button", { name: /금요일 20:00/ }).click();
  const hours = page.getByLabel("금요일 1구간 시작");
  await hours.fill("");
  const menu = button("메뉴 열기");
  const home = page.getByRole("link", { name: "홈", exact: true });
  await menu.click();
  await home.click();
  await confirm("취소");
  if (await home.isVisible()) await page.keyboard.press("Escape");
  await expect(hours).toHaveValue("");
  await expect(button("수정 저장")).toBeDisabled();
  await menu.click();
  await home.click();
  await confirm("수정 내용 버리기");
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  expect(actions).toEqual([]);
});

/**
 * rail 메뉴는 hydration(Suspense fallback 교체)과 capabilities 응답 뒤 운영 그룹 재배치로 링크 노드가
 * 바뀐다. 부하가 큰 전체 실행에서 그 사이에 누른 클릭은 이동 없이 사라졌다. 권한으로만 열리는 링크가
 * 보이면 두 교체가 모두 끝난 것이다.
 */
async function openSettledMenu(page: Page) {
  const menu = await openMainMenu(page);
  await expect(menu.getByRole("link", { name: "데이터셋 신선도", exact: true })).toBeVisible();
  return menu;
}

async function openResearchFromIssues(page: Page) {
  // 첫 확인창이 떠 있는 동안 두 번 뒤로 가도 같은 문서 안에서 이동할 수 있게 한다.
  await page.goto("/");
  await (await openSettledMenu(page)).getByRole("link", { name: "이슈", exact: true }).click();
  await expect(page).toHaveURL(/\/admin\/issues$/);
  await (await openMainMenu(page)).getByRole("link", { name: "AI 장소 조사", exact: true }).click();
  const description = page.getByLabel("장소 설명");
  await description.fill("뒤로 가기 전 초안");
  return description;
}

/** 막힌 뒤로 가기는 load가 없어 page.goBack()이 끝나지 않는다. 브라우저 뒤로 가기만 보낸다. */
async function browserBack(page: Page) {
  await page.goBack({ waitUntil: "commit", timeout: 1_000 }).catch(() => null);
}

async function cancelTwoBrowserBacks(page: Page, title: string) {
  // 두 호출 사이에 DOM을 조회하거나 입력하면 Chromium의 방문 기록 취소 권한이
  // 다시 생겨 실제 두 번째 뒤로 가기(cancelable=false)를 시험하지 못한다.
  const traversals = await page.evaluateHandle(() => {
    const flags: boolean[] = [];
    const browser = window as Window & { navigation?: EventTarget };
    browser.navigation?.addEventListener("navigate", (event) => {
      if ("navigationType" in event && event.navigationType === "traverse" &&
          "userInitiated" in event && event.userInitiated) {
        flags.push(event.cancelable);
      }
    });
    return flags;
  });
  // 브라우저 기본 확인창이 뜨면 시험이 실패한다. 확인은 화면 안의 창 하나로만 받는다.
  const nativeDialogs: string[] = [];
  page.on("dialog", (dialog) => {
    nativeDialogs.push(dialog.type());
    void dialog.dismiss();
  });
  await browserBack(page);
  await browserBack(page);
  await expect.poll(() => traversals.jsonValue()).toEqual([true, false]);
  const dialog = page.getByRole("alertdialog", { name: title });
  await expect(dialog).toHaveCount(1);
  await expect(dialog.getByRole("button", { name: "취소" })).toBeFocused();
  await dialog.getByRole("button", { name: "취소" }).click();
  await expect(page.getByRole("alertdialog")).toHaveCount(0);
  expect(nativeDialogs).toEqual([]);
  await expect(page).toHaveURL(/\/admin\/ai-research$/);
}

test("연속 뒤로 가기를 취소해도 초안이 남고 승인하면 한 번에 이전 화면으로 이동한다", async ({
  page,
}) => {
  const { actions } = await mockResearch(page);
  const description = await openResearchFromIssues(page);
  const length = await page.evaluate(() => history.length);
  await cancelTwoBrowserBacks(page, "수정한 내용을 버리고 이동할까요?");
  await expect(description).toHaveValue("뒤로 가기 전 초안");
  expect(await page.evaluate(() => history.length)).toBe(length);
  // 두 번째는 취소할 수 없는 뒤로 가기라 되돌아온 뒤 이동한다. 그래도 한 칸만 간다.
  await browserBack(page);
  await browserBack(page);
  await page
    .getByRole("alertdialog", { name: "수정한 내용을 버리고 이동할까요?" })
    .getByRole("button", { name: "수정 내용 버리기" })
    .click();
  await expect(page).toHaveURL(/\/admin\/issues$/);
  expect(actions).toEqual([]);
});

test("저장 응답 대기 중 연속 뒤로 가기를 취소해도 저장 요청은 한 번만 완료된다", async ({
  page,
}) => {
  const { actions, button, detail } = await mockResearch(page);
  const description = await openResearchFromIssues(page);
  let release!: () => void;
  const pending = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**" + detail, async (route) => {
    if (route.request().method() === "PATCH") await pending;
    await route.fallback();
  });
  try {
    const request = page.waitForRequest((req) => req.method() === "PATCH");
    await button("수정 저장").click();
    await request;
    await expect(description).toBeDisabled();
    await cancelTwoBrowserBacks(page, "결과를 확인하지 않고 이동할까요?");
    await expect(description).toHaveValue("뒤로 가기 전 초안");
    await expect(description).toBeDisabled();
  } finally {
    release();
  }
  await expect(page.getByText("변경 사항을 반영했습니다.")).toBeVisible();
  await expect(description).toBeEnabled();
  await expect(description).toHaveValue("뒤로 가기 전 초안");
  expect(actions).toEqual(["PATCH " + detail]);
  await page.goBack();
  await expect(page).toHaveURL(/\/admin\/issues$/);
});

test("저장 응답 대기 중에도 확인하면 결과를 기다리지 않고 이전 화면으로 이동한다", async ({
  page,
}) => {
  const { actions, button, detail } = await mockResearch(page);
  const description = await openResearchFromIssues(page);
  let release!: () => void;
  const pending = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**" + detail, async (route) => {
    if (route.request().method() === "PATCH") await pending;
    await route.fallback();
  });
  try {
    const request = page.waitForRequest((req) => req.method() === "PATCH");
    await button("수정 저장").click();
    await request;
    // 요청은 화면이 진행 중으로 바뀌기 조금 전에 나간다.
    await expect(description).toBeDisabled();
    await browserBack(page);
    await page
      .getByRole("alertdialog", { name: "결과를 확인하지 않고 이동할까요?" })
      .getByRole("button", { name: "확인하지 않고 이동" })
      .click();
    await expect(page).toHaveURL(/\/admin\/issues$/);
  } finally {
    release();
  }
  await expect.poll(() => actions).toEqual(["PATCH " + detail]);
});

test("저장하는 동안 Enter, 클릭, 폼 제출을 되풀이해도 한 번만 보내고 단추의 초점을 지킨다", async ({
  page,
}) => {
  const { actions, button, detail } = await mockResearch(page);
  await openResearchFromIssues(page);
  let release!: () => void;
  const pending = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**" + detail, async (route) => {
    if (route.request().method() === "PATCH") await pending;
    await route.fallback();
  });
  const save = button("수정 저장");
  try {
    const request = page.waitForRequest((req) => req.method() === "PATCH");
    await save.focus();
    // 화면이 다시 그려지기 전에 잇달아 온 제출도 한 번만 보낸다.
    await save.evaluate((element: HTMLButtonElement) => {
      element.form?.requestSubmit();
      element.form?.requestSubmit();
    });
    await request;
    await expect(save).toHaveAttribute("aria-busy", "true");
    await expect(save).toBeFocused();
    await page.keyboard.press("Enter");
    await page.keyboard.press("Space");
    await save.click({ force: true });
    await save.evaluate((element: HTMLButtonElement) =>
      element.form?.requestSubmit(),
    );
    // 다른 단추는 진행 표시 없이 막는다.
    await expect(button("다시 조사")).toBeDisabled();
    await expect(button("다시 조사")).not.toHaveAttribute("aria-busy", "true");
  } finally {
    release();
  }
  await expect(page.getByText("변경 사항을 반영했습니다.")).toBeVisible();
  await expect(save).toBeEnabled();
  expect(actions).toEqual(["PATCH " + detail]);
});
