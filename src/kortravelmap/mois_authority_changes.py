"""인허가 장소의 기관 코드가 바뀐 경우를 찾고, 장소 번호를 지킨 채 식별값을 옮긴다.

인허가 35개 업종(``AUTHORITY_KEYED_SERVICE_SLUGS``)의 식별값에는 기관(개방자치단체) 코드가 들어
있다. 행정구역이나 담당 부서가 개편되면 같은 장소가 새 기관 코드로 나온다. 그대로 적재하면 새 장소가
하나 더 생기고 옛 장소는 갱신되지 않은 채 남는다. 그래서 그런 행은 적재하지 않고 보류하며, 사람이
확인한 뒤 ``ktmctl mois-authority-changes --apply``로 옮긴다
(``docs/runbooks/mois-authority-identity.md``).

같은 장소로 보는 기준. 같은 업종, 관리번호, 이름인데 기관만 다른 행이 있고

- 적재된 옛 행이 전국 파일에 없거나 폐업이면: 인허가일자와 주소(시도·시군구를 뺀 나머지)가 같다.
- 두 행이 모두 영업 중이면: 인허가일자와 주소가 같다. 나중에 수정된 행을 지금 기관으로 본다.

관리번호와 이름만으로는 부족하다. 이름이 흔한 사찰은 여러 기관에서 같은 번호를 쓴다. 인허가일자만
같고 주소가 다르거나, 옛 행이 파일에 없는데 일자로 가릴 수 없으면 ``ambiguous``로 알린다. 짝이 없는
것은 원천에서 사라진 장소라 옮기지 않고 목록(``missing``)으로만 낸다.
"""

from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from itertools import permutations
from pathlib import Path
from typing import TYPE_CHECKING, Final

from sqlalchemy import text

from kortravelmap.providers.mois import (
    AUTHORITY_KEYED_SERVICE_SLUGS,
    DATASET_KEY_BULK,
    PROVIDER_NAME,
    MoisLicensePlaceRecord,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "AuthorityChange",
    "AuthorityChanges",
    "LicenseRowKey",
    "apply_authority_changes",
    "find_authority_changes",
    "missing_entity_ids",
    "read_license_row_keys",
    "record_distinct_places",
]

_ENTITY_TYPE: Final[str] = "license_place"


@dataclass(frozen=True, slots=True)
class LicenseRowKey:
    """원천 전국 파일의 한 행을 가리키는 값과, 같은 장소인지 견줄 값."""

    service_slug: str
    authority_code: str
    mng_no: str
    place_name: str
    license_date: str = ""
    road_address: str = ""
    lot_address: str = ""
    is_open: bool = True
    modified_at: str = ""

    @property
    def entity_id(self) -> str:
        return f"{self.service_slug}::{self.authority_code}::{self.mng_no}"

    @classmethod
    def from_record(cls, record: MoisLicensePlaceRecord) -> LicenseRowKey:
        """기관 코드가 든 업종의 record에서 만든다. 수정 시각은 이 record에 없다."""
        return cls(
            record.service_slug,
            (record.opn_authority_code or "").strip(),
            record.mng_no or "",
            record.place_name or "",
            record.license_date.isoformat() if record.license_date is not None else "",
            record.road_address or "",
            record.lot_address or "",
            record.is_open is True,
        )


@dataclass(frozen=True, slots=True)
class AuthorityChange:
    """기관 코드만 바뀐 장소 하나."""

    old_entity_id: str
    new_entity_id: str


@dataclass(frozen=True, slots=True)
class AuthorityChanges:
    """기관 코드가 바뀐 장소와, 그 때문에 적재하지 않을 행."""

    changes: tuple[AuthorityChange, ...] = ()
    ambiguous: tuple[AuthorityChange, ...] = ()
    """사람이 정해야 하는 짝. 한 옛 식별값에 후보가 여럿이면 여러 번 나온다."""
    superseded: frozenset[str] = frozenset()
    """같은 장소가 새 기관으로 옮겨 간 뒤에도 파일에 남은 옛 기관의 행. 적재된 적이 없다."""
    missing: tuple[LicenseRowKey, ...] = field(default=(), compare=False)
    """적재됐지만 파일에 없고 짝도 찾지 못한 장소. 원천에서 사라졌거나 이름까지 바뀐 곳이다."""
    places: Mapping[str, LicenseRowKey] = field(default_factory=dict, compare=False)
    """짝에 나온 식별값의 이름과 주소. 옛 식별값은 적재된 내용, 새 식별값은 파일의 내용이다."""

    def __bool__(self) -> bool:
        return bool(self.changes or self.ambiguous)

    @property
    def held(self) -> frozenset[str]:
        """옮기기 전까지 적재하면 안 되는 새 식별값."""
        return frozenset(pair.new_entity_id for pair in (*self.changes, *self.ambiguous))

    def counts_by_slug(self) -> dict[str, int]:
        ids = {pair.old_entity_id for pair in (*self.changes, *self.ambiguous)}
        return dict(sorted(Counter(entity_id.split("::", 1)[0] for entity_id in ids).items()))


def _name_key(name: str | None) -> str:
    return "".join((name or "").split())


def _address_key(address: str) -> str:
    """시도와 시군구를 뺀 주소. 관할이 바뀌면 앞부분만 바뀐다."""
    words = address.split()[1:]
    while words and words[0][-1] in "시군구":
        words.pop(0)
    return "".join(words)


def _same_address(left: LicenseRowKey, right: LicenseRowKey) -> bool:
    return any(
        bool(key := _address_key(ours)) and key == _address_key(theirs)
        for ours, theirs in (
            (left.road_address, right.road_address),
            (left.lot_address, right.lot_address),
        )
    )


def read_license_row_keys(
    source_db_path: str | Path, service_slugs: Collection[str]
) -> Iterator[LicenseRowKey]:
    """소스 SQLite에서 영업 상태와 상관없이 모든 행의 구분값을 읽는다.

    폐업한 행도 읽어야 "파일에서 사라짐"과 "폐업"을 가른다. 기관 코드가 빈 행은 구분할 수 없어 뺀다.
    """
    slugs = sorted(set(service_slugs) & AUTHORITY_KEYED_SERVICE_SLUGS)
    uri = f"{Path(source_db_path).absolute().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        for slug in slugs:
            for row in connection.execute(
                "SELECT trim(opn_authority_code), mng_no, coalesce(place_name, ''),"
                " coalesce(license_date, ''), coalesce(road_address, ''),"
                " coalesce(lot_address, ''), coalesce(is_open, 0),"
                " coalesce(source_modified_at, '')"
                " FROM mois_place_master"
                " WHERE service_slug = ? AND trim(opn_authority_code) <> ''"
                " ORDER BY mng_no, opn_authority_code",
                (slug,),
            ):
                authority, mng_no, name, license_date, road, lot, is_open, modified_at = row
                yield LicenseRowKey(
                    slug,
                    authority,
                    mng_no,
                    name,
                    license_date=license_date,
                    road_address=road,
                    lot_address=lot,
                    is_open=bool(is_open),
                    modified_at=modified_at,
                )


_LOADED_SQL: Final = text(
    """
SELECT entity.source_entity_id AS entity_id,
       coalesce(record.raw_data ->> 'place_name', '') AS place_name,
       coalesce(record.raw_data ->> 'license_date', '') AS license_date,
       coalesce(record.raw_data ->> 'road_address', '') AS road_address,
       coalesce(record.raw_data ->> 'lot_address', '') AS lot_address
  FROM provider_sync.provider_datasets AS dataset
  JOIN provider_sync.source_entities AS entity
    ON entity.provider_dataset_id = dataset.provider_dataset_id
  JOIN provider_sync.source_entity_heads AS head
    ON head.source_entity_key = entity.source_entity_key
  JOIN provider_sync.source_records AS record
    ON record.source_record_key = head.current_source_record_key
 WHERE dataset.provider = :provider AND dataset.dataset_key = :dataset_key
   AND entity.source_entity_type = :entity_type
   AND entity.source_entity_id >= :slug AND entity.source_entity_id < :slug || 'zzz'
   AND split_part(entity.source_entity_id, '::', 1) = :slug
   AND split_part(entity.source_entity_id, '::', 3) <> ''
   AND entity.withdrawn_at IS NULL
 ORDER BY entity.source_entity_id
"""
)

_DISTINCT_SQL: Final = text(
    """
SELECT distinct_pair.source_entity_id, distinct_pair.other_source_entity_id
  FROM provider_sync.source_identity_distinctions AS distinct_pair
  JOIN provider_sync.provider_datasets AS dataset USING (provider_dataset_id)
 WHERE dataset.provider = :provider AND dataset.dataset_key = :dataset_key
   AND distinct_pair.source_entity_type = :entity_type
"""
)


async def find_authority_changes(
    session: AsyncSession,
    rows: Iterable[LicenseRowKey],
    *,
    dataset_key: str = DATASET_KEY_BULK,
    distinct: Collection[AuthorityChange] = (),
) -> AuthorityChanges:
    """적재된 장소 가운데 기관 코드가 바뀐 것을 찾는다(읽기 전용).

    ``rows``는 전국 파일의 행이다. 행이 하나도 없는 업종은 보지 않는다. 빈 파일을 "모두 사라짐"으로
    읽지 않기 위해서다. ``distinct``는 다른 업체라고 확인한 짝이고, 저장해 둔 것에 더한다.
    """
    by_slug: dict[str, list[LicenseRowKey]] = defaultdict(list)
    for row in rows:
        by_slug[row.service_slug].append(row)
    if not by_slug:
        return AuthorityChanges()

    scope = {"provider": PROVIDER_NAME, "dataset_key": dataset_key, "entity_type": _ENTITY_TYPE}
    apart = {frozenset((pair.old_entity_id, pair.new_entity_id)) for pair in distinct}
    apart.update(frozenset(map(str, pair)) for pair in await session.execute(_DISTINCT_SQL, scope))

    changes: list[AuthorityChange] = []
    ambiguous: list[AuthorityChange] = []
    superseded: set[str] = set()
    missing: list[LicenseRowKey] = []
    places: dict[str, LicenseRowKey] = {}
    for slug, slug_rows in sorted(by_slug.items()):
        loaded: dict[str, LicenseRowKey] = {}
        for item in await session.execute(_LOADED_SQL, {**scope, "slug": slug}):
            _slug, authority, mng_no = str(item.entity_id).split("::", 2)
            loaded[str(item.entity_id)] = LicenseRowKey(
                slug,
                authority,
                mng_no,
                item.place_name,
                license_date=item.license_date,
                road_address=item.road_address,
                lot_address=item.lot_address,
            )
        found = _match_slug(slug_rows, loaded, apart)
        changes.extend(found.changes)
        ambiguous.extend(found.ambiguous)
        superseded |= found.superseded
        missing.extend(found.missing)
        places.update(found.places)
    return AuthorityChanges(
        tuple(changes), tuple(ambiguous), frozenset(superseded), tuple(missing), places
    )


def _match_slug(
    rows: Iterable[LicenseRowKey],
    loaded: dict[str, LicenseRowKey],
    apart: Collection[frozenset[str]],
) -> AuthorityChanges:
    """한 업종의 파일 행과 적재된 장소를 견준다."""
    current = {row.entity_id: row for row in rows}
    twins: dict[tuple[str, str], list[LicenseRowKey]] = defaultdict(list)
    for row in current.values():
        if name := _name_key(row.place_name):
            twins[(row.mng_no, name)].append(row)

    def rank(row: LicenseRowKey) -> tuple[str, bool, str]:
        # 수정 시각이 같으면 이미 적재된 쪽을 지킨다.
        return row.modified_at, row.entity_id in loaded, row.authority_code

    superseded: set[str] = set()
    outdated: set[str] = set()
    """``superseded`` 가운데 수정 시각으로 가려진 것. 시각이 같으면 어느 쪽이 지금인지 모른다."""
    moved_to: dict[str, list[str]] = defaultdict(list)
    for group in twins.values():
        for old, new in permutations(group, 2):
            if (
                old.is_open
                and new.is_open
                and rank(new) > rank(old)
                and old.license_date
                and old.license_date == new.license_date
                and _same_address(old, new)
                and frozenset((old.entity_id, new.entity_id)) not in apart
            ):
                if old.entity_id not in loaded:
                    superseded.add(old.entity_id)
                    if new.modified_at > old.modified_at:
                        outdated.add(old.entity_id)
                elif new.entity_id not in loaded:
                    moved_to[old.entity_id].append(new.entity_id)

    unsure: dict[str, list[str]] = defaultdict(list)
    for old_id, stored in loaded.items():
        in_file = current.get(old_id)
        name = _name_key(stored.place_name)
        if not name or (in_file is not None and in_file.is_open):
            continue
        for new in twins.get((stored.mng_no, name), ()):
            if new.entity_id in loaded or frozenset((old_id, new.entity_id)) in apart:
                continue
            if in_file is not None and not new.is_open:
                continue
            same_date = bool(stored.license_date) and stored.license_date == new.license_date
            same_address = _same_address(stored, new)
            if same_date and same_address:
                moved_to[old_id].append(new.entity_id)
            elif same_date or (
                in_file is None
                and (not stored.license_date or not new.license_date or same_address)
            ):
                # 일자만 같고 주소가 다르면 다른 도시의 업체일 수 있다. 스스로 옮기지 않는다.
                unsure[old_id].append(new.entity_id)

    moved_to = {
        old_id: remaining if (remaining := [i for i in new_ids if i not in outdated]) else new_ids
        for old_id, new_ids in moved_to.items()
    }
    claimed = Counter(new_id for new_ids in moved_to.values() for new_id in new_ids)
    changes: list[AuthorityChange] = []
    ambiguous: list[AuthorityChange] = []
    for old_id in sorted(moved_to.keys() | unsure.keys()):
        new_ids = moved_to.get(old_id, [])
        if len(new_ids) == 1 and claimed[new_ids[0]] == 1:
            changes.append(AuthorityChange(old_id, new_ids[0]))
        else:
            ambiguous.extend(
                AuthorityChange(old_id, new_id) for new_id in (*new_ids, *unsure.get(old_id, ()))
            )
    missing = tuple(
        stored
        for old_id, stored in loaded.items()
        if old_id not in current and old_id not in moved_to and old_id not in unsure
    )
    places = {pair.old_entity_id: loaded[pair.old_entity_id] for pair in (*changes, *ambiguous)}
    places |= {pair.new_entity_id: current[pair.new_entity_id] for pair in (*changes, *ambiguous)}
    return AuthorityChanges(
        tuple(changes), tuple(ambiguous), frozenset(superseded), missing, places
    )


_OWNER_ROLE_SQL: Final = text("SET LOCAL ROLE ktm_feature_schema_owner")


async def missing_entity_ids(
    session: AsyncSession, entity_ids: Collection[str], *, dataset_key: str = DATASET_KEY_BULK
) -> list[str]:
    """적재된 적이 없는 식별값. 사람이 적은 옛 식별값의 오타를 가린다."""
    rows = await session.execute(
        text(
            """
SELECT wanted.id
  FROM unnest(CAST(:ids AS text[])) AS wanted(id)
 WHERE NOT EXISTS (
           SELECT 1
             FROM provider_sync.source_entities AS entity
             JOIN provider_sync.provider_datasets AS dataset USING (provider_dataset_id)
            WHERE dataset.provider = :provider AND dataset.dataset_key = :dataset_key
              AND entity.source_entity_type = :entity_type
              AND entity.source_entity_id = wanted.id)
 ORDER BY wanted.id
"""
        ),
        {
            "ids": sorted(set(entity_ids)),
            "provider": PROVIDER_NAME,
            "dataset_key": dataset_key,
            "entity_type": _ENTITY_TYPE,
        },
    )
    return [str(row[0]) for row in rows]


async def record_distinct_places(
    session: AsyncSession,
    pairs: Collection[AuthorityChange],
    *,
    dataset_key: str = DATASET_KEY_BULK,
) -> int:
    """다른 업체라고 사람이 확인한 짝을 남긴다. 다음부터 묻지 않는다. commit은 호출자가 한다."""
    if not pairs:
        return 0
    await session.execute(_OWNER_ROLE_SQL)
    saved = (
        await session.execute(
            text(
                """
INSERT INTO provider_sync.source_identity_distinctions (
    provider_dataset_id, source_entity_type, source_entity_id, other_source_entity_id)
SELECT dataset.provider_dataset_id, :entity_type, pair.one, pair.other
  FROM provider_sync.provider_datasets AS dataset,
       unnest(CAST(:ones AS text[]), CAST(:others AS text[])) AS pair(one, other)
 WHERE dataset.provider = :provider AND dataset.dataset_key = :dataset_key
ON CONFLICT DO NOTHING
RETURNING source_entity_id
"""
            ),
            {
                "entity_type": _ENTITY_TYPE,
                "ones": [pair.old_entity_id for pair in pairs],
                "others": [pair.new_entity_id for pair in pairs],
                "provider": PROVIDER_NAME,
                "dataset_key": dataset_key,
            },
        )
    ).all()
    await session.execute(text("RESET ROLE"))
    return len(saved)


async def apply_authority_changes(
    session: AsyncSession,
    changes: Collection[AuthorityChange],
    *,
    dataset_key: str = DATASET_KEY_BULK,
) -> int:
    """식별값을 새 기관 코드로 옮긴다. 장소 번호와 값은 바뀌지 않는다. commit은 호출자가 한다.

    schema 소유자만 부를 수 있는 함수라 이 transaction 안에서 소유자 역할로 바꾼다. 모든 원천이 함께
    쓰는 표의 쓰기를 commit까지 막으므로 인허가뿐 아니라 다른 적재도 돌지 않을 때 부른다.
    """
    if not changes:
        return 0
    await session.execute(text("SET LOCAL lock_timeout = '5s'"))
    await session.execute(_OWNER_ROLE_SQL)
    moved = await session.scalar(
        text(
            """
SELECT provider_sync.move_source_entity_identities(
    provider_dataset_id, :entity_type, CAST(:old_ids AS text[]), CAST(:new_ids AS text[]),
    'authority_changed')
  FROM provider_sync.provider_datasets
 WHERE provider = :provider AND dataset_key = :dataset_key
"""
        ),
        {
            "entity_type": _ENTITY_TYPE,
            "old_ids": [change.old_entity_id for change in changes],
            "new_ids": [change.new_entity_id for change in changes],
            "provider": PROVIDER_NAME,
            "dataset_key": dataset_key,
        },
    )
    # 다른 업체라고 확인해 둔 짝은 새 식별값으로도 이어진다.
    await session.execute(
        text(
            """
WITH moved AS (
    SELECT * FROM unnest(CAST(:old_ids AS text[]), CAST(:new_ids AS text[])) AS m(old_id, new_id)
), renamed AS (
    SELECT pair.provider_dataset_id, pair.source_entity_type,
           coalesce(one.new_id, pair.source_entity_id) AS one_id,
           coalesce(other.new_id, pair.other_source_entity_id) AS other_id
      FROM provider_sync.source_identity_distinctions AS pair
      LEFT JOIN moved AS one ON one.old_id = pair.source_entity_id
      LEFT JOIN moved AS other ON other.old_id = pair.other_source_entity_id
     WHERE one.new_id IS NOT NULL OR other.new_id IS NOT NULL
)
INSERT INTO provider_sync.source_identity_distinctions (
    provider_dataset_id, source_entity_type, source_entity_id, other_source_entity_id)
SELECT * FROM renamed WHERE one_id <> other_id
ON CONFLICT DO NOTHING
"""
        ),
        {
            "old_ids": [change.old_entity_id for change in changes],
            "new_ids": [change.new_entity_id for change in changes],
        },
    )
    await session.execute(text("RESET ROLE"))
    if moved != len(changes):
        raise RuntimeError(f"식별값 {len(changes)}개 가운데 {moved}개만 옮겨졌다.")
    return len(changes)
