"use client";

import {
  isValidRequestId,
  OpsRequestTimelineScreen,
  RequestTimeline,
  useOpsQuery,
} from "@kor-travel/ui/ops";
import Link from "next/link";
import { useParams } from "next/navigation";

import { useMapAccess } from "@/components/map-ops-controls";
import { AdminShell } from "@/components/admin-shell";

import { loadTimeline, timelineLinks } from "../../console";

// 기존 Map 호출 기록의 짧은 상관 ID도 상세 링크에서 읽을 수 있어야 한다.
function MapCorrelationTimeline({ requestId }: { requestId: string }) {
  const query = useOpsQuery(requestId, signal => loadTimeline(requestId, signal));
  return (
    <RequestTimeline
      data={query.data?.data}
      sources={query.data?.meta.sources}
      isLoading={query.loading}
      isError={query.failed}
      onRetry={query.retry}
      refHref={timelineLinks.refHref}
    />
  );
}

export default function LogRequestPage() {
  const { requestId } = useParams<{ requestId: string }>();
  const access = useMapAccess();
  if (!access?.capabilities.has("logs")) return <p role="alert">로그 조회 권한이 없습니다.</p>;
  return (
    <AdminShell title="요청 타임라인" description={requestId}>
      <Link href="/ops/logs" className="mb-4 inline-block underline">운영 로그로 돌아가기</Link>
      {isValidRequestId(requestId) ? (
        <OpsRequestTimelineScreen requestId={requestId} loadTimeline={loadTimeline} links={timelineLinks} />
      ) : (
        <MapCorrelationTimeline requestId={requestId} />
      )}
    </AdminShell>
  );
}
