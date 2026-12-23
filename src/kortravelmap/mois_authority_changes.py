"""인허가 장소의 기관 코드가 바뀐 경우를 찾고, 장소 번호를 지킨 채 식별값을 옮긴다.

인허가 35개 업종(``AUTHORITY_KEYED_SERVICE_SLUGS``)의 식별값에는 기관(개방자치단체) 코드가 들어
있다. 행정구역이나 담당 부서가 개편되면 같은 장소가 새 기관 코드로 나온다. 그대로 적재하면 새 장소가
하나 더 생기고 옛 장소는 갱신되지 않은 채 남는다. 그래서 적재를 시작하기 전에 찾아서 멈추고, 사람이
확인한 뒤 ``ktmctl mois-authority-changes --apply``로 옮긴다
(``docs/runbooks/mois-authority-identity.md``).

판정: 적재된 식별값이 **전국 파일에 더는 없고**, 같은 업종·같은 관리번호·같은 이름의 행이 다른 기관
코드로 있다. 짝이 하나로 정해지지 않으면 옮기지 않고 ``ambiguous``로 알린다. 짝이 없는 것은 원천에서
사라진 장소라 여기서 다루지 않는다.
"""

from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from sqlalchemy import text

from kortravelmap.providers.mois import (
    AUTHORITY_KEYED_SERVICE_SLUGS,
    DATASET_KEY_BULK,
    PROVIDER_NAME,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "AuthorityChange",
    "AuthorityChanges",
    "LicenseRowKey",
    "apply_authority_changes",
    "find_authority_changes",
    "read_license_row_keys",
]

_ENTITY_TYPE: Final[str] = "license_place"


@dataclass(frozen=True, slots=True)
class LicenseRowKey:
    """원천 전국 파일의 한 행을 가리키는 값과 이름."""

    service_slug: str
    authority_code: str
    mng_no: str
    place_name: str

    @property
    def entity_id(self) -> str:
        return f"{self.service_slug}::{self.authority_code}::{self.mng_no}"


@dataclass(frozen=True, slots=True)
class AuthorityChange:
    """기관 코드만 바뀐 장소 하나."""

    old_entity_id: str
    new_entity_id: str


@dataclass(frozen=True, slots=True)
class AuthorityChanges:
    """기관 코드가 바뀐 장소 목록."""

    changes: tuple[AuthorityChange, ...]
    ambiguous: tuple[str, ...]
    """짝을 하나로 정할 수 없는 옛 식별값. 사람이 정해야 한다."""

    def __bool__(self) -> bool:
        return bool(self.changes or self.ambiguous)

    def counts_by_slug(self) -> dict[str, int]:
        ids = (*(change.old_entity_id for change in self.changes), *self.ambiguous)
        return dict(sorted(Counter(entity_id.split("::", 1)[0] for entity_id in ids).items()))


def _name_key(name: str | None) -> str:
    return "".join((name or "").split())


def read_license_row_keys(
    source_db_path: str | Path, service_slugs: Collection[str]
) -> Iterator[LicenseRowKey]:
    """소스 SQLite에서 영업 상태와 상관없이 모든 행의 구분값을 읽는다.

    폐업한 행도 읽어야 "파일에서 사라짐"과 "폐업"을 가른다.
    """
    slugs = sorted(set(service_slugs) & AUTHORITY_KEYED_SERVICE_SLUGS)
    uri = f"{Path(source_db_path).absolute().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        for slug in slugs:
            for authority, mng_no, name in connection.execute(
                "SELECT opn_authority_code, mng_no, place_name FROM mois_place_master"
                " WHERE service_slug = ? ORDER BY mng_no, opn_authority_code",
                (slug,),
            ):
                yield LicenseRowKey(slug, authority, mng_no, name or "")


_LOADED_SQL: Final = text(
    """
SELECT entity.source_entity_id AS entity_id, record.raw_data ->> 'place_name' AS place_name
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
   AND entity.withdrawn_at IS NULL
 ORDER BY entity.source_entity_id
"""
)


async def find_authority_changes(
    session: AsyncSession,
    rows: Iterable[LicenseRowKey],
    *,
    dataset_key: str = DATASET_KEY_BULK,
) -> AuthorityChanges:
    """적재된 장소 가운데 기관 코드가 바뀐 것을 찾는다(읽기 전용).

    ``rows``는 전국 파일의 행이다. 행이 하나도 없는 업종은 보지 않는다. 빈 파일을 "모두 사라짐"으로
    읽지 않기 위해서다.
    """
    by_slug: dict[str, list[LicenseRowKey]] = defaultdict(list)
    for row in rows:
        by_slug[row.service_slug].append(row)

    changes: list[AuthorityChange] = []
    ambiguous: list[str] = []
    for slug, slug_rows in sorted(by_slug.items()):
        loaded = {
            str(item.entity_id): _name_key(item.place_name)
            for item in await session.execute(
                _LOADED_SQL,
                {
                    "provider": PROVIDER_NAME,
                    "dataset_key": dataset_key,
                    "entity_type": _ENTITY_TYPE,
                    "slug": slug,
                },
            )
        }
        current_ids = {row.entity_id for row in slug_rows}
        unloaded: dict[tuple[str, str], list[str]] = defaultdict(list)
        for row in slug_rows:
            if row.entity_id not in loaded:
                unloaded[(row.mng_no, _name_key(row.place_name))].append(row.entity_id)

        candidates = {
            entity_id: unloaded.get((entity_id.split("::", 2)[-1], name), [])
            for entity_id, name in loaded.items()
            if entity_id not in current_ids and name
        }
        claimed = Counter(new_id for new_ids in candidates.values() for new_id in new_ids)
        for old_id, new_ids in candidates.items():
            if len(new_ids) == 1 and claimed[new_ids[0]] == 1:
                changes.append(AuthorityChange(old_id, new_ids[0]))
            elif new_ids:
                ambiguous.append(old_id)
    return AuthorityChanges(tuple(changes), tuple(ambiguous))


async def apply_authority_changes(
    session: AsyncSession,
    changes: Collection[AuthorityChange],
    *,
    dataset_key: str = DATASET_KEY_BULK,
) -> int:
    """식별값을 새 기관 코드로 옮긴다. 장소 번호와 값은 바뀌지 않는다. commit은 호출자가 한다.

    schema 소유자만 부를 수 있는 함수라 이 transaction 안에서 소유자 역할로 바꾼다. 원천 표의 쓰기를
    commit까지 막으므로 인허가 적재가 도는 동안에는 부르지 않는다.
    """
    if not changes:
        return 0
    await session.execute(text("SET LOCAL lock_timeout = '5s'"))
    await session.execute(text("SET LOCAL ROLE ktm_feature_schema_owner"))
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
    await session.execute(text("RESET ROLE"))
    if moved != len(changes):
        raise RuntimeError(f"식별값 {len(changes)}개 가운데 {moved}개만 옮겨졌다.")
    return len(changes)
