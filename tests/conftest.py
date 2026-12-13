"""Fixtures: a real PostgreSQL 16.4 schema, one site config, two instalment items.

Nothing is mocked at the database boundary: every test talks to a real server over TCP with
SCRAM authentication (scripts/pg_start.sh). `pytest` alone fails loudly if DATABASE_URL points
at an unreachable server instead of silently falling back to SQLite.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

os.environ.setdefault("APP_ENV", "test")

from app.db import (  # noqa: E402
    Base,
    PaymentItem,
    PaymentItemStatusLog,
    PaymentPlan,
    PaymentReceipt,
    SessionLocal,
    SiteConfig,
    engine,
)
from app.main import create_app  # noqa: E402

ORG = uuid.UUID("11111111-1111-1111-1111-111111111111")
SITE_A = uuid.UUID("22222222-2222-2222-2222-222222222222")
SITE_B = uuid.UUID("33333333-3333-3333-3333-333333333333")
MANAGER = uuid.UUID("44444444-4444-4444-4444-444444444444")
MEMBER = uuid.UUID("55555555-5555-5555-5555-555555555555")
PLAN = uuid.UUID("66666666-6666-6666-6666-666666666666")
ITEM_A = uuid.UUID("77777777-7777-7777-7777-777777777777")
ITEM_B = uuid.UUID("88888888-8888-8888-8888-888888888888")
DUE = date(2026, 3, 10)


@pytest.fixture(scope="session", autouse=True)
def schema() -> Iterator[None]:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        # Proves the DSN landed on a real PostgreSQL server, which is what this order asks for.
        version = conn.execute(
            select(func.current_setting("server_version_num"))
        ).scalar_one()
    assert int(version) >= 160000, version
    yield
    Base.metadata.drop_all(engine)


TRUNCATE_SQL = "TRUNCATE " + ", ".join(
    table.name for table in reversed(Base.metadata.sorted_tables)
) + " RESTART IDENTITY CASCADE"


def _reset_tables() -> None:
    """Empty every table between tests; DDL runs once for the whole run (it is the slow part)."""
    with engine.begin() as conn:
        conn.execute(text(TRUNCATE_SQL))


@pytest.fixture()
def session() -> Iterator[Session]:
    _reset_tables()
    s = SessionLocal()
    s.add_all(
        [
            SiteConfig(org_id=ORG, site_id=SITE_A, timezone="Asia/Shanghai", grace_days=3),
            SiteConfig(org_id=ORG, site_id=SITE_B, timezone="Pacific/Kiritimati", grace_days=3),
            PaymentPlan(id=PLAN, org_id=ORG, site_id=SITE_A, contract_id=uuid.uuid4(),
                        total_cents=300_000),
        ]
    )
    s.commit()
    s.add_all(
        [
            PaymentItem(id=ITEM_A, org_id=ORG, site_id=SITE_A, plan_id=PLAN, seq=1,
                        due_date=DUE, amount_cents=100_000),
            PaymentItem(id=ITEM_B, org_id=ORG, site_id=SITE_B, plan_id=PLAN, seq=2,
                        due_date=DUE, amount_cents=200_000),
        ]
    )
    s.commit()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture()
def client(session: Session) -> Iterator[TestClient]:
    app = create_app()
    with TestClient(app) as c:
        c.headers.update(
            {
                "X-User-Id": str(MEMBER),
                "X-Role": "member",
                "X-Org-Id": str(ORG),
                "X-Site-Id": str(SITE_A),
            }
        )
        yield c


def manager_headers(site_id: uuid.UUID = SITE_A) -> dict[str, str]:
    return {
        "X-User-Id": str(MANAGER),
        "X-Role": "site_manager",
        "X-Org-Id": str(ORG),
        "X-Site-Id": str(site_id),
    }


def finance_headers(site_id: uuid.UUID = SITE_A) -> dict[str, str]:
    return {
        "X-User-Id": str(MANAGER),
        "X-Role": "finance_admin",
        "X-Org-Id": str(ORG),
        "X-Site-Id": str(site_id),
    }


def log_rows(session: Session, item_id: uuid.UUID) -> int:
    return session.scalar(
        select(func.count()).select_from(PaymentItemStatusLog).where(
            PaymentItemStatusLog.item_id == item_id
        )
    ) or 0


def receipt_rows(session: Session, item_id: uuid.UUID) -> int:
    return session.scalar(
        select(func.count()).select_from(PaymentReceipt).where(PaymentReceipt.item_id == item_id)
    ) or 0


def item_a(session: Session) -> PaymentItem:
    """The instalment item of SITE_A, reloaded from the database."""
    item = session.get(PaymentItem, ITEM_A)
    assert item is not None
    return item


@pytest.fixture()
def make_item(session: Session) -> Callable[..., PaymentItem]:
    """Build an instalment in an arbitrary state without going through the API."""
    counter = {"seq": 100}

    def factory(status: str = "pending", **overrides: object) -> PaymentItem:
        counter["seq"] += 1
        fields: dict[str, object] = {
            "id": uuid.uuid4(),
            "org_id": ORG,
            "site_id": SITE_A,
            "plan_id": PLAN,
            "seq": counter["seq"],
            "due_date": DUE,
            "amount_cents": 100_000,
            "received_cents": 0,
            "waived_cents": 0,
            "status": status,
        }
        fields.update(overrides)
        item = PaymentItem(**fields)
        session.add(item)
        session.commit()
        return item

    return factory
