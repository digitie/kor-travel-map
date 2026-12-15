# 영업시간

## 저장과 재정의

장소는 `feature.feature_places.business_hours`, 행사는 `feature.feature_events.opening_hours`에
JSONB로 저장한다. SQL NULL은 정보 부재다. 제공처가 갱신돼도 활성 관리자 재정의가 있는
필드는 재정의한 값이 우선한다. 현재 상태는 저장하지 않는다.

Map의 `StoredHours`는 Common의 기존 `FeatureOpeningHours`와 확장형 `OpeningHours`를 받는다.
기존 `timezone`, `open_now`, `periods`, `special_days`, `weekday_text` 형식에는 확장 필드를
덧붙이지 않는다. `open_now`는 수집 당시의 값이다. 읽을 때 과거 자료에 모순이 있으면 원문을
유지하고 상태를 미상으로 둔다.

## 영업일과 현재 상태

`kortravelcommon.opening_hours`의 `weekly_rows`는 기본 주간표를 만든다. `today_summary`는
장소 시간대에서 날짜별 예외 일정을 적용한다. 대체 일정은 전날부터 이어진 구간도 자정에서 끊는다.
시작 시각은 포함하고 종료 시각은 제외한다.

금요일 20시부터 토요일 02시까지 열고 토요일에 새로 여는 구간이 없으면 토요일 표시는 휴무다.
토요일 01시에는 실제 영업 중이고 02시부터는 닫혀 있다. 익일 종료가 06시 **미만**인 경우에만
전날 영업으로 표시한다. 정확히 06시에 끝나면 토요일 표에도 이어지는 시간을 표시한다.

공개 단건 상세는 실효 영업시간이 있을 때만 `data.detail.opening_status`에
`evaluate_hours` 결과(`open`, `closed`, `unknown`)를 추가한다. 상태를 ETag에 반영하고 재사용 전에
재검증한다. 관리자 편집용 자료에는 이 계산 필드를 넣지 않는다.

## 제공처별 정보

공영주차장과 박물관은 `from_day_groups`로 평일·토요일·공휴일 등 제공된 구분과 부분 자료를
보존한다. 한쪽 시각만 있거나 원문만 있는 경우 임의로 시간을 채우지 않는다. 공휴일은 일요일과
다르다. 날짜 분류가 필요한 일정은 조회일과 필요시 전날의 분류가 있어야 판정할 수 있다.
공개 조회는 별도 공휴일 달력을 제공하지 않으므로 근거가 부족하면 `unknown`이다.
기존 행을 일괄 변환하지 않고 신규·변경 자료부터 반영한다.
