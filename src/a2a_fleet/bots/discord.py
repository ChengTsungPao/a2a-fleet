"""Discord, send-only, through a channel webhook URL.

Buttons are not offered: Discord delivers button presses only to a registered
application, with Ed25519-signed requests, which is a larger integration than
this template's other platforms. Messages carry a link to the task instead.

Config:
    [notifiers.discord]
    kind = "discord"
    url = "https://discord.com/api/webhooks/..."     # or keep it out of the file:
    secret_env = "DISCORD_WEBHOOK_URL"
"""
from __future__ import annotations

import httpx

from . import Action, ChatBot, register_bot

TEXT_LIMIT = 1900  # Discord allows 2000 characters per message


@register_bot("discord")
class DiscordBot(ChatBot):
    receives = None

    def _url(self) -> str:
        return self.cfg.url or self.secret(self.cfg.secret_env)

    def ready(self) -> bool:
        return bool(self._url())

    def send(self, text: str, link: str | None, actions: list[Action]) -> None:
        content = text[:TEXT_LIMIT] + (f"\n{link}" if link else "")
        httpx.post(self._url(), json={"content": content}, timeout=15).raise_for_status()
