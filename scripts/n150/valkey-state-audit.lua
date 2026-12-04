-- Map Valkey 상태 저장소 읽기 전용 감사(ADR-114 D2·D3, T-STATE-VALKEY-GEN-LEAK). EVAL_RO 전용.
--
-- 데이터셋(`ktm:state:v{N}:{ds}`)마다 세대 키 수와 **고아** 수를 돌려준다. 고아 = `current`도
-- `previous`도 아닌 세대의 키인데 만료가 없는 것(TTL -1). 정상 경로에서는 생기지 않는다 — 쓰는 중인
-- 세대는 build TTL, 물러난 세대는 grace TTL을 갖는다(설계 문서 D3 4·6). 남아 있으면 만료되지 않는다
-- (`noeviction`).
--
-- 반환: [prefix, 세대 키 수, 고아 수, prefix, …]. 쓰기 명령 없음(EVAL_RO가 강제한다).
-- 같은 판정을 Manager plane watchdog `map_valkey_state`가 상수로 들고 있다 — 바꾸면 둘 다 바꾼다.
local out = {}
local seen = {}
local cursor = '0'
repeat
  local page = redis.call('SCAN', cursor, 'MATCH', 'ktm:state:v*', 'COUNT', 500)
  cursor = page[1]
  for _, key in ipairs(page[2]) do
    local prefix, gen = string.match(key, '^(ktm:state:v%d+:[^:]+):(%d%d%d%d%d%d%d%dT%d%d%d%d%d%dZ%-%x%x%x%x%x%x%x%x):%a+$')
    if prefix then
      local entry = seen[prefix]
      if not entry then
        entry = {current = redis.call('GET', prefix .. ':current') or '', previous = redis.call('GET', prefix .. ':previous') or '', keys = 0, orphans = 0}
        seen[prefix] = entry
        table.insert(out, prefix)
      end
      entry.keys = entry.keys + 1
      if gen ~= entry.current and gen ~= entry.previous and redis.call('TTL', key) == -1 then
        entry.orphans = entry.orphans + 1
      end
    end
  end
until cursor == '0'
local reply = {}
for _, prefix in ipairs(out) do
  table.insert(reply, prefix)
  table.insert(reply, seen[prefix].keys)
  table.insert(reply, seen[prefix].orphans)
end
return reply
