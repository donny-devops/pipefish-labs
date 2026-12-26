"""Plan catalog consistency checks for the public site.

The booking drawer reads plan prices from assets/pfl-booking.js, while the plan
table and JSON-LD on /services-solutions/ are static HTML for crawlers. These
tests fail the build when the two drift apart, when an old tier or retired
claim reappears, or when a page carries its own copy of the drawer logic.

Stdlib-only so it runs under both `python -m unittest discover` (CI) and pytest.
"""

from __future__ import annotations

import json
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOKING_JS = ROOT / "assets" / "pfl-booking.js"
SERVICES = ROOT / "services-solutions" / "index.html"
DRAWER_PAGES = (
    ROOT / "index.html",
    ROOT / "demo" / "index.html",
    SERVICES,
)
PUBLIC_COPY = (
    *DRAWER_PAGES,
    ROOT / "benefits-testimonials" / "index.html",
    ROOT / "case-studies-results" / "index.html",
    ROOT / "blog" / "index.html",
    ROOT / "book-a-demo-contact" / "index.html",
    ROOT / "src" / "index.ts",
)
RETIRED_STRINGS = (
    "$3,999",
    "Growth Swarm",
    "Starter Swarm",
    "Enterprise Full Mesh",
    "$2,500 monthly for the Starter Tier",
    "$240K",
    "Claim 90-Min",
    "lemonsqueezy.com/buy/starter",
    "lemonsqueezy.com/buy/growth",
)
EXPECTED_PLAN_KEYS = ("capture", "capture-recover", "operations", "custom")
STANDARD_PLAN_KEYS = ("capture", "capture-recover", "operations")
DRAWER_IDS = (
    "booking-modal",
    "booking-modal-drawer",
    "modal-selected-tier",
    "modal-selected-price",
    "lead-name",
    "lead-email",
    "lead-company",
    "lead-submit-btn",
    "booking-success-view",
    "booking-receipt-hash",
)

PLAN_BLOCK = re.compile(r"'?(?P<key>[a-z-]+)'?:\s*Object\.freeze\(\{(?P<body>[^}]*)\}\)")
NUMBER_FIELD = re.compile(r"(?P<field>\w+):\s*(?P<value>\d+)")
NAME_FIELD = re.compile(r"name:\s*'(?P<name>[^']+)'")
PLAN_CALL = re.compile(r"openBookingModal\(\\?'([a-z-]+)\\?'")


def usd(amount: int) -> str:
    return f"${amount:,}"


def load_plans() -> dict[str, dict[str, object]]:
    source = BOOKING_JS.read_text(encoding="utf-8")
    catalog = source.split("var PLANS = Object.freeze({", 1)[1].split("});", 1)[0]
    plans: dict[str, dict[str, object]] = {}
    for match in PLAN_BLOCK.finditer(catalog):
        body = match.group("body")
        entry: dict[str, object] = {
            m.group("field"): int(m.group("value")) for m in NUMBER_FIELD.finditer(body)
        }
        name = NAME_FIELD.search(body)
        if name is None:
            raise AssertionError(f"plan {match.group('key')} has no name")
        entry["name"] = name.group("name")
        plans[match.group("key")] = entry
    return plans


def plan_card(html: str, key: str) -> str:
    start = html.index(f'id="plan-{key}"')
    end = html.find('id="plan-', start + 1)
    if end == -1:
        end = html.index('class="plan-note"', start)
    return html[start:end]


class _AttrCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: list[str] = []
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if name == "id" and value:
                self.ids.append(value)
            elif name == "href" and value:
                self.hrefs.append(value)


def collect(html: str) -> _AttrCollector:
    collector = _AttrCollector()
    collector.feed(html)
    return collector


class PlanCatalogTests(unittest.TestCase):
    plans: dict[str, dict[str, object]]
    services_html: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.plans = load_plans()
        cls.services_html = SERVICES.read_text(encoding="utf-8")

    def test_catalog_defines_expected_plans(self) -> None:
        self.assertEqual(tuple(self.plans), EXPECTED_PLAN_KEYS)
        for key in STANDARD_PLAN_KEYS:
            with self.subTest(plan=key):
                plan = self.plans[key]
                self.assertLessEqual({"foundingSetup", "standardSetup", "monthly"}, plan.keys())
                self.assertEqual(
                    plan["foundingSetup"] * 2,
                    plan["standardSetup"],
                    "founding setup should be half of standard",
                )
        self.assertLessEqual({"discovery", "monthlyFrom"}, self.plans["custom"].keys())

    def test_static_plan_cards_match_catalog(self) -> None:
        for key in STANDARD_PLAN_KEYS:
            with self.subTest(plan=key):
                plan = self.plans[key]
                card = plan_card(self.services_html, key)
                self.assertIn(f'<div class="price-tier">{plan["name"]}</div>', card)
                self.assertIn(
                    f'<div class="price-val">{usd(plan["monthly"])}<span>/mo</span></div>', card
                )
                self.assertIn(
                    f"<strong>{usd(plan['foundingSetup'])}</strong> founding setup <s>{usd(plan['standardSetup'])}</s>",
                    card,
                )
                self.assertIn(f"openBookingModal('{key}')", card)

    def test_custom_plan_card_matches_catalog(self) -> None:
        plan = self.plans["custom"]
        card = plan_card(self.services_html, "custom")
        self.assertIn(
            f'<small class="price-from">From</small>{usd(plan["monthlyFrom"])}<span>/mo</span>',
            card,
        )
        self.assertIn(f"<strong>{usd(plan['discovery'])}</strong> paid discovery", card)
        self.assertIn("openBookingModal('custom')", card)

    def test_structured_data_offers_match_catalog(self) -> None:
        raw = self.services_html.split('<script type="application/ld+json">', 1)[1].split(
            "</script>", 1
        )[0]
        graph = json.loads(raw)["@graph"]
        catalog = next(node for node in graph if node["@type"] == "OfferCatalog")
        offers = {offer["name"]: offer for offer in catalog["itemListElement"]}
        for key in STANDARD_PLAN_KEYS:
            with self.subTest(plan=key):
                plan = self.plans[key]
                offer = offers[plan["name"]]
                self.assertEqual(offer["price"], str(plan["monthly"]))
                setup = next(
                    spec
                    for spec in offer["priceSpecification"]
                    if spec["@type"] == "PriceSpecification"
                )
                self.assertEqual(setup["price"], str(plan["standardSetup"]))
        custom = offers[self.plans["custom"]["name"]]
        monthly = next(
            spec
            for spec in custom["priceSpecification"]
            if spec["@type"] == "UnitPriceSpecification"
        )
        self.assertEqual(monthly["minPrice"], str(self.plans["custom"]["monthlyFrom"]))

    def test_services_page_ids_are_unique_and_anchors_resolve(self) -> None:
        attrs = collect(self.services_html)
        duplicates = sorted({i for i in attrs.ids if attrs.ids.count(i) > 1})
        self.assertFalse(duplicates, f"duplicate id attributes: {duplicates}")
        for href in attrs.hrefs:
            if href.startswith("#") and len(href) > 1:
                self.assertIn(href[1:], attrs.ids, f"in-page link {href} has no target")


class SharedDrawerTests(unittest.TestCase):
    def test_pages_use_shared_drawer(self) -> None:
        for page in DRAWER_PAGES:
            with self.subTest(page=str(page.relative_to(ROOT))):
                html = page.read_text(encoding="utf-8")
                self.assertEqual(html.count('src="/assets/pfl-booking.js"'), 1)
                self.assertNotIn(
                    "function openBookingModal(",
                    html,
                    "drawer logic must live in assets/pfl-booking.js",
                )
                self.assertNotIn(
                    "Math.random().toString(16)", html, "never fabricate a booking reference"
                )
                attrs = collect(html)
                for drawer_id in DRAWER_IDS:
                    self.assertEqual(
                        attrs.ids.count(drawer_id), 1, f"{drawer_id} must appear exactly once"
                    )
                for key in PLAN_CALL.findall(html):
                    self.assertIn(key, EXPECTED_PLAN_KEYS, f"unknown plan key {key!r}")

    def test_retired_tiers_and_claims_stay_removed(self) -> None:
        for path in PUBLIC_COPY:
            with self.subTest(path=str(path.relative_to(ROOT))):
                text = path.read_text(encoding="utf-8")
                found = [s for s in RETIRED_STRINGS if s in text]
                self.assertFalse(found, f"retired pricing or claims found: {found}")


if __name__ == "__main__":
    unittest.main()
