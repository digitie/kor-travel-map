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
    photos: [
      {
        photo_id: "f117b57f-bec4-47a5-a10d-82b94e32020e",
        content_type: "image/png",
        source_url: "https://example.org/photo",
        caption: "솔숲 한옥 마당 · 테스트 사진",
      },
    ],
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
  const root = "/api/proxy/v1/admin/ai-research";
  const detail = root + "/" + place.feature_id;
  const photo = detail + "/photos/" + place.photos[0].photo_id;
  await page.route("**/api/proxy/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (!path.startsWith(root))
      return route.fulfill({ json: { data: { capabilities: [] } } });
    if (req.method() === "GET" && path === photo)
      return route.fulfill({
        contentType: "image/png",
        body: Buffer.from(
          "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
          "base64",
        ),
      });
    if (req.method() === "GET" && path === root)
      return route.fulfill({ json: { data: { items, total: items.length } } });
    expect(req.headers()["if-match"]).toBe('"' + place.revision + '"');
    expect(place.status).toBe("completed");
    actions.push(req.method() + " " + path);
    if (req.method() === "DELETE" && path === detail) {
      items = [];
      return route.fulfill({
        json: { data: { feature_id: place.feature_id, deleted: true } },
      });
    }
    if (req.method() === "PATCH" && path === detail)
      place.result = { ...place.result, ...req.postDataJSON().result };
    else if (req.method() === "POST" && path === detail + "/refresh")
      place.status = "queued";
    else if (req.method() === "DELETE" && path === photo) place.photos = [];
    else throw new Error("예상하지 않은 조사 요청");
    place.revision++;
    return route.fulfill({
      status: req.method() === "POST" ? 202 : 200,
      json: { data: place },
    });
  });
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  const confirm = (name: string) =>
    page
      .getByRole("alertdialog")
      .getByRole("button", { name, exact: true })
      .click();
  await page.goto("/admin/ai-research");
  const description = page.getByLabel("장소 설명");
  const remove = button("사진 삭제");
  const refresh = button("다시 조사");
  const save = button("수정 저장");
  const deleteResult = button("조사 결과 삭제");
  await expect(description).toHaveValue(place.result.description!);
  const friday = page.getByRole("button", {
    name: /금요일 20:00 – 다음 날 02:00/,
  });
  await expect(friday).toBeVisible();
  await expect(remove).toBeEnabled();
  await page.screenshot({ path: info.outputPath("research.png") });

  await description.fill("저장하지 않은 설명");
  await expect(remove).toBeDisabled();
  await expect(refresh).toBeDisabled();
  await expect(deleteResult).toBeDisabled();
  await button("새로고침").click();
  await confirm("취소");
  await expect(description).toHaveValue("저장하지 않은 설명");
  await button("수정 취소").click();
  await confirm("수정 내용 버리기");
  await expect(description).toHaveValue(place.result.description!);
  await expect(remove).toBeEnabled();
  expect(actions).toEqual([]);

  await friday.click();
  const hours = page.getByLabel("금요일 1구간 시작");
  await hours.fill("");
  await expect(remove).toBeDisabled();
  await button("검색").click();
  await confirm("취소");
  await expect(hours).toHaveValue("");
  await button("수정 취소").click();
  await confirm("수정 내용 버리기");
  await expect(friday).toBeVisible();
  await friday.click();
  await hours.fill("19:30");
  await expect(
    page.getByRole("button", { name: /금요일 19:30 – 다음 날 02:00/ }),
  ).toBeVisible();
  await page
    .locator('[data-slot="opening-hours-editor"]')
    .screenshot({ path: info.outputPath("hours.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  await page
    .locator('[data-slot="opening-hours-editor"]')
    .screenshot({ path: info.outputPath("hours-mobile.png") });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await page.setViewportSize({ width: 1360, height: 900 });

  await description.fill("직접 수정한 설명");
  await save.click();
  await expect.poll(() => place.result.description).toBe("직접 수정한 설명");
  await expect(refresh).toBeEnabled();
  expect(place.result.opening_hours?.periods?.[0]?.open.time).toBe("1930");
  await refresh.click();
  await confirm("다시 조사");
  await expect(
    page.getByRole("button", { name: /솔숲 한옥.*대기/ }),
  ).toBeVisible();
  for (const control of [remove, refresh, save, deleteResult])
    await expect(control).toBeDisabled();

  place.status = "running";
  place.revision++;
  await button("새로고침").click();
  await expect(
    page.getByRole("button", { name: /솔숲 한옥.*조사 중/ }),
  ).toBeVisible();
  await expect(remove).toBeDisabled();
  await expect(description).toHaveValue("직접 수정한 설명");

  place.status = "completed";
  place.revision++;
  place.result.description = "재조사한 설명";
  await button("새로고침").click();
  await expect(description).toHaveValue("재조사한 설명");
  await remove.click();
  await confirm("사진 삭제");
  await expect(remove).toHaveCount(0);
  await expect(description).toHaveValue("재조사한 설명");
  await deleteResult.click();
  await confirm("결과 삭제");
  await expect(
    page.getByText("조건에 맞는 조사 요청이 없습니다."),
  ).toBeVisible();
  expect(actions).toEqual([
    "PATCH " + detail,
    "POST " + detail + "/refresh",
    "DELETE " + photo,
    "DELETE " + detail,
  ]);
});
