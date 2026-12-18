## 2026-12-18 — admin mocked e2e 92건 실패 정리 + 상단 바 QueryClient 회귀 수정

- main(`4cbb2f012`)에서 mocked checkpoint를 실측했다: 327개 중 **92개 실패** + deny proxy 접근. CI에는 mocked e2e 실행 job이
  없고(`e2e:list` 로드 검사만) manifest는 2026-11-11 인벤토리(286개)에 멈춰 있어, 그 뒤 화면 변경이 spec에 쌓였다. 실패 manifest의
  `groups`는 비어 있어 92건 중 어느 것도 알려진 실패로 등록돼 있지 않았다.
- 원인(대부분 spec 묵음): ① 운영 화면(파이프라인·로그)과 홈 운영 메뉴는 #1668 이후 `MapControlSession`이 capabilities를 확인한 뒤에만
  열리는데 `ws-isolation` 기본값이 capabilities를 영원히 대기시킴(ops-pipeline 64·pr617 3·home 2·cache-target-streams 2) — spec이
  `fullMenuAccess`를 준다. ② AI 장소 조사 mock이 `/v1/admin/me`(#1684)에 capabilities 모양 200을 돌려 셸이 깨짐(5). ③ 즉시 실행 사유
  5자 필수(8612c715f) 미반영(6). ④ 정렬 asc/desc variant outline 고정(5811aa203) 미반영(1). ⑤ 스케줄 h1에 "스케줄" 포함(#1680/#1684)
  → exact. ⑥ SSR 제목 시험의 `page.request`가 checkpoint deny proxy를 타 502(4) → navigation 응답 본문으로.
- **제품 회귀 1건**: 공용 `AdminPageTitle`이 상단 바 actions를 레이아웃 셸로 올려 그려 페이지 provider 밖에서 렌더된다. #1668이 운영
  화면을 세션 전용 QueryClient(`MapOpsSession`)로 감싼 뒤, 파이프라인 '갱신 요청 생성' dialog는 루트 캐시를, 본문은 세션 캐시를 따로 봐
  run-now·취소·스케줄의 dataset 무효화와 요청 생성 뒤 타임라인 무효화가 서로 닿지 않았다(run-now e2e가 드러냄, #1668 이전 빌드에서는
  통과). `AdminShell`이 페이지의 QueryClient를 actions에 다시 건다(vitest 추가).
- 전체 suite 부하에서 rail 링크 클릭이 hydration·capabilities 재배치와 겹쳐 사라지던 홈·AI 조사 시험은 권한 링크가 보인 뒤 누른다.
- 결과: checkpoint(전용 컨테이너·deny proxy) 327/327 통과, deny proxy 접근 0. manifest 인벤토리를 327·`819f2429…`로 재고정했다.
