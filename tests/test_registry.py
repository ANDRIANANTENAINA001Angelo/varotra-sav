"""Tests du registre : préfixes, suppression de customer_id, type read/action, validation des arguments."""

from types import SimpleNamespace

from agent.registry import build_registry, tools_for_categories, validate_arguments


def fake_tool(name: str, read_only: bool) -> SimpleNamespace:
    """Imite un tool renvoyé par list_tools() d'un serveur MCP."""
    return SimpleNamespace(
        name=name,
        description="outil de test",
        annotations=SimpleNamespace(read_only_hint=read_only),
        input_schema={
            "type": "object",
            "properties": {"order_id": {"type": "string"}, "customer_id": {"type": "string"}},
            "required": ["order_id", "customer_id"],
        },
    )


REGISTRY = build_registry({"store": [fake_tool("get_order", True), fake_tool("create_claim", False)]})


def test_names_are_prefixed_and_kind_comes_from_annotations() -> None:
    assert REGISTRY["store__get_order"].kind == "read"
    assert REGISTRY["store__create_claim"].kind == "action"
    assert "search_policies" in REGISTRY


def test_customer_id_is_hidden_from_the_llm() -> None:
    parameters = REGISTRY["store__get_order"].schema["function"]["parameters"]
    assert "customer_id" not in parameters["properties"]
    assert parameters["required"] == ["order_id"]
    assert REGISTRY["store__get_order"].needs_customer_id


def test_tools_are_filtered_by_category() -> None:
    names = [tool["function"]["name"] for tool in tools_for_categories(REGISTRY, ["rag"])]
    assert names == ["search_policies"]


def test_argument_validation() -> None:
    info = REGISTRY["store__get_order"]
    assert validate_arguments(info, {"order_id": "VM-1001"}) is None
    assert "manquants" in validate_arguments(info, {})
    assert "inconnus" in validate_arguments(info, {"order_id": "VM-1001", "customer_id": "C002"})
    assert "type" in validate_arguments(info, {"order_id": 42})
