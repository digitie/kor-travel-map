## 2026-12-23 — 공영주차장을 저장된 장소와 대조해 싣는다

- **FIXED (ETL)** 관리번호가 같은 다른 기관의 주차장이 서로 덮이던 문제를 고쳤다. 약 540곳이 새로 생기고, 번호를 다시 매긴 기관의 장소도 `feature_id`를 유지한다. migration은 없다.
- **ADDED (ETL)** 대조 결과를 run metadata에 남긴다. 새 장소나 짝을 잃은 장소가 5%를 넘으면 적재 전에 멈춘다. 반영 순서와 되돌리는 방법은 `docs/runbooks/parking-identity.md`에 있다.
