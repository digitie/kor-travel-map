"""교통 서비스 없는 Map 설치와 장소 식별자의 하위 호환을 함께 검사한다."""

from pathlib import Path

import pytest

from tests.integration._historical_places import historical_place

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "path",
    [".env.example", "docker-compose.yml", "pyproject.toml", "docker/constraints-dagster.txt"],
)
def test_installation_has_no_transport_configuration_or_state_store(path: str) -> None:
    text = (_ROOT / path).read_text(encoding="utf-8").lower()
    for key in ("kor_travel_transport_", "transport_service_export", "valkey", "redis"):
        assert key not in text, (path, key)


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
