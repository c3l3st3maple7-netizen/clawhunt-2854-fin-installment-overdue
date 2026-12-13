"""AC1/AC4 over HTTP, plus the read models and the request-level guards."""

from __future__ import annotations

from datetime import date

import pytest
from freezegun import freeze_time

from app.db import PaymentItem
from tests.conftest import (
    ITEM_A,
    SITE_A,
    SITE_B,
    finance_headers,
    log_rows,
    manager_headers,
    receipt_rows,
)


def test_receipt_flow_over_http(client) -> None:
    r = client.post(f"/api/finance/payment-items/{ITEM_A}/receipts", json={"amount_cents": 30_000})
    assert r.status_code == 200
    assert r.json()["status"] == "partially_received"
    assert r.json()["changed"] is True
    r = client.post(
        f"/api/finance/payment-items/{ITEM_A}/receipts",
        json={"amount_cents": 70_000, "settle_date": "2026-03-12"},
    )
    assert r.status_code == 200
    body = r.json()
    assert (body["status"], body["outstanding_cents"]) == ("received", 0)
    assert body["settled_on"] == "2026-03-12"


def test_over_receipt_answers_422(client) -> None:
    r = client.post(f"/api/finance/payment-items/{ITEM_A}/receipts", json={"amount_cents": 200_000})
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "amount_exceeds_outstanding"


@pytest.mark.parametrize("amount", [0, -5])
def test_non_positive_receipt_answers_422(client, amount: int) -> None:
    r = client.post(f"/api/finance/payment-items/{ITEM_A}/receipts", json={"amount_cents": amount})
    assert r.status_code == 422


def test_illegal_transition_answers_409_over_http(client) -> None:
    assert (
        client.post(
            f"/api/finance/payment-items/{ITEM_A}/receipts", json={"amount_cents": 100_000}
        ).status_code
        == 200
    )
    r = client.post(f"/api/finance/payment-items/{ITEM_A}/receipts", json={"amount_cents": 1_000})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "illegal_transition"


def test_waive_by_member_answers_403(client) -> None:
    r = client.post(
        f"/api/finance/payment-items/{ITEM_A}/waive",
        json={"approval_no": "AP-2026-001", "reason": "customer left"},
    )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "forbidden"


def test_waive_by_finance_admin_answers_403(client) -> None:
    # AC4: only the site owner (会所负责人). A finance admin is not that person.
    r = client.post(
        f"/api/finance/payment-items/{ITEM_A}/waive",
        json={"approval_no": "AP-2026-001"},
        headers=finance_headers(),
    )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "forbidden"


def test_waive_by_site_manager_succeeds(client) -> None:
    r = client.post(
        f"/api/finance/payment-items/{ITEM_A}/waive",
        json={"approval_no": "AP-2026-003"},
        headers=manager_headers(),
    )
    assert r.status_code == 200
    assert r.json()["status"] == "waived"
    assert r.json()["waived_cents"] == 100_000
    assert r.json()["waive_approval_no"] == "AP-2026-003"


def test_manual_cancel_answers_409(client) -> None:
    r = client.post(f"/api/finance/payment-items/{ITEM_A}/cancel", json={"reason": "typo"})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "cancel_requires_plan_change"


def test_plan_change_cancels_open_items_and_is_idempotent(client) -> None:
    from tests.conftest import PLAN

    r = client.post(
        f"/api/finance/plans/{PLAN}/plan-change-cancel",
        json={"reason": "scope shrink"},
        headers=manager_headers(),
    )
    assert r.status_code == 200
    assert r.json()["cancelled_count"] == 1  # only the SITE_A instalment is in scope
    again = client.post(
        f"/api/finance/plans/{PLAN}/plan-change-cancel",
        json={"reason": "scope shrink"},
        headers=manager_headers(),
    )
    assert again.json()["cancelled_count"] == 0


def test_plan_change_cancel_needs_a_system_role(client) -> None:
    from tests.conftest import PLAN

    r = client.post(f"/api/finance/plans/{PLAN}/plan-change-cancel", json={"reason": "x"})
    assert r.status_code == 403


def test_other_site_item_is_out_of_scope(client) -> None:
    r = client.post(
        f"/api/finance/payment-items/{ITEM_A}/receipts",
        json={"amount_cents": 1},
        headers=manager_headers(site_id=SITE_B),
    )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "out_of_scope"


def test_other_org_item_is_out_of_scope(client) -> None:
    headers = manager_headers()
    headers["X-Org-Id"] = "99999999-9999-9999-9999-999999999999"
    r = client.post(f"/api/finance/payment-items/{ITEM_A}/receipts", json={"amount_cents": 1},
                    headers=headers)
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "out_of_scope"


def test_unknown_item_is_404(client) -> None:
    r = client.get("/api/finance/payment-items/00000000-0000-0000-0000-000000000001")
    assert r.status_code == 404


def test_soft_deleted_item_is_404(client, session) -> None:
    item = session.get(PaymentItem, ITEM_A)
    assert item is not None
    from datetime import UTC, datetime

    item.deleted_at = datetime.now(tz=UTC)
    session.commit()
    assert client.get(f"/api/finance/payment-items/{ITEM_A}").status_code == 404


@pytest.mark.parametrize("raw", ["not-a-uuid", "1234", ""])
def test_malformed_identity_header_answers_401_not_500(client, raw: str) -> None:
    headers = manager_headers()
    headers["X-User-Id"] = raw
    r = client.get(f"/api/finance/payment-items/{ITEM_A}", headers=headers)
    assert r.status_code in {401, 422}
    assert r.status_code != 500


def test_unknown_role_answers_403(client) -> None:
    headers = manager_headers()
    headers["X-Role"] = "superadmin"
    r = client.get(f"/api/finance/payment-items/{ITEM_A}", headers=headers)
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "unknown_role"


def test_overdue_run_needs_a_system_role(client) -> None:
    r = client.post("/api/finance/overdue-runs", json={"now_utc": "2026-03-14T01:00:00+00:00"})
    assert r.status_code == 403


def test_overdue_run_endpoint_reports_count_and_amount(client) -> None:
    headers = manager_headers()
    r = client.post("/api/finance/overdue-runs",
                    json={"now_utc": "2026-03-14T01:00:00+00:00"}, headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["newly_overdue_count"] == 2
    assert body["newly_overdue_amount_cents"] == 300_000
    assert set(body["run_date_by_site"]) == {str(SITE_A), str(SITE_B)}
    again = client.post("/api/finance/overdue-runs",
                        json={"now_utc": "2026-03-14T01:00:00+00:00"}, headers=headers)
    assert again.json()["newly_overdue_count"] == 0
    assert again.json()["idempotent_skipped"] == 2


def test_overdue_run_rejects_a_bad_timestamp(client) -> None:
    r = client.post("/api/finance/overdue-runs", json={"now_utc": "yesterday"},
                    headers=manager_headers())
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "invalid_now_utc"


def test_status_logs_endpoint_shows_every_change(client, session) -> None:
    client.post(f"/api/finance/payment-items/{ITEM_A}/receipts", json={"amount_cents": 30_000})
    body = client.get(f"/api/finance/payment-items/{ITEM_A}/status-logs").json()
    assert body["total"] == 1
    assert body["logs"][0]["from_status"] == "pending"
    assert body["logs"][0]["to_status"] == "partially_received"
    assert body["logs"][0]["trigger_source"] == "api"
    assert body["logs"][0]["task_name"] is None


def test_receipts_endpoint_lists_the_ledger(client, session) -> None:
    client.post(f"/api/finance/payment-items/{ITEM_A}/receipts", json={"amount_cents": 30_000})
    client.post(f"/api/finance/payment-items/{ITEM_A}/receipts", json={"amount_cents": 20_000})
    body = client.get(f"/api/finance/payment-items/{ITEM_A}/receipts").json()
    assert body["received_cents"] == 50_000
    assert [row["amount_cents"] for row in body["receipts"]] == [30_000, 20_000]
    assert receipt_rows(session, ITEM_A) == 2
    assert log_rows(session, ITEM_A) == 1


@freeze_time("2026-03-12 16:30:00+00:00")
def test_default_settle_date_is_the_site_calendar_day(client, session) -> None:
    # 16:30 UTC is already 00:30 on 03-13 at the Shanghai site; the server day would say 03-12.
    r = client.post(f"/api/finance/payment-items/{ITEM_A}/receipts", json={"amount_cents": 100_000})
    assert r.status_code == 200
    assert r.json()["settled_on"] == date(2026, 3, 13).isoformat()


def test_a_reason_with_sql_is_stored_as_text(client) -> None:
    r = client.post(
        f"/api/finance/payment-items/{ITEM_A}/cancel",
        json={"reason": "'; DROP TABLE fin_payment_item; --"},
    )
    assert r.status_code == 409
    assert client.get(f"/api/finance/payment-items/{ITEM_A}").status_code == 200
