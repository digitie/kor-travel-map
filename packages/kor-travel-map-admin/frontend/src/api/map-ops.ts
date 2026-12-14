"use client";

import {
  createOpsReaders,
  createOpsSessionEvents,
  type OpsEnvelope,
  type OpsGet,
} from "@kor-travel/ui/ops";

import { subscribeAdminLogout } from "@/lib/admin-auth-events";

import { getJson, pathWithQuery } from "./client";

// 운영 권한 거절은 이 탭의 조회만 폐기한다. 로그아웃·미확정 명령 키 삭제와 분리한다.
const denied = createOpsSessionEvents("ktm:ops-denied");
export const invalidateMapOps = denied.invalidate;

export function subscribeMapOps(listener: () => void) {
  const logout = subscribeAdminLogout(listener);
  const revoke = denied.subscribe(listener);
  return () => {
    logout();
    revoke();
  };
}

// Map은 단일 관리자 계정이다. 세션 쿠키는 서버에서만 검증한다.
export async function verifyMapOps(signal: AbortSignal) {
  const response = await fetch("/api/auth/session", {
    signal: AbortSignal.any([signal, AbortSignal.timeout(5000)]),
    cache: "no-store",
    redirect: "error",
  });
  const revision = response.headers.get("X-Map-Session-Revision");
  return response.status === 204 && revision && /^[a-f0-9]{64}$/.test(revision) ? revision : null;
}

const getMapOps: OpsGet = <T>(path: string, params = {}, signal?: AbortSignal) =>
  getJson<OpsEnvelope<T>>(pathWithQuery("/v1/ops" + path, params), { signal });

export const mapOps = createOpsReaders(getMapOps, invalidateMapOps);

// 공용 호출 조회에 Map 서버가 지원하는 인바운드 검색 조건만 추가한다.
export function mapCalls(method: string, route: string, status: string) {
  if (status && !/^[1-5][0-9]{2}$/.test(status)) return null;
  if (!method && !route && !status) return mapOps.calls;
  return createOpsReaders((path, params, signal) => getMapOps(
    path,
    path === "/calls/inbound"
      ? { ...params, method: method || undefined, route: route || undefined, min_status: status ? Number(status) : undefined }
      : params,
    signal,
  ), invalidateMapOps).calls;
}
