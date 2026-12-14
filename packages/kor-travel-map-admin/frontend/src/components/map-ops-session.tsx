"use client";

import { OpsSessionBoundary } from "@kor-travel/ui/ops";
import type { ReactNode } from "react";

import { subscribeMapOps, verifyMapOps } from "@/api/map-ops";

export function MapOpsSession({ children }: { children: ReactNode }) {
  return (
    <OpsSessionBoundary scopeKey="map-admin" verify={verifyMapOps} subscribe={subscribeMapOps}>
      {children}
    </OpsSessionBoundary>
  );
}
