import { QueryClient, type QueryKey } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";

import { __testing, opsLiveConnectionLabel } from "./live";

function seedQuery(queryClient: QueryClient, queryKey: QueryKey) {
  queryClient.setQueryData(queryKey, { ok: true });
  expect(queryClient.getQueryState(queryKey)?.isInvalidated).toBe(false);
}

describe("ops live invalidation", () => {
  it("인증 거절을 raw 상태값 대신 로그인 필요로 표시한다", () => {
    expect(opsLiveConnectionLabel("unauthorized")).toBe("로그인 필요");
    expect(opsLiveConnectionLabel("polling")).toBe("REST 폴링");
  });

  it("ticket 401·403은 접근 거절로 분류하고 kt1 ticket만 받는다", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(new Response(null, { status: 401 }))
        .mockResolvedValueOnce(new Response(null, { status: 403 }))
        .mockResolvedValueOnce(Response.json({ data: { ticket: "kt1.a.b" } }))
        .mockResolvedValueOnce(Response.json({ data: { ticket: "ktm.ops-live.v1.a.b" } }))
        .mockResolvedValueOnce(Response.json({ live_disabled: true })),
    );

    await expect(__testing.fetchOpsLiveTicket()).rejects.toMatchObject({ name: "OpsLiveAuthError", status: 401 });
    await expect(__testing.fetchOpsLiveTicket()).rejects.toMatchObject({ name: "OpsLiveAuthError", status: 403 });
    await expect(__testing.fetchOpsLiveTicket()).resolves.toBe("kt1.a.b");
    await expect(__testing.fetchOpsLiveTicket()).rejects.toThrow("형식");
    await expect(__testing.fetchOpsLiveTicket()).rejects.toMatchObject({
      name: "OpsLiveDisabledError",
    });

    vi.unstubAllGlobals();
  });

  it("capabilities meta에서 live_cursor와 ledger_id를 읽는다", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(
          Response.json({ data: {}, meta: { live_cursor: "8812735", ledger_id: "ledger-1" } }),
        )
        .mockResolvedValueOnce(Response.json({ data: {}, meta: { live_cursor: 3 } })),
    );

    await expect(__testing.fetchLiveCursor()).resolves.toEqual({
      since: "8812735",
      ledgerId: "ledger-1",
    });
    await expect(__testing.fetchLiveCursor()).rejects.toThrow("형식");

    vi.unstubAllGlobals();
  });

  it("import_job 단건 topic을 canonical pipeline/datasets cache에만 반영한다", () => {
    const queryClient = new QueryClient();
    const pipelineDetailKey = [
      "pipeline",
      "execution",
      "import_job",
      "job-1",
      {},
    ];
    const pipelineEventsKey = ["pipeline", "events", "live", {}];
    const datasetsKey = ["ops-datasets"];
    const legacyImportJobKey = ["import-job", "job-1"];

    seedQuery(queryClient, pipelineDetailKey);
    seedQuery(queryClient, pipelineEventsKey);
    seedQuery(queryClient, datasetsKey);
    seedQuery(queryClient, legacyImportJobKey);

    __testing.invalidateLiveTopic(queryClient, "import_job:job-1");

    expect(queryClient.getQueryState(pipelineDetailKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(pipelineEventsKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(datasetsKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(legacyImportJobKey)?.isInvalidated).toBe(
      false,
    );
  });

  it("aggregate topic은 live 첫 페이지와 선택 상세만 갱신하고 paged 이력은 보존한다", () => {
    const queryClient = new QueryClient();
    const executionsLiveKey = ["pipeline", "executions", "live", {}];
    const executionsPagedKey = [
      "pipeline",
      "executions",
      "paged",
      {},
      "cursor-1",
    ];
    const eventsLiveKey = ["pipeline", "events", "live", {}];
    const eventsPagedKey = [
      "pipeline",
      "events",
      "paged",
      {},
      "cursor-1",
    ];
    const activeDetailKey = [
      "pipeline",
      "execution",
      "import_job",
      "job-active",
      {},
    ];

    for (const key of [
      executionsLiveKey,
      executionsPagedKey,
      eventsLiveKey,
      eventsPagedKey,
      activeDetailKey,
    ]) {
      seedQuery(queryClient, key);
    }

    __testing.invalidateLiveTopic(queryClient, "import_jobs");

    expect(queryClient.getQueryState(executionsLiveKey)?.isInvalidated).toBe(
      true,
    );
    expect(queryClient.getQueryState(eventsLiveKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(activeDetailKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(executionsPagedKey)?.isInvalidated).toBe(
      false,
    );
    expect(queryClient.getQueryState(eventsPagedKey)?.isInvalidated).toBe(false);
  });

  it("WebSocket URL은 API origin의 /v1/ops/live이고 query에 아무것도 싣지 않는다", () => {
    const url = new URL(__testing.buildOpsLiveUrl());

    expect(url.protocol).toBe("ws:");
    expect(url.pathname).toBe("/v1/ops/live");
    expect(url.search).toBe("");
  });

  it("common 상태를 Map 배지 상태로 옮긴다", () => {
    expect(__testing.connectionState("idle")).toBe("connecting");
    expect(__testing.connectionState("offline")).toBe("reconnecting");
    expect(__testing.connectionState("polling")).toBe("polling");
    expect(__testing.connectionState("unauthorized")).toBe("unauthorized");
  });

  it("논리 topic을 Map 원장 topic 구독으로 바꾼다(필터 = 이벤트 data 키)", () => {
    expect(__testing.ledgerSubscriptionsFor("dagster_run:opaque,run")).toEqual([
      { topic: "x.map.import_job", filter: { dagster_run_id: "opaque,run" } },
    ]);
    expect(
      __testing.ledgerSubscriptionsFor("feature_update_request:11111111-1111-1111-1111-111111111111"),
    ).toEqual([
      {
        topic: "x.map.feature_update_request",
        filter: { request_id: "11111111-1111-1111-1111-111111111111" },
      },
      {
        topic: "x.map.import_job",
        filter: { request_id: "11111111-1111-1111-1111-111111111111" },
      },
    ]);
    expect(__testing.ledgerSubscriptionsFor("import_job_events:j1")).toEqual([
      { topic: "x.map.import_job_event", filter: { job_id: "j1" } },
    ]);
    expect(__testing.ledgerSubscriptionsFor("provider_sync")).toEqual([
      { topic: "x.map.provider_sync" },
    ]);
    const planned = __testing.planSubscriptions([
      "feature_update_requests",
      "provider_sync",
      "import_jobs",
      "dagster_runs",
    ]);
    expect(planned.map((sub) => [sub.topic, sub.filter ?? null, sub.logicals])).toEqual([
      ["x.map.feature_update_request", null, ["feature_update_requests"]],
      [
        "x.map.import_job",
        { job_kind: "feature_update_request" },
        ["feature_update_requests"],
      ],
      ["x.map.provider_sync", null, ["provider_sync"]],
      // import_jobs·dagster_runs는 같은 원장 구독 하나를 나눠 쓴다.
      ["x.map.import_job", null, ["import_jobs", "dagster_runs"]],
    ]);
    // 이름은 (topic, filter)에서 결정적이다 — filter가 바뀌면 새 이름이다.
    const again = __testing.planSubscriptions(["import_job:AAAA"]);
    const other = __testing.planSubscriptions(["import_job:bbbb"]);
    expect(again[0].filter).toEqual({ job_id: "aaaa" });
    expect(again[0].name).not.toBe(other[0].name);
    expect(__testing.planSubscriptions(["import_job:  "])).toEqual([]);
    for (const sub of planned) expect(sub.name.length).toBeLessThanOrEqual(48);
  });

  it("topic dependency를 canonical JSON 배열로 보존해 comma run id를 나누지 않는다", () => {
    const dependency = __testing.canonicalTopicDependency([
      "provider_sync",
      "dagster_run:opaque,run,id",
      "provider_sync",
    ]);

    expect(dependency).toBe(
      JSON.stringify(["dagster_run:opaque,run,id", "provider_sync"]),
    );
    expect(__testing.topicsFromDependency(dependency)).toEqual([
      "dagster_run:opaque,run,id",
      "provider_sync",
    ]);
  });

  it("operation/provider/schedule/run event를 page 비종속 adapter로 라우팅한다", () => {
    const queryClient = new QueryClient();
    const invalidateOperation = vi.fn();
    const invalidateProviderDataset = vi.fn();
    const invalidateDagsterRun = vi.fn();
    const invalidateSchedule = vi.fn();
    const adapter = {
      invalidateOperation,
      invalidateProviderDataset,
      invalidateDagsterRun,
      invalidateSchedule,
    };

    __testing.invalidateLiveTopic(
      queryClient,
      "feature_update_requests",
      adapter,
    );
    __testing.invalidateLiveTopic(queryClient, "import_jobs", adapter);
    __testing.invalidateLiveTopic(queryClient, "provider_sync", adapter);
    __testing.invalidateLiveTopic(queryClient, "dataset_projection", adapter);
    __testing.invalidateLiveTopic(queryClient, "dagster_runs", adapter);
    __testing.invalidateLiveTopic(queryClient, "dagster_schedules", adapter);

    expect(invalidateOperation).toHaveBeenCalledTimes(3);
    expect(invalidateProviderDataset).toHaveBeenCalledTimes(3);
    expect(invalidateDagsterRun).toHaveBeenCalledTimes(1);
    expect(invalidateSchedule).toHaveBeenCalledTimes(1);
    expect(invalidateProviderDataset).toHaveBeenCalledWith(
      queryClient,
      { kind: "provider_dataset", topic: "provider_sync" },
    );
    expect(invalidateProviderDataset).toHaveBeenCalledWith(
      queryClient,
      { kind: "provider_dataset", topic: "dataset_projection" },
    );
    expect(invalidateOperation).toHaveBeenCalledWith(queryClient, {
      kind: "operation",
      topic: "import_jobs",
    });
  });

  it("feature_update_requests topic이 feature 지도/상세/admin 목록을 갱신 대상으로 만든다", () => {
    const queryClient = new QueryClient();
    const featureMapKey = ["features", "viewport", "6/54/24", "", "summary", 500];
    const featureDetailKey = ["feature", "f_1111011100_p_mock"];
    const adminFeaturesKey = ["admin-features", { page_size: 50 }];
    const pipelineOverviewKey = ["pipeline", "overview", 20];
    const pipelineExecutionsKey = ["pipeline", "executions", "live", {}];
    const datasetsKey = ["ops-datasets"];
    const datasetDetailKey = [
      "ops-dataset",
      "kor-travel-transport",
      "transport_highway_incidents",
      "full_snapshot",
    ];

    seedQuery(queryClient, featureMapKey);
    seedQuery(queryClient, featureDetailKey);
    seedQuery(queryClient, adminFeaturesKey);
    seedQuery(queryClient, pipelineOverviewKey);
    seedQuery(queryClient, pipelineExecutionsKey);
    seedQuery(queryClient, datasetsKey);
    seedQuery(queryClient, datasetDetailKey);

    __testing.invalidateLiveTopic(queryClient, "feature_update_requests");

    expect(queryClient.getQueryState(featureMapKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(featureDetailKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(adminFeaturesKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(pipelineOverviewKey)?.isInvalidated).toBe(
      true,
    );
    expect(queryClient.getQueryState(pipelineExecutionsKey)?.isInvalidated).toBe(
      true,
    );
    expect(queryClient.getQueryState(datasetsKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(datasetDetailKey)?.isInvalidated).toBe(true);
  });

  it("feature_update_request 단건 topic도 feature surface를 갱신 대상으로 만든다", () => {
    const queryClient = new QueryClient();
    const featureMapKey = ["features", "viewport", "6/54/24", "", "summary", 500];
    const featureDetailKey = ["feature", "f_1111011100_p_mock"];
    const pipelineDetailKey = [
      "pipeline",
      "execution",
      "update_request",
      "request-1",
      {},
    ];
    const datasetDetailKey = [
      "ops-dataset",
      "kor-travel-transport",
      "transport_highway_incidents",
      "full_snapshot",
    ];

    seedQuery(queryClient, featureMapKey);
    seedQuery(queryClient, featureDetailKey);
    seedQuery(queryClient, pipelineDetailKey);
    seedQuery(queryClient, datasetDetailKey);

    __testing.invalidateLiveTopic(
      queryClient,
      "feature_update_request:request-1",
    );

    expect(queryClient.getQueryState(featureMapKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(featureDetailKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(pipelineDetailKey)?.isInvalidated).toBe(
      true,
    );
    expect(queryClient.getQueryState(datasetDetailKey)?.isInvalidated).toBe(true);
  });

  it("Dagster run 단건 topic이 pipeline run 상세·목록과 datasets를 무효화한다", () => {
    const queryClient = new QueryClient();
    const runDetailKey = ["pipeline", "dagster-run", "run-1", {}];
    const runListKey = ["pipeline", "dagster-runs", 20];
    const schedulesKey = ["pipeline", "schedules"];
    const datasetsKey = ["ops-datasets"];

    seedQuery(queryClient, runDetailKey);
    seedQuery(queryClient, runListKey);
    seedQuery(queryClient, schedulesKey);
    seedQuery(queryClient, datasetsKey);

    __testing.invalidateLiveTopic(queryClient, "dagster_run:run-1");

    expect(queryClient.getQueryState(runDetailKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(runListKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(schedulesKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(datasetsKey)?.isInvalidated).toBe(true);
  });

  it("Dagster aggregate topic도 선택 run 상세를 무효화한다", () => {
    const queryClient = new QueryClient();
    const runDetailKey = ["pipeline", "dagster-run", "run-active", {}];

    seedQuery(queryClient, runDetailKey);
    __testing.invalidateLiveTopic(queryClient, "dagster_runs");

    expect(queryClient.getQueryState(runDetailKey)?.isInvalidated).toBe(true);
  });

  it("provider/dataset projection과 Dagster schedule topic이 canonical 운영 query를 무효화한다", () => {
    const queryClient = new QueryClient();
    const datasetsKey = ["ops-datasets"];
    const datasetDetailKey = [
      "ops-dataset",
      "kor-travel-transport",
      "transport_highway_incidents",
      "full_snapshot",
    ];
    const schedulesKey = ["pipeline", "schedules"];
    const overviewKey = ["pipeline", "overview", 10];

    for (const key of [
      datasetsKey,
      datasetDetailKey,
      schedulesKey,
      overviewKey,
    ]) {
      seedQuery(queryClient, key);
    }

    __testing.invalidateLiveTopic(queryClient, "provider_sync");
    __testing.invalidateLiveTopic(queryClient, "dataset_projection");
    __testing.invalidateLiveTopic(queryClient, "dagster_schedules");

    expect(queryClient.getQueryState(datasetsKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(datasetDetailKey)?.isInvalidated).toBe(
      true,
    );
    expect(queryClient.getQueryState(schedulesKey)?.isInvalidated).toBe(true);
    expect(queryClient.getQueryState(overviewKey)?.isInvalidated).toBe(true);
  });
});
