"use client";

import { useRouter } from "next/navigation";
import { createContext, use, useLayoutEffect, useMemo, useRef, type ReactNode } from "react";

import { useConfirm } from "@/components/confirm-dialog";

type LeaveGuard = (href?: string) => Promise<boolean>;
const Guard = createContext<{
  register: (leave: LeaveGuard, pending: boolean) => () => void;
  current: () => LeaveGuard | null;
} | null>(null);

export function AdminLeaveProvider({ children }: { children: ReactNode }) {
  const guard = useRef<{ leave: LeaveGuard; pending: boolean } | null>(null);
  // Next의 popstate 처리보다 먼저, 편집 화면이 열리기 전부터 같은 셸에서 감시한다.
  const confirm = useConfirm();
  useLayoutEffect(
    () =>
      watchHistory(
        () => guard.current,
        (pending) =>
          confirm({
            title: pending
              ? "결과를 확인하지 않고 이동할까요?"
              : "수정한 내용을 버리고 이동할까요?",
            description: pending
              ? "변경 요청을 처리하고 있습니다. 이동해도 요청은 취소되지 않습니다."
              : "저장하지 않은 내용은 사라집니다.",
            confirmLabel: pending ? "확인하지 않고 이동" : "수정 내용 버리기",
            destructive: !pending,
          }),
      ),
    [confirm],
  );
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

function watchHistory(
  active: () => { pending: boolean } | null,
  ask: (pending: boolean) => Promise<boolean>,
) {
  const navigationApi = (window as Window & { navigation?: HistoryNavigation }).navigation;
  if (!navigationApi) return;
  const nav = navigationApi;
  let recovery: { from: string; to: string; settle: (returned: boolean) => void } | null = null;
  let approved: string | null = null;
  let asking = false;

  // 이동을 먼저 막고 묻는다. 묻는 동안의 뒤로 가기도 막되 창을 다시 띄우지 않는다.
  async function askThenGo(key: string, pending: boolean, returned: Promise<boolean>) {
    if (asking) return;
    asking = true;
    try {
      if (!(await ask(pending)) || !(await returned)) return;
      approved = key;
      await nav.traverseTo(key).finished;
    } catch {
      // 방문 기록이 사라졌거나 다른 이동이 앞섰다. 지금 화면에 머문다.
    } finally {
      approved = null;
      asking = false;
    }
  }

  function onNavigate(event: Event) {
    const { navigationType, destination, hashChange } = event as HistoryEvent;
    if (navigationType !== "traverse" || !destination.sameDocument || hashChange) return;
    if (recovery?.from === destination.key || approved === destination.key) return;
    recovery?.settle(false);
    recovery = null;
    const guard = active();
    if (!guard) return;
    if (event.cancelable) {
      event.preventDefault();
      void askThenGo(destination.key, guard.pending, Promise.resolve(true));
      return;
    }
    // Chromium은 새 사용자 입력 없이 반복한 뒤로 가기를 취소할 수 없게 한다.
    // 이때만 출발·도착 키를 기억해 되돌아온다. 새 방문 기록은 넣지 않는다.
    const from = nav.currentEntry.key;
    const returned = new Promise<boolean>((settle) => {
      recovery = { from, to: destination.key, settle };
    });
    void askThenGo(destination.key, guard.pending, returned);
  }

  function onPopState(event: PopStateEvent) {
    const pair = recovery;
    if (!pair) return;
    const key = nav.currentEntry.key;
    if (key === pair.from) {
      recovery = null;
      event.stopImmediatePropagation();
      pair.settle(true);
    } else if (key === pair.to) {
      // 왕복 두 이벤트가 라우터에 도달하면 폼과 진행 중인 저장 상태가 사라진다.
      event.stopImmediatePropagation();
      void nav.traverseTo(pair.from).finished?.catch(() => {
        if (recovery === pair) recovery = null;
        pair.settle(false);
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
