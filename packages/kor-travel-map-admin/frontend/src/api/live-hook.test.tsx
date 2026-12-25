// @vitest-environment jsdom

import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useMapLogLive, useOpsLiveInvalidation } from "./live";
import { subscribeMapOps } from "./map-ops";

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
    // 이벤트발 무효화는 논리 topic별 trailing throttle(500 ms) 뒤에 한 번이다.
    expect(queryClient.getQueryState(runKey)?.isInvalidated).toBe(false);
    await waitFor(() => expect(queryClient.getQueryState(runKey)?.isInvalidated).toBe(true));
  });

  it("첫 query가 진행 중이면 cursor 뒤에서 스냅샷을 새로 읽는다", async () => {
    const queryClient = new QueryClient();
    const queryKey = ["pipeline", "dagster-run", "run-1"];
    const initialFetch = vi.fn(
      ({ signal }: { signal: AbortSignal }) =>
        new Promise<string>((resolve, reject) => {
          if (signal.aborted) {
            reject(signal.reason);
            return;
          }
          signal.addEventListener("abort", () => reject(signal.reason), { once: true });
          if (initialFetch.mock.calls.length > 1) resolve("after cursor");
        }),
    );
    renderHook(() => {
      const query = useQuery({ queryKey, queryFn: initialFetch });
      useOpsLiveInvalidation({ topics: ["dagster_run:run-1"] });
      return query;
    }, { wrapper: wrapper(queryClient) });

    await waitFor(() => expect(queryClient.getQueryData(queryKey)).toBe("after cursor"));
    expect(initialFetch).toHaveBeenCalledTimes(2);
    expect(initialFetch.mock.calls[0][0].signal.aborted).toBe(true);
  });

  it("reset 뒤 capabilities가 한 번 실패해도 새 cursor로 구독을 복구한다", async () => {
    let calls = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes("/v1/ops/capabilities")) {
        calls += 1;
        if (calls === 2) return new Response(null, { status: 503 });
        return Response.json({
          data: { ops_contract: 1, capabilities: ["live"], topics: [], actions: [] },
          meta: { request_id: "r", duration_ms: 1, live_cursor: String(calls), ledger_id: "ledger-1" },
        });
      }
      return Response.json({ data: { ticket: "kt1.payload.sig" } });
    }));
    const { result } = renderHook(
      () => useOpsLiveInvalidation({ topics: ["dagster_run:run-1"] }),
      { wrapper: wrapper(new QueryClient()) },
    );
    function hello(socket: FakeSocket) {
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
    }
    await waitFor(() => expect(FakeSocket.instances).toHaveLength(1));
    const first = FakeSocket.instances[0];
    act(() => hello(first));
    await waitFor(() => expect(first.sent.some((frame) => frame.type === "subscribe")).toBe(true));
    const sub = first.sent.find((frame) => frame.type === "subscribe")?.subs?.[0];
    act(() => first.receive({ type: "reset", sub_id: sub?.sub_id, reason: "window_exceeded" }));
    await waitFor(() => expect(calls).toBe(2));
    expect(result.current.state).not.toBe("live");
    await waitFor(() => expect(FakeSocket.instances).toHaveLength(2), { timeout: 2500 });
    const second = FakeSocket.instances[1];
    act(() => hello(second));
    await waitFor(() => expect(second.sent.some((frame) => frame.type === "subscribe")).toBe(true));
    expect(second.sent.find((frame) => frame.type === "subscribe")?.subs?.[0]?.since).toBe("3");
  });

  it("cursor 조회가 실패하면 소켓을 열지 않고 재시도하며 '실시간'으로 보이지 않는다", async () => {
    let capabilityCalls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/v1/ops/capabilities")) {
          capabilityCalls += 1;
          if (capabilityCalls === 1) return new Response(null, { status: 503 });
          return Response.json({
            data: { ops_contract: 1, capabilities: ["live"], topics: [], actions: [] },
            meta: { request_id: "r", duration_ms: 1, live_cursor: "7", ledger_id: "ledger-1" },
          });
        }
        if (url.includes("/api/ops/live-ticket")) {
          return Response.json({ data: { ticket: "kt1.payload.sig" } });
        }
        return new Response(null, { status: 404 });
      }),
    );
    const queryClient = new QueryClient();
    const { result } = renderHook(() => useOpsLiveInvalidation({ topics: ["provider_sync"] }), {
      wrapper: wrapper(queryClient),
    });
    await waitFor(() => expect(capabilityCalls).toBe(1));
    expect(FakeSocket.instances).toHaveLength(0);
    expect(result.current.state).toBe("reconnecting");
    expect(result.current.mode).toBe("standby");
    await waitFor(() => expect(FakeSocket.instances).toHaveLength(1), { timeout: 3000 });
    expect(capabilityCalls).toBe(2);
  });

  it("BFF가 live 꺼짐(비밀 없음)이면 WS를 접고 원장 polling 전용 transport로 무효화를 이어 간다", async () => {
    let ticketCalls = 0;
    const polls: Array<Array<Record<string, unknown>>> = [];
    const decodeSubs = (url: string) => {
      const param = new URL(url, "http://localhost").searchParams.get("subs") ?? "";
      const padded = param.replaceAll("-", "+").replaceAll("_", "/");
      return JSON.parse(atob(padded + "=".repeat((4 - (padded.length % 4)) % 4))) as Array<Record<string, unknown>>;
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/v1/ops/capabilities")) {
          return Response.json({
            data: { ops_contract: 1, capabilities: ["live"], topics: [], actions: [] },
            meta: { request_id: "r", duration_ms: 1, live_cursor: "1", ledger_id: "ledger-1" },
          });
        }
        if (url.includes("/api/ops/live-ticket")) {
          ticketCalls += 1;
          return Response.json({ live_disabled: true });
        }
        if (url.includes("/api/proxy/v1/ops/live/events")) {
          const specs = decodeSubs(url);
          polls.push(specs);
          const subId = String(specs[0]?.sub_id);
          return Response.json({
            data: {
              ledger_id: "ledger-1",
              delivered_through: { [subId]: "2" },
              resets: [],
              events:
                polls.length === 1
                  ? [
                      {
                        sub_ids: [subId],
                        topic: "x.map.provider_sync",
                        key: "provider_sync",
                        seq: "2",
                        ts: "2026-12-13T10:00:01.000+09:00",
                        kind: "changed",
                        v: 1,
                        data: {},
                        data_ref: null,
                      },
                    ]
                  : [],
            },
          });
        }
        return new Response(null, { status: 404 });
      }),
    );
    const queryClient = new QueryClient();
    const datasetsKey = ["ops-datasets"];
    const { result } = renderHook(() => useOpsLiveInvalidation({ topics: ["provider_sync"] }), {
      wrapper: wrapper(queryClient),
    });
    await waitFor(() => expect(result.current.state).toBe("polling"));
    expect(result.current.mode).toBe("polling");
    expect(ticketCalls).toBe(1);
    // ticket 비밀이 없으면 WS를 다시 열지 않고(재시도 없음) cursor 위치부터 원장을 polling으로 읽는다.
    await waitFor(() => expect(polls).toHaveLength(1));
    expect(polls[0]).toEqual([
      expect.objectContaining({ topic: "x.map.provider_sync", since: "1" }),
    ]);
    queryClient.setQueryData(datasetsKey, { ok: true });
    await waitFor(() => expect(queryClient.getQueryState(datasetsKey)?.isInvalidated).toBe(true));
    expect(FakeSocket.instances).toHaveLength(0);
    expect(ticketCalls).toBe(1);
  });

  it("원장 polling이 401이면 재시도하지 않고 로그인 필요로 둔다", async () => {
    let pollCalls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/v1/ops/capabilities")) {
          return Response.json({
            data: { ops_contract: 1, capabilities: ["live"], topics: [], actions: [] },
            meta: { request_id: "r", duration_ms: 1, live_cursor: "1", ledger_id: "ledger-1" },
          });
        }
        if (url.includes("/api/ops/live-ticket")) return Response.json({ live_disabled: true });
        if (url.includes("/api/proxy/v1/ops/live/events")) {
          pollCalls += 1;
          return new Response(null, { status: 401 });
        }
        return new Response(null, { status: 404 });
      }),
    );
    const queryClient = new QueryClient();
    const { result } = renderHook(() => useOpsLiveInvalidation({ topics: ["provider_sync"] }), {
      wrapper: wrapper(queryClient),
    });
    await waitFor(() => expect(result.current.state).toBe("unauthorized"));
    expect(pollCalls).toBe(1);
    expect(FakeSocket.instances).toHaveLength(0);
  });

  it.each(["ticket", "poll"])("로그 %s 403 뒤 화면 권한을 폐기하고 재연결을 멈춘다", async mode => {
    const deny = vi.fn();
    const stop = subscribeMapOps(deny);
    const request = vi.fn(async (input: RequestInfo | URL) => {
      if (mode === "poll" && String(input).includes("live-ticket")) return Response.json({ live_disabled: true });
      return new Response(null, { status: 403 });
    });
    vi.stubGlobal("fetch", request);
    const hook = renderHook(() => useMapLogLive({
      enabled: true,
      subs: [{ name: "system", topic: "log.tail", since: "9", ledgerId: "ledger-1", filter: { source: "system" } }],
      onEvent: vi.fn(),
      onReset: vi.fn(),
    }));
    try {
      await waitFor(() => expect(hook.result.current.state).toBe("unauthorized"));
      expect(deny).toHaveBeenCalledTimes(1);
      expect(request).toHaveBeenCalledTimes(mode === "poll" ? 2 : 1);
      expect(FakeSocket.instances).toHaveLength(0);
    } finally {
      hook.unmount();
      stop();
    }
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
