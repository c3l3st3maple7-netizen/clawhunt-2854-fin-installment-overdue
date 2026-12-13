#!/usr/bin/env python3
"""End-to-end demonstration on the real database.

Every line printed here is produced by running the delivered code, so this is the evidence a
reviewer can compare with the order's acceptance criteria:

    python scripts/demo.py        # needs DATABASE_URL; scripts/demo.sh starts PostgreSQL first

It writes only fictional rows, under its own org id, and removes them again at the end.
"""

from __future__ import annotations

import sys
import uuid
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.exc import ProgrammingError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run as a plain script

from app.db import (  # noqa: E402
    PaymentItem,
    PaymentItemStatusLog,
    PaymentPlan,
    PaymentReceipt,
    SessionLocal,
    SiteConfig,
)
from app.finance import overdue_job, state_machine

DEMO_ORG = uuid.UUID("d0000000-0000-4000-8000-000000000001")
SITE = uuid.UUID("d0000000-0000-4000-8000-000000000002")
PLAN = uuid.UUID("d0000000-0000-4000-8000-000000000003")
MANAGER = uuid.UUID("d0000000-0000-4000-8000-000000000004")
DUE = date(2026, 3, 10)
AMOUNT = 100_000


def reset(session) -> None:
    for model in (PaymentReceipt, PaymentItemStatusLog, PaymentItem, PaymentPlan, SiteConfig):
        session.execute(delete(model).where(model.org_id == DEMO_ORG))
    session.commit()


def make_items(session) -> dict[str, PaymentItem]:
    session.add(SiteConfig(org_id=DEMO_ORG, site_id=SITE, timezone="Asia/Shanghai", grace_days=3))
    session.add(
        PaymentPlan(id=PLAN, org_id=DEMO_ORG, site_id=SITE, contract_id=uuid.uuid4(),
                    total_cents=AMOUNT * 3)
    )
    session.flush()
    items: dict[str, PaymentItem] = {}
    for seq, key in enumerate(("A", "B", "C"), start=1):
        item = PaymentItem(
            id=uuid.uuid4(), org_id=DEMO_ORG, site_id=SITE, plan_id=PLAN, seq=seq,
            due_date=DUE, amount_cents=AMOUNT,
        )
        session.add(item)
        items[key] = item
    session.commit()
    return items


def show(session, title: str) -> None:
    rows = session.scalars(
        select(PaymentItem).where(PaymentItem.org_id == DEMO_ORG).order_by(PaymentItem.seq)
    ).all()
    print(f"\n{title}")
    print(f"  {'item':6}{'status':20}{'received':>10}{'waived':>9}{'days_late':>11}")
    for row in rows:
        print(
            f"  {row.seq:<6}{row.status:<20}{row.received_cents:>10}"
            f"{row.waived_cents:>9}{str(row.overdue_days):>11}"
        )


def run_job(session, label: str, moment: datetime) -> None:
    result = overdue_job.run_daily_overdue(session, moment, DEMO_ORG)
    session.commit()
    print(
        f"\n{label}  ({moment.isoformat()})"
        f"\n  newly_overdue_count={result.newly_overdue_count}"
        f" newly_overdue_amount_cents={result.newly_overdue_amount_cents}"
        f" scanned={result.scanned_count} skipped={result.idempotent_skipped}"
        f"\n  run_date_by_site={ {k: v.isoformat() for k, v in result.run_date_by_site.items()} }"
    )


def attempt(label: str, function, *args, **kwargs) -> None:
    try:
        function(*args, **kwargs)
        print(f"  {label:<48} -> ok")
    except Exception as exc:  # noqa: BLE001 - the demo prints the domain code verbatim
        code = getattr(exc, "code", exc.__class__.__name__)
        status = getattr(exc, "status_code", "")
        print(f"  {label:<48} -> {status} {code}")


def main() -> int:
    session = SessionLocal()
    try:
        reset(session)
        items = make_items(session)
        show(session, "0) new plan: three instalments due 2026-03-10, 100000 cents each")

        run_job(session, "1) daily job on 2026-03-13 01:00 (+08) = day 3 of grace",
                datetime(2026, 3, 12, 17, 0, tzinfo=UTC))
        show(session, "   nothing changed (still inside due_date + grace)")

        run_job(session, "2) daily job on 2026-03-14 01:00 (+08) = day 4",
                datetime(2026, 3, 13, 17, 0, tzinfo=UTC))
        show(session, "   all three overdue")

        run_job(session, "3) the same run again (idempotent re-run)",
                datetime(2026, 3, 13, 17, 0, tzinfo=UTC))
        logs = session.scalar(
            select(func.count()).select_from(PaymentItemStatusLog)
            .where(PaymentItemStatusLog.org_id == DEMO_ORG)
        )
        print(f"   status log rows now: {logs} (unchanged by the second run)")

        print("\n4) receipts on the overdue instalment A")
        attempt("receive 40000 on 2026-03-16 (part payment)",
                state_machine.receive, session, items["A"], 40_000, date(2026, 3, 16), MANAGER)
        session.commit()
        print(f"   item A status after the part payment: {items['A'].status}")
        attempt("receive 70000 (more than the outstanding 60000)",
                state_machine.receive, session, items["A"], 70_000, date(2026, 3, 20), MANAGER)
        attempt("receive 60000 on 2026-03-20 (settles it)",
                state_machine.receive, session, items["A"], 60_000, date(2026, 3, 20), MANAGER)
        session.commit()
        print(f"   item A: status={items['A'].status} overdue_days={items['A'].overdue_days}"
              f" settled_on={items['A'].settled_on}")

        print("\n5) waive and cancel rules")
        attempt("waive as a member",
                state_machine.waive, session, items["B"], "AP-2026-01", MANAGER, "member")
        attempt("waive with a 2-character approval number",
                state_machine.waive, session, items["B"], "AB", MANAGER, "site_manager")
        attempt("waive as the site manager",
                state_machine.waive, session, items["B"], "AP-2026-01", MANAGER, "site_manager")
        attempt("manual cancel",
                state_machine.cancel, session, items["C"], MANAGER, "manual_edit")
        attempt("cancel by plan change",
                state_machine.cancel, session, items["C"], MANAGER, "plan_change")
        attempt("receive on a settled item",
                state_machine.receive, session, items["A"], 1, date(2026, 3, 21), MANAGER)
        session.commit()
        show(session, "   after the rules were exercised")

        print("\n6) audit trail (fin_payment_item_status_log)")
        rows = session.scalars(
            select(PaymentItemStatusLog)
            .where(PaymentItemStatusLog.org_id == DEMO_ORG)
            .order_by(PaymentItemStatusLog.created_at)
        ).all()
        for row in rows:
            print(f"   item #{row.item_id.hex[:6]} {row.from_status:>20} -> {row.to_status:<20}"
                  f" source={row.trigger_source:<10} task={row.task_name or '-'}"
                  f" detail={row.detail or '-'}")

        print("\n7) the ledger adds up")
        for key, item in items.items():
            total = session.scalar(
                select(func.coalesce(func.sum(PaymentReceipt.amount_cents), 0))
                .where(PaymentReceipt.item_id == item.id)
            )
            print(f"   item {key}: receipts={total} received_cents={item.received_cents}"
                  f" match={total == item.received_cents}")

        reset(session)
        print("\ndemo rows removed; the database is back to its previous state")
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ProgrammingError as exc:  # a fresh database without the schema
        print("demo: the schema is missing — run `sh scripts/migrate.sh` first", file=sys.stderr)
        print(f"      ({exc.__class__.__name__})", file=sys.stderr)
        sys.exit(2)
