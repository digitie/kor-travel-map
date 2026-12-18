import type { AdminBaselineRole } from "@kor-travel/ui/admin-identity";
import type { AuthEventRow, PublicApiKeyRow } from "@kor-travel/ui/settings";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  domainCommandSlot,
  getJson,
  pathWithQuery,
  postJson,
  withDomainIdempotencySubmission,
} from "./client";

export type PublicApiKeyState = "active" | "revoked";

export type PublicApiKeyRecord = {
  public_api_key_id: string;
  key_hint: string;
  state: PublicApiKeyState;
  created_at: string;
  label?: string | null;
  created_by?: string | null;
  revoked_at?: string | null;
  revoked_by?: string | null;
};

export type PublicApiKeyListResponse = {
  data: { items: PublicApiKeyRecord[] };
  meta: { page_size?: number | null };
};

export type PublicApiKeyCreateResponse = {
  data: {
    key: string;
    item: PublicApiKeyRecord;
  };
  meta: Record<string, unknown>;
};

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

export function useAdminIdentity() {
  return useQuery<AdminIdentityResponse, Error>({
    queryKey: ["admin-settings", "me"],
    queryFn: ({ signal }) =>
      getJson<AdminIdentityResponse>("/v1/admin/me", { signal }),
    staleTime: 5 * 60_000,
    retry: false,
  });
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

/** Map 공개 API 키 메타데이터 → 공용 `PublicApiKeyRow`. */
export function toPublicApiKeyRow(record: PublicApiKeyRecord): PublicApiKeyRow {
  return {
    id: record.public_api_key_id,
    label: record.label ?? null,
    keyHint: record.key_hint,
    state: record.state,
    createdAt: record.created_at,
    revokedAt: record.revoked_at ?? null,
  };
}

export function usePublicApiKeys() {
  return useQuery<PublicApiKeyListResponse, Error>({
    queryKey: ["admin-settings", "public-api-keys"],
    queryFn: ({ signal }) =>
      getJson<PublicApiKeyListResponse>(
        pathWithQuery("/v1/admin/public-api-keys", { page_size: 100 }),
        { signal },
      ),
    staleTime: 0,
  });
}

/** 로그인 기록은 관리자만 읽는다 — 관리자가 아닌 세션은 `enabled=false`로 요청하지 않는다. */
export function useAdminAuthEvents(enabled = true) {
  return useQuery<AdminAuthEventListResponse, Error>({
    enabled,
    queryKey: ["admin-settings", "auth-events"],
    queryFn: ({ signal }) =>
      getJson<AdminAuthEventListResponse>(
        pathWithQuery("/v1/admin/auth-events", { page_size: 100 }),
        { signal },
      ),
    staleTime: 10_000,
  });
}

export function useCreatePublicApiKeyMutation() {
  const queryClient = useQueryClient();
  return useMutation<PublicApiKeyCreateResponse, Error, { label?: string | null }>({
    mutationFn: (body) =>
      postJson<PublicApiKeyCreateResponse>("/v1/admin/public-api-keys", body),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["admin-settings", "public-api-keys"],
      });
    },
  });
}

export function useRevokePublicApiKeyMutation() {
  const queryClient = useQueryClient();
  return useMutation<PublicApiKeyRecord, Error, string>({
    mutationFn: async (publicApiKeyId) => {
      const response = await withDomainIdempotencySubmission(
        domainCommandSlot("admin.public-api-key.revoke", publicApiKeyId),
        { publicApiKeyId },
        (submission, idempotencyKey) =>
          postJson<{ data: PublicApiKeyRecord }>(
            `/v1/admin/public-api-keys/${encodeURIComponent(
              submission.publicApiKeyId,
            )}/revoke`,
            {},
            { headers: { "Idempotency-Key": idempotencyKey } },
          ),
      );
      return response.data;
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["admin-settings", "public-api-keys"],
      });
    },
  });
}
