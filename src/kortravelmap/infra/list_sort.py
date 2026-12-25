"""관리 목록의 정렬 칸, keyset 조건, cursor.

목록마다 정렬할 수 있는 칸을 ``SortColumn``으로 적고, 요청의 ``sort``/``order``를
``resolve_list_sort``로 해석한다. 차례는 셋이다: 빈 값은 방향과 상관없이 맨 뒤, 그다음 정렬 칸,
같은 값은 id. id의 방향은 정렬 칸과 같다. ``sort``가 없는 요청은 이 모듈을 거치지 않고 목록의
기본 차례와 cursor를 쓴다.

cursor는 한 번만 쓰는 값이 아니다. 같은 cursor로 같은 쪽을 다시 읽을 수 있다.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal
from uuid import UUID

__all__ = ["ListSort", "SortColumn", "SortOrder", "resolve_list_sort"]

SortOrder = Literal["asc", "desc"]
_CURSOR_VERSION: Final[int] = 1


@dataclass(frozen=True, slots=True)
class SortColumn:
    """정렬 칸 하나. ``sql``은 목록 SQL 안에서 값을 만드는 식이다."""

    sql: str
    sql_type: Literal["text", "timestamptz", "integer", "numeric", "double precision"]
    default_order: SortOrder


@dataclass(frozen=True, slots=True)
class ListSort:
    """해석을 마친 정렬 요청."""

    list_name: str
    name: str
    order: SortOrder
    column: SortColumn
    #: 같은 값을 가르는 id 열. 첫 열은 uuid다.
    id_columns: tuple[tuple[str, str], ...]
    fingerprint: str
    after: tuple[str | None, tuple[str, ...]] | None

    @property
    def key_sql(self) -> str:
        """cursor에 실을 정렬 값. text로 옮겨도 잃는 자릿수가 없다."""
        return f"CAST({self.column.sql} AS text)"

    @property
    def order_by_sql(self) -> str:
        ids = ", ".join(f"{sql} {self.order.upper()}" for sql, _ in self.id_columns)
        return f"({self.column.sql}) {self.order.upper()} NULLS LAST, {ids}"

    @property
    def keyset_sql(self) -> str:
        """cursor 다음 행만 남기는 조건. 첫 쪽이면 ``TRUE``다."""
        if self.after is None:
            return "TRUE"
        op = ">" if self.order == "asc" else "<"
        ids = ", ".join(sql for sql, _ in self.id_columns)
        values = ", ".join(
            f"CAST(:sort_after_id_{index} AS {sql_type})"
            for index, (_, sql_type) in enumerate(self.id_columns)
        )
        after_id = f"({ids}) {op} ({values})"
        key = f"({self.column.sql})"
        if self.after[0] is None:
            return f"({key} IS NULL AND {after_id})"
        value = f"CAST(CAST(:sort_after_value AS text) AS {self.column.sql_type})"
        return f"({key} {op} {value} OR ({key} = {value} AND {after_id}) OR {key} IS NULL)"

    @property
    def params(self) -> dict[str, Any]:
        if self.after is None:
            return {}
        value, ids = self.after
        params: dict[str, Any] = {f"sort_after_id_{i}": item for i, item in enumerate(ids)}
        if value is not None:
            params["sort_after_value"] = value
        return params

    def cursor(self, *, value: str | None, ids: tuple[str, ...]) -> str:
        """이 쪽 마지막 행의 ``key_sql`` 값과 id로 다음 쪽 cursor를 만든다."""
        raw = json.dumps(
            {
                "v": _CURSOR_VERSION,
                "list": self.list_name,
                "fp": self.fingerprint,
                "value": value,
                "ids": list(ids),
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _fingerprint(list_name: str, sort: str, order: str, filters: Mapping[str, Any]) -> str:
    canonical = json.dumps(
        {
            "list": list_name,
            "sort": sort,
            "order": order,
            "filters": {
                key: sorted(value) if isinstance(value, list) else value
                for key, value in filters.items()
            },
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _check_value(value: str, column: SortColumn) -> None:
    """DB의 CAST에서 500이 나지 않게 형식을 먼저 본다."""
    if column.sql_type == "timestamptz":
        if datetime.fromisoformat(value).utcoffset() is None:
            raise ValueError("timezone required")
    elif column.sql_type == "integer":
        if not -(2**31) <= int(value) < 2**31:
            raise ValueError("integer out of range")
    elif column.sql_type != "text" and not math.isfinite(float(value)):
        raise ValueError("finite number required")


def _decode(
    cursor: str, *, list_name: str, fingerprint: str, column: SortColumn, id_count: int
) -> tuple[str | None, tuple[str, ...]]:
    try:
        payload = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if payload["v"] != _CURSOR_VERSION or payload["list"] != list_name:
            raise ValueError("other list")
        # 정렬이 다르면 값의 형식도 다르다. 형식을 따지기 전에 정렬부터 본다.
        matches = payload["fp"] == fingerprint
        value, ids = payload["value"], payload["ids"]
        if len(ids) != id_count or not all(isinstance(item, str) for item in ids):
            raise ValueError("invalid ids")
        UUID(ids[0])
        if value is not None:
            if not isinstance(value, str) or "\x00" in value:
                raise ValueError("invalid value")
            if matches:
                _check_value(value, column)
    except (binascii.Error, KeyError, OverflowError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid {list_name} cursor") from exc
    if not matches:
        raise ValueError(f"{list_name} cursor does not match the current sort and filters")
    return value, tuple(ids)


def resolve_list_sort(
    *,
    list_name: str,
    columns: Mapping[str, SortColumn],
    id_columns: tuple[tuple[str, str], ...],
    sort: str | None,
    order: SortOrder | None,
    cursor: str | None,
    filters: Mapping[str, Any],
) -> ListSort | None:
    """요청의 정렬을 해석한다. ``sort``가 없으면 None이고 목록은 기본 차례를 쓴다."""
    if sort is None:
        if order is not None:
            raise ValueError("order requires sort")
        return None
    column = columns.get(sort)
    if column is None:
        raise ValueError(f"sort must be one of {', '.join(columns)}")
    if order not in (None, "asc", "desc"):
        raise ValueError("order must be asc or desc")
    resolved = order or column.default_order
    fingerprint = _fingerprint(list_name, sort, resolved, filters)
    return ListSort(
        list_name=list_name,
        name=sort,
        order=resolved,
        column=column,
        id_columns=id_columns,
        fingerprint=fingerprint,
        after=None
        if cursor is None
        else _decode(
            cursor,
            list_name=list_name,
            fingerprint=fingerprint,
            column=column,
            id_count=len(id_columns),
        ),
    )
