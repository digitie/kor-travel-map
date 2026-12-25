"use client";

import { OpsListError, OutboundCallTable, publicOpsCall, useOpsQuery, type OpsCallRecord } from "@kor-travel/ui/ops";
import Link from "next/link";
import { useParams } from "next/navigation";

import { failureMessage } from "@/api/error-message";
import { mapOps } from "@/api/map-ops";
import { useMapAccess } from "@/components/map-ops-controls";
import { AdminShell } from "@/components/admin-shell";

export default function CallDetailPage() {
  const access = useMapAccess();
  if (!access?.capabilities.has("logs")) return <p role="alert">로그 조회 권한이 없습니다.</p>;
  return <CallDetail showCalls={access.capabilities.has("calls")} />;
}

function CallDetail({ showCalls }: { showCalls: boolean }) {
  const { callId } = useParams<{ callId: string }>();
  const query = useOpsQuery(callId, async signal => {
    if (!/^c_[a-f0-9]{32}$/.test(callId)) throw new Error("호출 ID를 확인하세요.");
    const { data } = await mapOps.read<OpsCallRecord>(signal, "/calls/" + encodeURIComponent(callId));
    if (data.call_id !== callId) throw new Error("다른 호출의 기록입니다.");
    return publicOpsCall(data);
  });

  return (
    <AdminShell title="API 호출 상세" description={callId}>
      {showCalls && <Link href="/ops/logs?tab=api" className="mb-4 inline-block underline">API 호출로 돌아가기</Link>}
      {query.failed ? (
        <OpsListError message={failureMessage("호출 기록을 불러오지 못했습니다.", query.error)} onRetry={query.retry} />
      ) : (
        <OutboundCallTable
          calls={query.data ? [query.data] : []}
          isLoading={query.loading}
          requestHref={(id) => "/ops/logs/request/" + encodeURIComponent(id)}
        />
      )}
    </AdminShell>
  );
}
