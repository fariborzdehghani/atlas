"""Behavioral acceptance tests for the native v5 adaptation."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from app.db import DB, Chunk, Document, KnowledgeBase, User
from app.domain.gateway.routing import extract_tags, unit_pump_list_request
from app.ingestion import process_one, tokenize
from app.modules.asset_actions import AssetSession, asset_actions, bounded_observations
from app.modules.router import catalog_for, equipment_clarification, route
from app.providers import DEFAULTS, ProviderError
from app.retrieval import retrieve, route_documents, unit_pump_list_reply
from sqlalchemy import select

from tests.test_application import provider_config

PROVIDER = {
    "id": "route",
    "kind": "chat",
    "base_url": "http://route.invalid",
    "model": "route",
}
CFG = {**DEFAULTS, "providers": [PROVIDER], "default_chat_id": "route"}


def decision(**values):
    return {
        **dict(
            domain="technical",
            categories=["pumps"],
            equipment=["P-5010"],
            sites=[],
            followup=False,
            scope="equipment",
            context_action="replace",
            assets_required=False,
            companions=False,
        ),
        **values,
    }


def document(db, kb, text="pump pressure instructions", source="", **values):
    doc = Document(
        **{
            "kb_id": kb,
            "title": "Manual",
            "filename": "manual.txt",
            "path": "/unused/manual.txt",
            "status": "ready",
            "domain": "technical",
            "site": "S1",
            "category": "pumps",
            "equipment": ["P-5010"],
            "applicability": "site-specific",
            **values,
        }
    )
    db.add(doc)
    db.flush()
    db.add(
        Chunk(
            document_id=doc.id,
            text=text,
            search_text=" ".join(tokenize(text)),
            ordinal=0,
            source_document_id=source,
        )
    )
    db.commit()
    return doc


def library(client):
    response = client.post("/api/knowledge", json={"name": "مدارک مهندسی"})
    assert response.status_code == 200
    return response.json()["id"]


def model(monkeypatch, result):
    mock = AsyncMock(return_value=json.dumps(result))
    monkeypatch.setattr("app.modules.router.complete", mock)
    return mock


def test_unit_pump_search_reads_each_numbering_family_within_the_selected_site(admin_client, monkeypatch):
    kb = library(admin_client)
    model(monkeypatch, decision(
        equipment=["UNIT-150"], sites=["S150"], scope="equipment",
        retrieval_query="pumps in Unit 150",
    ))
    with DB() as db:
        first = document(db, kb, text="Pump P-1501 A is used for condensate service.", equipment=["P-1501 A"])
        second = document(db, kb, text="Pump P-1502 is the transfer pump.", equipment=["P-1502"])
        document(db, kb, text="Pump P-1503 at another plant.", equipment=["P-1503"], site="S2")
        document(db, kb, text="Pump P-1001 at the same plant.", equipment=["P-1001"])
        user = db.scalar(select(User))
        sources, scope, _, selected = asyncio.run(retrieve(db, user, CFG, [
            {"role": "user", "content": "List the pumps in unit-150 at S1."},
        ]))
        assert scope["sites"] == ["S1"] and not scope["blocked_scope"]
        assert scope["process_units"] == ["150"] and scope["equipment"] == []
        assert {doc.id for doc in selected} == {first.id, second.id}
        assert {source["document_id"] for source in sources} == {first.id, second.id}


def test_direct_unit_pump_list_includes_catalog_tags_missing_from_passages(admin_client, monkeypatch):
    kb = library(admin_client)
    model(monkeypatch, decision(equipment=[], scope="category", context_action="clear"))
    question = "لیست پمپ های واحد 500 رو بهم بده"
    with DB() as db:
        for tags in (["P-5002 A", "P-5002 B"], ["P-5009 A", "P-5009 B"], ["P-5010"]):
            document(db, kb, equipment=tags, text="Pump operation and maintenance")
        document(db, kb, site="S2", equipment=["P-5011"], text="Other site")
        document(db, kb, equipment=["P-5102"], text="Other process unit")
        user = db.scalar(select(User))
        _, scope, _ = asyncio.run(route_documents(
            db, user, CFG, [{"role": "user", "content": question}]
        ))
        reply = unit_pump_list_reply(scope)
        assert all(tag in reply for tag in ("P-5002 A/B", "P-5009 A/B", "P-5010"))
        assert "P-5011" not in reply and "P-5102" not in reply
        assert unit_pump_list_request([{"role": "user", "content": question + " و ظرفیت هر کدام را بگو"}]) is None

        history = [
            {"role": "user", "content": "لیست پمپ های واحد 150 رو بهم بده"},
            {"role": "assistant", "content": "P-1501 A/B/C, P-1502, P-1503 A/B"},
            {"role": "user", "content": "حالا واحد ۵۰۰ رو بگو"},
        ]
        _, scope, mode = asyncio.run(route_documents(db, user, CFG, history))
        assert mode == "catalog-unit-pumps" and scope["process_units"] == ["500"]
        assert unit_pump_list_reply(scope) == reply
        assert unit_pump_list_request(history[1:]) is None
        assert unit_pump_list_request([
            *history[:2], {"role": "user", "content": "Tell me about onboarding"}, history[-1],
        ]) is None


def test_general_technical_procedure_can_retrieve_named_ims_document(admin_client, monkeypatch):
    kb = library(admin_client)
    model(monkeypatch, decision(
        categories=["general"], equipment=[], scope="general", context_action="clear",
        retrieval_query="purpose of the unit startup procedure",
    ))
    with DB() as db:
        source = document(
            db, kb, title="دستورالعمل راه اندازی نرمال واحد متانول.docx", site="", domain="nontechnical",
            category="administration", equipment=[], applicability="unknown",
            text="هدف دستورالعمل راه اندازی واحد متانول تعیین مسئولیت‌ها و مراحل آماده‌سازی است.",
        )
        document(db, kb, title=source.title, text=source.content, site="S2", domain="nontechnical",
                 category="administration", equipment=[])
        user = db.scalar(select(User))
        sources, scope, _, selected = asyncio.run(retrieve(db, user, CFG, [
            {"role": "user", "content": "اهداف دستورالعمل راه اندازی واحد چیست؟"},
        ]))
        assert scope["domain"] == "technical" and scope["sites"] == []
        assert scope["_preferred_company_documents"] == [source.id]
        assert [doc.id for doc in selected] == [source.id]
        assert [passage["document_id"] for passage in sources] == [source.id]


def test_explicit_interlock_tags_recover_an_unresolved_model_route(monkeypatch):
    source = SimpleNamespace(id="diagram", title="Controller wiring", filename="wiring.md",
                             site="S1", domain="technical", category="control-systems",
                             equipment=["I-1200"], applicability="site-specific", attributes={})
    catalog = catalog_for([source])
    model(monkeypatch, decision(categories=[], equipment=[], scope="unresolved",
                               context_action="unresolved", initial_evidence="text"))
    selection, mode = asyncio.run(route(CFG, [
        {"role": "user", "content": "How does interlock I-1200 affect the trip of B-2200?"},
    ], catalog))
    scope = selection["decision"]
    assert mode == "semantic-v5" and not scope["blocked_scope"]
    assert scope["equipment"] == ["I-1200", "B-2200"]
    assert scope["_trace_connections"]
    assert [entry["catalog_id"] for entry in selection["files"]] == [source.id]


def test_operating_phase_context_selects_a_company_procedure_without_changing_circuit_scope(monkeypatch):
    source = SimpleNamespace(id="diagram", title="Controller wiring", filename="wiring.md",
                             site="S1", domain="technical", category="control-systems",
                             equipment=["I-1200"], applicability="site-specific", attributes={})
    procedure = SimpleNamespace(
        id="procedure", title="Normal plant start-up procedure", filename="startup.docx",
        site="", domain="nontechnical", category="general", equipment=[],
        applicability="company-wide", attributes={},
    )
    other_site = SimpleNamespace(**{**vars(procedure), "id": "other", "site": "S2", "applicability": "site-specific"})
    catalog = catalog_for([source, procedure, other_site])
    model(monkeypatch, decision(categories=[], equipment=[], initial_evidence="connections",
                               operating_phase="helium circulation"))
    selected, _ = asyncio.run(route(CFG, [
        {"role": "user", "content": "During helium circulation does interlock I-1200 affect B-2200?"},
    ], catalog))
    assert selected["decision"]["_operating_phase"] == "helium circulation"
    assert selected["decision"]["_context_procedures"] == ["procedure"]
    assert [entry["catalog_id"] for entry in selected["files"]] == [source.id]


@pytest.mark.parametrize(
    "query,expected",
    [
        ("P-1001 A/B-ST", ["P-1001 A", "P-1001 B-ST"]),
        ("P-1001 A-ST / B-ST", ["P-1001 A-ST", "P-1001 B-ST"]),
        ("P-1001 A-ST/B/C-ST", ["P-1001 A-ST", "P-1001 B", "P-1001 C-ST"]),
        ("P-1001 A/B", ["P-1001 A", "P-1001 B"]),
        ("P-1001 ST", ["P-1001 ST"]),
        ("P-1001 III", ["P-1001 III"]),
        ("API 610 and ISO 9001", []),
        ("P-۱۰۰۱ A-ST / B-ST", ["P-1001 A-ST", "P-1001 B-ST"]),
    ],
)
def test_equipment_suffixes_preserve_original_identity(query, expected):
    assert extract_tags(query) == expected


@pytest.mark.parametrize("reference", ["بلوور 1002", "بلوور۱۰۰۲", "بلوئر ۱۰۰۲"])
def test_numbered_persian_blower_reference_routes_to_exact_owner(admin_client, monkeypatch, reference):
    kb = library(admin_client)
    model(monkeypatch, decision(categories=["blowers"], equipment=["FAN-1002"],
                               retrieval_query="B-1002 bearing assembly bottom half of the shell"))
    with DB() as db:
        owner = document(db, kb, text="Place the bottom half of the shell on the shaft.",
                         category="blowers", equipment=["B-1002"])
        document(db, kb, text="Bearing assembly bottom half of the shell", category="blowers",
                 equipment=["B-1003"])
        user = db.scalar(select(User))
        sources, scope, mode, selected = asyncio.run(
            retrieve(db, user, CFG, [{"role": "user", "content":
                                      f"براس سر هم کردن بیرینگ {reference} نیمه پایین پوسته رو چه کار باید بکنیم؟"}])
        )
        assert mode == "semantic-v5" and not scope["blocked_scope"]
        assert scope["equipment"] == ["B-1002"]
        assert [doc.id for doc in selected] == [owner.id]
        assert [source["document_id"] for source in sources] == [owner.id]


@pytest.mark.parametrize("initial_evidence,expected_match", [("text", True), ("text_only", False)])
def test_named_equipment_finds_companion_outside_inferred_category(
    monkeypatch, initial_evidence, expected_match,
):
    def figure(ident, site, title):
        return SimpleNamespace(
            id=ident, title=title, filename=ident + ".md", site=site, domain="technical",
            category="package-units", equipment=[], applicability="site-specific",
            attributes={"catalog_entry": {"figure_catalog_version": "5"}},
        )

    title = "Nitrogen Storage Tank_Data Sheet: original figures"
    catalog = catalog_for([
        figure("datasheet", "S1", title),
        figure("other-site", "S2", title),
        figure("other-device", "S1", "Nitrogen Evaporator"),
    ])
    model(monkeypatch, decision(
        categories=["general"], equipment=[], scope="general", context_action="clear",
        sites=["S1"], retrieval_query="nitrogen storage tank operating pressure",
        document_topic="nitrogen storage tank", initial_evidence=initial_evidence,
    ))
    selected, mode = asyncio.run(route(CFG, [
        {"role": "user", "content": "What is the nitrogen storage tank pressure at S1?"},
    ], catalog))
    assert mode == "semantic-v5"
    assert selected["decision"]["sites"] == ["S1"]
    assert selected["decision"]["equipment"] == []
    expected = ["datasheet"] if expected_match else []
    assert [entry["catalog_id"] for entry in selected["files"]] == expected
    assert selected["decision"].get("_topic_asset_documents", []) == expected


@pytest.mark.parametrize("first_scope", ["category", "unresolved"])
def test_named_equipment_clarification_uses_readable_owners_and_keeps_selected_tag(monkeypatch, first_scope):
    def entry(ident, owner, equipment, *, site="S1", figure=False, category="package-units"):
        return SimpleNamespace(
            id=ident, title="Nitrogen Storage Tank: original figures" if figure else owner,
            filename=ident + ".md", site=site, domain="technical", category=category,
            equipment=equipment, applicability="site-specific",
            attributes={"catalog_entry": {
                "routing_owner_title": owner, **({"figure_catalog_version": 5} if figure else {}),
                "package_id": category, "source_equipment": [owner],
                "source_scopes": [{"package_id": category, "equipment_owner": owner}],
            }},
        )

    first = "PU-7501_Nitrogen Package"
    second = "PU-7502_Nitrigen Package"
    catalog = catalog_for([
        entry("figure", first, [], figure=True),
        entry("first", first, ["PU-7501"]),
        entry("second", second, ["PU-7502"]),
        entry("offsite", "PU-7503_Nitrogen Package", ["PU-7503"], site="S2"),
        entry("filter", "N2 Package", [], category="filters"),
    ])
    query = "nitrogen storage tank operating pressure"
    replies = [
        decision(categories=["tanks"], equipment=[], sites=["S1"], scope=first_scope,
                 context_action="clear", retrieval_query=query, document_topic="nitrogen storage tank"),
        {"quote": "nitrogen storage tank", "indexes": [0, 1]},
        decision(categories=["tanks"], equipment=["PU-7502"], sites=["S1"],
                 references=[{"field": "sites", "value": "S1", "quote": "S1"}],
                 retrieval_query=query + " PU-7502"),
    ]
    complete = AsyncMock(side_effect=[json.dumps(reply) for reply in replies])
    monkeypatch.setattr("app.modules.router.complete", complete)
    conversation = [{"role": "user", "content": "What is the nitrogen storage tank pressure at S1?"}]
    selected, _ = asyncio.run(route(CFG, conversation, catalog))
    assert selected["files"] == []
    scope = selected["decision"]
    assert scope["blocked_scope"] and scope["equipment"] == []
    assert scope["equipment_options"] == ["PU-7501", "PU-7502"]
    owner_prompt = complete.await_args_list[1].args[1][1]["content"]
    assert "PU-7503" not in owner_prompt
    assert "N2 Package" not in owner_prompt

    reply = equipment_clarification(scope)
    conversation += [{"role": "assistant", "content": reply}, {"role": "user", "content": "PU-7502"}]
    selected, _ = asyncio.run(route(CFG, conversation, catalog))
    assert selected["decision"]["equipment"] == ["PU-7502"]
    assert selected["decision"]["_retrieval_query"] == query + " PU-7502"
    assert [doc["catalog_id"] for doc in selected["files"]] == ["second"]


@pytest.mark.parametrize("first_scope", ["category", "unresolved"])
def test_tagless_owner_is_resolved_without_title_match_and_retained_for_followup(monkeypatch, first_scope):
    def owned(ident, owner, *, mixed=False):
        return SimpleNamespace(
            id=ident, title="Operation handbook", filename=f"{ident}.md", site="S1",
            domain="technical", category="package-units", equipment=[], applicability="site-specific",
            attributes={"catalog_entry": {
                "package_id": "utilities", "source_equipment": [owner],
                "source_document": "Operating Handbook",
                "source_scopes": [{"package_id": "utilities", "equipment_owner": "foreign" if mixed else owner}],
            }},
        )

    owner = "Liquid additive skid"
    catalog = catalog_for([owned("intended", owner), owned("shared", owner, mixed=True),
                           owned("other", "Water filtration skid")])
    first = decision(
        equipment=[], categories=["package-units"], scope=first_scope, context_action="clear",
        retrieval_query="liquid additive skid startup", document_topic="liquid additive skid",
        document_task="procedure", document_subjects=["drawings", "invented"],
    )
    followup = decision(
        equipment=[], categories=[], scope="equipment", context_action="retain", followup=True,
        retrieval_query="liquid additive skid shutdown",
    )
    model_call = AsyncMock(side_effect=[
        "invalid JSON", json.dumps(first),
        json.dumps({"quote": "liquid additive skid", "indexes": [0]}), json.dumps(followup),
    ])
    monkeypatch.setattr("app.modules.router.complete", model_call)
    turns = [{"role": "user", "content": "How do I start the liquid additive skid?"}]
    initial, _ = asyncio.run(route(CFG, turns, catalog, context_id=("user", "tagless-test")))
    assert initial["decision"]["equipment"] == []
    assert initial["decision"]["unresolved"] == [] and not initial["decision"]["blocked_scope"]
    assert initial["decision"]["_document_subjects"] == ["drawings", "maintenance", "operation", "specifications"]
    assert [doc["catalog_id"] for doc in initial["files"]] == ["intended"]
    assert "failed JSON" in model_call.await_args_list[1].args[1][-1]["content"]
    turns.append({"role": "user", "content": "And how do I shut it down?"})
    next_route, _ = asyncio.run(route(CFG, turns, catalog, context_id=("user", "tagless-test")))
    assert [doc["catalog_id"] for doc in next_route["files"]] == ["intended"]


def test_topic_switch_keeps_retrieval_grants_out_of_router_history(admin_client, monkeypatch):
    kb = library(admin_client)
    conversation = [{"role": "user", "content": "روش رسوب زدایی تیوب کندانسور چیست؟"}]
    with DB() as db:
        exchanger = document(db, kb, equipment=[], category="exchangers", attributes={
            "catalog_entry": {"document_ids": ["condenser-maintenance-original"]},
        })
        reactor = document(db, kb, equipment=["R-2002"], category="reactors")
        user = db.scalar(select(User))
        first = decision(categories=["exchangers"], equipment=[], scope="category", context_action="clear")
        second = decision(categories=["reactors"], equipment=["R-2002"])
        mock = AsyncMock(side_effect=[json.dumps(first), json.dumps(second)])
        monkeypatch.setattr("app.modules.router.complete", mock)
        _, scope, _ = asyncio.run(route_documents(db, user, CFG, conversation, context_id="switch"))
        assert scope["_source_documents"][exchanger.id] == ["condenser-maintenance-original"]
        conversation.append({"role": "user", "content": "برای تعمیر R-2002 راهکاری داری"})
        docs, scope, mode = asyncio.run(route_documents(db, user, CFG, conversation, context_id="switch"))
        prompt = mock.await_args.args[1][0]["content"]
        assert "Previously verified context" in prompt and "_source_documents" not in prompt
        assert exchanger.id not in prompt and "condenser-maintenance-original" not in prompt
        assert mode == "semantic-v5" and scope["equipment"] == ["R-2002"]
        assert [doc.id for doc in docs] == [reactor.id]


def test_model_failure_blocks_scope_instead_of_keyword_retrieval(
    admin_client, monkeypatch
):
    kb = library(admin_client)
    with DB() as db:
        doc = document(db, kb)
        user = db.scalar(select(User))
        broken = AsyncMock(side_effect=ProviderError("Model unavailable"))
        monkeypatch.setattr("app.modules.router.complete", broken)
        sources, scope, mode, docs = asyncio.run(
            retrieve(
                db, user, CFG, [{"role": "user", "content": "P-5010 pump pressure"}]
            )
        )
        assert sources == [] and docs == [] and scope["blocked_scope"]
        assert mode == "unresolved-v5" and broken.await_count == 2
        sources, scope, _, _ = asyncio.run(
            retrieve(db, user, DEFAULTS, [{"role": "user", "content": "P-5010"}])
        )
        assert not sources and scope["blocked_scope"]


def test_table_shortlist_is_bounded_reused_and_rechecked(admin_client, monkeypatch):
    kb = library(admin_client)
    with DB() as db:
        owner = {"document_ids": ["manual"], "package_id": "pkg", "source_equipment": ["P-5010"]}
        doc = document(db, kb, attributes={"catalog_entry": owner})
        user = db.scalar(select(User))
        session = AssetSession(db, user, CFG, [doc], {}, [])
        rows = [dict(asset_id=f"T:{index:05d}", kind="table", document_id="manual",
                     package_id="pkg", equipment="P-5010", headers=["Speed"]) for index in range(6)]
        rows.append({**rows[0], "asset_id": "T:99999", "document_id": "foreign"})

        def inventory(**kwargs):
            allowed = [row for row in rows if kwargs["asset_allowed"](row)]
            return {"results": allowed, "total_matches": len(allowed)}

        store = SimpleNamespace(catalog={"files": []}, table_inventory=inventory)
        monkeypatch.setattr("app.modules.asset_actions.store_for", lambda cfg: store)
        complete = AsyncMock(side_effect=['{"references":["T:99999"]}', '{"references":["T:00001"]}'])
        monkeypatch.setattr("app.modules.asset_actions.complete", complete)
        cache = {}
        args = {"query": "speed", "kind": "table", "limit": 10}

        async def check():
            first = await session.shortlist_tables(args, PROVIDER, "Operating speed?", cache)
            again = await session.shortlist_tables({**args, "query": "rpm"}, PROVIDER, "Operating speed?", cache)
            return first, again

        first, again = asyncio.run(check())
        assert first == again
        assert [row["reference"] for row in first["results"]] == ["T:00001"]
        assert session.references == {"T:00001"}
        assert first["total_matches"] == 6 and complete.await_count == 2


def test_nontechnical_search_ignores_filenames_subjects_and_equipment_but_preserves_sites(
    admin_client, monkeypatch
):
    kb = library(admin_client)
    model(
        monkeypatch,
        decision(
            domain="nontechnical",
            categories=["administration"],
            equipment=[],
            sites=["S1"],
            scope="general",
            context_action="clear",
        ),
    )
    with DB() as db:
        docs = [
            document(
                db,
                kb,
                text="employee housing allocation",
                domain="nontechnical",
                equipment=[],
                category=category,
                filename=f"{index}a.txt",
                site=site,
                applicability=applicability,
            )
            for index, (category, site, applicability) in enumerate(
                [
                    ("misc", "S1", "site-specific"),
                    ("unclassified", "S1", "site-specific"),
                    ("finance", "S2", "site-specific"),
                    ("general", "", "company-wide"),
                    ("other", "", "unknown"),
                ]
            )
        ]
        user = db.scalar(select(User))
        sources, scope, _, selected = asyncio.run(
            retrieve(
                db,
                user,
                CFG,
                [{"role": "user", "content": "employee housing allocation in S1"}],
            )
        )
        assert {doc.id for doc in selected} == {docs[0].id, docs[1].id, docs[3].id}
        assert {source["document_id"] for source in sources} == {
            doc.id for doc in selected
        }
        assert scope["domain"] == "nontechnical"


def test_site_neutral_employee_question_retrieves_uploaded_procedure(admin_client, monkeypatch):
    kb = library(admin_client)
    model(monkeypatch, decision(
        domain="nontechnical", categories=[], equipment=[], sites=["S1"],
        scope="general", context_action="clear",
    ))
    with DB() as db:
        doc = document(
            db, kb, title="ADP-WI-11 دستورالعمل جامعه پذیری کارکنان جدیدالاستخدام.docx",
            text="جامعه پذیری کارکنان جدید شامل معارفه و آموزش بدو ورود است.",
            domain="nontechnical", category="general", equipment=[], site="", applicability="unknown",
        )
        user = db.scalar(select(User))
        question = "در مورد جامعه‌پذیری کارکنان چی می‌دونی؟"
        sources, scope, _, selected = asyncio.run(retrieve(db, user, CFG, [
            {"role": "user", "content": question},
        ]))
        assert scope["sites"] == [] and not scope["blocked_scope"]
        assert scope["_preferred_company_documents"] == [doc.id]
        assert [item.id for item in selected] == [doc.id]
        assert [passage["document_id"] for passage in sources] == [doc.id]

        sources, scope, _, selected = asyncio.run(retrieve(db, user, CFG, [
            {"role": "user", "content": f"در سایت S1، {question}"},
        ]))
        assert scope["sites"] == ["S1"]
        assert "_preferred_company_documents" not in scope
        assert not selected and not sources


def test_original_manual_isolation_inside_one_uploaded_file(admin_client, monkeypatch):
    kb = library(admin_client)
    model(monkeypatch, decision(equipment=["PCV-700101"], categories=[]))
    with DB() as db:
        doc = document(
            db,
            kb,
            text="PCV-700101 pressure",
            source="original-a",
            attributes={
                "catalog_entry": {
                    "document_ids": ["original-a", "original-b"],
                    "document_tag_mentions": {
                        "original-a": ["PCV-700101"],
                        "original-b": ["PCV-700102"],
                    },
                }
            },
        )
        db.add(
            Chunk(
                document_id=doc.id,
                text="PCV-700102 pressure wrong source",
                search_text="pcv-700102 pressure",
                source_document_id="original-b",
                ordinal=1,
            )
        )
        db.commit()
        sources, scope, _, selected = asyncio.run(
            retrieve(
                db,
                db.scalar(select(User)),
                CFG,
                [{"role": "user", "content": "PCV-700101 pressure"}],
            )
        )
        assert sources and {source["source_document_id"] for source in sources} == {
            "original-a"
        }
        assert scope["_source_documents"][doc.id] == ["original-a"]

        model(monkeypatch, decision(equipment=["P-5010"], categories=[]))
        doc.attributes = {
            "catalog_entry": {
                **doc.attributes["catalog_entry"],
                "document_tag_mentions": {
                    "original-a": ["P-5010", "PCV-700101"],
                    "original-b": ["PCV-700102"],
                },
            }
        }
        db.commit()
        sources, scope, _, _ = asyncio.run(
            retrieve(
                db, db.scalar(select(User)), CFG,
                [{"role": "user", "content": "P-5010 pressure"}],
            )
        )
        assert scope["_source_documents"][doc.id] == ["original-a", "original-b"]
        assert {source["source_document_id"] for source in sources} == {"original-a", "original-b"}


def test_cached_context_never_preserves_revoked_access(admin_client, monkeypatch):
    kb = library(admin_client)
    mock = model(monkeypatch, decision())
    with DB() as db:
        document(db, kb)
        staff = User(
            name="کارشناس",
            email="reader@access.local",
            username="reader",
            password_hash="unused",
            role="user",
            groups=[],
        )
        db.add(staff)
        db.commit()
        first = [{"role": "user", "content": "P-5010 pump pressure"}]
        assert asyncio.run(retrieve(db, staff, CFG, first, context_id="chat"))[0]
        with DB() as another:
            another.get(KnowledgeBase, kb).groups = ["restricted"]
            another.commit()
        second = first + [
            {"role": "assistant", "content": "Pressure"},
            {"role": "user", "content": "What about its seals?"},
        ]
        assert asyncio.run(retrieve(db, staff, CFG, second, context_id="chat"))[0] == []
        assert mock.await_count == 1


def test_verified_conversation_context_is_reused_and_inventory_changes_invalidate_it(
    monkeypatch,
):
    doc = SimpleNamespace(
        id="manual",
        site="S1",
        domain="technical",
        category="pumps",
        equipment=["P-5010"],
        title="Pump",
        filename="pump.md",
        attributes={},
        applicability="site-specific",
    )
    catalog = catalog_for([doc])
    first = [{"role": "user", "content": "P-5010 in S1"}]
    mock = model(monkeypatch, decision(sites=["S1"]))
    assert asyncio.run(route(CFG, first, catalog, context_id=("user", "chat")))[0][
        "files"
    ]
    mock.return_value = json.dumps(
        decision(
            followup=True,
            context_action="retain",
            sites=["S1"],
            references=[
                {"field": "equipment", "value": "P-5010", "quote": first[0]["content"]},
                {"field": "sites", "value": "S1", "quote": first[0]["content"]},
            ],
        )
    )
    second = first + [
        {"role": "assistant", "content": "Answer"},
        {"role": "user", "content": "What about its seals?"},
    ]
    selected, _ = asyncio.run(route(CFG, second, catalog, context_id=("user", "chat")))
    assert selected["decision"]["equipment"] == ["P-5010"] and selected["decision"][
        "sites"
    ] == ["S1"]
    assert "Previously verified context" in mock.call_args.args[1][0]["content"]
    doc.title = "Changed metadata"
    asyncio.run(route(CFG, second, catalog_for([doc]), context_id=("user", "chat")))
    assert "Previously verified context" not in mock.call_args.args[1][0]["content"]
    asyncio.run(route(CFG, second, catalog, context_id=("other-user", "chat")))
    assert "Previously verified context" not in mock.call_args.args[1][0]["content"]


def csv_asset(client, kb, **fields):
    response = client.post(
        "/api/documents",
        data={
            "kb_id": kb,
            "title": "مشخصات PCV-700101",
            "equipment": "PCV-700101",
            "category": "control-valves",
            **fields,
        },
        files={
            "file": (
                "valves.csv",
                b"Tag,Value,Unit\nPCV-700101,001.20,bar\nPCV-700102,007,bar\n",
                "text/csv",
            )
        },
    )
    assert response.status_code == 200
    assert asyncio.run(process_one())
    return response.json()["id"]


def test_cells_require_inspection_and_exact_component_row(admin_client):
    kb = library(admin_client)
    reference = csv_asset(admin_client, kb)
    with DB() as db:
        session = AssetSession(
            db,
            db.scalar(select(User)),
            CFG,
            [db.get(Document, reference)],
            {"equipment": ["PCV-700101"]},
            [],
        )
        with pytest.raises(ValueError, match="Inspect"):
            session.cell({"table_id": reference, "column": "Value", "row_index": 0})
        session.table({"table_id": reference, "limit": 1})
        with pytest.raises(ValueError, match="inspected"):
            session.cell({"table_id": reference, "column": "Value", "row_index": 1})
        result = session.cell(
            {"table_id": reference, "column": "Value", "row_index": 0}
        )
        assert result["value"] == "001.20" and result["column_index"] == 1
        session.table({"table_id": reference, "offset": 1, "limit": 1})
        with pytest.raises(ValueError, match="different component"):
            session.cell({"table_id": reference, "column": "Value", "row_index": 1})
        with pytest.raises(ValueError, match="Quote"):
            session.quote(reference, "1.2")
        session.quote(reference, "001.20")
        assert len([item for item in session.items if item["kind"] == "value"]) == 1


def test_asset_loop_recovers_from_uninspected_cell_and_returns_verified_value(
    admin_client, monkeypatch
):
    kb = library(admin_client)
    reference = csv_asset(admin_client, kb)
    steps = [
        {
            "tool": "get_table_value",
            "arguments": {"table_id": reference, "column": "Value", "row_index": 0},
        },
        {"tool": "get_table", "arguments": {"table_id": reference, "limit": 1}},
        {
            "tool": "finish",
            "arguments": {},
            "evidence": [{"source": reference, "quote": "001.20"}],
        },
    ]
    mock = AsyncMock(side_effect=[json.dumps(step) for step in steps])
    monkeypatch.setattr("app.modules.asset_actions.complete", mock)
    with DB() as db:
        result = asyncio.run(
            asset_actions(
                db,
                db.scalar(select(User)),
                CFG,
                PROVIDER,
                [{"role": "user", "content": "Read the exact value for PCV-700101"}],
                [],
                [db.get(Document, reference)],
                {"assets_required": True, "equipment": ["PCV-700101"]},
            )
        )
        assert result["status"] == "completed"
        assert [
            item["value"] for item in result["items"] if item["kind"] == "value"
        ] == ["001.20"]
        assert mock.await_count == 3
        assert "Inspect the table" in mock.call_args_list[1].args[1][1]["content"]


def test_finished_asset_search_without_delivery_reports_unverified_without_retry(
    admin_client, monkeypatch
):
    kb = library(admin_client)
    reference = csv_asset(admin_client, kb)
    mock = AsyncMock(side_effect=[
        json.dumps({"tool": "search_assets", "arguments": {
            "kind": "table", "query": "unmatched topic"}}),
        json.dumps({"tool": "finish", "arguments": {}}),
    ])
    monkeypatch.setattr("app.modules.asset_actions.complete", mock)
    with DB() as db:
        result = asyncio.run(asset_actions(
            db, db.scalar(select(User)), CFG, PROVIDER,
            [{"role": "user", "content": "Find the supporting table"}],
            [{"text": "FULL_CORPUS_TEXT " * 20000, "page": 1}],
            [db.get(Document, reference)], {"assets_required": True,
                "_internal_permission_map": "PRIVATE_SCOPE " * 20000},
            text_answer="The text answer was already delivered.",
        ))
    assert mock.await_count == 2
    assert result["status"] == "no_verified_assets" and not result["items"]
    assert "unresolved" in result["reason"]
    payload = json.loads(mock.call_args_list[0].args[1][1]["content"])
    assert payload["text_answer"] == "The text answer was already delivered."
    assert "FULL_CORPUS_TEXT" not in json.dumps(payload)
    assert "PRIVATE_SCOPE" not in json.dumps(payload)


def test_asset_observations_are_bounded_without_truncating_exact_cells():
    rows = [["001.20", "Preserve units and notes"], ["oversized cell " * 2000]]
    original = [{"tool": "get_table", "arguments": {"offset": 0},
                 "result": {"headers": ["Value", "Note"], "rows": rows,
                            "total_rows": 2}}]
    compact = bounded_observations(original, budget=1000)
    result = compact[0]["result"]
    assert result["rows"] == rows[:1]
    assert result["omitted_rows"] == 1
    assert result["total_rows"] == 2
    assert original[0]["result"]["rows"] == rows
    assert len(json.dumps(compact, ensure_ascii=False)) < 1000


def test_ordinary_questions_skip_asset_planning_even_when_references_exist(
    admin_client, monkeypatch
):
    kb = library(admin_client)
    reference = csv_asset(admin_client, kb)
    mock = AsyncMock()
    monkeypatch.setattr("app.modules.asset_actions.complete", mock)
    with DB() as db:
        result = asyncio.run(
            asset_actions(
                db,
                db.scalar(select(User)),
                CFG,
                PROVIDER,
                [
                    {
                        "role": "user",
                        "content": "Explain the valve in prose; do not open tables",
                    }
                ],
                [{"text": "T:00001"}],
                [db.get(Document, reference)],
                {"assets_required": False},
            )
        )
        assert result["status"] == "not_required" and not result["items"]
        mock.assert_not_awaited()


def test_followup_search_uses_verified_identity_and_translated_topic(admin_client, monkeypatch):
    kb = library(admin_client)
    model(monkeypatch, decision(
        followup=True, context_action="retain", retrieval_query="P-5010 nozzle orientation",
        references=[{"field": "equipment", "value": "P-5010", "quote": "P-5010"}],
    ))
    with DB() as db:
        expected = document(db, kb, text="P-5010 nozzle orientation horizontal")
        document(db, kb, text="P-9999 nozzle orientation vertical", equipment=["P-9999"])
        sources, scope, _, _ = asyncio.run(retrieve(db, db.scalar(select(User)), CFG, [
            {"role": "user", "content": "P-5010"},
            {"role": "assistant", "content": "Pump information"},
            {"role": "user", "content": "موقعیت نازل هاش رو می دونی؟"},
        ]))
        assert scope["equipment"] == ["P-5010"]
        assert scope["_retrieval_query"] == "P-5010 nozzle orientation"
        assert sources and {item["document_id"] for item in sources} == {expected.id}


def test_rewritten_query_cannot_introduce_other_equipment(admin_client, monkeypatch):
    kb = library(admin_client)
    model(monkeypatch, decision(retrieval_query="P-9999 nozzle orientation"))
    with DB() as db:
        doc = document(db, kb)
        selected, _ = asyncio.run(route(CFG, [{"role": "user", "content": "P-5010"}], catalog_for([doc])))
        assert "_retrieval_query" not in selected["decision"]


def test_asset_model_timeout_stops_retrying_and_preserves_response_path(admin_client, monkeypatch):
    kb = library(admin_client)
    reference = csv_asset(admin_client, kb)

    async def slow(*args, **kwargs):
        await asyncio.sleep(3600)

    mock = AsyncMock(side_effect=slow)
    monkeypatch.setattr("app.modules.asset_actions.complete", mock)
    monkeypatch.setattr("app.modules.asset_actions.ASSET_TIMEOUT_SECONDS", 1)
    with DB() as db:
        result = asyncio.run(asset_actions(
            db, db.scalar(select(User)), CFG, PROVIDER,
            [{"role": "user", "content": "Read the exact cell"}], [],
            [db.get(Document, reference)], {"assets_required": True},
        ))
    assert result["status"] == "time_limit"
    assert mock.await_count == 1 and not result["items"]


def test_json_model_calls_request_structured_provider_output(monkeypatch):
    import httpx
    from app.providers import complete

    original = httpx.AsyncClient

    def handle(request):
        body = json.loads(request.content)
        assert body["response_format"] == {"type": "json_object"}
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"tool":"finish"}'}}]})

    monkeypatch.setattr("app.providers.httpx.AsyncClient", lambda **kwargs: original(
        transport=httpx.MockTransport(handle), **kwargs,
    ))
    assert asyncio.run(complete(PROVIDER, [{"role": "user", "content": "JSON"}], json_mode=True)) == '{"tool":"finish"}'


def test_asset_search_rechecks_access_without_per_result_database_reads(admin_client, monkeypatch):
    kb = library(admin_client)
    with DB() as db:
        doc = document(db, kb, attributes={"catalog_entry": {"document_ids": ["original"]}})
        requests = []

        def search(query, **kwargs):
            requests.append(query)
            return {"results": [{"asset_id": "T:00001"}], "total_matches": 1}

        monkeypatch.setattr("app.modules.asset_actions.store_for", lambda cfg: SimpleNamespace(
            catalog={"files": []}, search=search,
        ))
        session = AssetSession(db, db.scalar(select(User)), CFG, [doc], {"equipment": ["P-5010"]}, [])
        from unittest.mock import Mock
        owner = Mock(side_effect=AssertionError("Discovery must not reload access for every result"))
        monkeypatch.setattr(session, "owner", owner)
        result = session.search({"query": "P-5010 nozzle", "kind": "table"})
        assert requests == ["nozzle"] and result["complete"]
        owner.assert_not_called()


def test_native_asset_search_does_not_retain_unreadable_documents(admin_client):
    kb = library(admin_client)
    reference = csv_asset(admin_client, kb)
    with DB() as db:
        doc = db.get(Document, reference)
        session = AssetSession(db, db.scalar(select(User)), CFG, [doc], {}, [])
        assert session.search({"query": "Value", "kind": "table"})["results"]
        doc.status = "error"
        db.commit()
        assert session.search({"query": "Value", "kind": "table"})["results"] == []


def test_chat_ordinary_request_uses_one_routing_call_and_no_asset_planner(
    admin_client, monkeypatch
):
    kb = library(admin_client)
    provider_config(admin_client)
    with DB() as db:
        document(db, kb, text="P-5010 pump pressure")
    router = model(monkeypatch, decision())
    planner = AsyncMock()
    monkeypatch.setattr("app.main.asset_actions", planner)

    async def stream(*args):
        yield "پاسخ بر اساس منبع [1]"

    monkeypatch.setattr("app.main.stream", stream)
    chat = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(
        f"/api/conversations/{chat}/messages", json={"message": "P-5010 pump pressure"}
    )
    assert response.status_code == 200 and "event: done" in response.text
    assert router.await_count == 1
    planner.assert_not_awaited()
    assert "در حال بررسی جدول" not in response.text


def test_chat_with_only_a_verified_table_value_writes_one_grounded_answer(admin_client, monkeypatch):
    provider_config(admin_client)
    lookup = AsyncMock(return_value=(
        [], {"domain": "technical", "assets_required": True}, "semantic-v5", [object()],
    ))
    monkeypatch.setattr("app.main.retrieve", lookup)
    asset = {"kind": "value", "reference": "T:00001", "value": "12 bar"}
    planner = AsyncMock(return_value={"status": "completed", "items": [asset]})
    monkeypatch.setattr("app.main.asset_actions", planner)
    prompts = []

    async def stream(provider, messages):
        prompts.append(messages)
        assert "12 bar" in messages[0]["content"]
        assert messages[-1]["role"] == "user"
        yield "12 bar [table:T:00001]"

    monkeypatch.setattr("app.main.stream", stream)
    chat = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(f"/api/conversations/{chat}/messages", json={"message": "Pump pressure?"})
    assert response.text.index("event: asset") < response.text.index("event: token")
    assert len(prompts) == 1
    assert "event: done" in response.text


def test_chat_can_answer_ordinary_conversation_with_routing_disabled(admin_client, monkeypatch):
    provider_config(admin_client)
    monkeypatch.setattr("app.main.retrieve", AsyncMock(return_value=([], {"domain": "mixed"}, "disabled", [])))

    async def stream(*args):
        yield "Hello."

    monkeypatch.setattr("app.main.stream", stream)
    chat = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(f"/api/conversations/{chat}/messages", json={"message": "Hello!"})
    assert "Hello." in response.text and "event: done" in response.text


@pytest.mark.parametrize("outcome", ["completed", "time_limit", "error"])
def test_chat_streams_text_before_asset_search_and_preserves_it(
    admin_client, monkeypatch, outcome
):
    kb = library(admin_client)
    provider_config(admin_client)
    with DB() as db:
        document(db, kb, text="P-5010 pump pressure instructions")
    model(monkeypatch, decision(assets_required=True))
    order = []
    prompts = []
    asset = {"kind": "value", "reference": "T:00001", "value": "12 bar"}

    async def stream(provider, messages):
        prompts.append(messages)
        if len(prompts) == 1:
            assert not order
            assert "pump pressure instructions" in messages[0]["content"]
            assert "<tool_results>" not in messages[0]["content"]
            yield "Knowledge text answer [1]."
            order.append("text_finished")
        else:
            assert order == ["text_finished", "assets"]
            assert messages[-1]["content"] == "Knowledge text answer [1]."
            assert "Append only a short" in messages[0]["content"]
            yield "Verified asset supplement."

    async def planner(*args):
        assert order == ["text_finished"]
        assert args[-1] == "Knowledge text answer [1]."
        order.append("assets")
        if outcome == "error":
            raise ProviderError("Asset provider unavailable")
        return {"status": outcome, "items": [asset] if outcome == "completed" else [],
                "reason": "Lookup result", "steps": []}

    monkeypatch.setattr("app.main.stream", stream)
    monkeypatch.setattr("app.main.asset_actions", planner)
    chat = admin_client.post("/api/conversations", json={}).json()["id"]
    response = admin_client.post(
        f"/api/conversations/{chat}/messages",
        json={"message": "P-5010 pump pressure and original table"},
    )
    assert order == ["text_finished", "assets"]
    events = [json.loads(line[6:]) for line in response.text.splitlines()
              if line.startswith("data: ")]
    assert response.text.index("Knowledge text answer") < response.text.index(
        "event: asset" if outcome == "completed" else
        "event: error" if outcome == "error" else "Verified asset supplement"
    )
    saved = admin_client.get(f"/api/conversations/{chat}").json()["messages"][-1]
    if outcome == "error":
        assert len(prompts) == 1
        assert saved["content"] == "Knowledge text answer [1]."
        assert saved["attributes"]["status"] == "error"
    else:
        assert len(prompts) == 2
        assert saved["content"] == "Knowledge text answer [1].\n\nVerified asset supplement."
        assert saved["attributes"]["asset_action"]["status"] == outcome
        assert saved["attributes"]["assets"] == ([asset] if outcome == "completed" else [])
        assert events[-1].get("id") == saved["id"]


def test_ordered_figures_require_relevance_review_and_commit_once(
    admin_client, monkeypatch, tmp_path
):
    from PIL import Image

    kb = library(admin_client)
    references = []
    for name in ["Pump characteristics", "Seal drawing"]:
        path = tmp_path / (name + ".png")
        Image.new("RGB", (10, 10), "white").save(path)
        response = admin_client.post(
            "/api/documents",
            data={
                "kb_id": kb,
                "title": name,
                "equipment": "P-5010",
                "category": "pumps",
            },
            files={"file": (path.name, path.read_bytes(), "image/png")},
        )
        assert response.status_code == 200 and asyncio.run(process_one())
        references.append(response.json()["id"])
    review = AsyncMock(
        side_effect=[json.dumps({"approved": False}), json.dumps({"approved": True})]
    )
    monkeypatch.setattr("app.modules.asset_actions.complete", review)
    with DB() as db:
        docs = [db.get(Document, ref) for ref in references]
        session = AssetSession(db, db.scalar(select(User)), CFG, docs, {}, [])
        selected = list(reversed(references))
        with pytest.raises(ValueError, match="relevance"):
            asyncio.run(
                session.figures(
                    {"figure_ids": selected},
                    PROVIDER,
                    [
                        {
                            "role": "user",
                            "content": "Show the seal drawing then pump characteristics",
                        }
                    ],
                    [],
                )
            )
        assert not session.items
        output = asyncio.run(
            session.figures(
                {"figure_ids": selected},
                PROVIDER,
                [
                    {
                        "role": "user",
                        "content": "Show the seal drawing then pump characteristics",
                    }
                ],
                [],
            )
        )
        assert [item["reference"] for item in output["figures"]] == selected
        with pytest.raises(ValueError, match="committed"):
            asyncio.run(session.figures({"figure_ids": references}, PROVIDER, [], []))


def test_reviewed_complete_figure_request_skips_redundant_finish_call(admin_client, monkeypatch, tmp_path):
    from PIL import Image

    kb = library(admin_client)
    path = tmp_path / "nozzle.png"
    Image.new("RGB", (10, 10), "white").save(path)
    with DB() as db:
        doc = document(db, kb, title="Nozzle drawing", path=str(path), attributes={"figure": True})
        mock = AsyncMock(side_effect=[
            json.dumps({"tool": "show_figures", "arguments": {"figure_ids": [doc.id]}}),
            json.dumps({"approved": True, "request_satisfied": True}),
        ])
        monkeypatch.setattr("app.modules.asset_actions.complete", mock)
        result = asyncio.run(asset_actions(
            db, db.scalar(select(User)), CFG, PROVIDER,
            [{"role": "user", "content": "Show the nozzle drawing"}], [], [doc],
            {"assets_required": True},
        ))
        assert result["status"] == "completed"
        assert result["items"][0]["reference"] == doc.id
        assert mock.await_count == 2


def test_incomplete_search_cannot_authorize_new_references(admin_client, monkeypatch):
    kb = library(admin_client)
    with DB() as db:
        doc = document(
            db, kb, attributes={"catalog_entry": {"document_ids": ["original"]}}
        )
        user = db.scalar(select(User))
        store = SimpleNamespace(
            catalog={"files": []},
            search=lambda *args, **kwargs: {
                "results": [
                    {"asset_id": "T:00001", "document_id": "original", "kind": "table"}
                ],
                "total_matches": 51,
            }
        )
        monkeypatch.setattr("app.modules.asset_actions.store_for", lambda cfg: store)
        session = AssetSession(db, user, CFG, [doc], {}, [])
        monkeypatch.setattr(
            session,
            "owner",
            lambda reference, kind=None: ({"kind": "table"}, None, doc),
        )
        result = session.search(
            {"query": "characteristics", "kind": "table", "limit": 50}
        )
        assert not result["complete"] and "T:00001" not in session.references
        with pytest.raises(ValueError, match="complete scoped search"):
            session.metadata("T:00001", "table")
        store.search = lambda *args, **kwargs: {
            "results": [
                {"asset_id": "T:00001", "document_id": "original", "kind": "table"}
            ],
            "total_matches": 1,
        }
        assert session.search({"query": "characteristics", "kind": "table"})["complete"]
        assert "T:00001" in session.references


def test_complete_figures_survive_incomplete_combined_table_search(admin_client, monkeypatch):
    kb = library(admin_client)
    with DB() as db:
        doc = document(db, kb, attributes={"catalog_entry": {"document_ids": ["original"]}})

        def search(*args, kind, **kwargs):
            return {
                "results": [{"asset_id": "F:00001" if kind == "figure" else "T:00001", "kind": kind}],
                "total_matches": 1 if kind == "figure" else 51,
            }

        monkeypatch.setattr("app.modules.asset_actions.store_for", lambda cfg: SimpleNamespace(
            catalog={"files": []}, search=search,
        ))
        session = AssetSession(db, db.scalar(select(User)), CFG, [doc], {}, [])
        result = session.search({"query": "drawing", "kind": "all"})
        assert not result["complete"] and result["complete_kinds"] == ["figure"]
        assert "F:00001" in session.references and "T:00001" not in session.references


def test_agent_reads_a_returned_table_when_search_is_truncated(admin_client, monkeypatch):
    kb = library(admin_client)
    reference = "T:00001"
    asset = {"asset_id": reference, "document_id": "original", "kind": "table"}
    module = "app.modules.asset_actions"
    monkeypatch.setattr(f"{module}.store_for", lambda cfg: SimpleNamespace(
        catalog={"files": []},
        search=lambda *args, **kwargs: {"results": [asset], "total_matches": 124},
    ))
    headers = ["Symptom", "Possible Causes"]
    row = ["Fan flow volume insufficient", "Inlet or outlet pipework blocked"]
    source = {"source_page": 15}
    monkeypatch.setattr(f"{module}.table_read", Mock(return_value={
        "headers": headers, "rows": [row], "source": source,
    }))
    monkeypatch.setattr(f"{module}.table_value", Mock(return_value={
        "row_index": 0, "column_index": 1, "header": headers[1],
        "value": row[1], "row": row, "source": source,
    }))
    steps = [
        {"tool": "search_assets", "arguments": {"query": row[0], "kind": "table"}},
        {"tool": "get_table", "arguments": {"table_id": "T:00002"}},
        {"tool": "get_table", "arguments": {"table_id": reference}},
        {"tool": "finish", "arguments": {}, "evidence": [{"source": reference, "quote": row[1]}]},
    ]
    monkeypatch.setattr(f"{module}.complete", AsyncMock(side_effect=map(json.dumps, steps)))
    with DB() as db:
        doc = document(db, kb, attributes={"catalog_entry": {"document_ids": ["original"]}})
        owner = Mock(return_value=(asset, None, doc))
        monkeypatch.setattr(AssetSession, "owner", owner)
        result = asyncio.run(asset_actions(
            db, db.scalar(select(User)), CFG, PROVIDER,
            [{"role": "user", "content": row[0]}], [], [doc],
            {"assets_required": True}, research_question=row[0],
        ))

    assert result["status"] == "completed"
    assert [item["kind"] for item in result["items"]] == ["table", "value"]
    assert result["items"][1]["value"] == row[1]
    assert [call.args for call in owner.call_args_list] == [(reference, "table")] * 2


def test_agent_can_inspect_one_scoped_figure_from_an_incomplete_search(admin_client, monkeypatch):
    kb = library(admin_client)
    with DB() as db:
        doc = document(db, kb, attributes={"catalog_entry": {"document_ids": ["original"]}})
        candidate = {"asset_id": "F:00001", "kind": "figure"}
        monkeypatch.setattr("app.modules.asset_actions.store_for", lambda cfg: SimpleNamespace(
            catalog={"files": []},
            search=lambda *args, **kwargs: {"results": [candidate], "total_matches": 8},
        ))
        session = AssetSession(db, db.scalar(select(User)), CFG, [doc], {}, [])
        owner = Mock(return_value=(candidate, None, doc))
        monkeypatch.setattr(session, "owner", owner)

        result = session.search({"query": "drawing", "kind": "figure", "limit": 1})
        assert not result["complete"] and "F:00001" not in session.references
        with pytest.raises(ValueError, match="complete scoped search"):
            session.metadata("F:00001", "figure")
        with pytest.raises(ValueError, match="complete scoped search"):
            session.metadata("F:00002", "figure", inspect_candidate=True)
        assert session.metadata("F:00001", "figure", inspect_candidate=True) == candidate
        owner.assert_called_once_with("F:00001", "figure")


def test_single_diagram_selection_can_include_a_scoped_linked_sheet(admin_client, monkeypatch):
    kb = library(admin_client)
    references = ["F:00001", "F:00002"]
    with DB() as db:
        doc = document(db, kb, attributes={"catalog_entry": {"document_ids": ["original"]}})
        search = Mock(return_value={
            "results": [
                {"asset_id": references[0], "kind": "figure"},
                {"asset_id": references[1], "kind": "figure", "linked_figures": [
                    {"reference": references[0], "shared_signals": ["LINK_SIGNAL"]},
                ]},
            ],
            "total_matches": 20,
        })
        monkeypatch.setattr("app.modules.asset_actions.store_for", lambda cfg: SimpleNamespace(
            catalog={"files": []}, search=search,
        ))

        async def read(session, args, provider, question, **kwargs):
            assert kwargs["diagram"] is True
            return {"reference": args["figure_id"], "reading": "Read image", "status": "inspected"}

        monkeypatch.setattr(AssetSession, "read_figure", read)
        query = "Trace the signal from controller to the actuator."
        model_call = AsyncMock(side_effect=[
            json.dumps({"tool": "search_assets", "arguments": {"kind": "figure", "query": query}}),
            json.dumps({"tool": "inspect_figure", "arguments": {"figure_id": references[0]}}),
            '{"tool":"finish","arguments":{}}',
        ])
        monkeypatch.setattr("app.modules.asset_actions.complete", model_call)
        result = asyncio.run(asset_actions(
            db, db.scalar(select(User)), CFG, PROVIDER,
            [{"role": "user", "content": query}], [], [doc],
            {"assets_required": True, "_logic_diagram": True}, research_question=query,
        ))
    assert search.call_args.args == (query,)
    assert search.call_args.kwargs["kind"] == "figure"
    assert [row["reference"] for row in result["visual_evidence"]] == references
    assert model_call.await_count == 3


@pytest.mark.parametrize("timeout_at", ["relay", "last"])
def test_asset_planner_follows_a_relay_with_a_different_signal_prefix(admin_client, monkeypatch, timeout_at):
    kb = library(admin_client)
    first, relay, last = "F:00001", "F:00002", "F:00003"
    figures = {
        first: ("P5010_LOCAL_SWITCH", "P5010_TRANSFER", "Section stop"),
        relay: ("P5010_TRANSFER", "SERVICE_SIGNAL", "Service relay"),
        last: ("SERVICE_SIGNAL", "OUTPUT_CMD", "Drive stop"),
    }
    follow = Mock(side_effect=[
        [{"reference": relay, "signals": ["P5010_TRANSFER"]}],
        [{"reference": last, "signals": ["SERVICE_SIGNAL"]}],
        [],
    ])
    monkeypatch.setattr("app.modules.asset_actions.store_for", lambda cfg: SimpleNamespace(
        catalog={"files": []}, follow_figure_signals=follow,
    ))
    timed_out = set()

    async def read(session, args, provider, question, *, focus_signals, **kwargs):
        reference = args["figure_id"]
        origin, output, label = figures[reference]
        assert tuple(focus_signals) == (() if reference == first else (origin,))
        if reference == {"relay": relay, "last": last}[timeout_at] and reference not in timed_out:
            timed_out.add(reference)
            raise TimeoutError
        session.diagram_sources[reference] = ({"asset_id": reference}, "package")
        return {
            "reference": reference, "status": "inspected", "reading": label,
            "diagram": {"inputs": {origin: origin}, "outputs": {output: label},
                        "paths": [(origin, output)]},
        }

    monkeypatch.setattr(AssetSession, "read_figure", read)
    planner = AsyncMock(side_effect=[
        json.dumps({"tool": "inspect_figure", "arguments": {"figure_id": first}}),
        '{"tool":"finish","arguments":{}}',
    ])
    monkeypatch.setattr("app.modules.asset_actions.complete", planner)
    query = "Which connections lead from the switch to the drive?"
    memory = {}
    with DB() as db:
        doc = document(db, kb, attributes={"catalog_entry": {"document_ids": ["original"]}})
        args = (
            db, db.scalar(select(User)), CFG, PROVIDER, [{"role": "user", "content": query}],
            [{"text": f"See [{first}]"}], [doc],
            {"assets_required": True, "_logic_diagram": True, "equipment": ["P-5010"]},
        )
        result = asyncio.run(asset_actions(*args, research_question=query, memory=memory))
        resumed = asyncio.run(asset_actions(*args, research_question=query, memory=memory))
    assert [row["reference"] for row in result["visual_evidence"]] == (
        [first, relay] if timeout_at == "relay" else [first, relay, last]
    )
    assert result["pending_diagrams"] is True
    assert result["command_outputs_reached"] is True
    assert [row["reference"] for row in resumed["visual_evidence"]] == (
        [relay, last] if timeout_at == "relay" else [last]
    )
    assert resumed["visual_evidence"][0]["status"] == "inspected"
    assert resumed["command_outputs_reached"] is True
    assert "pending_diagrams" not in resumed
    first_call = follow.call_args_list[0]
    assert first_call.args[0][0][1] == {"P5010_LOCAL_SWITCH", "P5010_TRANSFER"}
    assert first_call.kwargs["preferred_signals"] == {"P5010_TRANSFER"}
    second = follow.call_args_list[1]
    assert second.args[0][-1][1] == {"SERVICE_SIGNAL"}
    assert second.kwargs["registry_scope"] == {"package"}
    assert planner.await_count == 2


@pytest.mark.parametrize("wired", [True, False])
def test_signal_tracing_rejects_prose_in_place_of_a_circuit(admin_client, monkeypatch, tmp_path, wired):
    from PIL import Image

    kb = library(admin_client)
    reference = "F:00001"
    path = tmp_path / "source.png"
    Image.new("RGB", (100, 100), "white").save(path)
    with DB() as db:
        doc = document(db, kb, attributes={"catalog_entry": {"document_ids": ["original"]}})
        session = AssetSession(db, db.scalar(select(User)), CFG, [doc], {}, [{"text": f"See [{reference}]"}])
        asset = {"kind": "figure", "document_id": "original", "title": "Control source",
                 "figure_metadata": {"visible_text": "INPUT\n&\nOUTPUT" if wired else "Pump layout"}}
        monkeypatch.setattr(session, "owner", Mock(return_value=(asset, path, doc)))
        vision = AsyncMock(return_value=json.dumps({
            "kind": "observation", "reading": "Requested equipment tags are absent from this image.",
        }))
        monkeypatch.setattr("app.modules.asset_actions.inspect_figure", vision)
        reading = asyncio.run(session.read_figure(
            {"figure_id": reference}, PROVIDER, "What stops F-9001 and F-9002?", diagram=True,
        ))
    assert vision.await_args.kwargs["require_diagram"] is wired
    if wired:
        assert reading["status"] == "inspection_unavailable"
        assert reading["reading"] == ""
        assert reading["error_code"] == "diagram_reading"
    else:
        assert reading["status"] == "inspected"


def test_agent_stops_rephrased_searches_that_keep_returning_the_same_figures(admin_client, monkeypatch):
    kb = library(admin_client)
    queries = ["component layout", "assembly drawing", "equipment arrangement"]
    with DB() as db:
        doc = document(db, kb, attributes={"catalog_entry": {"document_ids": ["original"]}})
        search = Mock(return_value={
            "results": [{"asset_id": "F:00001", "kind": "figure"}], "total_matches": 1,
        })
        monkeypatch.setattr("app.modules.asset_actions.store_for", lambda cfg: SimpleNamespace(
            catalog={"files": []}, search=search,
        ))
        planner = AsyncMock(side_effect=[
            json.dumps({"tool": "search_assets", "arguments": {"kind": "figure", "query": query}})
            for query in queries
        ])
        monkeypatch.setattr("app.modules.asset_actions.complete", planner)
        result = asyncio.run(asset_actions(
            db, db.scalar(select(User)), CFG, PROVIDER,
            [{"role": "user", "content": "Where is the upper connection?"}], [], [doc],
            {"assets_required": True}, research_question="Locate the upper connection.", memory={},
        ))
    assert result["status"] == "no_new_candidates"
    assert planner.await_count == search.call_count == 3
    assert "no new candidates" in planner.await_args.args[1][-1]["content"]


def test_combined_limit_cannot_mark_truncated_kind_complete(admin_client, monkeypatch):
    kb = library(admin_client)
    with DB() as db:
        doc = document(db, kb, attributes={"catalog_entry": {"document_ids": ["original"]}})

        def search(*args, kind, **kwargs):
            prefix = "F" if kind == "figure" else "T"
            return {
                "results": [{"asset_id": f"{prefix}:{i:05}", "kind": kind} for i in range(30)],
                "total_matches": 30,
            }

        monkeypatch.setattr("app.modules.asset_actions.store_for", lambda cfg: SimpleNamespace(
            catalog={"files": []}, search=search,
        ))
        session = AssetSession(db, db.scalar(select(User)), CFG, [doc], {}, [])
        result = session.search({"query": "drawing", "kind": "all"})
        # Figures are first, so every figure is exposed but only twenty tables.
        assert result["complete_kinds"] == ["figure"]
        assert "F:00000" in session.references and "T:00000" not in session.references


def test_previous_assets_are_reauthorized_and_never_expand_current_scope(admin_client):
    kb = library(admin_client)
    reference = csv_asset(admin_client, kb)
    other = library(admin_client)
    foreign = csv_asset(admin_client, other)
    with DB() as db:
        session = AssetSession(
            db,
            db.scalar(select(User)),
            CFG,
            [db.get(Document, reference)],
            {},
            [],
            [{"reference": foreign}, {"reference": reference}],
        )
        assert foreign not in session.references and reference in session.references
        with pytest.raises(PermissionError):
            session.owner(foreign)


def test_native_long_followup_keeps_verified_user_identity_and_topic_reset(monkeypatch):
    doc = SimpleNamespace(
        id="manual",
        site="S2",
        domain="technical",
        category="pumps",
        equipment=["P-5010"],
        title="Pump",
        filename="pump.md",
        attributes={},
        applicability="site-specific",
    )
    catalog = catalog_for([doc])
    turns = [{"role": "user", "content": "مشخصات پمپ P-5010 در سایت دوم"}]
    mock = model(monkeypatch, decision(sites=["S2"]))
    asyncio.run(route(CFG, turns, catalog, context_id=("long-user", "chat")))
    for question in [
        "دمونتاژش چطوره؟",
        "برای نگهداریش چه کنم؟",
        "آب بندش چطور نصب میشه؟",
        "حالا درباره سیل چمبرش بگو",
        "چطور باید ونت بشه؟",
        "همون رو دقیق‌تر توضیح بده",
    ]:
        turns += [
            {"role": "assistant", "content": "Incorrect reference P-1501"},
            {"role": "user", "content": question},
        ]
        mock.return_value = json.dumps(
            decision(
                sites=["S2"],
                followup=True,
                context_action="retain",
                references=[
                    {
                        "field": "equipment",
                        "value": "P-5010",
                        "quote": turns[0]["content"],
                    },
                    {"field": "sites", "value": "S2", "quote": turns[0]["content"]},
                ],
            )
        )
        selected, _ = asyncio.run(
            route(CFG, turns, catalog, context_id=("long-user", "chat"))
        )
        assert selected["decision"]["equipment"] == ["P-5010"] and selected["decision"][
            "sites"
        ] == ["S2"]
        assert selected["files"]
    turns += [
        {"role": "assistant", "content": "Answer"},
        {"role": "user", "content": "شرایط مرخصی کارکنان چیست؟"},
    ]
    mock.return_value = json.dumps(
        decision(
            domain="nontechnical",
            equipment=[],
            sites=[],
            categories=[],
            scope="general",
            context_action="clear",
        )
    )
    selected, _ = asyncio.run(
        route(CFG, turns, catalog, context_id=("long-user", "chat"))
    )
    assert selected["decision"]["equipment"] == []
    assert selected["decision"]["sites"] == []
    assert not selected["decision"]["blocked_scope"]


def test_free_text_subject_labels_do_not_restrict_native_v5(monkeypatch):
    doc = SimpleNamespace(
        id="manual",
        site="S1",
        domain="technical",
        category="pumps",
        equipment=["P-5010"],
        title="Pump",
        filename="pump.md",
        attributes={},
        applicability="site-specific",
    )
    model(monkeypatch, decision(subjects=["design pressure"]))
    selected, mode = asyncio.run(
        route(
            CFG,
            [{"role": "user", "content": "P-5010 design pressure"}],
            catalog_for([doc]),
        )
    )
    assert selected["files"] and mode == "semantic-v5"


def test_v5_table_metadata_is_searchable_and_grants_only_exact_assets():
    import hashlib

    from app.domain.gateway.metadata import (
        asset_in_entry,
        table_metadata_segments,
        validate_metadata,
    )

    doc = "doc_" + "a" * 24
    asset_id = "tbl_" + "a" * 24 + "_p0015_" + "b" * 16
    asset = dict(
        asset_id=asset_id,
        kind="table",
        document_id=doc,
        package_id="p",
        equipment="B-1002",
        source_page=15,
    )
    body = (
        f"Original table source metadata\n\nSource: Manual | page 15 | {doc}\n\n"
        f"Table: Failure causes. Fields: Symptom; Possible Causes. Table ID: {asset_id}\n"
    )
    entry = dict(
        package_id="p",
        asset_package="s1/p",
        source_equipment=["B-1002"],
        document_ids=[doc],
        routing_unit_version=2,
        table_catalog_version=1,
        table_asset_ids=[asset_id],
        original_sha256=hashlib.sha256(body.encode()).hexdigest(),
        source_scopes=[
            dict(
                package_id="p",
                asset_package="s1/p",
                equipment_owner="B-1002",
                document_id=doc,
                allowed_pages=[15],
            )
        ],
    )
    text = "Knowledge scope: example\n\n" + body
    validate_metadata(entry, text, lambda *_: (asset, None))
    (segment,) = table_metadata_segments(text)
    assert segment["document_id"] == doc
    assert "Possible Causes" in segment["content"]
    assert not asset_in_entry({**asset, "asset_id": asset_id[:-1] + "c"}, entry)
    with pytest.raises(ValueError, match="exact source scope"):
        validate_metadata(entry, text, lambda *_: ({**asset, "source_page": 16}, None))
