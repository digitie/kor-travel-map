// SPDX-License-Identifier: GPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 Youn-sok Choi (digitie)
"use client";

import { createContext, use, useEffect, useState, type ReactNode } from "react";

import { subscribeMapOps } from "@/api/map-ops";
import { readMapAccess } from "@/api/map-ops-actions";

const MenuCapabilities = createContext<readonly string[]>([]);
export const useMenuCapabilities = () => use(MenuCapabilities);

// 운영 메뉴를 확인하는 동안에도 일반 관리 도구와 앱 확장은 사용할 수 있다.
export function MapMenuSession({ children }: { children: ReactNode }) {
  const [capabilities, setCapabilities] = useState<string[]>([]);
  useEffect(() => {
    let current: AbortController | undefined;
    function clear() {
      current?.abort();
      setCapabilities([]);
    }
    function refresh() {
      clear();
      if (document.visibilityState !== "visible") return;
      current = new AbortController();
      const { signal } = current;
      void readMapAccess(signal).then(access => {
        if (!signal.aborted && access) setCapabilities([...access.capabilities]);
      }).catch(() => {
        // 조회 실패 시 이미 비운 메뉴를 유지한다.
      });
    }
    const stop = subscribeMapOps(clear);
    window.addEventListener("focus", refresh);
    window.addEventListener("pagehide", clear);
    window.addEventListener("pageshow", refresh);
    document.addEventListener("visibilitychange", refresh);
    refresh();
    return () => {
      current?.abort();
      stop();
      window.removeEventListener("focus", refresh);
      window.removeEventListener("pagehide", clear);
      window.removeEventListener("pageshow", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, []);
  return <MenuCapabilities.Provider value={capabilities}>{children}</MenuCapabilities.Provider>;
}
