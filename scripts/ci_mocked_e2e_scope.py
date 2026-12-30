"""CI admin mocked e2e job을 이 PR에서 돌릴지 판정한다.

admin frontend mocked Playwright e2e 전체 suite(``scripts/ci-mocked-e2e.sh``)는 frontend
이미지 빌드와 브라우저 실행이 들어가 화면 검사에서 가장 비싼 job이다. 그 suite가
읽는 것을 하나도 바꾸지 않은 PR(백엔드·문서만 바꾼 PR)에서는 돌리지 않는다.

실행 여부는 ci_scope.py에서 정하고, 건너뛴 이유는 ci.yml의 gate가 확인한다.

변경 경로
    ``pull_request``에서만 변경 경로를 본다. 머지 커밋(``refs/pull/N/merge``)의 첫 부모는
    base tip이라 ``git diff HEAD^1 HEAD``가 PR이 바꾼 경로 전부다(``fetch-depth: 2``).
    ``--no-renames``로 이동의 **원래 경로도** 본다 — rename 감지가 켜져 있으면 새 경로만
    나와, frontend 밖으로 파일을 옮긴 PR이 e2e를 건너뛴다.
    경로 **하나라도** 아래 관련 목록에 들면 ``e2e=true``다. push·판정 실패·빈 목록은
    언제나 ``true``(fail-open — 시험을 더 도는 쪽으로만 틀린다).

``ci_integration_scope.py``와 방향이 반대다 — 그쪽은 "통합 시험이 읽지 않는 경로"의 허용
목록이고, 이쪽은 "mocked e2e가 읽는 경로"의 목록이다. e2e가 읽는 표면이 훨씬 좁고 잘
정의돼 있어서다(frontend 이미지 빌드 입력 + spec + runner). 목록 밖의 입력이 생기면
그 변경은 e2e를 건너뛴다 — ``tests/unit/test_ci_mocked_e2e_scope.py``가 frontend 이미지의
빌드 입력(``docker/frontend.Dockerfile``의 ``COPY``)이 전부 목록 안인지 고정한다.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

#: mocked e2e 결과를 바꿀 수 있는 경로. 하나라도 걸리면 e2e를 돈다.
MOCKED_E2E_RELEVANT = re.compile(
    r"^(?:"
    # spec·runner·manifest·화면 소스·vendor tgz·Playwright config 전부.
    r"packages/kor-travel-map-admin/frontend/"
    # frontend가 workspace로 소비하는 공용 마커 패키지.
    r"|packages/map-marker-react/"
    # frontend 이미지 deps stage가 읽는 workspace manifest.
    r"|packages/kor-travel-map-user-client/package\.json$"
    # admin 화면 타입(`gen:types`)의 원천.
    r"|packages/kor-travel-map-api/openapi\.json$"
    # 루트 npm 입력.
    r"|package\.json$"
    r"|package-lock\.json$"
    r"|\.npmrc$"
    r"|\.nvmrc$"
    # frontend 이미지 빌드 입력.
    r"|\.dockerignore$"
    # runner는 `git archive HEAD`로 빌드 컨텍스트를 만든다 — eol·export-ignore가 바이트를 바꾼다.
    r"|\.gitattributes$"
    r"|docker/frontend\.Dockerfile$"
    r"|docker/install-healthcheck-curl\.sh$"
    r"|scripts/frontend-build-inputs\.mjs$"
    r"|scripts/frontend-source-digest\.mjs$"
    r"|scripts/verify-npm-tree\.mjs$"
    # 실행 환경과 이 판정 자체.
    r"|scripts/ci-mocked-e2e\.sh$"
    r"|scripts/ci_scope\.py$"
    r"|scripts/_common/ci_changed_paths\.py$"
    r"|scripts/ci_mocked_e2e_scope\.py$"
    r"|\.github/workflows/(?:mocked-e2e|ci)\.yml$"
    r")"
)


def e2e_needed(paths: Sequence[str]) -> bool:
    """변경 경로 중 하나라도 관련 목록에 들면 ``True``. 빈 목록도 ``True``다."""

    changed = [path for path in paths if path]
    if not changed:
        return True
    return any(MOCKED_E2E_RELEVANT.match(path) is not None for path in changed)
