import { expect, type Page, type Route, test } from "@playwright/test";

import type { components } from "../src/api/types";
import { bffApiPath } from "./bff-api-path";
import { installInertOpsLiveWebSocket } from "./ws-isolation";
import { expectCallTimeline, expectInboundCall, expectLogControls, expectMobileLogDetail } from "./ops-browser-test";
import { mockOpsDatasetCatalog } from "./ops-dataset-catalog-mock";

// 손으로 쓴 record shape 대신 **생성된 OpenAPI 스키마**에 바인딩한다(#308 리뷰).
// 백엔드 DTO가 바뀌면 mock factory가 타입 불일치로 컴파일 실패 → mock-실계약 drift 감지.
type OfflineUploadRecord = components["schemas"]["OfflineUploadRecord"];
type PoiCacheTargetRecord = components["schemas"]["PoiCacheTargetRecord"];
type CategoriesResponse = components["schemas"]["CategoriesResponse"];
type CategorySummary = components["schemas"]["CategorySummary"];
type BackupRecord = components["schemas"]["BackupRecord"];
type OpsLogsResponse = components["schemas"]["OpsEnvelope_OpsLogList_"];
type InboundCallsResponse = components["schemas"]["OpsEnvelope_InboundRequestList_"];

const MOCK_NOW = "2026-06-08T00:00:00.000Z";
const OFFLINE_UPLOAD_ID = "11111111-1111-4111-8111-111111111111";
const OFFLINE_VALIDATION_JOB_ID = "22222222-2222-4222-8222-222222222222";
const OFFLINE_LOAD_JOB_ID = "33333333-3333-4333-8333-333333333333";
// ADR-088 triple identity: offline upload 행도 provider_dataset_id + sync_scope +
// operation_key 셋으로 식별된다. operation_key는 화면에 노출되지 않으므로 e2e에서는
// 고정 mock 값을 쓴다(실서버 값은 API가 scope의 canonical operation에서 유도한다).
const OFFLINE_OPERATION_KEY = "e2e_offline_upload_job";
const OFFLINE_DAGSTER_RUN_ID = "dagster-run-offline-upload-001";
const POI_TARGET_ID = "44444444-4444-4444-8444-444444444444";
const MOCK_BACKUP_ID = "backup-20260608-000000";

function makeBackup(overrides: Partial<BackupRecord> = {}): BackupRecord {
  return {
    backup_id: MOCK_BACKUP_ID,
    byte_size: 1024,
    checksum_count: 3,
    components: { app_db: "ok", dagster_db: "ok" },
    created_at_utc: MOCK_NOW,
    databases: { app: "kor_travel_map", dagster: "kor_travel_map_dagster" },
    detail_url: `/v1/admin/backups/${MOCK_BACKUP_ID}`,
    manifest_status: "complete",
    mode: "cold",
    object_storage: {},
    path: `/var/backups/${MOCK_BACKUP_ID}`,
    ...overrides,
  };
}

function makeOfflineUpload(
  overrides: Partial<OfflineUploadRecord> = {},
): OfflineUploadRecord {
  return {
    byte_size: 46,
    checksum_sha256:
      "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    created_at: MOCK_NOW,
    created_by: "local-admin",
    detected_encoding: "utf-8",
    detected_format: "csv",
    load_job_id: null,
    load_url: `/v1/admin/offline-uploads/${OFFLINE_UPLOAD_ID}/load`,
    operation_key: OFFLINE_OPERATION_KEY,
    original_filename: "offline.csv",
    provider_dataset_id: 401,
    status: "uploaded",
    status_url: `/v1/admin/offline-uploads/${OFFLINE_UPLOAD_ID}`,
    storage_backend: "rustfs",
    storage_key: `offline-uploads/${OFFLINE_UPLOAD_ID}/offline.csv`,
    sync_scope: "default",
    updated_at: MOCK_NOW,
    upload_id: OFFLINE_UPLOAD_ID,
    validation_job_id: null,
    ...overrides,
  };
}

function makePoiTarget(
  overrides: Partial<PoiCacheTargetRecord> = {},
): PoiCacheTargetRecord {
  return {
    coord: { lon: 126.978, lat: 37.5665 },
    coord_key: "126.978000:37.566500",
    coord_precision_digits: 6,
    created_at: MOCK_NOW,
    deleted_at: null,
    entity_tag: `"${POI_TARGET_ID}:1"`,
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
    status_url: "/v1/admin/poi-cache-targets/external-app/mock-target-1",
    target_id: POI_TARGET_ID,
    target_key: "mock-target-1",
    update_enabled: true,
    updated_at: MOCK_NOW,
    ...overrides,
  };
}

function makeCategory(code: string, label: string): CategorySummary {
  return {
    code,
    db_active: null,
    db_feature_count: null,
    depth: 4,
    is_active: true,
    label,
    maki_icon: "marker",
    parent_code: code.slice(0, 6).padEnd(8, "0"),
    path: ["여행", "관광", label],
    sort_order: 1,
    tier1_code: "01",
    tier1_name: "여행",
    tier2_code: "0107",
    tier2_name: "관광",
    tier3_code: code.slice(0, 6),
    tier3_name: label,
    tier4_code: code,
    tier4_name: label,
  };
}

function categoriesResponse(): CategoriesResponse {
  return {
    data: {
      include_counts: false,
      items: [
        makeCategory("01070300", "관광지"),
        makeCategory("01070400", "문화시설"),
      ],
    },
    meta: { duration_ms: 1, request_id: "e2e-categories" },
  };
}

const MOCK_LOG_META = {
  duration_ms: 1,
  generated_at: "2026-06-08T09:00:00.000+09:00",
  page: { next_cursor: null, page_size: 100, total: 1 },
  request_id: "e2e-ops-logs",
} satisfies OpsLogsResponse["meta"];

const MOCK_SYSTEM_LOGS: OpsLogsResponse = {
  data: {
    items: [
      {
        app: "map",
        at: "2026-06-08T09:00:00.000+09:00",
        detail: { checkpoint: "admin-ops" },
        event: "mock.checkpoint",
        level: "INFO",
        log_id: "l_55555555555545558555555555555555",
        logger: "e2e",
        message: "mocked system log",
        request_id: "11111111-2222-4333-8444-555555555555",
        source: "system",
      },
    ],
  },
  meta: MOCK_LOG_META,
};

const INBOUND_REQUEST_ID = "66666666-6666-4666-8666-666666666666";
const MOCK_API_CALL_LOGS: InboundCallsResponse = {
  data: {
    items: [
      {
        at: "2026-06-08T09:00:00.000+09:00",
        duration_ms: 1,
        error_code: null,
        method: "GET",
        request_id: INBOUND_REQUEST_ID,
        request_log_id: "r_66666666666646668666666666666666",
        route: "/v1/ops/logs?key=private-query#private-fragment",
        actor: "private-actor",
        client: "private-client",
        status: 200,
      },
    ],
  },
  meta: MOCK_LOG_META,
};

async function mockCategories(page: Page) {
  await page.route("**/v1/categories**", async (route) => {
    const request = route.request();
    const apiPath = bffApiPath(request.url());
    if (request.method() === "GET" && apiPath === "/v1/categories") {
      await fulfillJson(route, categoriesResponse());
      return;
    }
    throw new Error(
      `Unhandled categories route: ${request.method()} ${apiPath}`,
    );
  });
}

async function mockOpsLogs(page: Page) {
  await page.route("**/api/proxy/v1/ops/capabilities", route => fulfillJson(route, {
    data: {
      ops_contract: 1, capabilities: ["overview", "datasets", "dagster", "calls", "logs", "live"],
      topics: ["log.tail"], actions: [],
    },
    meta: MOCK_LOG_META,
  }));
  await page.route("**/api/proxy/v1/ops/logs**", async (route) => {
    const request = route.request();
    const apiPath = bffApiPath(request.url());
    if (request.method() === "GET" && apiPath === "/v1/ops/logs") {
      await fulfillJson(route, MOCK_SYSTEM_LOGS);
      return;
    }
    throw new Error(`Unhandled system logs route: ${request.method()} ${apiPath}`);
  });
  await page.route("**/api/proxy/v1/ops/calls/inbound**", async (route) => {
    const request = route.request();
    const apiPath = bffApiPath(request.url());
    if (request.method() === "GET" && apiPath === "/v1/ops/calls/inbound") {
      await fulfillJson(route, MOCK_API_CALL_LOGS);
      return;
    }
    throw new Error(
      `Unhandled API call logs route: ${request.method()} ${apiPath}`,
    );
  });
  await page.route("**/api/proxy/v1/ops/timeline/" + INBOUND_REQUEST_ID, async (route) => {
    expect(route.request().method()).toBe("GET");
    await fulfillJson(route, {
      data: {
        request_id: INBOUND_REQUEST_ID,
        items: [{ app: "map", at: MOCK_LOG_META.generated_at, kind: "request", ref: INBOUND_REQUEST_ID, summary: "Map inbound trace" }],
      },
      meta: MOCK_LOG_META,
    });
  });
  await page.route("**/api/proxy/v1/ops/timeline/11111111-2222-4333-8444-555555555555", async (route) => {
    await fulfillJson(route, {
      data: {
        request_id: "11111111-2222-4333-8444-555555555555",
        items: [{ app: "map", at: "2026-06-08T09:00:00+09:00", kind: "log", ref: "log-1", summary: "mocked timeline log" }],
      },
      meta: MOCK_LOG_META,
    });
  });

}

async function fulfillJson(
  route: Route,
  body: unknown,
  status = 200,
  headers: Record<string, string> = {},
) {
  await route.fulfill({
    body: JSON.stringify(body),
    contentType: "application/json",
    headers,
    status,
  });
}

function isFrontendAsset(url: URL): boolean {
  return url.pathname.startsWith("/_next/") || url.pathname === "/favicon.ico";
}

async function mockOfflineUploadMutations(page: Page) {
  let upload = makeOfflineUpload();
  let uploads: OfflineUploadRecord[] = [];
  const requests = { create: 0, delete: 0, load: 0, preview: 0, validate: 0 };

  await page.route("**/admin/offline-uploads**", async (route) => {
    const request = route.request();
    if (request.resourceType() === "document") {
      await route.continue();
      return;
    }
    const url = new URL(request.url());
    if (
      isFrontendAsset(url) ||
      url.pathname === "/admin/offline-uploads" ||
      url.searchParams.has("_rsc")
    ) {
      await route.continue();
      return;
    }
    const apiPath = bffApiPath(request.url());
    const uploadPath = `/v1/admin/offline-uploads/${OFFLINE_UPLOAD_ID}`;

    if (request.method() === "GET" && apiPath === "/v1/admin/offline-uploads") {
      const status = url.searchParams.get("status");
      // 파라미터가 없으면 필터를 걸지 않는다. `Number(null)`은 0이고 0도
      // safe integer라, 예전 코드는 필터 미지정 시 provider_dataset_id===0인
      // 행만 남겨 목록을 항상 비웠다.
      const providerDatasetIdParam = url.searchParams.get(
        "provider_dataset_id",
      );
      const providerDatasetIdFilter =
        providerDatasetIdParam === null ? null : Number(providerDatasetIdParam);
      const items = uploads.filter(
        (item) =>
          (!status || item.status === status) &&
          (providerDatasetIdFilter === null ||
            item.provider_dataset_id === providerDatasetIdFilter),
      );
      await fulfillJson(route, {
        data: { items },
        meta: {
          duration_ms: 1,
          page: { page_size: 100, next_cursor: null, total: null },
          request_id: "e2e-offline-list",
        },
      });
      return;
    }

    if (
      request.method() === "POST" &&
      apiPath === "/v1/admin/offline-uploads"
    ) {
      requests.create += 1;
      expect(request.headers()["content-type"]).toContain(
        "multipart/form-data",
      );
      expect(request.postData()).toContain('name="provider_dataset_id"');
      expect(request.postData()).toContain("401");
      uploads = [upload];
      await fulfillJson(route, {
        data: upload,
        meta: {
          bucket: "kor-travel-map-uploads",
          content_type: "text/csv",
          duration_ms: 1,
          object_key: upload.storage_key,
        },
      });
      return;
    }

    if (request.method() === "GET" && apiPath === uploadPath) {
      await fulfillJson(route, { data: upload, meta: { duration_ms: 1 } });
      return;
    }

    if (request.method() === "DELETE" && apiPath === uploadPath) {
      requests.delete += 1;
      const deleted = upload;
      uploads = uploads.filter((item) => item.upload_id !== deleted.upload_id);
      await fulfillJson(route, {
        data: deleted,
        meta: { duration_ms: 1, request_id: "e2e-offline-delete" },
      });
      return;
    }

    if (request.method() === "GET" && apiPath === `${uploadPath}/preview`) {
      requests.preview += 1;
      await fulfillJson(route, {
        data: upload,
        meta: {
          bytes_read: upload.byte_size,
          checksum_sha256_actual: upload.checksum_sha256,
          delimiter: ",",
          duration_ms: 1,
          encoding: "utf-8",
          headers: ["name", "lon", "lat"],
          parsed_format: "csv",
          rows_sampled: 1,
          rows_total: 1,
          sample_rows: [
            { name: "Seoul Test POI", lon: "126.978", lat: "37.5665" },
          ],
        },
      });
      return;
    }

    if (request.method() === "POST" && apiPath === `${uploadPath}/validate`) {
      requests.validate += 1;
      expect(request.postData()).toContain("column_mapping");
      upload = {
        ...upload,
        status: "validated",
        updated_at: "2026-06-08T00:01:00.000Z",
        validation_job_id: OFFLINE_VALIDATION_JOB_ID,
      };
      uploads = [upload];
      await fulfillJson(route, {
        data: upload,
        meta: {
          bytes_read: upload.byte_size,
          checksum_sha256_actual: upload.checksum_sha256,
          column_mapping: {
            address: "address",
            bjd_code: "bjd_code",
            category: "category",
            default_category: "02020101",
            default_marker_color: "P-01",
            default_marker_icon: "marker",
            default_place_kind: "offline_upload",
            lat: "lat",
            lon: "lon",
            name: "name",
            source_id: "source_id",
          },
          delimiter: ",",
          duration_ms: 1,
          encoding: "utf-8",
          error_rows: 0,
          headers: ["name", "lon", "lat"],
          issues: [],
          job_id: OFFLINE_VALIDATION_JOB_ID,
          job_status: "done",
          parsed_format: "csv",
          rows_sampled: 1,
          rows_total: 1,
          sample_rows: [
            { name: "Seoul Test POI", lon: "126.978", lat: "37.5665" },
          ],
          valid_rows: 1,
        },
      });
      return;
    }

    if (request.method() === "GET" && apiPath === `${uploadPath}/validation`) {
      await fulfillJson(route, {
        data: upload,
        meta: {
          bytes_read: upload.byte_size,
          checksum_sha256_actual: upload.checksum_sha256,
          column_mapping: {
            lat: "lat",
            lon: "lon",
            name: "name",
          },
          delimiter: ",",
          duration_ms: 1,
          encoding: "utf-8",
          error_rows: 0,
          headers: ["name", "lon", "lat"],
          issues: [],
          job_id: OFFLINE_VALIDATION_JOB_ID,
          job_status: "done",
          parsed_format: "csv",
          rows_sampled: 1,
          rows_total: 1,
          sample_rows: [
            { name: "Seoul Test POI", lon: "126.978", lat: "37.5665" },
          ],
          valid_rows: 1,
        },
      });
      return;
    }

    if (request.method() === "POST" && apiPath === `${uploadPath}/load`) {
      requests.load += 1;
      upload = {
        ...upload,
        load_job_id: OFFLINE_LOAD_JOB_ID,
        status: "loading",
        updated_at: "2026-06-08T00:02:00.000Z",
      };
      uploads = [upload];
      await fulfillJson(route, {
        data: upload,
        meta: {
          dagster_run_id: OFFLINE_DAGSTER_RUN_ID,
          dagster_status: "STARTED",
          duration_ms: 1,
        },
      });
      return;
    }

    throw new Error(
      `Unhandled offline upload route: ${request.method()} ${apiPath}`,
    );
  });

  return requests;
}

async function mockPoiCacheTargetMutations(page: Page) {
  let targets: PoiCacheTargetRecord[] = [];
  const requests = { delete: 0, nearby: 0, upsert: 0 };

  await page.route("**/admin/poi-cache-targets**", async (route) => {
    const request = route.request();
    if (request.resourceType() === "document") {
      await route.continue();
      return;
    }
    const url = new URL(request.url());
    if (
      isFrontendAsset(url) ||
      url.pathname === "/admin/poi-cache-targets" ||
      url.searchParams.has("_rsc")
    ) {
      await route.continue();
      return;
    }
    const apiPath = bffApiPath(request.url());
    const targetPath = "/v1/admin/poi-cache-targets/external-app/mock-target-1";

    if (
      request.method() === "GET" &&
      apiPath === "/v1/admin/poi-cache-targets"
    ) {
      await fulfillJson(route, {
        data: { items: targets },
        meta: {
          duration_ms: 1,
          page: { page_size: 100, next_cursor: null, total: null },
          request_id: "e2e-poi-target-list",
        },
      });
      return;
    }

    if (request.method() === "PUT" && apiPath === targetPath) {
      requests.upsert += 1;
      expect(request.postDataJSON()).toMatchObject({
        coord: { lon: 126.978, lat: 37.5665 },
        name: "Mock target",
        on_conflict: "move",
        radius_km: 5,
        scope_mode: "center_radius",
      });
      const target = makePoiTarget();
      targets = [target];
      await fulfillJson(route, {
        data: target,
        meta: { live_seq: "41",
            ledger_id: "e2e-ledger", duration_ms: 1 },
      });
      return;
    }

    if (request.method() === "DELETE" && apiPath === targetPath) {
      requests.delete += 1;
      expect(request.headers()["if-match"]).toBe(
        '"44444444-4444-4444-8444-444444444444:1"',
      );
      targets = [];
      await fulfillJson(route, {
        data: makePoiTarget({
          deleted_at: "2026-06-08T00:03:00.000Z",
          entity_tag: `"${POI_TARGET_ID}:2"`,
          update_enabled: false,
          updated_at: "2026-06-08T00:03:00.000Z",
        }),
        meta: { live_seq: "42",
            ledger_id: "e2e-ledger", duration_ms: 1 },
      });
      return;
    }

    throw new Error(
      `Unhandled POI cache target route: ${request.method()} ${apiPath}`,
    );
  });

  await page.route("**/v1/features/nearby/by-target**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const apiPath = bffApiPath(request.url());
    if (
      request.method() !== "GET" ||
      apiPath !== "/v1/features/nearby/by-target"
    ) {
      throw new Error(
        `Unhandled nearby-by-target route: ${request.method()} ${apiPath}`,
      );
    }
    requests.nearby += 1;
    expect(url.searchParams.get("external_system")).toBe("external-app");
    expect(url.searchParams.get("target_key")).toBe("mock-target-1");
    await fulfillJson(route, {
      data: {
        items: [
          {
            category: "02020101",
            distance_m: 42.5,
            feature_id: "mock-provider::mock-dataset::nearby-1",
            kind: "place",
            lat: 37.5667,
            lon: 126.9782,
            name: "Mock nearby feature",
            status: "active",
          },
        ],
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
        request_id: "e2e-nearby-target",
      },
    });
  });

  return requests;
}

async function mockBackupOperations(page: Page) {
  const requests = { create: 0 };

  await page.route("**/v1/admin/backups**", async (route) => {
    const request = route.request();
    const apiPath = bffApiPath(request.url());

    if (request.method() === "GET" && apiPath === "/v1/admin/backups") {
      await fulfillJson(route, {
        data: {
          backup_root: "/var/backups",
          command_enabled: false,
          items: [makeBackup()],
        },
        meta: { duration_ms: 1, request_id: "e2e-backup-list" },
      });
      return;
    }

    if (request.method() === "POST" && apiPath === "/v1/admin/backups") {
      requests.create += 1;
      await fulfillJson(route, {
        data: {
          backup_id: MOCK_BACKUP_ID,
          message: "backup command planned",
          operation: "backup",
          status: "planned",
        },
        meta: { duration_ms: 1 },
      });
      return;
    }

    if (request.method() === "GET" && apiPath === "/v1/admin/backups/history") {
      // Manager DB 백업 이력 — root 미설정(기본). 이력 표는 그려지지 않는다.
      await fulfillJson(route, {
        data: {
          configured: false,
          roles: ["map_app", "map_dagster"],
          expected_interval_hours: null,
          items: [],
        },
        meta: { duration_ms: 1, request_id: "e2e-db-backup-history" },
      });
      return;
    }

    throw new Error(`Unhandled backups route: ${request.method()} ${apiPath}`);
  });

  return requests;
}

/**
 * 신규 admin/ops 화면 smoke.
 * API 결과 행 수보다 운영자가 사용할 표면(제목, 필터, 폼, 표)을 우선 검증한다.
 */
test.describe("admin/ops pages", () => {
  test.beforeEach(async ({ page }) => {
    await mockCategories(page);
    await mockOpsDatasetCatalog(page);
    await mockOpsLogs(page);
  });

  test("/v1/admin/features", async ({ page }) => {
    await page.goto("/admin/features");

    await expect(
      page.getByRole("heading", { level: 1, name: "Feature 목록" }),
    ).toBeVisible();
    await expect(page.getByRole("searchbox", { name: "검색", exact: true })).toBeVisible();
    await expect(page.getByRole("combobox", { name: "종류", exact: true })).toBeVisible();
    await expect(page.getByRole("combobox", { name: "수명", exact: true })).toBeVisible();
    await expect(page.getByRole("combobox", { name: "공개", exact: true })).toBeVisible();
    await expect(page.getByRole("combobox", { name: "품질", exact: true })).toBeVisible();
    await expect(page.getByRole("combobox", { name: "이슈", exact: true })).toBeVisible();
    await expect(page.getByRole("combobox", { name: "정렬", exact: true })).toBeVisible();
    await expect(page.getByRole("combobox", { name: "페이지 크기", exact: true })).toBeVisible();
    for (const column of [
      "Feature 이름",
      "종류/상태",
      "제공자",
      "이슈",
      "좌표/주소",
      "수정",
      "작업",
    ]) {
      await expect(
        page.getByRole("columnheader", { name: column, exact: true }),
      ).toBeVisible();
    }
    await expect(page.getByText("table에서 feature를 선택하면")).toBeVisible();
  });

  test("/v1/admin/issues", async ({ page }) => {
    await page.goto("/admin/issues");

    await expect(
      page.getByRole("heading", { level: 1, name: "이슈" }),
    ).toBeVisible();
    await expect(page.getByLabel("이슈 검색")).toBeVisible();
    await expect(page.getByLabel("이슈 상태 필터")).toBeVisible();
    await expect(page.getByLabel("이슈 심각도 필터")).toBeVisible();
    await expect(page.getByRole("combobox", { name: "페이지 크기", exact: true })).toBeVisible();
    await expect(page.getByLabel("이슈 유형", { exact: true })).toBeVisible();
    await expect(page.getByRole("spinbutton", { name: "provider dataset ID", exact: true })).toBeVisible();
    await expect(page.getByLabel("bbox")).toBeVisible();
    for (const column of [
      "이슈",
      "심각도",
      "상태",
      "제공자",
      "메시지",
      "Feature 이름",
      "감지",
      "작업",
    ]) {
      await expect(
        page.getByRole("columnheader", { name: column }),
      ).toBeVisible();
    }
    // 라이브 backend 직격 spec(#409) — 첫 행 type에 의존하지 않도록 manual
    // override(주소/좌표 보정) 대상 type으로 필터를 먼저 적용해 행을 고정한다.
    // (`missing_address`: docs/debug-ui-admin-workflows.md §issue type 표 —
    // "manual address 입력"으로 처리하는 정본 type.)
    await page.getByLabel("이슈 유형", { exact: true }).fill("missing_address");

    const emptyRow = page.getByRole("row", { name: /issue가 없습니다/ });
    const addressIssueRow = page
      .getByRole("row", { name: /missing_address/ })
      .first();
    // 목록 쿼리가 끝나기 전 isVisible()이 false로 떨어져 빈 목록 분기를
    // 건너뛰는 race를 막는다 — 빈 행 또는 대상 행이 렌더될 때까지 대기.
    await expect(emptyRow.or(addressIssueRow)).toBeVisible();
    if (await emptyRow.isVisible()) {
      // 해당 type 미적재 — 폼 단언은 skip하고 placeholder만 확인.
      await expect(page.getByText("table에서 issue를 선택하면")).toBeVisible();
      return;
    }

    await addressIssueRow.click();
    const addressJson = page.getByLabel("address JSON");
    await expect(addressJson).toBeVisible();
    await expect(page.getByLabel("manual lon")).toBeVisible();
    await expect(page.getByLabel("manual lat")).toBeVisible();

    // T-218b-3: 빈 입력으로 manual override → 클라이언트 검증 에러 + 포커스(서버 미호출).
    await page.getByRole("button", { name: "manual override" }).click();
    await expect(
      page.getByText("address JSON 또는 lon/lat 중 하나는 필요합니다."),
    ).toBeVisible();
    await expect(addressJson).toHaveAttribute("aria-invalid", "true");
    await expect(addressJson).toBeFocused();
  });

  test("/v1/ops/consistency", async ({ page }) => {
    await page.goto("/ops/consistency");

    await expect(
      page.getByRole("heading", { level: 1, name: "정합성 점검" }),
    ).toBeVisible();
    await expect(page.getByText("열린 이슈")).toBeVisible();
    await expect(page.getByText("점검 보고서")).toBeVisible();
    await expect(page.getByText("정합성 이슈", { exact: true })).toBeVisible();
    await expect(page.getByRole("combobox", { name: "상태", exact: true })).toBeVisible();
  });

  for (const width of [390, 1440]) {
    test("인바운드 요청 JSON과 같은 요청의 타임라인 " + width, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.goto("/ops/logs");
      await page.getByRole("tab", { name: "API 호출", exact: true }).click();
      const href = "/ops/logs/request/" + INBOUND_REQUEST_ID;
      const link = await expectInboundCall(page, {
        requestId: INBOUND_REQUEST_ID,
        href,
        expected: "/v1/ops/logs",
        forbidden: /private-(query|fragment|actor|client)/,
      });
      await expectCallTimeline(page, link, href, "Map inbound trace");
    });
  }

  test("호출 읽기만 가능하면 로그 메뉴와 직접 조회를 차단한다", async ({ page }) => {
    const restricted: string[] = [];
    page.on("request", request => {
      const path = new URL(request.url()).pathname;
      if (/\/api\/proxy\/v1\/ops\/(logs|timeline)(\/|$)/.test(path)) restricted.push(path);
    });
    await page.route("**/api/proxy/v1/ops/capabilities", route => fulfillJson(route, {
      data: { ops_contract: 1, capabilities: ["calls"], topics: [], actions: [] },
      meta: MOCK_LOG_META,
    }));
    await page.goto("/ops/logs?tab=api");
    await expect(page.getByRole("table", { name: "인바운드 요청" })).toBeVisible();
    await expect(page.locator('a[href="/ops/logs"], a[href^="/ops/logs/request/"]')).toHaveCount(0);
    await page.goto("/ops/logs/request/" + INBOUND_REQUEST_ID);
    await expect(page.getByText("로그 조회 권한이 없습니다.")).toBeVisible();
    expect(restricted).toEqual([]);
  });

  test("/v1/ops/logs", async ({ page }) => {
    await page.goto("/ops/logs");

    await expect(
      page.getByRole("heading", { level: 1, name: "로그·요청 타임라인" }),
    ).toBeVisible();
    const consoleRow = page.locator('[data-slot="ops-log-row"]').first();
    await page.getByLabel("로그 검색", { exact: true }).fill("mock.checkpoint");
    await expect(consoleRow).toContainText("mocked system log");
    await page.setViewportSize({ width: 320, height: 800 });
    await expectLogControls(page);
    await consoleRow.focus();
    await consoleRow.press("Enter");
    const detail = await expectMobileLogDetail(page);
    await expect(detail.getByText("mocked timeline log")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(consoleRow).toBeFocused();
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.getByRole("tab", { name: "실시간 로그" }).click();
    await expect(page.getByLabel("쪽 크기")).toBeVisible();
    await expect(page.getByRole("tab", { name: "시스템", exact: true })).toBeVisible();
    await expect(page.getByLabel("검색", { exact: true })).toBeVisible();
    await expect(page.getByLabel("최소 수준")).toBeVisible();
    const systemLogTable = page.getByRole("table", { name: "로그 표" });
    await expect(systemLogTable.getByText("mocked system log")).toBeVisible();
    for (const column of ["시각", "수준", "위치", "메시지", "요청"]) {
      await expect(systemLogTable.getByRole("columnheader", { name: column })).toBeVisible();
    }

    await page.getByRole("tab", { name: "API 호출", exact: true }).click();
    await expect(page.getByRole("textbox", { name: "방식", exact: true })).toBeVisible();
    await expect(page.getByRole("textbox", { name: "경로", exact: true })).toBeVisible();
    await expect(page.getByRole("textbox", { name: "최소 상태 코드", exact: true })).toBeVisible();
    const apiLogTable = page.getByRole("table", { name: "인바운드 요청" });
    await expect(apiLogTable.getByText("GET /v1/ops/logs")).toBeVisible();

    await page.getByLabel("요청 번호", { exact: true }).fill("11111111-2222-4333-8444-555555555555");
    await page.getByRole("button", { name: "타임라인 보기" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "요청 타임라인" })).toBeVisible();
    await expect(page.getByText("mocked timeline log")).toBeVisible();
  });

  test("시스템 로그가 원장 재설정 뒤 첫 쪽의 cursor로 폴링을 재개한다", async ({ page }) => {
    const ledger = "3da03a0b-5aae-4575-a040-07fdc3bcf028";
    const subscribed: string[] = [];
    let resetDelivered = false;
    let olderPages = 0;
    let releaseReset = () => {};
    const canReset = new Promise<void>((resolve) => { releaseReset = resolve; });
    await page.route("**/api/ops/live-ticket", (route) =>
      fulfillJson(route, { live_disabled: true }),
    );
    await page.route("**/api/proxy/v1/ops/logs**", async (route) => {
      if (new URL(route.request().url()).searchParams.has("cursor")) {
        olderPages += 1;
        await fulfillJson(route, { ...MOCK_SYSTEM_LOGS, meta: MOCK_LOG_META });
        return;
      }
      await fulfillJson(route, {
        ...MOCK_SYSTEM_LOGS,
        meta: {
          ...MOCK_LOG_META,
          ledger_id: ledger,
          live_cursor: resetDelivered ? "9" : "7",
          page: { ...MOCK_LOG_META.page, next_cursor: "next" },
        },
      });
    });
    await page.route("**/api/proxy/v1/ops/live/events**", async (route) => {
      const param = new URL(route.request().url()).searchParams.get("subs") ?? "";
      const [sub] = JSON.parse(Buffer.from(param, "base64url").toString("utf8")) as
        { sub_id: string; topic: string; since: string }[];
      expect(sub?.topic).toBe("log.tail");
      subscribed.push(sub!.since);
      const reset = sub?.since === "7" && !resetDelivered;
      if (reset) {
        await canReset;
        resetDelivered = true;
      }
      await fulfillJson(route, {
        data: {
          ledger_id: ledger,
          events: [],
          resets: reset ? [{ sub_id: sub!.sub_id, reason: "window_exceeded" }] : [],
          delivered_through: {},
        },
      });
    });

    try {
      await page.goto("/ops/logs?tab=system");
      await expect.poll(() => subscribed).toContain("7");
      await page.getByRole("button", { name: "다음", exact: true }).click();
      await expect.poll(() => olderPages).toBe(1);
      releaseReset();
      await expect.poll(() => subscribed).toContain("9");
      await expect(page.getByRole("button", { name: "처음", exact: true })).toBeDisabled();
    } finally {
      releaseReset();
    }
  });

  test("/v1/admin/features/dedup-reviews", async ({ page }) => {
    await page.goto("/admin/features/dedup-reviews");

    await expect(
      page.getByRole("heading", { level: 1, name: "중복 검토" }),
    ).toBeVisible();
    await expect(page.getByRole("combobox", { name: "상태", exact: true })).toBeVisible();
    for (const column of [
      "리뷰",
      "점수",
      "거리",
      "후보 A",
      "후보 B",
      "상태",
      "생성",
      "작업",
    ]) {
      await expect(
        page.getByRole("columnheader", { name: column }),
      ).toBeVisible();
    }
  });

  test("/v1/admin/features/enrichment-reviews", async ({ page }) => {
    await page.goto("/admin/features/enrichment-reviews");

    await expect(
      page.getByRole("heading", { level: 1, name: "보강 검토" }),
    ).toBeVisible();
    await expect(page.getByRole("combobox", { name: "상태", exact: true })).toBeVisible();
    for (const column of [
      "리뷰",
      "점수",
      "거리",
      "1차 (datagokr)",
      "2차 (visitkorea)",
      "상태",
      "생성",
      "작업",
    ]) {
      await expect(
        page.getByRole("columnheader", { name: column }),
      ).toBeVisible();
    }
    // cursor 기반 목록은 상/하단에 "다음"만 노출한다.
    await expect(page.getByLabel("이전 페이지")).toHaveCount(0);
    await expect(page.getByLabel("다음 페이지")).toHaveCount(2);
    await expect(page.getByLabel("마지막 페이지")).toHaveCount(0);
  });

  test("/v1/admin/poi-cache-targets", async ({ page }) => {
    await page.goto("/admin/poi-cache-targets");

    await expect(
      page.getByRole("heading", { level: 1, name: "POI 캐시 대상" }),
    ).toBeVisible();
    await expect(page.getByText("대상 추가·수정")).toBeVisible();
    for (const label of [
      "외부 시스템",
      "대상 키",
      "이름",
      "경도",
      "위도",
      "반경(km)",
    ]) {
      await expect(page.getByLabel(label)).toBeVisible();
    }
    await expect(page.getByLabel("대상 범위")).toBeVisible();
    await expect(page.getByText("주변 Feature", { exact: true })).toBeVisible();
  });

  test("/v1/admin/poi-cache-targets mutation flow", async ({ page }) => {
    // 삭제 단추는 관리자에게만 보인다.
    await installInertOpsLiveWebSocket(page);
    const requests = await mockPoiCacheTargetMutations(page);

    await page.goto("/admin/poi-cache-targets");
    await page.getByLabel("대상 키").fill("mock-target-1");
    await page.getByLabel("이름").fill("Mock target");
    await page.getByRole("button", { name: "저장" }).click();

    await expect.poll(() => requests.upsert).toBe(1);
    const targetRow = page.getByRole("row", { name: /Mock target/ });
    await expect(targetRow).toBeVisible();

    await targetRow.click();
    await expect(page.getByText("Mock nearby feature")).toBeVisible();
    await expect.poll(() => requests.nearby).toBeGreaterThanOrEqual(1);

    await targetRow.getByRole("button", { name: "삭제" }).click();
    const confirmDialog = page.getByRole("alertdialog", {
      name: "'mock-target-1' 대상을 삭제할까요?",
    });
    await expect(confirmDialog).toBeVisible();
    await confirmDialog
      .getByRole("button", { name: "삭제", exact: true })
      .click();
    await expect.poll(() => requests.delete).toBe(1);
    await expect(page.getByRole("row", { name: /Mock target/ })).toHaveCount(0);
    await expect(page.getByText("target을 선택하세요")).toBeVisible();
  });

  test("/v1/admin/poi-cache-targets validation (T-218b a11y)", async ({
    page,
  }) => {
    const requests = await mockPoiCacheTargetMutations(page);

    await page.goto("/admin/poi-cache-targets");

    // target_key가 비어있는 상태로 저장 → 클라이언트 검증 에러(서버 미호출).
    await page.getByRole("button", { name: "저장" }).click();

    const targetKey = page.getByLabel("대상 키");
    await expect(targetKey).toHaveAttribute("aria-invalid", "true");
    await expect(targetKey).toBeFocused();
    await expect(page.getByText("대상 키를 입력하세요.")).toBeVisible();
    expect(requests.upsert).toBe(0);

    // 채우면 에러가 사라지고 정상 제출.
    await targetKey.fill("mock-target-1");
    await page.getByLabel("이름").fill("Mock target");
    await page.getByRole("button", { name: "저장" }).click();
    await expect.poll(() => requests.upsert).toBe(1);
    await expect(targetKey).not.toHaveAttribute("aria-invalid", "true");
    await expect(page.getByText("대상 키를 입력하세요.")).toHaveCount(0);
  });

  test("/v1/admin/offline-uploads", async ({ page }) => {
    await page.goto("/admin/offline-uploads");

    await expect(
      page.getByRole("heading", { level: 1, name: "오프라인 업로드" }),
    ).toBeVisible();
    await expect(page.getByText("파일 업로드")).toBeVisible();
    await expect(page.getByTestId("offline-upload-file-input")).toBeVisible();
    for (const label of ["provider dataset ID", "sync scope"]) {
      await expect(page.getByLabel(label, { exact: true })).toBeVisible();
    }
    await expect(page.getByRole("button", { name: "업로드" })).toBeDisabled();
    await expect(page.getByText("CSV/TSV 업로드를 선택하면")).toBeVisible();
    await expect(page.getByRole("combobox", { name: "상태", exact: true })).toBeVisible();
    await expect(page.getByRole("spinbutton", { name: "provider dataset ID 목록 필터", exact: true })).toBeVisible();
    for (const column of [
      "업로드",
      "상태",
      "형식",
      "제공자 데이터셋",
      "파일",
      "크기",
      "수정",
      "작업",
    ]) {
      await expect(
        page.getByRole("columnheader", { name: column }),
      ).toBeVisible();
    }
  });

  test("/v1/admin/offline-uploads mutation flow", async ({ page }) => {
    // 삭제 단추는 관리자에게만 보인다.
    await installInertOpsLiveWebSocket(page);
    const requests = await mockOfflineUploadMutations(page);

    await page.goto("/admin/offline-uploads");
    await page.getByTestId("offline-upload-file-input").setInputFiles({
      buffer: Buffer.from("name,lon,lat\nSeoul Test POI,126.978,37.5665\n"),
      mimeType: "text/csv",
      name: "offline.csv",
    });
    // exact가 없으면 "provider dataset ID 목록 필터"까지 잡혀 strict
    // mode 위반이 난다. 업로드 대상은 triple이므로 scope도 함께 고른다.
    await page.getByLabel("provider dataset ID", { exact: true }).fill("401");
    await page.getByLabel("sync scope", { exact: true }).fill("default");
    await page.getByRole("button", { name: "업로드" }).click();

    await expect.poll(() => requests.create).toBe(1);
    await expect(page.getByText("업로드 완료")).toBeVisible();
    await expect(page.getByText("Seoul Test POI")).toBeVisible();
    await expect.poll(() => requests.preview).toBeGreaterThanOrEqual(1);

    await page.getByTestId("offline-upload-validate").click();
    await expect.poll(() => requests.validate).toBe(1);
    await expect(page.getByText("1행 통과 / 0행 오류")).toBeVisible();

    await page.getByRole("combobox", { name: "상태", exact: true }).selectOption("validated");
    const loadButton = page.getByTestId("offline-upload-load");
    await expect(loadButton).toBeEnabled();
    await loadButton.click();

    await expect.poll(() => requests.load).toBe(1);
    const launchAlert = page
      .getByRole("status")
      .filter({ hasText: "Dagster 적재를 실행했습니다" });
    await expect(launchAlert).toBeVisible();
    await expect(launchAlert).toContainText("시작됨");

    // 진행 중(loading) row는 삭제 버튼이 비활성 (#397 가드 UI)
    await page.getByRole("combobox", { name: "상태", exact: true }).selectOption("loading");
    await expect(page.getByTestId("offline-upload-delete")).toBeDisabled();
  });

  test("/v1/admin/offline-uploads delete flow (#397)", async ({ page }) => {
    // 삭제 단추는 관리자에게만 보인다.
    await installInertOpsLiveWebSocket(page);
    const requests = await mockOfflineUploadMutations(page);

    await page.goto("/admin/offline-uploads");
    await page.getByTestId("offline-upload-file-input").setInputFiles({
      buffer: Buffer.from("name,lon,lat\nSeoul Test POI,126.978,37.5665\n"),
      mimeType: "text/csv",
      name: "offline.csv",
    });
    // exact가 없으면 "provider dataset ID 목록 필터"까지 잡혀 strict
    // mode 위반이 난다. 업로드 대상은 triple이므로 scope도 함께 고른다.
    await page.getByLabel("provider dataset ID", { exact: true }).fill("401");
    await page.getByLabel("sync scope", { exact: true }).fill("default");
    await page.getByRole("button", { name: "업로드" }).click();
    await expect.poll(() => requests.create).toBe(1);
    await expect(page.getByTestId("offline-upload-row")).toBeVisible();

    // 좀비 업로드 정리: row 삭제 → 목록에서 사라지고 같은 파일 재업로드 가능
    await page.getByTestId("offline-upload-delete").click();
    const dialog = page.getByRole("alertdialog", { name: "올린 파일을 삭제할까요?" });
    await expect(dialog).toContainText("offline.csv");
    await expect(dialog).toContainText("되돌릴 수 없습니다");
    // 취소하면 지우지 않는다.
    await dialog.getByRole("button", { name: "취소" }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByTestId("offline-upload-row")).toBeVisible();
    expect(requests.delete).toBe(0);

    await page.getByTestId("offline-upload-delete").click();
    await dialog.getByRole("button", { name: "삭제", exact: true }).click();
    await expect.poll(() => requests.delete).toBe(1);
    await expect(page.getByText("업로드 삭제됨")).toBeVisible();
    await expect(page.getByText("올린 파일이 없습니다.")).toBeVisible();

    await page.getByTestId("offline-upload-file-input").setInputFiles({
      buffer: Buffer.from("name,lon,lat\nSeoul Test POI,126.978,37.5665\n"),
      mimeType: "text/csv",
      name: "offline.csv",
    });
    // exact가 없으면 "provider dataset ID 목록 필터"까지 잡혀 strict
    // mode 위반이 난다. 업로드 대상은 triple이므로 scope도 함께 고른다.
    await page.getByLabel("provider dataset ID", { exact: true }).fill("401");
    await page.getByLabel("sync scope", { exact: true }).fill("default");
    await page.getByRole("button", { name: "업로드" }).click();
    await expect.poll(() => requests.create).toBe(2);
    await expect(page.getByTestId("offline-upload-row")).toBeVisible();
  });

  test("/v1/admin/backups", async ({ page }) => {
    await mockBackupOperations(page);

    await page.goto("/admin/backups");

    await expect(
      page.getByRole("heading", { level: 1, name: "백업" }),
    ).toBeVisible();
    // standalone 백업 목록은 공용 BackupHistoryTable(caption "백업 목록")이다 — 아래 Manager DB 이력 표의
    // "생성 시각"과 섞이지 않게 표로 좁힌다.
    const backupTable = page.getByRole("table", { name: "백업 목록" });
    for (const column of ["백업 ID", "생성", "상태", "크기"]) {
      await expect(
        backupTable.getByRole("columnheader", { name: column, exact: true }),
      ).toBeVisible();
    }
    // 목록 + manifest 상세(선택 없음 시 첫 행을 detail로 노출)
    await expect(page.getByText("1 artifacts")).toBeVisible();
    await expect(page.getByText(MOCK_BACKUP_ID).first()).toBeVisible();
  });

  test("/v1/admin/backups backup-only operation", async ({ page }) => {
    const requests = await mockBackupOperations(page);

    await page.goto("/admin/backups");
    await expect(
      page.getByRole("row", { name: new RegExp(MOCK_BACKUP_ID.slice(0, 12)) }),
    ).toBeVisible();

    // 백업 command plan 생성
    await page.getByRole("button", { name: "백업", exact: true }).click();
    await expect.poll(() => requests.create).toBe(1);
    await expect(page.getByText("backup command planned")).toBeVisible();
    // T-218e: 성공 결과는 polite live region(role=status)으로 안내된다.
    await expect(
      page.getByRole("status").filter({ hasText: "backup command planned" }),
    ).toBeVisible();

    await expect(page.getByRole("button", { name: "Restore" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Swap" })).toHaveCount(0);
  });
});
