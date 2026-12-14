import { AdminShell } from "@/components/admin-shell";
import { MapControlSession } from "@/components/map-ops-controls";
import { adminDocumentTitle } from "@/lib/admin-nav";

import { MapFailures } from "./map-failures";

export const metadata = { title: adminDocumentTitle("/ops/failures", "실패 알림") };

export default async function FailuresPage({ searchParams }: {
  searchParams: Promise<{ signature?: string | string[] }>;
}) {
  const { signature } = await searchParams;
  return (
    <AdminShell title="실패 알림" section="수집 파이프라인">
      <MapControlSession>
        <MapFailures signature={signature} />
      </MapControlSession>
    </AdminShell>
  );
}
