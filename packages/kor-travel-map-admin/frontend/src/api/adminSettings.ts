import type { AdminBaselineRole } from "@kor-travel/ui/admin-identity";
import { useAdminRoles } from "@kor-travel/ui/admin-roles-notice";
import type {
  ExternalKey, ExternalKeyChanges, ExternalKeyIssue, ExternalKeyIssued, ExternalKeyUsage,
} from "@kor-travel/ui/public-api-keys";
import type { AuthEventRow, ProviderKeyItem } from "@kor-travel/ui/settings";
import { useQuery } from "@tanstack/react-query";

import {
  domainCommandSlot,
  getJson,
  patchJson,
  pathWithQuery,
  postJson,
  withDomainIdempotencySubmission,
} from "./client";

export type PublicApiKeyListResponse = {
  data: { items: ExternalKey[] };
  meta: { page_size?: number | null };
};

/** 외부 서비스 API 키의 상태(`GET·PATCH /v1/admin/settings`). 값은 오지 않는다. */
export type AdminSettingsResponse = {
  data: { writable: boolean; provider_keys: ProviderKeyItem[] };
  meta: Record<string, unknown>;
};

/** null은 저장한 값을 지운다. */
export type AdminSettingsUpdate = { provider_keys: Record<string, string | null> };

export type AdminAuthEventRecord = {
  auth_event_id: string;
  event_type: "login" | "logout";
  outcome: "succeeded" | "failed" | "denied";
  attempted_username?: string | null;
  actor?: string | null;
  reason?: string | null;
  next_path?: string | null;
  client_ip?: string | null;
  user_agent?: string | null;
  request_id?: string | null;
  created_at: string;
};

export type AdminAuthEventListResponse = {
  data: { items: AdminAuthEventRecord[] };
  meta: { page_size?: number | null };
};

/** 공용 `AdminIdentity`용 현재 관리 세션(`GET /v1/admin/me`). 역할은 낮은 권한부터다. */
export type AdminIdentityRecord = {
  actor: string;
  roles: AdminBaselineRole[];
};

export type AdminIdentityResponse = {
  data: AdminIdentityRecord;
  meta: Record<string, unknown>;
};

export async function readAdminIdentity(signal: AbortSignal) {
  try {
    return await getJson<AdminIdentityResponse | null>("/v1/admin/me", { signal });
  } catch (error) {
    // 성공 응답의 JSON 구문 오류만 형식 오류로 전달한다. HTTP·취소·전송 오류는 유지한다.
    if (error instanceof SyntaxError) return null;
    throw error;
  }
}

export function useAdminIdentity() {
  return useQuery({
    queryKey: ["admin-settings", "me"],
    queryFn: ({ signal }) => readAdminIdentity(signal),
    staleTime: 5 * 60_000,
    retry: false,
  });
}

/**
 * `/v1/admin/me`의 역할을 공용 parser로 읽는다(AC-17 fail-closed). 봉투(`data`)를 벗긴 본문만 넘긴다 —
 * 응답 전체를 넘기면 모든 응답이 형식 오류가 된다. 성공(2xx) 응답만 해석한다: 로딩·요청 실패(5xx·연결 실패)는
 * `pending`(역할 없음, 안내 없음)으로 두고 기존 처리(401은 로그인 이동)에 맡긴다. 권한 판단은 반드시
 * `hasAdminRole(roles, …)`로 한다(본문 `roles` 배열을 직접 읽지 않는다).
 */
export function useMapAdminRoles() {
  const identity = useAdminIdentity();
  const roles = useAdminRoles(identity.isSuccess ? identity.data?.data ?? null : undefined, {
    pending: !identity.isSuccess,
  });
  return { identity, roles };
}

/** Map 감사 이벤트 → 공용 `AuthEventRow`. `succeeded`만 성공이고 `failed`·`denied`는 실패다. */
export function toAuthEventRow(record: AdminAuthEventRecord): AuthEventRow {
  const client = [record.client_ip, record.user_agent]
    .map((part) => part?.trim())
    .filter(Boolean)
    .join(" · ");
  return {
    id: record.auth_event_id,
    at: record.created_at,
    type: record.event_type,
    outcome: record.outcome === "succeeded" ? "success" : "failure",
    username: record.attempted_username ?? null,
    reason: record.reason ?? null,
    client: client || null,
  };
}

export function usePublicApiKeys(sessionKey: string | null) {
  return useQuery<PublicApiKeyListResponse, Error>({
    queryKey: ["admin-settings", "public-api-keys", sessionKey],
    enabled: sessionKey !== null,
    gcTime: 0,
    queryFn: ({ signal }) =>
      getJson<PublicApiKeyListResponse>(
        pathWithQuery("/v1/admin/public-api-keys", { page_size: 100 }),
        { signal },
      ),
    staleTime: 0,
  });
}

export function useAdminSettings(sessionKey: string | null) {
  return useQuery<AdminSettingsResponse, Error>({
    queryKey: ["admin-settings", "provider-keys", sessionKey],
    enabled: sessionKey !== null,
    gcTime: 0,
    queryFn: ({ signal }) => getJson<AdminSettingsResponse>("/v1/admin/settings", { signal }),
    staleTime: 0,
  });
}

/** 저장·교체·삭제. 입력한 값이 mutation 캐시에 남지 않도록 훅 대신 함수로 부른다. */
export function updateAdminSettings(body: AdminSettingsUpdate) {
  return patchJson<AdminSettingsResponse>("/v1/admin/settings", body);
}

/** 로그인 기록은 관리자만 읽는다 — 관리자가 아닌 세션은 `enabled=false`로 요청하지 않는다. */
export function useAdminAuthEvents(sessionKey: string | null) {
  return useQuery({
    enabled: sessionKey !== null,
    queryKey: ["admin-settings", "auth-events", sessionKey],
    gcTime: 0,
    queryFn: async ({ signal }) => ({
      sessionKey,
      response: await getJson<AdminAuthEventListResponse>(
        pathWithQuery("/v1/admin/auth-events", { page_size: 100 }),
        { signal },
      ),
    }),
    staleTime: 10_000,
  });
}

const publicApiKeyPath = (id: string) => `/v1/admin/public-api-keys/${encodeURIComponent(id)}`;

/** 원문이 응답에 한 번 온다. 캐시에 남지 않도록 훅 대신 함수로 부른다. */
export async function issuePublicApiKey(input: ExternalKeyIssue) {
  const response = await postJson<{ data: ExternalKeyIssued }>("/v1/admin/public-api-keys", input);
  return response.data;
}

/** 정한 값을 그대로 넣는 요청이라 같은 요청을 두 번 보내도 결과가 같다. 그래서 요청마다 새 멱등 키를 쓴다. */
export async function changePublicApiKey(id: string, changes: ExternalKeyChanges) {
  const response = await patchJson<{ data: ExternalKey }>(publicApiKeyPath(id), changes, {
    headers: { "Idempotency-Key": globalThis.crypto.randomUUID() },
  });
  return response.data;
}

export async function revokePublicApiKey(publicApiKeyId: string) {
  const response = await withDomainIdempotencySubmission(
    domainCommandSlot("admin.public-api-key.revoke", publicApiKeyId),
    { publicApiKeyId },
    (submission, idempotencyKey) =>
      postJson<{ data: ExternalKey }>(
        `${publicApiKeyPath(submission.publicApiKeyId)}/revoke`,
        {},
        { headers: { "Idempotency-Key": idempotencyKey } },
      ),
  );
  return response.data;
}

export async function readPublicApiKeyUsage(id: string, signal: AbortSignal) {
  const response = await getJson<{ data: { items: ExternalKeyUsage[] } }>(
    `${publicApiKeyPath(id)}/usage`,
    { signal },
  );
  return response.data.items;
}
