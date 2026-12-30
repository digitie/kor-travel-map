## 2026-12-30 — Pinvi 공개 장소 정보 수신과 관리 화면 단위 표시

- Pinvi가 보낸 공개 장소 정보를 공용 모델로 검사한다. 예약 링크와 항목별 출처가 맞는지, 영업시간에 부분 정보 여부가 있는지 검사하고 개인 메모와 사진 참조는 받지 않는다. 판 번호와 본문 크기 제한은 Map에서 확인한다.
- 장소 조사 영업시간과 검색 분류 접두어, 지도 마커 표시 여부를 공용 함수로 판정한다. 관리 화면은 공용 표와 입력 칸을 쓰고 파일 크기를 `KiB`·`MiB` 등으로 표시한다. CI 변경 경로 판정도 공용 도구로 옮겼다.
- [Common #371](https://github.com/digitie/kor-travel-common/pull/371)과 [#372](https://github.com/digitie/kor-travel-common/pull/372)를 통합한 Python 1.19.0과 UI·tokens 1.18.0을 채택했다. 제작 커밋은 `87faca4454f0f3561c6d56c869acbaf27477e60c`이고 중앙 정책과 카탈로그는 [Common #376](https://github.com/digitie/kor-travel-common/pull/376)의 `27b878aba72911037e67d093e4f17a7f1b2ff7be`에 고정했다.
- WSL Ubuntu 26.04에서 `python3 -B ../common/tools/fragments.py --root . check`로 문서 조각을 검사했다(종료 코드 0).
- Ubuntu 26.04 WSL2 ext4에서 프론트엔드 단위 시험 658건과 의존성·타입·lint 검사를 통과했다. 관리 화면 Chromium 60건, PostGIS 통합 13건, 별도 지도 단위 시험 21건을 확인했다. Python 변경 범위 251건이 통과했다. Next.js는 로컬 Geist Mono와 webpack으로 빌드했다.
