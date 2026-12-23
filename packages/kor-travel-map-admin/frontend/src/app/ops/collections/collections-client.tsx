"use client";

import { OPS_COLLECTIONS_LABEL } from "@kor-travel/ui/ops";
import { OpsCollectionsScreen, type OpsCollectionsView } from "@kor-travel/ui/ops-collections";

import { mapOps } from "@/api/map-ops";
import type { MapAccess } from "@/api/map-ops-actions";
import { AdminShell } from "@/components/admin-shell";
import { MapControlSession, useMapAccess, useMapControls } from "@/components/map-ops-controls";
import { MAP_COLLECTIONS_HREF } from "@/lib/admin-nav";

const LINKS = {
  list: MAP_COLLECTIONS_HREF,
  load: `${MAP_COLLECTIONS_HREF}/load`,
  detail: (schedule: string) => `${MAP_COLLECTIONS_HREF}/${encodeURIComponent(schedule)}`,
};

function Screen({ access, view }: { access: MapAccess; view: OpsCollectionsView }) {
  // 저장한 뒤 다시 읽기는 공용 화면이 한다.
  const { actions } = useMapControls(access, () => undefined);
  return (
    <OpsCollectionsScreen
      actions={access.actions.has("schedule.set_cron") ? actions : undefined}
      links={LINKS}
      read={mapOps.read}
      view={view}
    />
  );
}

function Content({ view }: { view: OpsCollectionsView }) {
  const access = useMapAccess();
  return access ? <Screen access={access} view={view} /> : null;
}

/** 수집 일정, 부하, 수집 설명. 주기를 바꾸는 규칙과 화면은 공용 코드가 정한다. */
export function CollectionsClient({ view }: { view: OpsCollectionsView }) {
  return (
    <AdminShell title={OPS_COLLECTIONS_LABEL}>
      <MapControlSession>
        <Content view={view} />
      </MapControlSession>
    </AdminShell>
  );
}
