from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from collector import AI_SCHEMA, catalyst_deadline_exceeds_horizon, clean_stock_implications, get_max_new_items_per_source, is_new_alert_candidate, is_transient_ai_error
from company_activity_collector import parse_ticker_master, recent_filings, sec_filing_url
from company_activity_enrichment import get_study_record, sponsor_match
from forecast_engine import (
    historical_forward_probabilities,
    jaccard_similarity,
    market_matches_companies,
    normal_cdf,
    parse_option_contract,
    parse_poly_market,
    probability_distribution,
    company_name_aliases,
)

from govsignal_utils import allowed_url, clean_list, is_recent, parse_datetime


class CollectorUtilityTests(unittest.TestCase):

    def test_historical_reanalysis_does_not_trigger_new_push_alerts(self):
        self.assertTrue(is_new_alert_candidate(None))
        self.assertTrue(is_new_alert_candidate({"analysis_status":"pending","notification_sent_at":None}))
        self.assertFalse(is_new_alert_candidate({"analysis_status":"complete","notification_sent_at":None}))
        self.assertFalse(is_new_alert_candidate({"analysis_status":"pending","notification_sent_at":"2026-12-23T10:00:00Z"}))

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

    def test_tga_feeds_remain_manual_review_after_access_failures(self):
        config_path = Path(__file__).resolve().parents[1] / "config" / "sources.json"
        sources = json.loads(config_path.read_text(encoding="utf-8"))
        by_id = {source["id"]: source for source in sources}
        for source_id in ("au_tga_regulatory_decision_notices", "au_tga_market_actions"):
            self.assertFalse(by_id[source_id]["enabled"])
            self.assertEqual(by_id[source_id]["adapter"], "manual_review")

    def test_cross_sector_approval_sources_are_registered_but_not_claimed_as_live(self):
        config_path = Path(__file__).resolve().parents[1] / "config" / "sources.json"
        sources = json.loads(config_path.read_text(encoding="utf-8"))
        by_id = {source["id"]: source for source in sources}
        expected = {
            "us_fcc_equipment_authorization",
            "us_faa_aircraft_certification",
            "us_epa_pesticide_registration",
            "us_epa_tsca_new_chemicals",
            "us_ferc_hydropower_licensing",
            "us_nrc_new_reactor_licensing",
        }
        self.assertTrue(expected.issubset(by_id))
        for source_id in expected:
            self.assertFalse(by_id[source_id]["enabled"])
            self.assertEqual(by_id[source_id]["adapter"], "manual_review")
            self.assertTrue(by_id[source_id]["allowed_domains"])

    def test_sec_offering_feeds_are_enabled_and_form_filtered(self):
        config_path = Path(__file__).resolve().parents[1] / "config" / "sources.json"
        sources = json.loads(config_path.read_text(encoding="utf-8"))
        by_id = {source["id"]: source for source in sources}
        forms = {
            "us_sec_public_offerings": "type=S-1",
            "us_sec_foreign_ipo_f1": "type=F-1",
            "us_sec_s1_amendments": "type=S-1%2FA",
            "us_sec_effectiveness_notices": "type=EFFECT",
        }
        for source_id, form_filter in forms.items():
            source = by_id[source_id]
            self.assertFalse(source["enabled"])
            self.assertEqual(source["adapter"], "manual_review")
            self.assertIn(form_filter, source["source_url"])
            self.assertIn("sec.gov", source["allowed_domains"])

    def test_analysis_schema_includes_public_market_and_sector_approval_events(self):
        event_types = AI_SCHEMA["properties"]["event_type"]["enum"]
        for event_type in (
            "clinical_trial_authorized",
            "public_offering_filed",
            "public_offering_effective",
            "license_granted",
            "certification_granted",
            "environmental_approval",
            "product_registration",
        ):
            self.assertIn(event_type, event_types)



    def test_analysis_schema_includes_stock_implications_and_market_drivers(self):
        required = set(AI_SCHEMA["required"])
        self.assertIn("stock_implications", required)
        self.assertIn("market_impact_summary", required)
        self.assertIn("market_move_drivers", required)
        stock_fields = set(AI_SCHEMA["properties"]["stock_implications"]["items"]["required"])
        self.assertTrue({"company", "ticker", "exchange", "relationship", "direction", "mechanism", "evidence_basis"}.issubset(stock_fields))



    def test_catalyst_deadline_must_fit_declared_probability_horizon(self):
        self.assertTrue(catalyst_deadline_exceeds_horizon(
            "Will the trial collect primary outcome data by May 2031?",
            365,
            date(2026, 12, 23),
        ))
        self.assertFalse(catalyst_deadline_exceeds_horizon(
            "Will the trial collect primary outcome data by May 2031?",
            1700,
            date(2026, 12, 23),
        ))
        self.assertFalse(catalyst_deadline_exceeds_horizon(
            "Will the contract be awarded by 2027-03-15?",
            365,
            date(2026, 12, 23),
        ))

    def test_catalyst_probability_fields_are_explicitly_separate(self):
        required = set(AI_SCHEMA["required"])
        self.assertIn("catalyst_probability_pct", required)
        self.assertIn("catalyst_probability_horizon_days", required)
        self.assertIn("catalyst_forecast_status", required)
        self.assertIn("stock_implications", required)

    def test_probability_helpers_return_bounded_values(self):
        self.assertAlmostEqual(normal_cdf(0), 0.5, places=7)
        daily = [0.001, -0.002, 0.003, -0.001, 0.002] * 18
        distribution, vol20, vol60 = probability_distribution(daily)
        self.assertTrue(0 <= distribution["1d"]["up_1pct"] <= 100)
        self.assertTrue(0 <= distribution["90d"]["down_4pct"] <= 100)
        self.assertGreater(vol60, 0)

    def test_historical_forward_probabilities_have_sample_counts(self):
        bars = [{"c": 100 + i * 0.2} for i in range(120)]
        probabilities, counts = historical_forward_probabilities(bars)
        self.assertEqual(counts["1d"], 119)
        self.assertGreater(counts["7d"], 0)
        self.assertIsNotNone(probabilities["30d"])
        self.assertGreaterEqual(probabilities["30d"]["up_1pct"], 0)

    def test_polymarket_market_parser_reads_yes_probability(self):
        market = parse_poly_market({
            "id": "123",
            "question": "Will Example Therapeutics get FDA approval?",
            "slug": "example-approval",
            "active": True,
            "closed": False,
            "outcomes": '["Yes","No"]',
            "outcomePrices": '["0.64","0.36"]',
            "liquidityNum": 25000,
            "volumeNum": 150000,
            "endDate": "2027-06-30T00:00:00Z",
        })
        self.assertIsNotNone(market)
        self.assertEqual(market["yes_probability_pct"], 64.0)
        self.assertEqual(market["liquidity_usd"], 25000)
        self.assertIsNone(parse_poly_market({"id":"x","active":False,"closed":True}))


    def test_polymarket_company_matching_uses_full_name_aliases(self):
        company_index = {"BSC": {"company":"Boston Scientific Corporation"}}
        matched = market_matches_companies(
            {"question":"Will Boston Scientific receive approval for a device?", "description":""},
            company_index, {"BSC":{"item-9"}}
        )
        self.assertEqual(matched["matched_tickers"], ["BSC"])
        weak = market_matches_companies(
            {"question":"Will scientific research get funding?", "description":""},
            company_index, {"BSC":{"item-9"}}
        )
        self.assertEqual(weak["matched_tickers"], [])

    def test_polymarket_match_requires_ticker_or_company_name(self):
        company_index = {"EXMP": {"company":"Example Therapeutics"}}
        ticker_to_items = {"EXMP": {"item-1"}}
        matched = market_matches_companies(
            {"question":"Will EXMP receive an FDA approval?", "description":""},
            company_index, ticker_to_items
        )
        self.assertEqual(matched["matched_tickers"], ["EXMP"])
        self.assertIn("item-1", matched["matched_item_ids"])
        self.assertEqual(jaccard_similarity("Will EXMP be approved?", "Will EXMP be approved?"), 1.0)

    def test_occ_option_symbol_parsing(self):
        expiry, option_type, strike = parse_option_contract("AAPL270115C00200000")
        self.assertEqual(expiry.isoformat(), "2027-01-15")
        self.assertEqual(option_type, "call")
        self.assertEqual(strike, 200.0)


    def test_sec_ticker_master_normalises_cik_and_exchange(self):
        mapping = parse_ticker_master({
            "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc.", "exchange": "Nasdaq"},
            "1": {"cik_str": 789019, "ticker": "MSFT", "title": "Microsoft Corporation", "exchange": "Nasdaq"},
        })
        self.assertEqual(mapping["AAPL"]["cik"], "0000320193")
        self.assertEqual(mapping["AAPL"]["exchange"], "Nasdaq")
        self.assertEqual(mapping["MSFT"]["company"], "Microsoft Corporation")

    def test_sec_recent_filings_filters_forms_and_age(self):
        today = datetime.now(timezone.utc).date().isoformat()
        old = (datetime.now(timezone.utc).date() - timedelta(days=60)).isoformat()
        submissions = {"filings": {"recent": {
            "form": ["8-K", "10-Q", "S-1"],
            "accessionNumber": ["0001-26-000001", "0001-26-000002", "0001-26-000003"],
            "filingDate": [today, old, today],
            "reportDate": [today, old, today],
            "primaryDocument": ["a.htm", "b.htm", "c.htm"],
            "primaryDocDescription": ["Current report", "Quarterly report", "Registration"],
        }}}
        filings = recent_filings(submissions, 7)
        self.assertEqual([x["form"] for x in filings], ["8-K", "S-1"])
        self.assertEqual(filings[0]["primary_document"], "a.htm")

    def test_sec_archives_url_is_built_from_cik_and_accession(self):
        url = sec_filing_url("0000320193", {
            "accession":"0000320193-26-000123",
            "primary_document":"aapl-20261223.htm"
        })
        self.assertEqual(url, "https://www.sec.gov/Archives/edgar/data/320193/000032019326000123/aapl-20261223.htm")


    def test_clinical_trials_parser_extracts_sponsor_phase_and_status(self):
        study = {
            "protocolSection": {
                "identificationModule": {"nctId":"NCT01234567","briefTitle":"Example Study"},
                "statusModule": {
                    "overallStatus":"RECRUITING",
                    "studyStatusDateStruct":{"date":"2026-12-22"},
                    "studyFirstPostDateStruct":{"date":"2026-10-01"},
                    "startDateStruct":{"date":"2026-10-15"},
                    "primaryCompletionDateStruct":{"date":"2027-05"},
                    "completionDateStruct":{"date":"2027-12"},
                },
                "sponsorCollaboratorsModule":{"leadSponsor":{"name":"Example Therapeutics, Inc."}},
                "designModule":{"phases":["PHASE2"],"studyType":"INTERVENTIONAL"},
                "conditionsModule":{"conditions":["Rare disease"]},
                "armsInterventionsModule":{"interventions":[{"name":"EX-101"}]},
                "descriptionModule":{"briefSummary":"Study summary"}
            },
            "hasResults":False
        }
        parsed=get_study_record(study)
        self.assertEqual(parsed["nct_id"],"NCT01234567")
        self.assertEqual(parsed["status"],"RECRUITING")
        self.assertEqual(parsed["sponsor"],"Example Therapeutics, Inc.")
        self.assertIn("PHASE2",parsed["phases"])
        self.assertFalse(parsed["has_results"])

    def test_company_activity_sponsor_matching_requires_multiple_words(self):
        self.assertTrue(sponsor_match("Example Therapeutics Inc","Example Therapeutics, Inc."))
        self.assertFalse(sponsor_match("Edwards Lifesciences","Anthony Edwards Basketball Foundation"))
        self.assertFalse(sponsor_match("Novo Nordisk","Nordisk Research Group"))

    def test_stock_implications_require_confident_public_ticker_mapping(self):
        rows = clean_stock_implications([
            {
                "company": "Example Therapeutics",
                "ticker": "EXMP",
                "exchange": "NASDAQ",
                "listing_status": "public",
                "relationship": "direct_issuer",
                "direction": "positive",
                "mechanism": "Potential approval could shorten time to market.",
                "evidence_basis": "named_in_publication",
                "confidence": 0.91,
            },
            {
                "company": "Unverified Peer",
                "ticker": "FAKE",
                "exchange": "NYSE",
                "listing_status": "public",
                "relationship": "competitor",
                "direction": "negative",
                "mechanism": "Potential competitive pressure.",
                "evidence_basis": "sector_level_only",
                "confidence": 0.4,
            },
            {
                "company": "Private Applicant",
                "ticker": "PRVT",
                "exchange": "NASDAQ",
                "listing_status": "private",
                "relationship": "parent_company",
                "direction": "mixed",
                "mechanism": "Private company may need funding.",
                "evidence_basis": "named_in_publication",
                "confidence": 0.9,
            },
        ])
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["ticker"], "EXMP")
        self.assertEqual(rows[1]["ticker"], "")
        self.assertEqual(rows[2]["ticker"], "")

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
