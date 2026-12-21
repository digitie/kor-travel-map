# 장소 분류

[Common 장소 분류](https://github.com/digitie/kor-travel-common/blob/dae61aeb842829ba0107a42c097574122fa2cfeb/docs/architecture/category.md)가 8자리 코드, 계층, 이름, 검색 순서, 아이콘의 정본이다. `kortravelmap.category`는 기존 호출자를 위한 호환 경로다.

Map은 같은 분류에서 DB 초기 데이터와 API 응답을 만든다. 저장용 `as_dict()`와 사용자 응답 필드는 용도가 다르다. 이전 역사와 개별 공급자의 매핑 결정은 [이관 전 설계](https://github.com/digitie/kor-travel-map/blob/4cbf0770fea21b97e71168590ce1fda810d7402e/docs/architecture/category.md)에 남겨 둔다.
