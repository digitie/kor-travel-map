## 2026-12-22 — Python 기준을 3.12 하나로 통일

- 소유자 지시: "3.12 기반으로 모두 바꾸고 그게 완료되면 3.14로 이전." Map의 1단계다.
- CI pytest를 3.11·3.12·3.13 세 번에서 운영 이미지와 같은 3.12 한 번으로 줄이고, 3.13에서만 돌던 통합 시험·coverage 합산·fixture replay·lint·OpenAPI를 3.12로 옮겼다. 빠진 단계는 없다.
- `requires-python`·ruff·mypy·문서를 3.12로 맞추고, workflow·정적 검사·운영 Dockerfile의 Python이 갈리면 실패하는 시험을 더했다.
- **계약 불일치를 고쳤다**: FastAPI가 채우는 422 문구가 3.12까지는 "Unprocessable Entity", 3.13부터는 "Unprocessable Content"다. drift 검사가 3.13에서 돌아, 3.12인 운영 API가 관리자 경로 7곳에서 계약과 다른 문구를 내보내는 것을 못 봤다. 이제 버전과 무관하게 계약 문구로 맞춘다. 계약 파일은 바뀌지 않는다.
- ruff가 3.12에서 요구하는 제네릭 문법을 적용했다. 별칭은 `type` 문 대신 일반 대입으로 두었다. `type` 문은 실행 때 값이 달라져 `get_args`와 OpenAPI에 영향을 줄 수 있다.
- 다음: `protect-main` ruleset에서 `pytest (Python 3.11)`·`pytest (Python 3.13)`을 뺀 뒤 병합한다. 3.14 이전은 별도 PR이다.
