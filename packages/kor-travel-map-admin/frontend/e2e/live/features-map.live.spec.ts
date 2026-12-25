import { test, expect } from "@playwright/test";

import { featureKindLabel } from "../../src/lib/feature-kind-label";
import { DEFAULT_FEATURE_MAP_KINDS } from "../../src/state/map";
import * as F from "./_fixtures";

/**
 * LIVE (non-mock) e2e for `/features` (Feature 지도) against prod 실데이터
 * (~1.09M features). READ-ONLY: only goto + read assertions + non-mutating
 * clicks on [nav links / tabs / kind filter chips / sort headers]. No
 * deactivate/delete/submit/save/apply/run/cancel/approve/reject actions.
 *
 * Selectors are reused verbatim from the already-verified specs:
 *   - e2e/features.spec.ts
 *   - e2e/features-map-interactions.spec.ts
 * Nothing new is invented. The page reads viewport from Zustand (not URL),
 * so center/zoom query deep-links cannot move the map — those scenarios still
 * assert against the stable heading + map-canvas-container instead.
 */

const ROUTE = "/features";
const HEADING = "Feature 지도";
// 2026-10-01 ADR-105: Map은 weather 기능(적재·API·UI)을 전부 걷어냈다. `F.KINDS`는
// kind **정의**라 weather를 남기지만, live 시나리오는 weather를 다루지 않는다.
const WEATHERLESS_KINDS = F.KINDS.filter((kind) => kind !== "weather");
const KINDS = WEATHERLESS_KINDS.length > 0 ? WEATHERLESS_KINDS : ["place"];
// 기본 활성 kind의 정본은 UI store다(리터럴 사본은 기본값 변경 때 조용히 어긋난다).
const DEFAULT_KINDS: ReadonlySet<string> = new Set(DEFAULT_FEATURE_MAP_KINDS);
const NON_DEFAULT_KINDS = KINDS.filter((kind) => !DEFAULT_KINDS.has(kind));
const MAP_VIEWS = F.MAP_VIEWS;
const MAP_CONTAINER = '[data-testid="map-canvas-container"]';
const VIEWPORTS = [
  { name: "desktop-1280", width: 1280, height: 800 },
  { name: "tablet-768", width: 768, height: 1024 },
  { name: "mobile-390", width: 390, height: 844 },
] as const;

const STATUS_TEXT =
  /지도 로딩 중|클러스터 로딩 중|feature 로딩 중|개 지역|건 표시|클러스터 호출 실패|feature 호출 실패/;

/** Stable page-ready assertion shared by every scenario. */
async function expectFeaturesPageReady(
  page: import("@playwright/test").Page,
): Promise<void> {
  await expect(
    page.getByRole("heading", { level: 1, name: HEADING }),
  ).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("map-canvas-container")).toBeAttached({
    timeout: 15000,
  });
}

async function expectTableTabContent(
  page: import("@playwright/test").Page,
): Promise<void> {
  const featureTable = page.getByRole("table", { name: "이름순 feature" });
  const clusterZoomHint = page.getByText(
    /지도를 확대\(zoom \d+\+\)하면 개별 feature 목록이 표시됩니다\./,
  );
  // 저확대 클러스터 모드에서는 안내 문구가 정상 콘텐츠다.
  await expect(featureTable.or(clusterZoomHint)).toBeVisible({
    timeout: 15000,
  });
}

/** feature 표시 경계(zoom 14 초과)로 이동한다. */
async function jumpMapToFeatureZoom(
  page: import("@playwright/test").Page,
  center?: { lon: number; lat: number },
): Promise<void> {
  await page.waitForFunction(
    (selector) => {
      const container = document.querySelector(selector) as
        | (HTMLElement & { _maplibreMap?: import("maplibre-gl").Map })
        | null;
      return container?._maplibreMap !== undefined;
    },
    MAP_CONTAINER,
    { timeout: 15000 },
  );
  const mapCenter =
    center ??
    (await page.evaluate((selector) => {
      const container = document.querySelector(selector) as
        | (HTMLElement & { _maplibreMap?: import("maplibre-gl").Map })
        | null;
      const current = container?._maplibreMap?.getCenter();
      return current ? { lon: current.lng, lat: current.lat } : null;
    }, MAP_CONTAINER));
  expect(mapCenter).not.toBeNull();
  const lon = Number(mapCenter?.lon);
  const lat = Number(mapCenter?.lat);
  expect(Number.isFinite(lon) && Number.isFinite(lat)).toBe(true);
  await page.evaluate(
    ({ selector, lon, lat, zoom }) => {
      const container = document.querySelector(selector) as
        | (HTMLElement & { _maplibreMap?: import("maplibre-gl").Map })
        | null;
      container?._maplibreMap?.jumpTo({ center: [lon, lat], zoom });
    },
    { selector: MAP_CONTAINER, lon, lat, zoom: 14.5 },
  );
  await expect
    .poll(
      async () => {
        const readout = await page
          .getByText(/center .*· z\s/)
          .first()
          .textContent();
        const zoom = readout?.match(/·\s*z\s*([\d.]+)/)?.[1];
        return Number(zoom ?? 0);
      },
      { timeout: 15000 },
    )
    .toBeGreaterThanOrEqual(14);
}

/** 기본 `notice`가 현재 뷰포트에서 비어 있을 수 있으므로 데이터가 있는 kind를 고른다. */
async function selectPopulatedMapKind(
  page: import("@playwright/test").Page,
  kind: string,
): Promise<void> {
  const chip = page
    .getByTestId("kind-filter")
    .getByRole("button", { name: featureKindLabel(kind), exact: true });
  await expect(chip).toBeVisible({ timeout: 15000 });
  if ((await chip.getAttribute("aria-pressed")) !== "true") {
    await chip.click();
  }
  await expect(chip).toHaveAttribute("aria-pressed", "true", {
    timeout: 15000,
  });
}

test.describe("/features live — page load + core controls", () => {
  test("MapLibre worker와 shared 모듈이 runtime에서 제공됨", async ({
    page,
  }) => {
    await page.goto(ROUTE);
    await expectFeaturesPageReady(page);

    const WORKER = "/maplibre/maplibre-gl-worker.mjs";
    const SHARED = "/maplibre/maplibre-gl-shared.mjs";
    const fetchAsset = (assetPath: string) =>
      page.evaluate(async (path) => {
        const response = await fetch(path, { cache: "no-store" });
        const text = await response.text();
        return {
          status: response.status,
          contentType: response.headers.get("content-type") ?? "",
          byteLength: new TextEncoder().encode(text).byteLength,
          importsShared: text.includes("maplibre-gl-shared"),
        };
      }, assetPath);

    const worker = await fetchAsset(WORKER);
    const shared = await fetchAsset(SHARED);

    // 두 파일 모두 같은 디렉터리에서 JS로 서빙돼야 한다(copy-maplibre-worker.mjs 계약).
    for (const [path, asset] of [
      [WORKER, worker],
      [SHARED, shared],
    ] as const) {
      expect(asset.status, `${path} HTTP status`).toBe(200);
      expect(asset.contentType, `${path} content type`).toMatch(
        /javascript|ecmascript/i,
      );
    }
    // worker는 항상 실체가 있어야 한다 — 비면 GeoJSON source가 tile을 못 만든다.
    expect(worker.byteLength, `${WORKER} must not be empty`).toBeGreaterThan(0);
    // shared는 버전에 따라 다르다: maplibre-gl 6.9는 worker가 shared를 상대 import
    // 했지만, 6.17.0은 worker를 단일 번들로 싣고 `dist/maplibre-gl-shared.mjs`를
    // **원래 0바이트**로 배포한다(npm tarball 실측 2026-11-25). 그래서 "비어 있지
    // 않음"은 worker가 shared를 실제로 참조할 때만 요구한다 — 참조하는데 비었으면
    // 2026-09-18 n150 증상(zoom 14+ 마커 0개)이 재발하는 것이므로 그때는 실패한다.
    if (worker.importsShared) {
      expect(
        shared.byteLength,
        `${WORKER} imports ${SHARED}, so it must not be empty`,
      ).toBeGreaterThan(0);
    }
  });

  test("페이지 로드 — heading + map-canvas-container + 상태 텍스트", async ({
    page,
  }) => {
    await page.goto(ROUTE);
    await expectFeaturesPageReady(page);
    await expect(page.getByText(STATUS_TEXT).first()).toBeVisible({
      timeout: 15000,
    });
  });

  test("페이지 로드 — 지도 탭이 기본 선택", async ({ page }) => {
    await page.goto(ROUTE);
    await expectFeaturesPageReady(page);
    await expect(
      page.getByRole("tab", { name: "지도" }),
    ).toHaveAttribute("aria-selected", "true", { timeout: 15000 });
  });

  test("페이지 로드 — 테이블 탭은 비선택", async ({ page }) => {
    await page.goto(ROUTE);
    await expectFeaturesPageReady(page);
    await expect(
      page.getByRole("tab", { name: "테이블" }),
    ).toHaveAttribute("aria-selected", "false", { timeout: 15000 });
  });

  test("페이지 로드 — kind-filter 그룹이 보임", async ({ page }) => {
    await page.goto(ROUTE);
    await expectFeaturesPageReady(page);
    await expect(page.getByTestId("kind-filter")).toBeVisible({
      timeout: 15000,
    });
  });

  test("페이지 로드 — Features 배지 + 홈 링크가 보임", async ({ page }) => {
    await page.goto(ROUTE);
    await expectFeaturesPageReady(page);
    await expect(page.getByRole("link", { name: /홈/ })).toBeVisible({
      timeout: 15000,
    });
  });

  test("페이지 로드 — 선택 안 했을 때 상세 패널 숨김", async ({ page }) => {
    await page.goto(ROUTE);
    await expectFeaturesPageReady(page);
    await expect(page.getByTestId("feature-detail-panel")).toBeHidden({
      timeout: 15000,
    });
  });

  test("탭 전환 — 지도 → 테이블 (aria-selected 토글)", async ({ page }) => {
    await page.goto(ROUTE);
    await expectFeaturesPageReady(page);
    const tableTab = page.getByRole("tab", { name: "테이블" });
    await tableTab.click();
    await expect(tableTab).toHaveAttribute("aria-selected", "true", {
      timeout: 15000,
    });
    await expectTableTabContent(page);
  });

  test("탭 전환 — 테이블 → 지도 복귀", async ({ page }) => {
    await page.goto(ROUTE);
    await expectFeaturesPageReady(page);
    const mapTab = page.getByRole("tab", { name: "지도" });
    const tableTab = page.getByRole("tab", { name: "테이블" });
    await tableTab.click();
    await expect(tableTab).toHaveAttribute("aria-selected", "true", {
      timeout: 15000,
    });
    await mapTab.click();
    await expect(mapTab).toHaveAttribute("aria-selected", "true", {
      timeout: 15000,
    });
    await expect(page.getByTestId("map-canvas-container")).toBeAttached({
      timeout: 15000,
    });
  });

  test("테이블 탭 — 4종 columnheader (name/kind/status/coord)", async ({
    page,
  }) => {
    await page.goto(ROUTE);
    await expectFeaturesPageReady(page);
    await jumpMapToFeatureZoom(page);
    await page.getByRole("tab", { name: "테이블" }).click();
    const table = page.getByRole("table", { name: "이름순 feature" });
    await expect(table).toBeVisible({ timeout: 15000 });
    for (const column of ["이름", "종류", "상태 축", "좌표"]) {
      await expect(
        table.getByRole("columnheader", { name: column }),
      ).toBeVisible({ timeout: 15000 });
    }
  });

  test("홈에서 → Features 내비 링크로 이동", async ({ page }) => {
    await page.goto("/");
    await page
      .getByRole("navigation")
      .getByRole("link", { name: "Feature 지도", exact: true })
      .click();
    await expect(page).toHaveURL(/\/features$/, { timeout: 15000 });
    await expect(
      page.getByRole("heading", { level: 1, name: HEADING }),
    ).toBeVisible({ timeout: 15000 });
  });
});

test.describe("/features live — kind filter chips", () => {
  for (const kind of KINDS) {
    test(`kind 칩 노출 — "${kind}"`, async ({ page }) => {
      await page.goto(ROUTE);
      await expectFeaturesPageReady(page);
      const filter = page.getByTestId("kind-filter");
      await expect(
        filter.getByRole("button", { name: featureKindLabel(kind), exact: true }),
      ).toBeVisible({ timeout: 15000 });
    });
  }

  for (const kind of KINDS) {
    test(`kind 칩 토글 — "${kind}"`, async ({ page }) => {
      await page.goto(ROUTE);
      await expectFeaturesPageReady(page);
      const filter = page.getByTestId("kind-filter");
      const chip = filter.getByRole("button", { name: featureKindLabel(kind), exact: true });
      const initiallyActive = DEFAULT_KINDS.has(kind);
      await expect(chip).toHaveAttribute(
        "aria-pressed",
        String(initiallyActive),
        {
          timeout: 15000,
        },
      );
      await chip.click();
      await expect(chip).toHaveAttribute(
        "aria-pressed",
        String(!initiallyActive),
        {
          timeout: 15000,
        },
      );
      await expect(
        filter.getByRole("button", { name: "초기화" }),
      ).toBeVisible({ timeout: 15000 });
    });
  }

  for (const kind of KINDS) {
    test(`kind 칩 토글 ON→초기화 — "${kind}"`, async ({ page }) => {
      await page.goto(ROUTE);
      await expectFeaturesPageReady(page);
      const filter = page.getByTestId("kind-filter");
      const chip = filter.getByRole("button", { name: featureKindLabel(kind), exact: true });
      const defaultPressed = String(DEFAULT_KINDS.has(kind));
      await chip.click();
      await expect(chip).toHaveAttribute(
        "aria-pressed",
        String(!DEFAULT_KINDS.has(kind)),
        {
          timeout: 15000,
        },
      );
      const reset = filter.getByRole("button", { name: "초기화" });
      await reset.click();
      await expect(chip).toHaveAttribute("aria-pressed", defaultPressed, {
        timeout: 15000,
      });
      await expect(reset).toBeDisabled({ timeout: 15000 });
    });
  }
});

test.describe("/features live — map-view deep links (center/zoom query)", () => {
  // The page derives viewport from Zustand, not the URL — these query strings
  // are harmless GET params; we assert the page is robustly ready regardless.
  for (const [name, lon, lat, zoom] of MAP_VIEWS) {
    test(`딥링크 쿼리 로드 — ${name} (z${zoom})`, async ({ page }) => {
      await page.goto(
        `${ROUTE}?center=${lon},${lat}&zoom=${zoom}&v=${encodeURIComponent(
          String(name),
        )}`,
      );
      await expectFeaturesPageReady(page);
      await expect(
        page.getByRole("tab", { name: "지도" }),
      ).toHaveAttribute("aria-selected", "true", { timeout: 15000 });
    });
  }

  for (const [name, lon, lat, zoom] of MAP_VIEWS) {
    test(`딥링크 쿼리 + 테이블 탭 — ${name}`, async ({ page }) => {
      await page.goto(
        `${ROUTE}?lon=${lon}&lat=${lat}&z=${zoom}&v=${encodeURIComponent(
          String(name),
        )}`,
      );
      await expectFeaturesPageReady(page);
      const tableTab = page.getByRole("tab", { name: "테이블" });
      await tableTab.click();
      await expect(tableTab).toHaveAttribute("aria-selected", "true");
      // 쿼리의 center/zoom은 카메라를 바꾸지 않으므로 현재 뷰의 콘텐츠를 확인한다.
      await expectTableTabContent(page);
    });
  }
});

test.describe("/features live — responsive viewports", () => {
  for (const vp of VIEWPORTS) {
    test(`반응형 로드 — ${vp.name}`, async ({ page }) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.goto(ROUTE);
      await expectFeaturesPageReady(page);
      await expect(page.getByTestId("kind-filter")).toBeVisible({
        timeout: 15000,
      });
    });
  }

  for (const vp of VIEWPORTS) {
    test(`반응형 탭 전환 — ${vp.name}`, async ({ page }) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.goto(ROUTE);
      await expectFeaturesPageReady(page);
      const tableTab = page.getByRole("tab", { name: "테이블" });
      await tableTab.click();
      await expect(tableTab).toHaveAttribute("aria-selected", "true", {
        timeout: 15000,
      });
    });
  }

  for (const vp of VIEWPORTS) {
    test(`반응형 kind 칩 토글 — ${vp.name}`, async ({ page }) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.goto(ROUTE);
      await expectFeaturesPageReady(page);
      const filter = page.getByTestId("kind-filter");
      const chip = filter.getByRole("button", {
        name: NON_DEFAULT_KINDS[0] ?? KINDS[0],
        exact: true,
      });
      await chip.click();
      await expect(chip).toHaveAttribute("aria-pressed", "true", {
        timeout: 15000,
      });
    });
  }
});

test.describe("/features live — sort headers (table tab)", () => {
  // 이름과 종류만 정렬할 수 있다(상태 축·좌표는 enableSorting:false).
  // live viewport에 행이 없더라도 aria-sort 상태 전이로 실제 정렬 제어를 검증한다.
  const SORTABLE = ["이름", "종류"] as const;

  async function readSortDirection(
    header: import("@playwright/test").Locator,
  ): Promise<string> {
    const direction = await header.getAttribute("aria-sort");
    expect(direction).toMatch(/^(ascending|descending|none)$/);
    return direction ?? "none";
  }

  async function expectSortDirectionToChange(
    header: import("@playwright/test").Locator,
    previousDirection: string,
  ): Promise<string> {
    await expect
      .poll(() => header.getAttribute("aria-sort"), { timeout: 5000 })
      .not.toBe(previousDirection);
    return readSortDirection(header);
  }

  for (const column of SORTABLE) {
    test(`정렬 헤더 클릭 — "${column}" (1회)`, async ({ page }) => {
      await page.goto(ROUTE);
      await expectFeaturesPageReady(page);
      await jumpMapToFeatureZoom(page);
      await page.getByRole("tab", { name: "테이블" }).click();
      const table = page.getByRole("table", { name: "이름순 feature" });
      await expect(table).toBeVisible({ timeout: 15000 });
      const columnHeader = table.getByRole("columnheader", { name: column });
      const headerButton = columnHeader.getByRole("button", {
        name: column,
        exact: true,
      });
      const initialDirection = await readSortDirection(columnHeader);
      await headerButton.click();
      const nextDirection = await expectSortDirectionToChange(
        columnHeader,
        initialDirection,
      );
      expect(nextDirection).toBe(
        column === "이름" ? "descending" : "ascending",
      );
      await expect(table).toBeVisible({ timeout: 15000 });
    });
  }

  for (const column of SORTABLE) {
    test(`정렬 헤더 클릭 — "${column}" (방향 순환)`, async ({ page }) => {
      await page.goto(ROUTE);
      await expectFeaturesPageReady(page);
      await jumpMapToFeatureZoom(page);
      await page.getByRole("tab", { name: "테이블" }).click();
      const table = page.getByRole("table", { name: "이름순 feature" });
      await expect(table).toBeVisible({ timeout: 15000 });
      const columnHeader = table.getByRole("columnheader", { name: column });
      const headerButton = columnHeader.getByRole("button", {
        name: column,
        exact: true,
      });
      const initialDirection = await readSortDirection(columnHeader);
      const expectedCycle =
        column === "이름"
          ? ["ascending", "descending", "none", "ascending"]
          : ["none", "ascending", "descending", "none"];
      expect(initialDirection).toBe(expectedCycle[0]);
      let direction = initialDirection;
      for (const expectedDirection of expectedCycle.slice(1)) {
        await headerButton.click();
        direction = await expectSortDirectionToChange(columnHeader, direction);
        expect(direction).toBe(expectedDirection);
      }
      await expect(table).toBeVisible({ timeout: 15000 });
    });
  }
});

test.describe("/features live — header nav links present", () => {
  const NAV_LINKS = ["홈", "Feature 지도", "파이프라인", "POI 캐시 대상", "중복 검토", "설정"];
  for (const linkName of NAV_LINKS) {
    test(`헤더 링크 노출 — "${linkName}"`, async ({ page }) => {
      await page.goto(ROUTE);
      await expectFeaturesPageReady(page);
      await expect(
        page.getByRole("link", { name: new RegExp(linkName) }).first(),
      ).toBeVisible({ timeout: 15000 });
    });
  }
});

test.describe("/features live — kind chip + view combinations", () => {
  // Cross kinds × tabs to exercise filtered refetch under both views.
  const KIND_SUBSET = NON_DEFAULT_KINDS.slice(0, 4);
  for (const kind of KIND_SUBSET) {
    test(`kind "${kind}" 토글 후 테이블 뷰 유지`, async ({ page }) => {
      await page.goto(ROUTE);
      await expectFeaturesPageReady(page);
      const filter = page.getByTestId("kind-filter");
      const chip = filter.getByRole("button", { name: featureKindLabel(kind), exact: true });
      await chip.click();
      await expect(chip).toHaveAttribute("aria-pressed", "true", {
        timeout: 15000,
      });
      await jumpMapToFeatureZoom(page);
      const tableTab = page.getByRole("tab", { name: "테이블" });
      await tableTab.click();
      await expect(tableTab).toHaveAttribute("aria-selected", "true", {
        timeout: 15000,
      });
      await expect(
        page.getByRole("table", { name: "이름순 feature" }),
      ).toBeVisible({ timeout: 15000 });
    });
  }

  for (const kind of KIND_SUBSET) {
    test(`kind "${kind}" 토글 후 지도 뷰 유지`, async ({ page }) => {
      await page.goto(ROUTE);
      await expectFeaturesPageReady(page);
      const filter = page.getByTestId("kind-filter");
      const chip = filter.getByRole("button", { name: featureKindLabel(kind), exact: true });
      await chip.click();
      await expect(chip).toHaveAttribute("aria-pressed", "true", {
        timeout: 15000,
      });
      await expect(
        page.getByRole("tab", { name: "지도" }),
      ).toHaveAttribute("aria-selected", "true", { timeout: 15000 });
      await expect(page.getByTestId("map-canvas-container")).toBeAttached({
        timeout: 15000,
      });
    });
  }
});

test.describe("/features live — deep link + viewport cross", () => {
  // First few map views × the three viewports → robust load assertion only.
  const VIEW_SUBSET = MAP_VIEWS.slice(0, 6);
  for (const [name, lon, lat, zoom] of VIEW_SUBSET) {
    for (const vp of VIEWPORTS) {
      test(`딥링크 ${name} @ ${vp.name}`, async ({ page }) => {
        await page.setViewportSize({ width: vp.width, height: vp.height });
        await page.goto(
          `${ROUTE}?center=${lon},${lat}&zoom=${zoom}&v=${encodeURIComponent(
            String(name),
          )}`,
        );
        await expectFeaturesPageReady(page);
      });
    }
  }
});

/**
 * 실제 지도 RENDER 검증 (#501).
 *
 * 위의 `expectFeaturesPageReady`는 heading + map-canvas-container "attached"만 본다 —
 * 컨테이너가 0×0이거나 캔버스가 빈(blank) 상태여도 통과한다. 본 describe는 지도가
 * 실제로 그려졌음을 확인하는 별도 시나리오를 더한다:
 *  - 컨테이너 visible + boundingBox width/height > 0
 *  - maplibre 캔버스가 blank가 아님(스크린샷 색 분산 휴리스틱, 관대한 임계치)
 *  - 적어도 1개의 `.maplibregl-marker`(feature 점 또는 클러스터)가 존재
 *  - 클러스터 클릭이 zoom을 증가시킴(getClusterExpansionZoom → easeTo → onMoveEnd가
 *    Zustand viewport 갱신 → DOM의 "z N.N" 텍스트 증가)
 *
 * 라이브 렌더 + 타일 fetch는 본질적으로 타이밍 의존이라 flaky를 제한하려 retries=1,
 * 넉넉한 timeout, 관대한 분산 임계치를 쓴다. WS는 read-only 화면이라 별도 격리 불필요.
 */
const CANVAS_SELECTOR = ".maplibregl-canvas";
const MARKER_SELECTOR = ".maplibregl-marker";
const CLUSTER_SELECTOR = '.maplibregl-marker[aria-label^="feature 클러스터"]';

/** "center … · z 6.5" 텍스트에서 z 숫자를 읽는다(DOM이 viewport.zoom을 렌더). */
async function readZoom(
  page: import("@playwright/test").Page,
): Promise<number | null> {
  const text = await page.getByText(/center .*· z\s/).first().textContent();
  const match = text?.match(/z\s*([\d.]+)/);
  return match ? Number(match[1]) : null;
}

/**
 * 캔버스 스크린샷이 단색(blank)이 아님을 본다. PNG 바이트 분포가 거의 단일 값이면
 * blank로 간주. 라이브 타일/마커 색이 섞이므로 충분한 분산이 있어야 정상.
 * 임계치는 관대하게 — 8종 이상의 서로 다른 바이트 값이면 non-blank로 판정한다.
 */
function looksNonBlank(png: Buffer): boolean {
  const distinct = new Set<number>();
  // PNG 헤더(첫 ~100B) 이후를 듬성듬성 샘플링(성능). 데이터가 한 값에 몰리면 blank.
  for (let i = 128; i < png.length; i += 97) {
    distinct.add(png[i]);
    if (distinct.size >= 8) return true;
  }
  return distinct.size >= 8;
}

test.describe("/features live — map render verification", () => {
  // 라이브 렌더는 타이밍 의존 → flaky 제한용 retries=1.
  test.describe.configure({ retries: 1 });

  test("컨테이너 visible + boundingBox > 0 + 비-blank 캔버스", async ({
    page,
  }) => {
    await page.goto(ROUTE);
    await expectFeaturesPageReady(page);

    const container = page.getByTestId("map-canvas-container");
    await expect(container).toBeVisible({ timeout: 20000 });

    const box = await container.boundingBox();
    expect(box, "map-canvas-container는 측정 가능한 boundingBox를 가져야 함").not.toBeNull();
    expect(box!.width).toBeGreaterThan(0);
    expect(box!.height).toBeGreaterThan(0);

    // maplibre 캔버스가 부착되고 크기가 잡힐 때까지 대기.
    const canvas = page.locator(CANVAS_SELECTOR).first();
    await expect(canvas).toBeVisible({ timeout: 20000 });
    const canvasBox = await canvas.boundingBox();
    expect(canvasBox!.width).toBeGreaterThan(0);
    expect(canvasBox!.height).toBeGreaterThan(0);

    // 타일/마커가 칠해질 시간을 준 뒤 스크린샷(blank 방지). 분산이 충분해야 한다.
    const shot = await canvas.screenshot({ timeout: 20000 });
    expect(
      looksNonBlank(shot),
      "캔버스 스크린샷이 단색(blank)이면 안 됨 — 타일/마커가 렌더돼야 함",
    ).toBe(true);
  });

  test("적어도 1개의 maplibre 마커(점/클러스터)가 렌더됨", async ({ page }) => {
    await page.goto(ROUTE);
    await expectFeaturesPageReady(page);

    // 기본 kind는 notice라 현재 대전 중심 뷰포트에서 결과가 0건일 수 있다.
    // 실제 데이터가 있는 place를 선택해 이 테스트는 마커 렌더링을 검증한다.
    await selectPopulatedMapKind(page, "place");
    await expect(page.locator(MARKER_SELECTOR).first()).toBeVisible({
      timeout: 30000,
    });
    expect(await page.locator(MARKER_SELECTOR).count()).toBeGreaterThan(0);
  });

  test("클러스터 클릭 → zoom 증가(z 텍스트 상승)", async ({ page }) => {
    await page.goto(ROUTE);
    await expectFeaturesPageReady(page);

    // 기본 notice 결과 유무와 무관하게 실제 클러스터를 렌더하는 kind를 고른다.
    await selectPopulatedMapKind(page, "place");

    // 클러스터가 나타날 때까지 대기(점만 보이는 고배율 초기 뷰면 클러스터가 없을 수 있어
    // 명시적으로 클러스터 마커를 기다린다).
    await expect(page.locator(CLUSTER_SELECTOR).first()).toBeVisible({
      timeout: 30000,
    });

    const zoomBefore = await readZoom(page);
    expect(zoomBefore, "초기 zoom(z 텍스트)을 읽을 수 있어야 함").not.toBeNull();

    // 저zoom 행정구역 클러스터는 서로 겹칠 수 있다(2026-11-25 운영: 서울 138k 마커를
    // 인접 41k 마커가 덮어 `.first().click()`이 "intercepts pointer events"로 30초
    // 타임아웃). 그래서 DOM 순서상 첫 마커가 아니라 **중심점이 가려지지 않은** 클러스터를
    // 골라 실제 포인터로 클릭한다. 모두 가려졌으면 같은 핸들러(bindSelection)를 타는
    // 키보드 활성화(Enter)로 대신한다 — role=button 마커의 정식 활성화 경로다.
    // 서버 클러스터(`data-cluster-key`)와 클라이언트 클러스터(`data-cluster-id`)가 모두 있을 수
    // 있어 속성 대신 DOM 순서 index로 고른다.
    const clickableIndex = await page
      .locator(CLUSTER_SELECTOR)
      .evaluateAll((elements) => {
        for (const [index, element] of elements.entries()) {
          const rect = element.getBoundingClientRect();
          if (rect.width === 0 || rect.height === 0) continue;
          const hit = document.elementFromPoint(
            rect.left + rect.width / 2,
            rect.top + rect.height / 2,
          );
          if (hit === element || (hit !== null && element.contains(hit))) {
            return index;
          }
        }
        return -1;
      });
    if (clickableIndex >= 0) {
      await page.locator(CLUSTER_SELECTOR).nth(clickableIndex).click();
    } else {
      test.info().annotations.push({
        type: "warning",
        description:
          "모든 클러스터 중심점이 다른 마커에 가려짐 — 포인터 클릭 불가(겹침 UX 문제), Enter로 대신 활성화",
      });
      const cluster = page.locator(CLUSTER_SELECTOR).first();
      await cluster.focus();
      await cluster.press("Enter");
    }

    // getClusterExpansionZoom → easeTo → onMoveEnd → Zustand viewport 갱신 → DOM z 상승.
    // easeTo 애니메이션 + moveend 디바운스 여유로 넉넉한 timeout.
    await expect
      .poll(async () => (await readZoom(page)) ?? -1, { timeout: 20000 })
      .toBeGreaterThan(zoomBefore!);
  });
});
