from datetime import datetime, timedelta, timezone
import unittest

from govsignal_utils import allowed_url, clean_list, is_recent, parse_datetime


class CollectorUtilityTests(unittest.TestCase):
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
