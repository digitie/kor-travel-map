# tasks-acceptance 아카이브 — `T-VN-39-ECHO` (완료)

> `T-VN-39-ECHO`의 해제 조건 원문이다. 절은 닫혔고, live 문서
> [`../tasks-acceptance.md`](../tasks-acceptance.md)가 220 KiB(225,280 bytes)
> 상한에 닿아 `docs/tasks-rule.md` §8대로 분리했다(2026-11-29).
>
> **본문은 바이트 단위로 보존했다** — 옮기기만 했고 한 글자도 고치지 않았다
> (파일 끝 빈 줄만 하나로 정규화).
>
> **분리 전에 쟀다.** `scripts/archive_task_ledger_section.py`가 확인한 것:
> 이 절의 fence 마커 2개(짝), 시작·끝 경계 모두
> fence 밖, 그리고 옮긴 뒤 두 파일의 `parse_checkboxes` 결과 합이 옮기기 전과
> **다중집합으로 같음**. 2026-09-13에 제목 기준으로 원장을 통째로 쪼개려다
> 되돌린 적이 있는데, 그때 깨진 것이 바로 이 성질이다.
>
> 과거 검색은 `rg <패턴> docs/archive/`.

## T-VN-39-ECHO

```markdown
- [x] T-VN-39-ECHO — **API 패키지 conftest의 echo-resolve를 재키 뒤 세계로**
```

**무엇이 참이면 닫히는가.**

1. [x] `packages/kor-travel-map-api/tests/conftest.py`의 autouse resolver가 참조를
   **정본 uuid**로 풀어 준다(`feature_id=ref`가 아니라). — `canonical_ref()`가 그
   사상을 세운다: legacy 주소는 결정적 파생 uuid로, 이미 uuid인 참조는 그대로.
2. [x] 그 위에서 이 패키지 테스트가 전부 초록이다. — 2026-09-11 n150 전량
   **1223 passed / 0 failed**. 함께 움직인 자리는 27곳이었다(47은 추정치였다).
3. [ ] ~~`test_curations_router._install_post_rekey_resolver` 같은 자체 resolver
   설치가 불필요해지고 제거된다.~~ **2026-09-11 — 이 조문이 틀렸다. 삭제한다.**

**왜 3이 틀렸나 — echo가 할 수 없는 일을 요구한다.**

그 resolver를 쓰는 세 테스트는 필터 표면의 **3분기**를 잰다:

| 입력 | 기대 |
|---|---|
| 해석되는 참조 | 200 + 정본 uuid |
| 어떤 Feature도 가리키지 않는 참조 | **422**, repo는 호출조차 되지 않는다 |
| 형식은 맞으나 없는 uuid | 200, 그대로 통과 |

전역 echo는 **모든** 참조를 "해석 성공"으로 만든다. 그래서 2·3번 축은 echo 밑에서
구조적으로 관측될 수 없고, echo를 "미해석은 None"으로 바꾸면 임의의 참조를 쓰는
나머지 1200여 건이 전부 깨진다. 두 요구는 같은 fixture 안에서 양립하지 않는다.

지우면 잃는 것이 정확히 무엇인지도 분명하다 — 재키 적대 리뷰가 마지막에 찾아낸
결함(`22P02`가 `DataError`로 와서 `except ValueError`를 지나 500이 된다)의 **단위
커버리지가 그 세 테스트다.** 검사기를 없애 조문을 만족시키는 것은 이 작업이 고치려던
바로 그 함정이다.

그래서 규약을 반대로 고정한다: **echo는 해석의 *값*을 모사하고, 해석의 *실패*는 각
테스트가 자기 resolver로 모사한다.** conftest docstring이 그렇게 적고 있다.

**왜 재키 PR과 나눴나.** 섞으면 그 27곳의 변경이 재키 diff와 구분되지 않는다. 그리고
이 축의 실효 검증은 설계상 통합이 소유한다
(`tests/integration/test_feature_identity_boundary.py`).
