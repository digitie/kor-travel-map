import { expect, type Page, type Route, test } from "@playwright/test";

import type { components } from "../src/api/types";
import { bffApiPath } from "./bff-api-path";
import { installInertOpsLiveWebSocket } from "./ws-isolation";

/**
 * `/admin/poi-cache-targets` (`poi-cache-targets-client.tsx`) — route-mocked
 * **edge/depth** spec. 기존 `admin-ops.spec.ts`의 smoke(렌더 표면 + upsert→row→
 * nearby→delete mutation flow + target_key 검증)와 **중복하지 않고**, 그 smoke가
 * 건드리지 않는 분기만 더한다:
 *   1. cursor 페이지네이션: '다음'이 keyset cursor를 실어 page를 전진시키고
 *      next_cursor=null에서 소진(버튼 enabled/disabled 전이 포함).
 *   2. 빈 목록 placeholder('데이터가 없습니다.') + '1쪽 · 0건'.
 *   3. 목록 로드 실패: destructive Alert(role=alert) 'target 처리 실패'.
 *   4. nearby 조회 실패: 별도 destructive Alert '주변 feature 조회 실패'.
 *   5. upsert body가 scope_mode='sigungu_by_radius' 선택을 싣고 on_conflict='move'
 *      (하드코딩)·coord 기본값을 함께 보낸다.
 *
 * HOUSE PATTERN(`admin-ops.spec.ts`): 모든 mock body는 생성 OpenAPI 스키마
 * (`components["schemas"][...]`)에 바인딩한 typed factory로만 만든다 — 백엔드 DTO가
 * 바뀌면 e2e tsconfig type-check가 깨져 mock-실계약 drift를 컴파일 타임에 잡는다.
 *
 * 에러 응답 본문(500)은 components 스키마가 아니다(`docs/architecture/rest-api.md` §1.5: 런타임은
 * RFC7807 problem+json이지만 생성 openapi는 422만 선언). 따라서 literal `{ detail }`을
 * 쓰고, UI가 표면화하는 `client.ts` ApiClientError 메시지의 안정 substring('HTTP 500')과
 * Alert 제목만 단언한다(전체 한국어 메시지를 하드코딩하지 않음).
 */

type PoiCacheTargetRecord = components["schemas"]["PoiCacheTargetRecord"];
type PoiCacheTargetListResponse =
  components["schemas"]["PoiCacheTargetListResponse"];
type PoiCacheTargetMutationResponse =
  components["schemas"]["PoiCacheTargetMutationResponse"];

const MOCK_NOW = "2026-06-08T00:00:00.000Z";
const TARGET_ID_A = "44444444-4444-4444-8444-44444444aaaa";
const TARGET_ID_B = "44444444-4444-4444-8444-44444444bbbb";
const TARGET_ID_SIGUNGU = "44444444-4444-4444-8444-44444444cccc";
const LIST_PATH = "/v1/admin/poi-cache-targets";
const UPSERT_PATH = "/v1/admin/poi-cache-targets/external-app/mock-target-1";

async function fulfillJson(route: Route, body: unknown, status = 200) {
  await route.fulfill({
    body: JSON.stringify(body),
    contentType: "application/json",
    status,
  });
}

function makePoiTarget(
  overrides: Partial<PoiCacheTargetRecord> = {},
): PoiCacheTargetRecord {
  const target = {
    coord: { lon: 126.978, lat: 37.5665 },
    coord_key: "126.978000:37.566500",
    coord_precision_digits: 6,
    created_at: MOCK_NOW,
    deleted_at: null,
    entity_tag: '"44444444-4444-4444-8444-444444444444:1"',
    external_system: "external-app",
    last_failed_at: null,
    last_refreshed_at: null,
    last_requested_at: null,
    last_seen_at: MOCK_NOW,
    metadata: {},
    name: "Mock target",
    nearby_url:
      "/features/nearby/by-target?external_system=external-app&target_key=mock-target-1",
    next_eligible_refresh_at: null,
    provider_overrides: {},
    radius_km: 5,
    refresh_policy: "provider_default",
    scope_mode: "center_radius",
    status_url: UPSERT_PATH,
    target_id: "44444444-4444-4444-8444-444444444444",
    target_key: "mock-target-1",
    update_enabled: true,
    updated_at: MOCK_NOW,
    ...overrides,
  };
  return {
    ...target,
    entity_tag: overrides.entity_tag ?? `"${target.target_id}:1"`,
  };
}

function makeListResponse(
  items: PoiCacheTargetRecord[],
  nextCursor: string | null = null,
): PoiCacheTargetListResponse {
  return {
    data: { items },
    meta: {
      duration_ms: 1,
      page: { page_size: 100, next_cursor: nextCursor, total: null },
      request_id: "e2e-poi-target-list",
    },
  };
}

function makeUpsertResponse(
  record: PoiCacheTargetRecord,
): PoiCacheTargetMutationResponse {
  // mutation meta는 causal receipt를 포함하고 pageable Meta와 구분된다.
  return {
    data: record,
    meta: {
      live_seq: "41",
            ledger_id: "e2e-ledger",
      duration_ms: 1,
      request_id: "e2e-poi-target-upsert",
    },
  };
}

// admin/poi-cache-targets glob은 Next.js document/_rsc 요청과 API를 모두 잡는다 →
// admin-ops smoke와 동일하게 document/`/admin/...` pathname/`_rsc`는 route.continue()로
// 통과시키고 `/v1/admin/poi-cache-targets`만 처리한다. GET vs PUT은 method()로 분기.
async function routeListAndUpsert(
  page: Page,
  handlers: {
    onDelete?: (route: Route, apiPath: string) => Promise<void>;
    onGet: (route: Route, url: URL) => Promise<void>;
    onPut?: (route: Route, apiPath: string) => Promise<void>;
  },
) {
  await page.route("**/admin/poi-cache-targets**", async (route) => {
    const request = route.request();
    if (request.resourceType() === "document") {
      await route.continue();
      return;
    }
    const url = new URL(request.url());
    if (
      url.pathname.startsWith("/_next/") ||
      url.pathname === "/favicon.ico" ||
      url.pathname === "/admin/poi-cache-targets" ||
      url.searchParams.has("_rsc")
    ) {
      await route.continue();
      return;
    }
    const apiPath = bffApiPath(request.url());
    if (request.method() === "GET" && apiPath === LIST_PATH) {
      await handlers.onGet(route, url);
      return;
    }
    if (request.method() === "PUT" && apiPath === UPSERT_PATH) {
      if (handlers.onPut) {
        await handlers.onPut(route, apiPath);
        return;
      }
    }
    if (request.method() === "DELETE" && handlers.onDelete) {
      await handlers.onDelete(route, apiPath);
      return;
    }
    throw new Error(
      `Unhandled POI cache target route: ${request.method()} ${apiPath}`,
    );
  });
}

test.describe("/admin/poi-cache-targets (edge/depth)", () => {
  test("cursor pagination: 다음 전진 + cursor 전달, next_cursor=null 소진", async ({
    page,
  }) => {
    const seenCursors: (string | null)[] = [];

    await routeListAndUpsert(page, {
      onGet: async (route, url) => {
        const cursor = url.searchParams.get("cursor");
        seenCursors.push(cursor);
        if (cursor === "cursor-page-2") {
          // 2페이지: next_cursor=null → 소진.
          await fulfillJson(
            route,
            makeListResponse(
              [
                makePoiTarget({
                  target_id: TARGET_ID_B,
                  target_key: "page-2",
                  name: "Page2 target",
                }),
              ],
              null,
            ),
          );
          return;
        }
        // 1페이지(cursor 없음, page_size=100): next_cursor 제공.
        expect(url.searchParams.get("page_size")).toBe("100");
        await fulfillJson(
          route,
          makeListResponse(
            [
              makePoiTarget({
                target_id: TARGET_ID_A,
                target_key: "page-1",
                name: "Page1 target",
              }),
            ],
            "cursor-page-2",
          ),
        );
      },
    });

    await page.goto("/admin/poi-cache-targets");

    await expect(
      page.getByRole("heading", { level: 1, name: "POI 캐시 대상" }),
    ).toBeVisible();

    // 로드: 1페이지 행 + '1쪽 ·' 지시자.
    await expect(page.getByRole("row", { name: /Page1 target/ })).toBeVisible();
    await expect(page.getByText("1쪽 ·")).toBeVisible();

    const next = page.getByRole("button", { name: "다음" });
    const prev = page.getByRole("button", { name: "이전" });
    // next_cursor 존재 → '다음' enabled, cursorStack 비어있음 → '이전' disabled.
    await expect(next).toBeEnabled();
    await expect(prev).toBeDisabled();

    await next.click();

    // 2페이지로 전진.
    await expect(page.getByRole("row", { name: /Page2 target/ })).toBeVisible();
    await expect(page.getByRole("row", { name: /Page1 target/ })).toHaveCount(0);
    await expect(page.getByText("2쪽 ·")).toBeVisible();

    // 두 번째 GET이 keyset cursor='cursor-page-2'를 실었는지(docs/architecture/rest-api.md §1.6
    // page_size+cursor) — 캡처한 cursor 배열을 poll.
    await expect
      .poll(() => seenCursors.includes("cursor-page-2"))
      .toBe(true);

    // 소진: next_cursor=null → '다음' disabled, cursorStack 비어있지 않음 → '이전' enabled.
    await expect(next).toBeDisabled();
    await expect(prev).toBeEnabled();

    // '이전' → 1페이지로 복귀. no-cursor key는 react-query staleTime(30_000) 캐시에서
    // 서빙될 수 있으므로 refetch/GET 카운트가 아니라 UI 상태(행 + 지시자)만 단언.
    await prev.click();
    await expect(page.getByRole("row", { name: /Page1 target/ })).toBeVisible();
    await expect(page.getByText("1쪽 ·")).toBeVisible();
  });

  test("empty state: 항목 0건이면 '데이터가 없습니다.' placeholder", async ({
    page,
  }) => {
    await routeListAndUpsert(page, {
      onGet: async (route) => {
        await fulfillJson(route, makeListResponse([], null));
      },
    });

    await page.goto("/admin/poi-cache-targets");

    await expect(
      page.getByRole("heading", { level: 1, name: "POI 캐시 대상" }),
    ).toBeVisible();

    // Targets와 Nearby 두 DataTable이 동일 emptyMessage를 쓴다(line 399 & 428) →
    // getByText('데이터가 없습니다.')는 2개 노드와 매치(Nearby는 target 미선택이라 비어있음).
    await expect(page.getByText("데이터가 없습니다.")).toHaveCount(2);

    // Targets 카드 지시자: '1쪽 · 0건'.
    await expect(page.getByText("1쪽 · 0건")).toBeVisible();

    // next_cursor=null → '다음' disabled, cursorStack 비어있음 → '이전' disabled.
    await expect(page.getByRole("button", { name: "다음" })).toBeDisabled();
    await expect(page.getByRole("button", { name: "이전" })).toBeDisabled();

    // Nearby 카드: target 미선택 placeholder.
    await expect(page.getByText("target을 선택하세요")).toBeVisible();
  });

  test("list error: GET 실패 시 destructive Alert 'target 처리 실패'", async ({
    page,
  }) => {
    await routeListAndUpsert(page, {
      onGet: async (route) => {
        // 에러 본문은 components 스키마가 아님(RFC7807). literal { detail }.
        await fulfillJson(route, { detail: "boom" }, 500);
      },
    });

    await page.goto("/admin/poi-cache-targets");

    await expect(
      page.getByRole("heading", { level: 1, name: "POI 캐시 대상" }),
    ).toBeVisible();

    // variant='destructive' → role='alert' (alert.tsx). 제목 'target 처리 실패'로 scope.
    const alert = page
      .getByRole("alert")
      .filter({ hasText: "target 처리 실패" });
    await expect(alert).toBeVisible();

    // AlertDescription은 ApiClientError 메시지(안정 substring 'HTTP 500' 포함).
    await expect(alert.getByText(/HTTP 500/)).toBeVisible();
  });

  test("nearby error: by-target GET 실패 시 별도 Alert '주변 feature 조회 실패'", async ({
    page,
  }) => {
    await routeListAndUpsert(page, {
      onGet: async (route) => {
        await fulfillJson(
          route,
          makeListResponse(
            [
              makePoiTarget({
                name: "Mock target",
                target_key: "mock-target-1",
                external_system: "external-app",
              }),
            ],
            null,
          ),
        );
      },
    });

    let nearbyExternal: string | null = null;
    let nearbyTargetKey: string | null = null;
    await page.route("**/v1/features/nearby/by-target**", async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const apiPath = bffApiPath(request.url());
      if (
        request.method() !== "GET" ||
        apiPath !== "/v1/features/nearby/by-target"
      ) {
        throw new Error(`Unhandled nearby route: ${request.method()} ${apiPath}`);
      }
      nearbyExternal = url.searchParams.get("external_system");
      nearbyTargetKey = url.searchParams.get("target_key");
      await fulfillJson(route, { detail: "nope" }, 500);
    });

    await page.goto("/admin/poi-cache-targets");

    // 행 클릭으로 selectedTarget 설정 → nearby query enabled(external_system/target_key 비어있지 않음).
    const targetRow = page.getByRole("row", { name: /Mock target/ });
    await expect(targetRow).toBeVisible();
    await targetRow.click();

    // nearby.isError → Nearby features 카드 안에 destructive Alert(role=alert) 렌더.
    // 목록 GET은 성공했으므로 이 페이지에는 nearby Alert 하나만 존재.
    const alert = page
      .getByRole("alert")
      .filter({ hasText: "주변 feature 조회 실패" });
    await expect(alert).toBeVisible();
    await expect(page.getByText("주변 Feature", { exact: true })).toBeVisible();

    // by-target 요청이 external_system=external-app & target_key=mock-target-1을 실었는지.
    await expect.poll(() => nearbyExternal).toBe("external-app");
    await expect.poll(() => nearbyTargetKey).toBe("mock-target-1");
  });

  test("stale DELETE 412 뒤 fresh list entity_tag로 재시도하고 선택 상세를 갱신한다", async ({
    page,
  }) => {
    // 삭제 단추는 관리자에게만 보인다.
    await installInertOpsLiveWebSocket(page);
    const targetId = "55555555-5555-4555-8555-555555555555";
    const staleTag = `"${targetId}:7"`;
    const freshTag = `"${targetId}:8"`;
    let current = makePoiTarget({
      entity_tag: staleTag,
      name: "Stale delete target",
      target_id: targetId,
    });
    let deleted = false;
    let listRequests = 0;
    let nearbyRequests = 0;
    const deleteTags: (string | undefined)[] = [];

    await routeListAndUpsert(page, {
      onGet: async (route) => {
        listRequests += 1;
        await fulfillJson(
          route,
          makeListResponse(deleted ? [] : [current], null),
        );
      },
      onDelete: async (route, apiPath) => {
        expect(apiPath).toBe(UPSERT_PATH);
        deleteTags.push(route.request().headers()["if-match"]);
        if (deleteTags.length === 1) {
          current = makePoiTarget({
            entity_tag: freshTag,
            name: "Stale delete target",
            target_id: targetId,
            updated_at: "2026-06-08T00:01:00.000Z",
          });
          await fulfillJson(
            route,
            {
              code: "PRECONDITION_FAILED",
              detail: "stale entity tag",
              errors: [],
              request_id: "e2e-stale-delete",
              status: 412,
              title: "stale entity tag",
              type: "https://kor-travel-map/errors/precondition-failed",
            },
            412,
          );
          return;
        }
        deleted = true;
        await fulfillJson(
          route,
          makeUpsertResponse(
            makePoiTarget({
              deleted_at: "2026-06-08T00:02:00.000Z",
              entity_tag: `"${targetId}:9"`,
              name: "Stale delete target",
              target_id: targetId,
              update_enabled: false,
            }),
          ),
        );
      },
    });
    await page.route("**/v1/features/nearby/by-target**", async (route) => {
      nearbyRequests += 1;
      await fulfillJson(route, {
        data: {
          items: [],
          target: {
            external_system: "external-app",
            lat: 37.5665,
            lon: 126.978,
            target_key: "mock-target-1",
          },
        },
        meta: {
          duration_ms: 1,
          page: { page_size: 100, next_cursor: null, total: null },
          request_id: "e2e-stale-delete-nearby",
        },
      });
    });

    await page.goto("/admin/poi-cache-targets");
    const row = page.getByRole("row", { name: /Stale delete target/ });
    await expect(row).toBeVisible();
    await row.click();
    const nearbyPanelHeader = page.getByText("주변 Feature", { exact: true }).locator("..");
    await expect(
      nearbyPanelHeader.getByText("external-app/mock-target-1", { exact: true }),
    ).toBeVisible();
    await expect.poll(() => nearbyRequests).toBeGreaterThanOrEqual(1);

    const confirmDelete = async () => {
      await row.getByRole("button", { name: "삭제" }).click();
      const dialog = page.getByRole("alertdialog", {
        name: "'mock-target-1' 대상을 삭제할까요?",
      });
      await expect(dialog).toBeVisible();
      await dialog.getByRole("button", { name: "삭제", exact: true }).click();
    };

    await confirmDelete();
    await expect.poll(() => deleteTags).toEqual([staleTag]);
    await expect.poll(() => listRequests).toBeGreaterThanOrEqual(2);
    await expect.poll(() => nearbyRequests).toBeGreaterThanOrEqual(2);
    await expect(row).toBeVisible();
    await expect(
      nearbyPanelHeader.getByText("external-app/mock-target-1", { exact: true }),
    ).toBeVisible();

    await confirmDelete();
    await expect.poll(() => deleteTags).toEqual([staleTag, freshTag]);
    await expect(row).toHaveCount(0);
    await expect(page.getByText("target을 선택하세요")).toBeVisible();
  });

  test("upsert body가 scope_mode=sigungu_by_radius + on_conflict=move를 싣는다", async ({
    page,
  }) => {
    let upsertCount = 0;
    let upserted = false;

    await routeListAndUpsert(page, {
      onGet: async (route) => {
        // upsert 성공 후(invalidate) 새 target이 목록에 보이도록.
        await fulfillJson(
          route,
          makeListResponse(
            upserted
              ? [
                  makePoiTarget({
                    target_id: TARGET_ID_SIGUNGU,
                    target_key: "mock-target-1",
                    name: "Sigungu target",
                    scope_mode: "sigungu_by_radius",
                  }),
                ]
              : [],
            null,
          ),
        );
      },
      onPut: async (route, apiPath) => {
        upsertCount += 1;
        // external_system 기본 'external-app', target_key path-encoded.
        expect(apiPath).toBe(UPSERT_PATH);
        // scope_mode select가 sigungu_by_radius로 전달 + on_conflict는 하드코딩 'move'.
        expect(route.request().postDataJSON()).toMatchObject({
          coord: { lon: 126.978, lat: 37.5665 },
          name: "Sigungu target",
          radius_km: 5,
          scope_mode: "sigungu_by_radius",
          on_conflict: "move",
        });
        upserted = true;
        await fulfillJson(
          route,
          makeUpsertResponse(
            makePoiTarget({
              target_id: TARGET_ID_SIGUNGU,
              name: "Sigungu target",
              scope_mode: "sigungu_by_radius",
            }),
          ),
        );
      },
    });

    await page.goto("/admin/poi-cache-targets");

    await page.getByRole("textbox", { name: "대상 키", exact: true }).fill("mock-target-1");
    await page.getByRole("textbox", { name: "이름", exact: true }).fill("Sigungu target");
    // lon/lat/radius km는 기본값(126.9780 / 37.5665 / 5) 유지.
    // FormSelect(NativeSelect)에서 'sigungu_by_radius' 옵션 선택.
    await page
      .getByRole("combobox", { name: "대상 범위", exact: true })
      .selectOption("sigungu_by_radius");

    await page.getByRole("button", { name: "저장" }).click();

    await expect.poll(() => upsertCount).toBe(1);

    // onSuccess가 cursorStack=[] 리셋 → 무효화된 GET이 새 target 반환.
    await expect(
      page.getByRole("row", { name: /Sigungu target/ }),
    ).toBeVisible();
  });
});

function nearbyFor(target: PoiCacheTargetRecord, name: string) {
  return {
    data: {
      target: {
        external_system: target.external_system,
        target_key: target.target_key,
        ...target.coord,
      },
      items: [{
        feature_id: "f_nearby_001",
        name,
        category: "01070300",
        kind: "place",
        lon: 126.979,
        lat: 37.5665,
        distance_m: 88.26,
      }],
    },
    meta: { duration_ms: 1, request_id: "poi-nearby" },
  } satisfies components["schemas"]["FeaturesNearbyByTargetResponse"];
}

test.describe("POI 대상 변경과 주변 조회", () => {
  const path = "/admin/poi-cache-targets";

  test("다른 외부 시스템에서 같은 키를 쓰면 선택한 시스템의 주변 장소로 교체한다", async ({ page }) => {
    await installInertOpsLiveWebSocket(page);
    const a = makePoiTarget({ name: "첫 대상", target_id: TARGET_ID_A });
    const b = makePoiTarget({ name: "둘째 대상", target_id: TARGET_ID_B, external_system: "second" });
    await routeListAndUpsert(page, {
      onGet: (route) => fulfillJson(route, makeListResponse([a, b])),
    });
    let selected = a;
    await page.route("**/v1/features/nearby/by-target**", async (route) => {
      const query = new URL(route.request().url()).searchParams;
      expect(query.getAll("external_system")).toEqual([selected.external_system]);
      expect(query.getAll("target_key")).toEqual([selected.target_key]);
      await fulfillJson(route, nearbyFor(selected, selected === a ? "첫 공원" : "둘째 공원"));
    });
    await page.goto(path);
    await page.getByText("첫 대상").click();
    await expect(page.getByText("첫 공원")).toBeVisible();
    selected = b;
    await page.getByText("둘째 대상").click();
    const nearby = page.getByRole("row", { name: /둘째 공원/ });
    await expect(nearby).toContainText("88.3 m");
    await expect(nearby.getByRole("link")).toHaveAttribute("href", "/features/f_nearby_001");
    await expect(page.getByText("첫 공원")).toHaveCount(0);
  });

  test("운영자가 삭제할 수 없는 대상도 주변 조회 실패 후 선택을 유지해 재조회한다", async ({ page }) => {
    await installInertOpsLiveWebSocket(page, { identityRoles: ["viewer", "operator"] });
    const target = makePoiTarget();
    await routeListAndUpsert(page, {
      onGet: (route) => fulfillJson(route, makeListResponse([target])),
    });
    let offline = true;
    await page.route("**/v1/features/nearby/by-target**", (route) =>
      offline ? fulfillJson(route, { detail: "조회 중단" }, 503) : fulfillJson(route, nearbyFor(target, "복구된 공원")),
    );
    await page.goto(path);
    await page.getByText("Mock target").click();
    const alert = page.getByRole("alert").filter({ hasText: "주변 feature 조회 실패" });
    await expect(alert).toBeVisible();
    offline = false;
    await alert.getByRole("button", { name: "다시 시도" }).click();
    await expect(page.getByText("복구된 공원")).toBeVisible();
    await expect(alert).toHaveCount(0);
    await expect(page.getByRole("button", { name: "삭제" })).toHaveCount(0);
  });

  test("다른 행의 삭제를 취소하면 기존 선택과 주변 목록이 바뀌지 않는다", async ({ page }) => {
    await installInertOpsLiveWebSocket(page);
    const current = makePoiTarget();
    const other = makePoiTarget({ target_id: TARGET_ID_B, name: "다른 행", target_key: "other" });
    await routeListAndUpsert(page, {
      onGet: (route) => fulfillJson(route, makeListResponse([current, other])),
    });
    await page.route("**/v1/features/nearby/by-target**", async (route) => {
      expect(new URL(route.request().url()).searchParams.get("target_key")).toBe(current.target_key);
      await fulfillJson(route, nearbyFor(current, "선택 공원"));
    });
    await page.goto(path);
    await page.getByText("Mock target").click();
    await expect(page.getByText("선택 공원")).toBeVisible();
    const row = page.getByRole("row", { name: /다른 행/ });
    await row.getByRole("button", { name: "삭제" }).click();
    const dialog = page.getByRole("alertdialog", { name: /'other'/ });
    await dialog.getByRole("button", { name: "취소" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(row).toBeVisible();
    await expect(page.getByText("선택 공원")).toBeVisible();
  });

  test("잘못된 경도부터 고치게 하고 반경 최솟값은 이름 없는 대상으로 저장한다", async ({ page }) => {
    await installInertOpsLiveWebSocket(page);
    let saved = false;
    const target = makePoiTarget({ radius_km: 0.1, name: null });
    await routeListAndUpsert(page, {
      onGet: (route) => fulfillJson(route, makeListResponse(saved ? [target] : [])),
      onPut: async (route) => {
        expect(route.request().postDataJSON()).toMatchObject({ radius_km: 0.1, name: null });
        saved = true;
        await fulfillJson(route, makeUpsertResponse(target));
      },
    });
    await page.goto(path);
    await expect(page.getByText("1쪽 · 0건")).toBeVisible();
    await page.getByRole("textbox", { name: "대상 키" }).fill("  mock-target-1  ");
    await page.getByRole("textbox", { name: "이름" }).fill("  ");
    const lon = page.getByRole("textbox", { name: "경도" });
    const radius = page.getByRole("textbox", { name: "반경(km)" });
    const save = page.getByRole("button", { name: "저장" });
    await lon.fill("0");
    await radius.fill("0.09");
    await save.click();
    await expect(lon).toBeFocused();
    await lon.fill("126.978");
    await save.click();
    await expect(radius).toBeFocused();
    await expect(page.getByText("반경은 0.1 이상이어야 합니다.")).toBeVisible();
    await radius.fill("0.1");
    await save.click();
    await expect(page.getByText("mock-target-1", { exact: true })).toBeVisible();
    await expect(page.getByText("반경은 0.1 이상이어야 합니다.")).toHaveCount(0);
  });

  test("저장 거절 시 입력을 유지하고 직접 재시도한 뒤 오류와 빈 목록을 지운다", async ({ page }) => {
    await installInertOpsLiveWebSocket(page);
    const target = makePoiTarget({ name: "다시 등록" });
    let attempts = 0;
    await routeListAndUpsert(page, {
      onGet: (route) => fulfillJson(route, makeListResponse(attempts === 2 ? [target] : [])),
      onPut: async (route) => {
        attempts++;
        if (attempts === 1) return fulfillJson(route, { request_id: "poi-denied" }, 403);
        await fulfillJson(route, makeUpsertResponse(target));
      },
    });
    await page.goto(path);
    await expect(page.getByText("1쪽 · 0건")).toBeVisible();
    await page.getByRole("textbox", { name: "대상 키" }).fill("mock-target-1");
    const name = page.getByRole("textbox", { name: "이름" });
    await name.fill("다시 등록");
    const save = page.getByRole("button", { name: "저장" });
    await save.click();
    const alert = page.getByRole("alert").filter({ hasText: "저장:" });
    await expect(alert).toContainText("poi-denied");
    await expect(name).toHaveValue("다시 등록");
    expect(attempts).toBe(1);
    await save.click();
    await expect(page.getByRole("row", { name: /다시 등록/ })).toBeVisible();
    await expect(alert).toHaveCount(0);
  });
});
