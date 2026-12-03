# ADR-054: 배포명은 `kor-travel-map`, Python import root는 `kortravelmap`로 clean cut한다

- 상태: accepted
- 날짜: 2026-06-12
- 결정자: 사용자
- 관계: ADR-046, ADR-055
- 설계 문서: [패키지 identity clean cut — 설계 문서](../architecture/package-identity-clean-cut.md) — 세부 스펙·구현 기록의
  정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다. 기존 설계 문서:
  [package-identity-rename.md](../package-identity-rename.md)(식별자 대응표와 이행 기록).

## 맥락

public identity — 배포명, Python import 이름, CLI 이름, 환경변수 prefix — 가 "krtour" 축약어를 쓰고 있었다. 이 축약어는
검색성과 직관성이 낮았고, 소유자가 새 public 배포명과 import 관례를 확정했다.

## 결정

- **public 배포명은 `kor-travel-map`, Python import root는 `kortravelmap`이다.** 메인 라이브러리와 API·Dagster 배포·import
  경로, CLI, 환경변수 prefix, DB·객체 저장소 bucket 이름, Docker image·service 표시명을 함께 새 identity로 옮긴다. OpenAPI의
  versioned 계약, Postgres schema 이름, 고정 포트는 서비스 identity가 바뀌어도 그대로 둔다.
- **전환은 clean cut이다.** 옛 이름·import·환경변수를 위한 호환 shim을 만들지 않고(ADR-046과 같은 이유), 옛 이름과 새
  이름의 대응표만 migration guide로 준다.

## 검토한 대안과 트레이드오프

대안 비교 기록 없음. 기록된 근거는 하나다 — 종전 축약어는 검색성과 직관성이 낮다.

## 결과

- 좋아지는 것: 배포·import·CLI·환경변수·DB·bucket·image 이름이 검색되고 직관적인 새 identity 하나로 맞는다.
- 감수하는 것: 옛 이름을 위한 호환 경로가 없다. 코드·패키지 이동, runtime·deployment identity 전환, 외부 경계 문서 전파를
  단계로 나눠 수행하므로, 그 단계가 끝나기 전에는 코드와 문서의 식별자 표가 목표가 아니라 현재 상태를 말한다.
- 되돌리려면: 기록 없음.
