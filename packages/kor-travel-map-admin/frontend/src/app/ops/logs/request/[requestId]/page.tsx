"use client";

import { RequestTimeline, type OpsEnvelope, type OpsTimelineData } from "@kor-travel/ui/ops";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";

import { getJson } from "@/api/client";
import { AdminShell } from "@/components/admin-shell";

export default function LogRequestPage() {
  const { requestId } = useParams<{ requestId: string }>();
  const query = useQuery({
    queryKey: ["ops", "timeline", requestId],
    queryFn: ({ signal }) => getJson<OpsEnvelope<OpsTimelineData>>(
      `/v1/ops/timeline/${encodeURIComponent(requestId)}`,
      { signal },
    ),
  });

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
