"use client";

import { hasAdminRole } from "@kor-travel/ui/admin-identity";
import type { ReactNode } from "react";

import { useMapAdminRoles } from "@/api/adminSettings";

/** 로그인한 계정이 관리자인가. 확인하기 전에는 거짓이다. */
export function useIsAdmin(): boolean {
  return hasAdminRole(useMapAdminRoles().roles, "admin");
}

/** 관리자만 할 수 있는 동작(삭제 등)의 단추. 운영자에게는 그리지 않는다. 실제 거절은 API가 한다. */
export function AdminOnly({ children }: { children: ReactNode }) {
  return useIsAdmin() ? children : null;
}
