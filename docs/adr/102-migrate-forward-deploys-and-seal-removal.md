# ADR-102 — 배포는 마이그레이션 전진이다: DB를 보존하고, 배포 봉인과 attestation 체인을 걷어낸다

- 상태: accepted
- 날짜: 2026-09-26
- 결정자: 소유자, AI agent
- 관계: ADR-090, kor-travel-docker-manager ADR-51
- 설계 문서: [마이그레이션 전진 배포 — 설계 문서](../architecture/migrate-forward-deploys.md) — 세부 스펙·구현 기록의 정본.
  이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다.

## 맥락

migration graph를 baseline 하나로 접은 앞선 결정([종전 ADR-101](../architecture/single-baseline-and-deploy-seal-removal.md))은
"운영 중이 아니고 데이터 보존도 요구하지 않는다"에서 출발했고, 그 전제 아래서 배포마다 DB를 지우고 다시 만드는 것은 비용이
없어 보였다. 실제로는 비용이 있다. 리셋 뒤 적재는 전부 다시 받아야 하는데 data.go.kr의 일일 한도가 오퍼레이션마다 걸리고,
큐레이션·수동 Feature처럼 provider에서 다시 받을 수 없는 행은 리셋이 그대로 없앤다. 소유자는 리셋을 기본값이 아니라 명시적
선택으로 두기로 했다.

리셋은 배포 상태기계의 근원이기도 했다. Manager의 재구축 journal(여러 phase·receipt·intent와 재개 규칙)과 Map 쪽 storage
permit·outbox는 대부분 "DB를 지우는 도중에 죽으면 어디서 재개하는가", "이 DB가 이번 회차에 만든 그 DB인가"에 답하려고
있었다. DB를 지우지 않으면 그 질문이 사라지고 "head까지 올렸는가"만 남는다.

attestation은 두 번째 증명이었다. Manager가 이미 모든 컨테이너의 이미지를 핀된 세대와 대조하고 이미지 라벨로 소스 리비전을
확인하는데, Map 러너가 같은 사실을 root 소유 스냅샷과 서명 파일로 다시 증명했다. 그것은 root가 root를 속이는 경우를 막는
장치였고 이 호스트의 위협 모델(단일 소유자, root는 신뢰 경계 밖) 밖이다. 대가는 컸다 — Manager의 내부 파일 모양이 바뀔
때마다 Map 러너와 호스트 스크립트가 함께 깨졌다.

## 결정

- **운영 DB는 배포를 넘어 보존된다.** 배포는 애플리케이션 DB에 migration 전진과 권한 재조정을, Dagster metadata DB에 storage
  one-shot을 매번 실행한다. 둘 다 이미 head면 무연산이다. DB를 지우는 길은 Manager의 명시적 재구축 명령 하나뿐이다.
- **migration은 forward-only다.** downgrade는 없다. baseline 위에 쌓고, 실데이터 위에서 도는 것을 전제로 쓴다(잠금 시간,
  backfill). 다시 접는 것(재스쿼시)은 이미 head에 있는 운영 DB가 새 root로 stamp될 수 있을 때만 한다.
- **배포와 런타임은 permit·영수증·attestation으로 자기를 증명하지 않고, 관측으로 확인한다.** Dagster storage one-shot은 멱등
  관측만 남기고, 런타임은 기동 때 자기 신원을 증명하지 않으며, 운영 검증 러너의 attestation 체인을 걷어낸다([종전 ADR-094](../archive/adr-094-c7-pinned-runtime-generation-attestation.md) 대체) —
  러너는 핀된 revision의 평범한 체크아웃에서 돌고 그 기능 단언이 게이트다. 남는 확인은 Manager의 이미지 대조와 one-shot 뒤의
  DB 관측, 런타임의 head 확인이다. 런타임 head 확인은 API뿐 아니라 Dagster 런타임에도 기본으로 켠다.

## 검토한 대안과 트레이드오프

- **배포마다 DB를 지우고 다시 만든다(종전)** — 적재를 전부 다시 받아야 하고 다시 받을 수 없는 행을 잃는다. 재구축 도중의
  재개와 "이번 회차의 DB"를 증명하는 상태기계도 여기서 나온다. 버렸다 — 리셋은 명시적 선택으로만 남긴다.
- **permit·영수증·attestation을 유지** — Manager가 이미 하는 대조를 다시 증명하는 것이고, 막는 위협은 이 호스트의 위협 모델
  밖이다. Manager 내부 파일 모양에 Map 러너가 묶이는 대가가 컸다. 버렸다.
- 감수한 것(소유자가 목록 전체를 보고 승인했다) — 배포가 "빈 DB에서 전체 파이프라인이 동작한다"를 더는 증명하지 않는다.
  손으로 고친 SQL·여분 객체 같은 out-of-band drift가 배포를 넘어 살아남는다. 서비스 login의 비밀번호 회전과 role graph 변경이
  배포로 반영되지 않는다(role bootstrap이 빈 DB 전용이라 멱등 reconcile 단계를 후속으로 더한다). Dagster storage를 이번 회차
  DB·이미지에 결박하던 증명과, 러너 파일이 root 스냅샷과 같다는 증명이 사라진다. 이미지는 임의 argv·PATH·자격 env를 거부하지
  않는다.

## 결과

- 좋아지는 것: 배포가 적재한 데이터와 다시 받을 수 없는 행을 지우지 않는다. Manager의 pinset별 journal·phase·receipt·permit이
  전역 배포 상태 하나로 바뀌고, 재개 없이 처음부터 다시 돈다 — 모든 단계가 멱등이라 가능하다. Map 러너는 Manager의
  manifest·journal을 다시 파싱하지 않는다.
- 감수하는 것: 실패한 배포가 실데이터를 새 head로 올린 채 멈출 수 있다. 옛 이미지는 head 확인으로 기동을 거부하므로 복구는
  fix-forward다.
- 되돌리려면: 결정 자체를 되돌리는 경로는 원문에 기록이 없다. 이 결정 아래에서 배포는 더 낮은 head로 되돌릴 수 없고, 탈출구는
  roll-forward나 명시적 재구축이다. 같은 head로 돌아가도 새 코드가 쓴 데이터 모양을 옛 코드가 만날 수 있고, 이는 탐지되지
  않는다.
