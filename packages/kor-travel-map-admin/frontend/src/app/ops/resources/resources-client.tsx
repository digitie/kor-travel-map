"use client";

import { OpsResourceScreen, type OpsResources } from "@kor-travel/ui/ops";

import { mapOps } from "@/api/map-ops";
import { readMapAccess } from "@/api/map-ops-actions";
import { AdminShell } from "@/components/admin-shell";
import { MapOpsSession } from "@/components/map-ops-session";

async function verifyResources(signal: AbortSignal) {
  const access = await readMapAccess(signal);
  return access?.capabilities.has("resources") ? access.revision : null;
}

export function ResourcesClient() {
  return (
    <AdminShell
      title="자원·실시간 지표"
      description="호스트와 컨테이너 사용량, 데이터베이스 상태와 실행 대기열"
    >
      <MapOpsSession verify={verifyResources}>
        <OpsResourceScreen
          loadResources={signal => mapOps.read<OpsResources>(signal, "/resources")}
        />
      </MapOpsSession>
    </AdminShell>
  );
}
