"""Force the English interface language on every request the upstream backend receives."""
from __future__ import annotations

import re
from typing import Mapping, Optional

HEADER = b"x-agnes-ui-lang"  # upstream's per-request interface-language header
LANG_RE = re.compile(r"^[a-z]{2,3}(-[A-Za-z]{2,4})?$")


def lang_from_env(env: Mapping[str, str]) -> Optional[str]:
    """ALIACINE_FORCE_UI_LANG: 'en' by default; '', 'off' or '0' disables the override."""
    value = env.get("ALIACINE_FORCE_UI_LANG", "en").strip()
    if value.lower() in ("", "off", "0", "none"):
        return None
    if not LANG_RE.match(value):
        raise ValueError(f"invalid ALIACINE_FORCE_UI_LANG: {value!r}")
    return value


class ForceUiLangMiddleware:
    """Backend messages, progress text and prompts then follow this language, whatever the page sends."""

    def __init__(self, app, lang: str = "en"):
        if not LANG_RE.match(lang):
            raise ValueError("invalid language code")
        self.app, self._value = app, lang.encode("ascii")

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = [(k, v) for k, v in scope.get("headers", []) if k.lower() != HEADER]
            headers.append((HEADER, self._value))
            scope = dict(scope, headers=headers)
        await self.app(scope, receive, send)
