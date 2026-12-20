"use client";

import { isOpsAccessDenied, OpsSessionBoundary } from "@kor-travel/ui/ops";
import {
  QueryClient, QueryClientProvider, type MutationCacheNotifyEvent, type QueryCacheNotifyEvent,
} from "@tanstack/react-query";
import { useEffect, useState, type ReactNode } from "react";

import { invalidateMapOps, subscribeMapOps, verifyMapOps } from "@/api/map-ops";

// 이전 세션의 파이프라인·스케줄 캐시와 늦게 도착한 거절을 새 세션에 넘기지 않는다.
function SessionQueries({ children }: { children: ReactNode }) {
  const [client] = useState(() => new QueryClient({
    defaultOptions: {
      queries: {
        refetchOnWindowFocus: false,
        retry: (count, error) => !isOpsAccessDenied(error) && count < 1,
      },
    },
  }));
  useEffect(() => {
    const onChange = (event: QueryCacheNotifyEvent | MutationCacheNotifyEvent) => {
      if (event.type === "updated" && event.action.type === "error" && isOpsAccessDenied(event.action.error)) {
        invalidateMapOps();
      }
    };
    const stopQueries = client.getQueryCache().subscribe(onChange);
    const stopMutations = client.getMutationCache().subscribe(onChange);
    return () => { stopQueries(); stopMutations(); };
  }, [client]);
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

export function MapOpsSession({ children, clearOnFocus = false, verify = verifyMapOps }: {
  clearOnFocus?: boolean;
  children: ReactNode;
  verify?: typeof verifyMapOps;
}) {
  return (
    <OpsSessionBoundary clearOnFocus={clearOnFocus} scopeKey="map-admin" verify={verify} subscribe={subscribeMapOps}>
      <SessionQueries>{children}</SessionQueries>
    </OpsSessionBoundary>
  );
}
