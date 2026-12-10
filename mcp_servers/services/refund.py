"""Calcul déterministe du remboursement selon le barème officiel.

⚠ Ces règles doivent correspondre EXACTEMENT au document « politique_remboursement.pdf »
(source : scripts/pdf_sources/politique_remboursement.md). Toute modification de la politique
doit être répercutée ici, et inversement.

Barème (montant de référence = prix des articles, hors frais de livraison) :
- défectueux ou endommagé à la livraison  → 100 %
- colis non reçu (perte confirmée)        → 100 %
- non conforme ou article manquant        → 100 %
- retour classique (rétractation) ≤ 14 j   → 100 %
- retour classique de 15 à 30 j            →  80 %
- retour classique > 30 j                  →   0 %
Frais de livraison remboursés uniquement si faute du vendeur.
Remboursement dans la devise de paiement, arrondi au centime (à l'ariary pour le MGA).
"""

from datetime import date
from typing import Any

# Motifs où le problème vient du vendeur ou du transporteur → 100 %, quel que soit le délai
FULL_REFUND_REASONS: dict[str, str] = {
    "defectueux": "Produit défectueux : remboursement à 100 %.",
    "endommage": "Produit endommagé à la livraison : remboursement à 100 %.",
    "non_recu": "Colis non reçu (perte confirmée) : remboursement à 100 %.",
    "non_conforme": "Article non conforme à la commande : remboursement à 100 %.",
    "manquant": "Article manquant dans le colis : remboursement à 100 %.",
}
CLASSIC_RETURN_REASON: str = "retractation"
VALID_REASONS: tuple[str, ...] = (*FULL_REFUND_REASONS, CLASSIC_RETURN_REASON)
SUPPORTED_CURRENCIES: tuple[str, ...] = ("EUR", "USD", "MGA")

FULL_REFUND_MAX_DAYS: int = 14
PARTIAL_REFUND_MAX_DAYS: int = 30
PARTIAL_REFUND_PERCENT: int = 80


def round_amount(amount: float, currency: str) -> float:
    """Arrondi selon la devise : pas de centimes pour l'ariary."""
    return float(round(amount)) if currency == "MGA" else round(amount, 2)


def refund_percent(reason: str, days_since_delivery: int | None) -> tuple[int, str]:
    """Renvoie (pourcentage, règle appliquée) selon le motif et le délai depuis la livraison."""
    if reason in FULL_REFUND_REASONS:
        return 100, FULL_REFUND_REASONS[reason]
    if days_since_delivery is None:
        raise ValueError("Un retour classique n'est possible qu'après la livraison (sinon : annulation de la commande).")
    if days_since_delivery <= FULL_REFUND_MAX_DAYS:
        return 100, f"Retour classique dans les {FULL_REFUND_MAX_DAYS} jours après la livraison : remboursement à 100 %."
    if days_since_delivery <= PARTIAL_REFUND_MAX_DAYS:
        return PARTIAL_REFUND_PERCENT, (
            f"Retour classique entre le 15e et le {PARTIAL_REFUND_MAX_DAYS}e jour après la livraison : "
            f"remboursement à {PARTIAL_REFUND_PERCENT} %."
        )
    return 0, f"Retour classique au-delà de {PARTIAL_REFUND_MAX_DAYS} jours après la livraison : aucun remboursement."


def compute_refund(
    amount: float,
    currency: str,
    delivered_at: str | None,
    reason: str,
    seller_fault: bool,
    shipping_fee: float = 0.0,
    today: date | None = None,
) -> dict[str, Any]:
    """Calcule le remboursement d'une commande ; lève ValueError si les données sont invalides."""
    currency = currency.upper()
    if currency not in SUPPORTED_CURRENCIES:
        raise ValueError(f"Devise non supportée : {currency} (acceptées : {', '.join(SUPPORTED_CURRENCIES)}).")
    if reason not in VALID_REASONS:
        raise ValueError(f"Motif inconnu : {reason} (valeurs possibles : {', '.join(VALID_REASONS)}).")
    if amount < 0 or shipping_fee < 0:
        raise ValueError("Les montants doivent être positifs.")

    days: int | None = None
    if delivered_at:
        days = ((today or date.today()) - date.fromisoformat(delivered_at[:10])).days
        if days < 0:
            raise ValueError("La date de livraison est dans le futur.")

    percent, rule = refund_percent(reason, days)
    refund = round_amount(amount * percent / 100, currency)
    # Frais de livraison : seulement si le problème est imputable au vendeur (et si un remboursement a lieu)
    shipping_refunded = seller_fault and percent > 0
    shipping_refund = round_amount(shipping_fee, currency) if shipping_refunded else 0.0
    return {
        "montant_articles": round_amount(amount, currency),
        "pourcentage": percent,
        "montant_rembourse_articles": refund,
        "frais_livraison_rembourses": shipping_refund,
        "total_rembourse": round_amount(refund + shipping_refund, currency),
        "devise": currency,
        "jours_depuis_livraison": days,
        "regle_appliquee": rule,
        "note_frais_livraison": (
            "Frais de livraison remboursés (faute du vendeur)."
            if shipping_refunded
            else "Frais de livraison non remboursés (remboursés uniquement en cas de faute du vendeur)."
        ),
        "delai_remboursement": "5 à 10 jours ouvrés après acceptation, dans la devise de paiement.",
    }
