#!/usr/bin/env python3
"""Collect recent official regulator publications, score them with Gemini, store in Supabase."""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import logging
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import feedparser
import requests
from bs4 import BeautifulSoup
from google import genai
from google.genai import types
from supabase import create_client

from govsignal_utils import allowed_url, clean_list, is_recent, parse_datetime, utc_now

ROOT = Path(__file__).resolve().parent
SOURCES = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))
LOG = logging.getLogger("govsignal")

@dataclass
class Article:
    source: dict[str, Any]
    title: str
    url: str
    published_at: datetime | None
    summary: str = ""
    external_id: str | None = None

def session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = "GovSignal/0.1 official-source research collector"
    return s

def fetch_source(source: dict[str, Any], http: requests.Session, since: date) -> list[Article]:
    adapter = source.get("adapter")
    domains = source.get("allowed_domains", [])
    url = source["source_url"]
    if adapter == "rss":
        response = http.get(url, timeout=(10, 30))
        response.raise_for_status()
        parsed = feedparser.parse(response.content)
        result = []
        for entry in parsed.entries:
            link = str(entry.get("link") or "").strip()
            if not allowed_url(link, domains):
                continue
            stamp = None
            if entry.get("published_parsed"):
                stamp = datetime.fromtimestamp(calendar.timegm(entry.published_parsed), tz=timezone.utc)
            elif entry.get("updated_parsed"):
                stamp = datetime.fromtimestamp(calendar.timegm(entry.updated_parsed), tz=timezone.utc)
            else:
                stamp = parse_datetime(entry.get("published") or entry.get("updated"))
            summary = BeautifulSoup(str(entry.get("summary") or ""), "html.parser").get_text(" ", strip=True)[:5000]
            result.append(Article(source, str(entry.get("title") or "Official publication")[:500], link, stamp, summary, str(entry.get("id") or "") or None))
        return result
    if adapter == "federal_register":
        params = {"per_page": 100, "order": "newest", "conditions[publication_date][gte]": since.isoformat(), "conditions[agencies][]": "food-and-drug-administration"}
        response = http.get(url, params=params, timeout=(10, 30))
        response.raise_for_status()
        result = []
        for doc in response.json().get("results", []):
            link = str(doc.get("html_url") or "")
            if allowed_url(link, domains):
                result.append(Article(source, str(doc.get("title") or "Federal Register notice")[:500], link, parse_datetime(doc.get("publication_date")), str(doc.get("abstract") or "")[:5000], str(doc.get("document_number") or "") or None))
        return result
    if adapter in {"openfda_device", "openfda_drugsfda"}:
        field = source.get("date_field", "decision_date" if adapter == "openfda_device" else "submissions.submission_status_date")
        params = {"search": f"{field}:[{since:%Y%m%d} TO {utc_now():%Y%m%d}]", "sort": f"{field}:desc", "limit": 100}
        if os.getenv("OPENFDA_API_KEY"):
            params["api_key"] = os.environ["OPENFDA_API_KEY"]
        response = http.get(url, params=params, timeout=(10, 30))
        if response.status_code == 404:
            return []
        response.raise_for_status()
        result = []
        for row in response.json().get("results", []):
            if adapter == "openfda_device":
                date_value = row.get(field)
                ident = row.get("k_number") or row.get("pma_number") or ""
                label = row.get("device_name") or row.get("trade_name") or "Medical device"
                summary = f"FDA device decision {ident}; applicant {row.get('applicant','')}; decision {row.get('decision_description') or row.get('decision_code','')}."
                link = f"https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfpmn/pmn.cfm?ID={ident}"
            else:
                # openFDA returns submissions grouped under each application.
                for sub in row.get("submissions", []):
                    date_value = sub.get("submission_status_date")
                    if (sub.get("submission_status") or "").upper() != "AP" or not date_value:
                        continue
                    published = parse_datetime(date_value)
                    if not published or published.date() < since:
                        continue
                    ident = row.get("application_number", "")
                    label = ", ".join(p.get("brand_name", "") for p in row.get("products", [])[:3]) or ident
                    link = f"https://www.accessdata.fda.gov/scripts/cder/daf/index.cfm?event=overview.process&ApplNo={ident.lstrip('NDA').lstrip('BLA')}"
                    summary = f"FDA application {ident} approved; sponsor {row.get('sponsor_name','')}; submission {sub.get('submission_number','')}."
                    result.append(Article(source, f"FDA drug application approved: {label}", link, published, summary, f"{ident}:{sub.get('submission_number','')}"))
                continue
            published = parse_datetime(date_value)
            if published:
                result.append(Article(source, f"FDA {source.get('record_type','device decision')}: {label}", link, published, summary, str(ident)))
        return result
    raise ValueError(f"Unsupported adapter: {adapter}")

def analyse(article: Article, ai: genai.Client, model: str) -> dict[str, Any]:
    prompt = f"""Classify this official government/regulator publication for investor research. Be cautious and do not invent company names or tickers. Score materiality, not price direction or return expectation. Treat vague items as low impact and sentiment as Neutral when uncertain.
Source: {article.source.get('name')}
Country: {article.source.get('country')}
Headline: {article.title}
Publication date: {article.published_at}
Summary: {article.summary}
URL: {article.url}
Return JSON with country, sector, product_type, event_type (approval, clearance, authorization, rejection, complete_response_letter, recall, safety_warning, withdrawal, suspension, regulatory_change, consultation, funding, macro_policy, other), decision_status, impact_score (1-10), sentiment (Bullish/Bearish/Neutral), why_it_matters, assets_affected (array), companies (array), tickers (array), is_investment_relevant (boolean), confidence (0-1)."""
    schema = {
        "type": "OBJECT",
        "properties": {
            "country": {"type": "STRING"}, "sector": {"type": "STRING"}, "product_type": {"type": "STRING"},
            "event_type": {"type": "STRING"}, "decision_status": {"type": "STRING"},
            "impact_score": {"type": "INTEGER"}, "sentiment": {"type": "STRING"},
            "why_it_matters": {"type": "STRING"}, "assets_affected": {"type": "ARRAY", "items": {"type": "STRING"}},
            "companies": {"type": "ARRAY", "items": {"type": "STRING"}}, "tickers": {"type": "ARRAY", "items": {"type": "STRING"}},
            "is_investment_relevant": {"type": "BOOLEAN"}, "confidence": {"type": "NUMBER"}
        },
        "required": ["country","sector","product_type","event_type","decision_status","impact_score","sentiment","why_it_matters","assets_affected","companies","tickers","is_investment_relevant","confidence"]
    }
    response = ai.models.generate_content(model=model, contents=prompt, config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=schema, temperature=0.1))
    data = json.loads(response.text or "{}")
    return {
        "country": str(data.get("country") or article.source.get("country") or "Unknown")[:100],
        "sector": str(data.get("sector") or "Unclassified")[:100],
        "product_type": str(data.get("product_type") or "")[:120],
        "event_type": str(data.get("event_type") or "other"),
        "decision_status": str(data.get("decision_status") or "unclear"),
        "impact_score": max(1, min(10, int(data.get("impact_score", 1)))),
        "sentiment": data.get("sentiment") if data.get("sentiment") in {"Bullish","Bearish","Neutral"} else "Neutral",
        "why_it_matters": str(data.get("why_it_matters") or "")[:1500],
        "assets_affected": clean_list(data.get("assets_affected")),
        "companies": clean_list(data.get("companies")),
        "tickers": clean_list(data.get("tickers")),
        "is_investment_relevant": bool(data.get("is_investment_relevant")),
        "ai_confidence": max(0.0, min(1.0, float(data.get("confidence", 0)))),
    }

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--source")
    args = parser.parse_args()
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    max_age = int(os.getenv("MAX_AGE_DAYS", "14"))
    since = (utc_now() - timedelta(days=max_age)).date()
    sources = [s for s in SOURCES if s.get("enabled") and s.get("adapter") != "manual_review"]
    if args.source:
        sources = [s for s in SOURCES if s["id"] == args.source and s.get("enabled")]
    http = session()
    db = ai = None
    model = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
    if not args.dry_run:
        db = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
        key = os.environ["GEMINI_API_KEY"]
        ai = genai.Client(api_key=key)
        registry = [{k: s.get(k) for k in ("id","name","country","country_code","agency","acronym","official_home_url","approval_info_url","source_url","adapter","enabled","description")} for s in SOURCES]
        db.table("source_registry").upsert(registry, on_conflict="id").execute()
    stats = {"sources_checked": 0, "items_seen": 0, "items_inserted": 0, "alerts_sent": 0, "errors": []}
    for source in sources:
        stats["sources_checked"] += 1
        try:
            for article in fetch_source(source, http, since):
                stats["items_seen"] += 1
                if not is_recent(article.published_at, max_age):
                    continue
                if args.dry_run:
                    LOG.info("DRY RUN %s | %s", article.title, article.url)
                    continue
                existing = db.table("intelligence_items").select("id").eq("canonical_url", article.url).limit(1).execute()
                if existing.data:
                    continue
                result = analyse(article, ai, model)
                row = {"source_id": source["id"], "canonical_url": article.url, "external_id": article.external_id, "title": article.title, "summary": article.summary, "published_at": article.published_at.isoformat(), "country": result["country"], "country_code": source.get("country_code"), "agency": source.get("agency"), "acronym": source.get("acronym"), **{k: result[k] for k in ("sector","product_type","event_type","decision_status","impact_score","sentiment","why_it_matters","assets_affected","companies","tickers","ai_confidence","is_investment_relevant")}, "analysis_status": "complete", "content_hash": hashlib.sha256((article.title + article.url + article.summary).encode()).hexdigest()}
                db.table("intelligence_items").insert(row).execute()
                stats["items_inserted"] += 1
                if result["is_investment_relevant"] and result["impact_score"] >= int(os.getenv("ALERT_IMPACT_THRESHOLD", "8")):
                    message = f"GovSignal ALERT {result['impact_score']}/10\n{article.title}\n{source['name']}\n{result['event_type']} · {result['sentiment']}\n{result['why_it_matters']}\n{article.url}\nResearch signal only; not investment advice."
                    channels_sent = []
                    ntfy_topic = os.getenv("NTFY_TOPIC", "").strip()
                    if ntfy_topic:
                        sent = requests.post(
                            f"https://ntfy.sh/{ntfy_topic}",
                            data=message.encode("utf-8"),
                            headers={"Title": "GovSignal high-impact signal", "Priority": "high", "Tags": "signal"},
                            timeout=20,
                        )
                        sent.raise_for_status()
                        channels_sent.append("ntfy")
                    if os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"):
                        sent = requests.post(
                            f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage",
                            json={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": message},
                            timeout=20,
                        )
                        sent.raise_for_status()
                        channels_sent.append("telegram")
                    if channels_sent:
                        db.table("intelligence_items").update({"notification_sent_at": utc_now().isoformat()}).eq("canonical_url", article.url).execute()
                        stats["alerts_sent"] += 1
            LOG.info("Checked %s", source["id"])
        except Exception as exc:
            LOG.exception("Source failed: %s", source["id"])
            stats["errors"].append({"source_id":source["id"],"error":str(exc)[:1000]})
        finally:
            if db:
                db.table("source_registry").update({"last_checked_at":utc_now().isoformat()}).eq("id",source["id"]).execute()
    stats["status"] = "failed" if stats["errors"] and not stats["items_inserted"] else ("partial" if stats["errors"] else "success")
    LOG.info("Run summary: %s", json.dumps(stats))
    if db:
        db.table("collector_runs").insert({"workflow":"collector","finished_at":utc_now().isoformat(),"status":stats["status"],"sources_checked":stats["sources_checked"],"items_seen":stats["items_seen"],"items_inserted":stats["items_inserted"],"alerts_sent":stats["alerts_sent"],"errors":stats["errors"]}).execute()
    return 1 if stats["status"] == "failed" else 0

if __name__ == "__main__":
    raise SystemExit(main())
