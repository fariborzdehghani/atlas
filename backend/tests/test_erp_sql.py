import json

import pytest

from app.config import settings
from app.erp_agent import display_date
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
        evidence = [json.loads(message["content"]) for message in body["messages"] if message["role"] == "tool"]
        if not evidence:
            return completion(calls=[tool_call("catalog", "inspect_schema", search="stock")])
        if len(evidence) == 1:
            assert evidence[0]["objects"] == [{"schema": "inventory", "name": "Stock", "kind": "table"}]
            return completion(calls=[tool_call("first", "run_read_query", sql="SELECT Missing FROM inventory.Stock")])
        if len(evidence) == 2:
            assert "could not find" in evidence[-1]["error"]
            return completion(calls=[tool_call("second", "run_read_query", sql="SELECT Quantity FROM inventory.Stock")])
        assert evidence[-1]["rows"] == [[17, "2026-12-05T22:15:45Z"]]
        return completion("Planner output stays out of the streamed answer.")

    async def stream(provider, messages):
        evidence = json.loads(messages[-1]["content"])
        assert evidence["erp_sql_results"][0]["rows"] == [[17, "۱۴۰۵/۰۹/۱۵ ساعت ۰۱:۴۵:۴۵ به وقت تهران"]]
        assert evidence["investigation_incomplete"] is False
        assert "Lead with the business outcome" in messages[0]["content"]
        yield "The recorded quantity is 17."

    mock_provider(monkeypatch, respond)
    monkeypatch.setattr("app.main.stream", stream)
    chat_id = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(f"/api/conversations/{chat_id}/messages", json={"message": "What is in stock?"})
    assert "event: done" in response.text and "event: error" not in response.text
    assert "17" in response.text and "SELECT" not in response.text and "Planner output" not in response.text
    assert "سامانه جامع" in response.text and "پایگاه داده ERP" not in response.text
    answer = admin_client.get(f"/api/conversations/{chat_id}").json()["messages"][-1]
    assert answer["content"] == "The recorded quantity is 17."
    assert answer["attributes"]["routing_mode"] == "erp"
    assert "erp_reads" not in answer["attributes"]
    assert [(step["kind"], step["state"]) for step in answer["attributes"]["research"] if step["kind"] != "answer"] == [
        ("erp_schema", "complete"), ("erp_query", "limited"), ("erp_query", "complete"),
    ]
    assert len(queries) == 2
