/**
 * `/v1/ops/datasets` 그리드 조회 보조(ADR-064 T-ADM-C4).
 *
 * `/ops/datasets` 화면 자체는 공용 운영 계약(`/v1/ops/freshness/datasets*`·`POST /v1/ops/actions`)으로
 * 옮겼다 — `api/map-ops-parity.ts`. 여기에는 다른 화면(지도 기능·오프라인 업로드)이 쓰는 catalog 입력 보조와
 * live 무효화 key만 남는다. 옛 그리드 경로는 PinVi가 아직 읽어 서버에 남아 있다.
 */

import { useQuery, useQueryClient } from "@tanstack/react-query";

import { getJson } from "./client";
import type { OpsLiveConnectionState, OpsLiveMode, OpsLiveTopic } from "./live";
import type { components } from "./types";

type DatasetSchemas = components["schemas"];

export type OpsDatasetGridRow = DatasetSchemas["OpsDatasetGridRow"];
export type OpsDatasetsGridResponse = DatasetSchemas["OpsDatasetsGridResponse"];

export type OpsDatasetCatalogOption = {
  provider: string;
  datasets: string[];
};

/** canonical dataset 행을 provider 필터/입력 보조용 2원 목록으로 축약한다. */
export function opsDatasetCatalogOptions(
  rows: readonly OpsDatasetGridRow[],
): OpsDatasetCatalogOption[] {
  const datasetsByProvider = new Map<string, Set<string>>();
  for (const row of rows) {
    if (row.catalog_state !== "canonical") continue;
    const datasets = datasetsByProvider.get(row.provider) ?? new Set<string>();
    datasets.add(row.dataset_key);
    datasetsByProvider.set(row.provider, datasets);
  }
  return Array.from(datasetsByProvider, ([provider, datasets]) => ({
    provider,
    datasets: Array.from(datasets).sort(),
  })).sort((left, right) => left.provider.localeCompare(right.provider));
}

/**
 * 데이터셋 projection을 바꾸는 global live topic.
 *
 * active cache 유무와 무관하게 외부에서 생성·진행된 canonical operation,
 * provider sync state, 이슈/POI projection, Dagster schedule 변화를 grid/detail에
 * 반영한다.
 */
export const OPS_DATASET_LIVE_TOPICS = [
  "provider_sync",
  "dataset_projection",
  "import_jobs",
  "feature_update_requests",
  "dagster_runs",
  "dagster_schedules",
] as const satisfies readonly OpsLiveTopic[];

export function opsDatasetLiveBadgeLabel(live: {
  state: OpsLiveConnectionState;
  mode: OpsLiveMode;
}): string {
  if (live.state === "unauthorized") {
    return "로그인 필요";
  }
  if (live.mode === "live") {
    return "실시간 갱신";
  }
  if (live.mode === "polling") {
    return "REST 폴링 갱신";
  }
  return live.state === "disabled"
    ? "자동 갱신 꺼짐"
    : live.state === "unavailable"
      ? "WebSocket 미지원"
      : live.state === "reconnecting"
        ? "재연결 중"
        : "연결 중";
}

function fetchOpsDatasets(
  signal?: AbortSignal,
): Promise<OpsDatasetsGridResponse> {
  return getJson<OpsDatasetsGridResponse>("/v1/ops/datasets", { signal });
}

/** provider/dataset 입력 후보용 observer — 운영 grid의 active-run polling을 승계하지 않는다. */
export function useOpsDatasetCatalog() {
  return useQuery<OpsDatasetsGridResponse, Error>({
    queryKey: ["ops-datasets"],
    queryFn: ({ signal }) => fetchOpsDatasets(signal),
    staleTime: 60_000,
  });
}

/** 그리드/상세 신선도 무효화 — 지금 갱신·정책 저장 뒤 refetch 경로(`["ops-dataset", …]`는 공용 화면). */
export function invalidateOpsDatasetQueries(
  queryClient: ReturnType<typeof useQueryClient>,
) {
  void queryClient.invalidateQueries({ queryKey: ["ops-datasets"] });
  void queryClient.invalidateQueries({ queryKey: ["ops-dataset"] });
}
