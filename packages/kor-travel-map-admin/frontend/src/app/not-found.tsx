import type { Metadata } from "next";
import Link from "next/link";

import { AdminShell } from "@/components/admin-shell";

export const metadata: Metadata = { title: "페이지를 찾을 수 없습니다 - kor-travel-map" };

/**
 * 없는 주소의 화면. `[...missing]`이 요청 때 부른다.
 *
 * 여기서 `connection()`을 부르지 않는다. Next가 이 화면을 모든 경로에 넣으므로 정적 화면이 모두 요청 때
 * 그려진다(`scripts/check-static-pages.mjs`가 막는다).
 */
export default function NotFound() {
  return (
    <AdminShell title="페이지를 찾을 수 없습니다">
      <p className="text-sm text-text-secondary">
        주소가 바뀌었거나 없는 화면입니다. 메뉴에서 다시 찾거나{" "}
        <Link className="underline" href="/">
          운영 홈
        </Link>
        으로 이동하세요.
      </p>
    </AdminShell>
  );
}
