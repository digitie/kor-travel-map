# kor-travel-concierge YouTube 그룹핑을 curated 테마 source로 삼는다

> 이 문서는 종전 **ADR-061**이다. ADR 기준(시스템 전반에 걸치고 되돌리기 어려운 아키텍처 결정)에 들지 않는 기능·원천 단위의 설계 결정이라 2026-12-01에 ADR 목록에서 이 문서로 옮겼다.
> 본문은 원문 그대로이며 `결정 N`·`§N` 번호와 절 제목도 그대로다 — 코드·문서의 `ADR-061 …` 인용은 이 문서를 가리킨다. 본문의 "이 ADR"은 이 문서를 뜻하고, 상태 표기는 옮길 당시의 기록이다.
> 옮겼다고 결정의 효력이 바뀌지는 않는다. 결정을 바꾸려면 이 문서를 고친다.

### 상태

Accepted (2026-07-08), auto-publish 부분은 ADR-092로 superseded (2026-08-13).
concierge grouping/rule selector는 유지하고 rule 결과의 공개 membership 의미만 후보 lifecycle로
대체한다.

### 배경

kor-travel-map은 이미 kor-travel-concierge의 YouTube 장소 후보를 provider
`kor-travel-concierge-youtube`(dataset `youtube_place_candidates`)로 feature에
적재하고, 0031이 시드한 단일 curated_source + rule로 이를 하나의 `media-places`
테마에 후보화한다. 각 feature는 `detail.payload.kor_travel_concierge.youtube`에
channel/playlist/keyword provenance(id + title)를 이미 담고 있으나, 이 그룹핑은
`display_title` 라벨로만 소비되고 **테마 멤버십**으로는 쓰이지 않았다.

문제: `curated_source_rules`는 place_kind/category/region_scope로만 필터하고
`_APPLY_RULE_SQL`이 `theme_id = rule.theme_id`를 하드코딩해, **하나의 source가 정확히
하나의 테마로만** 팬아웃된다. concierge의 채널/재생목록을 개별 테마로 만들 수 없다.

### 결정

- `curated_source_rules`에 nullable jsonb **`detail_selector`** 추가(0042). rule이
  `{"path": [...], "value": ...}`로 "feature.detail의 특정 path 값이 value와 일치하는
  feature만"을 지정할 수 있게 하고, `_APPLY_RULE_SQL`에 `f.detail #>> path = value`
  술어를 추가한다. → 하나의 source를 detail 값별로 **여러 테마에 팬아웃**(한 rule = 한
  테마, partition은 detail_selector가 담당).
- 별도 concierge API 호출 없이, 이미 적재된 concierge feature의 detail youtube
  값에서 그룹핑을 유도한다. authoritative provider root가 `done/SUCCESS`로 종결되는
  transaction의 source observation trigger가 잠긴 DB set에서
  `sync_concierge_theme_catalog`를 실행한다. 그룹핑(channel/playlist)마다
  slug `concierge-yt-<channel_id>`/`concierge-pl-<playlist_id>`, `theme_group='media'`,
  `visibility='public'` 테마 1개 + 그 그룹핑만 고르는 detail_selector rule 1개
  (`default_action='candidate'`)를 upsert하고 candidate generation을 실행한다. 공개 membership은
  ADR-092 promotion command만 만들며 rule 결과를 auto-publish하지 않는다. 멱등(재실행 시 rule
  중복 생성 없음).
- caller-driven `concierge_theme_sync`/`curated_features_refresh` asset은 제거한다. catalog와
  candidate generation은 exact provider terminal receipt가 있는 동일 root finalizer에서만 실행하며,
  API·Dagster LOGIN이 caller 열거 theme/rule set을 raw DML로 쓰지 못한다.
- apply 술어 지원용 concierge youtube channel_id/playlist_id **부분 표현식 인덱스**
  (해당 feature만 대상 → 작고 빠름).

### 결과 / 트레이드오프

- 같은 물리 feature가 여러 채널/재생목록 rule에 속하면 `theme_feature_candidates` 행이 여러 개
  생긴다. public 지도에는 promotion된 canonical collection/item만 나타나며 Feature 중복 제거는
  canonical aggregate가 소유한다.
- keyword(자유 문자열 검색어) 그룹핑은 slug churn·프로리퍼레이션 위험이 커 초기 범위에서
  제외한다(channel + playlist만). 필요 시 후속에서 확장.
- concierge `/themes`에 change-feed가 없어, 사라진 그룹핑의 stale 테마는 남는다. 프룬은
  후속 과제.
