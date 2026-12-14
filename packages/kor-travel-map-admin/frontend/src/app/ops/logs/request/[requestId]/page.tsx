"use client";

import { RequestTimeline, type OpsEnvelope, type OpsTimelineData } from "@kor-travel/ui/ops";
import { QueryClient, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { getJson } from "@/api/client";
import { AdminShell } from "@/components/admin-shell";

export default function LogRequestPage() {
  const { requestId } = useParams<{ requestId: string }>();
  // 세션 경계가 상세 화면을 닫으면 이전 계정의 조회 결과도 함께 폐기한다.
  const [details] = useState(() => new QueryClient({
    defaultOptions: { queries: { gcTime: 0, retry: false } },
  }));
  const query = useQuery({
    queryKey: ["ops", "timeline", requestId],
    queryFn: ({ signal }) => getJson<OpsEnvelope<OpsTimelineData>>(
      `/v1/ops/timeline/${encodeURIComponent(requestId)}`,
      { signal },
    ),
  }, details);

  return (
    <AdminShell title="요청 타임라인" description={requestId}>
      <Link href="/ops/logs" className="mb-4 inline-block underline">운영 로그로 돌아가기</Link>
      <RequestTimeline
        data={query.data?.data}
        sources={query.data?.meta.sources}
        isLoading={query.isLoading}
        isError={query.isError}
        onRetry={() => void query.refetch()}
        refHref={(item) => item.kind === "call" && item.app === "map"
          ? `/ops/logs/calls/${encodeURIComponent(item.ref)}`
          : undefined}
      />
    </AdminShell>
  );
}
