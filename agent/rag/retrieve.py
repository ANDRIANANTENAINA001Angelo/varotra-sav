"""Recherche dans le corpus : top-k par similarité cosinus, puis filtrage par un seuil calibré.

C'est le tool local `search_policies` de l'orchestrateur (pas derrière MCP : appel direct en mémoire).
"""

from typing import Any

from agent.config import RETRIEVAL_TOP_K, SIMILARITY_THRESHOLD
from agent.rag.index import get_collection, get_embedder

NO_RESULT_MESSAGE: str = "Aucune information pertinente dans le corpus pour cette question."

# Schéma du tool exposé au LLM (format « function calling » d'OpenAI)
SEARCH_POLICIES_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "search_policies",
        "description": (
            "Recherche dans les politiques officielles de Varotra Mahomby (retours, remboursements, "
            "livraison internationale, réclamations, FAQ SAV). Renvoie des extraits avec leur source "
            "et un score de similarité. À utiliser pour toute question sur les règles, délais, "
            "pourcentages, conditions ou procédures. Si aucun extrait n'est renvoyé, l'information "
            "n'est pas dans le corpus. Pose une question courte et ciblée sur UN sujet (ex. « délai pour "
            "retourner un article », « frais de livraison remboursés ») ; fais plusieurs recherches si besoin."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Question courte en français (5 à 12 mots), sans le nom de l'entreprise."}
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
}


def embed_query(text: str) -> list[float]:
    """Embedding d'une question : préfixe « query: » obligatoire pour e5, vecteur normalisé."""
    return get_embedder().encode(f"query: {text}", normalize_embeddings=True).tolist()


def raw_search(query: str, top_k: int = RETRIEVAL_TOP_K) -> list[dict[str, Any]]:
    """Top-k sans seuil (utilisé aussi par le script de calibrage)."""
    result = get_collection().query(
        query_embeddings=[embed_query(query)],
        n_results=top_k,
        include=["documents", "metadatas", "distances"],
    )
    hits: list[dict[str, Any]] = []
    for text, metadata, distance in zip(result["documents"][0], result["metadatas"][0], result["distances"][0]):
        hits.append(
            {
                "texte": text,
                "source": metadata["filename"],
                "page": metadata["page"] or None,
                "section": metadata["section"] or None,
                "score": round(1 - distance, 3),  # distance cosinus → similarité
            }
        )
    return hits


def search_policies(query: str, threshold: float = SIMILARITY_THRESHOLD) -> dict[str, Any]:
    """Recherche filtrée par le seuil ; message explicite si rien de pertinent."""
    hits = [hit for hit in raw_search(query) if hit["score"] >= threshold]
    if not hits:
        return {"resultats": [], "message": NO_RESULT_MESSAGE}
    return {"resultats": hits}
