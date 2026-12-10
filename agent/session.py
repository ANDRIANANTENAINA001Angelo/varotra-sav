"""Session de conversation : client connecté, historique et action en attente de confirmation."""

import uuid
from dataclasses import dataclass, field
from typing import Any

from agent.config import HISTORY_MAX_MESSAGES


@dataclass
class Session:
    """État d'une conversation. `customer_id` vient de l'authentification (simulée), jamais du LLM."""

    customer_id: str
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    history: list[dict[str, str]] = field(default_factory=list)
    pending_action: dict[str, Any] | None = None

    def add_exchange(self, question: str, answer: str) -> None:
        """Mémorise la question et la réponse finale (pas les appels d'outils) et borne l'historique."""
        self.history.append({"role": "user", "content": question})
        self.history.append({"role": "assistant", "content": answer})
        self.history = self.history[-HISTORY_MAX_MESSAGES:]
