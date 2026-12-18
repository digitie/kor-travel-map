import { describe, expect, it } from "vitest";

import { ADMIN_SESSION_ROLES_ENV, sessionRoles, sessionRolesHeader } from "./admin-roles";

const env = (value?: string) => ({ [ADMIN_SESSION_ROLES_ENV]: value });

describe("관리 세션 역할", () => {
  it("설정이 없거나 비면 기존 단일 관리자처럼 admin이다", () => {
    expect(sessionRoles(env())).toEqual(["viewer", "operator", "admin"]);
    expect(sessionRoles(env("  "))).toEqual(["viewer", "operator", "admin"]);
  });

  it.each([
    ["viewer", ["viewer"]],
    ["Operator", ["viewer", "operator"]],
    ["viewer, admin", ["viewer", "operator", "admin"]],
  ])("%s를 위계대로 펼친다", (raw, expected) => {
    expect(sessionRoles(env(raw))).toEqual(expected);
    expect(sessionRolesHeader(env(raw))).toBe(expected.join(","));
  });

  it.each(["root", "viewer,root", ","])("형식이 틀린 %s는 admin으로 올리지 않는다", (raw) => {
    expect(sessionRoles(env(raw))).toBeNull();
    expect(sessionRolesHeader(env(raw))).toBe("invalid");
  });
});
