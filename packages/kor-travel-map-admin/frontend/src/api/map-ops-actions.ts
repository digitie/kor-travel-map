"use client";

import {
  createOpsActionAdapter,
  opsCapabilitiesKey,
  type OpsAllowedAction,
  type OpsCapabilities,
} from "@kor-travel/ui/ops";

import { invalidateMapOps, mapOps, verifyMapOps } from "./map-ops";

export async function readMapAccess(signal: AbortSignal) {
  const session = await verifyMapOps(signal);
  if (!session) return null;
  const { data } = await mapOps.read<OpsCapabilities>(AbortSignal.any([signal, AbortSignal.timeout(5000)]), "/capabilities");
  if (!Array.isArray(data.capabilities) || !Array.isArray(data.actions)) return null;
  return {
    capabilities: new Set(data.capabilities),
    topics: new Set(Array.isArray(data.topics) ? data.topics : []),
    actions: new Set(data.actions),
    revision: JSON.stringify([session, opsCapabilitiesKey(data)]),
  };
}

export type MapAccess = NonNullable<Awaited<ReturnType<typeof readMapAccess>>>;

// Map의 서비스 토큰과 배포별 파괴적 동작 제한은 서버가 판정한다. 행의 비활성 사유와 확인 문구도 유지한다.
const supported = {
  run: new Set(["run.cancel", "run.force_terminate", "run.reexecute"]),
  schedule: new Set(["schedule.start", "schedule.stop", "schedule.reset", "job.launch"]),
  sensor: new Set(["sensor.start", "sensor.stop"]),
  failure: new Set(["failure.ack", "failure.mute", "failure.unmute"]),
};

export function mapAllowedActions(access: MapAccess, kind: keyof typeof supported, row: OpsAllowedAction[]) {
  return row.filter(item => supported[kind].has(item.action) && access.actions.has(item.action));
}

export function mapActionAdapter(access: MapAccess, signal: AbortSignal) {
  return createOpsActionAdapter({
    failureTargetKind: "failure",
    async request(path, init) {
      // 확인창을 띄운 동안 권한이 바뀌거나 탭을 떠났으면 제출과 결과 조회 모두 중단한다.
      signal.throwIfAborted();
      const current = await readMapAccess(signal);
      signal.throwIfAborted();
      if (current?.revision !== access.revision) {
        invalidateMapOps();
        throw new Error("운영 권한을 다시 확인하세요.");
      }
      const response = await fetch("/api/proxy/v1/ops" + path, {
        ...init, credentials: "same-origin", redirect: "error", signal,
      });
      if (response.status === 401 || response.status === 403) invalidateMapOps();
      return response;
    },
  });
}
