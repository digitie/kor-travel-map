"use client";

/**
 * `/v1/ops/pipeline/*` — 파이프라인 페이지 ① 훅 (ADR-064 T-ADM-C5).
 *
 * overview 상태 스트립·전역 이벤트·홈 최근 실행만 남았다. 실행 타임라인·상세·스케줄 조작·갱신 요청
 * 생성은 공용 운영 계약(`/v1/ops/work-items*`·`/v1/ops/dagster/schedules`·`POST /v1/ops/actions`)으로
 * 옮겼다 — `api/map-ops-parity.ts`.
 *
 * query key 규약:
 * - `["pipeline", "executions", "live", params]` — 1페이지(cursor 없음) 전용.
 *   `/ops/live` WS invalidation이 이 key만 무효화한다(자동 갱신 1페이지 한정 —
 *   설계 §1: 조사 중 목록 재정렬 방지).
 * - `["pipeline", "executions", "paged", params, cursor]` — cursor 진입 후.
 *   WS가 건드리지 않으며 "새 실행 N건" 배지 + 수동 반영으로만 갱신한다.
 */

import { useQuery } from "@tanstack/react-query";

import { getJson, pathWithQuery } from "./client";
import { publicUrlEnv } from "./env";
import type { components, paths } from "./types";

export const DAGSTER_UI_URL = publicUrlEnv(
  process.env.NEXT_PUBLIC_KOR_TRAVEL_MAP_DAGSTER_URL,
  "NEXT_PUBLIC_KOR_TRAVEL_MAP_DAGSTER_URL",
  "http://127.0.0.1:12702",
);

/**
 * Map의 Dagster code location 이름 — `docker/workspace.yaml`의 `location_name`이
 * 정본이다(`tests/unit/test_dagster_code_location_is_one_name.py`가 결박).
 */
export const DAGSTER_CODE_LOCATION = "kortravelmap.dagster.definitions";

/**
 * Dagster UI의 이 code location 화면. webserver 하나가 여러 프로젝트를 싣는 공유
 * plane에서도 Map 정의만 보이고, 프로젝트별 webserver에서도 같은 경로가 유효하다
 * (`__repository__` repository는 경로에 location 이름만 쓴다).
 */
export const DAGSTER_UI_LOCATION_URL = `${DAGSTER_UI_URL.replace(/\/+$/, "")}/locations/${encodeURIComponent(DAGSTER_CODE_LOCATION)}`;

type Schemas = components["schemas"];

export type PipelineOverviewResponse = Schemas["PipelineOverviewResponse"];
export type PipelineDagsterOverview = Schemas["PipelineDagsterOverview"];
export type PipelineExecutionsListResponse =
  Schemas["PipelineExecutionsListResponse"];
export type PipelineExecutionRecord = Schemas["PipelineExecutionRecord"];
export type PipelineExecutionRootRecord =
  Schemas["PipelineExecutionRootRecord"];
export type PipelineProviderDatasetIdentityRecord =
  Schemas["PipelineProviderDatasetIdentityRecord"];
export type PipelineProjectedJobRecord = Schemas["PipelineProjectedJobRecord"];
export type PipelineDagsterRunDetailResponse =
  Schemas["DagsterRunDetailResponse"];
export type PipelineEventsListResponse = Schemas["PipelineEventsListResponse"];
export type PipelineJobEventRecord = Schemas["PipelineJobEventRecord"];

type ExecutionsQuery = NonNullable<
  paths["/v1/ops/pipeline/executions"]["get"]["parameters"]["query"]
>;
type EventsQuery = NonNullable<
  paths["/v1/ops/pipeline/events"]["get"]["parameters"]["query"]
>;

export type ExecutionKind = Exclude<ExecutionsQuery["kind"], null | undefined>;
export type ExecutionStatus = Exclude<
  ExecutionsQuery["status"],
  null | undefined
>;
export type JobEventLevel = Exclude<EventsQuery["level"], null | undefined>;

type PipelineExecutionsParams = Omit<ExecutionsQuery, "cursor"> & {
  cursor?: string | null;
};

type PipelineEventsParams = Omit<EventsQuery, "cursor"> & {
  cursor?: string | null;
};

function fetchOverview(
  runLimit: number,
  signal?: AbortSignal,
): Promise<PipelineOverviewResponse> {
  return getJson<PipelineOverviewResponse>(
    pathWithQuery("/v1/ops/pipeline/overview", { run_limit: runLimit }),
    { signal },
  );
}

function fetchExecutions(
  params: PipelineExecutionsParams,
  signal?: AbortSignal,
): Promise<PipelineExecutionsListResponse> {
  return getJson<PipelineExecutionsListResponse>(
    pathWithQuery("/v1/ops/pipeline/executions", {
      kind: params.kind,
      status: params.status,
      provider_dataset_id: params.provider_dataset_id,
      sync_scope: params.sync_scope,
      operation_key: params.operation_key,
      load_batch_id: params.load_batch_id,
      parent_job_id: params.parent_job_id,
      created_from: params.created_from,
      created_to: params.created_to,
      page_size: params.page_size,
      cursor: params.cursor,
    }),
    { signal },
  );
}

function fetchEvents(
  params: PipelineEventsParams,
  signal?: AbortSignal,
): Promise<PipelineEventsListResponse> {
  return getJson<PipelineEventsListResponse>(
    pathWithQuery("/v1/ops/pipeline/events", {
      job_id: params.job_id,
      level: params.level,
      provider_dataset_id: params.provider_dataset_id,
      sync_scope: params.sync_scope,
      operation_key: params.operation_key,
      page_size: params.page_size,
      cursor: params.cursor,
    }),
    { signal },
  );
}

export function usePipelineOverview(runLimit = 10) {
  return useQuery<PipelineOverviewResponse, Error>({
    queryKey: ["pipeline", "overview", runLimit],
    queryFn: ({ signal }) => fetchOverview(runLimit, signal),
    refetchInterval: 30_000,
    staleTime: 5_000,
  });
}

/**
 * 실행 타임라인 조회. `cursor`가 없으면 live key(WS invalidation 대상)를,
 * cursor 진입 후에는 paged key(수동 반영 전용)를 사용한다.
 */
export function usePipelineExecutions(params: PipelineExecutionsParams) {
  const { cursor, ...filters } = params;
  const isFirstPage = !cursor;
  return useQuery<PipelineExecutionsListResponse, Error>({
    queryKey: isFirstPage
      ? ["pipeline", "executions", "live", filters]
      : ["pipeline", "executions", "paged", filters, cursor],
    queryFn: ({ signal }) => fetchExecutions(params, signal),
    refetchInterval: isFirstPage ? 10_000 : false,
    staleTime: 3_000,
  });
}

export function usePipelineEvents(params: PipelineEventsParams) {
  const { cursor, ...filters } = params;
  const isFirstPage = !cursor;
  return useQuery<PipelineEventsListResponse, Error>({
    queryKey: isFirstPage
      ? ["pipeline", "events", "live", filters]
      : ["pipeline", "events", "paged", filters, cursor],
    queryFn: ({ signal }) => fetchEvents(params, signal),
    staleTime: 3_000,
  });
}
