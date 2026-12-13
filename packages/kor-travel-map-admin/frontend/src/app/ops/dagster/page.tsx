// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench · design-system: design.md · designed-as-app
import { AdminShell } from "@/components/admin-shell";
import { CommonDagsterPanel } from "@/components/common-dagster-panel";
import { adminDocumentTitle } from "@/lib/admin-nav";
import { DagsterRunDetail } from "../pipeline/events-panel";

export const metadata = { title: adminDocumentTitle("/ops/dagster", "Dagster 카탈로그") };

export default async function DagsterPage({ searchParams }: {
  searchParams: Promise<{ run?: string }>;
}) {
  const { run } = await searchParams;
  return (
    <AdminShell
      title="Dagster 카탈로그"
    >
      {typeof run === "string" && /^[a-zA-Z0-9_-]{1,128}$/.test(run) && (
        <DagsterRunDetail runId={run} />
      )}
      <CommonDagsterPanel />
    </AdminShell>
  );
}
