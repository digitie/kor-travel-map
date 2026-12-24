import { DEFAULT_STATUS_MESSAGES, errorFactsFromBody } from "@kor-travel/ui/human-error";

/**
 * 실패한 응답을 화면에 보일 한 문장으로 바꾼다. 서버가 쓴 설명이 없으면 상태별 공용 문구를 쓰고,
 * 응답 원문과 경로는 넣지 않는다. 뒤에 서버 로그에서 찾을 요청 번호를 붙이고, 없으면 상태 코드를 붙인다.
 */
export function responseErrorMessage(response: Response, body: string, note = ""): string {
  const { requestId, serverMessage } = errorFactsFromBody(
    response.status,
    body,
    response.headers.get("X-Request-ID"),
  );
  const text =
    serverMessage?.trim() ||
    DEFAULT_STATUS_MESSAGES[response.status]?.title ||
    "요청을 처리하지 못했습니다.";
  const id = requestId || bodyRequestId(body);
  return `${text}${note} (${id ? `요청 번호 ${id}` : `HTTP ${response.status}`})`;
}

function bodyRequestId(body: string): string | null {
  try {
    const id = (JSON.parse(body) as { request_id?: unknown } | null)?.request_id;
    return typeof id === "string" && id ? id : null;
  } catch {
    return null;
  }
}
