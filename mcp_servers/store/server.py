"""Serveur MCP « store » : accès aux commandes, livraisons et réclamations (SQLite).

Transport : stdio (lancé comme sous-processus par l'agent). Logs sur stderr uniquement :
stdout est réservé au protocole MCP, un print() casserait la communication.
Lecture seule, sauf `create_claim`. Chaque tool exige `customer_id` (injecté par l'orchestrateur,
jamais choisi par le LLM) et répond « introuvable » si la ressource appartient à un autre client.
Lancement seul : poetry run mcp dev mcp_servers/store/server.py
"""

import logging
import sys
from pathlib import Path

# Permet le lancement direct du fichier (mcp dev) : la racine du projet doit être importable
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402

from mcp_servers.store import db  # noqa: E402

logging.basicConfig(stream=sys.stderr, level=logging.INFO)
logger = logging.getLogger("mcp.store")

server = MCPServer(
    "varotra-store",
    instructions="Données clients de Varotra Mahomby : commandes, suivi de livraison, réclamations.",
)

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
NOT_FOUND = "introuvable pour ce client (vérifiez le numéro)."


@server.tool(annotations=READ_ONLY)
def get_order(order_id: str, customer_id: str) -> dict:
    """Détail d'une commande (format VM-XXXX) : dates de commande et de livraison, montant des articles,
    frais de livraison, devise de paiement, statut, articles et nombre de jours écoulés depuis la livraison."""
    order = db.get_order(order_id, customer_id)
    if order is None:
        raise ToolError(f"Commande {order_id} {NOT_FOUND}")
    return {"commande": order}


@server.tool(annotations=READ_ONLY)
def get_shipment_status(order_id: str, customer_id: str) -> dict:
    """Suivi de livraison d'une commande (VM-XXXX) : transporteur, numéro de suivi, statut
    (preparee, expediee, en_transit, en_douane, livree, retournee, perdue), date de dernière mise à jour, localisation."""
    shipment = db.get_shipment(order_id, customer_id)
    if shipment is None:
        raise ToolError(f"Commande {order_id} {NOT_FOUND}")
    return {"livraison": shipment}


@server.tool(annotations=READ_ONLY)
def list_customer_orders(customer_id: str) -> dict:
    """Liste toutes les commandes du client connecté (utile si le client ne connaît pas son numéro de commande)."""
    return {"commandes": db.list_orders(customer_id)}


@server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False))
def create_claim(order_id: str, customer_id: str, reason: str, description: str) -> dict:
    """ACTION : ouvre une réclamation sur une commande du client. Nécessite la confirmation du client.
    reason ∈ endommage, manquant, non_conforme, non_recu. description : résumé du problème en une ou deux phrases.
    Renvoie le numéro de réclamation (RC-XXXX)."""
    try:
        claim = db.create_claim(order_id, customer_id, reason, description)
    except ValueError as error:
        raise ToolError(str(error)) from error
    logger.info("Réclamation %s créée pour %s", claim.get("id"), customer_id)
    return {"reclamation": _claim_view(claim)}


@server.tool(annotations=READ_ONLY)
def get_claim_status(claim_id: str, customer_id: str) -> dict:
    """Statut d'une réclamation (format RC-XXXX) : ouverte, en_cours, acceptee, refusee ou cloturee."""
    claim = db.get_claim(claim_id, customer_id)
    if claim is None:
        raise ToolError(f"Réclamation {claim_id} {NOT_FOUND}")
    return {"reclamation": _claim_view(claim)}


def _claim_view(claim: dict) -> dict:
    """Isole le texte libre saisi par le client dans un champ dédié (donnée non fiable)."""
    view = {key: value for key, value in claim.items() if key != "description"}
    view["texte_libre_client"] = claim.get("description", "")
    return view


if __name__ == "__main__":
    server.run("stdio")
