/**
 * `/v1/ops/*` 운영 summary/consistency 조회 hooks.
 */

import { useQuery } from "@tanstack/react-query";

import { getJson, pathWithQuery } from "./client";
import type { components, paths } from "./types";

type OpsSchemas = components["schemas"];
type ConsistencyReportsQuery = NonNullable<
  paths["/v1/ops/consistency/reports"]["get"]["parameters"]["query"]
>;
type IntegrityIssuesQuery = NonNullable<
  paths["/v1/ops/consistency/issues"]["get"]["parameters"]["query"]
>;
type OpsLogsQuery = NonNullable<
  paths["/v1/ops/logs"]["get"]["parameters"]["query"]
>;
type InboundCallsQuery = NonNullable<
  paths["/v1/ops/calls/inbound"]["get"]["parameters"]["query"]
>;

export type ConsistencySeverity = Exclude<
  ConsistencyReportsQuery["severity_max"],
  null | undefined
>;
export type IntegrityIssueStatus = Exclude<
  IntegrityIssuesQuery["status"],
  null | undefined
>;
export type IntegrityIssueSeverity = Exclude<
  IntegrityIssuesQuery["severity"],
  null | undefined
>;
export type OpsLogLevel = Exclude<OpsLogsQuery["min_level"], null | undefined>;
export type OpsConsistencyReportRecord =
  OpsSchemas["OpsConsistencyReportRecord"];
export type OpsConsistencyReportsListResponse =
  OpsSchemas["OpsConsistencyReportsListResponse"];
export type OpsIntegrityIssueRecord =
  OpsSchemas["OpsIntegrityIssueRecord"];
export type OpsIntegrityIssuesListResponse =
  OpsSchemas["OpsIntegrityIssuesListResponse"];
export type OpsDedupFpStatsRecord = OpsSchemas["OpsDedupFpStatsRecord"];
export type OpsIntegrityIssueCountsRecord =
  OpsSchemas["OpsIntegrityIssueCountsRecord"];
export type OpsMetricsResponse = OpsSchemas["OpsMetricsResponse"];
// 공용 운영 콘솔 표면(common ops-console §4.8) — `{data, meta}` envelope, 서명 cursor.
export type OpsLogsResponse =
  paths["/v1/ops/logs"]["get"]["responses"][200]["content"]["application/json"];
export type OpsLogItem = OpsSchemas["OpsLogItem"];
export type InboundCallsResponse =
  paths["/v1/ops/calls/inbound"]["get"]["responses"][200]["content"]["application/json"];
export type InboundRequestItem = OpsSchemas["InboundRequestItem"];
export type ConsistencyReportsListParams = Omit<
  ConsistencyReportsQuery,
  "cursor"
> & {
  cursor?: string;
};
export type IntegrityIssuesListParams = Omit<
  IntegrityIssuesQuery,
  "cursor"
> & {
  cursor?: string;
};
export type OpsLogsListParams = Omit<OpsLogsQuery, "cursor"> & {
  cursor?: string;
};
export type InboundCallsListParams = Omit<InboundCallsQuery, "cursor"> & {
  cursor?: string;
};

function fetchOpsMetrics(signal?: AbortSignal): Promise<OpsMetricsResponse> {
  return getJson<OpsMetricsResponse>("/v1/ops/metrics", { signal });
}

function fetchConsistencyReports(
  params: ConsistencyReportsListParams = {},
  signal?: AbortSignal,
): Promise<OpsConsistencyReportsListResponse> {
  return getJson<OpsConsistencyReportsListResponse>(
    pathWithQuery("/v1/ops/consistency/reports", {
      severity_max: params.severity_max,
      sort: params.sort,
      order: params.order,
      page_size: params.page_size,
      cursor: params.cursor,
    }),
    { signal },
  );
}

function fetchIntegrityIssues(
  params: IntegrityIssuesListParams = {},
  signal?: AbortSignal,
): Promise<OpsIntegrityIssuesListResponse> {
  return getJson<OpsIntegrityIssuesListResponse>(
    pathWithQuery("/v1/ops/consistency/issues", {
      status: params.status,
      severity: params.severity,
      violation_type: params.violation_type,
      sort: params.sort,
      order: params.order,
      provider_dataset_id: params.provider_dataset_id,
      feature_id: params.feature_id,
      page_size: params.page_size,
      cursor: params.cursor,
    }),
    { signal },
  );
}

function fetchOpsLogs(
  params: OpsLogsListParams = {},
  signal?: AbortSignal,
): Promise<OpsLogsResponse> {
  return getJson<OpsLogsResponse>(
    pathWithQuery("/v1/ops/logs", {
      source: params.source,
      min_level: params.min_level,
      q: params.q,
      request_id: params.request_id,
      run_id: params.run_id,
      page_size: params.page_size,
      cursor: params.cursor,
    }),
    { signal },
  );
}

function fetchInboundCalls(
  params: InboundCallsListParams = {},
  signal?: AbortSignal,
): Promise<InboundCallsResponse> {
  return getJson<InboundCallsResponse>(
    pathWithQuery("/v1/ops/calls/inbound", {
      method: params.method,
      route: params.route,
      min_status: params.min_status,
      request_id: params.request_id,
      page_size: params.page_size,
      cursor: params.cursor,
    }),
    { signal },
  );
}

export function useOpsMetrics() {
  return useQuery<OpsMetricsResponse, Error>({
    queryKey: ["ops", "metrics"],
    queryFn: ({ signal }) => fetchOpsMetrics(signal),
    refetchInterval: 10_000,
    staleTime: 8_000,
  });
}

export function useConsistencyReports(
  params: ConsistencyReportsListParams = {},
) {
  return useQuery<OpsConsistencyReportsListResponse, Error>({
    queryKey: ["ops", "consistency", "reports", params],
    queryFn: ({ signal }) => fetchConsistencyReports(params, signal),
    staleTime: 30_000,
  });
}

export function useIntegrityIssues(params: IntegrityIssuesListParams = {}) {
  return useQuery<OpsIntegrityIssuesListResponse, Error>({
    queryKey: ["ops", "consistency", "issues", params],
    queryFn: ({ signal }) => fetchIntegrityIssues(params, signal),
    staleTime: 15_000,
  });
}

export function useOpsLogs(params: OpsLogsListParams = {}) {
  return useQuery<OpsLogsResponse, Error>({
    queryKey: ["ops", "logs", params],
    queryFn: ({ signal }) => fetchOpsLogs(params, signal),
    staleTime: 15_000,
  });
}

export function useInboundCalls(params: InboundCallsListParams = {}) {
  return useQuery<InboundCallsResponse, Error>({
    queryKey: ["ops", "calls", "inbound", params],
    queryFn: ({ signal }) => fetchInboundCalls(params, signal),
    staleTime: 15_000,
  });
}
