"""Accès à la base SQLite de la boutique.

Connexion en LECTURE SEULE (mode=ro) pour toutes les lectures ; seule `create_claim` ouvre
une connexion en écriture. Chaque requête filtre sur `customer_id` : un client ne peut jamais
lire la commande d'un autre (et on ne révèle pas qu'elle existe).
"""

import json
import sqlite3
from datetime import date
from typing import Any

from agent.config import DB_PATH

CLAIM_REASONS: tuple[str, ...] = ("endommage", "manquant", "non_conforme", "non_recu")


def connect(read_only: bool = True) -> sqlite3.Connection:
    """Ouvre la base ; en lecture seule par défaut (toute écriture lèverait une erreur)."""
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Base introuvable : {DB_PATH}. Lancez d'abord : make seed")
    mode = "ro" if read_only else "rw"
    connection = sqlite3.connect(f"file:{DB_PATH}?mode={mode}", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _order_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    """Convertit une ligne de commande en dictionnaire (articles décodés, jours écoulés depuis la livraison)."""
    order = dict(row)
    order["items"] = json.loads(order["items"])
    # Calcul déterministe du délai écoulé : le LLM n'a pas à compter les jours lui-même
    delivered_at = order.get("delivered_at")
    order["jours_depuis_livraison"] = (date.today() - date.fromisoformat(delivered_at)).days if delivered_at else None
    return order


def get_order(order_id: str, customer_id: str) -> dict[str, Any] | None:
    """Commande du client, ou None si elle n'existe pas OU appartient à un autre client."""
    with connect() as connection:
        row = connection.execute(
            "SELECT * FROM orders WHERE id = ? AND customer_id = ?", (order_id.upper(), customer_id)
        ).fetchone()
    return _order_row_to_dict(row) if row else None


def get_shipment(order_id: str, customer_id: str) -> dict[str, Any] | None:
    """Suivi de livraison d'une commande du client."""
    with connect() as connection:
        row = connection.execute(
            """SELECT s.* FROM shipments s JOIN orders o ON o.id = s.order_id
               WHERE s.order_id = ? AND o.customer_id = ?""",
            (order_id.upper(), customer_id),
        ).fetchone()
    return dict(row) if row else None


def list_orders(customer_id: str) -> list[dict[str, Any]]:
    """Toutes les commandes du client, de la plus récente à la plus ancienne."""
    with connect() as connection:
        rows = connection.execute(
            "SELECT * FROM orders WHERE customer_id = ? ORDER BY created_at DESC", (customer_id,)
        ).fetchall()
    return [_order_row_to_dict(row) for row in rows]


def get_claim(claim_id: str, customer_id: str) -> dict[str, Any] | None:
    """Réclamation du client."""
    with connect() as connection:
        row = connection.execute(
            "SELECT * FROM claims WHERE id = ? AND customer_id = ?", (claim_id.upper(), customer_id)
        ).fetchone()
    return dict(row) if row else None


def create_claim(order_id: str, customer_id: str, reason: str, description: str) -> dict[str, Any]:
    """Crée une réclamation (seule écriture autorisée). Lève ValueError si la demande est invalide."""
    if reason not in CLAIM_REASONS:
        raise ValueError(f"Motif non accepté : {reason}. Motifs acceptés : {', '.join(CLAIM_REASONS)}.")
    if get_order(order_id, customer_id) is None:
        raise ValueError(f"Commande {order_id} introuvable pour ce client.")
    with connect(read_only=False) as connection:
        existing = connection.execute(
            "SELECT id FROM claims WHERE order_id = ? AND reason = ? AND status NOT IN ('refusee', 'cloturee')",
            (order_id.upper(), reason),
        ).fetchone()
        if existing:
            raise ValueError(f"Une réclamation est déjà ouverte pour cette commande et ce motif : {existing['id']}.")
        last = connection.execute("SELECT MAX(CAST(SUBSTR(id, 4) AS INTEGER)) FROM claims").fetchone()[0] or 2000
        claim_id = f"RC-{last + 1}"
        connection.execute(
            "INSERT INTO claims VALUES (?, ?, ?, ?, ?, 'ouverte', ?)",
            (claim_id, order_id.upper(), customer_id, reason, description[:1000], date.today().isoformat()),
        )
    return get_claim(claim_id, customer_id) or {}
