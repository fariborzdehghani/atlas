"""Regression cases from the Persian conversation and the web routing review."""

import importlib.util
import json
from pathlib import Path
import unittest

from app.domain.gateway.routing import (
    conversation_scope,
    fallback_decision,
    merge_evidence,
    rule_decision,
    select_entries,
)


def catalog():
    files = []
    for site in ["S1", "S2"]:
        for tag in ["P-1001 A", "P-1501 A"]:
            for category, domain in [
                ("pumps", "technical"),
                ("procurement", "nontechnical"),
            ]:
                files.append(
                    dict(
                        catalog_id=site + tag + category,
                        site=site,
                        domain=domain,
                        category=category,
                        equipment_tags=[tag],
                        equipment_bases=[tag.split()[0]],
                        document_tag_mentions={},
                    )
                )
    return dict(sites=["S1", "S2"], categories=["pumps", "procurement"], files=files)


class ConversationRegressionTests(unittest.TestCase):
    def setUp(self):
        self.catalog = catalog()

    def route(self, turns, semantic=None):
        history = [
            dict(role="user", content=turn) if isinstance(turn, str) else turn
            for turn in turns
        ]
        current = history[-1]["content"]
        evidence = rule_decision(current, self.catalog)
        decision = (
            merge_evidence(semantic, evidence, current)
            if semantic
            else fallback_decision(current, self.catalog)
        )
        return conversation_scope(decision, evidence, history, self.catalog)

    def test_price_followup_preserves_entity_across_domains_and_back(self):
        turns = ["Tell me about pump P-1001 A in S2", "What is its price?"]
        for semantic in [
            None,
            dict(
                domain="nontechnical",
                categories=[],
                equipment=[],
                sites=[],
                subjects=["procurement"],
                followup=True,
            ),
        ]:
            decision = self.route(turns, semantic)
            self.assertEqual(
                (
                    decision["equipment"],
                    decision["sites"],
                    decision["subjects"],
                    decision["domain"],
                ),
                (["P-1001 A"], ["S2"], ["procurement"], "nontechnical"),
            )
            selected = select_entries(self.catalog, decision)["files"]
            self.assertEqual(
                [f["catalog_id"] for f in selected], ["S2P-1001 Aprocurement"]
            )
        decision = self.route(turns + ["And its pressure?"])
        self.assertEqual(
            (decision["equipment"], decision["sites"], decision["domain"]),
            (["P-1001 A"], ["S2"], "technical"),
        )
        self.assertEqual(decision["subjects"], [])

    def test_general_and_all_modifiers_do_not_override_a_specific_reference(self):
        for query in [
            "What about general maintenance of this pump?",
            "Explain the general maintenance of this pump",
            "تعمیرات عمومی این پمپ را بگو",
            "List all parts of this pump",
        ]:
            with self.subTest(query=query):
                decision = self.route(["Tell me about P-1001 A in S2", query])
                self.assertEqual(
                    (decision["equipment"], decision["sites"]), (["P-1001 A"], ["S2"])
                )

    def test_independent_questions_clear_scope_even_when_model_claims_followup(self):
        semantic = dict(
            domain="technical",
            categories=["pumps"],
            equipment=["P-1001 A"],
            sites=["S2"],
            subjects=[],
            followup=True,
        )
        for query in [
            "General requirements for pumps",
            "What about general requirements for pumps?",
            "What about pumps?",
            "All pumps",
            "New question: maintenance of this pump",
            "P-1501 A pressure",
            "What is our leave policy?",
        ]:
            with self.subTest(query=query):
                decision = self.route(["Tell me about P-1001 A in S2", query], semantic)
                self.assertEqual(decision["sites"], [])
                self.assertEqual(
                    decision["equipment"],
                    ["P-1501 A"] if query == "P-1501 A pressure" else [],
                )

    def test_full_persian_chain_preserves_p1001_after_old_turbine_topic(self):
        turns = [
            "نحوه درگیر کردن تریپ ولو توربین 1501",
            "نوع روغن پمپ 1001 و حجم مصرفی آن",
            "نحوه انتقال و نصب پمپ 1001",
            "مشخصات گروت چه باید باشد",
            "در مورد گروت بولت های فنداسیون",
            "انوع عدم هم محوری",
            "مقادیر گشتاور لازم برای سفت کردن پایه های پمپ را بگو",
            "نحوه راه اندازی پمپ را توضیح بده",
            "محدودیت‌های مربوط به حداکثر سرعت و دمای مجاز پمپ چقدر است؟",
            "نقطه طراحی پمپ را توضیح بده",
            "پس چرا در سوال قبل پرسیدم حداکثر سرعت را بگو به 1485 اشاره نکردی",
            "خب به سرعت کاری اشاره می کردی",
            "نوع بیرینگ های پمپ و شماره آنها را ارائه بده",
            "شماره فنی بیرینگ را بگو",
            "پارت لیست قطعات را ارائه بده",
            "نقشه پمپ را نشان بده",
            "دستورالعمل دمنتاژ و مونتاژ پمپ چیست؟",
        ]
        conversation = []
        for index, turn in enumerate(turns):
            conversation.append(dict(role="user", content=turn))
            if index >= 1:
                decision = self.route(conversation)
                self.assertEqual(decision["equipment"], ["P-1001"], turn)
                self.assertEqual(decision["domain"], "technical", turn)
            # An erroneous prior assistant answer must never change the tag.
            conversation.append(dict(role="assistant", content="P-1501 A-B-C"))

    def test_history_window_limits_model_input_without_erasing_equipment(self):
        from app.domain.gateway.routing import router_prompt

        turns = [
            "Tell me about pump P-1001 A in S2",
            "شماره فنی بیرینگ را بگو",
            "پارت لیست قطعات را ارائه بده",
            "نقشه پمپ را نشان بده",
            "دستورالعمل دمنتاژ و مونتاژ پمپ چیست؟",
        ]
        body = dict(messages=[])
        for turn in turns:
            body["messages"].extend(
                [
                    dict(role="user", content=turn),
                    dict(role="assistant", content="P-1501"),
                ]
            )
        conversation = body["messages"][:-1]
        self.assertEqual(self.route(conversation)["equipment"], ["P-1001 A"])
        prompt = router_prompt(conversation, self.catalog, history_messages=2)
        self.assertEqual(len(json.loads(prompt[-1]["content"])), 2)
        self.assertIn("P-1001 A", prompt[0]["content"])
        self.assertIn("S2", prompt[0]["content"])

    def test_clear_topic_change_prevents_resurrecting_older_pump(self):
        for unrelated in [
            "What is our leave policy?",
            "Hello, write a poem",
            "Explain pump operation",
        ]:
            decision = self.route(
                [
                    "Tell me about pump P-1001 A in S2",
                    unrelated,
                    "شماره فنی بیرینگ را بگو",
                ]
            )
            self.assertEqual(decision["equipment"], [])
            self.assertEqual(decision["sites"], [])


if __name__ == "__main__":
    unittest.main()
