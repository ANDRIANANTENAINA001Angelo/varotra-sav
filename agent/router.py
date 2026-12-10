"""Routeur : un petit LLM classe la question via un tool FORCÉ (sortie structurée et traçable)."""

import json
from dataclasses import dataclass, field
from typing import Any

from agent.config import ROUTER_MODEL
from agent.llm import complete
from agent.prompts import ROUTER_PROMPT
from agent.tracing import logger

ROUTES: tuple[str, ...] = ("RAG", "MCP", "HYBRIDE", "HORS_SUJET", "CLARIFICATION")
CATEGORIES: tuple[str, ...] = ("rag", "store", "services")

ROUTE_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "route_question",
        "description": "Classe la question du client et indique les catégories d'outils nécessaires.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "route": {"type": "string", "enum": list(ROUTES)},
                "categories": {"type": "array", "items": {"type": "string", "enum": list(CATEGORIES)}},
                "order_id": {"type": ["string", "null"], "description": "Numéro VM-XXXX mentionné, sinon null."},
                "reason": {"type": "string", "description": "Justification courte du choix (une phrase)."},
                "clarification_question": {
                    "type": ["string", "null"],
                    "description": "Si route = CLARIFICATION : la question à poser au client ; sinon null.",
                },
            },
            "required": ["route", "categories", "order_id", "reason", "clarification_question"],
            "additionalProperties": False,
        },
    },
}


@dataclass
class RouteDecision:
    """Décision du routeur."""

    route: str
    categories: list[str] = field(default_factory=list)
    order_id: str | None = None
    reason: str = ""
    clarification_question: str | None = None
    fallback: bool = False  # True si le routeur a échoué et qu'on a ouvert toutes les catégories


def fallback_decision(reason: str) -> RouteDecision:
    """Repli en cas d'erreur : toutes les catégories (on ne bloque jamais l'utilisateur)."""
    return RouteDecision(route="HYBRIDE", categories=list(CATEGORIES), reason=reason, fallback=True)


async def route_question(question: str, history: list[dict[str, str]]) -> RouteDecision:
    """Classe la question en tenant compte des derniers échanges."""
    messages = [{"role": "system", "content": ROUTER_PROMPT}, *history[-4:], {"role": "user", "content": question}]
    try:
        message = await complete(
            ROUTER_MODEL,
            messages,
            tools=[ROUTE_TOOL],
            tool_choice={"type": "function", "function": {"name": "route_question"}},
        )
        arguments = json.loads(message.tool_calls[0].function.arguments)
        decision = RouteDecision(
            route=arguments["route"],
            categories=[category for category in arguments["categories"] if category in CATEGORIES],
            order_id=arguments.get("order_id"),
            reason=arguments.get("reason", ""),
            clarification_question=arguments.get("clarification_question"),
        )
    except Exception as error:  # réseau, quota, réponse invalide… → repli
        logger.warning("Routeur en échec, repli sur toutes les catégories : %s", error)
        return fallback_decision(f"repli après erreur du routeur : {type(error).__name__}")
    # Cohérence : une route qui appelle l'agent sans catégorie → on ouvre tout plutôt que de bloquer
    if decision.route in ("RAG", "MCP", "HYBRIDE") and not decision.categories:
        decision.categories = list(CATEGORIES)
    return decision
