"use client";

import { useRouter } from "next/navigation";
import { createContext, use, useEffect, useMemo, useRef, type ReactNode } from "react";

type LeaveGuard = (href?: string) => Promise<boolean>;
const Guard = createContext<{
  register: (leave: LeaveGuard) => () => void;
  current: () => LeaveGuard | null;
} | null>(null);

export function AdminLeaveProvider({ children }: { children: ReactNode }) {
  const guard = useRef<LeaveGuard | null>(null);
  const registry = useMemo(() => ({
    current: () => guard.current,
    register(leave: LeaveGuard) {
      guard.current = leave;
      return () => {
        if (guard.current === leave) guard.current = null;
      };
    },
  }), []);
  return <Guard value={registry}>{children}</Guard>;
}

export function useAdminLeaveRequest() {
  return use(Guard);
}

// 이 프로젝트의 DOM 타입에는 아직 Navigation API의 navigate 이벤트가 없다.
type HistoryNavigation = EventTarget & {
  traverseTo: (key: string) => void;
};
type HistoryEvent = Event & {
  navigationType: string;
  hashChange: boolean;
  destination: { key: string; sameDocument: boolean };
};

/** 편집 중인 페이지가 떠나기 확인을 소유한다. 저장·취소 뒤에는 기본 탐색을 그대로 쓴다. */
export function useAdminLeaveGuard(active: boolean, discard: () => Promise<boolean>) {
  const guard = useAdminLeaveRequest();
  const router = useRouter();
  useEffect(() => {
    if (!active) return;
    async function leave(href?: string) {
      if (!(await discard())) return false;
      if (href) router.push(href);
      return true;
    }
    const unregister = guard?.register(leave);

    function beforeUnload(event: BeforeUnloadEvent) {
      event.preventDefault();
      event.returnValue = true;
    }
    // 같은 문서의 뒤로·앞으로 이동은 beforeunload가 발생하지 않는다.
    const history = (window as Window & { navigation?: HistoryNavigation }).navigation;
    let approvedKey: string | undefined;
    function onNavigate(event: Event) {
      const { navigationType, destination, hashChange } = event as HistoryEvent;
      if (
        navigationType !== "traverse" || !event.cancelable || !destination.sameDocument ||
        hashChange || destination.key === approvedKey
      ) return;
      event.preventDefault();
      void discard().then((approved) => {
        if (!approved) return;
        approvedKey = destination.key;
        history?.traverseTo(destination.key);
      });
    }
    window.addEventListener("beforeunload", beforeUnload);
    history?.addEventListener("navigate", onNavigate);
    return () => {
      unregister?.();
      window.removeEventListener("beforeunload", beforeUnload);
      history?.removeEventListener("navigate", onNavigate);
    };
  }, [active, discard, guard, router]);
}
