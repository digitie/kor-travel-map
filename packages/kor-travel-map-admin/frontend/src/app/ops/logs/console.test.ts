import type { OpsLogQuery, OpsLogRecord } from "@kor-travel/ui/ops";
import { beforeEach, expect, it, vi } from "vitest";

import { createLogReader, loadTimeline, timelineLinks } from "./console";

const read = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({
  pathWithQuery: (_: string, params: URLSearchParams) => new URLSearchParams(params),
  getJson: (params: URLSearchParams, options: RequestInit) =>
    read(params.get("source"), params.get("min_level"), options.signal),
}));
const query: OpsLogQuery = { source: "all", minutes: 60, page_size: 1 };
const signal = new AbortController().signal;
const meta = {
  generated_at: "2026-12-14T09:00:00Z",
  duration_ms: 2,
  request_id: "query",
  page: { page_size: 100, total: 500, next_cursor: "other" },
};
function row(source: OpsLogRecord["source"], at: string): OpsLogRecord {
  return {
    log_id: source,
    source,
    at: "2026-12-14T" + at + "Z",
    level: "WARNING",
    message: "오류",
  };
}
beforeEach(() => {
  read.mockReset().mockImplementation(async (source: string) => {
    const items =
      source === "system"
        ? [{ ...row("system", "08:47:00"), run_id: "run-ABC", logger: "jobs", event: "timeout" }]
        : source === "request"
          ? [{ ...row("request", "08:52:00"), request_id: "trace" }]
          : [row("audit", "07:59:59")];
    return { data: { items }, meta };
  });
});

it("저장 원천만 조회하고 시간순으로 병합한다. 이전 쪽도 같은 표본을 쓴다", async () => {
  const load = createLogReader();
  const first = await load(query, signal);
  expect(first.data.items.map((r) => r.source)).toEqual(["request"]);
  expect(first.meta.page?.total).toBeUndefined();
  expect(first.data.counts).toBeUndefined();
  expect(first.meta.page?.next_cursor).toBeTruthy();
  const second = await load(
    { ...query, cursor: first.meta.page?.next_cursor ?? undefined },
    signal,
  );
  expect(second.data.items.map((r) => r.source)).toEqual(["system"]);
  expect(second.meta.page?.next_cursor).toBeNull();
  const back = await load({ ...query, cursor: first.data.first_cursor ?? undefined }, signal);
  expect(back.data).toEqual(first.data);
  expect(read.mock.calls.map(([source]) => source)).toEqual(["system", "audit", "request"]);
  await load(query, signal);
  expect(read).toHaveBeenCalledTimes(6);
});

it("실행 ID가 있는 시스템 로그와 요청 ID, 로거, 이벤트, 메시지를 검색한다", async () => {
  const load = createLogReader();
  for (const q of ["run-abc", "TIMEOUT", "jobs", "오류"]) {
    const result = await load({ ...query, source: "run", min_level: "WARNING", q }, signal);
    expect(result.data.items.map((r) => r.run_id)).toEqual(["run-ABC"]);
  }
  expect(read).toHaveBeenCalledWith("system", "WARNING", signal);
  expect((await load({ ...query, q: "trace" }, signal)).data.items[0]?.source).toBe("request");
  expect((await load({ ...query, minutes: 5 }, signal)).data.items).toEqual([]);
});

it("원천 일부의 실패와 전체 실패, 접근 거절, 취소를 구별한다", async () => {
  const load = createLogReader();
  read.mockRejectedValueOnce(new Error("offline"));
  const partial = await load(query, signal);
  expect(partial.data.items[0]?.source).toBe("request");
  expect(partial.meta.sources?.[0]).toMatchObject({ name: "system", status: "unavailable" });
  read.mockRejectedValueOnce({ status: 403 });
  await expect(load(query, signal)).rejects.toMatchObject({ status: 403 });
  read.mockRejectedValue(new Error("offline"));
  await expect(load(query, signal)).rejects.toThrow();
  await expect(load(query, AbortSignal.abort())).rejects.toMatchObject({ name: "AbortError" });
});

it("잘못된 위치와 필터가 달라진 표본 커서를 거부한다", async () => {
  const load = createLogReader();
  await load(query, signal);
  for (const cursor of ["-1", "01", "1.5", "99", "NaN"]) {
    await expect(load({ ...query, cursor }, signal)).rejects.toThrow();
  }
  await expect(load({ ...query, q: "다른 검색", cursor: "1" }, signal)).rejects.toThrow();
});

it("가린 값으로 검색해 비공개 문자열로 행의 존재를 추측할 수 없다", async () => {
  read.mockResolvedValue({
    data: { items: [{ ...row("system", "08:53:00"), message: "https://example.test/?token=hidden418" }] },
    meta,
  });
  const load = createLogReader();
  const filters = { ...query, source: "system" as const };
  expect((await load({ ...filters, q: "hidden418" }, signal)).data.items).toHaveLength(0);
  const masked = await load({ ...filters, q: "redacted" }, signal);
  expect(masked.data.items[0]?.message).toBe("https://example.test/?token=[REDACTED]");
});

it("표본에서 비공개 상세와 작업자 정보를 제거한다", async () => {
  read.mockResolvedValue({
    data: { items: [{ ...row("system", "08:53:00"), actor: "internal", detail: { note: "private" } }] },
    meta,
  });
  const page = await createLogReader()({ ...query, source: "system" }, signal);
  expect(page.data.items[0]).not.toHaveProperty("actor");
  expect(page.data.items[0]).not.toHaveProperty("detail");
});

it("이전 요청 행의 참조만 바꾸고 Map 호출 상세 링크를 보존한다", async () => {
  const id = "legacy-trace";
  const call = "c_" + "a".repeat(32);
  const item = { app: "map", at: meta.generated_at, summary: "조회" };
  const items = [
    { ...item, kind: "request", ref: "r_legacy" },
    { ...item, kind: "call", ref: call },
  ];
  read.mockResolvedValueOnce({ data: { request_id: id, items }, meta });
  const result = await loadTimeline(id, signal);
  expect(result.data.items.map((row) => row.ref)).toEqual([id, call]);
  expect(timelineLinks.refHref?.(result.data.items[1]!)).toBe("/ops/logs/calls/" + call);
  expect(timelineLinks.refHref?.({ ...result.data.items[1]!, app: "other" })).toBeUndefined();
  read.mockResolvedValueOnce({ data: { request_id: "other", items }, meta });
  await expect(loadTimeline(id, signal)).rejects.toThrow();
});
