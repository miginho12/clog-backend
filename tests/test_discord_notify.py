"""Discord 가입 알림 단위 테스트 (2026-11-29) — DB·네트워크 없이 실행.

메시지 형식(멘션 차단·마크다운 이스케이프), 전송 실패 시 예외를 밖으로 내지 않는지,
웹훅 미설정이면 아무것도 보내지 않는지 확인한다.
실행: uv run pytest tests/test_discord_notify.py -v
"""

import asyncio
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

import app.infra.discord as discord
from app.infra.discord import build_new_user_message, post_webhook

URL = "https://discord.invalid/api/webhooks/1/secret-token"


def test_message_format() -> None:
    msg = build_new_user_message(nickname="클라이머", provider="kakao", total_users=42)
    assert msg["content"] == "🎉 새 사용자 가입: **클라이머** (카카오) — 총 42명"
    assert msg["allowed_mentions"] == {"parse": []}


def test_message_escapes_markdown_and_blocks_mentions() -> None:
    msg = build_new_user_message(nickname="@everyone **x**_y_", provider="local", total_users=1)
    assert "\\*\\*x\\*\\*\\_y\\_" in msg["content"]
    assert "(이메일)" in msg["content"]
    # 멘션 문자열이 남아도 allowed_mentions 가 비어 있어 실제 호출되지 않는다
    assert msg["allowed_mentions"] == {"parse": []}


def test_unknown_provider_shown_as_is() -> None:
    msg = build_new_user_message(nickname="a", provider="naver", total_users=1)
    assert "(naver)" in msg["content"]


async def test_post_webhook_success_sends_json() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["body"] = request.content
        return httpx.Response(204)

    ok = await post_webhook(URL, {"content": "hi"}, transport=httpx.MockTransport(handler))
    assert ok is True
    assert seen["method"] == "POST"
    assert b'"content"' in seen["body"]


async def test_post_webhook_http_error_returns_false() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(429))
    assert await post_webhook(URL, {"content": "hi"}, transport=transport) is False


async def test_post_webhook_network_error_is_swallowed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    transport = httpx.MockTransport(handler)
    assert await post_webhook(URL, {"content": "hi"}, transport=transport) is False


async def test_notify_noop_without_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        discord, "get_settings", lambda: SimpleNamespace(discord_signup_webhook_url="")
    )
    discord.notify_new_user(nickname="a", provider="local", total_users=1)
    assert not discord._pending


async def test_notify_sends_in_background(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[str, dict[str, Any]]] = []

    async def fake_post(url: str, payload: dict[str, Any]) -> bool:
        sent.append((url, payload))
        return True

    monkeypatch.setattr(
        discord, "get_settings", lambda: SimpleNamespace(discord_signup_webhook_url=URL)
    )
    monkeypatch.setattr(discord, "post_webhook", fake_post)
    discord.notify_new_user(nickname="a", provider="kakao", total_users=3)
    await asyncio.gather(*discord._pending)
    assert len(sent) == 1
    assert sent[0][0] == URL
    assert "총 3명" in sent[0][1]["content"]
    assert not discord._pending
