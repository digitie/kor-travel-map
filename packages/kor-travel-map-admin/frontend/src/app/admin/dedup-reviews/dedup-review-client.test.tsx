// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { DedupReviewClient } from "./dedup-review-client";

const mutateAsync = vi.hoisted(() => vi.fn());
vi.mock("@/components/admin-shell", () => ({
  AdminShell: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
vi.mock("@/components/admin-only", () => ({ useIsAdmin: () => true }));
vi.mock("@/api/dedup", () => ({
  useDedupReviews: () => ({}),
  useDedupReviewDetail: () => ({}),
  useDedupDecisionMutation: () => ({ mutateAsync, isPending: false }),
}));

// 표의 가상 스크롤만 대체한다. 실제 선택 reducer와 일괄 처리 단추를 사용한다.
vi.mock("@kor-travel/ui/virtual-table", () => ({
  VirtualTable: ({ rowSelection, onRowSelectionChange, renderBulkActions }: {
    rowSelection: Record<string, boolean>;
    onRowSelectionChange: (rows: Record<string, boolean>) => void;
    renderBulkActions: (rows: { original: { review_id: string; status: string } }[]) => ReactNode;
  }) => (
    <div>
      <button onClick={() => onRowSelectionChange({ a: true, b: true })}>두 행 선택</button>
      {Object.keys(rowSelection).length > 0 &&
        renderBulkActions([
          { original: { review_id: "a", status: "pending" } },
          { original: { review_id: "b", status: "pending" } },
          { original: { review_id: "done", status: "accepted" } },
        ])}
    </div>
  ),
}));

afterEach(() => {
  cleanup();
  mutateAsync.mockReset();
});

it.each(["accepted", "rejected"])("일괄 %s는 먼저 보낸 요청까지 끝나야 잠금을 푼다", async (value) => {
  let finish!: () => void;
  mutateAsync
    .mockImplementationOnce(() => new Promise<void>((resolve) => { finish = resolve; }))
    .mockRejectedValueOnce(new Error("mock"));
  render(<DedupReviewClient />);
  fireEvent.click(screen.getByText("두 행 선택"));
  const [label, other] = value === "accepted"
    ? ["선택 중복 표시", "선택 거절"]
    : ["선택 거절", "선택 중복 표시"];
  const action = screen.getByRole("button", { name: label }) as HTMLButtonElement;
  action.focus();
  await act(async () => action.click());
  expect(document.activeElement).toBe(action);
  expect(action.disabled).toBe(false);
  expect(action.getAttribute("aria-busy")).toBe("true");
  expect(action.getAttribute("aria-disabled")).toBe("true");
  expect((screen.getByRole("button", { name: other }) as HTMLButtonElement).disabled).toBe(true);
  for (const key of ["Enter", " "]) {
    fireEvent.keyDown(action, { key });
    fireEvent.keyUp(action, { key });
    // jsdom은 실제 키가 생성하는 click을 자동으로 보내지 않는다.
    action.click();
  }
  expect(mutateAsync.mock.calls.map(([input]) => [input.reviewKey, input.body.decision]))
    .toEqual([["a", value], ["b", value]]);
  await act(async () => finish());
  await waitFor(() => expect(screen.queryByText(label)).toBeNull());
  expect(screen.getByText(/일괄 판정 1건이 실패했습니다/)).toBeTruthy();
});
