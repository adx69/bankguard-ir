import json

import pytest

from bankguard.core import money, timeutil
from bankguard.core.db import all_events
from bankguard.core.models import Source
from bankguard.ingest.service import import_lines

AUTH = {
    "rid": "a1", "collected_at": "2026-03-15T02:11:05+05:30", "ts": "2026-03-15T02:11:00+05:30",
    "tz": "Asia/Kolkata", "evt": "LOGIN", "outcome": "SUCCESS", "cust": "C1", "sess": "S1", "dev": "D1",
    "ip": "203.0.113.9",
}
PAY = {
    "entry_id": "p1", "recorded_at": "2026-03-15T02:13:02+05:30", "event_at": "2026-03-15T02:13:00+05:30",
    "tz": "Asia/Kolkata", "state": "SETTLED", "payment_ref": "PAY1", "amount": "49999.00", "currency": "INR",
    "customer": "C1",
}


def load(conn, source, *records):
    return import_lines(conn, source, [r if isinstance(r, str) else json.dumps(r) for r in records], "test")


def test_normalises_time_and_money(conn):
    load(conn, Source.AUTH, AUTH)
    load(conn, Source.PAYMENT, PAY)
    login, payment = all_events(conn)
    assert login.occurred_at == "2026-03-14T20:41:00.000Z"
    assert login.source_tz == "Asia/Kolkata"
    assert timeutil.show(login.occurred_at) == "15 Mar 2026, 02:11:00 IST"
    assert payment.amount_paise == 4_999_900
    assert money.show(payment.amount_paise) == "₹49,999.00"
    assert money.show(123_456_789_00) == "₹12,34,56,789.00"


def test_reimport_is_idempotent_and_keeps_raw(conn):
    first = load(conn, Source.AUTH, AUTH)
    before = [e.event_id for e in all_events(conn)]
    second = load(conn, Source.AUTH, AUTH)
    assert (first.accepted, second.accepted, second.duplicates) == (1, 0, 1)
    assert [e.event_id for e in all_events(conn)] == before
    raw = conn.execute("SELECT content FROM raw_records").fetchall()
    assert len(raw) == 1 and json.loads(raw[0]["content"]) == AUTH


@pytest.mark.parametrize(
    ("record", "source", "code"),
    [
        ("{not json", Source.AUTH, "invalid_json"),
        ({**AUTH, "ts": "2026-03-15T02:11:00"}, Source.AUTH, "bad_timestamp"),
        ({**AUTH, "scenario": "ato"}, Source.AUTH, "schema_error"),
        ({**AUTH, "ip": "999.1.1.1"}, Source.AUTH, "schema_error"),
        ({**AUTH, "tz": "Mars/Base"}, Source.AUTH, "schema_error"),
        ({**AUTH, "collected_at": "2026-03-15T01:00:00+05:30"}, Source.AUTH, "clock_skew"),
        ({**PAY, "amount": "12.345"}, Source.PAYMENT, "bad_amount"),
        ({**PAY, "amount": "NaN"}, Source.PAYMENT, "bad_amount"),
        ({**PAY, "currency": "USD"}, Source.PAYMENT, "unsupported_currency"),
    ],
)
def test_bad_rows_are_quarantined_with_a_reason(conn, record, source, code):
    result = load(conn, source, record)
    row = conn.execute("SELECT * FROM quarantine").fetchone()
    assert result.quarantined == 1 and result.accepted == 0
    assert row["reason_code"] == code and row["reason"]
    assert load(conn, source, record).quarantined == 0  # the same bad row is not stored twice


def test_same_id_with_different_content_is_a_conflict(conn):
    load(conn, Source.PAYMENT, PAY)
    result = load(conn, Source.PAYMENT, {**PAY, "amount": "1.00"})
    assert result.quarantined == 1
    assert conn.execute("SELECT reason_code FROM quarantine").fetchone()[0] == "conflicting_record_id"
    assert all_events(conn)[0].amount_paise == 4_999_900
