import { expect, it } from "vitest";

import { failureMessage, responseErrorMessage } from "./error-message";

const message = (status: number, body: string, headers?: HeadersInit) =>
  responseErrorMessage(new Response(null, { status, headers }), body);

it("서버가 쓴 설명과 요청 번호만 보인다", () => {
  const body = JSON.stringify({ code: "BUSY", detail: "다른 작업이 진행 중입니다.", request_id: "r-1", status: 409 });
  expect(message(409, body)).toBe("다른 작업이 진행 중입니다. (요청 번호 r-1)");
  // 본문의 번호가 먼저다. 본문에 없을 때만 헤더의 번호를 쓴다.
  expect(message(409, body, { "X-Request-ID": "h-1" })).toBe("다른 작업이 진행 중입니다. (요청 번호 r-1)");
  expect(message(409, "", { "X-Request-ID": "h-1" })).toMatch(/\(요청 번호 h-1\)$/);
});

it.each([
  ["설명 없는 JSON", '{"type":"about:blank","title":"x","status":500}'],
  ["HTML", "<html>Bad gateway</html>"],
  ["빈 본문", ""],
  ["검증 오류 배열", '{"detail":[{"loc":["body"],"msg":"x"}]}'],
])("원문은 보이지 않는다: %s", (_, body) => {
  expect(message(500, body)).toBe("서버 내부에서 오류가 발생했습니다. (HTTP 500)");
  expect(message(418, body)).toBe("요청을 처리하지 못했습니다. (HTTP 418)");
});

it("화면이 정한 실패 문구에 받은 오류의 요청 번호를 붙인다", () => {
  const received = new Error(message(500, "", { "X-Request-ID": "h-1" }));
  expect(failureMessage("목록을 불러오지 못했습니다.", received)).toBe(
    "목록을 불러오지 못했습니다. (요청 번호 h-1)",
  );
  for (const error of [new TypeError("Failed to fetch"), new Error(message(502, "")), null]) {
    expect(failureMessage("목록을 불러오지 못했습니다.", error)).toBe("목록을 불러오지 못했습니다.");
  }
});
