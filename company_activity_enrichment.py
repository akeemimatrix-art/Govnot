#!/usr/bin/env python3
"""Company activity from ClinicalTrials.gov and USAspending.gov.

These public-data feeds complement SEC filings:
- ClinicalTrials.gov: sponsor trial registrations/status changes.
- USAspending.gov: government contract, grant and assistance awards.

They do not reveal confidential company plans. Results are official public records,
and each publication links back to its source.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import requests
from google import genai

from company_activity_collector import tracked_tickers
from collector import (
    Article,
    article_base_row,
    analyse_article,
    complete_pending_article,
    content_hash,
    insert_pending_article,
    make_supabase,
    persist_article,
)
from forecast_engine import load_tracked_items, build_company_index
from govsignal_utils import parse_datetime

LOG = logging.getLogger("govsignal.company_activity_extra")
UTC = timezone.utc
CLINICAL_API = "https://clinicaltrials.gov/api/v2/studies"
USASPENDING_API = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
MAX_COMPANIES = int(os.getenv("ACTIVITY_MAX_COMPANIES", "15"))
MAX_ITEMS_PER_SOURCE = int(os.getenv("ACTIVITY_MAX_ITEMS_PER_SOURCE", "10"))
RECENT_DAYS = int(os.getenv("ACTIVITY_RECENT_DAYS", "30"))


def now_utc() -> datetime:
    return datetime.now(UTC)


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({
        "User-Agent": "GovSignal Research/1.0 (public company catalyst monitoring)",
        "Accept": "application/json",
    })
    return session


def get_json(session: requests.Session, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    response = session.get(url, params=params, timeout=(8, 30))
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError(f"Unexpected JSON from {url}")
    return payload


def post_json(session: requests.Session, url: str, payload: dict[str, Any]) -> dict[str, Any]:
    response = session.post(url, json=payload, timeout=(10, 35))
    if response.status_code >= 400:
        raise RuntimeError(
            f"USAspending returned HTTP {response.status_code}: {response.text[:1800]}"
        )
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError(f"Unexpected JSON from {url}")
    return data


def upsert_source(db: Any, source: dict[str, Any]) -> None:
    source_row = {
        **source,
        "enabled": True,
        "adapter": "rest_api",
        "last_checked_at": now_utc().isoformat(),
        "updated_at": now_utc().isoformat(),
    }
    db.table("source_registry").upsert(source_row, on_conflict="id").execute()


def mark_source_success(db: Any, source_id: str) -> None:
    db.table("source_registry").update({
        "last_checked_at": now_utc().isoformat(),
        "last_success_at": now_utc().isoformat(),
        "last_error": None,
        "updated_at": now_utc().isoformat(),
    }).eq("id", source_id).execute()


def mark_source_error(db: Any, source_id: str, error: str) -> None:
    db.table("source_registry").update({
        "last_checked_at": now_utc().isoformat(),
        "last_error": str(error)[:1000],
        "updated_at": now_utc().isoformat(),
    }).eq("id", source_id).execute()


def normalised_name(value: str) -> str:
    text = str(value or "").lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    words = [
        word for word in text.split()
        if word not in {"inc", "incorporated", "corporation", "corp", "company", "co", "limited", "ltd", "plc", "ag", "sa", "nv"}
    ]
    return " ".join(words)


def sponsor_match(company: str, sponsor: str) -> bool:
    left, right = normalised_name(company), normalised_name(sponsor)
    if len(left) < 6 or len(right) < 6:
        return False
    if left in right or right in left:
        return True
    # A company name must match at least two meaningful words, not one generic word.
    stop = {"inc", "incorporated", "corporation", "corp", "company", "co", "limited", "ltd", "plc", "ag", "sa", "nv", "the", "and"}
    left_words = {x for x in left.split() if len(x) >= 4 and x not in stop}
    right_words = {x for x in right.split() if len(x) >= 4 and x not in stop}
    return len(left_words & right_words) >= 2


def get_study_record(study: dict[str, Any]) -> dict[str, Any]:
    protocol = study.get("protocolSection") or {}
    identification = protocol.get("identificationModule") or {}
    status = protocol.get("statusModule") or {}
    sponsor_module = protocol.get("sponsorCollaboratorsModule") or {}
    design = protocol.get("designModule") or {}
    intervention_module = protocol.get("armsInterventionsModule") or {}
    conditions = protocol.get("conditionsModule") or {}
    sponsor = sponsor_module.get("leadSponsor") or {}
    nct_id = identification.get("nctId")
    title = identification.get("briefTitle") or identification.get("officialTitle") or nct_id or "Clinical trial update"
    status_name = status.get("overallStatus") or "Unknown status"
    status_date = (status.get("studyStatusDateStruct") or {}).get("date")
    first_posted = (status.get("studyFirstPostDateStruct") or {}).get("date")
    updated = status_date or first_posted
    phases = design.get("phases") or []
    study_type = design.get("studyType")
    start_date = (status.get("startDateStruct") or {}).get("date")
    primary_completion = (status.get("primaryCompletionDateStruct") or {}).get("date")
    completion = (status.get("completionDateStruct") or {}).get("date")
    interventions = [
        x.get("name") for x in intervention_module.get("interventions") or []
        if isinstance(x, dict) and x.get("name")
    ]
    return {
        "nct_id": nct_id,
        "title": title,
        "status": status_name,
        "status_date": status_date,
        "first_posted": first_posted,
        "updated": updated,
        "sponsor": sponsor.get("name") or "",
        "phases": phases,
        "study_type": study_type,
        "start_date": start_date,
        "primary_completion": primary_completion,
        "completion": completion,
        "conditions": conditions.get("conditions") or [],
        "interventions": interventions,
        "brief_summary": (protocol.get("descriptionModule") or {}).get("briefSummary") or "",
        "has_results": bool(study.get("hasResults")),
    }


def build_ctg_article(company: dict[str, str], record: dict[str, Any]) -> Article:
    nct_id = record["nct_id"]
    status = record["status"]
    url = f"https://clinicaltrials.gov/study/{nct_id}"
    title = f"Clinical trial update — {record['title']} ({status})"
    summary = (
        f"Lead sponsor: {record['sponsor']}. Listed company match: {company['company']} ({company['ticker']}). "
        f"Study ID: {nct_id}. Overall status: {status}. Phase: {', '.join(record['phases']) or 'not stated'}. "
        f"Study type: {record['study_type'] or 'not stated'}. "
        f"Conditions: {', '.join(record['conditions'][:8])}. "
        f"Interventions: {', '.join(record['interventions'][:8])}. "
        f"Status date: {record['status_date'] or 'not stated'}. "
        f"Primary completion: {record['primary_completion'] or 'not stated'}. "
        f"Estimated completion: {record['completion'] or 'not stated'}. "
        f"Results posted: {'yes' if record['has_results'] else 'no'}."
    )
    published = parse_datetime(record["updated"]) if record.get("updated") else None
    if published is None and record.get("first_posted"):
        published = parse_datetime(record["first_posted"])
    source = {
        "id": "us_clinicaltrials_company_activity",
        "name": "ClinicalTrials.gov — Public-company sponsor activity",
        "country": "Global",
        "country_code": None,
        "agency": "U.S. National Library of Medicine",
        "acronym": "ClinicalTrials.gov",
        "allowed_domains": ["clinicaltrials.gov", "www.clinicaltrials.gov"],
    }
    return Article(
        source=source,
        title=title,
        url=url,
        published_at=published,
        summary=summary,
        body_text=(record.get("brief_summary") or "")[:5000],
        external_id=nct_id,
        raw_metadata={
            "company": company["company"],
            "ticker": company["ticker"],
            "nct_id": nct_id,
            "lead_sponsor": record["sponsor"],
            "overall_status": status,
            "status_date": record.get("status_date"),
            "first_posted": record.get("first_posted"),
            "phases": record["phases"],
            "study_type": record["study_type"],
            "primary_completion": record["primary_completion"],
            "completion": record["completion"],
            "has_results": record["has_results"],
        },
    )


def build_usaspending_article(company: dict[str, str], award: dict[str, Any]) -> Article:
    award_id = str(award.get("Award ID") or award.get("generated_internal_id") or "")
    internal_id = award.get("internal_id") or award.get("generated_internal_id")
    url = f"https://www.usaspending.gov/award/{internal_id}" if internal_id else "https://www.usaspending.gov/search/"
    recipient = award.get("Recipient Name") or company["company"]
    amount = award.get("Award Amount")
    agency = award.get("Awarding Agency") or "U.S. federal agency"
    description = str(award.get("Description") or "").strip()
    action_date = (
        award.get("Last Modified Date")
        or award.get("Base Obligation Date")
        or award.get("Start Date")
    )
    title = f"U.S. government award activity — {recipient} — {award_id or 'award record'}"
    summary = (
        f"USAspending record for {recipient}, a possible match to {company['company']} ({company['ticker']}). "
        f"Award ID: {award_id or 'not supplied'}. Award amount: {amount if amount is not None else 'not stated'}. "
        f"Awarding agency: {agency}. Sub-agency: {award.get('Awarding Sub Agency') or 'not stated'}. "
        f"Award type: {award.get('Award Type') or 'not stated'}. "
        f"Contract type: {award.get('Contract Award Type') or 'not stated'}. "
        f"Start: {award.get('Start Date') or 'not stated'}. End: {award.get('End Date') or 'not stated'}. "
        f"Description: {description[:1200]}."
    )
    published = parse_datetime(action_date) if action_date else None
    source = {
        "id": "us_usaspending_company_awards",
        "name": "USAspending.gov — Federal awards to tracked companies",
        "country": "United States",
        "country_code": "US",
        "agency": "U.S. Department of the Treasury",
        "acronym": "USAspending",
        "allowed_domains": ["usaspending.gov", "www.usaspending.gov", "api.usaspending.gov"],
    }
    return Article(
        source=source,
        title=title,
        url=url,
        published_at=published,
        summary=summary,
        body_text=description[:5000],
        external_id=award_id or str(internal_id),
        raw_metadata={
            "company": company["company"],
            "ticker": company["ticker"],
            "award_id": award_id,
            "recipient_name": recipient,
            "award_amount": amount,
            "awarding_agency": agency,
            "award_type": award.get("Award Type"),
            "contract_award_type": award.get("Contract Award Type"),
            "action_date": action_date,
            "recipient_uei": award.get("Recipient UEI"),
            "internal_id": internal_id,
        },
    )


def process_article(db: Any, client: genai.Client, article: Article, model: str, stats: dict[str, int]) -> bool:
    digest = content_hash(article)
    def enforce_activity_semantics(analysis: dict[str, Any]) -> dict[str, Any]:
        # These public records describe activity, not a regulator's product approval.
        if article.source.get("id") == "us_clinicaltrials_company_activity":
            analysis["event_type"] = "clinical_trial_status_change"
            analysis["decision_status"] = "not_applicable"
            analysis["catalyst_forecast_status"] = "unforecastable"
            analysis["catalyst_probability_pct"] = 0
            analysis["catalyst_probability_horizon_days"] = 0
            analysis["catalyst_forecast_question"] = ""
            analysis["catalyst_probability_rationale"] = (
                "This is a clinical-trial registry status update. It does not establish that a trial succeeded or that a product was approved."
            )
        elif article.source.get("id") == "us_usaspending_company_awards":
            analysis["event_type"] = "funding"
            analysis["decision_status"] = "not_applicable"
            analysis["catalyst_forecast_status"] = "resolved"
            analysis["catalyst_probability_pct"] = 0
            analysis["catalyst_probability_horizon_days"] = 0
            analysis["catalyst_forecast_question"] = ""
            analysis["catalyst_probability_rationale"] = (
                "This is a government contract/award record. It is not a product approval; financial impact depends on award value, margins, delivery and whether obligations are funded."
            )
        return analysis

    existing = db.table("intelligence_items").select(
        "id,analysis_status,content_hash,raw_metadata,market_analysis_status,catalyst_forecast_status"
    ).eq("canonical_url", article.url).limit(1).execute()
    if existing.data:
        row = existing.data[0]
        if (
            row.get("content_hash") == digest
            and row.get("analysis_status") == "complete"
            and row.get("market_analysis_status") == "complete"
            and row.get("catalyst_forecast_status") in {"forecastable", "resolved", "unforecastable"}
        ):
            return False
        base = article_base_row(article, digest)
        base["analysis_error"] = None
        db.table("intelligence_items").update(base).eq("canonical_url", article.url).execute()
        try:
            analysis = enforce_activity_semantics(analyse_article(article, client, model))
            complete_pending_article(db, article, analysis, digest)
            stats["updated"] += 1
            return True
        except Exception as exc:
            db.table("intelligence_items").update({
                "analysis_status": "pending",
                "analysis_error": str(exc)[:1000],
                "updated_at": now_utc().isoformat(),
            }).eq("canonical_url", article.url).execute()
            stats["pending"] += 1
            return False

    try:
        analysis = enforce_activity_semantics(analyse_article(article, client, model))
    except Exception as exc:
        if insert_pending_article(db, article, digest, str(exc)):
            stats["inserted"] += 1
            stats["pending"] += 1
            return True
        return False
    if persist_article(db, article, analysis, digest):
        stats["inserted"] += 1
        return True
    return False


def collect_clinical_trials(session: requests.Session, company: dict[str, str], cutoff: datetime) -> list[Article]:
    response = get_json(session, CLINICAL_API, {
        "format": "json",
        "query.spons": company["company"],
        "pageSize": 25,
        "countTotal": "false",
    })
    articles: list[Article] = []
    for study in response.get("studies") or []:
        record = get_study_record(study)
        if not record.get("nct_id") or not sponsor_match(company["company"], record.get("sponsor", "")):
            continue
        status_time = parse_datetime(record.get("status_date")) if record.get("status_date") else None
        first_time = parse_datetime(record.get("first_posted")) if record.get("first_posted") else None
        latest = status_time or first_time
        if not latest or latest < cutoff:
            continue
        articles.append(build_ctg_article(company, record))
    return articles


def collect_usaspending(session: requests.Session, company: dict[str, str], cutoff: datetime) -> list[Article]:
    payload = post_json(session, USASPENDING_API, {
        "subawards": False,
        "spending_level": "awards",
        "filters": {
            "recipient_search_text": [company["company"]],
            # Start with one contract subtype to satisfy USAspending's award-group validation.
            "award_type_codes": ["D"],
            "time_period": [{
                "start_date": cutoff.date().isoformat(),
                "end_date": now_utc().date().isoformat(),
            }],
        },
        "fields": [
            "Award ID",
            "Recipient Name",
            "Award Amount",
            "Award Type",
            "Awarding Agency",
            "Awarding Sub Agency",
            "Description",
            "Start Date",
            "End Date",
            "Last Modified Date",
            "Base Obligation Date",
            "generated_internal_id",
        ],
        "limit": 10,
        "page": 1,
        "sort": "Award Amount",
        "order": "desc",
    })
    articles: list[Article] = []
    for award in payload.get("results") or []:
        recipient = str(award.get("Recipient Name") or "")
        if not sponsor_match(company["company"], recipient):
            continue
        articles.append(build_usaspending_article(company, award))
    return articles


def run() -> dict[str, Any]:
    db = make_supabase()
    session = make_session()
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is required")
    client = genai.Client(api_key=api_key)
    model = os.getenv("GEMINI_MODEL", "").strip() or "gemini-3.8-flash"
    items = load_tracked_items(db)
    companies, _ = build_company_index(items)
    ticker_to_company = {
        ticker: data for ticker, data in companies.items()
    }
    selected = list(ticker_to_company.values())[:MAX_COMPANIES]
    cutoff = now_utc() - timedelta(days=RECENT_DAYS)
    stats = {
        "companies_scanned": len(selected),
        "clinical_trials_seen": 0,
        "government_awards_seen": 0,
        "inserted": 0,
        "updated": 0,
        "pending": 0,
        "errors": [],
    }
    sources = [
        {
            "id": "us_clinicaltrials_company_activity",
            "name": "ClinicalTrials.gov — Public-company sponsor activity",
            "country": "Global",
            "country_code": None,
            "agency": "U.S. National Library of Medicine",
            "acronym": "ClinicalTrials.gov",
            "official_home_url": "https://clinicaltrials.gov/",
            "approval_info_url": "https://clinicaltrials.gov/api/v2/studies",
            "source_url": "https://clinicaltrials.gov/api/v2/studies",
            "description": "Official trial registry activity for tracked public-company sponsors: status changes, phases, primary completion, intervention and results postings. Updated weekdays; sponsor name is checked before matching.",
        },
        {
            "id": "us_usaspending_company_awards",
            "name": "USAspending.gov — Federal awards to tracked companies",
            "country": "United States",
            "country_code": "US",
            "agency": "U.S. Department of the Treasury",
            "acronym": "USAspending",
            "official_home_url": "https://www.usaspending.gov/",
            "approval_info_url": "https://api.usaspending.gov/docs/endpoints",
            "source_url": "https://api.usaspending.gov/api/v2/search/spending_by_award/",
            "description": "Official U.S. federal contract and assistance award activity to tracked public company recipients. Recipient name is checked against the tracked company before matching.",
        },
    ]
    for src in sources:
        upsert_source(db, src)
    run_row = db.table("collector_runs").insert({
        "workflow": "company_activity_enrichment",
        "status": "running",
        "metadata": {"source": "ClinicalTrials.gov and USAspending.gov", "companies": len(selected)},
    }).execute()
    run_id = run_row.data[0]["id"] if run_row.data else None
    max_articles = MAX_ITEMS_PER_SOURCE
    per_source_new = {"clinical_trials": 0, "usaspending": 0}
    try:
        for company in selected:
            try:
                clinical = collect_clinical_trials(session, company, cutoff)
                stats["clinical_trials_seen"] += len(clinical)
                for article in clinical:
                    if per_source_new["clinical_trials"] >= max_articles:
                        break
                    if process_article(db, client, article, model, stats):
                        per_source_new["clinical_trials"] += 1
                time.sleep(0.15)
            except Exception as exc:
                stats["errors"].append({"source": "clinicaltrials", "ticker": company["ticker"], "error": str(exc)[:500]})
            try:
                awards = collect_usaspending(session, company, cutoff)
                stats["government_awards_seen"] += len(awards)
                for article in awards:
                    if per_source_new["usaspending"] >= max_articles:
                        break
                    if process_article(db, client, article, model, stats):
                        per_source_new["usaspending"] += 1
                time.sleep(0.15)
            except Exception as exc:
                stats["errors"].append({"source": "usaspending", "ticker": company["ticker"], "error": str(exc)[:500]})
        for source_id, key in [
            ("us_clinicaltrials_company_activity", "clinical_trials"),
            ("us_usaspending_company_awards", "usaspending"),
        ]:
            if any(e.get("source") == key for e in stats["errors"]):
                mark_source_error(db, source_id, next(e["error"] for e in stats["errors"] if e.get("source") == key))
            else:
                mark_source_success(db, source_id)
        if run_id:
            db.table("collector_runs").update({
                "status": "success" if not stats["errors"] else "partial",
                "finished_at": now_utc().isoformat(),
                "sources_checked": 2,
                "items_seen": stats["clinical_trials_seen"] + stats["government_awards_seen"],
                "items_inserted": stats["inserted"],
                "alerts_sent": 0,
                "errors": stats["errors"],
                "metadata": stats,
            }).eq("id", run_id).execute()
    except Exception as exc:
        stats["errors"].append({"error": str(exc)[:1000]})
        if run_id:
            db.table("collector_runs").update({
                "status": "failed",
                "finished_at": now_utc().isoformat(),
                "errors": stats["errors"],
                "metadata": stats,
            }).eq("id", run_id).execute()
        raise
    LOG.info("Company activity enrichment run: %s", json.dumps(stats))
    return stats


if __name__ == "__main__":
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    print(json.dumps(run(), indent=2, default=str))
