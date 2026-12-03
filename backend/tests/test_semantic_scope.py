"""Semantic authority, user-only evidence and verified document applicability."""

import copy
import unittest

from app.domain.gateway.routing import (
    conversation_scope,
    document_scope,
    merge_evidence,
    rule_decision,
    select_entries,
    validate_decision,
)
from tests.test_followup_routing import catalog


class SemanticScopeTests(unittest.TestCase):
    def setUp(self):
        self.catalog = catalog()
        self.catalog["site_aliases"] = {"S2": ["مجتمع ساحلی"]}
        self.catalog["equipment_aliases"] = {"P-1001 A": ["پمپ رزرو متانول"]}
        for source in list(self.catalog["files"]):
            if source["equipment_tags"] == ["P-1001 A"]:
                self.catalog["files"].append(
                    dict(
                        source,
                        catalog_id=source["site"] + "new" + source["category"],
                        equipment_tags=["P-1002 B"],
                        equipment_bases=["P-1002"],
                    )
                )

    def route(self, turns, **semantic):
        messages = [
            dict(role="user", content=turn) if isinstance(turn, str) else turn
            for turn in turns
        ]
        defaults = dict(
            domain="technical",
            categories=["pumps"],
            equipment=[],
            sites=[],
            subjects=[],
            followup=False,
            scope="equipment",
        )
        defaults.update(semantic)
        current = messages[-1]["content"]
        evidence = rule_decision(current, self.catalog)
        decision = merge_evidence(
            validate_decision(defaults, self.catalog), evidence, current
        )
        return conversation_scope(decision, evidence, messages, self.catalog)

    def test_indirect_persian_and_english_site_names_and_procurement_followup(self):
        for plant in ["واحد دوم", "the second plant", "مجتمع ساحلی"]:
            with self.subTest(plant=plant):
                first = "مشخصات پمپ P-1001 A در " + plant + " چیه؟"
                decision = self.route([first], equipment=["P-1001 A"], sites=["S2"])
                self.assertEqual(decision["sites"], ["S2"])
                decision = self.route(
                    [first, "قیمتش چقدره؟"],
                    domain="nontechnical",
                    categories=[],
                    equipment=["P-1001 A"],
                    sites=["S2"],
                    subjects=["procurement"],
                    followup=True,
                )
                self.assertEqual(
                    (
                        decision["equipment"],
                        decision["sites"],
                        decision["domain"],
                        decision["subjects"],
                    ),
                    (["P-1001 A"], ["S2"], "nontechnical", ["procurement"]),
                )
                self.assertEqual(
                    decision["constraints"]["equipment"]["source"], "inherited"
                )
                self.assertEqual(
                    [
                        e["catalog_id"]
                        for e in select_entries(self.catalog, decision)["files"]
                    ],
                    ["S2P-1001 Aprocurement"],
                )

    def test_semantic_category_and_subject_survive_inconclusive_rules(self):
        decision = self.route(
            ["برای این سیال چه تجهیزی مناسبه؟"],
            categories=["exchangers"],
            scope="category",
        )
        self.assertEqual(decision["categories"], ["exchangers"])
        self.assertEqual(decision["constraints"]["categories"]["source"], "inferred")
        decision = self.route(
            ["شرایط جذب نیرو رو توضیح بده"],
            domain="nontechnical",
            categories=[],
            subjects=["hr"],
            scope="general",
        )
        self.assertEqual(
            (decision["domain"], decision["subjects"]), ("nontechnical", ["hr"])
        )

    def test_semantic_natural_followup_overrides_vague_general_word(self):
        decision = self.route(
            ["P-1001 A in S2", "همه مراحل دمونتاژش رو بگو"],
            equipment=["P-1001 A"],
            sites=["S2"],
            followup=True,
        )
        self.assertEqual(
            (decision["equipment"], decision["sites"]), (["P-1001 A"], ["S2"])
        )

    def test_new_equipment_resets_site_unless_same_site_is_referenced(self):
        for suffix, expected in [("", []), (" in the same plant", ["S2"])]:
            decision = self.route(
                ["P-1001 A in S2", "Now P-1002 B" + suffix],
                equipment=["P-1002 B"],
                sites=["S2"],
                followup=True,
            )
            self.assertEqual(
                (decision["equipment"], decision["sites"]), (["P-1002 B"], expected)
            )
            self.assertEqual(
                {e["site"] for e in select_entries(self.catalog, decision)["files"]},
                set(expected or ["S1", "S2"]),
            )

    def test_category_wide_question_clears_old_equipment_and_site(self):
        decision = self.route(
            ["P-1001 A in S1", "همه پمپ‌ها چه استانداردهایی دارن؟"],
            equipment=["P-1001 A"],
            sites=["S1"],
            scope="category",
            followup=False,
        )
        self.assertEqual((decision["equipment"], decision["sites"]), ([], []))
        self.assertFalse(decision["blocked_scope"])

    def test_current_unknown_tag_cannot_be_replaced_by_model(self):
        for tag in ["P-9999 A", "P-1001 Z"]:
            decision = self.route(
                [tag + " in S2"], equipment=["P-1001 A"], sites=["S2"]
            )
            self.assertEqual(decision["equipment"], [tag])
            self.assertEqual(select_entries(self.catalog, decision)["files"], [])

    def test_unsupported_sites_and_forged_quotes_block_scope(self):
        for query, site, quote in [
            ("پمپ P-1001 A در واحد سوم", "S99", "واحد سوم"),
            ("پمپ P-1001 A", "S2", "واحد دوم"),
            ("مشخصات پمپ", "S2", "مشخصات پمپ"),
        ]:
            with self.subTest(query=query, site=site):
                decision = self.route(
                    [query],
                    sites=[site],
                    references=[dict(field="sites", value=site, quote=quote)],
                )
                self.assertTrue(decision["blocked_scope"])
                self.assertEqual(select_entries(self.catalog, decision)["files"], [])

    def test_explicit_site_wins_over_contradictory_semantic_site(self):
        decision = self.route(["P-1001 A in S1"], equipment=["P-1001 A"], sites=["S2"])
        self.assertEqual(decision["sites"], ["S1"])
        self.assertFalse(decision["blocked_scope"])

    def test_catalog_equipment_alias_requires_user_quote(self):
        query = "مشخصات پمپ رزرو متانول در مجتمع ساحلی"
        refs = [dict(field="equipment", value="P-1001 A", quote="پمپ رزرو متانول")]
        decision = self.route(
            [query], equipment=["P-1001 A"], sites=["S2"], references=refs
        )
        self.assertEqual(decision["equipment"], ["P-1001 A"])
        self.assertFalse(decision["blocked_scope"])
        decision = self.route(
            [dict(role="assistant", content=query), "مشخصاتش چیه؟"],
            equipment=["P-1001 A"],
            sites=["S2"],
            references=refs,
            followup=True,
        )
        self.assertTrue(decision["blocked_scope"])

    def test_site_scope_never_treats_missing_metadata_as_company_wide(self):
        technical = copy.deepcopy(self.catalog["files"][0])
        base = dict(
            technical,
            domain="nontechnical",
            category="hr",
            equipment_tags=[],
            equipment_bases=[],
            subjects=["hr"],
        )
        self.catalog["files"] = [
            dict(base, catalog_id="unknown", site=""),
            dict(base, catalog_id="company", site="", document_scope="company-wide"),
            dict(base, catalog_id="s1", site="S1"),
            dict(base, catalog_id="s2", site="S2"),
            dict(
                base,
                catalog_id="multi",
                site="",
                document_scope="site-specific",
                sites=["S1", "S2"],
            ),
        ]
        decision = self.route(
            ["S2 مرخصی"],
            domain="nontechnical",
            categories=[],
            subjects=["hr"],
            sites=["S2"],
            scope="general",
        )
        self.assertEqual(
            {e["catalog_id"] for e in select_entries(self.catalog, decision)["files"]},
            {"s2", "company", "multi"},
        )
        self.assertEqual(
            document_scope(self.catalog["files"][0])["document_scope"], "unknown"
        )
        decision = self.route(
            ["مرخصی"],
            domain="nontechnical",
            categories=[],
            subjects=["hr"],
            scope="general",
        )
        self.assertEqual(len(select_entries(self.catalog, decision)["files"]), 5)


if __name__ == "__main__":
    unittest.main()
