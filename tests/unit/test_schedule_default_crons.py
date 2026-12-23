"""운영 화면이 보이는 기본 cron 표가 Dagster 코드의 기본 cron과 같은지 본다."""

from __future__ import annotations

import warnings

import pytest

pytestmark = pytest.mark.unit


def test_api_default_cron_table_matches_the_dagster_code() -> None:
    pytest.importorskip("kortravelmap.dagster")
    from kortravelmap.api import dagster_graphql

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from kortravelmap.dagster.definitions import defs

        schedules = defs.get_repository_def().schedule_defs

    compared = 0
    for schedule in schedules:
        table = dagster_graphql.default_cron_for_schedule(schedule.name, None)
        if table is None:
            continue
        # GraphQL은 cron 목록을 ``str(list)``로 준다. 화면이 읽는 길 그대로 견준다.
        assert table == dagster_graphql.cron_text(str(schedule.cron_schedule)), schedule.name
        compared += 1
    assert compared > 30
