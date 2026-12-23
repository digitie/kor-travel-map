"use client";

import { useRouter } from "next/navigation";
import { createContext, use, useLayoutEffect, useMemo, useRef, type ReactNode } from "react";

type LeaveGuard = (href?: string) => Promise<boolean>;
const Guard = createContext<{
  register: (leave: LeaveGuard, pending: boolean) => () => void;
  current: () => LeaveGuard | null;
} | null>(null);

export function AdminLeaveProvider({ children }: { children: ReactNode }) {
  const guard = useRef<{ leave: LeaveGuard; pending: boolean } | null>(null);
  // Next의 popstate 처리보다 먼저, 편집 화면이 열리기 전부터 같은 셸에서 감시한다.
  useLayoutEffect(() => watchHistory(() => guard.current), []);
  const registry = useMemo(() => ({
    current: () => guard.current?.leave ?? null,
    register(leave: LeaveGuard, pending: boolean) {
      guard.current = { leave, pending };
      return () => {
        if (guard.current?.leave === leave) guard.current = null;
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
  currentEntry: { key: string };
  traverseTo: (key: string) => { finished: Promise<unknown> };
};
type HistoryEvent = Event & {
  navigationType: string;
  hashChange: boolean;
  destination: { key: string; sameDocument: boolean };
};

function watchHistory(active: () => { pending: boolean } | null) {
  const navigationApi = (window as Window & { navigation?: HistoryNavigation }).navigation;
  if (!navigationApi) return;
  const nav = navigationApi;
  let recovery: { from: string; to: string } | null = null;

  function onNavigate(event: Event) {
    const { navigationType, destination, hashChange } = event as HistoryEvent;
    if (navigationType !== "traverse" || !destination.sameDocument || hashChange) return;
    if (recovery?.from === destination.key) return;
    recovery = null;
    const guard = active();
    if (!guard) return;
    // 비동기 대화상자를 기다리며 다음 뒤로 가기가 먼저 실행되지 않도록 즉시 묻는다.
    const message = guard.pending
      ? "변경 요청을 처리하고 있습니다. 결과를 확인하지 않고 이동할까요?"
      : "저장하지 않은 수정 내용을 버리고 이동할까요?";
    if (window.confirm(message)) return;
    if (event.cancelable) {
      event.preventDefault();
      return;
    }
    // Chromium은 새 사용자 입력 없이 반복한 뒤로 가기를 취소할 수 없게 한다.
    // 이때만 출발·도착 키를 기억한다. 새 방문 기록을 넣거나 이동을 재시도하지 않는다.
    recovery = { from: nav.currentEntry.key, to: destination.key };
  }

  function onPopState(event: PopStateEvent) {
    const pair = recovery;
    if (!pair) return;
    const key = nav.currentEntry.key;
    if (key === pair.from) {
      recovery = null;
      event.stopImmediatePropagation();
    } else if (key === pair.to) {
      // 왕복 두 이벤트가 라우터에 도달하면 폼과 진행 중인 저장 상태가 사라진다.
      event.stopImmediatePropagation();
      void nav.traverseTo(pair.from).finished?.catch(() => {
        if (recovery === pair) recovery = null;
      });
    }
  }

  nav.addEventListener("navigate", onNavigate);
  window.addEventListener("popstate", onPopState, true);
  return () => {
    window.removeEventListener("popstate", onPopState, true);
    nav.removeEventListener("navigate", onNavigate);
  };
}

/** 편집 중인 페이지가 떠나기 확인을 소유한다. 저장·취소 뒤에는 기본 탐색을 그대로 쓴다. */
export function useAdminLeaveGuard(editing: boolean, pending: boolean, discard: () => Promise<boolean>) {
  const guard = useAdminLeaveRequest();
  const router = useRouter();
  useLayoutEffect(() => {
    if (!editing && !pending) return;
    async function leave(href?: string) {
      if (!(await discard())) return false;
      if (href) router.push(href);
      return true;
    }
    const unregister = guard?.register(leave, pending);

    function beforeUnload(event: BeforeUnloadEvent) {
      event.preventDefault();
      event.returnValue = true;
    }
    window.addEventListener("beforeunload", beforeUnload);
    return () => {
      unregister?.();
      window.removeEventListener("beforeunload", beforeUnload);
    };
  }, [editing, pending, discard, guard, router]);
}
