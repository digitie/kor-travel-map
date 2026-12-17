## 2026-12-17 — 공용화: 쓰지 않던 `@kor-travel/toast` 산출물 제거

- 무엇: 관리 UI가 `@kor-travel/toast`(Radix Toast 재노출)를 의존성·vendor tgz·산출물 원장(`common-artifacts.json`)에 두고도
  import한 곳이 0이었다. 알림은 이미 공용 `@kor-travel/ui/notifications`의 `notificationProps`로 만든 sonner `Toaster`
  (`src/components/ui/sonner.tsx`) 한 경로이고 `toast()` 호출은 `copy-button`의 `createCopyButton(toast)` 하나다. 이 산출물은
  공용 정책에서 선택형(ADR-019 §8)이라 선언하지 않으면 검사도 건너뛴다. 의존성·lock 항목·tgz·원장 항목을 지웠다.
- 그대로 둔 것(공용에 없는 능력 — 후속 공용 단계 후보): `components/ui/button.tsx`의 `focusableWhenDisabled`(aria-disabled +
  tooltip·`aria-describedby`), 라벨만 흐리게 해 포커스 링 대비 유지, 모바일 icon 44px 터치 타깃, 비활성에서도 사유 hover;
  `badge-variants.ts`의 `info` tone·불투명 `*-tint` 토큰(공용 `tone`의 error는 alpha `bg-destructive/10` — Map design.md M4 위반)·
  `h-6 rounded-control text-2xs` 칩 규격.
