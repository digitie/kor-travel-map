import { describe, expect, it } from "vitest";

import {
  OPS_DATASET_LIVE_TOPICS,
  opsDatasetCatalogOptions,
  type OpsDatasetGridRow,
} from "./datasets";
import { datasetKey, parseDatasetKey } from "./map-ops-parity";

describe("ops datasets catalog helpers", () => {
  it("canonical grid만 provider/dataset 입력 보조 목록으로 중복 없이 축약한다", () => {
    const row = (
      provider: string,
      key: string,
      catalogState: OpsDatasetGridRow["catalog_state"] = "canonical",
    ) =>
      ({
        provider,
        dataset_key: key,
        catalog_state: catalogState,
      }) as OpsDatasetGridRow;

    expect(
      opsDatasetCatalogOptions([
        row("z-provider", "dataset-b"),
        row("a-provider", "dataset-c"),
        row("a-provider", "dataset-a"),
        row("a-provider", "dataset-a"),
        row("legacy-provider", "orphan", "orphan"),
      ]),
    ).toEqual([
      { provider: "a-provider", datasets: ["dataset-a", "dataset-c"] },
      { provider: "z-provider", datasets: ["dataset-b"] },
    ]);
  });

  it("projection을 바꾸는 global topic을 active cache 유무와 무관하게 구독한다", () => {
    expect(OPS_DATASET_LIVE_TOPICS).toEqual([
      "provider_sync",
      "dataset_projection",
      "import_jobs",
      "feature_update_requests",
      "dagster_runs",
      "dagster_schedules",
    ]);
  });
});

describe("공용 데이터셋 key(서버 ops_parity.dataset_key와 같은 형식)", () => {
  it("operation 없음은 *, sync_scope는 마지막이라 구분자를 담아도 풀린다", () => {
    expect(datasetKey(7, "dataset_wide", null)).toBe("7|*|dataset_wide");
    expect(parseDatasetKey(datasetKey(7, "external_system:a|b", "op"))).toEqual({
      providerDatasetId: 7,
      syncScope: "external_system:a|b",
      operationKey: "op",
    });
    expect(parseDatasetKey("0|op|x")).toBeNull();
    expect(parseDatasetKey("7|op")).toBeNull();
  });
});
