// SPDX-License-Identifier: GPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 Youn-sok Choi (digitie)
"use client";

import { AdminLoginPage } from "@kor-travel/ui/login-form";

import { clearDomainIdempotencyKeys } from "@/api/client";
import { ADMIN_BRAND, ADMIN_RAIL_SERVICE } from "@/lib/admin-brand";

/** 인증이 확인된 뒤에만 이전 세션의 도메인 요청 키를 정리한다. */
export function LoginForm({ nextPath }: { nextPath: string }) {
  return (
    <AdminLoginPage
      brand={ADMIN_BRAND}
      railService={ADMIN_RAIL_SERVICE}
      surfaceClassName="map-common-surface"
      defaultUsername="admin"
      nextPath={nextPath}
      timeoutMs={5000}
      onAuthenticated={(safeNext) => {
        clearDomainIdempotencyKeys();
        window.location.replace(safeNext);
      }}
      testId="map-common-login"
    />
  );
}
