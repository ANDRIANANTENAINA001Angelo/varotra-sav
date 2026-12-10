"""Tests de l'accès base du serveur store : cloisonnement par client et lecture seule."""

import sqlite3
from pathlib import Path

import pytest

from mcp_servers.store import db
from scripts import seed_db


@pytest.fixture(autouse=True)
def temporary_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Chaque test travaille sur une base fraîche dans un dossier temporaire."""
    database = tmp_path / "test.db"
    monkeypatch.setattr(seed_db, "DB_PATH", database)
    monkeypatch.setattr(db, "DB_PATH", database)
    seed_db.main()


def test_customer_sees_own_order() -> None:
    order = db.get_order("VM-1001", "C001")
    assert order is not None and order["currency"] == "EUR"
    assert order["jours_depuis_livraison"] == 3  # livrée il y a 3 jours dans le jeu de données


def test_other_customer_order_is_not_found() -> None:
    assert db.get_order("VM-1001", "C002") is None
    assert db.get_shipment("VM-1001", "C002") is None
    assert db.get_claim("RC-2001", "C001") is None


def test_read_connection_cannot_write() -> None:
    with pytest.raises(sqlite3.OperationalError):
        with db.connect() as connection:
            connection.execute("DELETE FROM orders")


def test_create_claim_and_duplicate_protection() -> None:
    claim = db.create_claim("VM-1001", "C001", "endommage", "Le bol du mixeur est fissuré.")
    assert claim["id"] == "RC-2004" and claim["status"] == "ouverte"
    with pytest.raises(ValueError):
        db.create_claim("VM-1001", "C001", "endommage", "Encore.")
    with pytest.raises(ValueError):
        db.create_claim("VM-1004", "C001", "endommage", "Pas ma commande.")
