// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench · design-system: design.md · designed-as-app
import { AdminShell } from "@/components/admin-shell";
import { adminDocumentTitle } from "@/lib/admin-nav";
import { MapControlSession, MapOpsLinks } from "@/components/map-ops-controls";
import { MapOverview } from "./map-overview";

export const metadata = { title: adminDocumentTitle("/ops", "운영 개요") };

export default function OpsPage() {
  return (
    <AdminShell
      title="운영 개요"
    >
      <MapControlSession>
        <MapOpsLinks />
        <MapOverview />
      </MapControlSession>
    </AdminShell>
  );
}
