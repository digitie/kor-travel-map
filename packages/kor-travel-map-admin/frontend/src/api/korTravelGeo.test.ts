import { describe, expect, it } from "vitest";

import {
  korTravelGeoCandidateToAddressRecord,
  korTravelGeoCandidateToCoord,
  korTravelGeoCodesFromCandidate,
  settledGeocodeCandidate,
  type KorTravelGeoCandidate,
} from "./korTravelGeo";

const candidate: KorTravelGeoCandidate = {
  address: {
    admin_dong_code: "1111053000",
    full: "서울특별시 종로구 사직로 161",
    legal_dong_code: "1111011900",
    parcel_address: "서울특별시 종로구 세종로 1-68",
    postal_code: "03045",
    road_address: "서울특별시 종로구 사직로 161",
    road_name_code: "111103100010",
  },
  point: { x: 126.9769, y: 37.5759 },
  region: {
    bjd_cd: "1111011900",
    sig_cd: "11110",
    sido: "서울특별시",
    sigungu: "종로구",
    legal_dong: "세종로",
    admin_dong: "사직동",
  },
};

describe("korTravelGeoCandidateToCoord", () => {
  it("x/y 좌표를 lon/lat으로 정규화", () => {
    expect(korTravelGeoCandidateToCoord(candidate)).toEqual({
      lon: 126.9769,
      lat: 37.5759,
    });
  });

  it("좌표가 없으면 null", () => {
    expect(korTravelGeoCandidateToCoord({ point: null })).toBeNull();
  });
});

describe("korTravelGeoCodesFromCandidate", () => {
  it("주소와 region 코드에서 admin feature top-level code를 만든다", () => {
    expect(korTravelGeoCodesFromCandidate(candidate)).toEqual({
      admin_dong_code: "1111053000",
      legal_dong_code: "1111011900",
      road_name_code: "111103100010",
      sido_code: "11",
      sigungu_code: "11110",
    });
  });
});

describe("korTravelGeoCandidateToAddressRecord", () => {
  it("Address DTO 호환 object를 만든다", () => {
    expect(korTravelGeoCandidateToAddressRecord(candidate)).toMatchObject({
      admin: "사직동",
      bjd_code: "1111011900",
      legal: "서울특별시 종로구 세종로 1-68",
      road: "서울특별시 종로구 사직로 161",
      sigungu_code: "11110",
      sido_code: "11",
      sido_name: "서울특별시",
      sigungu_name: "종로구",
    });
  });
});

describe("settledGeocodeCandidate", () => {
  const at = (
    confidence: number | undefined,
    legal_dong_code?: string,
  ): KorTravelGeoCandidate => ({ address: { legal_dong_code }, confidence });
  const answer = (
    candidates: KorTravelGeoCandidate[],
    ambiguous?: boolean,
  ) => settledGeocodeCandidate({ ambiguous, candidates, status: "OK" });

  it("신뢰도가 가장 높은 후보를 고른다", () => {
    const best = at(0.95, "1111011900");
    expect(answer([at(0.7, "1111012000"), best])).toBe(best);
  });

  it("같은 법정동의 동점과 코드 없는 동점 후보는 정해진 답이다", () => {
    const first = at(0.95, "1111011900");
    expect(answer([first, at(0.95, "1111011900"), at(0.95)])).toBe(first);
  });

  it("코드 없는 후보가 먼저 와도 코드 있는 후보를 고른다", () => {
    const coded = at(0.98, "4377034021");
    expect(answer([at(0.98), coded])).toBe(coded);
  });

  it.each([
    ["모호하다고 답함", [at(0.95, "1111011900")], true],
    ["신뢰도가 하한에 못 미침", [at(0.59, "1111011900")], false],
    ["신뢰도가 없음", [at(undefined, "1111011900")], false],
    [
      "동점 후보의 법정동이 다름",
      [at(0.98, "4311025021"), at(0.98, "4413025022")],
      false,
    ],
    [
      "행정동 이름이라 8자리 코드뿐이고 시군구가 다름",
      [at(0.98, "41115550"), at(0.98, "26110510")],
      false,
    ],
    ["후보가 없음", [], false],
  ])("%s → 사람이 고른다", (_name, candidates, ambiguous) => {
    expect(answer(candidates, ambiguous)).toBeNull();
  });

  it("하한과 같으면 쓴다", () => {
    const edge = at(0.6, "1111011900");
    expect(answer([edge])).toBe(edge);
  });
});
