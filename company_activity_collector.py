#!/usr/bin/env python3
"""Track SEC filings for public companies already identified by GovSignal.

SEC submissions data is official and public. Set SEC_USER_AGENT to a descriptive
application/company string with a working contact email before enabling requests.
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
from bs4 import BeautifulSoup
from google import genai
from supabase import Client

from collector import (
    Article,
    analyse_article,
    content_hash,
    insert_pending_article,
    is_new_alert_candidate,
    make_supabase,
    persist_article,
    send_ntfy,
    send_telegram,
)
from govsignal_utils import parse_datetime

LOG = logging.getLogger("govsignal.company_activity")
UTC = timezone.utc
SEC_TICKER_MASTER = "https://www.sec.gov/files/company_tickers_exchange.json"
SEC_SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik}.json"
SEC_ARCHIVES = "https://www.sec.gov/Archives/edgar/data"
TRACKED_FORMS = {
    "8-K", "10-Q", "10-K", "4", "SC 13D", "SC 13G", "13F-HR",
    "S-1", "S-1/A", "F-1", "F-1/A", "DEF 14A", "DEFM14A",
    "6-K", "20-F", "425", "FWP", "424B4",
}


def utc_now() -> datetime:
    return datetime.now(UTC)


def build_session(user_agent: str) -> requests.Session:
    session = requests.Session()
    session.headers.update({
        "User-Agent": user_agent,
        "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
        "Accept-Encoding": "gzip, deflate",
    })
    return session


def request_json(session: requests.Session, url: str) -> dict[str, Any]:
    response = session.get(url, timeout=(10, 30))
    time.sleep(0.15)  # stay comfortably below SEC's published request-rate ceiling
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError(f"SEC returned an unexpected payload from {url}")
    return data


def parse_ticker_master(payload: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Accept SEC's array, keyed-object, or fields/data ticker-master shapes."""
    rows: list[dict[str, Any]] = []
    if isinstance(payload.get("data"), list) and isinstance(payload.get("fields"), list):
        fields = [str(x) for x in payload["fields"]]
        for values in payload["data"]:
            if isinstance(values, list):
                rows.append(dict(zip(fields, values)))
    elif isinstance(payload, list):
        rows = [x for x in payload if isinstance(x, dict)]
    else:
        rows = [x for x in payload.values() if isinstance(x, dict)]

    mapping: dict[str, dict[str, str]] = {}
    for row in rows:
        ticker = str(row.get("ticker") or row.get("symbol") or "").strip().upper()
        if not ticker:
            continue
        cik_value = row.get("cik_str") or row.get("cik") or row.get("CIK")
        try:
            cik = str(int(cik_value)).zfill(10)
        except (TypeError, ValueError):
            continue
        mapping[ticker] = {
            "cik": cik,
            "company": str(row.get("title") or row.get("name") or row.get("company") or ticker),
            "exchange": str(row.get("exchange") or row.get("Exchange") or ""),
        }
    return mapping


def tracked_tickers(db: Client, limit: int = 60) -> list[str]:
    response = (
        db.table("intelligence_items")
        .select("stock_implications")
        .eq("analysis_status", "complete")
        .eq("market_analysis_status", "complete")
        .order("published_at", desc=True)
        .limit(1000)
        .execute()
    )
    result: list[str] = []
    seen: set[str] = set()
    for row in response.data or []:
        for stock in row.get("stock_implications") or []:
            if not isinstance(stock, dict) or stock.get("listing_status") != "public":
                continue
            ticker = str(stock.get("ticker") or "").strip().upper()
            if not re.fullmatch(r"[A-Z0-9.-]{1,12}", ticker) or ticker in seen:
                continue
            seen.add(ticker)
            result.append(ticker)
            if len(result) >= limit:
                return result
    return result


def recent_filings(submissions: dict[str, Any], days: int) -> list[dict[str, Any]]:
    recent = (submissions.get("filings") or {}).get("recent") or {}
    forms = recent.get("form") or []
    accessions = recent.get("accessionNumber") or []
    filing_dates = recent.get("filingDate") or []
    report_dates = recent.get("reportDate") or []
    primary_docs = recent.get("primaryDocument") or []
    descriptions = recent.get("primaryDocDescription") or []
    cutoff = (utc_now() - timedelta(days=days)).date()
    results: list[dict[str, Any]] = []
    for index, form in enumerate(forms):
        if form not in TRACKED_FORMS:
            continue
        if index >= len(accessions) or index >= len(filing_dates):
            continue
        try:
            filing_date = datetime.strptime(filing_dates[index], "%Y-%m-%d").date()
        except (TypeError, ValueError):
            continue
        if filing_date < cutoff:
            continue
        results.append({
            "form": form,
            "accession": accessions[index],
            "filing_date": filing_dates[index],
            "report_date": report_dates[index] if index < len(report_dates) else None,
            "primary_document": primary_docs[index] if index < len(primary_docs) else "",
            "description": descriptions[index] if index < len(descriptions) else "",
        })
    results.sort(key=lambda x: x["filing_date"], reverse=True)
    return results


def sec_filing_url(cik: str, filing: dict[str, Any]) -> str:
    accession = str(filing["accession"]).replace("-", "")
    document = str(filing.get("primary_document") or "").strip()
    if not document or "/" in document or document.startswith("."):
        document = "index.html"
    return f"{SEC_ARCHIVES}/{int(cik)}/{accession}/{document}"


def fetch_document_text(session: requests.Session, url: str) -> str:
    try:
        response = session.get(url, timeout=(10, 35))
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        for node in soup(["script", "style", "noscript"]):
            node.decompose()
        text = " ".join(soup.stripped_strings)
        return text[:12_000]
    except requests.RequestException as exc:
        LOG.warning("SEC filing document text unavailable: %s", exc)
        return ""


def ensure_source_registry(db: Client, enabled: bool) -> None:
    db.table("source_registry").upsert({
        "id": "us_sec_company_filings",
        "name": "US SEC — Company filing activity",
        "country": "United States",
        "country_code": "US",
        "agency": "Securities and Exchange Commission",
        "acronym": "SEC",
        "official_home_url": "https://www.sec.gov/",
        "approval_info_url": "https://www.sec.gov/edgar/search/",
        "source_url": "https://data.sec.gov/submissions/",
        "adapter": "company_filings_api" if enabled else "manual_review",
        "enabled": enabled,
        "description": "Tracked public-company filings including 8-K, 10-Q, 10-K, Form 4, 13D/G, 13F, S-1/F-1 and merger/proxy documents. Uses SEC submissions JSON API; requires a compliant User-Agent with a contact email.",
        "updated_at": utc_now().isoformat(),
    }, on_conflict="id").execute()


def company_filing_article(
    source: dict[str, Any],
    ticker: str,
    cik: str,
    filing: dict[str, Any],
    session: requests.Session,
) -> Article:
    url = sec_filing_url(cik, filing)
    title = f"{ticker} — SEC Form {filing['form']}: {filing.get('description') or filing['form']}"
    published = datetime.strptime(filing["filing_date"], "%Y-%m-%d").replace(tzinfo=UTC)
    summary = (
        f"Official SEC filing for {ticker}. Form {filing['form']} filed {filing['filing_date']}. "
        f"Reporting period: {filing.get('report_date') or 'not stated'}. "
        f"Document description: {filing.get('description') or 'not provided by SEC metadata'}."
    )
    body = fetch_document_text(session, url)
    return Article(
        source=source,
        title=title,
        url=url,
        published_at=published,
        summary=summary,
        body_text=body,
        external_id=f"{cik}:{filing['accession']}",
        raw_metadata={
            "ticker": ticker,
            "cik": cik,
            "form": filing["form"],
            "accession_number": filing["accession"],
            "filing_date": filing["filing_date"],
            "report_date": filing.get("report_date"),
            "primary_document": filing.get("primary_document"),
        },
    )


def run() -> dict[str, Any]:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    db = make_supabase()
    user_agent = os.getenv("SEC_USER_AGENT", "").strip()
    ensure_source_registry(db, enabled=bool(user_agent))
    if not user_agent or "@" not in user_agent:
        LOG.warning("SEC company activity collector is paused. Set SEC_USER_AGENT to an identifying app/company string containing a working contact email.")
        return {"status": "needs_sec_user_agent", "tickers_scanned": 0, "items_inserted": 0}

    session = build_session(user_agent)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is required to analyse company filings")
    client = genai.Client(api_key=api_key)
    model = os.getenv("GEMINI_MODEL", "").strip() or "gemini-3.8-flash"
    source = {
        "id": "us_sec_company_filings",
        "name": "US SEC — Company filing activity",
        "country": "United States",
        "country_code": "US",
        "agency": "Securities and Exchange Commission",
        "acronym": "SEC",
        "allowed_domains": ["sec.gov", "www.sec.gov", "data.sec.gov"],
    }
    stats = {"status": "success", "tickers_scanned": 0, "filings_seen": 0, "items_inserted": 0, "items_pending": 0, "alerts_sent": 0, "errors": []}
    run_row = db.table("collector_runs").insert({
        "workflow": "company_activity",
        "status": "running",
        "metadata": {"source": "SEC submissions API"},
    }).execute()
    run_id = run_row.data[0]["id"] if run_row.data else None
    try:
        master = request_json(session, SEC_TICKER_MASTER)
        master_map = parse_ticker_master(master)
        tickers = tracked_tickers(db, int(os.getenv("SEC_MAX_TRACKED_TICKERS", "50")))
        max_filings = int(os.getenv("SEC_MAX_FILINGS_PER_RUN", "20"))
        days = int(os.getenv("SEC_MAX_AGE_DAYS", "7"))
        stats["tickers_scanned"] = len(tickers)
        inserted_total = 0
        for ticker in tickers:
            company = master_map.get(ticker)
            if not company:
                continue
            try:
                submissions = request_json(session, SEC_SUBMISSIONS.format(cik=company["cik"]))
                filings = recent_filings(submissions, days)
                for filing in filings:
                    if inserted_total >= max_filings:
                        break
                    url = sec_filing_url(company["cik"], filing)
                    existing = db.table("intelligence_items").select("id").eq("canonical_url", url).limit(1).execute()
                    if existing.data:
                        continue
                    stats["filings_seen"] += 1
                    article = company_filing_article(source, ticker, company["cik"], filing, session)
                    digest = content_hash(article)
                    try:
                        from collector import analyse_article
                        analysis = analyse_article(article, client, model)
                    except Exception as analysis_error:
                        if insert_pending_article(db, article, digest, str(analysis_error)):
                            stats["items_inserted"] += 1
                            stats["items_pending"] += 1
                            inserted_total += 1
                        continue
                    if persist_article(db, article, analysis, digest):
                        stats["items_inserted"] += 1
                        inserted_total += 1
                        if analysis["is_investment_relevant"] and analysis["impact_score"] >= int(os.getenv("ALERT_IMPACT_THRESHOLD", "7")):
                            from collector import send_ntfy, send_telegram
                            if send_ntfy(article, analysis) or send_telegram(article, analysis):
                                db.table("intelligence_items").update({
                                    "notification_sent_at": utc_now().isoformat()
                                }).eq("canonical_url", article.url).execute()
                                stats["alerts_sent"] += 1
                if inserted_total >= max_filings:
                    break
                time.sleep(0.13)
            except requests.RequestException as exc:
                stats["errors"].append({"ticker": ticker, "error": str(exc)[:500]})
                LOG.warning("SEC submissions failed for %s: %s", ticker, exc)
        if run_id:
            db.table("collector_runs").update({
                "status": "success" if not stats["errors"] else "partial",
                "finished_at": utc_now().isoformat(),
                "sources_checked": 1,
                "items_seen": stats["filings_seen"],
                "items_inserted": stats["items_inserted"],
                "alerts_sent": stats["alerts_sent"],
                "errors": stats["errors"],
                "metadata": stats,
            }).eq("id", run_id).execute()
    except Exception as exc:
        stats["status"] = "failed"
        stats["errors"].append({"error": str(exc)[:1000]})
        if run_id:
            db.table("collector_runs").update({
                "status": "failed",
                "finished_at": utc_now().isoformat(),
                "errors": stats["errors"],
                "metadata": stats,
            }).eq("id", run_id).execute()
        raise
    LOG.info("SEC company activity run: %s", json.dumps(stats))
    return stats


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, default=str))
