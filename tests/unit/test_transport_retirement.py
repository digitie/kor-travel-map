"""교통 서비스 없는 Map 설치와 장소 식별자의 하위 호환을 함께 검사한다."""

from pathlib import Path

import pytest
import yaml

from tests.integration._historical_places import historical_place

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[2]


#: 소유자가 2026-12-22에 허용한 주소 조회 캐시의 줄. 이 줄만 빼고 나머지는 그대로 금지한다.
#: 교통 상태 저장소(ADR-114, ADR-138로 퇴역)와 다르다.
#: ``docs/architecture/reverse-geocode-cache.md``.
_ADDRESS_CACHE_LINES = {
    ".env.example": (
        "# 적재의 좌표→주소 조회 결과를 두는 캐시(기본 꺼짐). "
        "켜려면 캐시 전용 Valkey의 접속 주소를 함께 준다.",
        "# 지워져도 되는 값만 들어간다. "
        "퇴역한 KOR_TRAVEL_MAP_VALKEY_URL(교통 상태용)과 다른 설정이다.",
        "# KOR_TRAVEL_MAP_CACHE_VALKEY_URL=redis://:CHANGE_ME@127.0.0.1:6379/1",
    ),
    "docker-compose.yml": (
        "KOR_TRAVEL_MAP_CACHE_VALKEY_URL: ${KOR_TRAVEL_MAP_CACHE_VALKEY_URL:-}",
    ),
    "docker/constraints-dagster.txt": (
        "# 주소 조회 캐시(Valkey) client — transport와 같은 판이다.",
        "redis==8.2.1",
    ),
}


@pytest.mark.parametrize(
    "path",
    [
        ".env.example",
        "docker-compose.yml",
        "pyproject.toml",
        "packages/kor-travel-map-api/pyproject.toml",
        "docker/constraints-dagster.txt",
    ],
)
def test_installation_has_no_transport_configuration_or_state_store(path: str) -> None:
    allowed = _ADDRESS_CACHE_LINES.get(path, ())
    lines = [line.strip() for line in (_ROOT / path).read_text(encoding="utf-8").splitlines()]
    # 허용 목록이 낡지 않게 모두 실제로 있어야 한다.
    assert set(allowed) <= set(lines), path
    text = "\n".join(line for line in lines if line not in allowed).lower()
    for key in ("kor_travel_transport_", "transport_service_export", "valkey", "redis"):
        assert key not in text, (path, key)


def test_address_cache_reaches_only_dagster_services() -> None:
    services = yaml.safe_load((_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))[
        "services"
    ]
    users = {name for name, service in services.items() if "CACHE_VALKEY_URL" in str(service)}
    assert users
    assert all("dagster" in name for name in users), users


def test_old_rest_area_join_keys_and_shelter_id_survive_without_a_fetcher() -> None:
    for i, expected in enumerate(
        (
            "f_global_p_ec5865344aca52da",
            "f_global_p_931c41cf0470519c",
            "f_global_p_2de17b32fc4ae1c5",
        )
    ):
        feature = historical_place(i).feature
        assert feature.feature_id == expected
        ref = feature.model_dump(mode="json")["detail"]["facility_info"]["transport_ref"]
        assert ref["kind"] == "rest_area"
        assert ref["state_feature_id"] == expected
        assert ref["natural_key"] == feature.provider_natural_key
    assert historical_place(3).feature.feature_id == "f_global_p_173c151060c03e27"
