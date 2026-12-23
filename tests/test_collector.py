from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from collector import get_max_new_items_per_source, is_transient_ai_error

from govsignal_utils import allowed_url, clean_list, is_recent, parse_datetime


class CollectorUtilityTests(unittest.TestCase):
    def test_transient_gemini_errors_are_retryable(self):
        class ApiError(Exception):
            code = 503

        self.assertTrue(is_transient_ai_error(ApiError("UNAVAILABLE")))
        self.assertTrue(is_transient_ai_error(RuntimeError("429 RESOURCE_EXHAUSTED")))
        self.assertFalse(is_transient_ai_error(RuntimeError("400 INVALID_ARGUMENT")))

    def test_per_source_limit_defaults_to_five(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(get_max_new_items_per_source(), 5)

    def test_per_source_limit_rejects_out_of_range_values(self):
        for value in ("0", "101", "not-a-number"):
            with self.subTest(value=value), patch.dict(os.environ, {"MAX_NEW_ITEMS_PER_SOURCE": value}):
                with self.assertRaises(RuntimeError):
                    get_max_new_items_per_source()

    def test_new_regulator_feeds_are_enabled_and_domain_restricted(self):
        config_path = Path(__file__).resolve().parents[1] / "config" / "sources.json"
        sources = json.loads(config_path.read_text(encoding="utf-8"))
        by_id = {source["id"]: source for source in sources}

        expected_ids = {
            "au_tga_regulatory_decision_notices",
            "au_tga_market_actions",
            "ca_health_canada_drug_products",
            "ca_health_canada_health_product_recalls",
        }
        self.assertTrue(expected_ids.issubset(by_id))

        for source_id in expected_ids:
            source = by_id[source_id]
            self.assertTrue(source["enabled"])
            self.assertEqual(source["adapter"], "rss")
            self.assertTrue(source["source_url"].startswith("https://"))
            self.assertTrue(source["allowed_domains"])

    def test_parse_datetime_assumes_utc_for_naive_values(self):
        parsed = parse_datetime("2026-12-21 10:30:00")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.tzinfo, timezone.utc)
        self.assertEqual(parsed.hour, 10)

    def test_allowed_url_rejects_lookalike_domains_and_non_https(self):
        self.assertTrue(allowed_url("https://www.fda.gov/news", ["fda.gov"]))
        self.assertFalse(allowed_url("https://fda.gov.example.com/news", ["fda.gov"]))
        self.assertFalse(allowed_url("http://fda.gov/news", ["fda.gov"]))

    def test_clean_list_deduplicates_and_trims(self):
        self.assertEqual(clean_list(["  FDA  ", "FDA", 3, "PMA"]), ["FDA", "PMA"])

    def test_is_recent_uses_publication_date(self):
        self.assertTrue(is_recent(datetime.now(timezone.utc) - timedelta(days=1), 14))
        self.assertFalse(is_recent(datetime.now(timezone.utc) - timedelta(days=30), 14))
        self.assertFalse(is_recent(None, 14))


if __name__ == "__main__":
    unittest.main()
