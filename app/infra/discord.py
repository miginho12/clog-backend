"""Discord 웹훅 알림 (2026-11-29) — 새 사용자 가입을 운영자 채널로 알린다.

- 웹훅 URL(settings.discord_signup_webhook_url)이 비어 있으면 아무것도 안 한다 → dev 는 꺼짐.
- 요청 응답을 늦추지 않게 백그라운드 태스크로 보내고, 실패해도 가입 흐름엔 영향이 없다(로그만).
- 닉네임은 사용자 입력이라 멘션(@everyone 등)을 막고 마크다운 문자를 이스케이프한다.
- 웹훅 URL 자체가 비밀(토큰 포함)이다. httpx 예외 메시지엔 URL 이 들어가므로 예외 종류만 남긴다.
"""

import asyncio
import re
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_TIMEOUT = httpx.Timeout(5.0)
_PROVIDER_LABEL = {"local": "이메일", "kakao": "카카오", "google": "구글", "apple": "애플"}
_MARKDOWN = re.compile(r"([\\*_~`|>#\[\]()-])")

# create_task 결과를 잡아 두지 않으면 끝나기 전에 GC 될 수 있다 (asyncio 문서 권고)
_pending: set[asyncio.Task[bool]] = set()


def _escape(text: str) -> str:
    return _MARKDOWN.sub(r"\\\1", text)


def build_new_user_message(*, nickname: str, provider: str, total_users: int) -> dict[str, Any]:
    label = _PROVIDER_LABEL.get(provider, provider)
    return {
        "content": f"🎉 새 사용자 가입: **{_escape(nickname)}** ({label}) — 총 {total_users}명",
        "allowed_mentions": {"parse": []},
    }


async def post_webhook(
    url: str, payload: dict[str, Any], *, transport: httpx.AsyncBaseTransport | None = None
) -> bool:
    """웹훅 POST. 성공 여부만 돌려주고 예외는 밖으로 내지 않는다 (transport 는 테스트용)."""
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, transport=transport) as client:
            res = await client.post(url, json=payload)
    except Exception as e:  # noqa: BLE001 — 알림 실패가 태스크 밖으로 새면 안 된다
        logger.warning("discord_webhook_error", error_type=type(e).__name__)
        return False
    if res.status_code >= 300:
        logger.warning("discord_webhook_failed", status=res.status_code)
        return False
    return True


def notify_new_user(*, nickname: str, provider: str, total_users: int) -> None:
    """가입 알림을 백그라운드로 보낸다. 웹훅 미설정이면 no-op."""
    url = get_settings().discord_signup_webhook_url
    if not url:
        return
    payload = build_new_user_message(nickname=nickname, provider=provider, total_users=total_users)
    task = asyncio.create_task(post_webhook(url, payload))
    _pending.add(task)
    task.add_done_callback(_pending.discard)
