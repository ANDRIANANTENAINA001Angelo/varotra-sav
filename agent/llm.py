"""Appels au LLM (SDK officiel OpenAI, API Chat Completions avec tool calling)."""

from functools import lru_cache
from typing import Any

from openai import AsyncOpenAI

from agent.config import LLM_TIMEOUT_SECONDS, OPENAI_API_KEY, REASONING_EFFORT


@lru_cache(maxsize=1)
def get_client() -> AsyncOpenAI:
    """Client OpenAI unique (réutilise les connexions HTTP)."""
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY absente du fichier .env")
    return AsyncOpenAI(api_key=OPENAI_API_KEY, timeout=LLM_TIMEOUT_SECONDS, max_retries=1)


def is_reasoning_model(model: str) -> bool:
    """Les modèles GPT-5 raisonnent : pas de température, mais un niveau d'effort de raisonnement."""
    return model.startswith(("gpt-5", "o1", "o3", "o4"))


async def complete(
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    tool_choice: str | dict[str, Any] | None = None,
) -> Any:
    """Appelle le modèle et renvoie le message de réponse (texte et/ou tool_calls)."""
    options: dict[str, Any] = {"model": model, "messages": messages}
    if tools:
        options["tools"] = tools
        options["tool_choice"] = tool_choice or "auto"
    if is_reasoning_model(model):
        options["reasoning_effort"] = REASONING_EFFORT
    else:
        options["temperature"] = 0
    response = await get_client().chat.completions.create(**options)
    return response.choices[0].message
