# weather 예보는 `since` 증분을 지금 Valkey 세대에 병합하고, 하루 한 번 전량으로 다시 맞춘다

> **과거 결정 기록이다.** 이 적재는 [ADR-137](../adr/137-map-retires-weather-relay.md)로 종료했고 2026-12-21 배포로 운영에 반영됐다. Map에는 이 문서가
> 설명하는 코드가 없다. `ADR-114 D3`·`D4`·`W3`의 원문은 2026-12-22에 지웠고, 남길 부분은
> [ADR-114](../adr/114-weather-transport-state-in-memory-db.md)에 있다.

> 이 문서는 종전 **ADR-122**이다. ADR 기준(시스템 전반에 걸치고 되돌리기 어려운 아키텍처 결정)에 들지 않는 기능·원천 단위의 설계 결정이라 2026-12-01에 ADR 목록에서 이 문서로 옮겼다.
> 본문은 원문 그대로이며 `결정 N`·`§N` 번호와 절 제목도 그대로다 — 코드·문서의 `ADR-122 …` 인용은 이 문서를 가리킨다. 본문의 "이 ADR"은 이 문서를 뜻하고, 상태 표기는 옮길 당시의 기록이다.
> 옮겼다고 결정의 효력이 바뀌지는 않는다. 결정을 바꾸려면 이 문서를 고친다.

- 상태: proposed (2026-11-10, 구현 PR과 함께. 배포 뒤 단기·외부 증분 run 시간과 전량/증분 값 대조를 실측하면 accepted)
- 날짜: 2026-11-10 (2026-11-11 개정 — weather `membership_digest`·`clock_epoch`를 쓴다, 결정 8·9; 2026-12-12 개정 —
  거부된 주기 전량이 증분을 멈추지 않고, 거부 기준은 서비스 세대의 유효 위치 수까지만 요구한다 낮춘다, 결정 11)
- 결정자: Claude(설계·구현), 소유자 지시("Map 예보 적재를 증분으로, 정확성이 속도보다 먼저")
- 관계: **ADR-114 W3의 "받을 때는 전량 — `since` 증분은 쓰지 않는다"를 대체**한다(나머지 W3 — ETag·410·422·503
  재시도·요청 계수 — 는 그대로). ADR-114 D3(세대 교체 CAS)·D4(거부 기준)를 그대로 쓰되 D4는 전량에만 건다.
  ADR-104·105(Map은 KMA를 직접 적재하지 않고 PG weather feature도 없다)는 그대로다 — 이 ADR은 Valkey 상태만 다룬다.

## 컨텍스트

- `weather_state_forecast_*`(W3 `short`·`external`·`ultra_short`·`mid`)는 run마다 weather
  `/v1/service/exports/forecasts` 전량을 받는다. 단기는 1,168 파일·1.15 GB·134만 point, 외부는 929 파일·531 MB를
  weather가 odroid eMMC에서 읽어야 하고(cold 약 1,174초·674초), Map run은 1,500·1,200초 상한에서
  1,514·1,201초에 ReadTimeout으로 죽었다(2026-11-10).
- weather W3는 이미 `since`와 `meta.next_since`를 준다. 다만 그 계약은 **완전한 증분이 아니다**(아래 "원천 계약").

## 원천 계약 (weather main `3bcda7e` 소스 기준 — `export_forecasts.py`·`export_mid_reader.py`·`export_heads.py`·`export_inventory_selection.py`)

1. **`since`·`next_since`의 뜻.** `next_since`는 snapshot을 얼린 순간의 **publication clock**(행 하나,
   `weather_export_publication_clock`)이다. 승인 generation의 `created_at`이 head 공개 transaction 안에서 그 clock 값으로
   찍히고(`GREATEST(clock + 1µs, now)` — 단조, 동시 공개는 행 잠금으로 직렬), reader는 head vector와 clock을 같은
   REPEATABLE READ에서 읽는다. 그래서 늦게 commit된 공개도 다음 `since`에 걸린다. `next_since`는 manifest 하나의 값이라
   모든 페이지가 같다.
2. **`since`가 고르는 것.** manifest의 승인 scope(KMA 격자·외부 cohort·inventory namespace) 중 `published_at > since`인
   scope를 **통째로** 다시 낸다 — 그 scope의 위치마다 (위치, provider) 묶음 전체(scalar patch가 아니다). 중기는
   (육상, 기온) 쌍의 `max(published_at)`으로 위치마다 고른다. `since`가 아직 발급되지 않은 watermark면 422다.
3. **순서.** 페이지는 manifest scope 순 → 위치 id 순이다. 계약으로 약속된 순서는 아니다(중기는 chunk 순으로 다시
   정렬한다). Map은 순서에 기대지 않는다.
4. **시간 필터.** 매 페이지가 그 요청 시각 `now`로 `target_at > now`만 낸다. metric은 미래 point가 있을 때만 나오고,
   미래 point가 없는 위치는 빼고 페이지를 `stale`로 표시한다. `known_at`은 지난 point까지 포함한 최댓값이다.
5. **tombstone은 없다.** since 응답에는 제거가 실리지 않는다. 다음은 전량에서는 사라지지만 증분에는 흔적이 없다:
   (a) 승인 만료(`source_expiry` — 원천이 그 위치를 주지 않은 지 오래) (b) 위치 비활성화·격자 재편으로 scope에서 빠진
   위치 (c) provider·dataset이 선택에서 빠짐(설정·재배포) (d) 외부 cohort 퇴역 (e) **재공개된** scope에서 미래 시각이
   하나도 없는 위치 — weather는 그 위치를 빼고 페이지를 `stale`로만 표시하므로(어느 위치인지 알리지 않는다) 증분에서는
   재공개 자체가 보이지 않는다. weather 자신도 이 공백을 열린 과제로
   적어 두었다(weather `docs/tasks.md` W-MAP-08 "since delta tombstone(F14/F25)", `docs/design/map-service-exports.md` §3.3
   "시간 since만 쓰면 group 삭제를 놓친다").
6. **snapshot 재발급·fallback.** 같은 선택(style·since·provider 서명)의 같은 manifest는 15분 handle을 재사용·연장한다.
   새 원천이 준비되지 않으면 **같은 선택의 직전 snapshot**을 stale로 다시 낸다 — `since`가 새 값이면 그런 직전 snapshot이
   없어 503이다. provider 서명이 바뀌면 선택이 달라 cursor는 422(도중)지만, **`since` 값 자체는 무효가 되지 않는다** —
   새로 선택된 provider의 옛 scope는 증분에 오지 않는다(위 5(c)의 반대 방향).
7. **전량 재동기화 신호는 없다.** weather는 "전량으로 다시 받으라"를 알리지 않는다. Map이 볼 수 있는 것은 422(아직 발급되지
   않은 watermark)와 `next_since`의 역행뿐인데, **둘 다 DB 복원을 믿을 만하게 알리지 못한다** — clock은 벽시계
   (`greatest(clock_timestamp(), …)`)라 복원 뒤 첫 공개가 곧바로 Map의 cursor를 넘어서고, 그 뒤 증분은 복원 이후 공개만 낸다.
   더해지는 것도 놓칠 수 있다: 다시 켜진 위치(옛 inventory 행·옛 `published_at`)와 새로 선택된 provider의 옛 scope는 증분에
   오지 않는다. 그래서 **weather DB 복원·provider 설정 변경 뒤에는 운영자가 예보 job 넷을 `full_resync: true`로 한 번씩 돌린다.**
8. **증분 503.** weather는 얼리지 못하면 같은 선택(**`since` 포함**)의 직전 snapshot을 stale로 낸다. 새 `since`에는 그것이 없어
   503이다(전량이면 직전 전량 snapshot을 200으로 받는다). 중기는 수집 run이 도는 동안 `unconfirmed_sources`로 그렇게 된다.

## 결정

1. **cursor는 세대 meta에 있다.** 예보 세대 meta(`…:{ds}:{gen}:meta`)에 `sync_mode`(`full`|`delta`)·`sync_cursor`(그
   세대까지 반영한 `next_since`)·`full_synced_at`(사슬을 시작한 전량 run의 시작 시각)·`row_duplicates`를 더한다. cursor는
   세대와 **같은 CAS 교체**로만 전진하므로 "세대는 옛것인데 cursor만 앞선" 상태가 없다. 새 키·PG migration은 없다(meta hash에
   필드가 느는 것이라 키 버전도 그대로 — ADR-114 W2와 같은 판단).
2. **증분 = 지금 세대 + 증분 → 새 세대, 원자 교체.** run은 잠금 → 지금 세대 meta → `since=sync_cursor`로 끝까지 받기 →
   지금 세대 값 전부를 읽어(`HSCAN`) → 병합 → 새 세대를 build TTL로 쓰기 → Lua CAS 교체 순서다. 교체는 `require_base`로
   **병합의 기준으로 읽은 세대가 아직 current일 때만** 일어난다(어긋나면 아무것도 쓰지 않고 `state_swap_conflict`). 세대
   키는 여전히 불변이고, 읽는 쪽은 교체 전 옛 세대·교체 후 새 세대만 본다.
3. **병합 규칙(전량과 같은 값).** 증분에 온 (위치, provider) 묶음은 지금 세대의 같은 묶음을 **그대로 바꾼다**(weather가
   그 묶음 전체를 다시 낸다 — metric·시각 삭제도 그대로 반영된다). 오지 않은 묶음은 weather가 지금 낼 모양으로 만든다:
   `target_at <= now`를 떼고, 떼었으면 남은 값이 모두 null인 metric을 빼고(값 배열의 null = point 없음), 남는 시각이 없으면
   묶음을 빼고, 묶음이 없는 위치를 뺀다. 위치 안 묶음은 provider 순으로 둔다(전량도 같게 바꿨다 — 원천 순서에 기대지 않는다).
4. **증분을 버리고 같은 run에서 전량을 받는 경우**(`resync_reason`): cursor 없음·전량 사슬이 아님(`no_cursor`·`not_loaded`)·
   주기 도래(`periodic`, 기본 24시간 − 15분 여유)·운영자 요청(`full_resync` run config·`allow_shrink`)·증분 끔(`delta_disabled`)·
   기준 세대에 중복 행(`base_row_duplicates`)·첫 페이지 422(`cursor_rejected`)·`next_since` 없음·역행(`no_next_since`·
   `cursor_regressed`)·증분 묶음의 `published_at <= since`(`delta_not_after_since`)·증분 안 중복(`delta_duplicates`)·
   지금 세대보다 오래된 묶음(`published_at_regressed`)·기준 세대 값 개수가 meta와 다르거나 모델과 맞지 않음
   (`base_count_mismatch`·`base_unreadable`·`base_mismatch`). 증분이 503(페이지 재시도 소진)이면 원천 계약 8 때문에
   세대·cursor를 그대로 두고 run은 성공한다(`unchanged=delta_unavailable` — 전량이었어도 이미 병합한 것 이하를 받았다).
   410·401·404·그 밖의 계약 위반은 지금과 같은 실패 분류다. 예보 전량은 `If-None-Match`를 보내지 않는다(304는 cursor를
   다시 잡지 못한다).
5. **거부 기준(D4)은 전량에만.** 증분 교체는 거부 기준을 보지 않고 `recent_counts`에도 넣지 않는다 — 증분이 줄일 수 있는
   것은 시각 경과뿐이고, 기준 창은 원천 전량의 크기만 담아야 한다. 전량 재동기화는 지금처럼 80%(단기 65%) 기준을 받는다.
6. **주기 전량.** `KOR_TRAVEL_MAP_WEATHER_FORECAST_FULL_RESYNC_HOURS`(기본 24, 0이면 증분 끔 — 되돌리기). 결정 8·9가
   원천 계약 5·7의 차이를 run마다 잡으므로 주기 전량은 안전망이다. 남는 차이는 결정 8의 **검증할 수 없는 사슬**뿐이고(그
   동안은 최대 하루) — `omitted_expired`를 내는 weather에서는 생기지 않는다. ~~주기 전량이 실패하는 동안은 증분도 멈춘다
   (전량이 성공할 때까지 매 run 전량) — run 실패가 경보다.~~ **(2026-12-12 결정 11이 대체: 주기 전량이 거부되면 전량만
   미루고 증분은 잇는다.)**
7. **run 상한과 페이지.** (2026-11-11 운영: 단기 위치 약 1,450곳이 limit 2,000 페이지 하나에 들어 요청 하나가 artifact 전부를 읽다 read timeout 300초에 끊겼다 — 예보 page size를 따로 두고 기본 200, 초단기 상한 1,800초.) 단기 3,600초·외부 2,400초로 올린다 — 증분 run은 짧지만 첫 적재·주기·증분 거절 뒤 전량이 같은 run에
   들어야 한다. lock TTL(상한 + 660초)은 3시간 발화 간격 안이다.
8. **멤버십 장부와 weather `membership_digest`(2026-11-11).** weather W3 `meta.membership_digest`는 얼린 manifest 전체의
   `(location_id, provider, published_at)` digest다(시간 필터 전·`since` 무관, 중기는 위치마다 육상·기온 중 늦은 시각 —
   weather `export_forecasts.membership_digest`). Map은 세대마다 **멤버십 장부**(세대 키 `…:{gen}:members`, HASH
   `["location_id","provider"]` → `published_at`)를 둔다. 전량은 받은 묶음으로 장부를 만들고, 증분은 기준 장부에 증분 묶음의
   `published_at`을 덮어쓴다. **시각이 다 지나 값에서 빠진 묶음도 장부에는 남는다**(weather digest가 시간 필터 전이라서).
   weather가 미래 시각이 없어 항목에서 뺀 멤버는 페이지마다 `meta.omitted_expired`(`{location_id, provider, published_at}`)로
   온다 — 전량은 그 행을 **값 없는 멤버**로 장부에 더하고, 증분은 지금 세대의 같은 묶음을 값에서 빼고 장부에 새 시각을 남긴다
   (원천 계약 5(e)가 이것으로 전량과 정확히 같아진다). 교체 CAS가 `HLEN members = meta.member_count`를 함께 본다.
   - 증분 뒤 장부 digest가 weather digest와 같으면 `membership_verified=1`로 교체한다.
   - 다르면 같은 run에서 전량(`resync_reason=membership_mismatch`) — 만료·비활성화·provider 퇴역·미래 시각 없는 재공개
     (원천 계약 5 (a)~(e))와 놓친 추가(계약 7)가 여기서 잡힌다.
   - **예외 — 검증할 수 없는 사슬**(`omitted_expired`를 내지 않는 weather에서만). 그 weather에서는 전량도 미래 시각이 없는
     묶음을 받지 못하므로, manifest에 그런 행이 있으면 전량 장부의 digest부터 weather와 다르다. 그 전량은 `membership_verified=0`으로 둔다. 그 사슬의 증분은 digest가 달라도 전량으로
     되돌리지 않는다(되돌리면 매 run 전량이 되어 증분의 목적이 사라지고, 다음 전량도 같은 이유로 검증할 수 없다). 그 동안은
     결정 6의 하루 지연이 남는다. 증분 digest가 같아지면(그 행이 미래 시각과 함께 재공개되거나 manifest에서 빠지면) 다시
     `1`이 된다. 검증해 본 적 없는 사슬(`membership_verified` 없음)에서 다르면 전량이다.
   - weather가 digest를 주지 않으면(그 필드 전 weather) 이 검사 없이 결정 6만 쓴다(`membership_verified` 없음).
9. **clock epoch(2026-11-11).** weather `meta.clock_epoch`(`pg:` + 32 hex — DB 복원·PITR·재설치·PG 재시작에 바뀐다)를 세대
   meta에 둔다. 증분 응답의 epoch가 저장된 것과 다르거나 저장된 것이 없으면 같은 run에서 전량
   (`resync_reason=clock_epoch_changed`) — 벽시계 clock이라 복원 뒤 cursor가 422로 드러나지 않는 원천 계약 7을 닫는다. PG
   재시작에도 바뀌므로 그때 전량이 한 번 더 난다(보수적). 응답에 없으면 저장된 epoch를 잇는다. 운영자 수동 `full_resync`는
   이제 provider 설정 변경 같은 예외에만 필요하다.
   epoch는 그 snapshot을 **얼린 때**의 값이다 — 복원 직후 weather가 옛 snapshot으로 fallback하면 한동안 옛 epoch가 올 수
   있고, 다음 새 freeze에서 바뀌어 전량이 난다.
10. **리뷰 반영(2026-11-11).** (a) 전량 장부가 weather digest와 달라도 `omitted_expired`가 있거나 `stale` 페이지가 없으면
   "검증 불가"(0)로 두지 않고 모름(빈값)으로 두고 오류 로그를 남긴다 — 정의 어긋남이 검사를 조용히 끄지 않게. (b) 두 필드는
   형식을 모르면 없는 것으로 본다(적재를 막지 않는다). (c) 큰 제거는 이제 그 run의 전량에서 거부 기준(D4)에 걸릴 수 있다 —
   전에는 하루 주기 전량에서 걸렸다. 진짜 축소면 운영자 `allow_shrink`. (d) 이 개정 이전 코드로 되돌리면 그 코드는
   `members` 키를 모른다 — 물러난 세대의 `…:{gen}:members`가 데이터셋마다 하나씩 만료 없이 남으므로, meta 없는
   `ktm:state:v1:weather.forecast_*:*:members` 키를 `UNLINK`한다.

11. **거부된 주기 전량과 만료된 서비스 세대(2026-12-12 개정).** 사고(2026-12-09 → 12-12): 24시간 주기 전량이 거부 기준
   (초단기 80%·단기 65% × 최근 6번 최대)에 걸리자 `full_synced_at`이 전진하지 않아 **매 tick이 다시 전량 → 거부**였고 증분도
   멈췄다. 그동안 옛 세대를 약 59시간 서비스했다 — 예보 시각이 다 지나 유효한 위치가 없는데도. weather export는 24시간
   넘게 묵은 위치를 빼므로 weather가 느린 동안 전량은 정상적으로 줄어든다. 보호 의도(깨진 상류의 작은 집합을 받지 않는다)는
   지키고 다음을 바꾼다.
   - (a) **지금 서비스하는 것보다 나빠지지 않는 전량은 거부하지 않는다**(`valkey_state.effective_shrink_floor`,
     `swap(served_valid_count=)`). 예보 전량은 교체 전에 지금 서비스 세대 값을 읽어 **유효 위치 수**(미래 `target_at`이 하나라도
     남은 위치 — `trim_forecast_group`과 같은 기준)를 센다. 0건이 아닌 새 전량의 하한 = `max(절대 하한, min(ceil(최근 최대 ×
     비율), 유효 위치 수))`다.
     - 서비스 세대의 유효 위치가 비율 기준 이상이면 기준은 그대로다 — 깨진 상류의 작은 집합은 여전히 거부한다. 세대가
       `max_age`를 넘겼어도(적재가 끊겼어도) 남은 위치가 기준을 지킨다 — 단기·외부 위치는 3~5일 유효하다. 나이는 경보에만
       쓴다.
     - 비율 기준 아래로 받아들인 전량은 지금 서비스 중인 유효 위치 이상이므로, 전량을 나눠 받아 106 → 27 → 7 → 0처럼
       줄일 수 없다(줄어드는 것은 시각 경과뿐이다). 증분이 지난 시각을 떼어 줄어든 세대(예: 유효 600곳)보다 큰 전량(800곳)은
       옛 기준(880곳) 아래여도 받는다.
     - 다 만료된 세대(유효 0곳)면 절대 하한만 남는다. 0건 거부·절대 하한은 유효 수와 상관없고, 0건 허용
       (`allow_empty_below_baseline`)은 언제나 줄이지 않은 최근 최대로 판정한다. 외부 예보에도 절대 하한 200곳을 두었다(운영
       n150 314~388곳의 약 2/3 — 전에는 하한이 없어 빈 전량을 받을 수 있었다).
     - 읽은 값이 모델과 맞지 않거나 값 수가 meta `count`와 다르면(그 사이 교체돼 grace가 지난 세대) 유효 수를 모르는 것으로
       보고 기준을 낮추지 않는다. op metadata `baseline`(최근 최대)·`effective_floor`(실제 하한), 거부면
       `served_valid_count_at_refusal`.
   - (b) **거부된 전량은 증분을 멈추지 않는다.** 예보 전량이 거부되면 TTL 키 `…:{ds}:full_refused`(값 = 거부 시각, TTL 6시간,
     세대와 무관 — 고아 세대 정리가 건드리지 않는다)를 쓴다. `forecast_sync_plan`은 **주기** 전량 차례라도 거부 뒤 1시간
     (`FULL_REFUSED_RETRY`, 같은 tick이 몇 초 일러도 되게 15분 여유를 뺀다)이 지나지 않았거나 **거부 뒤 증분 교체가 아직 없으면**
     (`loaded_at` ≤ 거부 시각, 6시간 `FULL_REFUSED_MAX_DEFER` 안) `full_backoff`로 지금 cursor의 증분을 고른다. 그래서 전량
     재시도 사이에는 언제나 증분이 하나 이상 끼고(발화 간격이 1시간보다 긴 단기·외부 3시간·중기 12시간도 매 tick 전량으로
     돌아가지 않는다), 재시도는 1시간보다 잦지 않다 — 초단기(매시)는 약 1시간, 단기·외부는 두 tick에 한 번. 증분이 계속 503이라
     교체가 없어도 6시간 뒤에는 전량을 해 본다. 주기 말고 다른 이유(cursor 없음·운영자 요청·증분 불신)의 전량은 미루지 않는다
     — `full_backoff` 증분을 믿을 수 없어(`_FullResyncNeeded`: 422·epoch·digest 불일치 등) 같은 run에서 받는 전량도
     그렇다(믿을 수 없는 증분을 올리지 않는 것이 먼저다). 그 전량이 다시 거부되면 표지만 새로 쓰고, 그 원인이 이어지는 동안은
     tick마다 전량을 받는다(개정 전과 같다 — "1시간보다 잦지 않다"는 주기 전량에만 해당한다).
     미래의 거부 시각(시계 이상)은 무시한다. 증분은 `full_synced_at`을 잇기만 하므로 재시도 차례는 전량이 성공할 때까지 온다.
     증분은 지난 시각을 떼므로 weather가 회차를 내지 않으면 세대가 비어 간다(결과 절 "잃는 것" 그대로) — 만료된 값을
     서비스하지는 않는다.
   - (c) **만료·바닥 경보.** 세대를 그대로 두고 끝나는 결과(거부·상류 미준비·증분 503·export 자리 없음)와 교체한 결과 모두
     metadata에 `served_count`·`served_valid_count`·`served_valid_ratio`·`served_recent_max`·`served_forecast_expired`·
     `served_forecast_coverage_low`를 싣는다(전량 교체 결과는 물러난 세대의 `replaced_served_valid_count`·
     `replaced_served_expired`도). **만료된 세대를 서비스 중**(`served_forecast_expired`)이거나 유효 위치가 **절대 하한 아래**면
     `stale_alert`를 켜 `raise_if_stale`이 재시도 없는 run 실패(빨강, `served_alert_reason`=`served_forecast_expired`·
     `served_forecast_below_min`)로 드러내고 오류 로그를 남긴다 — 증분이 계속 교체해 원천 나이가 경고 임계 안이어도 놓치지
     않게. 거부 기준(최근 최대 × 비율) 아래지만 하한 위면 metadata·오류 로그만 남긴다 — 평소 회차 크기의 출렁임(2026-12-12
     n150 단기 `recent_counts` 924~1,353곳)으로 run을 빨갛게 하지 않는다. 운영자 `allow_shrink` run이 교체한 세대는 하한 아래여도
     metadata·로그만 남긴다(운영자가 받아들이라고 한 축소다). 세대 나이(`max_age` 초과)는 거부 기준에 쓰지 않고 이 경보에만 쓴다.
   - 비용: 예보 전량(하루 한 번 + 거부 뒤 재시도마다)과 세대를 그대로 두는 run마다 지금 세대 값을 한 번 더 읽는다(증분 run이
     이미 하는 `HSCAN`과 같은 양 — 단기 약 15 MB). 증분 성공 run은 추가로 `recent_counts`만 읽는다.
   - **창이 잊는 것(후속 2026-12-12).** 축소 전량은 거부 기준 창(`recent_counts`, 전량 6번)에 들어간다. 큰 전량이 창에서 다
     밀려나면 축소된 크기가 새 최대가 되고 그 뒤로 원래 크기를 지키는 것은 절대 하한뿐이다. 그동안은 예보 run metadata
     `recent_fulls_below_ratio`(창에서 그 창 최대 × 비율 미만인 전량 수)와 매 run 경고 로그가 남는다(run은 초록). 운영 판단과
     provider 퇴역 시 `allow_shrink` + 하한 코드 변경 절차는 `runbooks/weather-forecast-guard.md`(적재 종료로 2026-12-22에 지움).
     `coverage_low`의 비율 기준은 거부 판정과 같은 `ceil`이다.
   - 되돌리기: 이 개정 이전 코드는 `full_refused` 키를 모른다 — TTL 6시간이라 저절로 사라진다.

## 정확성 검사(drift 방지)

- **등가 시험.** `tests/unit/test_weather_forecast_delta.py`가 weather `since`·시간 필터 규약의 모형 위에서 "직전 전량 +
  증분 병합 = 지금 전량"을 **저장 바이트**로 본다: 재공개(metric·시각 삭제 포함)·새 provider·scope에 위치 추가·시각
  경과(`target == now` 경계, 모든 시각이 지난 묶음·위치)·증분 사슬 5단·무작위 40 seed. 같은 파일이 tombstone 없는 제거와
  계약 5(e)는 증분이 고치지 못함을 고정한다. `tests/integration/test_valkey_weather_state.py`가 실제 Valkey에서 증분 세대와 같은 시점
  전량 세대의 값이 같고, 기준 세대가 바뀌면 교체가 거절되고, 증분이 거부 기준 창을 건드리지 않음을 본다.
- **run마다.** 기준 세대 값 수 = meta `count`, 장부 수 = meta `member_count`, 값이 모델과 맞음, 증분 묶음
  `published_at > since`, 지금 묶음보다 새롭거나 같음, (위치, provider) 중복 없음, 모든 페이지 `next_since`·
  `membership_digest`·`clock_epoch` 같음, `next_since >= since`, epoch 같음, 장부 digest = weather digest(결정 8 예외 제외) —
  하나라도 어긋나면 전량.
- **멤버십 등가 시험.** 같은 단위 시험이 무작위 사슬마다 병합 장부 digest = weather 모형의 manifest digest임을, 제거와
  계약 5(e)는 digest가 드러냄을, 미래 시각 없는 행이 있는 전량은 검증할 수 없음을 고정한다.
- **주기 전량**이 검증할 수 없는 사슬의 차이를 하루 안에 지운다.

## 결과

- 정상 run은 바뀐 scope의 artifact만 weather가 읽는다(단기 3시간 주기면 대개 그 회차 격자). 하루 한 번은 지금처럼 전량이다.
- Valkey 쓰기량은 같다(증분도 세대 전체를 새로 쓴다 — 단기 약 15 MB). 증분 run은 지금 세대를 한 번 더 읽는다.
- 잃는 것: 검증할 수 없는 사슬(결정 8 예외)에서만 결정 6의 최대 하루 지연. 증분 교체는 거부 기준이 없어, weather가 예보 지평선보다 오래 공개를 멈추면 시각
  경과로 세대가 비어 간다(전량이었어도 weather가 미래 시각 없는 위치를 빼거나 503을 낸다 — 같은 결과). 거부 기준 창
  (`recent_counts` 6개)은 이제 전량만 담아 약 6일 치 최대값이다. 세대 meta `source_status`는 증분 페이지의 값이라, 전량이었으면 "미래 시각 없는
  위치를 뺐다"로 `stale`이 됐을 run이 `ok`일 수 있다(값은 같다 — Map이 그 묶음을 스스로 뺀다).

## weather와의 계약 진행

- 2026-11-11 weather 답(branch `claude/forecast-membership-digest-20261111` @`907b7c26`): `membership_digest`·`clock_epoch`
  추가(선택·가산 필드). 확인 질문 답 — (a) `weather_values` CHECK(`value_number IS NOT NULL OR value_text IS NOT NULL`)라 metric
  배열의 null은 언제나 "point 없음"이다(결정 3의 null metric 빼기가 안전, `value_text=""`는 null이 아니다). (b) 한 style에서
  (위치, provider)는 많아야 하나다(inventory 키·중기 쌍 병합·외부 cohort 중복 거부).
- 2026-11-11 weather head `e84485f0`: 페이지마다 `meta.omitted_expired` — 결정 8의 예외를 없앤다. 같은 (위치, provider)가 두
  번이면 weather가 503을 낸다(Map은 그래도 증분 안 중복을 거절한다). 예보가 아닌 export는 세 필드가 null이다.

## 기각한 대안

- **Valkey 안에서 `COPY` 후 바뀐 필드만 `HSET`.** 쓰기는 줄지만 세대 개수 검사(CAS의 `HLEN = meta.count`)를 쓰기 전에 알 수
  없고, 시각 경과로 빼야 하는 묶음을 고르려면 어차피 값을 읽어야 한다. 단기 세대 15 MB는 읽고 다시 써도 run 시간에 비해 작다.
- **증분을 읽을 때 합치기(세대 여러 개를 겹쳐 읽기).** 읽는 쪽이 사슬을 따라가야 하고 교체 원자성(D3)이 깨진다.
- **증분 run에도 거부 기준.** 증분은 원천 집합 크기를 말하지 않는다 — 시각 경과로 준 개수를 "원천이 줄었다"로 오판한다.
