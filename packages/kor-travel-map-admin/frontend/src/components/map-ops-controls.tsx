"use client";

import {
  clearOpsActionStorage,
  createOpsActionStateStore,
  OpsActionStateProvider,
  useOpsActionStateStore,
  opsNavLabel,
  type OpsActionHandlers,
} from "@kor-travel/ui/ops";
import { createContext, use, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { MapOpsSession } from "@/components/map-ops-session";
import { mapActionAdapter, readMapAccess, type MapAccess } from "@/api/map-ops-actions";
import { subscribeAdminLogout } from "@/lib/admin-auth-events";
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
          <ActionState owner={access.revision}>{children}</ActionState>
        </Access.Provider>
      )}
    </MapOpsSession>
  );
}

/**
 * 동작 상태 저장소 — 확정되지 않은 의도(같은 키·본문으로만 다시 보낸다)를 탭 범위 `sessionStorage`에 남긴다
 * (parity G3). 새로고침 뒤에도 결과 미상 요청이 고정된다. 세션 revision이 주인이라 다른 로그인과 섞이지 않는다.
 */
function ActionState({ owner, children }: { owner: string; children: ReactNode }) {
  const store = useMemo(
    () => createOpsActionStateStore({
      storage: typeof window === "undefined" ? null : window.sessionStorage,
      namespace: "map-ops",
      owner,
    }),
    [owner],
  );
  // 로그아웃하면 남긴 의도를 모두 지운다(다음 운영자가 이어받지 않게).
  useEffect(() => subscribeAdminLogout(() => clearOpsActionStorage(window.sessionStorage)), []);
  return <OpsActionStateProvider store={store}>{children}</OpsActionStateProvider>;
}

/**
 * 공용 운영 화면에 넘길 동작 처리기. **참조가 렌더마다 같아야 한다** — 공용 표(`ScheduleBoard`·`WorkItemList`·
 * `DatasetFreshness` 등)는 `actions`를 열 정의 memo 의존성으로 쓰고, TanStack `flexRender`는 열의 `cell` 함수를
 * 컴포넌트 타입으로 그린다. 처리기가 새 객체면 부모가 다시 그려질 때마다(overview 주기 조회 등) 동작 칸이 다시
 * mount되어 열려 있던 확인 대화가 닫혔다(CI 부하에서 cron 변경 대화가 사라진 원인). `refresh`는 ref로 최신 값만 읽는다.
 */
export function useMapControls(access: MapAccess, refresh: () => void) {
  const actionStore = useOpsActionStateStore() ?? undefined;
  const lifetime = useRef<AbortController | null>(null);
  const refreshRef = useRef(refresh);
  useEffect(() => {
    refreshRef.current = refresh;
  });
  useEffect(() => {
    const controller = new AbortController();
    lifetime.current = controller;
    return () => controller.abort();
  }, []);
  const actions = useMemo<OpsActionHandlers>(() => {
    function adapter() {
      const controller = lifetime.current;
      if (!controller) throw new Error("운영 세션을 확인하세요.");
      return mapActionAdapter(access, controller.signal);
    }
    return {
      run: request => adapter().run(request),
      checkStatus: id => adapter().checkStatus(id),
      resolve: (id, body) => adapter().resolve(id, body),
      onResult: ({ result }) => {
        // 막혔으면 화면이 오래된 것이다. 다시 읽으면 행이 막힌 이유를 안내한다.
        const reread = result === "accepted" || result === "unchanged" || result === "blocked";
        if (reread && !lifetime.current?.signal.aborted) refreshRef.current();
      },
    };
  }, [access]);
  return useMemo(() => ({ actionStore, actions }), [actionStore, actions]);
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
