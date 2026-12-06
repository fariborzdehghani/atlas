import json

import pytest

from app.config import settings
from app.erp_agent import answer_evidence, answer_messages, display_date, has_conflicting_day, requested_solar_days
from app.erp_sql import ERPDatabase, ERPReadError, validated_sql
from tests.test_application import provider_config
from tests.test_native_agent import completion, mock_provider, tool_call


CATALOG = {("inventory", "Stock"): "table", ("inventory", "Warehouses"): "table"}


@pytest.mark.parametrize(("value", "expected"), [
    ("2026-12-05", "۱۴۰۵/۰۹/۱۴"),
    ("2026-12-05T22:15:45Z", "۱۴۰۵/۰۹/۱۵ ساعت ۰۱:۴۵:۴۵ به وقت تهران"),
    ("2026-12-05 22:15", "۱۴۰۵/۰۹/۱۴ ساعت ۲۲:۱۵"),
    ("1405-09-14", "1405-09-14"),
    ("WI05080001", "WI05080001"),
])
def test_erp_display_dates_preserve_times_and_business_references(value, expected):
    assert display_date(value) == expected


@pytest.mark.parametrize(("columns", "rows", "expected"), [
    (
        ["وضعیت درخواست", "started_at", "approved_at", "closed", "note"],
        [["review", None, None, None, "review"]],
        [{"recorded": [["وضعیت درخواست", "در حال بررسی"], ["note", "review"]],
          "unrecorded": ["شروع کار", "تأیید", "بسته‌شدن"]}],
    ),
    (
        ["CurrentStatus", "EventType", "FailedCount", "was_verified", "completed"],
        [["in_progress", "resolved", 0, False, "2026-12-05"]],
        [{"recorded": [["Current Status", "در دست انجام"], ["رویداد", "مشکل رفع شده"],
                       ["Failed Count", 0], ["was verified", False], ["تکمیل", "۱۴۰۵/۰۹/۱۴"]],
          "unrecorded": []}],
    ),
    (["مرحله"], [["qz17"]], [{"recorded": [["مرحله", "عنوان مرحله یا رویداد مشخص نیست"]], "unrecorded": []}]),
])
def test_erp_business_evidence_translates_only_statuses_and_groups_unrecorded_fields(columns, rows, expected):
    evidence = answer_evidence({"columns": columns, "rows": rows})
    assert evidence["records"] == expected


def test_erp_writer_cannot_see_prior_technical_answers():
    messages = answer_messages([
        {"role": "user", "content": "درخواست در چه مرحله‌ای است؟"},
        {"role": "assistant", "content": "dbo.old_table"},
        {"role": "user", "content": "کار آغاز شده؟"},
    ], {"erp_reads": [], "limitations": []})
    assert all("dbo.old_table" not in entry["content"] for entry in messages)
    assert "کار آغاز شده؟" == messages[-2]["content"]


def test_erp_status_filters_are_translated_before_reaching_the_writer():
    evidence = answer_evidence({
        "columns": ["تعداد"], "rows": [[2]],
        "executed_sql": "SELECT COUNT(*) FROM ops.Requests WHERE status=N'review' AND division=N'تدارکات'",
    })
    assert evidence["scope_values"] == ["در حال بررسی", "تدارکات"]


def test_erp_resolves_explicit_persian_calendar_dates_without_altering_references():
    assert requested_solar_days(
        "بازهٔ ١٤٠٥/۰۹/۱۴ تا ۱۵ آذرماه ۱۴۰۵، شماره INV-1405-07-01 و تاریخ نامعتبر ۱۴۰۵/۰۷/۳۱"
    ) == {"۱۴۰۵/۰۹/۱۴": "2026-12-05", "۱۴۰۵/۰۹/۱۵": "2026-12-06"}


@pytest.mark.parametrize(("predicate", "conflict"), [
    ("arrival=CAST('2026-12-04' AS date) AND place=N'مرکز'", True),
    ("arrival='2026-12-05' AND place=N'مرکز'", False),
    ("arrival='1405-09-14'", False),
    ("arrival='2026-12-04' OR fallback=1", False),
    ("arrival>='2026-12-04'", False),
    ("reference=20261204", False),
    ("reference='2026-12-04'", False),
])
def test_erp_conflicting_day_guard_preserves_other_scope_expressions(predicate, conflict):
    assert has_conflicting_day(
        "SELECT id FROM inventory.Stock WHERE " + predicate, {"۱۴۰۵/۰۹/۱۴": "2026-12-05"},
    ) is conflict


def test_erp_validator_keeps_a_cte_join_aggregate_and_unicode_literal():
    sql, tables = validated_sql("""
        WITH items AS (
            SELECT s.WarehouseId, SUM(s.Quantity) AS Units
            FROM inventory.Stock AS s
            WHERE s.Sku = N'قطعه۱۲'
            GROUP BY s.WarehouseId
        )
        SELECT w.Name, i.Units
        FROM inventory.Warehouses AS w JOIN items AS i ON w.Id = i.WarehouseId
        ORDER BY i.Units DESC;
    """, CATALOG)
    assert tables == [("inventory", "Stock"), ("inventory", "Warehouses")]
    assert "N'قطعه۱۲'" in sql
    assert "SUM([s].[Quantity])" in sql


@pytest.mark.parametrize("sql", [
    "SELECT * FROM inventory.Stock; DELETE FROM inventory.Stock",
    "SELECT * INTO inventory.Warehouses FROM inventory.Stock",
    "SELECT * FROM OtherDatabase.inventory.Stock",
    "SELECT * FROM inventory.Stock WHERE Id IN (SELECT object_id FROM sys.objects)",
    "SELECT * FROM inventory.Stock WHERE Id IN (SELECT Id FROM inventory.Secret)",
    "SELECT * FROM inventory.Stock OPTION (MAXDOP 2)",
    "SELECT @@VERSION FROM inventory.Stock",
    "SELECT dbo.CustomFunction(Id) FROM inventory.Stock",
    "SELECT * FROM Stock",
])
def test_erp_validator_rejects_out_of_scope_sql(sql):
    with pytest.raises(ERPReadError):
        validated_sql(sql, CATALOG)


def test_erp_chat_discovers_executes_repairs_and_streams_verified_rows(admin_client, monkeypatch):
    monkeypatch.setattr(settings, "erp_sql_enabled", True)
    assert admin_client.put("/api/admin/settings", json=provider_config(admin_client)).status_code == 200
    monkeypatch.setattr(ERPDatabase, "objects", lambda self: CATALOG)
    queries = []

    def read(self, sql, *, reference):
        queries.append(sql)
        if "Missing" in sql:
            raise ERPReadError("SQL Server could not find a referenced object or column.")
        rendered, tables = validated_sql(sql, self.objects())
        return {"columns": ["Quantity", "ReceivedAt"], "rows": [[17, "2026-12-05T22:15:45Z"]], "executed_sql": rendered,
                "read_at_utc": "2026-12-05T05:30:00+00:00", "tables": [".".join(table) for table in tables],
                "rows_truncated": False, "cells_truncated": False}

    monkeypatch.setattr(ERPDatabase, "read", read)

    def respond(request):
        body = json.loads(request.content)
        assert {tool["function"]["name"] for tool in body["tools"]} == {"inspect_schema", "run_read_query"}
        assert '"۱۴۰۵/۰۹/۱۴": "2026-12-05"' in body["messages"][0]["content"]
        evidence = [json.loads(message["content"]) for message in body["messages"] if message["role"] == "tool"]
        if not evidence:
            return completion(calls=[tool_call("catalog", "inspect_schema", search="stock")])
        if len(evidence) == 1:
            assert evidence[0]["objects"] == [{"schema": "inventory", "name": "Stock", "kind": "table"}]
            return completion(calls=[tool_call("first", "run_read_query", sql="SELECT Missing FROM inventory.Stock")])
        if len(evidence) == 2:
            assert "could not find" in evidence[-1]["error"]
            return completion(calls=[tool_call(
                "wrong_day", "run_read_query",
                sql="SELECT TOP 4 Quantity FROM inventory.Stock WHERE Sku=N'ک-۱۷' AND received='2026-12-04'",
            )])
        if len(evidence) == 3:
            assert "different day" in evidence[-1]["error"]
            return completion(calls=[tool_call(
                "matched_day", "run_read_query",
                sql="SELECT TOP 4 Quantity FROM inventory.Stock WHERE Sku=N'ک-۱۷' AND received='2026-12-05'",
            )])
        assert evidence[-1]["rows"] == [[17, "2026-12-05T22:15:45Z"]]
        return completion("Planner output stays out of the streamed answer.")

    async def stream(provider, messages):
        evidence = json.loads(messages[-1]["content"])
        assert evidence["observations"] == [{
            "records": [{"recorded": [["Quantity", 17], ["Received At", "۱۴۰۵/۰۹/۱۵ ساعت ۰۱:۴۵:۴۵ به وقت تهران"]],
                         "unrecorded": []}],
            "scope_values": ["ک-۱۷", "۱۴۰۵/۰۹/۱۴"], "scope_limits": ["4"], "partial": False,
        }]
        assert evidence["requested_days"] == ["۱۴۰۵/۰۹/۱۴"]
        assert "inventory" not in messages[-1]["content"] and "SELECT" not in messages[-1]["content"]
        assert evidence["investigation_incomplete"] is False
        assert "Use the supplied wording for a known status" in messages[0]["content"]
        yield "The recorded quantity is 17."

    mock_provider(monkeypatch, respond)
    monkeypatch.setattr("app.main.stream", stream)
    chat_id = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(f"/api/conversations/{chat_id}/messages", json={"message": "در ۱۴ آذر ۱۴۰۵ موجودی چقدر بود؟"})
    assert "event: done" in response.text and "event: error" not in response.text
    assert "17" in response.text and "SELECT" not in response.text and "Planner output" not in response.text
    assert "سامانه جامع" in response.text and "پایگاه داده ERP" not in response.text
    answer = admin_client.get(f"/api/conversations/{chat_id}").json()["messages"][-1]
    assert answer["content"] == "The recorded quantity is 17."
    assert answer["attributes"]["routing_mode"] == "erp"
    assert "erp_reads" not in answer["attributes"]
    assert [(step["kind"], step["state"]) for step in answer["attributes"]["research"] if step["kind"] != "answer"] == [
        ("erp_schema", "complete"), ("erp_query", "limited"),
        ("erp_query", "limited"), ("erp_query", "complete"),
    ]
    assert len(queries) == 3
