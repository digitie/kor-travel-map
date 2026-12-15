// @vitest-environment jsdom
// SPDX-License-Identifier: GPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 Youn-sok Choi (digitie)
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { SectionCard } from "./section-card";

afterEach(cleanup);

it("지도 섹션의 제목 단계와 설명, 동작, 본문, 하단을 유지한다", () => {
  render(<SectionCard title="장소" description="장소 목록" actions={<button>조회</button>}
    footer="두 곳" contentClassName="map-list">검색 결과</SectionCard>);
  expect(screen.getByRole("heading", { name: "장소", level: 2 })).toBeTruthy();
  expect(screen.getByText("장소 목록")).toBeTruthy();
  expect(screen.getByRole("button", { name: "조회" })).toBeTruthy();
  expect(screen.getByText("검색 결과").classList.contains("map-list")).toBe(true);
  expect(screen.getByText("두 곳")).toBeTruthy();
});
