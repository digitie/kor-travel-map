import { describe, expect, it } from "vitest";

import { FEATURE_KINDS } from "@/api/features";

import { featureKindLabel } from "./feature-kind-label";

describe("featureKindLabel", () => {
  it.each(FEATURE_KINDS)("%s을 한글로 보인다", (kind) => {
    expect(featureKindLabel(kind)).toMatch(/[가-힣]/);
  });

  it("모르는 값은 그대로 보인다", () => {
    expect(featureKindLabel("new_kind")).toBe("new_kind");
  });
});
