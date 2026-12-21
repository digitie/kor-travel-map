"""#1707 이전 합성 장소 네 건으로 과거 가격·지도 조회를 재현한다."""

import json
from pathlib import Path

from kortravelmap.dto import FeatureBundle, PlaceDetail


def historical_place(index: int) -> FeatureBundle:
    row = json.loads(Path(__file__).with_name("historical-places.json").read_text("utf-8"))[index]
    feature = row["feature"]
    feature["detail"] = PlaceDetail.model_validate(feature["detail"])
    return FeatureBundle.model_validate(row)
