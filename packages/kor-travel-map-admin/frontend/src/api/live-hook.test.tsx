// @vitest-environment jsdom

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useOpsLiveInvalidation } from "./live";

type Sent = { type: string; id?: string; subs?: Array<Record<string, unknown>> };

class FakeSocket {
  static instances: FakeSocket[] = [];
  onopen: ((event: unknown) => void) | null = null;
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  onerror: ((event: unknown) => void) | null = null;
  sent: Sent[] = [];
  closed = false;

  constructor(
    readonly url: string,
    readonly protocols: string[],
  ) {
    FakeSocket.instances.push(this);
  }

  send(data: string) {
    this.sent.push(JSON.parse(data) as Sent);
  }

  close() {
    this.closed = true;
  }

  receive(message: Record<string, unknown>) {
    this.onmessage?.({ data: JSON.stringify(message) });
  }
}

function wrapper(queryClient: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
  };
}

describe("useOpsLiveInvalidation (common useOpsLive)", () => {
  beforeEach(() => {
    FakeSocket.instances = [];
    vi.stubGlobal("WebSocket", FakeSocket);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/v1/ops/capabilities")) {
          return Response.json({
            data: { ops_contract: 1, capabilities: ["live"], topics: [], actions: [] },
            meta: { request_id: "r", duration_ms: 1, live_cursor: "100", ledger_id: "ledger-1" },
          });
        }
        if (url.includes("/api/ops/live-ticket")) {
          return Response.json({ data: { ticket: "kt1.payload.sig", protocol: "kt-ops-live.v1" } });
        }
        return new Response(null, { status: 404 });
      }),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("cursor를 since로 구독하고, 이벤트가 오면 그 논리 topic의 query를 무효화한다", async () => {
    const queryClient = new QueryClient();
    const runKey = ["pipeline", "dagster-run", "run-1"];
    queryClient.setQueryData(runKey, { ok: true });

    const { result } = renderHook(
      () => useOpsLiveInvalidation({ topics: ["dagster_run:run-1"] }),
      { wrapper: wrapper(queryClient) },
    );

    await waitFor(() => expect(FakeSocket.instances).toHaveLength(1));
    const socket = FakeSocket.instances[0];
    expect(socket.url).toBe("ws://127.0.0.1:12701/v1/ops/live");
    expect(socket.protocols).toEqual(["kt-ops-live.v1", "kt1.payload.sig"]);
    // cursor를 읽은 뒤 스냅샷 query를 한 번 다시 읽는다(cursor가 스냅샷보다 앞선다).
    expect(queryClient.getQueryState(runKey)?.isInvalidated).toBe(true);
    queryClient.setQueryData(runKey, { ok: true });

    act(() => {
      socket.receive({
        type: "hello",
        conn_id: "c",
        ledger_id: "ledger-1",
        server_time: "2026-12-12T10:00:00.000+09:00",
        lease_expires_at: "2026-12-12T10:15:00.000+09:00",
        hb_interval_ms: 15000,
        max_frame_bytes: 65536,
        replay: { purged_through: "0", max_events: 1000 },
        topics_allowed: ["x.map.import_job"],
      });
    });
    await waitFor(() => expect(result.current.state).toBe("live"));
    const subscribe = socket.sent.find((frame) => frame.type === "subscribe");
    expect(subscribe?.subs).toEqual([
      expect.objectContaining({
        topic: "x.map.import_job",
        filter: { dagster_run_id: "run-1" },
        since: "100",
      }),
    ]);
    const subId = String(subscribe?.subs?.[0]?.sub_id);

    act(() => {
      socket.receive({
        type: "event",
        sub_ids: [subId],
        topic: "x.map.import_job",
        key: "job-1",
        seq: "101",
        ts: "2026-12-12T10:00:01.000+09:00",
        kind: "changed",
        v: 1,
        data: { job_id: "job-1", dagster_run_id: "run-1" },
        data_ref: null,
      });
    });
    expect(queryClient.getQueryState(runKey)?.isInvalidated).toBe(true);
  });

  it("topic이 없으면 연결하지 않고 disabled다", () => {
    const queryClient = new QueryClient();
    const { result } = renderHook(() => useOpsLiveInvalidation({ topics: [] }), {
      wrapper: wrapper(queryClient),
    });
    expect(result.current.state).toBe("disabled");
    expect(FakeSocket.instances).toHaveLength(0);
  });
});
