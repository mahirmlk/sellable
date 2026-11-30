from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from sellable.ledger.database import Base, MerchantRecord
from sellable.repositories import MerchantRepository


def test_merchant_maintenance_pages_cover_more_than_legacy_limit() -> None:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    now = datetime.now(timezone.utc)
    expected = [f"mrc_{index:04d}" for index in range(1_205)]
    with Session(engine) as session:
        session.add_all(
            MerchantRecord(merchant_id=merchant_id, name=merchant_id, created_at=now)
            for merchant_id in expected
        )
        session.commit()

    repository = MerchantRepository(engine)
    observed: list[str] = []
    after_merchant_id = None
    while True:
        page = repository.list_page(limit=100, after_merchant_id=after_merchant_id)
        if not page:
            break
        observed.extend(record.merchant_id for record in page)
        after_merchant_id = page[-1].merchant_id

    assert observed == expected


def test_maintenance_tick_sweeps_every_merchant_page(monkeypatch) -> None:
    from types import SimpleNamespace

    from sellable import main

    merchant_ids = [f"mrc_{index:04d}" for index in range(205)]
    visited: list[str] = []

    class FakeRepository:
        def __init__(self) -> None:
            pass

        def list_page(self, *, limit: int, after_merchant_id: str | None = None):
            remaining = [
                merchant_id
                for merchant_id in merchant_ids
                if after_merchant_id is None or merchant_id > after_merchant_id
            ]
            return [
                SimpleNamespace(merchant_id=merchant_id)
                for merchant_id in remaining[:limit]
            ]

    class FakeCore:
        cart_service = SimpleNamespace(expire_due=lambda _merchant_id: None)
        checkout_service = SimpleNamespace(expire_due=lambda _merchant_id: None)

        def expire_stale_unpaid_orders(self, **_kwargs) -> None:
            pass

    class FakeRegistry:
        def get(self, merchant_id: str) -> FakeCore:
            visited.append(merchant_id)
            return FakeCore()

    monkeypatch.setattr(main, "_drain_bus_best_effort", lambda: None)
    monkeypatch.setattr(main, "MerchantRepository", FakeRepository)
    monkeypatch.setattr(main, "registry", FakeRegistry())
    monkeypatch.setattr(
        main,
        "session_service",
        SimpleNamespace(expire_due=lambda _merchant_id: None),
    )
    monkeypatch.setattr(
        main,
        "payment_service",
        SimpleNamespace(cancel_provider_link_for_expiry=lambda *_args, **_kwargs: None),
    )

    assert main._maintenance_tick() is False
    assert visited == merchant_ids
