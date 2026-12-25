import { createOpsSampleLogReader, redactText } from "@kor-travel/ui/ops";
import type { OpsTimelineLinks, OpsLogConsoleProps, OpsLogListData } from "@kor-travel/ui/ops";

import { mapOps } from "@/api/map-ops";

export const timelineLinks: OpsTimelineLinks = {
  refHref: (item) => item.kind === "call" && item.app === "map" && /^c_[a-f0-9]{32}$/.test(item.ref)
    ? "/ops/logs/calls/" + encodeURIComponent(item.ref)
    : undefined,
};

export const loadTimeline: OpsLogConsoleProps["loadTimeline"] = async (id, signal) => {
  if (!/^[A-Za-z0-9_.:-]{1,128}$/.test(id) || id === "." || id === "..") {
    throw new Error("요청 번호를 확인하세요.");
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

export { projectOpsSampleLog as publicLog } from "@kor-travel/ui/ops";

export function createLogReader(): OpsLogConsoleProps["loadLogs"] {
  return createOpsSampleLogReader((filters, signal) =>
    mapOps.read<OpsLogListData>(signal, "/logs", filters),
  );
}
