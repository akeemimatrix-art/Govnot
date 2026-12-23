#!/usr/bin/env python3
"""GovSignal forecast engine.

Imports public Polymarket market observations and, only when a commercial/public
display entitlement is explicitly enabled, collects stock/options snapshots.
Builds auditable catalyst and price-move forecasts and scores them at fixed horizons.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import statistics
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

import requests
from supabase import Client, create_client

LOG = logging.getLogger("govsignal.forecast")
UTC = timezone.utc
POLYMARKET_MARKETS_URL = "https://gamma-api.polymarket.com/markets"
POLYMARKET_BOOK_URL = "https://clob.polymarket.com/book"
ALPACA_DATA_URL = "https://data.alpaca.markets"
HORIZONS = {"1d": 1, "7d": 5, "30d": 21, "90d": 63}
TARGETS = (1.0, 2.0, 4.0)
STOP_WORDS = {
    "will", "the", "a", "an", "of", "to", "for", "in", "on", "by", "before",
    "after", "within", "over", "under", "this", "that", "be", "is", "are",
    "get", "have", "has", "company", "stock", "shares", "share", "price",
    "market", "and", "or", "with", "from", "its", "their", "it", "at",
    "2026", "2027", "2028", "2029", "2030"
}


def now_utc() -> datetime:
    return datetime.now(UTC)


def as_iso(value: Any) -> str | None:
    if not value:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat()
    return str(value)


def parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    except ValueError:
        return None


def json_value(value: Any, fallback: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return fallback
    return value if value is not None else fallback


def as_float(value: Any) -> float | None:
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def make_db() -> Client:
    url = os.getenv("SUPABASE_URL", "").strip()
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not url or not key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required")
    return create_client(url, key)


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({
        "User-Agent": "GovSignal Forecast Research/1.0 (+https://github.com/akeemimatrix-art/Govnot)",
        "Accept": "application/json",
    })
    return session


def tokenise(value: str) -> set[str]:
    words = set(re.findall(r"[a-z0-9][a-z0-9.-]{1,}", str(value or "").lower()))
    return {word for word in words if word not in STOP_WORDS}


def jaccard_similarity(left: str, right: str) -> float:
    a, b = tokenise(left), tokenise(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def load_tracked_items(db: Client) -> list[dict[str, Any]]:
    response = (
        db.table("intelligence_items")
        .select(
            "id,title,canonical_url,published_at,sector,event_type,decision_status,"
            "sentiment,impact_score,ai_confidence,market_impact_summary,market_move_drivers,"
            "stock_implications,catalyst_forecast_status,catalyst_forecast_question,"
            "catalyst_probability_pct,catalyst_probability_horizon_days,"
            "catalyst_probability_confidence_pct,catalyst_probability_rationale,"
            "catalyst_probability_drivers,market_analysis_status"
        )
        .eq("analysis_status", "complete")
        .eq("market_analysis_status", "complete")
        .order("published_at", desc=True)
        .limit(1000)
        .execute()
    )
    return response.data or []


def build_company_index(items: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], dict[str, set[str]]]:
    companies: dict[str, dict[str, Any]] = {}
    ticker_to_items: dict[str, set[str]] = {}
    for item in items:
        for stock in item.get("stock_implications") or []:
            if not isinstance(stock, dict):
                continue
            ticker = str(stock.get("ticker") or "").strip().upper()
            name = str(stock.get("company") or "").strip()
            if not ticker or not name or not re.fullmatch(r"[A-Z0-9.-]{1,12}", ticker):
                continue
            companies.setdefault(ticker, {
                "ticker": ticker,
                "company": name,
                "exchange": stock.get("exchange") or None,
                "relationship": stock.get("relationship") or None,
            })
            ticker_to_items.setdefault(ticker, set()).add(str(item["id"]))
    return companies, ticker_to_items


def parse_poly_market(raw: dict[str, Any]) -> dict[str, Any] | None:
    outcomes = json_value(raw.get("outcomes"), [])
    prices = json_value(raw.get("outcomePrices"), [])
    if isinstance(outcomes, dict):
        outcome_map = outcomes
        outcomes = ["Yes", "No"] if ("yes" in outcome_map or "no" in outcome_map) else list(outcome_map.keys())
        if not prices and isinstance(raw.get("outcomePrices"), list):
            prices = raw.get("outcomePrices")
    if not isinstance(outcomes, list) or not isinstance(prices, list):
        return None
    yes_price = None
    for index, outcome in enumerate(outcomes):
        if str(outcome).strip().lower() == "yes" and index < len(prices):
            yes_price = as_float(prices[index])
            break
    if yes_price is None and len(prices) >= 1 and len(outcomes) == 1:
        yes_price = as_float(prices[0])
    volume = as_float(raw.get("volumeNum") or raw.get("volume"))
    liquidity = as_float(raw.get("liquidityNum") or raw.get("liquidity"))
    end_date = parse_dt(raw.get("endDate"))
    if raw.get("closed") is True or raw.get("active") is False:
        return None
    if end_date and end_date <= now_utc():
        return None
    return {
        "external_market_id": str(raw.get("id") or raw.get("conditionId") or raw.get("slug") or ""),
        "external_event_id": str(raw.get("eventId") or raw.get("event_id") or "") or None,
        "question": str(raw.get("question") or "").strip(),
        "slug": raw.get("slug"),
        "market_url": "https://polymarket.com/event/" + str(raw.get("eventSlug") or raw.get("event_slug") or raw.get("slug")) if (raw.get("eventSlug") or raw.get("event_slug") or raw.get("slug")) else None,
        "description": str(raw.get("description") or "")[:6000],
        "outcomes": outcomes,
        "outcome_prices": prices,
        "yes_probability_pct": round(yes_price * 100, 2) if yes_price is not None and 0 <= yes_price <= 1 else None,
        "liquidity_usd": liquidity,
        "volume_usd": volume,
        "end_date": as_iso(end_date),
        "resolution_source": raw.get("resolutionSource") or raw.get("resolution_source"),
        "token_ids": (
            json_value(raw.get("clobTokenIds"), [])
            if raw.get("clobTokenIds")
            else [
                str(raw.get("outcomes", {}).get("yes", {}).get("tokenId") or ""),
                str(raw.get("outcomes", {}).get("no", {}).get("tokenId") or ""),
            ] if isinstance(raw.get("outcomes"), dict) else []
        ),
        "raw_payload": raw,
    }


def company_name_aliases(name: str) -> list[str]:
    value = re.sub(
        r"\b(incorporated|inc|corporation|corp|company|co|limited|ltd|llc|lp|plc|ag|sa|nv|holdings|holding|group|technologies|technology)\b",
        " ",
        str(name or "").lower(),
    )
    value = re.sub(r"[^a-z0-9 ]+", " ", value)
    words = [x for x in value.split() if x and x not in {"and", "the"}]
    # For prediction markets, require a complete, distinctive multiword issuer
    # name. A single surname/brand word such as Abbott or Johnson is ambiguous.
    if len(words) >= 2:
        return list(dict.fromkeys([" ".join(words[:2]), " ".join(words)]))
    return []
def market_matches_companies(market: dict[str, Any], company_index: dict[str, dict[str, Any]], ticker_to_items: dict[str, set[str]]) -> dict[str, Any]:
    # Descriptions can contain unrelated examples; match only the actual question and slug.
    text = " ".join([
        market.get("question") or "",
        market.get("slug") or "",
    ]).lower()
    tickers: list[str] = []
    names: list[str] = []
    item_ids: set[str] = set()
    for ticker, company in company_index.items():
        # Do not match very short tickers (e.g. C, AI, CAT) as ordinary words.
        if len(ticker) >= 4 and re.search(rf"(?<![a-z0-9]){re.escape(ticker.lower())}(?![a-z0-9])", text):
            tickers.append(ticker)
            names.append(company["company"])
            item_ids.update(ticker_to_items.get(ticker, set()))
        aliases = company_name_aliases(company["company"])
        if any(alias in text for alias in aliases) and ticker not in tickers:
            tickers.append(ticker)
            names.append(company["company"])
            item_ids.update(ticker_to_items.get(ticker, set()))
    return {
        "matched_tickers": sorted(set(tickers)),
        "matched_companies": sorted(set(names)),
        "matched_item_ids": sorted(item_ids),
    }


def fetch_polymarket_markets(
    session: requests.Session,
    company_index: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Search Polymarket for each tracked issuer, then fetch its individual event markets."""
    collected: dict[str, dict[str, Any]] = {}
    for ticker, company in company_index.items():
        search_terms = company_name_aliases(company["company"])
        # Prefer a two-word legal-name stem, then the strongest individual company name.
        query = search_terms[0] if search_terms else company["company"]
        try:
            response = session.get(
                "https://gamma-api.polymarket.com/public-search",
                params={
                    "q": query,
                    "events_status": "active",
                    "limit_per_type": 5,
                    "search_profiles": "false",
                    "search_tags": "false",
                },
                timeout=(8, 25),
            )
            response.raise_for_status()
            search_result = response.json()
        except requests.RequestException as exc:
            LOG.warning("Polymarket company search failed for %s (%s): %s", ticker, query, exc)
            continue
        events = search_result.get("events") or []
        for event in events[:5]:
            event_id = str(event.get("id") or "")
            if not event_id:
                continue
            try:
                detail_response = session.get(
                    f"https://gamma-api.polymarket.com/events/{event_id}",
                    timeout=(8, 25),
                )
                detail_response.raise_for_status()
                event_detail = detail_response.json()
            except requests.RequestException as exc:
                LOG.warning("Polymarket event detail failed for %s: %s", event_id, exc)
                continue
            if event_detail.get("closed") is True or event_detail.get("active") is False:
                continue
            event_title = str(event_detail.get("title") or event.get("title") or "")
            event_description = str(event_detail.get("description") or "")
            event_slug = event_detail.get("slug") or event.get("slug")
            for market in event_detail.get("markets") or []:
                if not isinstance(market, dict):
                    continue
                raw = dict(market)
                raw["eventId"] = event_id
                raw["eventSlug"] = event_slug
                raw["eventTitle"] = event_title
                raw["description"] = " ".join([
                    event_title,
                    event_description,
                    str(market.get("description") or ""),
                ])[:6000]
                raw.setdefault("active", True)
                raw.setdefault("closed", False)
                key = str(raw.get("id") or raw.get("conditionId") or raw.get("slug") or "")
                if key:
                    collected[key] = raw
        time.sleep(0.08)
    LOG.info(
        "Polymarket company search: %s issuers checked, %s event markets discovered",
        len(company_index),
        len(collected),
    )
    return list(collected.values())


def fetch_poly_book(session: requests.Session, token_id: str) -> tuple[float | None, float | None, float | None]:
    if not token_id:
        return None, None, None
    try:
        response = session.get(POLYMARKET_BOOK_URL, params={"token_id": token_id}, timeout=(5, 12))
        if response.status_code == 404:
            return None, None, None
        response.raise_for_status()
        book = response.json()
        bids = [as_float(x.get("price")) for x in book.get("bids", []) if isinstance(x, dict)]
        asks = [as_float(x.get("price")) for x in book.get("asks", []) if isinstance(x, dict)]
        bids = [x for x in bids if x is not None]
        asks = [x for x in asks if x is not None]
        bid = max(bids) if bids else None
        ask = min(asks) if asks else None
        spread = (ask - bid) * 100 if bid is not None and ask is not None and ask >= bid else None
        return bid, ask, spread
    except requests.RequestException as exc:
        LOG.warning("Polymarket order book unavailable: %s", exc)
        return None, None, None


def store_polymarket_observations(
    db: Client,
    session: requests.Session,
    raw_markets: list[dict[str, Any]],
    company_index: dict[str, dict[str, Any]],
    ticker_to_items: dict[str, set[str]],
) -> int:
    candidates: list[dict[str, Any]] = []
    for raw in raw_markets:
        market = parse_poly_market(raw)
        if not market or not market["external_market_id"] or not market["question"]:
            continue
        matched = market_matches_companies(market, company_index, ticker_to_items)
        if not matched["matched_tickers"]:
            continue
        market.update(matched)
        candidates.append(market)

    # Fetch order books only for the most liquid company-matched markets.
    candidates.sort(key=lambda x: x.get("liquidity_usd") or 0, reverse=True)
    inserted = 0
    for market in candidates:
        token_ids = market.get("token_ids")
        yes_token = token_ids[0] if isinstance(token_ids, list) and token_ids else ""
        bid, ask, spread = fetch_poly_book(session, str(yes_token))
        market["best_yes_bid"] = bid
        market["best_yes_ask"] = ask
        market["spread_pct"] = spread
        if market.get("yes_probability_pct") is None and bid is not None and ask is not None:
            market["yes_probability_pct"] = round(((bid + ask) / 2) * 100, 2)
        market["observed_at"] = now_utc().isoformat()
        market.pop("token_ids", None)
        try:
            db.table("prediction_market_observations").insert(market).execute()
            inserted += 1
        except Exception as exc:
            LOG.warning("Could not save Polymarket observation %s: %s", market["external_market_id"], exc)
    return inserted


def latest_polymarket_match(
    market_rows: list[dict[str, Any]], ticker: str, catalyst_question: str
) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    best_score = 0.0
    for market in market_rows:
        if ticker not in (market.get("matched_tickers") or []):
            continue
        end_date = parse_dt(market.get("end_date"))
        if end_date and end_date <= now_utc():
            continue
        score = jaccard_similarity(catalyst_question, str(market.get("question") or ""))
        # Company mention alone is not enough to compare probabilities. The actual event must match.
        if score >= 0.30 and score > best_score:
            best, best_score = market, score
    if not best:
        return None
    return {**best, "event_match_score": best_score}


def get_alpaca_headers() -> dict[str, str] | None:
    key = os.getenv("ALPACA_API_KEY", "").strip()
    secret = os.getenv("ALPACA_API_SECRET", "").strip()
    if not key or not secret:
        return None
    return {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}


def get_alpaca_json(session: requests.Session, url: str, headers: dict[str, str], params: dict[str, Any] | None = None) -> dict[str, Any] | None:
    response = session.get(url, headers=headers, params=params, timeout=(8, 25))
    response.raise_for_status()
    return response.json()


def fetch_stock_quote(session: requests.Session, headers: dict[str, str], symbol: str, feed: str) -> dict[str, Any] | None:
    url = f"{ALPACA_DATA_URL}/v2/stocks/{symbol}/quotes/latest"
    try:
        payload = get_alpaca_json(session, url, headers, {"feed": feed})
        quote = payload.get("quote") or {}
        bid, ask = as_float(quote.get("bp")), as_float(quote.get("ap"))
        bid_size, ask_size = as_float(quote.get("bs")), as_float(quote.get("as"))
        if bid is not None and ask is not None and bid > 0 and ask > 0 and ask >= bid:
            midpoint = (bid + ask) / 2
            stamp = parse_dt(quote.get("t")) or now_utc()
            return {
                "symbol": symbol, "price": midpoint, "bid": bid, "ask": ask,
                "volume": None, "quote_timestamp": stamp, "price_source": "bid_ask_midpoint",
                "feed": feed, "raw_payload": payload,
            }
        return None
    except requests.RequestException as exc:
        LOG.warning("Alpaca stock quote unavailable for %s: %s", symbol, exc)
        return None


def fetch_daily_bars(session: requests.Session, headers: dict[str, str], symbol: str, feed: str) -> list[dict[str, Any]]:
    start = (date.today() - timedelta(days=220)).isoformat()
    url = f"{ALPACA_DATA_URL}/v2/stocks/{symbol}/bars"
    try:
        payload = get_alpaca_json(session, url, headers, {
            "timeframe": "1Day", "start": start, "limit": 250, "adjustment": "split",
            "feed": feed, "sort": "asc",
        })
        bars = (payload.get("bars") or {}).get(symbol) or []
        return [bar for bar in bars if as_float(bar.get("c")) and parse_dt(bar.get("t"))]
    except requests.RequestException as exc:
        LOG.warning("Alpaca daily bars unavailable for %s: %s", symbol, exc)
        return []


def parse_option_contract(contract: str) -> tuple[date | None, str | None, float | None]:
    match = re.search(r"(\d{6})([CP])(\d{8})$", contract)
    if not match:
        return None, None, None
    try:
        expiry = datetime.strptime(match.group(1), "%y%m%d").date()
        strike = int(match.group(3)) / 1000
        return expiry, "call" if match.group(2) == "C" else "put", float(strike)
    except ValueError:
        return None, None, None


def fetch_near_atm_options(
    session: requests.Session,
    headers: dict[str, str],
    symbol: str,
    spot: float,
    feed: str,
) -> list[dict[str, Any]]:
    url = f"{ALPACA_DATA_URL}/v1beta1/options/snapshots/{symbol}"
    try:
        payload = get_alpaca_json(session, url, headers, {"feed": feed, "limit": 1000})
    except requests.RequestException as exc:
        LOG.warning("Alpaca option chain unavailable for %s: %s", symbol, exc)
        return []
    snapshots = payload.get("snapshots") or payload
    if not isinstance(snapshots, dict):
        return []
    today = now_utc().date()
    choices: list[dict[str, Any]] = []
    for contract, snapshot in snapshots.items():
        if not isinstance(snapshot, dict):
            continue
        expiry, option_type, strike = parse_option_contract(str(contract))
        if not expiry or not option_type or strike is None:
            continue
        days = (expiry - today).days
        if not 7 <= days <= 60:
            continue
        quote = snapshot.get("latestQuote") or {}
        trade = snapshot.get("latestTrade") or {}
        greeks = snapshot.get("greeks") or {}
        bid, ask = as_float(quote.get("bp")), as_float(quote.get("ap"))
        if bid is None or ask is None or bid < 0 or ask <= 0 or ask < bid:
            continue
        midpoint = (bid + ask) / 2
        iv = as_float(snapshot.get("impliedVolatility"))
        if iv is not None and iv > 3:
            iv = iv / 100
        choices.append({
            "contract_symbol": str(contract),
            "underlying_symbol": symbol,
            "option_type": option_type,
            "expiration": expiry.isoformat(),
            "days_to_expiration": days,
            "strike": strike,
            "bid": bid,
            "ask": ask,
            "midpoint": midpoint,
            "last_price": as_float(trade.get("p")),
            "implied_volatility": iv,
            "delta": as_float(greeks.get("delta")),
            "gamma": as_float(greeks.get("gamma")),
            "theta": as_float(greeks.get("theta")),
            "vega": as_float(greeks.get("vega")),
            "open_interest": int(snapshot.get("openInterest") or 0),
            "volume": int((snapshot.get("dailyBar") or {}).get("v") or 0),
            "underlying_price": as_float(snapshot.get("underlying_price")) or spot,
            "provider": "alpaca",
            "feed": feed,
            "quote_timestamp": parse_dt(quote.get("t")) or now_utc(),
            "raw_payload": snapshot,
        })
    # Select the nearest expiry to 30 calendar days, then the closest strike to spot.
    expiry_dates = sorted({x["expiration"] for x in choices}, key=lambda x: abs((date.fromisoformat(x) - today).days - 30))
    if not expiry_dates:
        return []
    chosen_expiry = expiry_dates[0]
    selected: list[dict[str, Any]] = []
    for option_type in ("call", "put"):
        same = [x for x in choices if x["expiration"] == chosen_expiry and x["option_type"] == option_type]
        if same:
            selected.append(min(same, key=lambda x: abs(x["strike"] - spot)))
    return selected


def daily_log_returns(bars: list[dict[str, Any]]) -> list[float]:
    closes = [as_float(x.get("c")) for x in bars]
    closes = [x for x in closes if x and x > 0]
    return [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]


def normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def probability_distribution(
    daily_returns: list[float],
    options_iv: float | None = None,
) -> tuple[dict[str, Any], float | None, float | None]:
    if len(daily_returns) < 30:
        return {}, None, None
    daily_mean = statistics.mean(daily_returns[-60:])
    daily_sigma = statistics.stdev(daily_returns[-60:])
    if daily_sigma <= 0:
        return {}, None, None
    realized_20 = statistics.stdev(daily_returns[-20:]) * math.sqrt(252) * 100 if len(daily_returns) >= 20 else None
    realized_60 = daily_sigma * math.sqrt(252) * 100
    method = "options_implied_lognormal" if options_iv and options_iv > 0 else "historical_drift_volatility"
    results: dict[str, Any] = {"method": method, "probability_type": "model_estimate_not_calibrated"}
    for label, trading_days in HORIZONS.items():
        mu = daily_mean * trading_days
        sigma = (options_iv * math.sqrt(trading_days / 252)) if options_iv and options_iv > 0 else daily_sigma * math.sqrt(trading_days)
        if sigma <= 0:
            continue
        # Under the options method this is a simplified risk-neutral lognormal approximation.
        if method == "options_implied_lognormal":
            mu = -0.5 * sigma * sigma
        row: dict[str, float] = {}
        for target in TARGETS:
            upper_z = (math.log1p(target / 100) - mu) / sigma
            lower_z = (math.log1p(-target / 100) - mu) / sigma
            row[f"up_{int(target)}pct"] = round((1 - normal_cdf(upper_z)) * 100, 2)
            row[f"down_{int(target)}pct"] = round(normal_cdf(lower_z) * 100, 2)
        results[label] = row
    return results, realized_20, realized_60


def historical_forward_probabilities(bars: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, int]]:
    closes = [as_float(x.get("c")) for x in bars]
    closes = [x for x in closes if x and x > 0]
    probabilities: dict[str, Any] = {}
    counts: dict[str, int] = {}
    for label, horizon in HORIZONS.items():
        returns = [
            (closes[i + horizon] / closes[i] - 1) * 100
            for i in range(0, max(0, len(closes) - horizon))
        ]
        counts[label] = len(returns)
        if len(returns) < 20:
            probabilities[label] = None
            continue
        probabilities[label] = {}
        for target in TARGETS:
            probabilities[label][f"up_{int(target)}pct"] = round(sum(x >= target for x in returns) / len(returns) * 100, 2)
            probabilities[label][f"down_{int(target)}pct"] = round(sum(x <= -target for x in returns) / len(returns) * 100, 2)
    return probabilities, counts


def latest_snapshot(db: Client, ticker: str) -> dict[str, Any] | None:
    result = (
        db.table("market_price_snapshots")
        .select("*").eq("symbol", ticker)
        .order("quote_timestamp", desc=True).limit(1).execute()
    )
    return result.data[0] if result.data else None


def matched_market_for_forecast(
    db: Client,
    ticker: str,
    question: str,
) -> dict[str, Any] | None:
    rows = (
        db.table("prediction_market_observations")
        .select("*")
        .contains("matched_tickers", [ticker])
        .order("observed_at", desc=True)
        .limit(100)
        .execute()
    ).data or []
    best = None
    best_score = 0.0
    for row in rows:
        score = jaccard_similarity(question, row.get("question") or "")
        if score >= 0.38 and score > best_score:
            best, best_score = row, score
    if not best:
        return None
    best["event_match_score"] = best_score
    return best


def fetch_option_contract_quotes(
    session: requests.Session,
    headers: dict[str, str],
    contract_symbols: list[str],
    feed: str,
) -> dict[str, dict[str, Any]]:
    output: dict[str, dict[str, Any]] = {}
    for offset in range(0, len(contract_symbols), 100):
        chunk = contract_symbols[offset:offset + 100]
        try:
            payload = get_alpaca_json(
                session,
                f"{ALPACA_DATA_URL}/v1beta1/options/snapshots",
                headers,
                {"symbols": ",".join(chunk), "feed": feed, "limit": 1000},
            )
            snapshots = payload.get("snapshots") or {}
            if not isinstance(snapshots, dict):
                continue
            for symbol, snapshot in snapshots.items():
                quote = snapshot.get("latestQuote") or {}
                bid, ask = as_float(quote.get("bp")), as_float(quote.get("ap"))
                if bid is None or ask is None or ask < bid or ask <= 0:
                    continue
                output[symbol] = {
                    "bid": bid,
                    "ask": ask,
                    "midpoint": (bid + ask) / 2,
                    "quote_timestamp": parse_dt(quote.get("t")),
                }
        except requests.RequestException as exc:
            LOG.warning("Could not refresh option quotes for %s: %s", ",".join(chunk), exc)
    return output


def save_stock_snapshots(
    db: Client,
    session: requests.Session,
    companies: dict[str, dict[str, Any]],
    items_by_ticker: dict[str, set[str]],
) -> dict[str, dict[str, Any]]:
    headers = get_alpaca_headers()
    licensed = os.getenv("MARKET_DATA_PUBLIC_DISPLAY_LICENSED", "false").strip().lower() == "true"
    if not headers:
        LOG.info("Alpaca API keys not configured; stock/options prices remain unavailable")
        return {}
    if not licensed:
        LOG.warning("Price provider connected but public display licence flag is false; quotes are not published")
        return {}
    stock_feed = os.getenv("ALPACA_STOCK_FEED", "iex").strip().lower()
    options_feed = os.getenv("ALPACA_OPTIONS_FEED", "indicative").strip().lower()
    saved: dict[str, dict[str, Any]] = {}
    for ticker, company in companies.items():
        quote = fetch_stock_quote(session, headers, ticker, stock_feed)
        if not quote:
            continue
        observed = quote["quote_timestamp"]
        try:
            db.table("market_price_snapshots").upsert({
                "symbol": ticker,
                "exchange": company.get("exchange"),
                "currency": "USD",
                "price": quote["price"],
                "bid": quote["bid"],
                "ask": quote["ask"],
                "volume": quote["volume"],
                "provider": "alpaca",
                "feed": stock_feed,
                "quote_timestamp": observed.isoformat(),
                "observed_at": now_utc().isoformat(),
                "data_delay_seconds": max(0, int((now_utc() - observed).total_seconds())),
                "data_rights_scope": "licensed_public_display",
                "raw_payload": quote["raw_payload"],
            }, on_conflict="symbol,provider,feed,quote_timestamp").execute()
        except Exception as exc:
            LOG.error("Could not persist licensed price for %s: %s", ticker, exc)
            continue
        bars = fetch_daily_bars(session, headers, ticker, stock_feed)
        latest_close = as_float(bars[-1].get("c")) if bars else None
        reference = quote["price"] or latest_close
        options = fetch_near_atm_options(session, headers, ticker, reference, options_feed) if reference else []
        for option in options:
            try:
                db.table("option_price_snapshots").upsert({
                    "underlying_symbol": option["underlying_symbol"],
                    "contract_symbol": option["contract_symbol"],
                    "option_type": option["option_type"],
                    "expiration": option["expiration"],
                    "strike": option["strike"],
                    "bid": option["bid"],
                    "ask": option["ask"],
                    "midpoint": option["midpoint"],
                    "last_price": option["last_price"],
                    "implied_volatility_pct": round(option["implied_volatility"] * 100, 4) if option.get("implied_volatility") is not None else None,
                    "delta": option["delta"],
                    "gamma": option["gamma"],
                    "theta": option["theta"],
                    "vega": option["vega"],
                    "open_interest": option["open_interest"],
                    "volume": option["volume"],
                    "underlying_price": option["underlying_price"],
                    "provider": option["provider"],
                    "feed": option["feed"],
                    "quote_timestamp": as_iso(option["quote_timestamp"]),
                    "observed_at": now_utc().isoformat(),
                    "data_rights_scope": "licensed_public_display",
                    "raw_payload": option["raw_payload"],
                }, on_conflict="contract_symbol,provider,feed,quote_timestamp").execute()
            except Exception as exc:
                LOG.warning("Could not save option snapshot %s: %s", option["contract_symbol"], exc)
        options_iv_values = [x["implied_volatility"] for x in options if x.get("implied_volatility") and x["implied_volatility"] > 0]
        options_iv = statistics.mean(options_iv_values) if options_iv_values else None
        distribution, vol20, vol60 = probability_distribution(daily_log_returns(bars), options_iv)
        historical, sample_counts = historical_forward_probabilities(bars)
        selected_options = []
        for x in options:
            selected_options.append({
                "contract_symbol": x["contract_symbol"],
                "option_type": x["option_type"],
                "expiration": x["expiration"],
                "strike": x["strike"],
                "bid": x["bid"],
                "ask": x["ask"],
                "midpoint": x["midpoint"],
                "implied_volatility_pct": round(x["implied_volatility"] * 100, 2) if x.get("implied_volatility") is not None else None,
                "delta": x.get("delta"),
                "gamma": x.get("gamma"),
                "theta": x.get("theta"),
                "vega": x.get("vega"),
                "open_interest": x.get("open_interest"),
                "volume": x.get("volume"),
                "feed": options_feed,
            })
        expected_move = None
        expiry = None
        if options_iv and options:
            days = min(x["days_to_expiration"] for x in options)
            expected_move = round(options_iv * math.sqrt(days / 365) * 100, 2)
            expiry = options[0]["expiration"]
        saved[ticker] = {
            "quote": quote,
            "bars": bars,
            "historical_probabilities": historical,
            "historical_sample_count": sample_counts,
            "forecast_probabilities": distribution,
            "realized_volatility_20d_pct": vol20,
            "realized_volatility_60d_pct": vol60,
            "options_iv_pct": round(options_iv * 100, 4) if options_iv else None,
            "options_expected_move_pct": expected_move,
            "options_expiration": expiry,
            "options_feed": options_feed if options else None,
            "options_context": {"contracts": selected_options, "data_feed": options_feed},
        }
    return saved


def ensure_forecast(
    db: Client,
    item: dict[str, Any],
    stock: dict[str, Any],
    price_data: dict[str, Any] | None,
    poly_market: dict[str, Any] | None,
) -> tuple[bool, dict[str, Any] | None]:
    ticker = str(stock.get("ticker") or "").strip().upper()
    if not ticker:
        return False, None
    existing = (
        db.table("catalyst_forecasts")
        .select("*")
        .eq("intelligence_item_id", item["id"])
        .eq("ticker", ticker)
        .limit(1)
        .execute()
    ).data
    current = existing[0] if existing else None
    event_status = item.get("catalyst_forecast_status")
    event_probability = as_float(item.get("catalyst_probability_pct")) if event_status == "forecastable" else None
    question = item.get("catalyst_forecast_question") or ""
    poly_probability = as_float(poly_market.get("yes_probability_pct")) if poly_market else None
    market_gap = round(event_probability - poly_probability, 2) if event_probability is not None and poly_probability is not None else None

    if current:
        # Keep the original starting price/time immutable. Refresh only the
        # event analysis and independent Polymarket consensus metadata.
        event_update = {
            "catalyst_event_status": event_status or "pending",
            "catalyst_question": question or None,
            "catalyst_probability_pct": event_probability,
            "catalyst_probability_horizon_days": item.get("catalyst_probability_horizon_days") if event_probability is not None else None,
            "catalyst_probability_confidence_pct": item.get("catalyst_probability_confidence_pct") if event_probability is not None else None,
            "catalyst_probability_rationale": item.get("catalyst_probability_rationale") if event_probability is not None else None,
            "catalyst_probability_drivers": item.get("catalyst_probability_drivers") or [],
            "intelligence_item_title": item.get("title"),
            "canonical_url": item.get("canonical_url"),
            "sector": item.get("sector"),
            "event_type": item.get("event_type"),
            "decision_status": item.get("decision_status"),
            "impact_score": item.get("impact_score"),
            "updated_at": now_utc().isoformat(),
        }
        if poly_market and current.get("forecast_status") not in {"evaluated", "stale"}:
            event_update.update({
                "polymarket_market_id": poly_market.get("external_market_id"),
                "polymarket_question": poly_market.get("question"),
                "polymarket_probability_pct": poly_probability,
                "polymarket_liquidity_usd": poly_market.get("liquidity_usd"),
                "polymarket_volume_usd": poly_market.get("volume_usd"),
                "polymarket_market_url": poly_market.get("market_url"),
                "polymarket_match_confidence_pct": round(poly_market.get("event_match_score", 0) * 100, 2),
                "polymarket_spread_pct": poly_market.get("spread_pct"),
                "polymarket_end_date": poly_market.get("end_date"),
                "polymarket_resolution_source": poly_market.get("resolution_source"),
                "market_probability_gap_pct": market_gap,
            })
        db.table("catalyst_forecasts").update(event_update).eq("id", current["id"]).execute()
        return False, current

    quote = price_data.get("quote") if price_data else None
    event_only = event_probability is not None
    status = "ready" if quote and price_data and price_data.get("forecast_probabilities") else ("event_only" if event_only else "awaiting_price_data")
    row = {
        "intelligence_item_id": item["id"],
        "intelligence_item_title": item.get("title"),
        "canonical_url": item.get("canonical_url"),
        "sector": item.get("sector"),
        "event_type": item.get("event_type"),
        "decision_status": item.get("decision_status"),
        "impact_score": item.get("impact_score"),
        "company": stock.get("company") or ticker,
        "ticker": ticker,
        "exchange": stock.get("exchange"),
        "relationship": stock.get("relationship"),
        "catalyst_direction": stock.get("direction"),
        "catalyst_event_status": event_status or "pending",
        "catalyst_question": question or None,
        "catalyst_probability_pct": event_probability,
        "catalyst_probability_horizon_days": item.get("catalyst_probability_horizon_days") if event_probability is not None else None,
        "catalyst_probability_confidence_pct": item.get("catalyst_probability_confidence_pct") if event_probability is not None else None,
        "catalyst_probability_rationale": item.get("catalyst_probability_rationale") if event_probability is not None else None,
        "catalyst_probability_drivers": item.get("catalyst_probability_drivers") or [],
        "polymarket_market_id": poly_market.get("external_market_id") if poly_market else None,
        "polymarket_market_url": poly_market.get("market_url") if poly_market else None,
        "polymarket_match_confidence_pct": round(poly_market.get("event_match_score", 0) * 100, 2) if poly_market else None,
        "polymarket_spread_pct": poly_market.get("spread_pct") if poly_market else None,
        "polymarket_end_date": poly_market.get("end_date") if poly_market else None,
        "polymarket_resolution_source": poly_market.get("resolution_source") if poly_market else None,
        "polymarket_question": poly_market.get("question") if poly_market else None,
        "polymarket_probability_pct": poly_probability,
        "polymarket_liquidity_usd": poly_market.get("liquidity_usd") if poly_market else None,
        "polymarket_volume_usd": poly_market.get("volume_usd") if poly_market else None,
        "market_probability_gap_pct": market_gap,
        "baseline_price": quote["price"] if quote else None,
        "baseline_price_at": as_iso(quote["quote_timestamp"]) if quote else None,
        "price_provider": "alpaca" if quote else None,
        "price_feed": quote.get("feed") if quote else None,
        "currency": "USD",
        "realized_volatility_20d_pct": price_data.get("realized_volatility_20d_pct") if price_data else None,
        "realized_volatility_60d_pct": price_data.get("realized_volatility_60d_pct") if price_data else None,
        "options_implied_volatility_pct": price_data.get("options_iv_pct") if price_data else None,
        "options_expected_move_pct": price_data.get("options_expected_move_pct") if price_data else None,
        "options_expiration": price_data.get("options_expiration") if price_data else None,
        "options_feed": price_data.get("options_feed") if price_data else None,
        "historical_return_probabilities": price_data.get("historical_probabilities") if price_data else {},
        "forecast_return_probabilities": price_data.get("forecast_probabilities") if price_data else {},
        "historical_sample_count": price_data.get("historical_sample_count") if price_data else {},
        "options_context": price_data.get("options_context") if price_data else {},
        "market_data_quality": (
            "licensed_market_data" if quote else
            "data_feed_not_configured"
        ),
        "forecast_status": status,
        "model_version": "price-probability-v1",
        "forecast_as_of": now_utc().isoformat(),
        "next_evaluation_at": (now_utc() + timedelta(days=1)).isoformat() if quote else None,
        "updated_at": now_utc().isoformat(),
    }
    try:
        result = db.table("catalyst_forecasts").insert(row).execute()
        saved = result.data[0] if result.data else row
        if quote:
            for horizon, days in (("1d", 1), ("7d", 7), ("30d", 30), ("90d", 90)):
                db.table("forecast_price_checks").upsert({
                    "forecast_id": saved["id"],
                    "horizon_code": horizon,
                    "scheduled_for": (now_utc() + timedelta(days=days)).isoformat(),
                    "baseline_price": quote["price"],
                    "check_status": "pending",
                }, on_conflict="forecast_id,horizon_code").execute()
        if price_data:
            for contract in (price_data.get("options_context") or {}).get("contracts", []):
                expiry = date.fromisoformat(contract["expiration"])
                baseline_mid = as_float(contract.get("midpoint"))
                if not baseline_mid or baseline_mid <= 0:
                    continue
                for horizon, days in (("1d", 1), ("7d", 7), ("30d", 30), ("90d", 90)):
                    scheduled = now_utc() + timedelta(days=days)
                    if expiry <= scheduled.date():
                        continue
                    db.table("forecast_option_checks").upsert({
                        "forecast_id": saved["id"],
                        "contract_symbol": contract["contract_symbol"],
                        "option_type": contract["option_type"],
                        "expiration": contract["expiration"],
                        "horizon_code": horizon,
                        "scheduled_for": scheduled.isoformat(),
                        "baseline_bid": contract.get("bid"),
                        "baseline_ask": contract.get("ask"),
                        "baseline_midpoint": baseline_mid,
                        "check_status": "pending",
                    }, on_conflict="forecast_id,contract_symbol,horizon_code").execute()
        return True, saved
    except Exception as exc:
        LOG.warning("Could not save forecast %s / %s: %s", item.get("id"), ticker, exc)
        return False, None


def evaluate_due_checks(db: Client, latest_prices: dict[str, dict[str, Any]]) -> int:
    pending = (
        db.table("forecast_price_checks")
        .select("*,catalyst_forecasts!inner(id,ticker,forecast_return_probabilities)")
        .eq("check_status", "pending")
        .lte("scheduled_for", now_utc().isoformat())
        .limit(1000)
        .execute()
    ).data or []
    completed = 0
    for check in pending:
        forecast = check.get("catalyst_forecasts") or {}
        ticker = forecast.get("ticker")
        quote_data = latest_prices.get(ticker)
        if not quote_data:
            continue
        quote = quote_data.get("quote") or {}
        observed_at = quote.get("quote_timestamp")
        if not observed_at or observed_at < (parse_dt(check.get("scheduled_for")) or now_utc()):
            continue
        baseline = as_float(check.get("baseline_price"))
        current = as_float(quote.get("price"))
        if not baseline or not current or baseline <= 0:
            continue
        actual_return = (current / baseline - 1) * 100
        hit = {
            "1": actual_return >= 1,
            "2": actual_return >= 2,
            "4": actual_return >= 4,
            "down_1": actual_return <= -1,
            "down_2": actual_return <= -2,
            "down_4": actual_return <= -4,
        }
        probs = (forecast.get("forecast_return_probabilities") or {}).get(check.get("horizon_code")) or {}
        update = {
            "observed_price": current,
            "price_provider": "alpaca",
            "price_feed": quote.get("feed"),
            "observed_at": as_iso(observed_at),
            "actual_return_pct": round(actual_return, 6),
            "hit_up_1pct": hit["1"],
            "hit_up_2pct": hit["2"],
            "hit_up_4pct": hit["4"],
            "hit_down_1pct": hit["down_1"],
            "hit_down_2pct": hit["down_2"],
            "hit_down_4pct": hit["down_4"],
            "check_status": "complete",
        }
        for key, target in (("1", "1pct"), ("2", "2pct"), ("4", "4pct")):
            probability = as_float(probs.get(f"up_{target}"))
            if probability is not None:
                update[f"brier_up_{target}"] = round((probability / 100 - (1 if hit[key] else 0)) ** 2, 8)
            downside_probability = as_float(probs.get(f"down_{target}"))
            if downside_probability is not None:
                update[f"brier_down_{target}"] = round((downside_probability / 100 - (1 if hit[f"down_{key}"] else 0)) ** 2, 8)
        db.table("forecast_price_checks").update(update).eq("id", check["id"]).execute()
        completed += 1
    return completed


def evaluate_due_option_checks(
    db: Client,
    session: requests.Session,
    headers: dict[str, str] | None,
    feed: str,
) -> int:
    if not headers:
        return 0
    pending = (
        db.table("forecast_option_checks")
        .select("id,contract_symbol,baseline_midpoint,scheduled_for")
        .eq("check_status", "pending")
        .lte("scheduled_for", now_utc().isoformat())
        .limit(500)
        .execute()
    ).data or []
    if not pending:
        return 0
    symbols = sorted({str(row["contract_symbol"]) for row in pending})
    latest = fetch_option_contract_quotes(session, headers, symbols, feed)
    completed = 0
    for row in pending:
        quote = latest.get(row["contract_symbol"])
        if not quote or not quote.get("quote_timestamp"):
            continue
        scheduled = parse_dt(row.get("scheduled_for")) or now_utc()
        if quote["quote_timestamp"] < scheduled:
            continue
        baseline = as_float(row.get("baseline_midpoint"))
        current = as_float(quote.get("midpoint"))
        if not baseline or not current or baseline <= 0:
            continue
        db.table("forecast_option_checks").update({
            "observed_bid": quote["bid"],
            "observed_ask": quote["ask"],
            "observed_midpoint": current,
            "observed_at": quote["quote_timestamp"].isoformat(),
            "actual_return_pct": round((current / baseline - 1) * 100, 6),
            "check_status": "complete",
        }).eq("id", row["id"]).execute()
        completed += 1
    return completed


def run() -> dict[str, Any]:
    db = make_db()
    session = make_session()
    items = load_tracked_items(db)
    companies, ticker_to_items = build_company_index(items)
    LOG.info("Loaded %s analysed items and %s unique listed tickers", len(items), len(companies))

    market_observations = 0
    latest_market_rows: list[dict[str, Any]] = []
    try:
        raw_markets = fetch_polymarket_markets(session, companies)
        market_observations = store_polymarket_observations(db, session, raw_markets, companies, ticker_to_items)
        if companies:
            response = (
                db.table("prediction_market_observations")
                .select("*")
                .order("observed_at", desc=True)
                .limit(2500)
                .execute()
            )
            latest_market_rows = response.data or []
        LOG.info("Saved %s matched Polymarket market observations", market_observations)
    except Exception as exc:
        LOG.exception("Polymarket ingestion failed: %s", exc)

    price_data: dict[str, dict[str, Any]] = {}
    latest_prices: dict[str, dict[str, Any]] = {}
    try:
        price_data = save_stock_snapshots(db, session, companies, ticker_to_items)
        latest_prices = price_data
    except Exception as exc:
        LOG.exception("Market price collection failed: %s", exc)

    forecasts_created = 0
    for item in items:
        for stock in item.get("stock_implications") or []:
            if not isinstance(stock, dict) or not stock.get("ticker"):
                continue
            ticker = str(stock["ticker"]).upper()
            question = str(item.get("catalyst_forecast_question") or "")
            poly = latest_polymarket_match(latest_market_rows, ticker, question) if question else None
            created, _ = ensure_forecast(db, item, stock, price_data.get(ticker), poly)
            if created:
                forecasts_created += 1

    checks_completed = 0
    if latest_prices:
        checks_completed = evaluate_due_checks(db, latest_prices)
    option_checks_completed = 0
    option_headers = get_alpaca_headers()
    option_feed = os.getenv("ALPACA_OPTIONS_FEED", "indicative").strip().lower()
    if option_headers and os.getenv("MARKET_DATA_PUBLIC_DISPLAY_LICENSED", "false").lower() == "true":
        option_checks_completed = evaluate_due_option_checks(db, session, option_headers, option_feed)

    # Counts are returned for GitHub Actions logs and monitoring.
    return {
        "items_scanned": len(items),
        "tickers_scanned": len(companies),
        "polymarket_observations_saved": market_observations,
        "market_price_symbols": len(price_data),
        "forecasts_created": forecasts_created,
        "price_checks_completed": checks_completed,
        "option_checks_completed": option_checks_completed,
        "public_price_feed_enabled": os.getenv("MARKET_DATA_PUBLIC_DISPLAY_LICENSED", "false").lower() == "true",
    }


if __name__ == "__main__":
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        print(json.dumps(run(), indent=2, default=str))
    except Exception as exc:
        LOG.exception("Forecast engine failed: %s", exc)
        raise
