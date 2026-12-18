## 2026-12-18 — guardian flock 시험 flaky 수정

- `test_orchestrator_guardian_lock_is_not_inherited_by_external_child`가 main CI(3.12·3.13)와 #1685에서 간헐 실패했다.
  SIGKILL 뒤 lock을 쥔 coproc은 stdin EOF로 비동기 종료하는데 재획득을 `--nonblock`으로 바로 시도했다. `--wait 5`로
  바꿨다 — 상속 회귀면 외부 자식이 30초 쥐므로 그대로 잡힌다.
