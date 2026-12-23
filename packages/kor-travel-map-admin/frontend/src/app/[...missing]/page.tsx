import { notFound } from "next/navigation";
import { connection } from "next/server";

/**
 * 다른 경로에 맞지 않는 주소. 404 화면을 요청 때 그린다.
 *
 * 이 경로가 없으면 Next가 빌드 때 그린 `/_not-found`를 보낸다. 그 화면의 셸은 실제 주소를 몰라 현재 메뉴 없이
 * 그려지므로 브라우저가 그린 화면과 달라 hydration 오류가 난다.
 */
export default async function MissingPage() {
  await connection();
  notFound();
}
