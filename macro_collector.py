#!/usr/bin/env python3
"""Refresh country-level World Bank indicators (not breaking-news events)."""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from supabase import create_client

ROOT = Path(__file__).resolve().parent
INDICATORS = json.loads((ROOT / "config" / "world_bank_indicators.json").read_text(encoding="utf-8"))
LOG = logging.getLogger("govsignal.macro")


def fetch_indicator(indicator: dict[str, str], first_year: int, last_year: int) -> list[dict[str, Any]]:
    base = f"https://api.worldbank.org/v2/country/all/indicator/{indicator['code']}"
    params = {"format": "json", "per_page": 1000, "date": f"{first_year}:{last_year}"}
    page = 1
    rows: list[dict[str, Any]] = []
    session = requests.Session()
    session.headers["User-Agent"] = "GovSignal/0.1 (World Bank public indicator collector)"
    while True:
        params["page"] = page
        response = session.get(base, params=params, timeout=(10, 30))
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, list) or len(payload) < 2 or not isinstance(payload[1], list):
            break
        meta, observations = payload[0], payload[1]
        for obs in observations:
            country = obs.get("country") or {}
            country_id = str(obs.get("countryiso3code") or country.get("id") or "").strip()
            country_name = str(country.get("value") or "").strip()
            value = obs.get("value")
            year = obs.get("date")
            if not country_id or not country_name or value is None or not str(year).isdigit():
                continue
            rows.append({
                "country_code": country_id,
                "country_name": country_name,
                "indicator_code": indicator["code"],
                "indicator_name": indicator["name"],
                "category": indicator.get("category"),
                "year": int(year),
                "value": value,
                "unit": None,
                "source_url": base,
                "fetched_at": datetime.now(timezone.utc).isoformat(),
            })
        if page >= int(meta.get("pages", 1)):
            break
        page += 1
    return rows


def main() -> int:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    supabase_url = os.getenv("SUPABASE_URL", "").strip()
    service_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not supabase_url or not service_key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required")
    db = create_client(supabase_url, service_key)
    current_year = datetime.now(timezone.utc).year
    inserted = 0
    for indicator in INDICATORS:
        LOG.info("Fetching World Bank indicator %s", indicator["code"])
        rows = fetch_indicator(indicator, current_year - 10, current_year)
        for index in range(0, len(rows), 500):
            batch = rows[index:index + 500]
            db.table("macro_observations").upsert(batch, on_conflict="country_code,indicator_code,year").execute()
        inserted += len(rows)
        LOG.info("Upserted %s rows for %s", len(rows), indicator["code"])
    LOG.info("Macro refresh completed; processed %s observations", inserted)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
