"""Telegram. Receives by long-polling, so it needs no public address.

Telegram allows one poller per bot: give each node its own bot, or turn
`approve` on for a single node.
"""
from __future__ import annotations

from typing import Any

import httpx

from . import Action, ChatBot, Incoming, register_bot

API = "https://api.telegram.org/bot{token}/{method}"
POLL_S = 25


@register_bot("telegram")
class TelegramBot(ChatBot):
    receives = "poll"
    _offset = 0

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
                chat = (query.get("message") or {}).get("chat", {}).get("id", "")
                events.append(Incoming(sender=str(chat), press=str(query.get("data", "")), raw=query))
            elif (message := update.get("message")) and message.get("text"):
                events.append(Incoming(sender=str(message.get("chat", {}).get("id", "")), text=message["text"], raw=message))
        return events

    def reply(self, incoming: Incoming, text: str) -> None:
        if incoming.press is None:
            return self._call("sendMessage", chat_id=incoming.sender, text=text)
        self._call("answerCallbackQuery", callback_query_id=incoming.raw.get("id"), text=text)
        message = incoming.raw.get("message") or {}
        if message.get("message_id") and incoming.sender in self.allowed:
            # take the buttons away so the message shows it is settled
            self._call("editMessageReplyMarkup", chat_id=incoming.sender, message_id=message["message_id"],
                       reply_markup={"inline_keyboard": []})
