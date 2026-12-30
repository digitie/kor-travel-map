import { expect, type Route, test } from "@playwright/test";

import type { components } from "../src/api/types";
import { bffApiPath } from "./bff-api-path";

/**
 * `/admin/files` 관리 파일 레지스트리 — route-mocked smoke spec (개편 D).
 *
 * 모든 mock body는 생성 OpenAPI 타입(components["schemas"][...])에 바인딩 →
 * 백엔드 DTO drift 시 컴파일 실패로 mock-실계약 drift를 잡는다.
 *
 * `**​/v1/admin/files**` glob으로 목록/요약/상세/이벤트/재스캔을 가로채고
 * normalized API path + method로 분기한다.
 *
 * 목록 조회와 재시도도 같은 mock 경계 안에서 검증한다.
 */

type Meta = components["schemas"]["Meta"];
type ManagedFileModel = components["schemas"]["ManagedFileModel"];
type ManagedFileListResponse = components["schemas"]["ManagedFileListResponse"];
type ManagedFileSummaryResponse =
  components["schemas"]["ManagedFileSummaryResponse"];
type ManagedFileDetailResponse =
  components["schemas"]["ManagedFileDetailResponse"];
type ManagedFileRescanResponse =
  components["schemas"]["ManagedFileRescanResponse"];

const NOW = "2026-07-05T00:00:00.000Z";

async function fulfillJson(route: Route, body: unknown, status = 200) {
  await route.fulfill({
    body: JSON.stringify(body),
    contentType: "application/json",
    status,
  });
}

function makeMeta(overrides: Partial<Meta> = {}): Meta {
  return {
    request_id: "e2e-files",
    duration_ms: 1,
    ...overrides,
  };
}

function makeFile(overrides: Partial<ManagedFileModel> = {}): ManagedFileModel {
  return {
    file_id: 1,
    storage_backend: "s3",
    location: "offline_uploads",
    path: "offline/uploads/festival-2026.csv",
    is_directory: false,
    kind: "upload",
    provider: "python-visitkorea-api",
    provider_dataset_id: 501,
    dataset_key: "festival",
    status: "active",
    orphan_reason: null,
    registered_by: "hook",
    byte_size: 20480,
    checksum_sha256: "abc123def456abc123def456abc123def456abc123def456",
    upload_id: "upload-77",
    origin_import_job_id: "job-a",
    origin_dagster_run_id: null,
    downloaded_at: NOW,
    last_loaded_at: NOW,
    last_seen_at: NOW,
    deleted_at: null,
    meta: { columns: 12, sync_scope: "default" },
    created_at: NOW,
    updated_at: NOW,
    ...overrides,
  };
}

function makeList(items: ManagedFileModel[]): ManagedFileListResponse {
  return {
    data: items,
    meta: makeMeta({
      page: { page_size: 50, total: items.length, next_cursor: null },
    }),
  };
}

function makeSummary(): ManagedFileSummaryResponse {
  return {
    data: {
      by_kind: [{ key: "upload", count: 1, byte_size: 20480, last_seen_at: NOW }],
      by_status: [{ key: "active", count: 1, byte_size: null, last_seen_at: NOW }],
      by_location: [
        { key: "offline_uploads", count: 1, byte_size: null, last_seen_at: NOW },
      ],
    },
    meta: makeMeta(),
  };
}

function makeDetail(file: ManagedFileModel): ManagedFileDetailResponse {
  return {
    data: {
      file,
      links: [
        {
          rel: "import-job",
          label: "파이프라인 작업",
          href: "/ops/pipeline?execution=import_job%3Ajob-a",
        },
        {
          rel: "offline-upload",
          label: "오프라인 업로드",
          href: "/admin/offline-uploads/upload-77",
        },
      ],
      events: [
        {
          event_id: 10,
          file_id: file.file_id,
          event_kind: "downloaded",
          occurred_at: NOW,
          import_job_id: "job-a",
          dagster_run_id: null,
          actor: "hook:offline_upload",
          detail: {},
        },
        {
          event_id: 11,
          file_id: file.file_id,
          event_kind: "loaded",
          occurred_at: NOW,
          import_job_id: "job-a",
          dagster_run_id: null,
          actor: "hook:offline_upload",
          detail: {},
        },
      ],
    },
    meta: makeMeta(),
  };
}

function makeRescan(): ManagedFileRescanResponse {
  return {
    data: {
      results: [
        {
          location: "backup_root",
          scanned: 3,
          registered: 1,
          orphaned: 0,
          missing: 0,
          details: {},
        },
      ],
      deferred_locations: ["mois_source", "object_store"],
      note: "mois_source·S3 버킷 실체 스캔은 Dagster managed_file_scan job 소관입니다.",
    },
    meta: makeMeta(),
  };
}

async function installFilesMocks(
  page: import("@playwright/test").Page,
  file: ManagedFileModel,
) {
  await page.route("**/v1/admin/files**", async (route) => {
    const request = route.request();
    const path = bffApiPath(request.url());
    const method = request.method();

    if (method === "GET" && path === "/v1/admin/files/summary") {
      await fulfillJson(route, makeSummary());
      return;
    }
    if (path === "/v1/admin/files/rescan" && method === "POST") {
      await fulfillJson(route, makeRescan());
      return;
    }
    if (method === "GET" && path === "/v1/admin/files") {
      await fulfillJson(route, makeList([file]));
      return;
    }
    if (method === "GET" && path === `/v1/admin/files/${file.file_id}`) {
      await fulfillJson(route, makeDetail(file));
      return;
    }
    throw new Error(`Unhandled files route: ${method} ${path}`);
  });
}

test.describe("/admin/files — 파일 관리 (mocked)", () => {
  test("요약 칩·목록·상세 provenance가 렌더된다", async ({ page }) => {
    const file = makeFile();
    await installFilesMocks(page, file);

    await page.goto("/admin/files");

    await expect(
      page.getByRole("heading", {
        level: 1,
        name: "시스템 - 파일 관리",
        exact: true,
      }),
    ).toBeVisible();

    // 요약 카드
    await expect(page.getByText("레지스트리 요약")).toBeVisible();

    // 목록 행 — 파일명(basename) 렌더
    await expect(page.getByText("festival-2026.csv")).toBeVisible();

    // 행 클릭 → 상세 패널의 provenance 링크
    await page.getByRole("row", { name: /festival-2026\.csv/ }).click();
    await expect(
      page
        .getByRole("link", { name: "파이프라인 작업", exact: true })
        .and(
          page.locator(
            'a[href="/ops/pipeline?execution=import_job%3Ajob-a"]',
          ),
        ),
    ).toHaveAttribute(
      "href",
      "/ops/pipeline?execution=import_job%3Ajob-a",
    );
    await expect(
      page
        .getByRole("link", { name: "오프라인 업로드", exact: true })
        .and(page.locator('a[href="/admin/offline-uploads/upload-77"]')),
    ).toHaveAttribute("href", "/admin/offline-uploads/upload-77");

    // 이력 타임라인
    await expect(
      page.getByRole("listitem").filter({ hasText: "다운로드" }),
    ).toBeVisible();
    await expect(
      page.getByRole("listitem").filter({ hasText: "적재" }),
    ).toBeVisible();
  });

  test("크기 경계와 미상 파일을 구분하고 검색 결과의 용량만 합산한다", async ({ page }) => {
    const files = [
      makeFile({ file_id: 11, path: "uploads/small.csv", byte_size: 1023 }),
      makeFile({ file_id: 12, path: "uploads/unit.csv", byte_size: 1024 }),
      makeFile({ file_id: 13, path: "uploads/round.csv", byte_size: 1024 ** 2 - 1 }),
      makeFile({ file_id: 14, path: "uploads/unknown.csv", byte_size: null }),
      makeFile({ file_id: 15, path: "uploads/empty.csv", byte_size: 0 }),
    ];
    await installFilesMocks(page, makeFile());
    await page.route("**/v1/admin/files**", async (route) => {
      const url = new URL(route.request().url());
      if (bffApiPath(url.href) !== "/v1/admin/files") return route.fallback();
      const query = url.searchParams.get("q") ?? "";
      await fulfillJson(route, makeList(files.filter((item) => item.path.includes(query))));
    });

    await page.goto("/admin/files");
    const summary = page.getByRole("status").filter({ hasText: "현재 목록" });
    await expect(summary).toHaveText("현재 목록 5건 · 크기 미상");
    for (const [name, size] of [
      ["small.csv", "1,023 B"],
      ["unit.csv", "1 KiB"],
      ["round.csv", "1 MiB"],
      ["unknown.csv", "—"],
      ["empty.csv", "0 B"],
    ] as const) {
      const row = page.getByRole("row").filter({ hasText: name });
      await expect(row.getByRole("cell", { name: size, exact: true })).toHaveCount(1);
    }

    const search = page.getByRole("textbox", { name: "검색", exact: true });
    await search.fill("  unit.csv  ");
    await expect(summary).toHaveText("현재 목록 1건 · 1 KiB");
    await expect(page.getByRole("row").filter({ hasText: "unknown.csv" })).toHaveCount(0);
    await search.fill("empty.csv");
    await expect(summary).toHaveText("현재 목록 1건 · 0 B");
    await search.fill("missing.csv");
    await expect(page.getByText("조건에 맞는 파일이 없습니다.")).toBeVisible();
    await expect(summary).toHaveCount(0);
    await page.getByRole("button", { name: "필터 초기화" }).click();
    await expect(search).toHaveValue("");
    await expect(summary).toHaveText("현재 목록 5건 · 크기 미상");
  });

  test("좁은 화면에서 목록 실패와 빈 결과를 구분하고 선택한 정렬로 재조회한다", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await installFilesMocks(page, makeFile());
    let unavailable = true;
    await page.route("**/v1/admin/files**", async (route) => {
      const url = new URL(route.request().url());
      if (bffApiPath(url.href) !== "/v1/admin/files" || url.searchParams.get("sort") !== "byte_size") {
        return route.fallback();
      }
      if (unavailable) {
        return fulfillJson(route, { code: "INTERNAL", detail: "목록 조회 실패", status: 500 }, 500);
      }
      return fulfillJson(route, makeList([makeFile({ path: "uploads/recovered.csv", byte_size: 2 ** 20 })]));
    });
    await page.goto("/admin/files");
    await expect(page.getByText("현재 목록 1건 · 20 KiB")).toBeVisible();
    const sort = page.getByRole("combobox", { name: "정렬", exact: true });
    await sort.selectOption("byte_size");
    const alert = page.getByRole("alert").filter({ hasText: "파일 목록을 불러오지 못했습니다" });
    await expect(alert).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText("조건에 맞는 파일이 없습니다.")).toHaveCount(0);
    unavailable = false;
    await alert.getByRole("button", { name: "다시 시도" }).click();
    await expect(alert).toHaveCount(0);
    await expect(sort).toHaveValue("byte_size");
    await expect(page.getByText("현재 목록 1건 · 1 MiB")).toBeVisible();
    await expect(page.getByRole("row").filter({ hasText: "recovered.csv" })).toBeVisible();
    await expect(page.getByText("festival-2026.csv")).toHaveCount(0);
  });

  test("재스캔 버튼이 결과와 deferred 안내를 표시한다", async ({ page }) => {
    const file = makeFile();
    await installFilesMocks(page, file);

    let rescanPosted = false;
    page.on("request", (request) => {
      if (
        request.method() === "POST" &&
        bffApiPath(request.url()) === "/v1/admin/files/rescan"
      ) {
        rescanPosted = true;
      }
    });

    await page.goto("/admin/files");
    await page.getByRole("button", { name: "재스캔" }).click();

    await expect(page.getByText("재스캔 완료")).toBeVisible();
    await expect(
      page.getByText("Dagster managed_file_scan job 소관", { exact: false }),
    ).toBeVisible();
    expect(rescanPosted).toBe(true);
  });
});
