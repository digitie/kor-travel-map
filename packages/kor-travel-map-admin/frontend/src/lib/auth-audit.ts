import type { NextRequest } from "next/server";
import { randomUUID } from "node:crypto";

import { ADMIN_ROLES_HEADER, sessionRolesHeader } from "@/lib/admin-roles";

const INTERNAL_BASE =
  process.env.KOR_TRAVEL_MAP_API_INTERNAL_URL ?? "http://127.0.0.1:12701";
const ADMIN_PROXY_SECRET_ENV = "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET";
const TRUST_PROXY_HEADERS_ENV = "KOR_TRAVEL_MAP_UI_TRUST_PROXY_HEADERS";
const AUTH_AUDIT_ACTOR = "ui-auth";
/**
 * 감사 기록 요청의 상한. 로그인/로그아웃은 감사 저장에 의존하지 않는다 —
 * API가 멈춰 있어도 로그인 응답이 이 시간 이상 붙잡히지 않는다.
 */
const AUTH_AUDIT_TIMEOUT_MS = 3_000;

type AuthAuditEvent = {
  attemptedUsername?: string | null;
  eventType: "login" | "logout";
  nextPath?: string | null;
  outcome: "succeeded" | "failed" | "denied";
  reason?: string | null;
};

export async function recordAuthAuditEvent(
  request: NextRequest,
  event: AuthAuditEvent,
): Promise<void> {
  const headers = new Headers({
    "content-type": "application/json",
    "idempotency-key": randomUUID(),
    "x-kor-travel-map-actor": AUTH_AUDIT_ACTOR,
    // production API는 역할 헤더가 없는 BFF 요청을 거부한다(fail-closed). 기록 쓰기는 조회자 등급이다.
    [ADMIN_ROLES_HEADER]: sessionRolesHeader(),
  });
  const proxySecret = process.env[ADMIN_PROXY_SECRET_ENV]?.trim();
  if (proxySecret) {
    headers.set("x-kor-travel-map-admin-proxy-secret", proxySecret);
  }
  try {
    const target = new URL("/v1/admin/auth-events", INTERNAL_BASE);
    const response = await fetch(target, {
      method: "POST",
      headers,
      cache: "no-store",
      signal: AbortSignal.timeout(AUTH_AUDIT_TIMEOUT_MS),
      body: JSON.stringify({
        attempted_username: event.attemptedUsername?.trim() || null,
        client_ip: clientIpFromRequest(request),
        event_type: event.eventType,
        next_path: event.nextPath ?? null,
        outcome: event.outcome,
        reason: event.reason ?? null,
        request_id: request.headers.get("x-request-id"),
        user_agent: request.headers.get("user-agent"),
      }),
    });
    if (!response.ok) {
      warnAuditNotRecorded(event, `HTTP ${response.status}`);
    }
  } catch (error) {
    // Login/logout availability must not depend on audit persistence.
    warnAuditNotRecorded(
      event,
      error instanceof Error ? error.name : "unknown error",
    );
  }
}

/** 감사 기록 누락을 남긴다. 사용자명·header·proxy secret은 싣지 않는다. */
function warnAuditNotRecorded(event: AuthAuditEvent, cause: string): void {
  console.warn(
    `[auth-audit] ${event.eventType}/${event.outcome} 감사 기록 실패: ${cause}`,
  );
}

function clientIpFromRequest(request: NextRequest): string | null {
  if (!trustProxyHeaders()) {
    return null;
  }
  return (
    lastForwardedValue(request.headers.get("x-forwarded-for")) ??
    firstForwardedValue(request.headers.get("x-real-ip"))
  );
}

function firstForwardedValue(value: string | null): string | null {
  return value?.split(",")[0]?.trim() || null;
}

function lastForwardedValue(value: string | null): string | null {
  const parts = value?.split(",").map((part) => part.trim()).filter(Boolean) ?? [];
  return parts.length > 0 ? (parts[parts.length - 1] ?? null) : null;
}

function trustProxyHeaders(): boolean {
  const value = process.env[TRUST_PROXY_HEADERS_ENV]?.trim().toLowerCase();
  return value === "1" || value === "true" || value === "yes" || value === "on";
}
