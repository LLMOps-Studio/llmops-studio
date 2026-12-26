"""The request body that each chat product expects."""

from typing import Any, ClassVar


class MessageFormat:
    TEAMS: ClassVar[tuple[str, ...]] = (
        ".webhook.office.com",
        ".logic.azure.com",
        ".api.powerplatform.com",
    )

    @classmethod
    def body(cls, host: str, text: str) -> dict[str, Any]:
        name = host.split(":")[0]
        if name in ("discord.com", "discordapp.com"):
            return {"content": text[:2000]}
        if name.endswith(cls.TEAMS):
            card = {
                "type": "AdaptiveCard",
                "version": "1.4",
                "body": [{"type": "TextBlock", "text": text, "wrap": True}],
            }
            return {
                "type": "message",
                "attachments": [
                    {
                        "contentType": "application/vnd.microsoft.card.adaptive",
                        "content": card,
                    }
                ],
            }
        # Slack, Mattermost, Rocket.Chat and most others.
        return {"text": text}
