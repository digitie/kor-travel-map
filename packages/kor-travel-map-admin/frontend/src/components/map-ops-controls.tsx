"use client";

import {
  OpsActionStateProvider,
  useOpsActionStateStore,
  opsNavLabel,
  type OpsActionHandlers,
} from "@kor-travel/ui/ops";
import { createContext, use, useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { MapOpsSession } from "@/components/map-ops-session";
import { mapActionAdapter, readMapAccess, type MapAccess } from "@/api/map-ops-actions";
import { MAP_FAILURES_HREF, MAP_OPS_ROUTES } from "@/lib/admin-nav";

const Access = createContext<MapAccess | null>(null);
export const useMapAccess = () => use(Access);

export function MapControlSession({ children }: { children: ReactNode }) {
  const [access, setAccess] = useState<MapAccess | null>(null);
  const verify = useCallback(async (signal: AbortSignal) => {
    const next = await readMapAccess(signal);
    signal.throwIfAborted();
    setAccess(next);
    return next?.revision ?? null;
  }, []);
  return (
    <MapOpsSession verify={verify}>
      {access && (
        <Access.Provider key={access.revision} value={access}>
          <OpsActionStateProvider>{children}</OpsActionStateProvider>
        </Access.Provider>
      )}
    </MapOpsSession>
  );
}

export function useMapControls(access: MapAccess, refresh: () => void) {
  const actionStore = useOpsActionStateStore() ?? undefined;
  const lifetime = useRef<AbortController | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    lifetime.current = controller;
    return () => controller.abort();
  }, []);
  function adapter() {
    const controller = lifetime.current;
    if (!controller) throw new Error("운영 세션을 확인하세요.");
    return mapActionAdapter(access, controller.signal);
  }
  const actions: OpsActionHandlers = {
    run: request => adapter().run(request),
    checkStatus: id => adapter().checkStatus(id),
    onResult: ({ result }) => {
      if (!lifetime.current?.signal.aborted && (result === "accepted" || result === "unchanged")) refresh();
    },
  };
  return { actionStore, actions };
}

export function MapOpsLinks() {
  const access = useMapAccess();
  if (!access || (!access.capabilities.has("failures") && !access.capabilities.has("dagster"))) return null;
  return (
    <div className="mb-3 flex flex-wrap gap-4 text-sm">
      {access.capabilities.has("failures") && <a href={MAP_FAILURES_HREF}>{opsNavLabel("failures")}</a>}
      {access.capabilities.has("dagster") && <a href={MAP_OPS_ROUTES.schedules}>{opsNavLabel("schedules")}</a>}
    </div>
  );
}
