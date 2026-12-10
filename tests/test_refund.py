"""Tests du barème de remboursement : chaque règle du PDF de politique est vérifiée."""

from datetime import date, timedelta

import pytest

from mcp_servers.services.currency import convert_currency, fallback_rate
from mcp_servers.services.refund import compute_refund

TODAY = date(2026, 6, 30)


def delivered(days_ago: int) -> str:
    """Date de livraison il y a `days_ago` jours par rapport à TODAY."""
    return (TODAY - timedelta(days=days_ago)).isoformat()


@pytest.mark.parametrize(
    ("days", "expected_percent"),
    [(0, 100), (14, 100), (15, 80), (30, 80), (31, 0), (90, 0)],
)
def test_classic_return_scale(days: int, expected_percent: int) -> None:
    result = compute_refund(100.0, "EUR", delivered(days), "retractation", False, today=TODAY)
    assert result["pourcentage"] == expected_percent
    assert result["montant_rembourse_articles"] == expected_percent


@pytest.mark.parametrize("reason", ["defectueux", "endommage", "non_conforme", "manquant"])
def test_seller_problems_are_fully_refunded_even_late(reason: str) -> None:
    result = compute_refund(59.9, "EUR", delivered(60), reason, True, shipping_fee=6.5, today=TODAY)
    assert result["pourcentage"] == 100
    assert result["frais_livraison_rembourses"] == 6.5
    assert result["total_rembourse"] == 66.4


def test_lost_parcel_without_delivery_date() -> None:
    result = compute_refund(320.0, "USD", None, "non_recu", True, shipping_fee=18.0, today=TODAY)
    assert result["total_rembourse"] == 338.0


def test_shipping_fee_not_refunded_for_classic_return() -> None:
    result = compute_refund(100.0, "EUR", delivered(5), "retractation", False, shipping_fee=8.0, today=TODAY)
    assert result["frais_livraison_rembourses"] == 0.0
    assert result["total_rembourse"] == 100.0


def test_mga_is_rounded_to_whole_ariary() -> None:
    result = compute_refund(180001.0, "MGA", delivered(20), "retractation", False, today=TODAY)
    assert result["montant_rembourse_articles"] == 144001.0  # 80 % arrondi à l'ariary


def test_classic_return_before_delivery_is_refused() -> None:
    with pytest.raises(ValueError):
        compute_refund(100.0, "EUR", None, "retractation", False, today=TODAY)


@pytest.mark.parametrize(("currency", "reason"), [("GBP", "defectueux"), ("EUR", "jai_change_davis")])
def test_invalid_inputs(currency: str, reason: str) -> None:
    with pytest.raises(ValueError):
        compute_refund(100.0, currency, delivered(1), reason, False, today=TODAY)


def test_currency_fallback_when_api_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    def broken(*args, **kwargs):
        raise httpx.ConnectError("réseau coupé")

    monkeypatch.setattr(httpx, "get", broken)
    result = convert_currency(120.0, "EUR", "MGA")
    assert result["source"] == "fallback"
    assert result["montant_converti"] == round(120 * fallback_rate("EUR", "MGA"))
