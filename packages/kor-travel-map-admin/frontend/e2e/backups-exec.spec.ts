import { expect, type Route, test } from "@playwright/test";

import type { components } from "../src/api/types";
import { bffApiPath } from "./bff-api-path";

// 생성된 OpenAPI schema에 mock을 묶어 backup 계약 drift를 컴파일 단계에서 잡는다.
type BackupRecord = components["schemas"]["BackupRecord"];
type BackupListResponse = components["schemas"]["BackupListResponse"];
type BackupOperationResponse = components["schemas"]["BackupOperationResponse"];
type BackupRunRequest = components["schemas"]["BackupRunRequest"];

const MOCK_NOW = "2026-06-08T00:00:00.000Z";
const MOCK_BACKUP_ID = "backup-20260608-000000";

async function fulfillJson(route: Route, body: unknown, status = 200) {
  await route.fulfill({
    body: JSON.stringify(body),
    contentType: "application/json",
    status,
  });
}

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

function makeBackupList(
  overrides: Partial<BackupListResponse["data"]> = {},
): BackupListResponse {
  return {
    data: {
      backup_root: "/var/backups",
      command_enabled: true,
      items: [makeBackup()],
      ...overrides,
    },
    meta: { duration_ms: 1, request_id: "e2e-backup-list" },
  };
}

function makeBackupOperation(
  overrides: Partial<BackupOperationResponse["data"]> = {},
): BackupOperationResponse {
  return {
    data: {
      backup_id: MOCK_BACKUP_ID,
      message: "backup command executed",
      operation: "backup",
      status: "completed",
      ...overrides,
    },
    meta: { duration_ms: 1, request_id: "e2e-backup-operation" },
  };
}

/** Manager DB 백업 이력 — root 미설정(기본). 이력 표는 그려지지 않는다. */
const UNCONFIGURED_DB_BACKUP_HISTORY = {
  data: {
    configured: false,
    roles: ["map_app", "map_dagster"],
    expected_interval_hours: null,
    items: [],
  },
  meta: { duration_ms: 1, request_id: "e2e-db-backup-history" },
};

test.describe("admin/backups backup-only execution", () => {
  test("명시 opt-in만 execute:true로 전송하고 restore/swap control은 노출하지 않는다", async ({
    page,
  }) => {
    let backupBody: BackupRunRequest | null = null;
    await page.route("**/v1/admin/backups**", async (route) => {
      const request = route.request();
      const apiPath = bffApiPath(request.url());
      if (request.method() === "GET" && apiPath === "/v1/admin/backups") {
        await fulfillJson(route, makeBackupList());
        return;
      }
      if (request.method() === "POST" && apiPath === "/v1/admin/backups") {
        backupBody = request.postDataJSON() as BackupRunRequest;
        await fulfillJson(route, makeBackupOperation());
        return;
      }
      if (request.method() === "GET" && apiPath === "/v1/admin/backups/history") {
        await fulfillJson(route, UNCONFIGURED_DB_BACKUP_HISTORY);
        return;
      }
      throw new Error(`Unhandled backups route: ${request.method()} ${apiPath}`);
    });

    await page.goto("/admin/backups");
    await expect(page.getByText("execute enabled")).toBeVisible();
    const executeBackup = page.getByLabel("백업 command 실행");
    await executeBackup.click();
    await expect(executeBackup).toBeChecked();
    await page.getByRole("button", { name: "백업", exact: true }).click();

    await expect.poll(() => backupBody).not.toBeNull();
    expect(backupBody).toEqual({
      allow_running: false,
      backup_id: null,
      execute: true,
    });
    await expect(
      page.getByRole("status").filter({ hasText: "backup command executed" }),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: "Restore" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Swap" })).toHaveCount(0);
    await expect(page.getByLabel("restore command 실행")).toHaveCount(0);
    await expect(page.getByLabel("swap command 실행")).toHaveCount(0);
    await expect(
      page.getByText("restore와 hot swap은 Map에서 실행하지 않습니다(복원 교체는 Manager 몫)."),
    ).toBeVisible();
  });

  test("기본 plan은 execute:false를 유지한다", async ({ page }) => {
    let getCount = 0;
    let backupBody: BackupRunRequest | null = null;
    await page.route("**/v1/admin/backups**", async (route) => {
      const request = route.request();
      const apiPath = bffApiPath(request.url());
      if (request.method() === "GET" && apiPath === "/v1/admin/backups") {
        getCount += 1;
        await fulfillJson(route, makeBackupList({ command_enabled: true }));
        return;
      }
      if (request.method() === "POST" && apiPath === "/v1/admin/backups") {
        backupBody = request.postDataJSON() as BackupRunRequest;
        await fulfillJson(route, makeBackupOperation({ message: "backup command planned", status: "planned" }));
        return;
      }
      if (request.method() === "GET" && apiPath === "/v1/admin/backups/history") {
        await fulfillJson(route, UNCONFIGURED_DB_BACKUP_HISTORY);
        return;
      }
      throw new Error(`Unhandled backups route: ${request.method()} ${apiPath}`);
    });

    await page.goto("/admin/backups");
    await page.getByLabel("백업 ID").fill("manual-backup-001");
    await page.getByRole("button", { name: "백업", exact: true }).click();

    await expect.poll(() => backupBody).not.toBeNull();
    expect(backupBody).toEqual({
      allow_running: false,
      backup_id: "manual-backup-001",
      execute: false,
    });
    await expect.poll(() => getCount).toBeGreaterThanOrEqual(2);
  });

  test("목록 조회 실패 → 빈 목록 → 새 백업의 크기를 갱신해도 실행은 하지 않는다", async ({ page }) => {
    let state: "failed" | "empty" | "ready" = "failed";
    const writes: string[] = [];
    await page.route("**/v1/admin/backups**", async (route) => {
      const request = route.request();
      const apiPath = bffApiPath(request.url());
      if (request.method() === "GET" && apiPath === "/v1/admin/backups") {
        if (state === "failed") {
          await fulfillJson(route, { status: 500, code: "INTERNAL", detail: "목록 조회 실패" }, 500);
          return;
        }
        await fulfillJson(route, makeBackupList({
          command_enabled: false,
          items: state === "empty" ? [] : [makeBackup(), makeBackup({
            backup_id: "second-backup",
            path: "/var/backups/second-backup",
            detail_url: "/v1/admin/backups/second-backup",
            byte_size: 2 * 1024 ** 2,
          })],
        }));
        return;
      }
      if (request.method() !== "GET") {
        writes.push(apiPath);
        await route.abort();
        return;
      }
      if (request.method() === "GET" && apiPath === "/v1/admin/backups/history") {
        await fulfillJson(route, UNCONFIGURED_DB_BACKUP_HISTORY);
        return;
      }
      throw new Error(`Unhandled backups route: ${request.method()} ${apiPath}`);
    });

    await page.goto("/admin/backups");
    const failure = page.getByRole("alert").filter({ hasText: "백업 요청 실패" });
    await expect(failure).toContainText("목록:", { timeout: 15_000 });
    await expect(page.getByText("백업이 없습니다.")).toHaveCount(0);
    state = "empty";
    await failure.getByRole("button", { name: "다시 시도" }).click();
    await expect(failure).toHaveCount(0);
    await expect(page.getByText("백업이 없습니다.")).toBeVisible();
    await expect(page.getByText("plan only")).toBeVisible();
    await expect(page.getByRole("heading", { name: "선택 없음" })).toBeVisible();
    await expect(
      page.getByText("백업 행을 선택하면 manifest와 보존 범위를 확인합니다."),
    ).toBeVisible();

    state = "ready";
    await page.getByRole("button", { name: "새로고침", exact: true }).click();
    await expect(page.getByTestId(`backup-row-${MOCK_BACKUP_ID}`)).toContainText("1 KiB");
    const second = page.getByTestId("backup-row-second-backup");
    await expect(second).toContainText("2 MiB");
    await expect(page.getByText("백업이 없습니다.")).toHaveCount(0);
    await second.click();
    await expect(page.getByText("/var/backups/second-backup", { exact: true })).toBeVisible();
    await expect(page.getByText("plan only")).toBeVisible();
    expect(writes).toEqual([]);
  });
});
