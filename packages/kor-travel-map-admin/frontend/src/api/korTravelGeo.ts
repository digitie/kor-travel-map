import { responseErrorMessage } from "./error-message";

const KOR_TRAVEL_GEO_PROXY_BASE = "/api/geo";

export interface KorTravelGeoPoint {
  x?: number | null;
  y?: number | null;
  lon?: number | null;
  lat?: number | null;
}

export interface KorTravelGeoAddress {
  admin_dong_code?: string | null;
  full?: string | null;
  legal_dong_code?: string | null;
  parcel_address?: string | null;
  postal_code?: string | null;
  road_address?: string | null;
  road_name?: string | null;
  road_name_code?: string | null;
}

export interface KorTravelGeoRegion {
  admin_dong?: string | null;
  bjd_cd?: string | null;
  eup_myeon_dong?: string | null;
  legal_dong?: string | null;
  sig_cd?: string | null;
  sido?: string | null;
  sigungu?: string | null;
}

export interface KorTravelGeoCandidate {
  address?: KorTravelGeoAddress | null;
  confidence?: number | null;
  distance_m?: number | null;
  match_kind?: string | null;
  point?: KorTravelGeoPoint | null;
  region?: KorTravelGeoRegion | null;
}

export interface KorTravelGeoResponse {
  /** 지번의 행정구역을 하나로 정하지 못했으면 true. 옛 geo의 응답에는 없다. */
  ambiguous?: boolean;
  candidates: KorTravelGeoCandidate[];
  status: string;
  total?: number;
}

export interface KorTravelGeoCoord {
  lat: number;
  lon: number;
}

export interface KorTravelGeoCodes {
  admin_dong_code?: string;
  legal_dong_code?: string;
  road_name_code?: string;
  sido_code?: string;
  sigungu_code?: string;
}

async function postKorTravelGeo<T>(
  path: "/v2/geocode" | "/v2/reverse" | "/v2/search",
  body: Record<string, unknown>,
): Promise<T> {
  const url = `${KOR_TRAVEL_GEO_PROXY_BASE}${path}`;
  const response = await fetch(url, {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
    },
    credentials: "same-origin",
    cache: "no-store",
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const detail = await response.text().catch(() => "");
    throw new Error(responseErrorMessage(response, detail));
  }
  return (await response.json()) as T;
}

export function reverseGeocode(
  coord: KorTravelGeoCoord,
): Promise<KorTravelGeoResponse> {
  return postKorTravelGeo<KorTravelGeoResponse>("/v2/reverse", {
    lon: coord.lon,
    lat: coord.lat,
    include_region: true,
    include_zipcode: true,
    radius_m: 100,
  });
}

export function geocodeAddress(
  address: string,
  type: "parcel" | "road" = "road",
): Promise<KorTravelGeoResponse> {
  return postKorTravelGeo<KorTravelGeoResponse>("/v2/geocode", {
    fallback: "api",
    ...(type === "road"
      ? { road_address: address }
      : { jibun_address: address }),
  });
}

export function searchDistricts(
  query: string,
  options: { sigCd?: string; size?: number } = {},
): Promise<KorTravelGeoResponse> {
  return postKorTravelGeo<KorTravelGeoResponse>("/v2/search", {
    query,
    type: "district",
    page: 1,
    size: options.size ?? 10,
    ...(options.sigCd ? { sig_cd: options.sigCd } : {}),
  });
}

/** 정지오코딩 답을 그대로 쓰는 신뢰도 하한. Map 적재의 `ADDRESS_CODE_MIN_CONFIDENCE`와 같다. */
const SETTLED_GEOCODE_MIN_CONFIDENCE = 0.6;

/**
 * 사람이 고르지 않아도 되는 정지오코딩 후보. 없으면 null이고, 목록에서 고르게 한다.
 *
 * geo가 모호하다고 답했거나, 신뢰도가 하한에 못 미치거나, 최고 신뢰도가 같은 후보들의
 * 행정구역이 갈리면(번지 없이 리 이름만 물은 경우) 정해지지 않은 것이다. 10자리 법정동코드로
 * 비교하고, 그것을 가진 후보가 없으면 시군구코드로 비교한다. 적재의
 * `_best_geocode_candidate`와 같은 규칙이다.
 */
export function settledGeocodeCandidate(
  response: KorTravelGeoResponse,
): KorTravelGeoCandidate | null {
  if (response.ambiguous) return null;
  const confidence = (candidate: KorTravelGeoCandidate) =>
    candidate.confidence ?? 0;
  const best = Math.max(0, ...response.candidates.map(confidence));
  if (best < SETTLED_GEOCODE_MIN_CONFIDENCE) return null;
  const tied = response.candidates.filter((item) => confidence(item) === best);
  const codeReaders = [
    (codes: KorTravelGeoCodes) =>
      codes.legal_dong_code?.length === 10 ? codes.legal_dong_code : undefined,
    (codes: KorTravelGeoCodes) => codes.sigungu_code,
  ];
  for (const read of codeReaders) {
    const coded = tied.filter(
      (item) => read(korTravelGeoCodesFromCandidate(item)) !== undefined,
    );
    if (coded.length === 0) continue;
    const distinct = new Set(
      coded.map((item) => read(korTravelGeoCodesFromCandidate(item))),
    );
    return distinct.size === 1 ? (coded[0] ?? null) : null;
  }
  return tied[0] ?? null;
}

export function korTravelGeoCandidateToCoord(
  candidate: KorTravelGeoCandidate | null | undefined,
): KorTravelGeoCoord | null {
  const point = candidate?.point;
  const lon = point?.lon ?? point?.x;
  const lat = point?.lat ?? point?.y;
  if (typeof lon !== "number" || typeof lat !== "number") {
    return null;
  }
  if (!Number.isFinite(lon) || !Number.isFinite(lat)) {
    return null;
  }
  return { lon, lat };
}

export function korTravelGeoCodesFromCandidate(
  candidate: KorTravelGeoCandidate | null | undefined,
): KorTravelGeoCodes {
  const address = candidate?.address;
  const region = candidate?.region;
  const legalDongCode = normalizeCode(
    address?.legal_dong_code ?? region?.bjd_cd,
  );
  const sigunguCode = normalizeCode(
    region?.sig_cd ?? legalDongCode?.slice(0, 5),
  );
  const sidoCode = normalizeCode(sigunguCode?.slice(0, 2));
  return compactRecord({
    admin_dong_code: normalizeCode(address?.admin_dong_code),
    legal_dong_code: legalDongCode,
    road_name_code: normalizeCode(address?.road_name_code),
    sido_code: sidoCode,
    sigungu_code: sigunguCode,
  });
}

export function korTravelGeoCandidateToAddressRecord(
  candidate: KorTravelGeoCandidate | null | undefined,
): Record<string, unknown> {
  const address = candidate?.address;
  const region = candidate?.region;
  return compactRecord({
    admin: firstText(region?.admin_dong, region?.eup_myeon_dong),
    bjd_code: normalizeCode(address?.legal_dong_code ?? region?.bjd_cd),
    legal: firstText(address?.parcel_address, regionName(region)),
    road: firstText(address?.road_address, address?.road_name),
    road_address_management_no: undefined,
    road_name_code: normalizeCode(address?.road_name_code),
    sigungu_code: normalizeCode(
      region?.sig_cd ?? address?.legal_dong_code?.slice(0, 5),
    ),
    sido_code: normalizeCode(region?.sig_cd?.slice(0, 2)),
    sido_name: textOrUndefined(region?.sido),
    sigungu_name: textOrUndefined(region?.sigungu),
    postal_code: normalizeCode(address?.postal_code),
  });
}

function compactRecord<T extends Record<string, unknown>>(value: T): Partial<T> {
  return Object.fromEntries(
    Object.entries(value).filter(([, item]) => {
      if (item === null || item === undefined) return false;
      if (typeof item === "string" && item.trim().length === 0) return false;
      return true;
    }),
  ) as Partial<T>;
}

function firstText(
  ...values: Array<string | null | undefined>
): string | undefined {
  return values.map(textOrUndefined).find((value) => value !== undefined);
}

function normalizeCode(value: string | null | undefined): string | undefined {
  const text = textOrUndefined(value);
  return text?.replace(/\D/g, "") || undefined;
}

function regionName(region: KorTravelGeoRegion | null | undefined): string | undefined {
  return firstText(
    [region?.sido, region?.sigungu, region?.legal_dong]
      .map(textOrUndefined)
      .filter((value) => value !== undefined)
      .join(" "),
  );
}

function textOrUndefined(value: string | null | undefined): string | undefined {
  const trimmed = value?.trim();
  return trimmed && trimmed.length > 0 ? trimmed : undefined;
}
