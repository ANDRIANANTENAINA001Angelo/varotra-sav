"""Journalisation structurée en JSON Lines : une ligne par événement dans `logs/`.

Événements utilisés : question, route_predite, tool_call, tool_result, erreur,
injection_suspectee, reponse, route_reelle, ingestion.
"""

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

from agent.config import LOGS_DIR

# Logger technique : toujours sur stderr (stdout est réservé au protocole MCP stdio)
logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("varotra")


def log_event(event: str, session_id: str | None = None, duration_ms: float | None = None, **data: Any) -> None:
    """Ajoute un événement au fichier JSONL du jour. Ne lève jamais d'exception."""
    record: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "session_id": session_id,
        "event": event,
    }
    if duration_ms is not None:
        record["duration_ms"] = round(duration_ms, 1)
    record.update(data)
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        log_file = LOGS_DIR / f"events_{datetime.now(timezone.utc):%Y-%m-%d}.jsonl"
        with log_file.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    except OSError as error:  # un problème de log ne doit jamais casser l'agent
        logger.warning("Impossible d'écrire le log : %s", error)
