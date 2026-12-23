import type { Metadata } from "next";
import Link from "next/link";
import { connection } from "next/server";

import { AdminShell } from "@/components/admin-shell";

export const metadata: Metadata = { title: "페이지를 찾을 수 없습니다 - kor-travel-map" };

/**
 * 없는 주소. 요청 때 그린다. 빌드 때 미리 그리면 셸이 실제 주소를 몰라 현재 메뉴 없이 그려지고,
 * 브라우저가 그린 화면과 달라 hydration 오류가 난다.
 */
export default async function NotFound() {
  await connection();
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
