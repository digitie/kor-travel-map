# 공식 여행 목록과 장소 연결

2026년 12월 16일 운영 Map의 27개 공개 목록을 대조했다. 공식 항목 987건을 복합 장소별로 나눈 1,116행이다.
기존 공개 장소에 1,041행을 연결하고 공식 위치로 장소 75곳을 등록한 뒤 모든 행의 UUID를 다시 확인했다.
2026년 12월 23일에 숲·산 장소 46행을 뺐다. 휴양림, 수목원, 산 같은 이 장소는 kor-travel-forest가 같은 목록으로 제공한다.
아래 표는 뺀 뒤의 수다. 황매산수목원과 영월동서강정원(연당원)은 이 목록에 남는다.

같은 장소가 여러 해, 코스, 하위 경로에 있으면 소속을 각각 남긴다. 지도 조회는 장소별로 묶는다.

| 목록 | 범위 | 공식 항목 | 연결 행 |
|---|---|---:|---:|
| 한국관광 100선 | 2013–2014부터 2025–2026까지 7회 | 681 | 810 |
| 국가유산 방문자 여권 1 | 10개 길과 플러스 거점 | 84 | 84 |
| 국가유산 방문자 여권 2 | 근대유산의 길 9곳, 천연동굴의 길 8곳과 플러스 만장굴, 한반도 공룡의 길 7곳 | 25 | 25 |
| 등대 스탬프투어 | 시즌 1–6의 등대와 해양 전시관 | 105 | 105 |
| 수목원·정원 스탬프투어 | 2026년 아름다운 동행 | 46 | 46 |
| 우수 웰니스 관광지 | 2027년 특화형 23곳과 일상형 65곳 | 88 | 0 |

## 출처와 판정

- 한국관광 100선은 문화체육관광부 발표 목록의 선정 단위를 유지한다. 첫 회는 [최초 99곳](https://www.mcst.go.kr/site/s_notice/press/pressView.jsp?pSeq=12281)에 [부산 태종대](https://www.newswire.co.kr/newsRead.php?no=661648)를 더했다. 다른 회차의 발표 자료와 파일별 검증값은 manifest.json에 있다.
- [국가유산 방문 캠페인](https://www.kh.or.kr/visit/kor/html/static/10way.do?key=2608070001)의 각 길은 metadata_json.course_url에, 방문자 안내 위치는 position_source에 남긴다. 플러스 거점은 is_plus_spot으로 구분한다. 대표 위치와 도장함의 위치가 다를 수 있다.
- [한국수목원정원관리원](https://www.koagi.or.kr/www/user/bbs/BD_selectBbs.do?q_bbsDocNo=A00000000604421koagi&q_bbsSn=1001) 참여 기관은 원래 이름을 보존한다. 연당원은 [영월군 안내](https://www.yw.go.kr/garden/yeondang/tour)의 도로명 주소를 확인했다.
- [등대 스탬프투어](https://www.lighthouse-museum.or.kr/sea/passport)의 행별 기존 좌표·육지 탐색·주소 판정은 lighthouse-stamp-tour.provenance.json에 있다. 북촌리 등명대는 등록문화유산 지번 1363-1을 정지오코딩했다. 문서 자체의 좌표와 구별하려고 해당 좌표는 location-evidence.csv에만 기록했다.
- 넓은 권역, 길, 철도 상품 등 하나의 점으로 표시하기 어려운 곳은 방문 가능한 대표 거점이나 코스를 연결했다. 예컨대 영천 별빛마을은 영천보현산천문과학관, 백두대간 협곡열차는 분천역, 부산 원도심 스토리투어는 영도대교다. metadata_json의 feature_match_confidence가 representative이면 matched_name으로 실제 거점을 확인한다. 선정 당시와 현재의 영업·행사·도장 운영 여부가 다를 수 있다.
- [우수 웰니스 관광지 88선](https://www.mcst.go.kr/site/s_notice/press/pressView.jsp?pSeq=22953)은 2026년 12월 31일 보도자료의 붙임 표를 그대로 옮겼다(공공누리 제1유형). 아직 장소에 연결하지 않았다. 관리 화면에서 가져온 뒤 이름과 시군구를 보고 연결한다. 숲체원, 치유의 숲, 수목원은 kor-travel-forest가 맡는 장소라 Map에는 연결할 곳이 없을 수 있다.

## 가져오기와 재검증

manifest.json에서 kind가 official_seed인 파일만 관리 화면의 CSV 가져오기에 쓴다. UTF-8, 쉼표 구분이며 template.csv가 헤더다.
collection_key, source_item_key, source_component_key의 조합이 한 행이다. 공식 항목은 앞 두 열로 센다. item_title은 복합 선정명, place_name은 구성 장소다.
등대 CSV는 같은 이름의 provenance.json도 함께 제출한다. CSV 바이트의 SHA-256과 순서까지 일치해야 한다.
location-evidence.csv는 신규 장소의 원위치 근거다. 도장 수령이나 출입이 가능하다는 의미는 없다.

다른 설치의 장소 식별자는 다를 수 있다. 공급자와 데이터셋을 먼저 등록하고 공개 주제와 출처의 이름·주소를 일치시킨다.
미리보기에서 기존 연결과 삭제 예정 건을 확인한 뒤 계획의 ETag로 확정한다. 이미 연결된 행에 수동 생성 열을 덧붙이지 않는다.
2026년 7월의 f_ 형식 ID와 당시 판정은 이전 커밋에 보존한다.
