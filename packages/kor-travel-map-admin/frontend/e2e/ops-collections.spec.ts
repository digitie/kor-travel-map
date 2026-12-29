import { expect, type Page, test } from "@playwright/test";

import { type OpsMockState, installOpsMock, ok, outcome, problem } from "./ops-common-mock";

/**
 * `/ops/collections`(수집 일정) — 공용 `OpsCollectionsScreen` 위의 Map 배선을 route-mocked로 잠근다.
 *
 * 보는 것은 경로·메뉴·권한·저장 요청의 모양과, 켜고 끄는 동작이 이 화면에 없다는 것이다. 겹침 계산과
 * 편집 창의 세부 동작은 common UI 시험이 정본이다.
 */

const URL_ = "/ops/collections";
const SCHEDULE = "feature_event_kma_schedule";
const LOCKED = "feature_place_locked_schedule";
const at = (time: string) => `2026-12-22T${time}:00+09:00`;
const view = (cron: string, text: string) => ({ cron, text, notes: [] });
const NOW_CRON = "10 */4 * * *";

function collection(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    schedule: SCHEDULE, label: "기상특보", kind: "event", kind_label: "행사·특보", provides: "발효 중인 특보",
    applied: true, problem: null, revision: 3,
    current: view(NOW_CRON, "0시부터 4시간마다, 10분"), default: view(NOW_CRON, "0시부터 4시간마다, 10분"),
    recommended: { ...view(NOW_CRON, "0시부터 4시간마다, 10분"), reason: "겹치지 않습니다.", decided_by_owner: false },
    matches_recommended: true, enabled: true, seasonal: false, cadence: null,
    next_run_at: at("12:10"), next_run_may_skip: false, crowded_runs: 2, recent_together: 2, targets: null,
    crowd: { at: ["12:10"], together: 3, others: ["꺼 둔 수집"] }, often: { text: "거의 매일", runs: 40, needed: 10 },
    last_run: { run_id: "run-1", started_at: at("08:10"), seconds: 90, status: "SUCCESS" }, last_load: null,
    edit: { editable: ["interval", "time"], locked_reason: null, min_interval_seconds: 3600, max_interval_seconds: 86400 },
    allowed_actions: [{ action: "schedule.set_cron", tier: 1, disabled_reason: null, confirm: "reason", required_role: "admin" }],
    ...overrides,
  };
}

const lockedCollection = collection({
  schedule: LOCKED, label: "꺼 둔 수집", enabled: false, next_run_at: null, crowded_runs: 0, crowd: null, often: null,
  edit: { editable: [], locked_reason: "소유자가 정한 주기", min_interval_seconds: null, max_interval_seconds: null },
  allowed_actions: [],
});
const row = {
  app: "Map", own: true, schedule: SCHEDULE, label: "기상특보", seasonal: false, cadence: null,
  typical_seconds: 90, long_seconds: 180, next_run_at: at("12:10"), runs: [{ start: at("08:10"), may_skip: false }],
};
const timeline = {
  start: at("00:00"), end: "2026-12-23T00:00:00+09:00", now: at("11:38"), crowd_limit: 2, recent_max: 2, missing: [], rows: [row], counts: [],
};

function answer(path: string, query: URLSearchParams, preview: Record<string, unknown> = {}) {
  if (path === "") return ok({ items: [collection(), lockedCollection] });
  if (path === "/timeline") return ok(timeline);
  if (path === "/live") return ok({ server: null, db: null, runs: [] });
  if (path === `/${SCHEDULE}`) {
    return ok({
      collection: collection(),
      about: {
        source: "기상청", source_update: "수시", terms: null, apply: { state: "not_required", url: null },
        docs: { state: "url", url: "https://www.example.go.kr/docs" },
        quota: { state: "to_confirm", daily_limit: null, daily_share: null }, to_confirm: [],
      },
      calls_yesterday: null, changes: [], loads: [], usual: [], recommended_crowded_runs: 0,
    });
  }
  if (path === `/${SCHEDULE}/preview`) {
    const side = (cron: string) => ({
      view: view(cron, `미리 ${cron}`), runs_per_day: 6, calls_per_day: null, crowded: ["12:10"], next_run_at: at("12:20"),
      often: { text: cron === NOW_CRON ? "거의 매일" : "사흘에 한 번쯤", runs: 40, needed: 10 },
    });
    return ok({
      revision: 3, daily_share: null, before: side(NOW_CRON), after: side(query.get("cron") ?? ""),
      blockers: [], timeline,
      warnings: [{ code: "DELAYS_OTHERS", message: "3분 넘게 늦게 시작하는 날이 늘어나는 수집: 꺼 둔 수집." }],
      timeline_before: row, ...preview,
    });
  }
  return problem(404, "NOT_FOUND");
}

const install = (page: Page, overrides: Partial<OpsMockState> = {}) =>
  installOpsMock(page, { collections: answer, ...overrides });
const changeButton = (page: Page) =>
  page.getByRole("button", { name: "기상특보 주기 바꾸기" }).filter({ visible: true });

test.describe("/ops/collections — 수집 일정", () => {
  // 1100px은 메뉴가 왼쪽에 있어도 목록이 카드로 보이는 폭이다.
  for (const width of [390, 1100, 1440]) {
    test(`목록과 하루 시간표를 보이고 가로로 넘치지 않는다(${width}px)`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width, height: 900 });
      await install(page);
      await page.goto(URL_);
      await expect(page.getByRole("heading", { level: 1, name: "수집 일정" })).toBeVisible();
      await expect(page.getByRole("heading", { name: "수집 2개" })).toBeVisible();
      await expect(changeButton(page)).toBeVisible();
      await expect(changeButton(page)).toBeInViewport({ ratio: 1 });
      const headers = page.getByRole("columnheader").filter({ visible: true });
      if (width === 1440) await expect(headers.first()).toBeVisible();
      else await expect(headers).toHaveCount(0);
      await expect(page.getByText("소유자가 정한 주기").filter({ visible: true })).toBeVisible();
      await expect(page.getByRole("button", { name: "꺼 둔 수집 주기 바꾸기" })).toHaveCount(0);
      // 켜고 끄기는 스케줄 화면에만 있다.
      await expect(page.getByRole("button", { name: /시작|중지|켜기|끄기|초기화/ })).toHaveCount(0);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      await page.screenshot({ path: testInfo.outputPath(`collections-${width}.png`), fullPage: true });
    });
  }

  for (const width of [390, 1440]) {
    test(`주기 바꾸기 창이 전과 뒤, 경고를 화면 안에 보인다(${width}px)`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width, height: 900 });
      await install(page);
      await page.goto(URL_);
      await expect(page.getByText("거의 매일").filter({ visible: true })).toBeVisible();
      await changeButton(page).click();
      const dialog = page.getByRole("dialog");
      await dialog.getByLabel("시작 분").selectOption("20");
      for (const text of ["거의 매일", "사흘에 한 번쯤", "다른 수집이 늦어집니다"]) {
        const shown = dialog.getByText(text).filter({ visible: true }).first();
        await expect(shown).toBeVisible();
        const box = await shown.boundingBox();
        expect(box && box.x >= 0 && box.x + box.width <= width, text).toBe(true);
      }
      expect(await dialog.evaluate((node) => node.scrollWidth <= node.clientWidth)).toBe(true);
      await page.screenshot({ path: testInfo.outputPath(`collections-edit-${width}.png`) });
    });
  }

  test("주기를 바꾸면 화면에서 본 번호와 주기, 사유를 함께 한 번 보낸다", async ({ page }) => {
    const state = await install(page, {
      runAction: (post) => outcome(post, "accepted", { effect: { applied: true } }),
    });
    await page.goto(URL_);
    await changeButton(page).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("시작 분").selectOption("20");
    await dialog.getByLabel("바꾸는 이유").fill("다른 수집과 겹치지 않게");
    await dialog.getByRole("button", { name: "저장", exact: true }).click();
    await expect(dialog).toHaveCount(0);
    expect(state.posts).toHaveLength(1);
    expect(state.posts[0]?.idempotencyKey).toBeTruthy();
    expect(state.posts[0]?.body).toMatchObject({
      action: "schedule.set_cron",
      target: { kind: "schedule", id: SCHEDULE },
      reason: "다른 수집과 겹치지 않게",
      params: { cron: "20 */4 * * *", expected_revision: 3, expected_cron: NOW_CRON },
    });
  });

  test("바꿀 권한이 없으면 보기만 한다", async ({ page }) => {
    const state = await install(page, { actions: [] });
    await page.goto(URL_);
    await expect(page.getByRole("heading", { name: "수집 2개" })).toBeVisible();
    await expect(page.getByRole("button", { name: /주기 바꾸기$/ })).toHaveCount(0);
    expect(state.posts).toEqual([]);
  });

  test("목록에서 설명과 부하 화면으로 간다", async ({ page }) => {
    await install(page);
    await page.goto(URL_);
    await page.getByRole("link", { name: "기상특보" }).filter({ visible: true }).click();
    await expect(page).toHaveURL(new RegExp(`${URL_}/${SCHEDULE}$`));
    await expect(page.getByRole("link", { name: /기관의 설명 페이지/ })).toHaveAttribute(
      "href", "https://www.example.go.kr/docs",
    );
    await page.goto(`${URL_}/load`);
    await expect(
      page.getByRole("navigation", { name: "수집 화면" }).getByRole("link", { name: "부하" }),
    ).toHaveAttribute("aria-current", "page");
  });

  test("목록을 읽지 못하면 알리고 다시 읽을 수 있다", async ({ page }) => {
    let failing = true;
    await install(page, {
      collections: (path, query) => (failing && path === "" ? problem(503, "OPS_UNAVAILABLE") : answer(path, query)),
    });
    await page.goto(URL_);
    await expect(page.getByText("수집 목록을 읽지 못했습니다.")).toBeVisible({ timeout: 15_000 });
    failing = false;
    await page.getByRole("button", { name: /다시/ }).first().click();
    await expect(page.getByRole("heading", { name: "수집 2개" })).toBeVisible();
  });
});

test.describe("수집 주기 저장 보호", () => {
  async function edit(page: Page, overrides: Partial<OpsMockState> = {}) {
    const state = await install(page, overrides);
    await page.goto(URL_);
    await changeButton(page).click();
    const dialog = page.getByRole("dialog");
    const minute = dialog.getByLabel("시작 분");
    const reason = dialog.getByLabel("바꾸는 이유");
    const save = dialog.getByRole("button", { name: "저장", exact: true });
    await minute.selectOption("20");
    return { dialog, minute, reason, save, state };
  }

  test("사유 없는 변경과 원래 주기로 되돌린 변경은 저장할 수 없다", async ({ page }) => {
    const { dialog, minute, reason, save, state } = await edit(page);
    await expect(dialog.getByText("다른 수집이 늦어집니다")).toBeVisible();
    await reason.fill("   ");
    await expect(save).toBeDisabled();
    await reason.fill("중복 수집 방지");
    await expect(save).toBeEnabled();
    await minute.selectOption("10");
    await expect(save).toBeDisabled();
    await dialog.getByRole("button", { name: "취소" }).click();
    await expect(dialog).toHaveCount(0);
    expect(state.posts).toHaveLength(0);
  });

  test("일일 한도 초과 미리보기는 저장을 막고 주기를 고치면 차단을 해제한다", async ({ page }) => {
    const { dialog, minute, reason, save, state } = await edit(page, {
      collections: (path, query) => answer(path, query, {
        blockers: query.get("cron")?.startsWith("20 ")
          ? [{ code: "DAILY_BUDGET_EXCEEDED", message: "하루 허용 요청을 초과합니다." }]
          : [],
      }),
    });
    await reason.fill("호출 한도에 맞춰 조정");
    const blocker = dialog.getByText("하루 허용 요청을 초과합니다.");
    await expect(blocker).toBeVisible();
    await expect(save).toBeDisabled();
    await minute.selectOption("30");
    await expect(save).toBeEnabled();
    await expect(blocker).toHaveCount(0);
    expect(state.posts).toHaveLength(0);
  });

  test("결과 미상은 편집을 잠그고 같은 명령의 접수를 조회해 중복 저장을 막는다", async ({ page }) => {
    const checked: string[] = [];
    const { dialog, minute, reason, save, state } = await edit(page, {
      runAction: (post) => outcome(post, "unknown"),
      checkAction: (id) => {
        checked.push(id);
        return ok({
          action_id: id, action: "schedule.set_cron", result: "accepted", reason_code: null,
          target: { kind: "schedule", id: SCHEDULE }, effect: { applied: true },
        });
      },
    });
    await reason.fill("수집 시각 조정");
    await save.click();
    await expect(dialog.getByText(/저장됐는지 확인하지 못했습니다/)).toBeVisible();
    await expect(minute).toBeDisabled();
    await expect(reason).toBeDisabled();
    await dialog.getByRole("button", { name: "다시 확인", exact: true }).click();
    await expect(dialog).toHaveCount(0);
    expect(state.posts).toHaveLength(1);
    expect(checked).toEqual([state.posts[0]?.idempotencyKey]);
  });

  test("판 번호 충돌 후에는 사유를 유지하고 새 번호와 새 멱등 키로만 다시 저장한다", async ({ page }) => {
    let revision = 3;
    const { dialog, reason, save, state } = await edit(page, {
      collections: (path, query) => answer(path, query, { revision }),
      runAction: (post) => {
        if (revision === 4) return outcome(post, "accepted");
        revision = 4;
        return outcome(post, "rejected", { reason_code: "REVISION_CONFLICT" });
      },
    });
    await reason.fill("주기 조정 후 재확인");
    await save.click();
    await expect(dialog.getByText(/그 사이 다른 변경이 저장됐습니다/)).toBeVisible();
    await expect(reason).toHaveValue("주기 조정 후 재확인");
    await expect(save).toBeEnabled();
    expect(state.posts).toHaveLength(1);
    await save.click();
    await expect(dialog).toHaveCount(0);
    expect(state.posts).toHaveLength(2);
    for (const [index, post] of state.posts.entries()) {
      expect(post.idempotencyKey).toMatch(/\S/);
      expect(post.body).toMatchObject({
        action: "schedule.set_cron",
        target: { kind: "schedule", id: SCHEDULE },
        reason: "주기 조정 후 재확인",
        params: { cron: "20 */4 * * *", expected_cron: NOW_CRON, expected_revision: index === 0 ? 3 : 4 },
      });
    }
    expect(state.posts[1]?.idempotencyKey).not.toBe(state.posts[0]?.idempotencyKey);
  });
});
