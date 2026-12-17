/**
 * 관리 세션 역할(공용 ADR-024 기준 역할 `viewer` ⊂ `operator` ⊂ `admin`). 서버(BFF) 전용이다.
 * `KOR_TRAVEL_MAP_ADMIN_SESSION_ROLES`(쉼표 구분)를 읽어 `X-Kor-Travel-Map-Roles`로 API에 넘긴다.
 * 브라우저가 보낸 같은 헤더는 proxy 허용 목록에서 버린다(`lib/proxy.ts`).
 */
import { ADMIN_BASELINE_ROLES, type AdminBaselineRole } from "@kor-travel/ui/admin-identity";

type Env = Record<string, string | undefined>;

export const ADMIN_ROLES_HEADER = "X-Kor-Travel-Map-Roles";
export const ADMIN_SESSION_ROLES_ENV = "KOR_TRAVEL_MAP_ADMIN_SESSION_ROLES";
/** 형식이 틀린 설정은 이 값으로 보내 API가 403으로 거부하게 한다(조용히 admin으로 올리지 않는다). */
const INVALID_ROLES = "invalid";

function isBaselineRole(value: string): value is AdminBaselineRole {
  return (ADMIN_BASELINE_ROLES as readonly string[]).includes(value);
}

/** 세션 역할(위계를 펼친 낮은 순 목록). 설정이 없거나 비면 기존 단일 관리자처럼 admin이고, 틀리면 null이다. */
export function sessionRoles(env: Env = process.env): AdminBaselineRole[] | null {
  const raw = env[ADMIN_SESSION_ROLES_ENV];
  if (raw === undefined || raw.trim() === "") return [...ADMIN_BASELINE_ROLES];
  const parts = raw.split(",").map((part) => part.trim().toLowerCase()).filter(Boolean);
  if (parts.length === 0 || !parts.every(isBaselineRole)) return null;
  const top = Math.max(...parts.map((part) => ADMIN_BASELINE_ROLES.indexOf(part)));
  return ADMIN_BASELINE_ROLES.slice(0, top + 1);
}

/** API로 보낼 역할 헤더 값. */
export function sessionRolesHeader(env: Env = process.env): string {
  return sessionRoles(env)?.join(",") ?? INVALID_ROLES;
}
