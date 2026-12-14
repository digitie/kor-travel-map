"use client";

import { OutboundCallTable, type OpsCallRecord, type OpsEnvelope } from "@kor-travel/ui/ops";
import { QueryClient, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { getJson } from "@/api/client";
import { AdminShell } from "@/components/admin-shell";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";

export default function CallDetailPage() {
  const { callId } = useParams<{ callId: string }>();
  // 세션 경계가 상세 화면을 닫으면 이전 계정의 조회 결과도 함께 폐기한다.
  const [details] = useState(() => new QueryClient({
    defaultOptions: { queries: { gcTime: 0, retry: false } },
  }));
  const query = useQuery({
    queryKey: ["ops", "call", callId],
    queryFn: ({ signal }) => getJson<OpsEnvelope<OpsCallRecord>>(
      `/v1/ops/calls/${encodeURIComponent(callId)}`,
      { signal },
    ),
  }, details);
  const call = query.data?.data;

  return (
    <AdminShell title="API 호출 상세" description={callId}>
      <Link href="/ops/logs?tab=api" className="mb-4 inline-block underline">API 호출로 돌아가기</Link>
      {query.isError ? (
        <Alert variant="destructive">
          <AlertDescription>호출 기록을 불러오지 못했습니다.</AlertDescription>
          <Button type="button" variant="outline" onClick={() => void query.refetch()}>다시 시도</Button>
        </Alert>
      ) : (
        <OutboundCallTable
          calls={call ? [call] : []}
          isLoading={query.isLoading}
          requestHref={(id) => `/ops/logs/request/${encodeURIComponent(id)}`}
        />
      )}
    </AdminShell>
  );
}
