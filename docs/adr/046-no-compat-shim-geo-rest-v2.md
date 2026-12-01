# ADR-046: 정본 방향 전환은 호환 shim 없이 하고 주소는 kor-travel-geo REST v2로 통일

- 상태: accepted
- 날짜: 2026-06-02
- 결정자: 사용자
- 관계: ADR-045, ADR-075
- 설계 문서: [무-shim 정본 전환과 kor-travel-geo 주소 정본 — 설계 문서](../architecture/no-compat-shim-geo-address-canonical.md) —
  세부 스펙·구현 기록의 정본. 이 ADR의 결정 N·§N 번호와 절 제목은 그 문서에 그대로 있다. 기존 설계 문서:
  [address-geocoding.md](../architecture/address-geocoding.md)(주소 정본 정책).

## 맥락

ADR-045로 운영 모델이 Docker 독립 프로그램 + 독립 DB/Dagster + OpenAPI 경계로 바뀌었고, 좌표와 주소 모델도 이 저장소가
소유하게 됐다. 그런데 문서와 예시에는 옛 모델이 남아 있었다 — 옛 패키지 이름·namespace·환경변수, 소비자가 라이브러리를
직접 import하거나 같은 DB를 공유하는 흐름, provider가 준 주소 문자열과 자체 행정코드를 그대로 Feature에 저장하는 흐름,
주소 서비스의 옛 버전 API.

소유자는 호환성을 따지지 말고 올바른 방향으로 정리할 것, provider 주소도 kor-travel-geo를 거쳐 얻은 주소로 통일할 것,
결측과 주소·좌표 불일치는 admin UI에서 수동으로 처리할 수 있게 할 것을 정했다.

## 결정

- **정본 방향이 바뀌면 호환 shim을 만들지 않는다.** 옛 패키지 경로·namespace·환경변수를 위한 shim도, 소비자의 직접
  import나 공유 DB를 유지하려는 adapter도 두지 않는다. live PinVi 전환만 consumer-first cutover라는 예외를 따른다(ADR-075).
- **Feature의 주소와 행정코드 정본은 kor-travel-geo REST v2 결과다.** provider가 준 주소 문자열·시군구명·자체 행정코드는
  raw/provenance로만 남긴다. 좌표가 있으면 좌표 기준 역지오코딩 결과가 정본 주소이고, 좌표 없이 주소 문자열만 있으면
  지오코딩으로 좌표를 얻은 뒤 다시 역지오코딩해 정규화한다.

## 검토한 대안과 트레이드오프

- **호환 shim을 두고 옮기기** — shim은 이행 기간을 길게 만들고 에이전트가 옛 경로를 계속 복사해 쓰게 만든다. 택하지 않았다.
- **provider 주소·행정코드를 정본으로 두기** — 형식·정밀도·의미가 provider마다 달라 정본으로 삼기 어렵다. 주소·좌표·
  행정구역 정규화 전용 서비스인 kor-travel-geo 한 곳에 정본 책임을 모았다.
- 주소와 좌표가 함께 있을 때는 좌표를 우선한다 — 지도 feature의 실제 위치를 정하는 것은 좌표다. provider 주소는 정본이
  아니라 좌표 기준 결과와 견줄 검증 대상으로 쓴다.

## 결과

- 좋아지는 것: 문서와 코드의 경계가 단순해진다 — 새 구현자는 이름·환경·API 하나만 따른다. Feature 주소와 행정코드의
  품질이 provider별 편차에 덜 흔들린다. 주소·좌표 오류가 운영 큐로 드러나 admin UI에서 고칠 수 있다.
- 감수하는 것: 옛 환경변수·import·경로를 쓰는 로컬 스크립트는 깨진다(의도한 결과다). kor-travel-geo가 장애면 적재되는
  주소 품질이 떨어지고 검토할 issue가 는다. 좌표가 틀린 provider 행은 주소도 틀리게 정규화될 수 있어 admin 검토와 수동
  override 흐름이 꼭 필요하다.
- 되돌리려면: 기록 없음.
