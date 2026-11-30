import { expect, test, type Page, type Response } from "@playwright/test";

import { expectAdminPageLoaded } from "./_admin-nav";

// LIVE(비-mock) read-only — dedup 검토 큐의 "채점 판정" 필터(alembic 468, 2026-11-30)가 **실 API**에서
// 그 판정의 행만 받아 오고, 화면이 받은 행과 같은 배지를 그리는지 본다. 행 수·이름은 고정하지 않는다:
// 응답의 모든 item이 고른 판정이고, 화면에 다른 판정의 배지가 없다. 결정·병합 버튼은 누르지 않는다
// (GET만).
//
// 판정마다 test 하나다. 그 판정의 pending 행이 **하나도 없으면 경고를 남기고 skip한다** — 빈 목록으로는
// "그 판정만 온다"를 증명할 수 없어서, 통과로 세면 거짓 green이 된다(#1591 리뷰).
//
// seed 준비. 이 spec은 읽기 전용이라 행을 만들지 않는다. 다섯 판정을 모두 돌리려면 대상 DB에 판정마다
// pending 행이 하나 이상 있어야 한다.
//  - 운영 데이터(n150): 배포 뒤 첫 재채점이 지나면 `below_threshold`·`feature_ineligible`·`unjudged`는
//    실제로 있다. `eligible`은 refresh가 다시 내보낸 행이다. `auto_merge_band_excluded`는
//    `include_auto_merge=false` scope에서만 생겨 대개 없다 — 그 test는 skip된다(경고에 남는다).
//  - 로컬 일회용 스택(마이그레이션한 DB, 운영 DB 금지): 활성 Feature 6개로 판정마다 한 행을 넣는다.
//    `decision_reason = 'e2e-seed'`로 표시해 끝나면 지운다.
//
//      WITH f AS (
//        SELECT feature_id, row_number() OVER (ORDER BY feature_id) AS n
//        FROM feature.features WHERE lifecycle_state = 'active'
//        ORDER BY feature_id LIMIT 6
//      )
//      INSERT INTO ops.dedup_review_queue (
//        feature_id_a, feature_id_b, total_score, name_score, spatial_score, category_score,
//        decision_reason, eligibility, match_rule, include_auto_merge, scored_at
//      )
//      SELECT a.feature_id, b.feature_id, v.score, 90, 99, 0, 'e2e-seed', v.eligibility,
//             v.rule, v.band, now()
//      FROM (VALUES
//        (2, 79.96, 'eligible', 'score', true),
//        (3, 45.00, 'below_threshold', 'score', true),
//        (4, 92.00, 'auto_merge_band_excluded', 'score', false),
//        (5, 70.00, 'feature_ineligible', 'score', true),
//        (6, 60.00, NULL, NULL, NULL)
//      ) AS v(n, score, eligibility, rule, band)
//      JOIN f AS a ON a.n = 1
//      JOIN f AS b ON b.n = v.n
//      ON CONFLICT (feature_id_a, feature_id_b) DO NOTHING;
//
//      -- 정리: DELETE FROM ops.dedup_review_queue WHERE decision_reason = 'e2e-seed';

const T = 15000;
const ROUTE = "/admin/features/dedup-reviews";
const LIST_PATH = "/v1/admin/features/dedup-reviews";

type Judged =
  | "below_threshold"
  | "auto_merge_band_excluded"
  | "feature_ineligible"
  | "eligible";
type Filter = Judged | "unjudged";

interface ListItem {
  review_id: string;
  eligibility: Judged | null;
}

/** 판정 → 목록 배지 라벨. `null`이면 목록에 배지를 달지 않는 판정이다(적격·미판정은 소음). */
const CASES: ReadonlyArray<[Filter, string | null]> = [
  ["below_threshold", "후보 규칙 미달"],
  ["auto_merge_band_excluded", "자동 병합 점수대"],
  ["feature_ineligible", "dedup 대상 아님"],
  ["eligible", null],
  ["unjudged", null],
];

function isListResponse(response: Response, filter: Filter | null): boolean {
  if (response.request().method() !== "GET") return false;
  const url = new URL(response.url());
  if (!url.pathname.endsWith(LIST_PATH)) return false;
  const values = url.searchParams.getAll("eligibility");
  return filter === null
    ? values.length === 0
    : values.length === 1 && values[0] === filter;
}

async function openList(page: Page): Promise<void> {
  const initial = page.waitForResponse((r) => isListResponse(r, null), {
    timeout: T,
  });
  await page.goto(ROUTE);
  await expectAdminPageLoaded(page, ROUTE, T);
  expect((await initial).status()).toBe(200);
}

async function chooseFilter(page: Page, filter: Filter): Promise<ListItem[]> {
  const responded = page.waitForResponse((r) => isListResponse(r, filter), {
    timeout: T,
  });
  await page.getByLabel("채점 판정", { exact: true }).selectOption(filter);
  const response = await responded;
  expect(response.status(), `${filter} 목록 응답`).toBe(200);
  const body = (await response.json()) as { data: { items: ListItem[] } };
  return body.data.items;
}

test.describe("dedup reviews live — 채점 판정 필터(실 API)", () => {
  for (const [filter, label] of CASES) {
    test(`${filter}: 실 API가 그 판정의 행만 주고 화면 배지가 일치한다`, async ({ page }) => {
      await openList(page);
      const items = await chooseFilter(page, filter);
      if (items.length === 0) {
        const reason = `pending 큐에 ${filter} 행이 없다 — 필터를 증명할 수 없어 skip(seed는 spec 머리 주석)`;
        test.info().annotations.push({ type: "warning", description: reason });
        console.warn(`[dedup-reviews-eligibility] ${reason}`);
        test.skip(true, reason);
        return;
      }

      const expected = filter === "unjudged" ? null : filter;
      expect(
        items.filter((item) => item.eligibility !== expected).map((item) => item.review_id),
        `${filter} 아닌 행`,
      ).toEqual([]);

      const content = page.locator('[data-slot="admin-shell-content"]').first();
      if (label === null) {
        await expect(content.locator("[data-eligibility]")).toHaveCount(0);
        return;
      }
      await expect(content.locator(`[data-eligibility="${filter}"]`).first()).toHaveText(label);
      await expect(
        content.locator(`[data-eligibility]:not([data-eligibility="${filter}"])`),
      ).toHaveCount(0);
    });
  }
});
