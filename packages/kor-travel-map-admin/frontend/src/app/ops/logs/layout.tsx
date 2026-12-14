"use client";

import { OpsSessionBoundary } from "@kor-travel/ui/ops";
import type { ReactNode } from "react";

import { subscribeAdminLogout } from "@/lib/admin-auth-events";
import { AppQueryClientProvider } from "@/providers/query-client-provider";

// Map은 단일 관리자 계정이다. 세션 쿠키는 서버에서만 검증한다.
async function verify(signal: AbortSignal) {
  const response = await fetch("/api/auth/session", { signal, cache: "no-store", redirect: "error" });
  return response.status === 204 ? "map-admin" : null;
}

export default function LogsLayout({ children }: { children: ReactNode }) {
  return (
    <OpsSessionBoundary scopeKey="map-admin" verify={verify} subscribe={subscribeAdminLogout}>
      {/* 탭 이탈과 로그아웃 때 요청·호출 상세의 캐시도 함께 폐기한다. */}
      <AppQueryClientProvider>{children}</AppQueryClientProvider>
    </OpsSessionBoundary>
  );
}
