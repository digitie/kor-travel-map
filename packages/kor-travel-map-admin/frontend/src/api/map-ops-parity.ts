"use client";

/**
 * 공용 운영 화면(parity §3.2·§3.3) 조회 훅 — 작업 단위·데이터셋 신선도·동작 이력.
 *
 * 몸체는 `{ops}` 공용 계약(`/v1/ops/work-items*`·`/v1/ops/freshness/datasets*`·`/v1/ops/actions?target_*`)이고
 * 화면은 `@kor-travel/ui/ops`의 `WorkItemList`·`WorkItemDetail`·`DatasetFreshness`·`DatasetDetail`·
 * `ActionHistory`가 그린다. query key는 live 무효화 규약을 따른다 — 작업 목록 첫 쪽은
 * `["pipeline", "executions", "live", …]`, 뒤 쪽은 `"paged"`(조사 중 목록 재정렬 방지), 상세는
 * `["pipeline", "execution", kind, id]`, 데이터셋은 `["ops-dataset", …]`.
 *
 * 데이터셋 신선도가 `{ops}/datasets`가 아닌 `{ops}/freshness/datasets`인 이유: 그 경로에는 PinVi가 읽는 옛 Map
 * 그리드가 아직 있다(PinVi 이관 뒤 합친다).
 */

import { useQuery } from "@tanstack/react-query";
import type {
  OpsActionHistory,
  OpsAllowedAction,
  OpsDatasetDetail,
  OpsDatasetList,
  OpsEnvelope,
  OpsEventMinLevel,
  OpsWorkItem,
  OpsWorkItemDetail,
  OpsWorkItemEvents,
  OpsWorkItemList,
} from "@kor-travel/ui/ops";

import { getJson, pathWithQuery } from "./client";

type Query = Record<string, string | number | boolean | null | undefined>;

function read<T>(path: string, params: Query, signal: AbortSignal) {
  return getJson<OpsEnvelope<T>>(pathWithQuery("/v1/ops" + path, params), { signal });
}

export type WorkItemFilters = {
  kind?: string;
  status?: string;
  provider_dataset_id?: number;
  sync_scope?: string;
  operation_key?: string;
  load_batch_id?: string;
  parent_job_id?: string;
  created_from?: string;
  created_to?: string;
};

export const WORK_ITEM_KIND_LABELS: Readonly<Record<string, string>> = {
  import_job: "적재 작업",
  update_request: "갱신 요청",
};

/** 작업 목록 한 쪽. 첫 쪽만 live 무효화 대상이다. */
export function useWorkItems(filters: WorkItemFilters, pageSize: number, cursor: string | null) {
  return useQuery<OpsEnvelope<OpsWorkItemList>, Error>({
    queryKey: cursor
      ? ["pipeline", "executions", "paged", "work-items", filters, pageSize, cursor]
      : ["pipeline", "executions", "live", "work-items", filters, pageSize],
    queryFn: ({ signal }) =>
      read<OpsWorkItemList>("/work-items", { ...filters, page_size: pageSize, cursor }, signal),
    // 첫 쪽만 주기 갱신한다(live 무효화가 끊겨도) — 뒤 쪽은 조사 중 재정렬하지 않는다.
    refetchInterval: cursor ? false : 10_000,
    staleTime: 3_000,
  });
}

/** 첫 쪽을 떠날 때의 첫 쪽 맨 위 행 — 새 작업 수의 기준. */
export type NewerBaseline = { kind: string; item_id: string; created_at: string };

/**
 * 지금 첫 쪽(서버 순서 = 생성 최신순)에서 기준 행보다 앞에 있는 작업 수. 기준 행이 보이면 그 앞의 행 수이고(같은
 * `created_at`도 서버 순서로 가른다), 보이지 않으면(첫 쪽 밖으로 밀렸다) 기준보다 늦게 생긴 행 수다 — 50 이상이면 50+.
 */
export function countNewerWorkItems(items: readonly OpsWorkItem[], baseline: NewerBaseline): number {
  const index = items.findIndex((item) => item.kind === baseline.kind && item.item_id === baseline.item_id);
  if (index >= 0) return index;
  const threshold = Date.parse(baseline.created_at);
  return items.filter((item) => Date.parse(item.created_at) > threshold).length;
}

/** 뒤 쪽을 보는 동안 그 뒤에 생긴 작업 수(첫 쪽에서 센다). */
export function useNewerWorkItems(filters: WorkItemFilters, baseline: NewerBaseline | null) {
  return useQuery<number, Error>({
    queryKey: ["pipeline", "executions", "live", "work-items-newer", filters, baseline],
    enabled: baseline !== null,
    queryFn: async ({ signal }) => {
      const { data } = await read<OpsWorkItemList>("/work-items", { ...filters, page_size: 50 }, signal);
      return baseline ? countNewerWorkItems(data.items, baseline) : 0;
    },
  });
}

export function useWorkItemDetail(kind: string | null, itemId: string | null) {
  return useQuery<OpsEnvelope<OpsWorkItemDetail>, Error>({
    queryKey: ["pipeline", "execution", kind, itemId, "work-item"],
    enabled: Boolean(kind && itemId),
    queryFn: ({ signal }) =>
      read<OpsWorkItemDetail>(
        `/work-items/${encodeURIComponent(kind ?? "")}/${encodeURIComponent(itemId ?? "")}`,
        {},
        signal,
      ),
  });
}

export function useWorkItemEvents(
  kind: string | null,
  itemId: string | null,
  minLevel: OpsEventMinLevel | null,
  pageSize: number,
  cursor: string | null,
) {
  return useQuery<OpsEnvelope<OpsWorkItemEvents>, Error>({
    queryKey: ["pipeline", "execution", kind, itemId, "events", minLevel, pageSize, cursor],
    enabled: Boolean(kind && itemId),
    queryFn: ({ signal }) =>
      read<OpsWorkItemEvents>(
        `/work-items/${encodeURIComponent(kind ?? "")}/${encodeURIComponent(itemId ?? "")}/events`,
        { min_level: minLevel, page_size: pageSize, cursor },
        signal,
      ),
  });
}

/** 갱신 요청 생성 동작(대상 재정의·매개변수 명세 + 미리보기 항목). */
export function useRequestCreateActions(enabled: boolean) {
  return useQuery<OpsEnvelope<{ items: OpsAllowedAction[] }>, Error>({
    queryKey: ["pipeline", "request-actions"],
    enabled,
    queryFn: ({ signal }) => read<{ items: OpsAllowedAction[] }>("/pipeline/request-actions", {}, signal),
    staleTime: 60_000,
  });
}

/** 대상별 감사 이력(최신 순). */
export function useActionHistory(
  target: { kind: string; id: string } | null,
  pageSize: number,
  cursor: string | null,
) {
  return useQuery<OpsEnvelope<OpsActionHistory>, Error>({
    queryKey: ["ops-actions", "history", target?.kind, target?.id, pageSize, cursor],
    enabled: target !== null,
    queryFn: ({ signal }) =>
      read<OpsActionHistory>(
        "/actions",
        { target_kind: target?.kind, target_id: target?.id, page_size: pageSize, cursor },
        signal,
      ),
  });
}

export function useFreshnessDatasets() {
  return useQuery<OpsEnvelope<OpsDatasetList>, Error>({
    queryKey: ["ops-dataset", "freshness"],
    queryFn: ({ signal }) => read<OpsDatasetList>("/freshness/datasets", {}, signal),
    staleTime: 15_000,
  });
}

export function useFreshnessDataset(datasetKey: string | null) {
  return useQuery<OpsEnvelope<OpsDatasetDetail>, Error>({
    queryKey: ["ops-dataset", "detail", datasetKey],
    enabled: datasetKey !== null,
    queryFn: ({ signal }) =>
      read<OpsDatasetDetail>(`/freshness/datasets/${encodeURIComponent(datasetKey ?? "")}`, {}, signal),
    staleTime: 10_000,
  });
}

/** `"<provider_dataset_id>|<operation_key 또는 *>|<sync_scope>"`(서버 `ops_parity.dataset_key`). */
export function datasetKey(providerDatasetId: number, syncScope: string, operationKey: string | null): string {
  return `${providerDatasetId}|${operationKey || "*"}|${syncScope}`;
}

export function parseDatasetKey(key: string): { providerDatasetId: number; syncScope: string; operationKey: string | null } | null {
  const first = key.indexOf("|");
  const second = first < 0 ? -1 : key.indexOf("|", first + 1);
  if (second < 0) return null;
  const id = Number(key.slice(0, first));
  const operation = key.slice(first + 1, second);
  const scope = key.slice(second + 1);
  if (!Number.isSafeInteger(id) || id < 1 || !operation || !scope) return null;
  return { providerDatasetId: id, syncScope: scope, operationKey: operation === "*" ? null : operation };
}
