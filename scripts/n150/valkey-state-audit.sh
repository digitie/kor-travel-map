#!/usr/bin/env bash
# Map Valkey 상태 저장소 읽기 전용 감사(ADR-114 D2·D3, T-STATE-VALKEY-GEN-LEAK).
#
#   sudo -n bash scripts/n150/valkey-state-audit.sh
#
# 출력: 메모리(used/max·비율·정책)와 데이터셋별 세대 키 수·고아 수(만료 없는 비-current 세대 키).
# 종료 코드: 0 정상, 1 주의(고아 > 0 또는 메모리 비율 ≥ 주의선), 2 측정 실패.
#
# 읽기만 한다 — INFO와 EVAL_RO(`valkey-state-audit.lua`, SCAN·GET·TTL)뿐이다. KEYS·쓰기 없음.
# Valkey 컨테이너는 Manager compose project에서 유도한다(이름을 적지 않는다 — README "DB에 닿는 법").
# 비밀번호는 컨테이너 env(`VALKEYCLI_AUTH`)를 valkey-cli가 스스로 읽는다 — 호스트 argv를 건너지 않는다.
# root `.env`를 compose가 읽으므로 root로 돈다. `valkey-cli -e`: 오류 응답(NOAUTH·스크립트 오류)을 0이 아닌 종료 코드로.
# 같은 판정을 Manager plane watchdog `map_valkey_state`(kor-travel-docker-manager #679)가 상시로 한다.
set -euo pipefail

COMPOSE_DIR="${COMPOSE_DIR:-/opt/kor-travel-docker-manager}"
VALKEY_SERVICE="${MAP_VALKEY_SERVICE:-kor-travel-map-valkey}"
VALKEY_PORT="${MAP_VALKEY_PORT:-12704}"
WARN_RATIO="${VALKEY_MEMORY_WARN_RATIO:-0.5}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

VK=$(docker compose --project-directory "$COMPOSE_DIR" ps --no-trunc -q "$VALKEY_SERVICE" 2>/dev/null)
if [ "$(printf '%s\n' "$VK" | grep -c .)" -ne 1 ]; then
  echo "측정 실패: $VALKEY_SERVICE 컨테이너를 정확히 하나 찾지 못했다" >&2
  exit 2
fi

if ! memory=$(docker exec -i "$VK" \
  sh -c 'valkey-cli -e -h 127.0.0.1 -p "$1" --no-auth-warning INFO memory' _ "$VALKEY_PORT" \
  | tr -d '\r'); then
  echo "측정 실패: INFO memory" >&2
  exit 2
fi
if ! audit=$(docker exec -i "$VK" \
  sh -c 'valkey-cli -e -h 127.0.0.1 -p "$1" --no-auth-warning EVAL_RO "$(cat)" 0' _ "$VALKEY_PORT" \
  < "$HERE/valkey-state-audit.lua" | tr -d '\r'); then
  echo "측정 실패: EVAL_RO 감사" >&2
  exit 2
fi
case "$audit" in
  *ERR*|*error*) echo "측정 실패: $audit" >&2; exit 2 ;;
esac

field() { printf '%s\n' "$memory" | sed -n "s/^$1://p" | head -1; }
used=$(field used_memory)
max=$(field maxmemory)
policy=$(field maxmemory_policy)
if [ -z "$used" ] || [ -z "$max" ]; then
  echo "측정 실패: INFO memory에 used_memory·maxmemory가 없다" >&2
  exit 2
fi

status=0
if [ "$max" -gt 0 ]; then
  ratio=$(awk -v u="$used" -v m="$max" 'BEGIN { printf "%.3f", u / m }')
  over=$(awk -v r="$ratio" -v w="$WARN_RATIO" 'BEGIN { print (r >= w) ? 1 : 0 }')
else
  ratio="maxmemory 없음"
  over=0
fi
printf 'memory used=%s max=%s ratio=%s policy=%s\n' "$used" "$max" "$ratio" "$policy"
if [ "$over" -eq 1 ]; then
  echo "주의: 메모리 비율 $ratio ≥ $WARN_RATIO"
  status=1
fi

# EVAL_RO 응답은 한 줄에 하나씩 prefix·키 수·고아 수가 반복된다.
orphans_total=0
while IFS= read -r prefix && IFS= read -r keys && IFS= read -r orphans; do
  printf 'dataset %s keys=%s orphans=%s\n' "$prefix" "$keys" "$orphans"
  orphans_total=$((orphans_total + orphans))
done <<< "$audit"
if [ "$orphans_total" -gt 0 ]; then
  echo "주의: 만료 없는 고아 세대 키 $orphans_total개 — 그 데이터셋의 다음 적재 run이 grace TTL로 거둔다(설계 문서 D3 6)." \
    "적재가 멈춘·퇴역한 데이터셋이면 D3 7의 일회 정리가 필요하다."
  status=1
fi
exit "$status"
