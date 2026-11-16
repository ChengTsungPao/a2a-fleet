"""Telegram. Receives by long-polling, so it needs no public address.

Telegram allows one poller per bot: give each node its own bot, or turn
`approve` on for a single node.

The allow-list holds *user* ids (who pressed or typed), not chat ids: in a
group every member writes to the same chat. Without `allow`, a private chat
(a positive chat id, which is the user's own id) allows that user; a group or
channel allows nobody until `allow` lists people.
"""
from __future__ import annotations

from typing import Any

import httpx

from . import Action, ChatBot, Incoming, log, register_bot

API = "https://api.telegram.org/bot{token}/{method}"
POLL_S = 25


@register_bot("telegram")
class TelegramBot(ChatBot):
    receives = "poll"
    _offset = 0

    def __init__(self, service, name, cfg):
        super().__init__(service, name, cfg)
        if not cfg.allow:
            chat = str(cfg.chat_id or "")
            self.allowed = {chat} if chat.isdigit() else set()
            if chat and not chat.isdigit():
                log.warning("telegram bot %s: chat %s is a group or channel; set `allow` to the user ids "
                            "that may approve and run tasks (nobody may until then)", name, chat)

    def _call(self, method: str, http_timeout: float = 15, **payload: Any) -> Any:
        url = API.format(token=self.secret(self.cfg.bot_token_env), method=method)
        r = httpx.post(url, json=payload, timeout=http_timeout)
        r.raise_for_status()
        return r.json().get("result")

    def send(self, text: str, link: str | None, actions: list[Action]) -> None:
        buttons = [{"text": a.label, "callback_data": a.data} for a in actions]
        rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]  # two per row
        if link:
            rows.append([{"text": "Open", "url": link}])
        self._call("sendMessage", chat_id=self.cfg.chat_id, text=text,
                   **({"reply_markup": {"inline_keyboard": rows}} if rows else {}))

    def fetch(self) -> list[Incoming]:
        updates = self._call("getUpdates", http_timeout=POLL_S + 10, offset=self._offset, timeout=POLL_S,
                             allowed_updates=["callback_query", "message"]) or []
        events = []
        for update in updates:
            self._offset = max(self._offset, update.get("update_id", 0) + 1)
            if query := update.get("callback_query"):
                user = (query.get("from") or {}).get("id", "")
                events.append(Incoming(sender=str(user), press=str(query.get("data", "")), raw=query))
            elif (message := update.get("message")) and message.get("text"):
                user = (message.get("from") or {}).get("id", "")
                events.append(Incoming(sender=str(user), text=message["text"], raw=message))
        return events

    def reply(self, incoming: Incoming, text: str) -> None:
        if incoming.press is None:  # answer in the chat the text came from
            return self._call("sendMessage", chat_id=(incoming.raw.get("chat") or {}).get("id"), text=text)
        self._call("answerCallbackQuery", callback_query_id=incoming.raw.get("id"), text=text)
        message = incoming.raw.get("message") or {}
        chat = (message.get("chat") or {}).get("id")
        if message.get("message_id") and chat is not None and incoming.sender in self.allowed:
            # take the buttons away so the message shows it is settled
            self._call("editMessageReplyMarkup", chat_id=chat, message_id=message["message_id"],
                       reply_markup={"inline_keyboard": []})
