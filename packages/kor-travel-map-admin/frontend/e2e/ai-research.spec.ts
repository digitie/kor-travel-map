import { test, expect } from "@playwright/test";
import type { Place } from "../src/api/place-research";

test("요청한 장소의 결과를 수정하고 재조사와 삭제를 확인한다", async ({
  page,
}, info) => {
  const now = "2026-12-17T02:00:00Z";
  const place: Place = {
    feature_id: "84b3c218-a31a-4fb2-bc9c-9036236bfb6f",
    revision: 6,
    status: "completed",
    name: "솔숲 한옥",
    category: "숙박",
    photos: [],
    requested_at: now,
    updated_at: now,
    completed_at: now,
    error_code: null,
    result: {
      opening_hours: {
        partial: true,
        timezone: "Asia/Seoul",
        periods: [
          { open: { day: 5, time: "2000" }, close: { day: 6, time: "0200" } },
        ],
      },
      description: "마당을 따라 한옥 세 채가 자리한 숙소입니다.",
      review_summary: "조용한 마당과 산책로에 대한 호평이 많습니다.",
      closed: false,
      prices: [{ name: "온돌방", price: "120,000원" }],
    },
  };
  let items = [place];
  const actions: string[] = [];
  await page.route("**/api/proxy/**", async (route) => {
    if (!route.request().url().includes("/admin/ai-research"))
      return route.fulfill({ json: { data: { capabilities: [] } } });
    const req = route.request();
    if (req.method() === "GET")
      return route.fulfill({ json: { data: { items, total: items.length } } });
    expect(req.headers()["if-match"]).toBe('"' + place.revision + '"');
    actions.push(req.method());
    if (req.method() === "PATCH") place.result = req.postDataJSON().result;
    if (req.method() === "DELETE") items = [];
    place.revision++;
    return route.fulfill({ json: { data: place } });
  });
  await page.goto("/admin/ai-research");
  const description = page.getByLabel("장소 설명");
  await expect(description).toHaveValue(place.result.description!);
  await expect(page.getByText("20:00 ~ 다음 날 02:00")).toBeVisible();
  await page.screenshot({ path: info.outputPath("research.png") });
  await description.fill("직접 수정한 설명");
  await page.getByRole("button", { name: "수정 저장" }).click();
  await expect.poll(() => place.result.description).toBe("직접 수정한 설명");
  await expect(
    page.getByRole("status").filter({ hasText: "변경 사항" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "다시 조사" }).click();
  await page
    .getByRole("button", { name: "다시 조사", exact: true })
    .last()
    .click();
  await expect.poll(() => actions.length).toBe(2);
  await page.getByRole("button", { name: "조사 결과 삭제" }).click();
  await page.getByRole("button", { name: "결과 삭제", exact: true }).click();
  await expect(
    page.getByText("조건에 맞는 조사 요청이 없습니다."),
  ).toBeVisible();
  expect(actions).toEqual(["PATCH", "POST", "DELETE"]);
});
