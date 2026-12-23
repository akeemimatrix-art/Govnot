#!/usr/bin/env python3
"""Collect official regulator publications, analyse them, store them, and alert."""
from __future__ import annotations

import argparse
import calendar
import hashlib
import html
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import feedparser
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from bs4 import BeautifulSoup
from google import genai
from google.genai import types
from supabase import Client, create_client

from govsignal_utils import allowed_url, clean_list, is_recent, parse_datetime, utc_now

ROOT = Path(__file__).resolve().parent
SOURCES_PATH = ROOT / "config" / "sources.json"
UTC = timezone.utc
LOG = logging.getLogger("govsignal")
USER_AGENT = "GovSignal/0.1 (+https://github.com/akeemimatrix-art/govsignal; official-source research collector)"

AI_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "country": {"type": "STRING"},
        "sector": {"type": "STRING"},
        "product_type": {"type": "STRING"},
        "event_type": {"type": "STRING", "enum": ["approval", "clearance", "authorization", "rejection", "complete_response_letter", "recall", "safety_warning", "withdrawal", "suspension", "regulatory_change", "consultation", "funding", "macro_policy", "clinical_trial_authorized", "clinical_trial_status_change", "public_offering_filed", "public_offering_effective", "license_granted", "certification_granted", "environmental_approval", "product_registration", "other"]},
        "decision_status": {"type": "STRING", "enum": ["approved", "cleared", "authorized", "rejected", "not_approved", "under_review", "recalled", "suspended", "withdrawn", "proposed", "filed", "effective", "granted", "conditionally_approved", "expired", "renewed", "not_applicable", "unclear"]},
        "impact_score": {"type": "INTEGER", "minimum": 1, "maximum": 10},
        "sentiment": {"type": "STRING", "enum": ["Bullish", "Bearish", "Neutral"]},
        "why_it_matters": {"type": "STRING"},
        "assets_affected": {"type": "ARRAY", "items": {"type": "STRING"}, "maxItems": 8},
        "companies": {"type": "ARRAY", "items": {"type": "STRING"}, "maxItems": 8},
        "tickers": {"type": "ARRAY", "items": {"type": "STRING"}, "maxItems": 8},
        "market_impact_summary": {"type": "STRING"},
        "market_move_drivers": {"type": "ARRAY", "items": {"type": "STRING"}, "maxItems": 6},
        "catalyst_forecast_status": {"type": "STRING", "enum": ["forecastable", "resolved", "unforecastable"]},
        "catalyst_forecast_question": {"type": "STRING"},
        "catalyst_probability_pct": {"type": "INTEGER", "minimum": 0, "maximum": 100},
        "catalyst_probability_horizon_days": {"type": "INTEGER", "minimum": 0, "maximum": 1825},
        "catalyst_probability_confidence_pct": {"type": "INTEGER", "minimum": 0, "maximum": 100},
        "catalyst_probability_rationale": {"type": "STRING"},
        "catalyst_probability_drivers": {"type": "ARRAY", "items": {"type": "STRING"}, "maxItems": 6},
        "stock_implications": {
            "type": "ARRAY",
            "maxItems": 6,
            "items": {
                "type": "OBJECT",
                "properties": {
                    "company": {"type": "STRING"},
                    "ticker": {"type": "STRING"},
                    "exchange": {"type": "STRING"},
                    "listing_status": {"type": "STRING", "enum": ["public", "private", "subsidiary", "unknown"]},
                    "relationship": {"type": "STRING", "enum": ["direct_issuer", "parent_company", "competitor", "supplier", "customer", "partner", "sector_peer", "asset_or_index", "other"]},
                    "direction": {"type": "STRING", "enum": ["positive", "negative", "mixed", "unclear"]},
                    "mechanism": {"type": "STRING"},
                    "evidence_basis": {"type": "STRING", "enum": ["named_in_publication", "clearly_identified", "sector_level_only", "unconfirmed"]},
                    "confidence": {"type": "NUMBER", "minimum": 0, "maximum": 1}
                },
                "required": ["company", "ticker", "exchange", "listing_status", "relationship", "direction", "mechanism", "evidence_basis", "confidence"]
            }
        },
        "is_investment_relevant": {"type": "BOOLEAN"},
        "confidence": {"type": "NUMBER", "minimum": 0, "maximum": 1}
    },
    "required": ["country", "sector", "product_type", "event_type", "decision_status", "impact_score", "sentiment", "why_it_matters", "assets_affected", "companies", "tickers", "market_impact_summary", "market_move_drivers", "catalyst_forecast_status", "catalyst_forecast_question", "catalyst_probability_pct", "catalyst_probability_horizon_days", "catalyst_probability_confidence_pct", "catalyst_probability_rationale", "catalyst_probability_drivers", "stock_implications", "is_investment_relevant", "confidence"]
}

@dataclass
class Article:
    source: dict[str, Any]
    title: str
    url: str
    published_at: datetime | None
    summary: str = ""
    body_text: str = ""
    external_id: str | None = None
    raw_metadata: dict[str, Any] | None = None


def fetch_article_text(url: str, allowed_domains: list[str], session: requests.Session) -> str:
    if not allowed_url(url, allowed_domains):
        return ""
    try:
        response = session.get(url, timeout=(8, 20), headers={"Accept": "text/html"}, stream=True)
        response.raise_for_status()
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_content(32_768):
            if not chunk:
                break
            size += len(chunk)
            if size > 1_000_000:
                break
            chunks.append(chunk)
        content = b"".join(chunks).decode(response.encoding or "utf-8", errors="replace")
        soup = BeautifulSoup(content, "html.parser")
        for node in soup(["script", "style", "nav", "footer", "header", "noscript", "form"]):
            node.decompose()
        article = soup.find("article") or soup.find("main") or soup.body or soup
        text = " ".join(article.get_text(" ", strip=True).split())
        return text[:12_000]
    except requests.RequestException as exc:
        LOG.warning("Could not fetch article text %s: %s", url, exc)
        return ""


def http_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json, application/atom+xml, application/rss+xml, application/xml, text/xml, */*"})
    retry = Retry(
        total=2,
        connect=2,
        read=2,
        status=2,
        backoff_factor=1.0,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        respect_retry_after_header=True,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def fetch_rss(source: dict[str, Any], session: requests.Session) -> list[Article]:
    response = session.get(source["source_url"], timeout=(10, 45))
    response.raise_for_status()
    parsed = feedparser.parse(response.content)
    articles: list[Article] = []
    domains = source.get("allowed_domains", [])
    for entry in parsed.entries:
        url = str(entry.get("link") or "").strip()
        if not url or not allowed_url(url, domains):
            continue
        published = None
        if entry.get("published_parsed"):
            published = datetime.fromtimestamp(calendar.timegm(entry.published_parsed), tz=UTC)
        elif entry.get("updated_parsed"):
            published = datetime.fromtimestamp(calendar.timegm(entry.updated_parsed), tz=UTC)
        else:
            published = parse_datetime(entry.get("published") or entry.get("updated"))
        summary_html = str(entry.get("summary") or entry.get("description") or "")
        summary = BeautifulSoup(summary_html, "html.parser").get_text(" ", strip=True)[:5_000]
        articles.append(Article(
            source=source,
            title=str(entry.get("title") or "Untitled official publication").strip()[:500],
            url=url,
            published_at=published,
            summary=summary,
            external_id=str(entry.get("id") or entry.get("guid") or "") or None,
            raw_metadata={"feed_id": entry.get("id"), "tags": [str(x.get("term", "")) for x in entry.get("tags", [])]},
        ))
    return articles


def fetch_federal_register(source: dict[str, Any], session: requests.Session, since: date) -> list[Article]:
    params = {
        "per_page": 100,
        "order": "newest",
        "conditions[publication_date][gte]": since.isoformat(),
        "conditions[agencies][]": "food-and-drug-administration",
    }
    response = session.get(source["source_url"], params=params, timeout=(10, 30))
    response.raise_for_status()
    payload = response.json()
    docs = payload.get("results", []) if isinstance(payload, dict) else []
    articles: list[Article] = []
    for doc in docs:
        url = str(doc.get("html_url") or doc.get("public_inspection_pdf_url") or "")
        if not url or not allowed_url(url, source.get("allowed_domains", [])):
            continue
        date_value = doc.get("publication_date") or doc.get("filed_at")
        articles.append(Article(
            source=source,
            title=str(doc.get("title") or "Federal Register document")[:500],
            url=url,
            published_at=parse_datetime(date_value),
            summary=str(doc.get("abstract") or doc.get("excerpts") or "")[:5_000],
            external_id=str(doc.get("document_number") or "") or None,
            raw_metadata={"document_number": doc.get("document_number"), "type": doc.get("type"), "agencies": doc.get("agencies", []), "citation": doc.get("citation")},
        ))
    return articles


def fetch_openfda_device(source: dict[str, Any], session: requests.Session, since: date) -> list[Article]:
    start = since.strftime("%Y%m%d")
    end = utc_now().strftime("%Y%m%d")
    field = source.get("date_field", "decision_date")
    params: dict[str, Any] = {
        "search": f"{field}:[{start} TO {end}]",
        "sort": f"{field}:desc",
        "limit": 100,
    }
    api_key = os.getenv("OPENFDA_API_KEY")
    if api_key:
        params["api_key"] = api_key
    response = session.get(source["source_url"], params=params, timeout=(10, 30))
    if response.status_code == 404:
        return []
    response.raise_for_status()
    payload = response.json()
    rows = payload.get("results", []) if isinstance(payload, dict) else []
    articles: list[Article] = []
    for row in rows:
        decision_date = str(row.get(field) or "")
        if not decision_date:
            continue
        if source["id"].endswith("510k"):
            external_id = str(row.get("k_number") or row.get("k_number_2") or "unknown")
            name = row.get("device_name") or "Medical device"
            applicant = row.get("applicant") or row.get("applicant_name") or ""
            url = f"https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfpmn/pmn.cfm?ID={external_id}"
            details = f"510(k) number: {external_id}. Device: {name}. Applicant: {applicant}. Decision date: {decision_date}. Decision: {row.get('decision_description') or row.get('decision_code') or '510(k) decision'}."
        else:
            external_id = str(row.get("pma_number") or "unknown")
            name = row.get("trade_name") or row.get("trade_name_2") or "Medical device"
            applicant = row.get("applicant") or ""
            url = f"https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfpma/pma.cfm?id={external_id}"
            details = f"PMA number: {external_id}. Trade name: {name}. Applicant: {applicant}. Decision date: {decision_date}. Decision code: {row.get('decision_code') or ''}."
        articles.append(Article(
            source=source,
            title=f"FDA {source.get('record_type', 'device decision')}: {name}",
            url=url,
            published_at=parse_datetime(decision_date),
            summary=details,
            external_id=external_id,
            raw_metadata={k: row.get(k) for k in ("k_number", "pma_number", "device_name", "trade_name", "applicant", "decision_code", "decision_description", "decision_date") if row.get(k) is not None},
        ))
    return articles



def fetch_openfda_drugsfda(source: dict[str, Any], session: requests.Session, since: date) -> list[Article]:
    start = since.strftime("%Y%m%d")
    end = utc_now().strftime("%Y%m%d")
    field = source.get("date_field", "submissions.submission_status_date")
    params: dict[str, Any] = {
        "search": f"{field}:[{start} TO {end}]",
        "sort": f"{field}:desc",
        "limit": 100,
    }
    api_key = os.getenv("OPENFDA_API_KEY")
    if api_key:
        params["api_key"] = api_key
    response = session.get(source["source_url"], params=params, timeout=(10, 30))
    if response.status_code == 404:
        return []
    response.raise_for_status()
    payload = response.json()
    records = payload.get("results", []) if isinstance(payload, dict) else []
    articles: list[Article] = []
    for record in records:
        app_number = str(record.get("application_number") or "")
        sponsor = str(record.get("sponsor_name") or "")
        products = record.get("products") or []
        product_names = [str(p.get("brand_name") or "") for p in products if p.get("brand_name")]
        active_ingredients = []
        for product in products:
            active_ingredients.extend(str(x.get("name") or "") for x in (product.get("active_ingredients") or []) if x.get("name"))
        relevant = []
        for sub in record.get("submissions") or []:
            sub_date = str(sub.get("submission_status_date") or "")
            sub_status = str(sub.get("submission_status") or "").upper()
            sub_type = str(sub.get("submission_type") or "").upper()
            try:
                parsed_date = parse_datetime(sub_date)
            except Exception:
                parsed_date = None
            if parsed_date and parsed_date.date() >= since and sub_status == "AP":
                # Original approvals are the strongest new-product signal; include approved supplements too.
                relevant.append((sub, parsed_date, sub_type == "ORIG"))
        if not relevant:
            continue
        # One record per application/submission in the query window. The application page is the official source.
        for sub, published, is_original in relevant:
            sub_number = str(sub.get("submission_number") or "")
            clean_app = re.sub(r"^[A-Z]+", "", app_number)
            if not app_number or not clean_app:
                continue
            url = f"https://www.accessdata.fda.gov/scripts/cder/daf/index.cfm?event=overview.process&ApplNo={clean_app}"
            if sub_number:
                url += f"#submission-{sub_number}"
            label = ", ".join(product_names[:3]) or app_number
            approval_kind = "New drug application approved" if is_original else "Drug application supplement approved"
            details = (
                f"{approval_kind}. Application: {app_number}. Submission: {sub_number}. "
                f"Sponsor: {sponsor}. Products: {', '.join(product_names[:5])}. "
                f"Active ingredients: {', '.join(active_ingredients[:8])}. "
                f"Submission status: {sub.get('submission_status')}. Date: {published.date().isoformat()}."
            )
            articles.append(Article(
                source=source,
                title=f"FDA {approval_kind.lower()}: {label}",
                url=url,
                published_at=published,
                summary=details[:5_000],
                external_id=f"{app_number}:{sub_number or published.date().isoformat()}",
                raw_metadata={"application_number": app_number, "submission_number": sub_number, "submission_type": sub.get("submission_type"), "submission_status": sub.get("submission_status"), "submission_status_date": sub.get("submission_status_date"), "sponsor_name": sponsor, "product_names": product_names},
            ))
    return articles

def fetch_source(source: dict[str, Any], session: requests.Session, since: date) -> list[Article]:
    adapter = source.get("adapter")
    if adapter == "rss":
        return fetch_rss(source, session)
    if adapter == "federal_register":
        return fetch_federal_register(source, session, since)
    if adapter == "openfda_device":
        return fetch_openfda_device(source, session, since)
    if adapter == "openfda_drugsfda":
        return fetch_openfda_drugsfda(source, session, since)
    raise ValueError(f"Unsupported or disabled adapter: {adapter}")


def content_hash(article: Article) -> str:
    text = "\n".join([article.title, article.url, article.summary, article.body_text])
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def is_transient_ai_error(exc: Exception) -> bool:
    status = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    try:
        if int(status) in {408, 429, 500, 502, 503, 504}:
            return True
    except (TypeError, ValueError):
        pass
    message = str(exc).lower()
    return any(token in message for token in (
        "503", "unavailable", "resource_exhausted", "429",
        "500", "502", "504", "timed out", "temporarily unavailable",
    ))


def generate_analysis(client: genai.Client, prompt: str, model: str):
    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=AI_SCHEMA,
        temperature=0.1,
    )
    try:
        return client.models.generate_content(model=model, contents=prompt, config=config)
    except Exception as primary_error:
        fallback_model = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash").strip()
        if not is_transient_ai_error(primary_error) or not fallback_model or fallback_model == model:
            raise
        LOG.warning(
            "Primary Gemini model %s returned a transient error; trying fallback model %s: %s",
            model,
            fallback_model,
            str(primary_error)[:500],
        )
        return client.models.generate_content(model=fallback_model, contents=prompt, config=config)


def catalyst_deadline_exceeds_horizon(question: str, horizon_days: int, as_of: date | None = None) -> bool:
    """Reject a future-event probability whose explicit deadline lies beyond its horizon."""
    if not question or horizon_days <= 0:
        return False
    reference = as_of or date.today()
    month_map = {name.lower(): index for index, name in enumerate(calendar.month_name) if name}
    month_pattern = "|".join(month_map)
    month_match = re.search(
        rf"\b(?:by|before|on|no later than|expected by|targeted for)\s+({month_pattern})\s+(?:(\d{{1,2}}),?\s+)?(20\d{{2}})\b",
        question,
        flags=re.IGNORECASE,
    )
    target: date | None = None
    if month_match:
        try:
            year = int(month_match.group(3))
            month = month_map[month_match.group(1).lower()]
            day = int(month_match.group(2) or 1)
            target = date(year, month, min(day, calendar.monthrange(year, month)[1]))
        except (ValueError, TypeError):
            target = None
    if target is None:
        iso_match = re.search(
            r"\b(?:by|before|on|no later than)\s+(20\d{2})-(\d{2})-(\d{2})\b",
            question,
            flags=re.IGNORECASE,
        )
        if iso_match:
            try:
                target = date(*(int(iso_match.group(i)) for i in (1, 2, 3)))
            except ValueError:
                target = None
    return bool(target and (target - reference).days > horizon_days + 45)



def analyse_article(article: Article, client: genai.Client, model: str) -> dict[str, Any]:
    evidence = "\n".join([
        f"Official source: {article.source.get('name')}",
        f"Country/region: {article.source.get('country')}",
        f"Agency: {article.source.get('agency')} ({article.source.get('acronym')})",
        f"Publication date: {article.published_at.isoformat() if article.published_at else 'unknown'}",
        f"Forecast analysis date: {utc_now().isoformat()}",
        f"Headline: {article.title}",
        f"Source summary: {article.summary[:5000]}",
        f"Article text: {article.body_text[:10000]}",
        f"Official URL: {article.url}",
    ])
    prompt = f"""You are a cautious institutional research analyst reviewing an official government, regulator, securities filing, certification body, or licensing authority publication.

Cover market-entry and public-company catalysts across biotech and pharmaceuticals; medical devices and regulated software/AI; public offerings and IPOs; finance and fintech; telecom and radio hardware; aerospace and aviation; energy and nuclear; chemicals and agriculture; automotive and mobility; and other regulated sectors. Identify named issuers, sponsors, applicants, products, projects and tickers only when supported by the evidence. If a ticker is not explicitly identified or highly certain from the exact company and exchange context, return an empty tickers list.

Distinguish a filing or application from a decision. In particular, a public-offering registration statement being filed is not the same as being declared effective; an application receipt, consultation, clinical-trial registry entry, company registration, establishment listing or preliminary permit is not final product approval or a licence to operate. A general-purpose software release should not be described as requiring pre-market approval unless the source supports a regulated use or product category. Medical-purpose software may be regulated as a medical device depending on its intended use and applicable law. Record the precise milestone, jurisdiction and conditions. Do not invent facts or approvals, and do not infer that an announcement will move a stock price. Score potential research materiality, not expected returns.

Impact score guide:
1-3: routine or narrow administrative item; 4-5: relevant to a niche product/company; 6-7: meaningful product, company, or sector development; 8-9: potentially material approval/rejection, major safety action, policy shift, or broad market impact; 10: exceptional, system-wide or landmark event. Give low scores when a source headline is vague or lacks decision details.

Sentiment is the likely direction for the most directly affected issuer/asset, not the whole market. Use Neutral when effects are mixed, uncertain, or unidentifiable. Explain the most important positive and negative spillovers in two short sentences at most. Keep asset names concrete (e.g. named company, drug category, device segment, currency, commodity, sovereign bond) and avoid broad generic labels.

Sentiment is the likely direction for the most directly affected issuer/asset, not the whole market. Use Neutral when effects are mixed, uncertain, or unidentifiable. Explain the most important positive and negative spillovers in two short sentences at most.

INVESTOR-FOCUSED STOCK MAPPING IS REQUIRED:
- Identify the listed company that is the direct applicant, sponsor, manufacturer, operator or issuer if the official publication names it. Add its stock to stock_implications when it is publicly traded and the listing is confidently identifiable.
- You may add a competitor, supplier, customer or sector peer only when the relationship is well supported by the publication or clearly established facts. Mark it as indirect; do not imply that the regulator acted on that company.
- For every stock_implications entry, the company field must name the actual listed company whose shares are being discussed. Provide ticker, exchange, listing_status, relationship, direction, mechanism, evidence_basis and confidence. The direction is a plausible fundamental exposure, NOT a stock-price forecast.
- Only provide a ticker and exchange when you are highly confident the exact legal/company name maps to the correct listed issuer. Prefer an empty ticker and exchange over a guess. Never invent a ticker.
- If the official applicant/manufacturer is a subsidiary that is not separately listed, do not label the subsidiary as a public stock. You may map the publicly listed parent only if the ownership link is confidently known: set company to the listed parent, relationship to parent_company, and explain the named subsidiary in the mechanism. If the parent relationship is uncertain, leave the ticker and exchange empty and describe the applicant without implying it is listed.
- Use evidence_basis "named_in_publication" for a company directly named in the source, "clearly_identified" for a reliable identity match, "sector_level_only" when describing broad industry effects without an identifiable issuer, and "unconfirmed" when the link is uncertain. Do not put an unconfirmed or sector-only company into a ticker-specific recommendation.
- Explain how the event could affect financial expectations: product revenue or addressable market, time-to-market, market share, pricing, reimbursement, costs/margins, legal or regulatory risk, capital expenditure, project viability, financing or competitive pressure. State the causal chain, not just "bullish" or "bearish".
- In market_impact_summary give a concise 2–4 sentence explanation of the most relevant potential company/sector exposure and the main counter-risk or uncertainty. In market_move_drivers provide 1–6 concrete, evidence-linked drivers.
- If the notice contains no identifiable public issuer, leave stock_implications empty and explicitly say so in market_impact_summary. Explain any sector-wide channel separately; never force a ticker into the result.
- Do not tell the user to buy, sell or short. Do not claim that an approval guarantees share-price appreciation or that a rejection guarantees a decline. Market reactions depend on expectations, valuation, financing, competition and other news.

EVENT PROBABILITY IS A DIFFERENT FORECAST FROM STOCK-PRICE MOVEMENT:
- Set catalyst_forecast_status to "resolved" when the precise event in this notice has already happened (e.g. an approval was granted, a recall issued, or an offering became effective). Do not assign a future probability to an event that is already resolved.
- Set it to "forecastable" only when the evidence describes a specific, unresolved, binary future milestone for a named company/product/project (e.g. whether a pending application will be approved). Write that question in a way that can later be marked yes or no.
- For an unresolved event, estimate catalyst_probability_pct from the official evidence, the procedural stage, known review timelines, disclosed risks, and historical base rates only when the evidence actually supports them. Do not invent a base rate. Give a 0–100 estimate, a horizon from 1 to 1825 days (up to five years), a 0–100 confidence measure, and the main evidence. If the source gives a dated milestone, set the horizon to match that date; do not use a 365-day horizon for a milestone several years away. A forecast is a model judgement, not a fact.
- If the source does not support a measurable future event, set status to "unforecastable", probability and horizon to 0, and say why. Do not invent a future deadline merely to fill the fields.
- catalyst_probability_pct means probability the named event happens within the stated horizon. It is NOT the probability the stock price rises.
- Do not use Polymarket or other prediction-market prices as if they were your own probability. Those are stored separately as market consensus.

Evidence:
{evidence}
"""
    response = generate_analysis(client, prompt, model)
    result = json.loads(response.text or "{}")
    score = max(1, min(10, int(result.get("impact_score", 1))))
    confidence = max(0.0, min(1.0, float(result.get("confidence", 0.0))))
    sentiment = result.get("sentiment") if result.get("sentiment") in {"Bullish", "Bearish", "Neutral"} else "Neutral"
    catalyst_status = (
        result.get("catalyst_forecast_status")
        if result.get("catalyst_forecast_status") in {"forecastable", "resolved", "unforecastable"}
        else "unforecastable"
    )
    catalyst_question = str(result.get("catalyst_forecast_question") or "").strip()[:700]
    catalyst_horizon = max(0, min(1825, int(result.get("catalyst_probability_horizon_days", 0) or 0)))
    catalyst_probability = max(0, min(100, int(result.get("catalyst_probability_pct", 0) or 0)))
    if catalyst_status == "forecastable" and (not catalyst_question or catalyst_horizon < 1):
        catalyst_status = "unforecastable"
        catalyst_probability = 0
        catalyst_horizon = 0
    elif catalyst_status == "forecastable" and catalyst_deadline_exceeds_horizon(
        catalyst_question, catalyst_horizon, utc_now().date()
    ):
        catalyst_status = "unforecastable"
        catalyst_probability = 0
        catalyst_horizon = 0
        result["catalyst_probability_rationale"] = (
            "The stated event deadline falls outside the forecast horizon returned by the model. "
            "The event probability is withheld until a consistent horizon can be assessed."
        )

    return {
        "country": str(result.get("country") or article.source.get("country") or "Unknown")[:100],
        "sector": str(result.get("sector") or "Unclassified")[:100],
        "product_type": str(result.get("product_type") or "")[:120],
        "event_type": str(result.get("event_type") or "other"),
        "decision_status": str(result.get("decision_status") or "unclear"),
        "impact_score": score,
        "sentiment": sentiment,
        "why_it_matters": str(result.get("why_it_matters") or "Not enough information to assess the economic or market implications.")[:1_500],
        "assets_affected": clean_list(result.get("assets_affected")),
        "companies": clean_list(result.get("companies")),
        "tickers": clean_list(result.get("tickers")),
        "market_impact_summary": str(result.get("market_impact_summary") or "No market-impact assessment was returned.")[:2_000],
        "market_move_drivers": clean_list(result.get("market_move_drivers"))[:6],
        "catalyst_forecast_status": catalyst_status,
        "catalyst_forecast_question": catalyst_question,
        "catalyst_probability_pct": catalyst_probability,
        "catalyst_probability_horizon_days": catalyst_horizon,
        "catalyst_probability_confidence_pct": max(0, min(100, int(result.get("catalyst_probability_confidence_pct", 0) or 0))),
        "catalyst_probability_rationale": str(result.get("catalyst_probability_rationale") or "")[:1_500],
        "catalyst_probability_drivers": clean_list(result.get("catalyst_probability_drivers"))[:6],
        "stock_implications": clean_stock_implications(result.get("stock_implications")),
        "is_investment_relevant": bool(result.get("is_investment_relevant", False)),
        "ai_confidence": confidence,
    }



def clean_stock_implications(value: Any) -> list[dict[str, Any]]:
    """Validate structured issuer links and remove unsupported ticker claims."""
    if not isinstance(value, list):
        return []
    allowed_listing = {"public", "private", "subsidiary", "unknown"}
    allowed_relationship = {"direct_issuer", "parent_company", "competitor", "supplier", "customer", "partner", "sector_peer", "asset_or_index", "other"}
    allowed_direction = {"positive", "negative", "mixed", "unclear"}
    allowed_evidence = {"named_in_publication", "clearly_identified", "sector_level_only", "unconfirmed"}
    cleaned: list[dict[str, Any]] = []
    for entry in value[:6]:
        if not isinstance(entry, dict):
            continue
        company = str(entry.get("company") or "").strip()[:160]
        if not company:
            continue
        listing_status = str(entry.get("listing_status") or "unknown")
        if listing_status not in allowed_listing:
            listing_status = "unknown"
        evidence_basis = str(entry.get("evidence_basis") or "unconfirmed")
        if evidence_basis not in allowed_evidence:
            evidence_basis = "unconfirmed"
        ticker = str(entry.get("ticker") or "").strip().upper().replace("$", "")
        exchange = str(entry.get("exchange") or "").strip().upper()
        # Never show an apparent public ticker for a private, unconfirmed or sector-only link.
        if listing_status != "public" or evidence_basis in {"sector_level_only", "unconfirmed"}:
            ticker = ""
            exchange = ""
        if ticker and (len(ticker) > 12 or not all(ch.isalnum() or ch in ".-" for ch in ticker)):
            ticker = ""
            exchange = ""
        relationship = str(entry.get("relationship") or "other")
        if relationship not in allowed_relationship:
            relationship = "other"
        direction = str(entry.get("direction") or "unclear")
        if direction not in allowed_direction:
            direction = "unclear"
        try:
            confidence = max(0.0, min(1.0, float(entry.get("confidence", 0.0))))
        except (TypeError, ValueError):
            confidence = 0.0
        cleaned.append({
            "company": company,
            "ticker": ticker,
            "exchange": exchange,
            "listing_status": listing_status,
            "relationship": relationship,
            "direction": direction,
            "mechanism": str(entry.get("mechanism") or "The publication does not establish a specific financial transmission channel.")[:700],
            "evidence_basis": evidence_basis,
            "confidence": confidence,
        })
    return cleaned


def make_supabase() -> Client:
    url = os.getenv("SUPABASE_URL", "").strip()
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not url or not key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required")
    return create_client(url, key)


def upsert_source_registry(db: Client, sources: list[dict[str, Any]]) -> None:
    rows = []
    for source in sources:
        rows.append({
            "id": source["id"],
            "name": source["name"],
            "country": source["country"],
            "country_code": source.get("country_code"),
            "agency": source.get("agency"),
            "acronym": source.get("acronym"),
            "official_home_url": source.get("official_home_url"),
            "approval_info_url": source.get("approval_info_url"),
            "source_url": source.get("source_url"),
            "adapter": source.get("adapter"),
            "enabled": bool(source.get("enabled")),
            "description": source.get("description"),
            "updated_at": utc_now().isoformat(),
        })
    for i in range(0, len(rows), 100):
        db.table("source_registry").upsert(rows[i:i + 100], on_conflict="id").execute()


def send_ntfy(article: Article, analysis: dict[str, Any]) -> bool:
    topic = os.getenv("NTFY_TOPIC", "").strip()
    if not topic:
        LOG.info("ntfy not configured; skipping push notification")
        return False
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", topic):
        LOG.error("NTFY_TOPIC must be 8-128 characters using only letters, numbers, hyphens, or underscores")
        return False
    impact_threshold = int(os.getenv("ALERT_IMPACT_THRESHOLD", "8"))
    if analysis["impact_score"] < impact_threshold or not analysis["is_investment_relevant"]:
        return False
    agency = str(article.source.get("acronym") or article.source.get("agency") or "Official source")
    country = str(article.source.get("country") or "")
    event = str(analysis["event_type"]).replace("_", " ").title()
    status = str(analysis["decision_status"]).replace("_", " ").title()
    published = article.published_at.strftime("%Y-%m-%d %H:%M UTC") if article.published_at else "Date unavailable"
    stock_lines = []
    for stock in analysis.get("stock_implications", [])[:4]:
        ticker = f"${stock.get('ticker')} · {stock.get('exchange')}" if stock.get("ticker") else "Ticker not verified"
        direction = str(stock.get("direction") or "unclear").title()
        relationship = str(stock.get("relationship") or "other").replace("_", " ")
        stock_lines.append(
            f"- {stock.get('company') or 'Company'} ({ticker}) · {relationship} · {direction} exposure\n"
            f"  Why: {str(stock.get('mechanism') or '')[:300]}"
        )
    stock_block = "\n".join(stock_lines) if stock_lines else "No listed stock could be confidently identified from this notice."
    drivers = analysis.get("market_move_drivers", [])
    driver_block = "\n".join(f"- {str(x)[:220]}" for x in drivers[:4])
    message = (
        f"{article.title}\n"
        f"{agency} · {country}\n"
        f"{event} / {status} · {analysis['sentiment']} · Catalyst score {analysis['impact_score']}/10\n"
        f"{published}\n\n"
        f"STOCKS IN FOCUS\n{stock_block}\n\n"
        f"HOW IT COULD AFFECT MARKETS\n{str(analysis.get('market_impact_summary') or analysis['why_it_matters'])[:650]}\n"
        f"{('Potential move drivers:\\n' + driver_block) if driver_block else ''}\n"
        f"Official source: {article.url}\n"
        "Potential business-impact pathways, not share-price forecasts or buy/sell instructions."
    )
    try:
        response = requests.post(
            f"https://ntfy.sh/{topic}",
            data=message.encode("utf-8"),
            headers={
                "Title": f"GovSignal high-impact alert · {analysis['impact_score']}/10",
                "Priority": "high",
                "Tags": "bell,chart_with_upwards_trend",
                "Click": article.url,
            },
            timeout=(8, 20),
        )
        response.raise_for_status()
        return True
    except requests.RequestException as exc:
        LOG.error("ntfy push notification failed: %s", exc)
        return False


def send_telegram(article: Article, analysis: dict[str, Any]) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        LOG.info("Telegram not configured; skipping alert")
        return False
    impact_threshold = int(os.getenv("ALERT_IMPACT_THRESHOLD", "8"))
    if analysis["impact_score"] < impact_threshold or not analysis["is_investment_relevant"]:
        return False
    safe_title = html.escape(article.title)
    safe_agency = html.escape(str(article.source.get("acronym") or article.source.get("agency") or "Official source"))
    safe_impact = html.escape(str(analysis["impact_score"]))
    safe_event = html.escape(str(analysis["event_type"]).replace("_", " ").title())
    safe_status = html.escape(str(analysis["decision_status"]).replace("_", " ").title())
    safe_why = html.escape(analysis["why_it_matters"][:700])
    safe_url = html.escape(article.url, quote=True)
    published = article.published_at.strftime("%Y-%m-%d %H:%M UTC") if article.published_at else "Date unavailable"
    stock_lines = []
    for stock in analysis.get("stock_implications", [])[:4]:
        ticker = f"${stock.get('ticker')} · {stock.get('exchange')}" if stock.get("ticker") else "Ticker not verified"
        stock_lines.append(
            f"• <b>{html.escape(str(stock.get('company') or 'Company'))}</b> — {html.escape(ticker)}\n"
            f"  {html.escape(str(stock.get('relationship') or 'other').replace('_', ' '))} · {html.escape(str(stock.get('direction') or 'unclear'))}\n"
            f"  {html.escape(str(stock.get('mechanism') or '')[:260])}"
        )
    stock_block = "\n\n".join(stock_lines) if stock_lines else "No listed stock could be confidently identified from this notice."
    safe_market = html.escape(str(analysis.get("market_impact_summary") or analysis["why_it_matters"])[:650])
    drivers = analysis.get("market_move_drivers", [])
    safe_drivers = "\n".join("• " + html.escape(str(x)[:220]) for x in drivers[:4])
    message = (
        f"<b>GovSignal HIGH-IMPACT ALERT · {safe_impact}/10</b>\n"
        f"<b>{safe_title}</b>\n"
        f"{safe_agency} · {html.escape(str(article.source.get('country') or ''))}\n"
        f"{safe_event} / {safe_status} · {html.escape(analysis['sentiment'])}\n"
        f"{published}\n\n"
        f"<b>STOCKS IN FOCUS</b>\n{stock_block}\n\n"
        f"<b>HOW IT COULD AFFECT MARKETS</b>\n{safe_market}\n"
        f"{('<b>Potential move drivers</b>\\n' + safe_drivers) if safe_drivers else ''}\n\n"
        f"<a href=\"{safe_url}\">Open official source</a>\n"
        "<i>Potential business-impact pathways, not share-price forecasts or buy/sell instructions.</i>"
    )
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": message, "parse_mode": "HTML", "disable_web_page_preview": True},
            timeout=(8, 20),
        )
        response.raise_for_status()
        payload = response.json()
        if not payload.get("ok"):
            raise RuntimeError(f"Telegram API returned not-ok: {payload}")
        return True
    except requests.RequestException as exc:
        LOG.error("Telegram alert failed: %s", exc)
        return False


def article_base_row(article: Article, digest: str) -> dict[str, Any]:
    return {
        "source_id": article.source["id"],
        "canonical_url": article.url,
        "external_id": article.external_id,
        "title": article.title,
        "summary": article.summary[:5_000],
        "body_text": article.body_text[:12_000],
        "published_at": article.published_at.isoformat() if article.published_at else None,
        "country": article.source.get("country") or "Unknown",
        "country_code": article.source.get("country_code"),
        "agency": article.source.get("agency"),
        "acronym": article.source.get("acronym"),
        "analysis_status": "pending",
        "analysis_error": None,
        "market_impact_summary": None,
        "market_move_drivers": [],
        "stock_implications": [],
        "market_analysis_status": "pending",
        "market_analysis_error": None,
        "catalyst_forecast_status": "pending",
        "catalyst_forecast_question": None,
        "catalyst_probability_pct": None,
        "catalyst_probability_horizon_days": None,
        "catalyst_probability_confidence_pct": None,
        "catalyst_probability_rationale": None,
        "catalyst_probability_drivers": [],
        "raw_metadata": article.raw_metadata or {},
        "content_hash": digest,
        "updated_at": utc_now().isoformat(),
    }


def insert_pending_article(db: Client, article: Article, digest: str, error: str) -> bool:
    row = article_base_row(article, digest)
    row["analysis_error"] = error[:1_000]
    try:
        db.table("intelligence_items").insert(row).execute()
        LOG.warning("Saved publication as pending analysis: %s", article.url)
        return True
    except Exception as exc:
        message = str(exc).lower()
        if "duplicate" in message or "23505" in message or "unique" in message:
            LOG.info("Pending publication already exists: %s", article.url)
            return False
        raise


def complete_pending_article(db: Client, article: Article, analysis: dict[str, Any], digest: str) -> None:
    update = {
        "country": analysis["country"],
        "sector": analysis["sector"],
        "product_type": analysis["product_type"],
        "event_type": analysis["event_type"],
        "decision_status": analysis["decision_status"],
        "sentiment": analysis["sentiment"],
        "impact_score": analysis["impact_score"],
        "why_it_matters": analysis["why_it_matters"],
        "assets_affected": analysis["assets_affected"],
        "companies": analysis["companies"],
        "tickers": analysis["tickers"],
        "ai_confidence": analysis["ai_confidence"],
        "is_investment_relevant": analysis["is_investment_relevant"],
        "market_impact_summary": analysis["market_impact_summary"],
        "market_move_drivers": analysis["market_move_drivers"],
        "stock_implications": analysis["stock_implications"],
        "market_analysis_status": "complete",
        "market_analysis_error": None,
        "market_analysis_updated_at": utc_now().isoformat(),
        "catalyst_forecast_status": analysis["catalyst_forecast_status"],
        "catalyst_forecast_question": analysis["catalyst_forecast_question"] or None,
        "catalyst_probability_pct": analysis["catalyst_probability_pct"] if analysis["catalyst_forecast_status"] == "forecastable" else None,
        "catalyst_probability_horizon_days": analysis["catalyst_probability_horizon_days"] if analysis["catalyst_forecast_status"] == "forecastable" else None,
        "catalyst_probability_confidence_pct": analysis["catalyst_probability_confidence_pct"] if analysis["catalyst_forecast_status"] == "forecastable" else None,
        "catalyst_probability_rationale": analysis["catalyst_probability_rationale"] or None,
        "catalyst_probability_drivers": analysis["catalyst_probability_drivers"],
        "catalyst_forecast_updated_at": utc_now().isoformat(),
        "analysis_status": "complete",
        "analysis_error": None,
        "content_hash": digest,
        "updated_at": utc_now().isoformat(),
    }
    db.table("intelligence_items").update(update).eq("canonical_url", article.url).execute()


def persist_article(db: Client, article: Article, analysis: dict[str, Any], digest: str) -> bool:
    row = article_base_row(article, digest)
    row.update({
        "country": analysis["country"],
        "sector": analysis["sector"],
        "product_type": analysis["product_type"],
        "event_type": analysis["event_type"],
        "decision_status": analysis["decision_status"],
        "sentiment": analysis["sentiment"],
        "impact_score": analysis["impact_score"],
        "why_it_matters": analysis["why_it_matters"],
        "assets_affected": analysis["assets_affected"],
        "companies": analysis["companies"],
        "tickers": analysis["tickers"],
        "ai_confidence": analysis["ai_confidence"],
        "is_investment_relevant": analysis["is_investment_relevant"],
        "market_impact_summary": analysis["market_impact_summary"],
        "market_move_drivers": analysis["market_move_drivers"],
        "stock_implications": analysis["stock_implications"],
        "market_analysis_status": "complete",
        "market_analysis_error": None,
        "market_analysis_updated_at": utc_now().isoformat(),
        "catalyst_forecast_status": analysis["catalyst_forecast_status"],
        "catalyst_forecast_question": analysis["catalyst_forecast_question"] or None,
        "catalyst_probability_pct": analysis["catalyst_probability_pct"] if analysis["catalyst_forecast_status"] == "forecastable" else None,
        "catalyst_probability_horizon_days": analysis["catalyst_probability_horizon_days"] if analysis["catalyst_forecast_status"] == "forecastable" else None,
        "catalyst_probability_confidence_pct": analysis["catalyst_probability_confidence_pct"] if analysis["catalyst_forecast_status"] == "forecastable" else None,
        "catalyst_probability_rationale": analysis["catalyst_probability_rationale"] or None,
        "catalyst_probability_drivers": analysis["catalyst_probability_drivers"],
        "catalyst_forecast_updated_at": utc_now().isoformat(),
        "analysis_status": "complete",
        "analysis_error": None,
    })
    try:
        db.table("intelligence_items").insert(row).execute()
        return True
    except Exception as exc:
        message = str(exc).lower()
        if "duplicate" in message or "23505" in message or "unique" in message:
            LOG.info("Duplicate publication skipped: %s", article.url)
            return False
        raise



def is_new_alert_candidate(existing_row: dict[str, Any] | None) -> bool:
    """Only alert for new items or previously pending items, never historical reanalysis."""
    if existing_row is None:
        return True
    return existing_row.get("analysis_status") != "complete" and not existing_row.get("notification_sent_at")


def get_max_new_items_per_source() -> int:
    raw_value = os.getenv("MAX_NEW_ITEMS_PER_SOURCE", "5").strip()
    try:
        limit = int(raw_value)
    except ValueError as exc:
        raise RuntimeError("MAX_NEW_ITEMS_PER_SOURCE must be an integer from 1 to 100") from exc
    if not 1 <= limit <= 100:
        raise RuntimeError("MAX_NEW_ITEMS_PER_SOURCE must be an integer from 1 to 100")
    return limit


def run_collector(dry_run: bool = False, only_source: str | None = None) -> dict[str, Any]:
    sources = json.loads(SOURCES_PATH.read_text(encoding="utf-8"))
    if only_source:
        sources = [s for s in sources if s["id"] == only_source]
        if not sources:
            raise ValueError(f"Unknown source id: {only_source}")
    active_sources = [s for s in sources if s.get("enabled") and s.get("adapter") != "manual_review"]
    if only_source and sources and sources[0].get("adapter") != "manual_review":
        active_sources = [sources[0]] if sources[0].get("enabled") else []
    max_age = int(os.getenv("MAX_AGE_DAYS", "14"))
    max_new_items_per_source = get_max_new_items_per_source()
    since = (utc_now() - timedelta(days=max_age)).date()
    stats: dict[str, Any] = {"sources_checked": 0, "items_seen": 0, "items_inserted": 0, "items_analyzed": 0, "items_pending": 0, "alerts_sent": 0, "errors": []}
    db: Client | None = None
    ai_client: genai.Client | None = None
    if not dry_run:
        db = make_supabase()
        upsert_source_registry(db, json.loads(SOURCES_PATH.read_text(encoding="utf-8")))
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is required for AI enrichment")
        ai_client = genai.Client(api_key=api_key)
    model = os.getenv("GEMINI_MODEL", "").strip() or "gemini-3.8-flash"
    session = http_session()
    started_at = utc_now()

    fallback_model = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash").strip()
    LOG.info(
        "Per-source new-item limit: %s; primary model: %s; fallback model: %s",
        max_new_items_per_source,
        model,
        fallback_model or "disabled",
    )
    for source in active_sources:
        stats["sources_checked"] += 1
        source_error: str | None = None
        source_new_items = 0
        try:
            LOG.info("Checking %s", source["name"])
            articles = fetch_source(source, session, since)
            for article in articles:
                stats["items_seen"] += 1
                if not is_recent(article.published_at, max_age):
                    continue

                existing_row = None
                if not dry_run:
                    assert db is not None and ai_client is not None
                    existing = (
                        db.table("intelligence_items")
                        .select("id,analysis_status,market_analysis_status,catalyst_forecast_status,notification_sent_at")
                        .eq("canonical_url", article.url)
                        .limit(1)
                        .execute()
                    )
                    if existing.data:
                        existing_row = existing.data[0]
                        if (
                            existing_row.get("analysis_status") == "complete"
                            and existing_row.get("market_analysis_status") == "complete"
                            and existing_row.get("catalyst_forecast_status") in {"forecastable", "resolved", "unforecastable"}
                        ):
                            continue

                article.body_text = fetch_article_text(article.url, source.get("allowed_domains", []), session)
                if not article.summary and article.body_text:
                    article.summary = article.body_text[:2_000]

                if dry_run:
                    LOG.info("DRY RUN: %s | %s | %s", article.published_at, article.title, article.url)
                    stats["items_inserted"] += 1
                    source_new_items += 1
                else:
                    assert db is not None and ai_client is not None
                    digest = content_hash(article)
                    try:
                        analysis = analyse_article(article, ai_client, model)
                    except Exception as analysis_exc:
                        error_text = str(analysis_exc)[:1_000]
                        LOG.exception("AI analysis failed for %s; preserving it as pending", article.url)
                        stats["items_pending"] += 1
                        stats["errors"].append({
                            "source_id": source["id"],
                            "error": f"AI analysis pending: {error_text}",
                        })
                        if existing_row:
                            db.table("intelligence_items").update({
                                "market_analysis_status": "pending",
                                "market_analysis_error": error_text,
                                "updated_at": utc_now().isoformat(),
                            }).eq("canonical_url", article.url).execute()
                        else:
                            if insert_pending_article(db, article, digest, error_text):
                                stats["items_inserted"] += 1
                        source_new_items += 1
                        if source_new_items >= max_new_items_per_source:
                            break
                        continue

                    if existing_row:
                        complete_pending_article(db, article, analysis, digest)
                        stats["items_analyzed"] += 1
                    elif persist_article(db, article, analysis, digest):
                        stats["items_inserted"] += 1
                        stats["items_analyzed"] += 1
                    else:
                        continue

                    source_new_items += 1
                    if is_new_alert_candidate(existing_row) and analysis["is_investment_relevant"] and analysis["impact_score"] >= int(os.getenv("ALERT_IMPACT_THRESHOLD", "8")):
                        notification_sent = send_ntfy(article, analysis) or send_telegram(article, analysis)
                        if notification_sent:
                            db.table("intelligence_items").update({
                                "notification_sent_at": utc_now().isoformat()
                            }).eq("canonical_url", article.url).execute()
                            stats["alerts_sent"] += 1

                if source_new_items >= max_new_items_per_source:
                    LOG.info(
                        "Reached per-source processing limit (%s) for %s; remaining items can be collected in later runs",
                        max_new_items_per_source,
                        source["id"],
                    )
                    break
        except Exception as exc:
            source_error = str(exc)[:1_000]
            LOG.exception("Source failed: %s", source["id"])
            stats["errors"].append({"source_id": source["id"], "error": source_error})
        finally:
            if db:
                try:
                    heartbeat = {
                        "last_checked_at": utc_now().isoformat(),
                        "last_error": source_error,
                    }
                    if source_error is None:
                        heartbeat["last_success_at"] = utc_now().isoformat()
                    db.table("source_registry").update(heartbeat).eq("id", source["id"]).execute()
                except Exception:
                    LOG.debug("Could not update source heartbeat for %s", source["id"])

    stats["status"] = "failed" if stats["errors"] and not (stats["items_inserted"] or stats["items_analyzed"]) else ("partial" if stats["errors"] or stats["items_pending"] else "success")
    stats["started_at"] = started_at.isoformat()
    stats["finished_at"] = utc_now().isoformat()
    LOG.info("Run summary: %s", json.dumps(stats))
    if db:
        try:
            db.table("collector_runs").insert({
                "workflow": "collector",
                "started_at": started_at.isoformat(),
                "finished_at": stats["finished_at"],
                "status": stats["status"],
                "sources_checked": stats["sources_checked"],
                "items_seen": stats["items_seen"],
                "items_inserted": stats["items_inserted"],
                "alerts_sent": stats["alerts_sent"],
                "errors": stats["errors"],
                "metadata": {"max_age_days": max_age, "model": model, "fallback_model": fallback_model, "items_analyzed": stats["items_analyzed"], "items_pending": stats["items_pending"], "max_new_items_per_source": max_new_items_per_source},
            }).execute()
        except Exception as exc:
            LOG.warning("Could not write collector run log: %s", exc)
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Fetch and display recent source records without Supabase or AI")
    parser.add_argument("--source", help="Run only one source id from config/sources.json")
    args = parser.parse_args()
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        stats = run_collector(dry_run=args.dry_run, only_source=args.source)
        return 1 if stats["status"] == "failed" else 0
    except Exception as exc:
        LOG.exception("Collector stopped: %s", exc)
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
