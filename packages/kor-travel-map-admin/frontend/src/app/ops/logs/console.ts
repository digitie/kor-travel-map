import { isOpsAccessDenied, matchesLogFilters, projectOpsLog, redactText } from "@kor-travel/ui/ops";
import type {
  OpsTimelineLinks,
  OpsLogConsoleProps,
  OpsLogListData,
  OpsLogQuery,
  OpsLogRecord,
  OpsSourceStatus,
} from "@kor-travel/ui/ops";

import { mapOps } from "@/api/map-ops";

export const timelineLinks: OpsTimelineLinks = {
  refHref: (item) => item.kind === "call" && item.app === "map" && /^c_[a-f0-9]{32}$/.test(item.ref)
    ? "/ops/logs/calls/" + encodeURIComponent(item.ref)
    : undefined,
};

export const loadTimeline: OpsLogConsoleProps["loadTimeline"] = async (id, signal) => {
  if (!/^[A-Za-z0-9_.:-]{1,128}$/.test(id) || id === "." || id === "..") {
    throw new Error("요청 ID를 확인하세요.");
  }
  const { data, meta } = await mapOps.logs.loadTimeline(id, signal);
  if (data.request_id !== id) throw new Error("다른 요청의 타임라인입니다.");
  // 요청 행에는 저장 행 ID가 올 수 있다. 공용 타임라인은 검증된 요청 ID를 사용한다.
  const items = data.items.map(({ kind, app, ref, at, summary, level }) => ({
    kind, app, at, level, summary: redactText(summary),
    ref: kind === "request" ? id : ref,
  }));
  return { data: { request_id: id, items }, meta };
};

export function publicLog(row: OpsLogRecord): OpsLogRecord {
  const safe = projectOpsLog(row);
  return {
    ...safe,
    message: redactText(safe.message),
    logger: safe.logger && redactText(safe.logger),
    event: safe.event && redactText(safe.event),
  };
}

type StoredSource = Exclude<OpsLogRecord["source"], "run">;
const stored: StoredSource[] = ["system", "audit", "request"];
const sampleSize = 100;

function readSource(
  source: StoredSource,
  min_level: OpsLogQuery["min_level"],
  signal: AbortSignal,
) {
  const filters = { source, min_level, page_size: sampleSize };
  return mapOps.read<OpsLogListData>(signal, "/logs", filters);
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
      if (isOpsAccessDenied(error)) throw error;
      statuses.push({ name, status: "unavailable", checked_at: new Date().toISOString() });
      continue;
    }
    const page = result.value;
    meta ??= page.meta;
    statuses.push(...(page.meta.sources ?? []));
    for (const row of page.data.items) {
      if (row.source !== name) continue;
      // 실행 탭은 실행 ID가 기록된 시스템 로그의 부분집합이다. 전체에서는 중복하지 않는다.
      if (query.source === "run" && !row.run_id) continue;
      rows.push(publicLog(row));
    }
  }
  if (!meta) throw new Error("로그 원천 조회 실패");
  const since = Date.parse(meta.generated_at ?? new Date().toISOString()) - query.minutes * 60_000;
  const items = rows
    .filter((row) => Date.parse(row.at) >= since && matchesLogFilters(row, { source: row.source, q: query.q }))
    .sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
  return { items, meta: { ...meta, sources: statuses } };
}

// 표본과 쪽 위치는 현재 화면에만 보관한다. 새 조회·필터 변경은 항상 새 표본에서 시작한다.
export function createLogReader(): OpsLogConsoleProps["loadLogs"] {
  let snapshot: Awaited<ReturnType<typeof sample>> | undefined;
  let previous = "";
  return async (query, signal) => {
    signal.throwIfAborted();
    const key = JSON.stringify([query.source, query.minutes, query.min_level, query.q, query.page_size]);
    if (!query.cursor) {
      snapshot = undefined;
      const fresh = await sample(query, signal);
      signal.throwIfAborted();
      snapshot = fresh;
      previous = key;
    }
    if (!snapshot || previous !== key) throw new Error("로그 조회 기준이 변경됐습니다.");
    const start = Number(query.cursor ?? 0);
    if (
      !Number.isSafeInteger(start) ||
      start < 0 ||
      (query.cursor != null && String(start) !== query.cursor) ||
      start % query.page_size !== 0 ||
      (start > 0 && start >= snapshot.items.length)
    ) {
      throw new Error("로그 조회 위치가 올바르지 않습니다.");
    }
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
