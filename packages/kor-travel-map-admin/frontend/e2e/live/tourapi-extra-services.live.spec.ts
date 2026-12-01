import { expect, test, type Page } from "@playwright/test";

import type { components } from "../../src/api/types";

/**
 * LIVE e2e — TourAPI 부가 서비스(ADR-130, #1584 관광사진·#1585 고캠핑·#1586 두루누비)가 admin
 * 화면과 공개 상세에 어떻게 보이는지.
 *
 * admin frontend 소스는 이 세 PR에서 바뀌지 않았고 `src/api/types.ts`만 재생성됐다
 * (`PlaceVisitorInfo.source` enum += `tourapi_photo_gallery`·`gocamping`, route 요약 설명).
 * 그래서 보는 것은 "새 dataset·route kind·관광사진이 기존 화면에 그대로 실린다"이다.
 *
 * - 데이터셋 그리드에 `tourapi_gocamping`·`tourapi_durunubi_courses`가 있고, 각 dataset의
 *   fixture ETL 미리보기가 고캠핑 place(`gocamping` 안내·0306 분류)·두루누비 route
 *   (`walking_course`·`cycling_course`)를 그린다. 미리보기 POST는 fixture 변환뿐이다(DB 쓰기 없음).
 * - 적재된 두루누비 코스의 Feature 상세가 Route 패널에 route_type을 보인다.
 * - 적재된 고캠핑 캠핑장(휴장 포함)의 Feature 상세가 열리고 raw detail에 영업 상태가 있다. 휴장 캠핑장은
 *   원천 내용 검색(`q=휴장`, `search_scope=all`)으로 찾는다 — 시드는 이름에, 운영은 원천 `manage_status`에
 *   "휴장"이 있어서 시드·운영 어느 쪽에서도 돈다.
 * - 공개 `GET /v1/features/{id}`: 관광사진이 관광 분류 place의 `visitor_info.images`에
 *   공공누리 제1유형으로 붙고, 같은 이름의 음식점에는 붙지 않는다.
 *
 * 격리 스택 전용(시드 데이터가 있어야 한다) — `E2E_TOURAPI_EXTRA=1`일 때만 돈다. 공개 API 검사는
 * `E2E_TOURAPI_GALLERY_FEATURE_ID`·`E2E_TOURAPI_GALLERY_NAMESAKE_ID`가 있을 때만 돈다.
 */

type Envelope<T> = { data: T };
type GridRow = components["schemas"]["OpsDatasetGridRow"];
type AdminFeatureItem = { feature_id: string; name: string; kind: string; category: string };

const ENABLED = process.env.E2E_TOURAPI_EXTRA === "1";
const API_URL = process.env.E2E_API_URL ?? "http://127.0.0.1:12701";
const GALLERY_ID = process.env.E2E_TOURAPI_GALLERY_FEATURE_ID;
const NAMESAKE_ID = process.env.E2E_TOURAPI_GALLERY_NAMESAKE_ID;
const TIMEOUT = { timeout: 30_000 } as const;

test.skip(!ENABLED, "격리 스택 전용 — E2E_TOURAPI_EXTRA=1이 필요하다.");

async function gridRow(page: Page, datasetKey: string): Promise<GridRow> {
  const response = await page.request.get("/api/proxy/v1/ops/datasets");
  expect(response.status(), "GET /v1/ops/datasets").toBe(200);
  const grid = (await response.json()) as Envelope<{ items: GridRow[] }>;
  const row = grid.data.items.find((item) => item.dataset_key === datasetKey);
  expect(row, `${datasetKey} dataset이 그리드에 있다`).toBeTruthy();
  return row as GridRow;
}

async function featuresOf(
  page: Page,
  providerDatasetId: number,
  extra: Record<string, string> = {},
): Promise<AdminFeatureItem[]> {
  const params = new URLSearchParams({
    provider_dataset_id: String(providerDatasetId),
    page_size: "50",
    sort: "name",
    order: "asc",
    ...extra,
  });
  const response = await page.request.get(`/api/proxy/v1/admin/features?${params}`);
  expect(response.status(), "GET /v1/admin/features").toBe(200);
  const body = (await response.json()) as Envelope<{ items: AdminFeatureItem[] }>;
  return body.data.items;
}

async function runFixturePreview(page: Page, row: GridRow): Promise<void> {
  await page.goto(
    `/ops/datasets?provider_dataset_id=${row.provider_dataset_id}` +
      `&sync_scope=${encodeURIComponent(row.sync_scope)}&panel=preview`,
  );
  const run = page.getByRole("button", { name: "fixture 실행" });
  await expect(run).toBeEnabled(TIMEOUT);
  const preview = page.waitForResponse(
    (response) =>
      /\/v1\/ops\/datasets\/\d+\/preview/.test(response.url()) &&
      response.request().method() === "POST",
  );
  await run.click();
  expect((await preview).status(), "fixture preview POST").toBe(200);
}

test.describe("TourAPI 부가 서비스 — 데이터셋 그리드·fixture 미리보기", () => {
  test("그리드에 고캠핑·두루누비 dataset 행이 있다", async ({ page }) => {
    await page.goto("/ops/datasets");
    const grid = page.getByRole("table", { name: "데이터셋 그리드" });
    await expect(grid.getByRole("row", { name: /tourapi_gocamping/ })).toBeVisible(TIMEOUT);
    await expect(
      grid.getByRole("row", { name: /tourapi_durunubi_courses/ }),
    ).toBeVisible(TIMEOUT);
  });

  test("고캠핑 fixture 미리보기 — 캠핑장 place·gocamping 안내", async ({ page }) => {
    const row = await gridRow(page, "tourapi_gocamping");
    await runFixturePreview(page, row);
    await expect(page.getByText(/"source": "gocamping"/).first()).toBeVisible(TIMEOUT);
    await expect(page.getByText(/"category": "0306\d{4}"/).first()).toBeVisible(TIMEOUT);
  });

  test("두루누비 fixture 미리보기 — 걷기·자전거 코스 route", async ({ page }) => {
    const row = await gridRow(page, "tourapi_durunubi_courses");
    await runFixturePreview(page, row);
    await expect(page.getByText(/"route_type": "walking_course"/).first()).toBeVisible(
      TIMEOUT,
    );
    await expect(page.getByText(/"route_type": "cycling_course"/).first()).toBeVisible(
      TIMEOUT,
    );
  });
});

test.describe("TourAPI 부가 서비스 — 적재된 Feature 상세", () => {
  test("두루누비 코스 상세 — Route 패널에 route_type", async ({ page }) => {
    const row = await gridRow(page, "tourapi_durunubi_courses");
    const items = await featuresOf(page, row.provider_dataset_id);
    const routes = items.filter((item) => item.kind === "route");
    expect(routes.length, "적재된 두루누비 route").toBeGreaterThan(0);
    for (const route of routes) {
      await page.goto(`/features/${route.feature_id}`);
      await expect(page.getByTestId("feature-detail-view")).toBeVisible(TIMEOUT);
      await expect(
        page.getByRole("heading", { level: 3, name: "Route", exact: true }),
      ).toBeVisible(
        TIMEOUT,
      );
      await expect(
        page.getByText(/^(walking_course|cycling_course)$/).first(),
      ).toBeVisible(TIMEOUT);
    }
  });

  test("고캠핑 캠핑장 상세 — 휴장도 active로 남고 영업 상태가 raw detail에 있다", async ({
    page,
  }) => {
    const row = await gridRow(page, "tourapi_gocamping");
    const items = await featuresOf(page, row.provider_dataset_id);
    expect(items.length, "적재된 고캠핑 place").toBeGreaterThan(0);
    expect(items.every((item) => item.category.startsWith("0306"))).toBe(true);
    // 휴장은 원천 내용 검색으로 찾는다(시드는 이름, 운영은 원천 manage_status). active만 본다 —
    // 휴장 캠핑장은 은퇴하지 않고 active로 남아야 한다.
    const candidates = await featuresOf(page, row.provider_dataset_id, {
      q: "휴장",
      search_scope: "all",
      lifecycle_state: "active",
    });
    expect(candidates.length, "휴장 캠핑장도 active로 남는다(은퇴하지 않는다)").toBeGreaterThan(0);
    // "동절기 휴장" 같은 안내문에도 걸릴 수 있어 원천 영업 상태가 휴장인 첫 후보를 고른다.
    // Raw 섹션의 `detail` disclosure는 기본으로 열려 있다(RawDisclosure defaultOpen).
    const closedStatus = /"manage_status": "휴장"/;
    let found = false;
    for (const candidate of candidates.slice(0, 5)) {
      await page.goto(`/features/${candidate.feature_id}`);
      const detailView = page.getByTestId("feature-detail-view");
      await expect(detailView).toBeVisible(TIMEOUT);
      await expect(detailView.getByText(/"manage_status":/).first()).toBeVisible(TIMEOUT);
      if ((await detailView.getByText(closedStatus).count()) > 0) {
        found = true;
        break;
      }
    }
    expect(found, "후보 5개 안에 원천 영업 상태가 휴장인 캠핑장이 있다").toBe(true);
  });
});

test.describe("TourAPI 관광사진 — 공개 상세 투영", () => {
  test.skip(!GALLERY_ID || !NAMESAKE_ID, "시드 id(E2E_TOURAPI_GALLERY_*)가 필요하다.");

  test("관광 분류 place에만 관광사진이 공공누리 제1유형으로 붙는다", async ({ request }) => {
    const response = await request.get(`${API_URL}/v1/features/${GALLERY_ID}`);
    expect(response.status()).toBe(200);
    expect(response.headers()["etag"]).toMatch(/^"\d+-[0-9a-f]{16}"$/);
    const body = (await response.json()) as Envelope<{
      visitor_info: components["schemas"]["PlaceVisitorInfo"] | null;
    }>;
    const info = body.data.visitor_info;
    expect(info?.source).toBe("tourapi_photo_gallery");
    const images = info?.images ?? [];
    expect(images.length).toBeGreaterThan(0);
    const image = images[0];
    expect(image?.url).toMatch(/^https:\/\/tong\.visitkorea\.or\.kr\//);
    expect(image?.license.kogl_type).toBe(1);
    expect(image?.license.attribution).toMatch(/^한국관광공사/);

    const namesake = await request.get(`${API_URL}/v1/features/${NAMESAKE_ID}`);
    expect(namesake.status()).toBe(200);
    const namesakeBody = (await namesake.json()) as Envelope<{
      visitor_info: components["schemas"]["PlaceVisitorInfo"] | null;
    }>;
    expect(namesakeBody.data.visitor_info, "같은 이름의 음식점에는 붙지 않는다").toBeNull();
  });
});
