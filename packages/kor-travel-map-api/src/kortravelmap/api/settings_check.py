"""API 설정을 읽어 보고, 문제가 있으면 환경 변수 이름과 사유만 알린다. 값은 내지 않는다.

``docker/api-entrypoint.sh``가 migration보다 먼저 돌린다. 배포하기 전에는 새 이미지에서
같은 설정으로 ``python -m kortravelmap.api.settings_check``를 돌려 미리 본다.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence

from pydantic import AliasChoices, ValidationError
from pydantic_settings import SettingsError

from kortravelmap.api.settings import (
    ApiSettings,
    CacheTargetServicePrincipalSetting,
    OpsTimelinePeer,
)

__all__ = ["main", "setting_problems"]

#: JSON 설정 안에서 이름을 내도 되는 필드. 여기 없는 이름은 운영자가 잘못 적은 글자다.
_NESTED_FIELDS = frozenset(CacheTargetServicePrincipalSetting.model_fields) | frozenset(
    OpsTimelinePeer.model_fields
)


def _env_names() -> dict[str, str]:
    """pydantic이 오류 위치로 쓰는 이름(필드 이름이나 alias)에서 환경 변수 이름을 찾는다."""

    names: dict[str, str] = {}
    prefix = ApiSettings.model_config.get("env_prefix", "")
    for field_name, field in ApiSettings.model_fields.items():
        alias = field.validation_alias
        if isinstance(alias, AliasChoices):
            aliases = [choice for choice in alias.choices if isinstance(choice, str)]
        else:
            aliases = [alias] if isinstance(alias, str) else []
        env_name = (aliases[0] if aliases else f"{prefix}{field_name}").upper()
        names.update(dict.fromkeys((field_name, *map(str.lower, aliases)), env_name))
    return names


def _line(location: Sequence[int | str], reason: str) -> str:
    if not location:
        # 여러 설정을 함께 본 검사다. 사유에 환경 변수 이름이 들어 있다.
        return reason
    name = _env_names().get(str(location[0]).lower(), "이름을 알 수 없는 설정")
    inside = "".join(
        f"[{part}]" if isinstance(part, int) else f".{part}"
        for part in location[1:]
        if isinstance(part, int) or part in _NESTED_FIELDS
    )
    return f"{name}{inside}: {reason}"


def setting_problems() -> list[str]:
    """설정을 한 번 읽는다. 문제가 없으면 빈 목록이다."""

    try:
        ApiSettings()
    except ValidationError as exc:
        errors = exc.errors(include_url=False, include_context=False, include_input=False)
        return [_line(error["loc"], error["msg"].removeprefix("Value error, ")) for error in errors]
    except SettingsError as exc:
        # 문구에는 필드 이름만 있고 설정한 값은 __cause__에 있다.
        found = [env for name, env in _env_names().items() if f'"{name}"' in str(exc)]
        return [f"{(found or ['이름을 알 수 없는 설정'])[0]}: JSON으로 읽을 수 없다"]
    except (TypeError, ValueError) as exc:
        return [f"설정을 읽지 못했다({type(exc).__name__})"]
    return []


def main() -> int:
    problems = setting_problems()
    if not problems:
        print("API runtime settings are valid")
        return 0
    print("API runtime settings credential preflight failed", file=sys.stderr)
    for problem in problems:
        print(f"  - {problem}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
