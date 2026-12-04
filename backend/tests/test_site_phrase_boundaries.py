import pytest
from app.domain.gateway.routing import extract_process_units, extract_sites, extract_tags


@pytest.mark.parametrize(
    "text",
    [
        "جدول مشخصات پمپ P-5010 سایت S1 را نشان بده",
        "نمودار پمپ P-5010 سایت اول را نشان بده",
        "مشخصات تجهیز P-010 در سایت S1",
        "Show pump P-5010 site S1",
        "Show pump P-5010 site one",
    ],
)
def test_equipment_number_immediately_before_site_is_not_a_new_site(text):
    assert extract_sites(text, {"sites": ["S1", "S2"]}) == ["S1"]


def test_website_and_equipment_suffixes_do_not_establish_site_identity():
    assert (
        extract_sites("Review website 2 for pump P-5010", {"sites": ["S1", "S2"]}) == []
    )
    assert extract_sites("2 site, P-5010", {"sites": ["S1", "S2"]}) == ["S2"]
    assert extract_sites("پمپ P-5010 سایت S9", {"sites": ["S1", "S2"]}) == ["S9"]


@pytest.mark.parametrize("query", ["پمپ‌های واحد ۱۵۰", "list pumps in unit-150."])
def test_process_unit_is_neither_site_nor_equipment(query):
    catalog = {"sites": ["S1", "S2"]}
    assert extract_process_units(query) == ["150"]
    assert extract_sites(query, catalog) == []
    assert extract_tags(query) == []
    assert extract_sites(query + " at site 2", catalog) == ["S2"]
