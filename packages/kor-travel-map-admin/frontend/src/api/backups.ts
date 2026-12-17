/**
 * `/v1/admin/backups/*` hooks.
 *
 * - standalone cold backup(`scripts/docker-backup.sh`) 목록·command plan.
 * - Manager가 공용 엔진(`kortravelcommon.db_backup` manifest v1)으로 만든 DB 백업 이력
 *   (`/history`, 읽기 전용). 복원 교체는 Manager 몫이라 여기에는 없다.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  clearDomainCreateCommandSlot,
  domainCreateCommandSlot,
  getJson,
  postJson,
  withDomainIdempotencySubmission,
} from "./client";
import type { components } from "./types";

type BackupSchemas = components["schemas"];

export type BackupRecord = BackupSchemas["BackupRecord"];
export type BackupListResponse = BackupSchemas["BackupListResponse"];
export type BackupOperationResponse = BackupSchemas["BackupOperationResponse"];
export type BackupRunRequest = BackupSchemas["BackupRunRequest"];
export type DbBackupHistoryResponse = BackupSchemas["DbBackupHistoryResponse"];
export type DbBackupDetailResponse = BackupSchemas["DbBackupDetailResponse"];
export type DbBackupRecord = BackupSchemas["DbBackupRecord"];

/** 이력 행 식별자(역할 + 엔진 backup_id). */
export type DbBackupRef = { role: string; backupId: string };

function fetchBackups(signal?: AbortSignal): Promise<BackupListResponse> {
  return getJson<BackupListResponse>("/v1/admin/backups", { signal });
}

function createBackup(body: BackupRunRequest): Promise<BackupOperationResponse> {
  const operation = "admin.backup.create";
  return withDomainIdempotencySubmission(
    domainCreateCommandSlot(operation),
    body,
    (submission, idempotencyKey) =>
      postJson<BackupOperationResponse>("/v1/admin/backups", submission, {
        headers: { "Idempotency-Key": idempotencyKey },
      }),
    { onRelease: () => clearDomainCreateCommandSlot(operation) },
  );
}

function fetchDbBackupHistory(
  signal?: AbortSignal,
): Promise<DbBackupHistoryResponse> {
  return getJson<DbBackupHistoryResponse>("/v1/admin/backups/history", {
    signal,
  });
}

function fetchDbBackupDetail(
  ref: DbBackupRef,
  verify: boolean,
  signal?: AbortSignal,
): Promise<DbBackupDetailResponse> {
  const path = `/v1/admin/backups/history/${encodeURIComponent(ref.role)}/${encodeURIComponent(ref.backupId)}`;
  return getJson<DbBackupDetailResponse>(verify ? `${path}?verify=true` : path, {
    signal,
  });
}

export function useBackups() {
  return useQuery<BackupListResponse, Error>({
    queryKey: ["admin", "backups"],
    queryFn: ({ signal }) => fetchBackups(signal),
    staleTime: 10_000,
  });
}

export function useCreateBackupMutation() {
  const queryClient = useQueryClient();
  return useMutation<BackupOperationResponse, Error, BackupRunRequest>({
    mutationFn: createBackup,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin", "backups"] });
    },
  });
}

export function useDbBackupHistory() {
  return useQuery<DbBackupHistoryResponse, Error>({
    queryKey: ["admin", "backups", "history"],
    queryFn: ({ signal }) => fetchDbBackupHistory(signal),
    staleTime: 30_000,
  });
}

/**
 * DB 백업 상세. `verify`가 true면 서버가 엔진 quick 검증(덤프 전체 sha256)을 돌린다 —
 * 큰 덤프는 수 초 이상 걸리므로 운영자가 요청할 때만 켠다.
 */
export function useDbBackupDetail(ref: DbBackupRef | null, verify: boolean) {
  return useQuery<DbBackupDetailResponse, Error>({
    queryKey: [
      "admin",
      "backups",
      "history",
      ref?.role ?? null,
      ref?.backupId ?? null,
      verify,
    ],
    queryFn: ({ signal }) => {
      if (ref === null) {
        throw new Error("DB 백업이 선택되지 않았습니다.");
      }
      return fetchDbBackupDetail(ref, verify, signal);
    },
    enabled: ref !== null,
    staleTime: verify ? 0 : 30_000,
  });
}
