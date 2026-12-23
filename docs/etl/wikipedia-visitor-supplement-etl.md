# 위키백과 소개는 원천 방문 안내를 덮지 않는 "보조 안내"로, 장소↔문서 매칭은 fail-closed 규칙으로 싣는다

> 이 문서는 종전 **ADR-131**이다. ADR 기준(시스템 전반에 걸치고 되돌리기 어려운 아키텍처 결정)에 들지 않는 기능·원천 단위의 설계 결정이라 2026-12-01에 ADR 목록에서 이 문서로 옮겼다.
> 본문은 원문 그대로이며 `결정 N`·`§N` 번호와 절 제목도 그대로다 — 코드·문서의 `ADR-131 …` 인용은 이 문서를 가리킨다. 본문의 "이 ADR"은 이 문서를 뜻하고, 상태 표기는 옮길 당시의 기록이다.
> 옮겼다고 결정의 효력이 바뀌지는 않는다. 결정을 바꾸려면 이 문서를 고친다.

- 상태: proposed (2026-11-29, 구현 PR #1587과 함께. 2026-11-30 적대 리뷰 2인 반영 — 정확 일치만 싣기·QID 충돌 강도·
  관리자 차단 목록·공개 읽기 필터·신선도·`source` 판별 union·원천 오류 본문 처리). 내부 테스트 단계 — 소유자 결정:
  비상업, 상용화 예정 없음. **정식 공개 전 재검토 대상**: 라이선스 표시·매칭 정확도 표본 감사 결과를 보고 accepted
  또는 철회.
- 날짜: 2026-11-29 (개정 2026-11-30)
- 결정자: Claude(설계·구현), 소유자 지시(2026-11-29 "장소 상세 정보 원천에 위키백과를 추가",
  "Wikipedia-API(PyPI) 공개 client를 직접 쓴다 — 새 `python-wikimedia-api` 저장소는 만들지 않는다", 2026-11-30
  "내부 테스트 단계라 처음에는 소량 수동 실행만 한다. schedule은 STOPPED로 두고 표본 감사가 끝난 뒤에 켠다")
- 관계: ADR-126(`PlaceVisitorInfo` — 원천 소유 방문 안내)을 **바꾸지 않고** 옆에 보조 목록을 더한다. ADR-133(대표
  원천만 base field를 쓰고 보조 원천 정보는 별도 보존, #1589 머지)의 결정 3 — 대표가 아닌 provider 원천의 방문 안내 —
  과 **같은 목록**(`visitor_info_supplements`)을 쓴다(아래 §2 판별 union). ADR-121(장소 속성 — link에서 유도, ETag
  digest)·`feature_search_prominence`(451)와 같은 "Feature 쓰기 문 밖의 파생 표" 모양이다. ADR-006·ADR-044(provider는
  공개 client 직접 사용, adapter 금지)를 따른다. migration `463_place_wikipedia_matches`(임시 번호 — 병행 PR #1588이
  먼저 머지되면 464로 재번호, `down_revision`은 그 463).

## 컨텍스트

- 방문 안내(`visitor_info`)는 TourAPI·국가유산청·산림청·표준데이터가 채운다. 소개문(`description`)이
  없는 장소가 많다(박물관·휴양림 일부, TourAPI 상세 미수신, 표준데이터 관광지 등).
- 한국어 위키백과에는 지명·문화유산·산·섬·사찰 문서가 많다. 본문은 **CC BY-SA 4.0**(동일조건변경허락)이고,
  Wikidata는 CC0다.
- `visitor_info`는 **원천 소유**다(ADR-126 개정 2026-11-29, migration 460): 한 place에 한 원천(대표)이 쓰고 override가
  덮지 못한다. 위키백과는 Feature를 만드는 원천이 아니고(대표가 될 수 없다), 다른 원천의 문장을 바꿔서도 안 된다.
- 가장 큰 위험은 **매칭 오류**다 — 같은 이름의 다른 장소(전국의 "남산"·"향교"·"용두암"), 한 글자로 갈리는 형제 문서
  ("44호분"·"45호분", "동삼층석탑"·"서삼층석탑", "좌상"·"입상"), 동명 문서(인물·행정구역·사건), 좌표가 없는 문서,
  넓은 지형(산·섬)의 대표 좌표.
- 두 번째 위험은 **원천 쪽 흔들림이 공개 데이터를 지우는 것**이다 — MediaWiki는 지연(`maxlag`)·오류를 HTTP 200
  본문(`{"error": …}`)으로도 돌려준다. 그것을 "후보 0건"·"문서 없음"으로 읽으면 맞는 매칭과 요약이 사라진다.
- 공공누리를 전제로 한 `ContentLicense`(이미지, `kogl_type` 0~4)는 CC BY-SA를 표현하지 못한다.

## 결정

### 1. 저장 — Feature 밖의 파생 표 둘, 공개는 `visitor_info_supplements` 목록

- 판정 표 `feature.place_wikipedia_matches`(feature_id PK)에 **판정과 요약을 함께** 둔다:
  - 판정 — `state`(`matched`·`ambiguous`·`unmatched`)·`reason`·`match_method`(`identifier`·`exact_name`)·
    `wikidata_qid`·`article_title`. `ambiguous(qid_taken|qid_conflict)` 행은 노렸던 QID·방법·제목을 남긴다(§4-8).
  - 판정 입력 — `place_name`(판정 때 장소 이름)·`place_fingerprint`(이름·좌표·국가유산 키 지문)·`rule_version`.
  - 근거 — `evidence`(jsonb, 64 KiB CHECK — 코드가 32 KB에서 후보를 덜어 낸다): 장소 입력, 후보별 QID·거리·이름
    점수·P31·판정(verdict), 두 번 관측 대기, QID 충돌·차단·문서 사라짐 기록.
  - 요약 — `summary`(typed `WikipediaVisitorSupplement` jsonb, 64 KiB CHECK, `source='wikipedia'`, 문서·판 링크
    호스트 `https://ko.wikipedia.org/`만 CHECK)·`revision_id`·`revision_timestamp`·`summary_fetched_at`.
  - 상태 — `decided_at`·`checked_at`(신선도 확인)·`demotion_observed_at`·`empty_intro_observed_at`(두 번 관측의 첫
    관측)·`recheck_requested`(재판정 요청).
  - `matched` 행의 QID는 부분 유일 색인으로 **한 문서 = 한 장소**다.
- 관리자 차단 표 `feature.place_wikipedia_blocks`((feature_id, wikidata_qid) PK, `reason`·`blocked_by`·`blocked_at`).
  판정(후보에서 뺌)·기록(그 QID로 `matched`를 쓰지 않음)·공개 읽기(즉시 숨김) 셋이 모두 지킨다. 넣기는 운영자
  SQL(소유자 롤)이고 절차는 `docs/runbooks/wikipedia-supplements.md`다. 런타임은 읽기만 한다. kill switch·prune은 이
  표를 지우지 않는다(파생 데이터가 아니라 운영자 결정이다).
- Feature 표·`facility_info`는 건드리지 않는다. 그래서 원천 소유 규칙(460)·provider patch·override·payload hash·
  Feature write gate(ADR-111)·대표 원천 base 쓰기(ADR-133)와 엮이지 않는다. `feature.features` FK는 두지 않는다
  (451·455와 같다 — purge 증거 포획·Feature 잠금과 엮지 않는다). 대상에서 빠진 Feature의 판정 행은 다음 job이 지운다.
- **공개 읽기 필터**(`GET /v1/features/{id}`): 지금 규칙 판(`rule_version`)의 `matched`, 공개 판정 방법(§2 M-8),
  공개 place이면서 대표 원천이 대상 범위(§3)인 것, 판정 때 이름 = 지금 이름(`place_name = features.name`), 차단
  아님. 하나라도 어긋나면 그 항목을 내지 않는다 — 다음 판정이 바로잡을 때까지 틀릴 수 있는 것을 보이지 않는다.
- 대안 — `facility_info["visitor_info_supplements"]`: provider patch가 `facility_info`를 통째로 바꾸므로 원천
  갱신마다 지워지고, 지우지 않게 하려면 460 루틴을 또 고쳐 원천 소유 규칙에 예외를 만든다. 버렸다.
  대안 — enrichment `SourceLink`/`SourceRecord`: provider dataset·snapshot·seal 경로 전체(ADR-113/115/117)를
  타야 하고, 매칭이 틀렸을 때 link가 Feature 병합·대표 원천(ADR-125·133)에 섞인다. 버렸다.

### 2. 계약 — `source` 판별 union, CC BY-SA를 공공누리와 다른 license kind로

- 공개 `GET /v1/features/{id}`에 `visitor_info_supplements`(기본 `[]`, 최대 10)를 더한다(additive). `visitor_info`는
  그대로다(정본 하나 — 대표 원천 안내). ETag는 행의 `revision_id`·요약 시각을 속성 digest에 섞는다(ADR-121 방식).
  끄면 행을 읽지 않으므로 ETag도 바뀐다.
- **항목은 `source` 판별 union이다(M-6)** — OpenAPI `oneOf` + `discriminator`:
  - `WikipediaVisitorSupplement`(`source: "wikipedia"`): `language: "ko"`, `title`, `source_url`(문서 최신판),
    `revision_id`, `revision_url`(**보여 준 판** `?oldid=` 영구 링크), `revision_timestamp`(그 판의 편집 시각),
    `wikidata_id`, `attribution`, `license`(`TextContentLicense`), `description`, `truncated_fields`,
    `retrieved_at`. `source_url`·`revision_url`은 `^https://ko\.wikipedia\.org/` 패턴(DB CHECK도 같은 호스트).
  - `ProviderVisitorSupplement`(`source: "provider"`, `visitor_info: PlaceVisitorInfo`): ADR-133 결정 3의 "대표가 아닌
    provider 원천의 방문 안내"(공공누리 원천). 원천은 `visitor_info.source`, 출처 문구는 `visitor_info.attribution`,
    이미지 이용 조건은 이미지마다 `ContentLicense` 그대로다 — 새 어휘를 만들지 않는다. **계약만 먼저 정하고 Map은
    아직 채우지 않는다**(후속 `T-SECONDARY-VISITOR-INFO`). 소비자가 지금부터 같은 목록을 읽게 하려는 것이다.
  - 소비자 규칙: 모르는 `source`·`license.kind`의 항목은 **그 항목만** 표시하지 않는다(목록 전체를 버리지 않는다).
- `TextContentLicense`(`kind: "cc_by_sa_4_0"`, `name`, `url`(라이선스 원문), `attribution_required: true`,
  `share_alike: true`, `derivatives_allowed: true`, `commercial_allowed: true`). 이미지용 `ContentLicense`(공공누리)와
  섞지 않는다: 이미지 불변식(`kogl_type` 확인)을 깨지 않는다.
- **원문 그대로.** 소개 단락(`exintro`)을 MediaWiki TextExtracts의 평문(`ExtractFormat.WIKI` = `explaintext`)으로
  받는다. Map은 앞뒤 공백과 3줄 이상 빈 줄만 접는다 — 요약·재작성·번역 없음. 상한(8,000 코드포인트)을 넘으면 자르고
  `truncated_fields`에 남긴다. HTML 형식은 링크·각주 마크업을 소비자가 다시 걸러야 해 버렸다.
- **변경 표시(M-7).** 도입부만 평문으로 옮긴 것은 CC BY-SA의 "변경" 표시 대상이다 — `attribution`이
  `위키백과 '<제목>' 문서 도입부 발췌(평문) · CC BY-SA 4.0`이다. 소비자는 이 문구를 그대로 보이고, 출처 링크는
  **보여 준 판**(`revision_url`)으로, 라이선스 링크(`license.url`)를 함께 건다. 본문을 고쳐 쓰거나 다른 글과 섞지
  않는다. 잘린 경우 "더 보기"는 원문(`source_url`)으로 보낸다.
- **판정 방법은 공개 필드로 내지 않는다(M-8).** 내부 테스트 동안 공개 읽기는 식별자 일치·정확 일치만 낸다(§1 필터,
  `PUBLIC_MATCH_METHODS`). 그 방법을 응답에 싣지 않는 이유: 소비자가 그 값으로 더 나은 결정을 할 수 없고(공개 여부는
  Map이 이미 정했다), 내부 규칙 어휘(`exact_name` 등)를 계약에 묶으면 규칙을 고칠 때마다 계약이 바뀐다. 감사는
  `evidence`·`match_method` 열로 한다. 정식 공개 때 "신뢰도"를 보여야 한다는 요구가 생기면 그때 별도 결정한다.

### 3. 범위·우선순위·처리량 — 원천 안내를 덮지 않는 보조, 내부 테스트 기본값

- 대상은 **관광 소개 원천이 대표(primary)인 공개 place**다: TourAPI 관광지(`visitkorea_tourist_attractions`),
  국가유산(`krheritage_heritage_features`), 휴양림·수목원(`krforest_recreation_forests`·`krforest_arboretums`),
  박물관·미술관(`datagokr_museums`), 표준데이터 관광지(`datagokr_tourist_attractions`), 해수욕장
  (`khoa_beaches`). MOIS 인허가·주차장·교통 등은 넣지 않는다(체인점·동명 업소 오매칭 위험이 크고 소개 가치가 낮다).
- 한 run이 **새로 판정**하는 장소 수는 예산(`KOR_TRAVEL_MAP_WIKIPEDIA_RUN_PLACE_BUDGET`)이다. 순서:
  ① 입력 지문(이름·좌표·국가유산 키)이 바뀐 장소 — 공개 중인 판정이 남의 것일 수 있다(M-4, 최우선) →
  ② 강등 두 번째 관측 대기·재판정 요청(문서 삭제·넘겨주기·QID 놓음) → ③ 규칙 판이 바뀐 장소 →
  ④ 판정한 적 없는 장소(원천 소개문이 없는 곳 먼저) → ⑤ 오래된 미매칭·모호(`..._UNMATCHED_RECHECK_DAYS`).
  **매칭된 장소는 주기로 재판정하지 않는다** — 문서 쪽 변화는 매 run 신선도 확인(§5)이 본다.
- **내부 테스트 단계 기본값**(2026-11-30, 소유자 결정 "소량 수동 실행"): schedule STOPPED, 예산 **1,000**(호출 간격
  0.5초·장소당 2~3건이면 판정 약 20~30분), 미매칭·모호 재판정 **180일**, 매칭 재판정 없음(신선도 확인으로 대신).
  옛 기본값(8,000/월·90일 전체 재판정)은 대상 약 2.6만 곳을 매달 1/3씩 다시 묻는 부하였고, 표본 감사 전에는 그
  처리량이 필요 없다. 정식 운영으로 넘어갈 때(schedule을 켤 때) 이 값을 다시 정한다.
- 공개는 원천 소개문 유무와 상관없이 매칭된 요약을 낸다(데이터와 표시 정책 분리). **표시 규칙**: 원천
  `visitor_info.description`이 있으면 그것이 소개이고, 위키백과는 별도 "위키백과" 칸(출처·라이선스 표기)으로만
  보인다 — 두 글을 한 문단으로 합치지 않는다. PinVi는 원천 소개문이 없을 때 위키백과 칸을 소개 자리에 보인다.

### 4. 매칭 — 식별자 또는 정확 일치만, 모호하면 담지 않는다 (규칙 `wikipedia-match-v2`)

후보 수집:
1. **좌표 후보** — 위키백과 GeoData `list=geosearch`(Wikipedia-API `geosearch`) — 장소 좌표 반경 3km·최대 50건.
   좌표가 없는 장소는 이 단계를 건너뛴다.
2. 후보 문서의 Wikidata 항목(`wbgetentities`, `sites=kowiki`, 50개씩)에서 QID·`P31`(유형)·`P625`(좌표)·
   `P14061`(국가유산청 국가유산포털 ID, `11,00010000,11` 형식 — Map 자연키 `11-00010000-11`과 쉼표↔하이픈만
   다르다)·한국어 label·alias를 읽는다. 이름이 전혀 닮지 않은 좌표 후보(Jaro-Winkler 0.80 미만)는 Wikidata를 묻지
   않는다(호출 절약 — **판정 기준이 아니다**. 문서 제목이 달라도 label·alias가 같을 수 있어 유사도로 거른다).
3. **식별자로 따로 찾지 않는다.** 설계 중 확인(2026-11-29, 공개 API 3건): `P14061`은 속성 예시에만 있고 항목에는
   거의 쓰이지 않는다(숭례문 Q465345·예시 항목 Q482423 모두 값 없음, `haswbstatement` 검색 0건). TourAPI contentid에
   해당하는 Wikidata 속성은 없다. 그래서 좌표 후보의 항목에 `P14061`이 있으면 판정 1로 쓴다. **좌표 없는 문서**
   (GeoData·P625 모두 없음)는 이번 규칙으로는 닿지 않는다(fail-closed).

이름 정규화: NFKC → 소문자 → 괄호 `(…)`·`[…]` 안 제거(문서 제목 `남산 (서울)`의 동음이의 꼬리) → 공백·문장부호
제거. 장소 이름은 앞의 행정구역 낱말(시도 약칭, `…시/군/구`)을 뗀 형도 함께 비교한다(`서울 숭례문`↔`숭례문`).
비교 대상은 문서 제목·label·alias.

판정(먼저 맞는 것):
0. **장소 좌표가 없으면** `unmatched(no_coordinate)`.
1. **차단** — 관리자 차단 목록의 (장소, QID)는 후보에서 뺀다(`verdict=blocked`).
2. **식별자 일치** — 국가유산 자연키와 `P14061`이 같은 QID가 정확히 하나이고 거리 5km 이하이면 이름과 상관없이
   채택(`match_method=identifier`). 같은 키의 QID가 둘 이상이면 `ambiguous`. 5km를 넘으면 버린다(`identifier_far`).
3. **유형 거부** — `P31`이 없거나 거부 유형(사람 Q5, 동음이의 문서 Q4167410, 목록, 분류, 틀, 성씨, 이름, 사건, 축제,
   기업)이면 뺀다.
4. **정확 일치(M-1)** — 정규화 이름이 문서 제목·label·alias 중 하나와 **같아야** 한다(유사도가 아니다). 같아도
   괄호 안까지 포함한 숫자 묶음이 다르거나(`고분 (44호분)`↔`고분 (45호분)`), 양쪽 괄호 꼬리가 서로 다르면 형제
   문서로 보고 거부한다. 거리 ≤ 허용 반경(기본 500m, 넓은 지형 — 산·산맥·섬·공원·국립공원·해변·호수·강·계곡·폭포 —
   3km. 거리는 Wikidata `P625`가 있으면 그것, 없으면 GeoData 거리)이면 통과(`match_method=exact_name`).
   정확 일치가 아닌 후보의 근거에는 형제 차이(숫자 `sibling_number`·방위 `sibling_direction`·상의 자세
   `sibling_statue_form`)·근접 이름(`near_name`, Jaro-Winkler 0.95 이상)·불일치(`name_mismatch`)를 남긴다 — 감사용이다.
5. **모호성** — 통과 후보가 둘 이상이면 거리로 1위가 확실히 앞설 때(2위가 3배 이상·300m 이상 멀 때)만 채택, 아니면
   `ambiguous(ambiguous_candidates)`.
6. 그 밖은 `unmatched`(`no_candidate`·`below_threshold`).
7. **두 번 관측** — 저장 행이 같은 입력(지문·규칙 판)의 `matched`인데 새 판정이 같은 (QID, 제목)의 `matched`가 아니면
   첫 관측은 표시(`demotion_observed_at`, `evidence.pending_demotion`)만 하고 상태·요약을 그대로 둔다. 다음 run에서
   또 그렇게 관측되면 바꾼다. 그사이 `matched`가 다시 관측되면 표시를 지운다. 입력 지문이 바뀌었거나, 저장 QID가
   차단됐으면 기다리지 않는다(남의 것일 수 있는 판정을 하루 더 보이지 않는다).
8. **한 문서 = 한 장소(M-2)** — 같은 QID를 노리는 다른 행(`matched` 또는 `ambiguous(qid_taken|qid_conflict)`)과
   판정 방법의 강도로 겨룬다(식별자 2 > 정확 일치 1): 더 강하면 가져가고 상대는 `ambiguous(qid_taken)`, **같으면 둘 다
   `ambiguous(qid_conflict)`**, 약하면 새 것이 `ambiguous(qid_taken)`. 먼저 적재된 쪽이 무조건 이기던 v1 규칙은 정확성
   근거가 없어 버렸다. 노리던 QID를 놓는 행이 생기면 그 QID로 `ambiguous`가 된 다른 장소에 재판정을 요청한다.

**왜 "정확 일치만"인가 (형제 차이 거부 목록 대신).** 리뷰는 두 길을 냈다 — ① 유사도 0.95를 두고 숫자·방위·좌상/입상
같은 한 글자 차이만 거부, ② 정확 일치(정규화 후 1.0)·식별자만 채택. ②를 골랐다.
- 형제 문서를 가르는 낱말은 열린 집합이다(숫자·방위 외에도 상/중/하, 내/외, 대/소, 신/구, 1·2호, 전/후, 갑/을 …). 거부
  목록은 늘 하나 늦고, 빠진 낱말 하나가 곧 남의 장소에 남의 설명이다. 정확 일치는 집합을 열거하지 않고 막는다.
- 놓치는 값은 작다: 정규화가 공백·문장부호·괄호 꼬리·행정구역 접두를 흡수하고, Wikidata label·alias가 다른 이름
  ("남대문"↔"숭례문")을 덮는다. 놓친 장소는 소개가 비는 것이지 틀린 소개가 아니다(내부 테스트 단계의 비용 함수 —
  오매칭 1건이 누락 여러 건보다 나쁘다).
- 형제 차이 판별(`sibling_difference`)은 버리지 않고 근거 라벨과 괄호 꼬리 거부에 쓴다 — 표본 감사가 "정확 일치가
  아니라 놓친 것"을 분류하는 데 쓴다. 감사 결과 유사 일치가 필요하면 규칙 판을 올려(`v3`) 그때 거부 목록과 함께 다시
  정한다.

`evidence`에는 장소 쪽 입력(이름·정규화형·좌표·자연키·차단 QID)과 후보마다 `qid`·`title`·`distance_m`·
`name_score`·`p31`·판정을 남긴다. 규칙을 바꾸면 `rule_version`을 올리고, 다른 판의 행은 재판정 대상이 되며 그동안
공개 읽기에서 빠진다.

### 5. 요약·신선도 — 매 run 매칭 행 전부를 확인, 묵은 판만 싣는다 (M-5)

- 판정은 요약을 쓰지 않는다. 같은 (QID, 제목)의 `matched`가 이어지면 저장된 요약을 지키고, 그 밖에는 비운다.
- 매 run 판정 뒤 **`matched` 행 전부**를 50개씩 묶어 `action=query&prop=info|revisions`(`rvprop=ids|timestamp`,
  `formatversion=2`, 넘겨주기는 따라가지 않음)로 묻는다 — 최신 판 번호·편집 시각·삭제(`missing`)·넘겨주기(`redirect`).
  - 삭제(또는 잘못된 제목) — 확정 관측이다. 요약을 지우고(삭제 사유가 저작권 침해일 수 있다) 재판정을 요청한다.
  - 넘겨주기 — 그 판이 `..._REVISION_SETTLE_HOURS`(기본 48시간, 24~72)보다 묵었으면 요약을 지우고 재판정을 요청한다.
    어리면 기다린다(넘겨주기 반달리즘일 수 있다).
  - 저장 판과 같으면 확인 시각만 남긴다.
  - 새 판(또는 요약 없음)이 묵었으면 `extracts(exintro)`로 도입부를 받고, 같은 묶음을 한 번 더 물어 판이 그대로일
    때만 싣는다(받는 사이 바뀌면 이번엔 옛 요약 유지). **묵지 않은 새 판은 받지 않는다**(반달리즘 회피 — 옛 판 요약과
    그 영구 링크를 계속 보인다). TextExtracts는 최신 판만 주므로, 늘 편집 중인 문서는 묵을 때까지 옛 요약이다.
  - 도입부가 비었으면 첫 관측은 표시(`empty_intro_observed_at`)만, 두 번째 연속 관측에 요약을 지운다.
- 저장 판·판 시각·영구 링크가 출처 표시(CC BY-SA 귀속 = 제목·보여 준 판 URL·라이선스)에 충분하다.

### 6. 공개 client — Wikipedia-API 직접 사용, 라이브러리 밖 두 호출은 최소 직접 호출, 원천 오류는 지우지 않는다

- 위키백과 `geosearch`·`extracts`는 PyPI **Wikipedia-API 0.17.0**(MIT, import `wikipediaapi`)의 `AsyncWikipedia`를
  그대로 쓴다(ADR-006 — 감싸는 클래스 없음). 라이브러리가 `httpx==0.29.0`·`tenacity==9.2.1`·`click==8.5.1`을 정확히
  요구하므로 그 셋을 `docker/constraints-dagster.txt`에도 적어 CI와 이미지가 같은 판을 설치하게 한다. `py.typed`가
  없어 mypy override(`ignore_missing_imports`)를 둔다.
- Wikidata `wbgetentities`와 MediaWiki 판 상태(`prop=info|revisions`, 50개씩 묶음·판 시각)는 라이브러리 범위 밖이다.
  **새 adapter 저장소를 만들지 않고** Dagster 적재 코드가 공개 Action API를 `httpx`로 직접 부른다(키 없음, 함수 둘).
  SPARQL(WDQS)은 쓰지 않는다 — 조밀 지역 타일 질의가 60초 제한에 걸렸고(2026-11-29 설계 중 1회 확인), 공용 엔드포인트
  부하가 크다.
- **오류 본문(High).** httpx 응답 hook(`event_hooks`)이 `/w/api.php`의 HTTP 200 `error` 본문을 예외로 바꾼다
  (라이브러리 client와 직접 호출 client 둘 다): `maxlag`·`ratelimited`는 기다릴 시간을 실은 예외, 그 밖은 다시 묻지
  않는 예외. 라이브러리 `geosearch`가 오류 본문을 "결과 0건"으로 읽어 판정을 지우던 결함을 여기서 막는다.
- **기다림(Wikimedia Robot policy).** 재시도·대기는 한곳(`_WikimediaUpstream`)에서 한다(라이브러리 재시도는 끈다 —
  `max_retries=0`). `Retry-After`(429·`maxlag`)는 **그대로** 지킨다 — 상한으로 자르지 않는다(옛 60초 자르기는 정책
  위반이었다). 헤더가 없는 `maxlag`는 본문 `lag`와 5초 중 큰 값. 원천이 15분 넘게 기다리라고 하면 더 일찍 묻지 않고
  run을 멈춘다(그 시간 동안 run 슬롯을 쥐지 않는다; 15분은 정책이 5xx 뒤 쉬라는 시간). 5xx·timeout·연결 오류는 5·10·20초
  지수 대기로 세 번까지 다시 묻는다. 호출은 직렬(동시성 1)이고 호출 사이 최소 간격(`..._REQUEST_INTERVAL_SECONDS`,
  기본 0.5초, **하한 0.2초** — 초당 5건 미만)을 지키며, 응답에 1초 넘게 걸린 호출 뒤에는 5초를 쉰다. 모든 요청에
  `maxlag=5`.
- **실패는 지우지 않는다.** 재시도 뒤에도 실패한 장소(신선도 묶음)는 이번 run에서 건너뛰고 저장값을 그대로 둔다.
  장소·묶음 단위 연속 실패가 **5번**이면 원천·망 장애로 보고 run을 멈춘다(Dagster `Failure`).
- User-Agent는 설정값 `KOR_TRAVEL_MAP_WIKIPEDIA_USER_AGENT`(기본 `kor-travel-map/<판> (+https://github.com/digitie/
  kor-travel-map)` — 일반 클라이언트 이름과 공개 저장소 URL; Wikipedia-API가 뒤에 자기 이름을 덧붙인다). `@`(이메일)·
  제어 문자는 설정 검증이 거부한다.
- Wikipedia-API에는 닫기 API가 없다 — 안쪽 httpx client를 `finally`에서 닫는다(실패로 멈출 때도).
- 매칭 규칙·요약 정리는 `kortravelmap.providers.wikipedia`(순수 함수, 네트워크 없음), 규칙 판·판정 방법 강도·근거
  상한은 `kortravelmap.core.wikipedia_match`(기록 repo와 함께 쓰므로 의존 방향의 아래층)가 정본이고, HTTP는
  `kortravelmap.dagster.wikipedia`만 한다.

#### 6a. 라이브러리 범위 재검토와 형식 변경 감지 (2026-12-02 개정, 소유자 지시 "위키백과 접근은 Wikipedia-API로")

**재검토 결과 — 호출별 대응.** Wikipedia-API 0.16.0(2026-09-04 판, PyPI 최신, MIT — 저장소 LICENSE `Copyright (c) 2017
Martin Majlis`, 2026-12-02 기준 저장소 활동 중·보관 아님)을 wheel 소스로 확인했다.

| Map이 받는 것 | 호출 | 처리 | 이유 |
| --- | --- | --- | --- |
| 좌표 후보(제목·거리·좌표) | `list=geosearch` | 라이브러리 `AsyncWikipedia.geosearch` | 라이브러리 범위 안 |
| 도입부 평문 | `prop=extracts&exintro&explaintext` | 라이브러리 `AsyncWikipedia.extracts(page, exintro=1)` | 라이브러리 범위 안 |
| QID·P31·P625·P14061·ko label·alias | Wikidata `wbgetentities` | **직접 호출 유지** | 라이브러리 엔드포인트가 `https://{language}.wikipedia.org/w/api.php`로 고정 — `www.wikidata.org`를 부를 수 없다 |
| 최신 판 번호·판 시각·삭제·넘겨주기·`fullurl`(50개 묶음) | `prop=info\|revisions` | **직접 호출 유지** | 라이브러리에 `prop=revisions`가 없다(`info`의 `touched`는 판 시각이 아니다). 모든 질의에 `redirects=1`을 붙여(호출자가 뺄 수 없다) 넘겨주기가 된 문서를 대상 문서로 바꿔 읽는다 — §5의 넘겨주기 판정이 불가능해진다. `info()`는 한 번에 제목 하나(50배 호출) |
| 문서 URL | `prop=info&inprop=url`의 `fullurl` | 위 직접 호출에 포함 | — |
| 분류·이미지·언어 링크·검색 | — | 쓰지 않는다 | Map이 받지 않는다(Commons 이미지는 §결과 후속) |

라이브러리 내부 hook(`_get`·`_construct_params`)으로 두 직접 호출을 라이브러리 client에 태우는 길은 버렸다 — 공개 API가
아니라 판이 바뀌면 조용히 깨지고, Wikidata는 그래도 닿지 않는다. 직접 호출 둘은 재시도·간격(`_WikimediaUpstream`)을 라이브러리와
함께 쓰고, 응답 hook은 client마다 따로 둔다(아래). **비공개 속성 하나는 쓴다** — 라이브러리에 닫기 API가 없어 `finally`에서 안쪽
httpx client `wiki._client`를 닫는다(없으면 건너뛴다). 라이브러리 판을 올릴 때 이 속성을 다시 확인한다.
**비동기**: 라이브러리가 `httpx.AsyncClient` 위의 `AsyncWikipedia`를 주므로 스레드로 돌리지 않는다. 동시성은 1(직렬)이고
간격·`Retry-After`·느린 응답 뒤 5초는 위 그대로다. 의존 핀은 그대로다(`Wikipedia-API==0.17.0` —
`packages/kor-travel-map-dagster/pyproject.toml`·`docker/constraints-dagster.txt`, Python lock 파일은 저장소에 없고 constraints가
그 역할이다).

**라이브러리의 조용한 기본값.** 0.16.0의 `geosearch` 파서는 `query`·`geosearch`가 없으면 후보 0건, 행의 `dist`·`lat`·`lon`이
없으면 `0`으로 읽는다. 거리 0m는 500m 반경을 통과하므로 원천 키 이름 하나가 바뀌면 이름만 같은 먼 문서가 매칭된다. `extracts`는 없는
문서를 빈 문자열로 준다(판 재확인이 삭제로 다루므로 그대로 둔다). 그리고 모든 질의에 `redirects=1`을 붙이므로, 넘겨주기가 된 문서의
도입부를 물으면 **대상 문서의** 도입부를 준다 — 넘겨주기 표시가 사라진다.

**형식 변경 감지(schema drift).** `kortravelmap.providers.wikipedia`에 "필드 → 원천 키" 표(`_*_FIELDS`)와 검사 하나
(`_check_fields`)를 두고 `WikimediaSchemaDriftError`(`ValueError` 하위)를 낸다. 키가 없는 것과 값이 빈 것(`aliases: {}`)을
구분한다.
- 응답 단위: 행이 1개 이상인데 어떤 필드의 키가 **모든 행에서** 없으면 형식 변경. 일부 행에만 없으면 희소 필드로 본다.
  늘 오는 필드는 **한 행이라도** 없으면 형식 변경이다: `geosearch`의 `title`·`dist`, `extracts`의 `extract`, 판 상태의
  `title`·`fullurl`·`revisions`, `wbgetentities` 항목의 `labels`·`aliases`·`claims`·`sitelinks`(청하면 빈 객체로라도 온다).
- **hook을 client마다 나눈다.** 라이브러리 client 전용 hook(`check_library_response`)이 라이브러리보다 먼저 `error` 본문,
  `geosearch`·`extracts` 모양을 본다. Map이 라이브러리로 부르는 것은 그 둘뿐이라, 경로가 `/w/api.php`가 아니거나 둘 중 어느 것도
  아닌 라이브러리 요청은 그 자체로 형식 변경이다(라이브러리가 요청 모양을 바꾸면 검사를 건너뛰지 않는다 — fail-closed).
  직접 호출 client의 hook(`raise_on_mediawiki_error`)은 `error` 본문만 보고, 모양은 파서가 본다.
- 파서는 추가로 요청한 제목이 응답에 하나도 빠지지 않았는지(`wbgetentities`는 넘겨주기·없는 제목을 요청 제목을 실은 `missing`
  표시로, 밑줄 제목은 sitelink의 공백 제목으로 돌려준다 — 2026-12-02 공개 API 실응답, fixture
  `packages/kor-travel-map-dagster/tests/fixtures/wikipedia/wbgetentities_redirect_underscore.json`·`geosearch_empty.json`·
  `extracts_followed_redirect.json`), 제목으로 찾은 항목에 kowiki sitelink가 있는지, claim 구조(`mainsnak.snaktype`·
  `datavalue.value`)와 P31 `id`·P625 `latitude`/`longitude`/`globe`·P14061 문자열 모양, `normalized`의 `from`/`to`, `redirect`가
  bool인지 본다.
- **넘겨주기를 따라간 도입부는 싣지 않는다.** `extracts` 응답에 `query.redirects`가 있으면 hook이 막는다. 판 재확인이 넘겨주기면
  받는 사이 바뀐 것(`changed_during_fetch`)이고, 판 상태가 두 번 다 넘겨주기가 아니라고 했는데 따라갔으면 형식 변경이다.
- 처음 보는 키는 그것만으로 실패시키지 않는다. 예외 메시지·Dagster metadata에 키 이름과 **공개 식별자**(처음 어긋난 문서
  제목 또는 QID, `feature_id`)만 싣는다. 필드 값은 싣지 않는다.
- **범위는 엔드포인트마다 다르고, run은 끝에서 실패한다.** 어긋난 응답의 내용은 하나도 쓰지 않는다. 이번 run에서 그 전에
  판정·갱신한 장소는 그대로 남는다.
  - 판정 단계(`geosearch`·`wbgetentities`) → 판정만 멈춘다. 신선도 확인은 그대로 돈다 — 삭제·넘겨주기 문서의 요약을 지우는
    유일한 곳이라 형식 변경 하나가 그것을 막으면 안 된다.
  - `extracts` → 도입부 받기만 멈춘다(그 뒤 묶음의 새 판은 옛 요약 유지). 삭제·넘겨주기 정리와 확인 시각 기록은 계속한다.
  - `prop=info|revisions` → 신선도 확인도 멈춘다(판 상태를 믿을 수 없으면 지울지 말지 정할 수 없다).
  - 끝에서 모은 형식 변경 전부를 Dagster `Failure` 하나로 낸다(`schema_drift_count`·`schema_drift_endpoint`·
    `schema_drift_missing`·`schema_drift_unseen_keys`·`schema_drift_identifiers`). 끄는 옵션은 두지 않는다 — Map 안의 한
    job이라 끌 소비자가 없다.

**값 의미 변화.** 정상 응답에서는 없다 — 저장 계약(`place_wikipedia_matches`·`WikipediaVisitorSupplement`)·공개 규칙·
`rule_version`(`wikipedia-match-v2`)·도입부 형식(라이브러리 `ExtractFormat.WIKI` + `clean_extract`, 이전과 같은 경로)이 그대로다.
달라지는 것은 비정상 응답뿐이다.

| 비정상 응답 | 예전 | 이제 |
| --- | --- | --- |
| kowiki sitelink 없는 항목·모양이 다른 claim 값 | 건너뜀 → 후보가 "Wikidata 없음"·"유형 없음"으로 unmatched | 판정 멈춤, run 실패 |
| `geosearch` 행에 `dist` 없음 | 거리 0m로 읽음 | 판정 멈춤, run 실패 |
| `fullurl` 없음 | 제목으로 URL을 만듦 | 신선도 확인 멈춤, run 실패 |
| `prop=info\|revisions` 모양 오류(판 번호·요청 제목 없음 등) | **그 묶음만 건너뛰고 run은 성공** | **신선도 확인 멈춤, run 실패** |
| `extracts`가 넘겨주기를 따라감 | 대상 문서의 도입부를 원 문서 요약으로 실음 | 싣지 않음(받는 사이 넘겨주기가 됐으면 `changed_during_fetch`, 아니면 형식 변경) |

### 7. 운영 — Dagster job·pool·schedule·kill switch·env

- job `place_wikipedia_supplements`(op 하나: 정리 → 판정 → 신선도), Dagster pool **`kor_travel_map.wikipedia`**
  (인스턴스 전역 한 run — 동시성 1을 run 사이에서도 지킨다), schedule `place_wikipedia_supplements_monthly_schedule`
  (매월 20일 03:10 KST, 기본 **STOPPED** — 내부 테스트 단계는 소량 수동 실행만, 표본 감사가 끝난 뒤에 켠다).
  `max_runtime` 6시간. ADR-121 snapshot·seal·Feature write gate 경로를 타지 않는다(Feature를 쓰지 않는다).
- **kill switch** `KOR_TRAVEL_MAP_WIKIPEDIA_ENABLED`(기본 true — 내부 테스트 단계). false이면 api는 즉시
  `visitor_info_supplements=[]`를 내고(읽지 않음), job은 외부 호출 없이 판정 표의 행을 **전부 지운다**(차단 목록은
  남긴다 — 다시 켜면 처음부터 판정).
- **Manager 배선이 필요한 env**(kor-travel-docker-manager compose): Map api — `KOR_TRAVEL_MAP_WIKIPEDIA_ENABLED`.
  Map Dagster code-server — `KOR_TRAVEL_MAP_WIKIPEDIA_ENABLED`·`…_RUN_PLACE_BUDGET`·`…_UNMATCHED_RECHECK_DAYS`·
  `…_REQUEST_INTERVAL_SECONDS`·`…_REVISION_SETTLE_HOURS`·`…_USER_AGENT`(ENABLED 밖은 기본값이면 배선하지 않아도 된다).
  PinVi api — `PINVI_WIKIPEDIA_ENABLED`(PinVi ADR-082).
- 표본 감사·차단·끄기 절차는 `docs/runbooks/wikipedia-supplements.md`.

## 결과

- 긍정: 원천 안내를 건드리지 않고 소개가 없는 장소를 채운다. 매칭은 식별자·정확 일치만이라 형제 문서 오매칭이
  구조적으로 막힌다. 원천 지연·오류가 공개 데이터를 지우지 않는다(오류 본문 예외화 + 두 번 관측). 판정 근거가 행마다
  남아 감사할 수 있고, 잘못 붙은 것은 차단 목록으로 바로 숨긴다. 라이선스·변경 표시·보여 준 판 링크가 계약에 typed로
  실린다. 같은 목록이 ADR-133 보조 원천 안내를 받는다. 끄면 즉시 사라진다.
- 부정: 판정은 보수적이라 놓치는 문서가 많다(이름이 다르게 적힌 장소 — Wikidata 사전 거름이 문서 제목만 보므로
  label·alias로만 같은 문서는 사전 거름을 넘을 때만 닿는다, 좌표 없는 문서, 정확 일치가 아닌 이름). 늘 편집 중인
  문서는 묵은 판이 생길 때까지 옛 요약이다. Wikidata·판 상태 직접 호출은 라이브러리 밖의 작은 HTTP 코드다(ADR-006
  "adapter 금지"의 대상인 공개 client 감싸기가 아니라, client가 없는 공개 API의 최소 호출). 매 run 신선도 확인은
  매칭 행 50개당 1~2건을 쓴다.
- 후속: `T-SECONDARY-VISITOR-INFO`(provider 항목 채우기 — ADR-133), Commons 이미지(파일별 라이선스), 매칭 표본
  감사(정확도 측정 → accepted 판단·schedule 켜기·처리량 기본값 재결정), 관리자 화면의 판정 열람·차단(지금은 SQL),
  정식 공개 전 라이선스 표시 재검토.
