import { deleteJson, getJson, patchJson, pathWithQuery, postJson } from "./client";
import type { components } from "./types";

export const ROOT = "/v1/admin/ai-research";
export type Place = components["schemas"]["ResearchDetail"];
export type Result = Place["result"];
export type Page = components["schemas"]["ResearchPage"];
export type Change = { place: Place } & (
  | { action: "save"; result: Result }
  | { action: "refresh" | "delete" }
  | { action: "remove"; id: string }
);
export const statusLabel = {
  queued: "대기",
  running: "조사 중",
  completed: "완료",
  failed: "실패",
} as const;
export function listPlaces(
  q: string,
  status: string,
  offset: number,
  signal: AbortSignal,
) {
  return getJson<{ data: Page }>(
    pathWithQuery(ROOT, { q, status: status || undefined, offset, limit: 20 }),
    { signal },
  );
}
export async function changePlace(change: Change) {
  const { place } = change;
  const path = ROOT + "/" + encodeURIComponent(place.feature_id);
  const options = { headers: { "If-Match": '"' + place.revision + '"' } };
  switch (change.action) {
    case "save":
      return patchJson(path, { result: change.result }, options);
    case "refresh":
      return postJson(path + "/refresh", undefined, options);
    case "delete":
      return deleteJson(path, undefined, options);
    case "remove":
      return deleteJson(
        path + "/photos/" + encodeURIComponent(change.id),
        undefined,
        options,
      );
  }
}
