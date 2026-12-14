import type {
  OpsEnvelope,
  OpsLogConsoleProps,
  OpsLogListData,
  OpsLogQuery,
  OpsLogRecord,
  OpsSourceStatus,
} from "@kor-travel/ui/ops";

import { getJson, pathWithQuery } from "@/api/client";

export const loadTimeline: OpsLogConsoleProps["loadTimeline"] = (id, signal) =>
  getJson(`/v1/ops/timeline/${encodeURIComponent(id)}`, { signal });

type StoredSource = Exclude<OpsLogRecord["source"], "run">;
const stored: StoredSource[] = ["system", "audit", "request"];
const sampleSize = 100;

function readSource(
  source: StoredSource,
  min_level: OpsLogQuery["min_level"],
  signal: AbortSignal,
) {
  const filters = { source, min_level, page_size: sampleSize };
  return getJson<OpsEnvelope<OpsLogListData>>(pathWithQuery("/v1/ops/logs", filters), { signal });
}

function matches(row: OpsLogRecord, term: string) {
  return (
    !term ||
    [row.message, row.logger, row.event, row.request_id, row.run_id].some((field) =>
      field?.toLowerCase().includes(term),
    )
  );
}

// 각 원천의 최신 표본을 한 번 병합한다. 원천별 서버 커서는 서로 교환할 수 없다.
async function sample(query: OpsLogQuery, signal: AbortSignal) {
  const sources: StoredSource[] =
    query.source === "all" ? stored : [query.source === "run" ? "system" : query.source];
  const responses = await Promise.allSettled(
    sources.map((source) => readSource(source, query.min_level, signal)),
  );
  signal.throwIfAborted();
  const rows: OpsLogRecord[] = [];
  const statuses: OpsSourceStatus[] = [];
  let meta;
  for (const [index, result] of responses.entries()) {
    const name = sources[index]!;
    if (result.status === "rejected") {
      const error = result.reason;
      if (error?.status === 401 || error?.status === 403) throw error;
      statuses.push({ name, status: "unavailable", checked_at: new Date().toISOString() });
      continue;
    }
    const page = result.value;
    meta ??= page.meta;
    statuses.push(...(page.meta.sources ?? []));
    for (const row of page.data.items) {
      if (row.source !== name) continue;
      // 실행 탭은 실행 ID가 기록된 시스템 로그의 부분집합이다. 전체에서는 중복하지 않는다.
      if (query.source !== "run" || row.run_id) rows.push(row);
    }
  }
  if (!meta) throw new Error("로그 원천 조회 실패");
  const term = query.q?.trim().toLowerCase() ?? "";
  const since = Date.parse(meta.generated_at ?? new Date().toISOString()) - query.minutes * 60_000;
  const items = rows
    .filter((row) => Date.parse(row.at) >= since && matches(row, term))
    .sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
  return { items, meta: { ...meta, sources: statuses } };
}

// 표본과 쪽 위치는 현재 화면에만 보관한다. 새 조회·필터 변경은 항상 새 표본에서 시작한다.
export function createLogReader(): OpsLogConsoleProps["loadLogs"] {
  let snapshot: Awaited<ReturnType<typeof sample>> | undefined;
  return async (query, signal) => {
    if (!query.cursor) {
      snapshot = undefined;
      const fresh = await sample(query, signal);
      signal.throwIfAborted();
      snapshot = fresh;
    }
    if (!snapshot) throw new Error("로그 조회 기준이 변경됐습니다.");
    const start = Number(query.cursor ?? 0);
    const end = start + query.page_size;
    return {
      data: { items: snapshot.items.slice(start, end), first_cursor: "0" },
      meta: {
        ...snapshot.meta,
        page: {
          page_size: query.page_size,
          next_cursor: end < snapshot.items.length ? String(end) : null,
        },
      },
    };
  };
}
