"""Serveur MCP « services » : calcul du remboursement + conversion de devises (web).

Transport : Streamable HTTP sur 127.0.0.1:8001 (jamais exposé publiquement).
Aucun accès à la base de données : moindre privilège.
Lancement seul : poetry run python -m mcp_servers.services.server
"""

import logging
import sys

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from agent.config import SERVICES_HOST, SERVICES_PORT
from mcp_servers.services.currency import convert_currency as convert
from mcp_servers.services.refund import VALID_REASONS
from mcp_servers.services.refund import compute_refund as compute

logging.basicConfig(stream=sys.stderr, level=logging.INFO)
logger = logging.getLogger("mcp.services")

server = MCPServer(
    "varotra-services",
    instructions="Outils de calcul (barème de remboursement) et de données web (taux de change). Aucun accès client.",
)


@server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def compute_refund(
    amount: float,
    currency: str,
    delivered_at: str | None,
    reason: str,
    seller_fault: bool,
    shipping_fee: float = 0.0,
) -> dict:
    """Calcule le montant remboursable d'une commande selon le barème officiel de Varotra Mahomby.

    Utiliser ce tool pour TOUT montant de remboursement (ne jamais calculer soi-même).
    - amount : prix des articles (hors frais de livraison), tel que renvoyé par get_order.
    - currency : devise de paiement (EUR, USD ou MGA).
    - delivered_at : date de livraison AAAA-MM-JJ (null si non livrée).
    - reason : defectueux, endommage, non_recu, non_conforme, manquant, ou retractation (changement d'avis).
    - seller_fault : true si le problème est imputable au vendeur (défectueux, endommagé, non conforme, perte).
    - shipping_fee : frais de livraison payés (remboursés seulement si seller_fault).
    Renvoie le pourcentage, le montant remboursé et la règle appliquée.
    """
    try:
        return compute(amount, currency, delivered_at, reason, seller_fault, shipping_fee)
    except ValueError as error:
        raise ToolError(f"{error} Motifs valides : {', '.join(VALID_REASONS)}.") from error


@server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
def convert_currency(amount: float, from_currency: str, to_currency: str) -> dict:
    """Convertit un montant entre EUR, USD et MGA (ariary) au taux du jour (API Frankfurter).

    Si l'API est indisponible, un taux de repli est utilisé et le champ source vaut "fallback".
    Le résultat est une indication : les remboursements sont toujours effectués dans la devise de paiement.
    """
    try:
        return convert(amount, from_currency, to_currency)
    except ValueError as error:
        raise ToolError(str(error)) from error


if __name__ == "__main__":
    logger.info("Serveur MCP services sur http://%s:%s/mcp", SERVICES_HOST, SERVICES_PORT)
    server.run("streamable-http", host=SERVICES_HOST, port=SERVICES_PORT)
