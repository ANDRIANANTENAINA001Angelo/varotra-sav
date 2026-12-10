"""Conversion de devises via l'API publique Frankfurter, avec taux de repli si l'API est indisponible."""

import logging
from typing import Any

import httpx

from agent.config import FRANKFURTER_URL, HTTP_TIMEOUT_SECONDS

logger = logging.getLogger("mcp.services.currency")

# Taux de repli approximatifs (1 EUR = …), utilisés seulement si l'API ne répond pas.
# Ils sont indicatifs : la réponse le signale avec source = "fallback".
FALLBACK_RATES_FROM_EUR: dict[str, float] = {"EUR": 1.0, "USD": 1.08, "MGA": 5000.0}


def fallback_rate(from_currency: str, to_currency: str) -> float:
    """Taux de repli calculé en passant par l'euro (pivot)."""
    return FALLBACK_RATES_FROM_EUR[to_currency] / FALLBACK_RATES_FROM_EUR[from_currency]


def fetch_live_rate(from_currency: str, to_currency: str) -> tuple[float, str]:
    """Interroge Frankfurter ; renvoie (taux, date du taux). Lève une exception en cas d'échec."""
    response = httpx.get(f"{FRANKFURTER_URL}/{from_currency}/{to_currency}", timeout=HTTP_TIMEOUT_SECONDS)
    response.raise_for_status()
    data = response.json()
    return float(data["rate"]), str(data["date"])


def convert_currency(amount: float, from_currency: str, to_currency: str) -> dict[str, Any]:
    """Convertit un montant ; utilise le taux de repli si l'API échoue (jamais d'exception réseau)."""
    from_currency, to_currency = from_currency.upper(), to_currency.upper()
    for code in (from_currency, to_currency):
        if code not in FALLBACK_RATES_FROM_EUR:
            raise ValueError(f"Devise non supportée : {code} (acceptées : {', '.join(FALLBACK_RATES_FROM_EUR)}).")
    if from_currency == to_currency:
        rate, rate_date, source = 1.0, None, "live"
    else:
        try:
            rate, rate_date = fetch_live_rate(from_currency, to_currency)
            source = "live"
        except (httpx.HTTPError, KeyError, ValueError) as error:
            logger.warning("API Frankfurter indisponible (%s : %s), taux de repli utilisé", type(error).__name__, error)
            rate, rate_date, source = fallback_rate(from_currency, to_currency), None, "fallback"
    converted = amount * rate
    return {
        "montant": amount,
        "devise_source": from_currency,
        "devise_cible": to_currency,
        "taux": rate,
        "montant_converti": round(converted) if to_currency == "MGA" else round(converted, 2),
        "date_du_taux": rate_date,
        "source": source,
        "avertissement": "Indication au taux du jour, sans valeur contractuelle : le remboursement est effectué dans la devise de paiement.",
    }
