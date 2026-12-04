#!/usr/bin/env bash
# Map Valkey 상태 저장소 읽기 전용 감사(ADR-114 D2·D3, T-STATE-VALKEY-GEN-LEAK).
#
#   sudo -n bash scripts/n150/valkey-state-audit.sh
#
# 출력: 메모리(used/max·비율·정책)와 데이터셋별 세대 키 수·고아 수(만료 없는 비-current 세대 키).
# 종료 코드: 0 정상, 1 주의(고아 > 0, 데이터셋 0개, 또는 메모리 비율 ≥ 주의선), 2 측정 실패(응답 모양 불일치 포함).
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
# 오류 응답은 `-e`가 종료 코드로 거른다. 그래도 stdout에 오류 줄이 오면(구버전 valkey-cli) 줄 머리로만
# 판정한다 — 데이터셋 이름에 "error"가 들어가도 오탐하지 않게 부분 문자열로 찾지 않는다.
if printf '%s\n' "$audit" | grep -Eq '^(\(error\) |ERR |NOAUTH|WRONGPASS|BUSY|NOSCRIPT)'; then
  echo "측정 실패: $audit" >&2
  exit 2
fi

field() { printf '%s\n' "$memory" | sed -n "s/^$1://p" | head -1; }
used=$(field used_memory)
max=$(field maxmemory)
policy=$(field maxmemory_policy)
is_count() { [[ "$1" =~ ^[0-9]+$ ]]; }
if ! is_count "$used" || ! is_count "$max"; then
  echo "측정 실패: INFO memory의 used_memory·maxmemory가 없거나 정수가 아니다(used='$used' max='$max')" >&2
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

# EVAL_RO 응답은 한 줄에 하나씩 prefix·키 수·고아 수가 반복된다. 산술 전에 모양부터 본다 — 줄 수가
# 3의 배수가 아니거나 숫자 자리에 숫자가 아니면 측정 실패(2)다(잘린·섞인 출력을 0으로 읽지 않는다).
mapfile -t lines < <(printf '%s\n' "$audit" | sed '/^$/d; /^(empty array)$/d')
if [ $(( ${#lines[@]} % 3 )) -ne 0 ]; then
  echo "측정 실패: EVAL_RO 응답 줄 수 ${#lines[@]}가 3의 배수가 아니다" >&2
  exit 2
fi
datasets=$(( ${#lines[@]} / 3 ))
orphans_total=0
for ((i = 0; i < ${#lines[@]}; i += 3)); do
  prefix=${lines[i]}
  keys=${lines[i + 1]}
  orphans=${lines[i + 2]}
  if [[ ! "$prefix" =~ ^ktm:state:v[0-9]+:[^:]+$ ]] || ! is_count "$keys" || ! is_count "$orphans"; then
    echo "측정 실패: EVAL_RO 응답 모양이 아니다(prefix='$prefix' keys='$keys' orphans='$orphans')" >&2
    exit 2
  fi
  printf 'dataset %s keys=%s orphans=%s\n' "$prefix" "$keys" "$orphans"
  orphans_total=$((orphans_total + orphans))
done
if [ "$datasets" -eq 0 ]; then
  # 운영에는 상태 데이터셋이 늘 있다(2026-12-04 13개). 0이면 다른 인스턴스·DB를 봤거나 상태가 비었다.
  echo "주의: 상태 데이터셋(ktm:state:v*)이 하나도 없다 — 대상 Valkey·DB 번호·VALKEY_URL을 확인한다."
  status=1
fi
if [ "$orphans_total" -gt 0 ]; then
  echo "주의: 만료 없는 고아 세대 키 $orphans_total개 — 그 데이터셋의 다음 적재 run이 grace TTL로 거둔다(설계 문서 D3 6)." \
    "적재가 멈춘·퇴역한 데이터셋이면 D3 7의 일회 정리가 필요하다."
  status=1
fi
exit "$status"
