# transport 기준정보(휴게소·철도역·항구·공항)는 검색되는 Map place로 둔다

> **지금도 유효한 것**: 표시 이름(결정 7), 검색 순위의 "목적지 이름 일치"(결정 9), 공개 상세의 `transport_ref`, 아래 "저장된 교통 장소의 식별자".
> **끝난 것**: 적재, schedule, 미리보기, Valkey 상태. [ADR-138](../adr/138-map-retires-transport.md)로 종료했고 2026-12-21 배포로 운영에 반영됐다.
> 본문의 적재·이행 설명은 과거 기록이다. 새 교통 시설의 추가와 변경은 Map에 반영되지 않는다.

> 이 문서는 종전 **ADR-120**이다. ADR 기준(시스템 전반에 걸치고 되돌리기 어려운 아키텍처 결정)에 들지 않는 기능·원천 단위의 설계 결정이라 2026-12-01에 ADR 목록에서 이 문서로 옮겼다.
> 본문은 원문 그대로이며 `결정 N`·`§N` 번호와 절 제목도 그대로다 — 코드·문서의 `ADR-120 …` 인용은 이 문서를 가리킨다. 본문의 "이 ADR"은 이 문서를 뜻하고, 상태 표기는 옮길 당시의 기록이다.
> 옮겼다고 결정의 효력이 바뀌지는 않는다. 결정을 바꾸려면 이 문서를 고친다.

상태: 제안·구현 PR (2026-11-09, Map #1459 후속). 첫 적재 실측 뒤 accepted로 올린다.
상태 갱신: **accepted** (2026-12-01 소유자 확정. 운영 실측 — 철도역 원천 1,236행·항구 137·휴게소 215·공항 15, 주간 schedule 3회 연속 성공).
부분 대체: ADR-114 결정 7의 ②단계(장소 퇴역) 가운데 **휴게소·공항 place 퇴역을 취소**한다.
주유소 place는 2026-12-05 소유자 결정으로 **PG place로 남는다**([ADR-114](../adr/114-weather-transport-state-in-memory-db.md) "계속 지킬 세부 결정").

## 저장된 교통 장소의 식별자

2026-12-22에 지운 공항·휴게소·주유소 적재 문서에서 지금도 필요한 부분만 옮겼다. provider는 모두 `kor-travel-transport`다. 건수는 같은 날 운영
DB를 읽기 전용으로 센 활성 Feature 수다.

| dataset | 장소 | 분류 / `place_kind` | 자연키 | 활성 |
|---|---|---|---|---:|
| `transport_airports` | 공항 | `06050000` / `airport` | IATA 코드 (`ICN`) | 15 |
| `transport_rail_stations` | 철도역 | `06030300`·`06030200` (결정 5) | anchor 행의 transport 키, `\|`는 `::`로 | 1,236 |
| `transport_ferry_ports` | 여객항 | `06060000` (결정 6) | `{source}:{port_id}` | 137 |
| `transport_fuel_stations` | 주유소 | `06020000` / `fuel_station` | 오피넷 `uni_id` | 11,920 |
| `transport_rest_areas` | 휴게소 | `06040101` / `rest_area` | `name::route_name::direction` ([규칙](rest-area-fuel-link.md)) | 215 |

- 주유소의 `facility_info`에는 셀프 여부, 세차, 편의점, 정비, 상표가 있다. 휴게소에는 노선, 방향, 한국도로공사 코드 연결(`ex_link`)이 있다.
- 유가와 고속도로 돌발 Feature는 모두 퇴역 상태다(유가 12,041, 돌발 3,127). 과거 가격은 `feature.feature_price_values`에서 읽는다.
  `KOR_TRAVEL_MAP_PRICE_STALE_HIDE_DAYS`(기본 4일)보다 오래된 관측은 `current`로 내지 않고, 화면은 관측 날짜를 함께 보인다.
- 오피넷의 `sigun_code`는 법정동 코드가 아니다. 원문에만 있고 주소 판정에 쓰지 않는다.
- 비활성인 옛 dataset(`krairport_airports`, `krex_*`, `opinet_*`)은 카탈로그에 이력으로 남아 있다.

## 배경

2026-11-08 PinVi 여행 시나리오 검증(#1459 §2)에서 운영 `GET /search`가 교통 거점을 거의 찾지
못했다. 2026-11-09 읽기 전용 실측(prod alembic 437)은 이렇다.

- **휴게소**: `transport_rest_areas` place 215건(transport `/rest-areas` 215건과 같다)이 이미 있다.
  그러나 이름이 data.go.kr 표기 그대로 "강릉(인천)"·"행담도"라 "강릉휴게소"를 찾으면 이름이
  검색어를 품지 않는다 — trigram만으로는 "대관령쌈밥"·"대관령약국"과 같은 단계에서 다툰다.
- **공항**: `transport_airports` place 15건이 있다(krairport 원천 place는 404 이후 0건 — 같은
  공항의 두 번째 Feature는 없다). "양양국제공항" 1위는 관광 분류(01000000) "설해원(양양국제공항)"
  이었다. 436 순위는 분류 그룹(관광 0 → 공항 1)이 이름 일치보다 앞이라, 이름이 정확히 같은
  공항이 이름을 품기만 한 관광 행을 넘지 못했다.
- **철도역·여객선 터미널**: transport 출처 Feature가 없다. 역은 MCST·영상 후보에서 온 관광 분류
  몇 개뿐이다. transport에는 T3 저변동 기준정보 export(`/v1/service/exports/rail-stations`,
  `/ferry-ports`, transport ADR-013·`docs/map-{rail,ferry}-reference-export.md`)가 있다.
  운영 transport는 아직 `TRANSPORT_MAP_CURRENT_ENABLED=false`라 두 경로가 503이다.

소유자 방향(2026-11-09): Map이 이미 소비하는 transport 자료로 휴게소·기차역·여객터미널·공항
검색을 채운다. transport 쪽 변경·배포는 Codex 몫이고 이 결정은 Map 쪽만 다룬다.

ADR-114는 transport의 **현재값**(유가·돌발)을 Valkey로 옮기고 PG transport Feature를 퇴역하기로
했다. 그러나 Valkey 표면에는 이름 검색이 없고(결정 7 이행의 소비자 확인), 장소는 현재값이
아니라 **기준정보**다. 검색·근처·상세는 PG Feature에서만 나온다.

## 결정

1. **장소는 PG place Feature다.** 휴게소·공항(기존)과 철도역·항구(신규)는 transport가 정본인
   저변동 기준정보이고 Map 검색·in-bounds·상세의 대상이다. ADR-114 결정 7 ②단계의 휴게소·공항
   place 퇴역은 취소한다. 현재값(유가·돌발·주차)은 계속 Valkey다.
2. **새 dataset 둘**(migration `438_transport_reference_places`, provider `kor-travel-transport`,
   `source_kind=internal`): `transport_rail_stations`·`transport_ferry_ports`. job·schedule·큐
   handler·fixture preview는 기존 transport place와 같은 모양이다. schedule은 주 1회(월 04:30·
   04:40 KST)이고 모든 Map schedule처럼 기본 STOPPED다 — transport가 export를 켠 뒤 운영이 첫
   적재를 돌리고 켠다. operation은 켜 둔다: 그 전에 큐(geo 릴리스 계획·갱신 요청)가 job을 부르면
   503 retryable 실패로 아무것도 적재·퇴역하지 않는다(소음은 받아들인다).
3. **계약은 런타임 검증으로 지킨다**(내부 소비자 — 핀·vendoring 없음). Map은 T3 envelope을
   엄격히 읽는다: 페이지마다 같은 `snapshot_id`·`total_count`, `meta.item_count` = 그 페이지 행 수,
   끝에서 행 합계 = `total_count`, 0건 아님, cursor 순환 없음, 200 본문의 `source_status=failed`·
   `source_collected_at` 부재는 계약 위반. `stale`은 transport가 내는 **마지막 완결 성공 집합**이라
   받아들이고 경고만 남긴다(저변동 기준정보 — 옛 집합 그대로이므로 지울 것을 새로 만들지 않는다).
   503(꺼짐·완결 성공 없음)과 410(snapshot 만료)은 아무것도 적재·퇴역하지 않는 retryable 실패다.
4. **퇴역은 완전 snapshot reconcile이다**(`authoritative_snapshot_complete=True`,
   `retire_absent_from_snapshot=True` — 등산로·둘레길과 같은 경로). transport가 빼면 다음 성공
   적재가 그 Feature를 퇴역한다. 빈 집합은 위 3의 0건 거부로 막는다. 페이지 도중 snapshot이
   만료(410)되면 첫 페이지부터 한 번 다시 읽고, 옛 snapshot 페이지와 섞지 않는다.
5. **철도역은 역마다 하나다.** 원천(KRIC dataset 1294)은 운영기관·노선마다 한 행이다. 이름 키
   (공백 제거·끝의 "역" 제거)가 같고 묶음의 어느 구성원에서든 500 m 안이면 같은 역으로 묶는다.
   행은 transport 자연키 순으로 본다 — 입력 순서와 무관하다. Feature 자연키는 anchor의 transport
   자연키(`|` → `::`, ADR-009)이고, anchor는 **이미 적재된 Feature의 자연키인 구성원**(없으면
   자연키가 가장 작은 구성원)이다 — 환승역에 노선이 새로 생겨도 역 Feature가 다시 주조되지 않는다. 좌표 없는 행은 Feature를
   만들지 않는다(#1459 §4). 묶음에 국가철도 운영사(한국철도공사·코레일·에스알) 노선이 있으면
   기차역(06030300), 아니면 지하철역(06030200)이다. transport `source`가 KRIC 일반철도 목록
   (`kric_general_portal` — 운영기관을 비워 낸다)인 행도 국가철도다(2026-11-10 개정: 부산역·강릉역 등
   174역이 지하철역이었다).
6. **항구는 항구마다 하나**이고 자연키는 transport 자연키(`{source}:{port_id}`)다. 새 분류
   `06060000 교통 > 여객선터미널`(maki `ferry`)을 둔다. 좌표가 없는 항구(transport가 가이드라인
   한 점·범위 밖을 null로 낸다)는 Feature를 만들지 않는다.
7. **표시 이름을 저장한다.** 휴게소 "강릉(인천)" → "강릉휴게소(인천방향)", "행담도" →
   "행담도휴게소"; 역 "중앙" → "중앙역"; 항구 "백령도" → "백령도 여객선터미널"(이미 항·터미널·
   선착장을 말하면 그대로). 원천 이름은 raw와 자연키에 남는다. 휴게소는 표시 이름을 payload에
   실어(`display_name`) 다음 적재가 215건 이름을 한 번 다시 쓴다 — 같은 payload는 적재가 건너뛴다.
8. **주소는 Map geo 역지오코딩이다**(다른 transport place와 같다). T3 `admin`은 모양만 검사한다.
9. **검색 순위에 "목적지 이름 일치" 자리를 더한다**(`/v1/features/search`, cursor v4). 순서는
   일치 단계 → bbox → **목적지 이름 일치** → 분류 그룹 → 이름 일치 → 분류 구체성. 목적지는 검색
   그룹 `SEARCH_DESTINATION_GROUP_MAX`(=1) 이하 — 관광·숙박·온천·역·휴게소·공항·여객선터미널이다.
   이름 **전체**가 검색어와 같은 목적지는 분류 그룹보다 앞이다("양양국제공항" → 공항, "서울역" →
   역이 "서울역사박물관"보다 앞). 첫 낱말을 뗀 일치("안동 도산서원")는 관광(그룹 0)에만 이 자리를
   준다 — 숙박 "신라스테이 해운대"가 "해운대"로 "해운대해수욕장" 앞에 서지 않는다. 이름이 정확히
   같은 목적지끼리는 분류 그룹이 가른다. 식음·주차처럼 목적지가 아닌 분류의 이름 일치는 종전대로
   그룹 뒤에서만 가른다 — "하회마을"이라는 서울 음식점이 관광지보다 앞서지 않는다(436 결정 유지).
   **개정(2026-11-10 운영 점검)**: 고유 이름 목적지(역·휴게소·공항·여객선터미널, 그리고 전통시장
   05070000 — 시장도 검색 그룹 1로 올렸다)의 이름 일치는 관광과 같은 그룹 0으로 본다
   (`destination_exact_search_group`). 그래서 같은 이름의 Tier 1만 있는 관광 행(MCST 촬영지·영상
   후보·관광지 표준의 `01000000`)과는 분류 구체성이 가르고 역·공항·시장 자체가 앞이다. 원안은 그
   중복을 결정 10의 dedup 검토에 맡겼지만 운영 병합은 0건이었고 "서울역"·"김포국제공항"·"자갈치시장"
   1위가 관광 행이었다. 숙박은 예외가 아니다(관광지 이름을 쓴 숙소는 그 관광지 뒤).
10. **중복**: 같은 dataset 안은 5·6이 막는다. 다른 출처(MCST·영상 후보의 "서울역" 관광 행 등)와는
    자동 병합하지 않는다 — 기존 cross-provider dedup 검토 큐(ADR-016)가 다룬다. 공항은 transport가
    유일한 원천이라(krairport 원천 0건) 병합할 대상이 없다.

## 결과 — 잃는 것·남는 것

- KRIC 1294는 **도시·광역철도**다. 지하철·광역 노선에 걸친 역(서울·청량리·남춘천·대전·동대구·
  광주송정 등)은 채워지지만, 일반·고속철도에만 있는 역(전주·순천·익산·여수엑스포·신경주·안동·
  단양 등)은 transport에 원천이 없어 여전히 빠진다 — transport 쪽 원천 추가가 필요하다(Codex).
- transport의 `ferry_terminal_references`(터미널 이름·주소, 좌표 없음)는 export가 없다. 이번은
  항구(`/ferry-ports`)만이다. 버스터미널(`/bus-terminals`)은 범위 밖이다(후속).
- 철도역 anchor 행 자체가 원천에서 빠지면(운영기관·노선·역번호·역명이 바뀌면) 그 역은 새 자연키로
  다시 주조된다(옛 Feature 퇴역 + 새 Feature). 노선 추가로는 바뀌지 않는다.
- 분류는 운영기관으로 가른다 — 한국철도공사가 운영하는 수도권 전철 역(선릉·구로 등)도 기차역이다.
  검색 그룹은 둘 다 1이라 순위에는 영향이 없다.
- 검색 cursor v3은 배포 뒤 VERSION_UNSUPPORTED다(순위 값의 뜻이 바뀌었다).

## transport 조회 키 (2026-12-02 추가)

근거: **ADR-135 §3**(Map은 원천 조인 키를 공개 상세에 typed 필드로 낸다, 2026-12-02). transport 기준정보
place의 **상세 자료**(공항 항공편·주차, 역 시간표, 필요하면 여객선 운항 시간표)는 Map이 싣지 않는다(ADR-135 §1). PinVi 서버가 kor-travel-transport의 토큰 보호 service
export를 **직접** 부른다(주유소가 먼저 그렇게 간다). PinVi는 장소를 Map 공개 상세
`GET /v1/features/{feature_id}`(PinVi `apps/api/app/clients/kor_travel_map.py` `get_feature`)로 받으므로,
그 상세에 transport 쪽 키를 typed로 둔다.

- **필드**: 공개 상세 최상위 `transport_ref` — `kind` 판별 union(`kortravelmap.dto.transport_ref`).
  공항·기차역·지하철역·여객선터미널(원천 kor-travel-transport)에만 있고 그 밖은 null이다.
  - `airport`: `{kind, iata_code, icao_code}` — IATA가 transport 공항·주차 export의 키다.
  - `rail_station`: `{kind, anchor_identity_key, lines[]}` — 역 Feature 하나에 묶인 transport 행 가운데
    **좌표가 있는 행**마다(좌표 없는 행은 결정 5대로 묶음에 들지 않아 `lines`에도 없다)
    `{identity_key, source, operator_name, line_name, station_number, operator_code, line_code,
    station_code}`. 시간표는 노선마다 따로라 소비자는 행마다 부르고 운영기관·노선 이름으로 구분해
    표시한다.
  - `ferry_port`: `{kind, port_key, source, port_id}` — `port_key` = `{source}:{port_id}`.
- **키 형식은 transport 원래 형식이다.** 역 `identity_key`는 transport rail-stations export의
  `natural_key`(= `rail_station_references.identity_key`) 그대로 `|`를 유지한다. Map 자연키
  (`provider_natural_key`)는 결정 5대로 `|`를 `::`로 바꾼 것이라 transport에 보내면 안 된다. transport
  행의 유일성은 `(source, identity_key)`라 `source`를 함께 준다. 일반철도·KTX 행(`source=kric_general_portal`,
  키 `kric_general_portal:<역 id>`)은 transport에 역 하나의 시간표 원천이 없다(transport 철도역 상세 계약은 이 키에 404
  `RAIL_STATION_TIMETABLE_UNSUPPORTED`를 낸다고 정한다) — 소비자는 `source`로 미리 걸러 시간표 영역을 숨길 수 있다.
- **저장**: `PlaceDetail.facility_info["transport_ref"]`(`PlaceDetail`이 typed로 검증 — `visitor_info`와
  같은 방식, DB 열·protocol 함수 불변). 공개 상세는 그것을 떼어 최상위 필드로 내고
  `detail.facility_info`에서는 뺀다(정본 하나). 관리자 상세는 저장값을 그대로 보인다.
- **raw 통째 공개 금지**: 노선별 좌표·`mapping_revision`·`code_collected_at` 등은 싣지 않는다 — raw
  전체는 operator 전용 `/features/{id}/sources`에만 있다.
- **기존 행**: 변환기가 같은 `transport_ref`를 raw payload에도 싣는다. 그래서 이 키가 생기기 전 적재된
  행은 payload hash가 달라 **다음 정기 적재가 한 번 다시 쓴다**(같은 payload면 적재가 Feature 본문을
  건너뛴다 — ADR-108, 결정 7의 휴게소 `display_name`과 같은 방식). 수동 backfill·migration은 없다.
  철도역·항구는 주 1회(월 04:30·04:40 KST), 공항은 월 1회(4일 05:05 KST) schedule이라 그 사이 공개
  상세의 `transport_ref`는 null일 수 있다. 바로 채우려면 운영이 job을 한 번 돌린다(선택) —
  `feature_place_transport_rail_stations_job`·`feature_place_transport_ferry_ports_job`·
  `feature_place_transport_airports_job`. 세 job은 역지오코딩을 하는 적재라 `GEO_HEAVY_POOL`(인스턴스 전체에서
  한 번에 한 run)을 쓴다 — 수동 실행도 그때 돌고 있는 대량 적재(예: MOIS 이어 달리기) 뒤에 줄 선다.
  확인: 적재 run 성공 뒤 공개 `GET /v1/features/<서울역 feature_id>`의 `transport_ref.kind == "rail_station"`이고
  `transport_ref.lines[].identity_key`가 `|` 형식 transport 키(1호선·경의중앙선·공항철도 …)이며, 공항(`GMP` 등)은
  `transport_ref.iata_code`, 항구는 `transport_ref.port_key`가 있다.
- **형식 관용**: 문자열 칸 상한은 transport 열에 맞춘 400자다(역번호 String(80)·항구 ID String(120)·KRIC 코드 Text를
  모두 덮는다). 선택 칸의 `""`·공백은 null로 바꾼다. 공항 ICAO가 대문자 4자(영숫자)가 아니면 null로 두고 적재는
  계속한다(원문은 `facility_info.icao_code`·raw에 남는다). IATA는 자연키라 엄격하다 — 이상한 행 하나가 주간·월간 적재
  전체를 실패시키지 않게 하는 것이 목적이다.
- **주유소 `kind="fuel_station"`**(2026-12-05 소유자 승인. 아래의 Map 상태 표면은 ADR-138로 없어졌고 지금은 PinVi가 같은 id로 transport의
  `/v1/service/transport/fuel-stations/{id}`를 부른다): `natural_key`(오피넷 `uni_id`)와 Map
  주유소 **상태** id `state_feature_id`(`/v1/service/transport/fuel-stations/{id}`, `providers.opinet.fuel_station_state_feature_id`
  — Valkey 상태 값과 같은 함수). 종전 판단("두지 않는다")은 주유소 place 퇴역이 열려 있을 때의 것이었다. 주유소가 PG place로
  남으면서 검색·지도에서 연 주유소(PG UUID)가 현재가 없는 일반 카드로 열리는 결함이 남았고, 이 키가 그 다리다 — 가격은 여전히
  Valkey 하나에 있고 PG에는 조인 키만 둔다(휴게소 `kind="rest_area"`와 같은 모양). payload에도 실어 키가 생기기 전 적재된 행이
  다음 매일 적재에서 한 번 다시 쓰인다.
- **원천 소유**(490, 2026-12-25): 아래 한계를 없앴다. 운영자가 보낸 `transport_ref`는 422로 거절하고, `facility_info`를
  override한 장소도 이 키만은 원천 값을 따른다(460의 `visitor_info`와 같은 규칙).
- **490 이전의 한계 — 운영자 입력이 원천 소유가 아니다**: (1) 운영자가 그 place의 `place.facility_info`를 override하면(관리자
  detail 수정) 그 시점 값이 굳는다 — `visitor_info`(460)와 달리 DB 패치 함수가 이 키를 원천 소유로 다루지 않는다.
  (2) 운영자가 override나 수동 Feature의 `facility_info`에 **임의의 `transport_ref`를 실으면 그대로 공개**된다(형식
  검증만 받는다) — PinVi가 그 키로 transport를 부르므로 엉뚱한 역·공항의 상세가 보일 수 있다.
- 버스터미널(`/bus-terminals`)은 Map place가 없어 범위 밖이다.

## 기각한 대안

- **Valkey 상태에 이름 검색 추가** — 검색·근처·상세가 PG와 Valkey 두 표면으로 갈린다. 장소는
  기준정보이고 PG Feature가 정본 표면이다.
- **노선마다 Feature 하나** — "서울역"이 네 번 나온다(#1459 §7 "부속 시설이 위에 온다"와 같은 부류).
- **이름 일치를 분류 그룹 앞으로 통째로 이동** — 이름이 같은 음식점이 관광지를 넘는다(436이 막은
  사례가 되살아난다). 통합 테스트가 이를 고정한다.
- **휴게소·역 별칭(`feature_search_aliases`)으로 해결** — 215+역 수만큼 행을 손으로 둬야 하고
  원천이 바뀌면 낡는다. 표시 이름은 규칙 하나다.

## 이행

PR(이 결정) 머지 → 배포(alembic 438, 카탈로그 행만) → 휴게소 job 1회(이름 215건 갱신) → transport가
`TRANSPORT_MAP_CURRENT_ENABLED`·철도/해운 기준정보 수집을 켠 뒤 철도역·항구 job 1회 → schedule
start. PinVi 재vendor는 필요 없다(admin/service OpenAPI 불변).
