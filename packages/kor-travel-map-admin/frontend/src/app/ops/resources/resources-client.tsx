"use client";

import { OpsResourceScreen, type OpsCapabilities, type OpsResources } from "@kor-travel/ui/ops";

import { mapOps } from "@/api/map-ops";
import { AdminShell } from "@/components/admin-shell";
import { MapOpsSession } from "@/components/map-ops-session";

export function ResourcesClient() {
  return (
    <AdminShell
      title="자원·실시간 지표"
      description="호스트와 컨테이너 사용량, 데이터베이스 상태와 실행 대기열"
    >
      <MapOpsSession>
        <OpsResourceScreen
          loadCapabilities={signal => mapOps.read<OpsCapabilities>(signal, "/capabilities")}
          loadResources={signal => mapOps.read<OpsResources>(signal, "/resources")}
        />
      </MapOpsSession>
    </AdminShell>
  );
}
