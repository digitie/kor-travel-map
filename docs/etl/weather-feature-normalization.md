# WeatherValue 정의 — 두 축과 표준 metric_key

> 2026-12-22에 줄였다. Map은 날씨를 적재·저장·조회하지 않는다([ADR-105](../adr/105-map-drops-weather-functionality.md)). 날씨의 정본은 kor-travel-weather다.
> 이 문서는 코드에 **정의만** 남은 `dto.weather.WeatherValue`와 `WeatherDomain`·`ForecastStyle`·`TimelineBucket`의 뜻을 적는다. DB 표, 변환 코드, 카드 조회,
> 운영 점검 절은 지웠다(원문은 git 이력). 절 번호는 코드와 다른 문서가 인용하므로 그대로 둔다. 정의까지 지울지는 `T-WX-DTO`에서 정한다.

## 1. 두 축의 분리 (ADR-010)

| 축 | 컬럼 | 의미 |
|----|------|------|
| 성격 | `forecast_style` | 원천값의 본질 (관측/예보/지수/특보) |
| 조회 | `timeline_bucket` | KMA식 조회 시간축 (분류 결과) |

두 축은 직교. 한 컬럼에 합치면 조회 복잡도 폭발.

### 1.1 `forecast_style` (원천값 성격)

| value | 의미 |
|-------|------|
| `nowcast` | KMA 초단기실황 (관측 기반, 최근 1시간) |
| `ultra_short` | KMA 초단기예보 (6시간 이내) |
| `short` | KMA 단기예보 (당일~3일) / 당일 지수 |
| `mid` | KMA 중기예보 (3~10일) |
| `observed` | 휴게소/산악기상/공항/공공기상 등 현재 관측 |
| `index` | 지수성 (산불위험, 산사태위험, 해양지수) |
| `advisory` | 특보/경보 |

**규칙**: 관측을 예보로 가공하지 않는다 (반대도 동일). provider 원천 성격 보존.

### 1.2 `timeline_bucket` (조회 축)

| value | 의미 |
|-------|------|
| `ultra_short` | 현재/관측, 초단기실황, 0-6시간 context |
| `short` | 당일/익일 단기예보, 당일 지수 |
| `mid` | 3-10일 중기예보 |

`null` 허용 (지수/특보 등 시간축 모호한 경우).

**중요**: `timeline_bucket`은 unique key에 포함되지 **않는다**. 분류 결과이므로
재계산 가능.

## 2. 표준 `metric_key` (KMA 카테고리 우선)

| metric_key | 의미 | unit |
|-----------|------|------|
| `T1H` | 초단기실황 기온 | deg_c |
| `TMP` | 예보 기온 | deg_c |
| `REH` | 상대습도 | % |
| `WSD` | 풍속 | m/s |
| `VEC` | 풍향 | deg |
| `RN1` | 1시간 강수량 | mm |
| `PTY` | 강수형태 | code (0 없음, 1 비, 2 비/눈, 3 눈, ...) |
| `SKY` | 하늘상태 | code (1 맑음, 3 구름많음, 4 흐림) |
| `POP` | 강수확률 | % |
| `PCP` | 1시간 강수량 (예보) | mm |
| `SNO` | 1시간 적설 | cm |
| `WAV` | 파고 | m |
| `UUU` | 동서바람성분 | m/s |
| `VVV` | 남북바람성분 | m/s |
| `T3H` | 3시간 기온 | deg_c |
| `TMN` | 일 최저기온 | deg_c |
| `TMX` | 일 최고기온 | deg_c |
| `WSDM` | 평균 풍속 | m/s |
| `FIRE_RISK` | 산불위험지수 | score 0-100 |
| `LANDSLIDE_RISK` | 산사태위험지수 | score 0-100 |
| `PM10` | 미세먼지 농도 | μg/m³ |
| `PM2_5` | 초미세먼지 농도 | μg/m³ |
| `O3` | 오존 농도 | ppm |
| `NO2` | 이산화질소 농도 | ppm |
| `SO2` | 아황산가스 농도 | ppm |
| `CO` | 일산화탄소 농도 | ppm |
| `CAI` | 통합대기환경지수 | code 1-5 |
| `WATER_TEMP` | 수온 | deg_c |
| `TIDE_LEVEL` | 조위 | cm |

표준에 없는 provider 고유 지표는 `source_metric_key`에 원문 유지하고 새
`metric_key`를 도입할 때 ADR + 본 문서 갱신.

## 3. provider별 1차 매핑

| provider | weather_domain | forecast_style | timeline_bucket | 비고 |
|----------|----------------|----------------|----------------|------|
| `python-kma-api` | `kma_ultra_short_nowcast` | `nowcast` | `ultra_short` | 초단기실황 |
| `python-kma-api` | `kma_ultra_short_forecast` | `ultra_short` | `ultra_short` | 초단기예보 |
| `python-kma-api` | `kma_short_forecast` | `short` | `short` | 단기예보 (3시간 단위) |
| `python-kma-api` | `kma_mid_forecast` | `mid` | `mid` | 중기예보 (일 2회) |
| `python-kma-api` | `kma_weather_alert` | `advisory` | null | 특보 (notice로도 별도 변환) |
| `python-krforest-api` | `forest_mountain_weather` | `observed` | `ultra_short` | C05B: data.go.kr `15084696` 산악 관측 |
| `python-krforest-api` | `forest_fire_risk` | `index` | `short` | C05C: data.go.kr `15084817` V2 산불위험 예보 |
| `python-krforest-api` | `forest_landslide_risk` | `advisory` | `short` | 산사태 (지수 + 위험등급) |
| `python-krex-api` | `rest_area_weather` | `observed` | `ultra_short` | 휴게소 관측 |
| `python-krairport-api` | `airport_weather` | `observed` | `ultra_short` | 공항 관측 |
| `python-khoa-api` | `beach_marine` | `index` | `short` | 해수욕장 해양지수 |
| `python-khoa-api` | `coastal_observation` | `observed` | `ultra_short` | 조위/수온/기상 관측 |
| `python-airkorea-api` | `air_quality` | `observed` | `ultra_short` | PM10/PM2.5/CAI |
| 농촌진흥청 (data.go.kr) | `agri_weather` | `observed` | `ultra_short` | 농업기상 관측소 |
| 한국수자원공사 (data.go.kr) | `hydro_weather` | `observed` | `ultra_short` | 수문기상 |

## 4. `WeatherValue` DTO

```python
class WeatherValue(BaseModel):
    feature_id: str
    provider: str
    weather_domain: WeatherDomain
    forecast_style: ForecastStyle
    timeline_bucket: TimelineBucket | None = None
    metric_key: str                        # 표준 metric_key (T1H, TMP, ...)
    
    # 시간축
    issued_at: datetime | None = None      # 예보 발표 시각
    valid_at: datetime | None = None       # 예보 유효 시점 (단일 시각)
    valid_from: datetime | None = None     # 예보 유효 시작 (구간형)
    valid_until: datetime | None = None    # 예보 유효 종료
    observed_at: datetime | None = None    # 관측 시각
    
    # provider 원문 보존
    source_metric_key: str | None = None
    source_metric_name: str | None = None
    metric_name: str | None = None         # 표준 한글 이름 (예: "현재 기온")
    
    # 값
    value_number: Decimal | None = None
    value_text: str | None = None
    unit: str | None = None
    severity: str | None = None            # 특보/지수 등급
    
    normalization_version: str | None = None  # 정규화 규약 버전
    payload: dict = Field(default_factory=dict)   # provider raw
    collected_at: datetime = Field(default_factory=kst_now)
    source_record_key: str | None = None
    
    def identity(self) -> tuple:
        return (self.feature_id, self.provider, self.weather_domain.value,
                self.forecast_style.value, self.metric_key,
                self.issued_at, self.valid_at, self.observed_at)
```

`identity()`가 unique key (`timeline_bucket` 제외).

시각은 모두 KST aware다(ADR-019). naive datetime은 검증 오류다. `issued_at`은 발표 시각, `valid_at`은 예보가 가리키는 한 시각,
`valid_from`·`valid_until`은 구간, `observed_at`은 관측 시각이다.

## 16. 이관된 결정 (구 ADR)

- **`forecast_style` + `timeline_bucket` 두 축 분리** (구 ADR-010에서 결정): provider별
  weather는 원천값 성격(nowcast/observed/index/advisory)과 KMA식 조회 축(ultra_short/
  short/mid)이 직교하므로 한 컬럼에 합치지 않고 두 컬럼으로 분리한다. `timeline_bucket`은
  분류 결과(재계산 가능)이므로 unique key에서 제외한다. 새 provider 추가 시 두 축 매핑을
  §3 표에 정의한다. 정의·표·규칙은 §1~§3 본문 참조.
