"""Registre unique des tools : tools MCP des 2 serveurs + tool local search_policies.

Pour chaque tool on retient : nom préfixé par le serveur (store__get_order), catégorie,
type read/action (d'après l'annotation MCP readOnlyHint) et le schéma présenté au LLM,
SANS le paramètre customer_id (injecté par l'orchestrateur depuis la session).
"""

import copy
from dataclasses import dataclass
from typing import Any

from agent.rag.retrieve import SEARCH_POLICIES_TOOL

INJECTED_PARAMETER: str = "customer_id"
LOCAL_SERVER: str = "local"


@dataclass
class ToolInfo:
    """Description d'un tool dans le registre."""

    name: str  # nom vu par le LLM (préfixé)
    server: str  # "store", "services" ou "local"
    original_name: str  # nom côté serveur MCP
    category: str  # "rag", "store" ou "services"
    kind: str  # "read" ou "action"
    needs_customer_id: bool
    schema: dict[str, Any]  # format « function » d'OpenAI


def mcp_tool_to_info(server: str, tool: Any) -> ToolInfo:
    """Convertit un tool MCP (list_tools) en entrée du registre."""
    parameters = copy.deepcopy(tool.input_schema or {"type": "object", "properties": {}})
    properties: dict[str, Any] = parameters.get("properties", {})
    needs_customer_id = INJECTED_PARAMETER in properties
    properties.pop(INJECTED_PARAMETER, None)
    parameters["required"] = [name for name in parameters.get("required", []) if name != INJECTED_PARAMETER]
    parameters.pop("title", None)
    read_only = bool(tool.annotations and tool.annotations.read_only_hint)
    name = f"{server}__{tool.name}"
    return ToolInfo(
        name=name,
        server=server,
        original_name=tool.name,
        category=server,  # un serveur = une catégorie
        kind="read" if read_only else "action",
        needs_customer_id=needs_customer_id,
        schema={
            "type": "function",
            "function": {"name": name, "description": tool.description or "", "parameters": parameters},
        },
    )


def build_registry(mcp_tools: dict[str, list[Any]]) -> dict[str, ToolInfo]:
    """Construit le registre à partir des tools de chaque serveur, plus le tool RAG local."""
    registry: dict[str, ToolInfo] = {
        "search_policies": ToolInfo(
            name="search_policies",
            server=LOCAL_SERVER,
            original_name="search_policies",
            category="rag",
            kind="read",
            needs_customer_id=False,
            schema=SEARCH_POLICIES_TOOL,
        )
    }
    for server, tools in mcp_tools.items():
        for tool in tools:
            info = mcp_tool_to_info(server, tool)
            registry[info.name] = info
    return registry


def tools_for_categories(registry: dict[str, ToolInfo], categories: list[str]) -> list[dict[str, Any]]:
    """Schémas des seuls tools autorisés par le routeur (moins de choix → moins d'erreurs)."""
    return [info.schema for info in registry.values() if info.category in categories]


def validate_arguments(info: ToolInfo, arguments: Any) -> str | None:
    """Validation légère des arguments d'après le schéma ; renvoie un message d'erreur ou None."""
    if not isinstance(arguments, dict):
        return "les arguments doivent être un objet JSON"
    parameters = info.schema["function"]["parameters"]
    properties: dict[str, Any] = parameters.get("properties", {})
    missing = [name for name in parameters.get("required", []) if name not in arguments]
    if missing:
        return f"arguments manquants : {', '.join(missing)}"
    unknown = [name for name in arguments if name not in properties]
    if unknown:
        return f"arguments inconnus : {', '.join(unknown)}"
    for name, value in arguments.items():
        if not _matches_type(value, properties[name]):
            return f"type invalide pour {name}"
    return None


def _matches_type(value: Any, schema: dict[str, Any]) -> bool:
    """Vérifie le type JSON d'une valeur (gère `anyOf` produit par pydantic pour les Optional)."""
    if "anyOf" in schema:
        return any(_matches_type(value, option) for option in schema["anyOf"])
    expected = schema.get("type")
    checks = {
        "string": lambda v: isinstance(v, str),
        "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
        "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
        "boolean": lambda v: isinstance(v, bool),
        "null": lambda v: v is None,
        "array": lambda v: isinstance(v, list),
        "object": lambda v: isinstance(v, dict),
    }
    if expected is None:
        return True
    if isinstance(expected, list):
        return any(checks.get(kind, lambda v: True)(value) for kind in expected)
    return checks.get(expected, lambda v: True)(value)
