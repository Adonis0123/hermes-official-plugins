"""A non-Feishu ``message_id`` must never become a reply target.

A turn admitted from a local surface (Desktop / CLI) into a Feishu-keyed session carries its
admission id as ``message_id`` — 32 hex characters, not ``om_…``. Similarly, a card button click is
routed as a synthetic event whose ``message_id`` is the callback token (``c-…``, kept for dedup),
and the gateway hands that id back as ``reply_to``. Passing either to the reply API makes Feishu
reject the send with 99992354 ("The request you send is not a valid {open_message_id}"), losing the
prompt or click confirmation on both the stream-card and the post/text paths.
"""

from __future__ import annotations

import asyncio
import collections
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from tests.test_feishu import _clean_env

_LOCAL_ADMISSION_ID = "502c115f" * 4  # 32 hex chars, exactly what a local surface stamps
_CARD_TOKEN = "c-1bd2cb2f0a7e4c55"


class TestReplyTargetIsAFeishuMessageId(unittest.TestCase):
    def _adapter(self):
        from gateway.config import PlatformConfig
        from feishu_plugin.adapter import FeishuAdapter

        return FeishuAdapter(PlatformConfig())

    def _capture(self, adapter):
        captured: dict = {}

        class _MessageAPI:
            def reply(self, request):
                captured["kind"] = "reply"
                captured["request"] = request
                return SimpleNamespace(success=lambda: True, data=SimpleNamespace(message_id="om_new"))

            def create(self, request):
                captured["kind"] = "create"
                captured["request"] = request
                return SimpleNamespace(success=lambda: True, data=SimpleNamespace(message_id="om_new"))

        adapter._client = SimpleNamespace(im=SimpleNamespace(v1=SimpleNamespace(message=_MessageAPI())))
        return captured

    @_clean_env()
    def test_local_admission_id_is_not_used_as_reply_target(self):
        adapter = self._adapter()
        captured = self._capture(adapter)

        with patch("feishu_plugin.adapter.asyncio.to_thread", side_effect=lambda fn, *a, **kw: fn(*a, **kw)):
            result = asyncio.run(
                adapter._send_raw_message(
                    chat_id="oc_chat",
                    msg_type="text",
                    payload='{"text": "hello"}',
                    reply_to=_LOCAL_ADMISSION_ID,
                    metadata=None,
                )
            )

        self.assertTrue(adapter._response_succeeded(result))
        self.assertEqual(captured["kind"], "create", "a non-om_ anchor must fall back to a plain create")

    @_clean_env()
    def test_real_message_id_still_quotes(self):
        adapter = self._adapter()
        captured = self._capture(adapter)

        with patch("feishu_plugin.adapter.asyncio.to_thread", side_effect=lambda fn, *a, **kw: fn(*a, **kw)):
            asyncio.run(
                adapter._send_raw_message(
                    chat_id="oc_chat",
                    msg_type="text",
                    payload='{"text": "hello"}',
                    reply_to="om_real_parent",
                    metadata=None,
                )
            )

        self.assertEqual(captured["kind"], "reply", "a real om_ id must still be quoted")

    @_clean_env()
    def test_bad_anchor_in_a_topic_stays_in_the_topic(self):
        """Dropping the anchor must not let a topic reply escape to the parent chat.

        The anchor actually used is what matters: the bad id must be replaced by a real message
        inside the topic before any request is sent, not after a rejected 99992354 round trip.
        """
        adapter = self._adapter()
        captured = self._capture(adapter)
        adapter._thread_anchors = collections.OrderedDict()
        adapter._fetch_last_message_in_thread = AsyncMock(return_value="om_thread_message")

        with patch("feishu_plugin.adapter.asyncio.to_thread", side_effect=lambda fn, *a, **kw: fn(*a, **kw)):
            asyncio.run(
                adapter._feishu_send_with_retry(
                    chat_id="oc_chat",
                    msg_type="text",
                    payload='{"text": "hello"}',
                    reply_to=_LOCAL_ADMISSION_ID,
                    metadata={"thread_id": "omt_topic", "reply_to_message_id": _LOCAL_ADMISSION_ID},
                )
            )

        self.assertEqual(captured["kind"], "reply")
        self.assertEqual(
            captured["request"].message_id, "om_thread_message",
            "the reply must be anchored on a real message in the topic, not the local admission id",
        )
        self.assertTrue(
            captured["request"].request_body.reply_in_thread,
            "a topic send must stay a threaded reply",
        )


@pytest.fixture
def feishu():
    """A real adapter over a fake Feishu that, like the API, only replies to ``om_`` ids."""
    from gateway.config import PlatformConfig
    from feishu_plugin.adapter import FeishuAdapter

    replies, creates = [], []

    async def _reply(request):
        replies.append(request)
        if not str(request.message_id).startswith("om_"):
            return SimpleNamespace(success=lambda: False, code=99992354, msg="not a valid {open_message_id}")
        return SimpleNamespace(success=lambda: True, data=SimpleNamespace(message_id="om_reply"))

    async def _create(request):
        creates.append(request)
        return SimpleNamespace(success=lambda: True, data=SimpleNamespace(message_id="om_new"))

    async def _run_blocking(fn, *args, **kwargs):
        return await fn(*args, **kwargs)

    adapter = FeishuAdapter(PlatformConfig())
    adapter._client = SimpleNamespace(
        im=SimpleNamespace(v1=SimpleNamespace(message=SimpleNamespace(reply=_reply, create=_create))),
    )
    with patch.object(adapter, "_run_blocking", _run_blocking), patch.object(
        FeishuAdapter, "_build_reply_message_body", staticmethod(lambda **kwargs: SimpleNamespace(**kwargs)),
    ), patch.object(
        FeishuAdapter, "_build_reply_message_request",
        staticmethod(lambda message_id, body: SimpleNamespace(message_id=message_id, request_body=body)),
    ), patch.object(
        FeishuAdapter, "_build_create_message_body", staticmethod(lambda **kwargs: SimpleNamespace(**kwargs)),
    ), patch.object(
        FeishuAdapter, "_build_create_message_request",
        staticmethod(lambda receive_id_type, request_body: SimpleNamespace(
            receive_id_type=receive_id_type, request_body=request_body)),
    ):
        yield adapter, replies, creates


def test_card_click_confirmation_is_posted_to_the_chat(feishu):
    adapter, replies, creates = feishu

    result = asyncio.run(adapter.send("oc_group", "#25 已标记完成。", reply_to=_CARD_TOKEN))

    assert result.success and result.message_id == "om_new"
    assert replies == []
    assert [(c.receive_id_type, c.request_body.receive_id) for c in creates] == [("chat_id", "oc_group")]

    # A real message id in the metadata is still the anchor: the click token only drops itself.
    result = asyncio.run(adapter.send(
        "oc_group", "#26 已标记完成。", reply_to=_CARD_TOKEN, metadata={"thread_id": "om_root"},
    ))

    assert result.success and result.message_id == "om_reply"
    assert [r.message_id for r in replies] == ["om_root"]
    assert len(creates) == 1


def test_card_click_confirmation_stream_card_is_posted_to_the_chat(feishu):
    adapter, replies, creates = feishu
    adapter._client.cardkit = object()
    adapter._stream_card_enabled = True
    adapter._create_stream_card_entity = AsyncMock(return_value="card_1")
    adapter._stream_card_content = AsyncMock(return_value=True)
    adapter._set_stream_card_mode = AsyncMock(return_value=True)
    adapter._apply_native_tables = AsyncMock()

    result = asyncio.run(adapter.send("oc_group", "#25 已标记完成。", reply_to=_CARD_TOKEN))

    assert result.success and result.message_id == "card:card_1"
    assert replies == []
    assert [(c.receive_id_type, c.request_body.receive_id, c.request_body.msg_type) for c in creates] == [
        ("chat_id", "oc_group", "interactive"),
    ]


def test_inline_plugin_card_click_reply_is_posted_to_the_chat(feishu, monkeypatch):
    """A plugin card click dispatched inline (busy chat or not) still delivers its reply, posted
    to the chat rather than replying to the callback token."""
    from hermes_cli import plugins as plugins_mod

    adapter, replies, creates = feishu
    monkeypatch.setattr(plugins_mod, "get_plugin_command_handler", lambda name: object() if name == "card" else None)
    adapter._allowed_group_users = frozenset({"ou_user1"})
    adapter.set_message_handler(AsyncMock(return_value="#25 已标记完成。"))
    data = SimpleNamespace(event=SimpleNamespace(
        token=_CARD_TOKEN, context=SimpleNamespace(open_chat_id="oc_group"),
        operator=SimpleNamespace(open_id="ou_user1"), action=SimpleNamespace(tag="button", value={"wa": "done"}),
    ))
    with patch.object(adapter, "_resolve_sender_profile", AsyncMock(
            return_value={"user_id": "ou_user1", "user_name": "Dave", "user_id_alt": None})), \
            patch.object(adapter, "get_chat_info", AsyncMock(return_value={"name": "Group"})):
        asyncio.run(adapter._handle_card_action_event(data))

    event = adapter._message_handler.await_args.args[0]
    assert event.message_id == _CARD_TOKEN and event._hermes_plugin_command_inline is True
    assert replies == []
    assert [(c.receive_id_type, c.request_body.receive_id) for c in creates] == [("chat_id", "oc_group")]


if __name__ == "__main__":
    unittest.main()
