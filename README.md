# GovSignal

**Global Government & Regulatory Intelligence for Investors**

GovSignal monitors official government announcements and regulatory decisions, enriches new items with AI analysis, stores them in Supabase Postgres, and sends high-priority ntfy push alerts (Telegram is an optional fallback). A responsive, installable web dashboard is deployed on Render.

> **Important:** GovSignal is an information and research tool, not investment advice. An approval, rejection, recall, or policy announcement does not guarantee a share-price move. Scores are heuristic AI assessments and must be checked against the original official source.

## What is included

- Official-source registry for the 22 medicine/device regulators in the supplied list.
- Confirmed working collectors for official FDA, EMA, MHRA and Health Canada feeds, including approval/decision notices and safety actions. Australian TGA feed attempts returned HTTP 403/read timeouts and have been moved to manual review.
- A conservative source policy: agencies without a confirmed machine-readable feed/API are registered but disabled until their endpoint and terms are checked. We do not pretend every regulator has a public RSS/API.
- Gemini structured-output analysis for country, regulator, sector, event type, approval/denial/safety action, impact score, sentiment, affected assets, companies/tickers, and a concise explanation. The `gemini-3.5-flash-lite` model is used as the fallback for transient primary-model outages, suitable for classification and extraction, and source records are stored as pending for later analysis instead of being dropped.
- Supabase Postgres schema with public read-only dashboard access and service-role-only writes.
- GitHub Actions: collector every four hours, macro indicators monthly, and manual workflow dispatch.
- ntfy push alerts for scores at or above 8/10, with duplicate alerts prevented in Postgres.
- Mobile-first dashboard with search, filters, sort, source links, and local bookmarks.
- World Bank indicator snapshots stored separately from news events so old macro observations are not misrepresented as breaking news.

## Architecture

```text
Official government APIs / RSS / Atom
                 |
                 v
          GitHub Actions
                 |
          collector.py
                 |
           Gemini API
                 |
                 v
         Supabase Postgres <------ Monthly World Bank collector
                 |
            read-only REST
                 |
                 v
       Render mobile dashboard
                 |
       ntfy high-impact alerts
```

## 1. Create the services

Create accounts/projects in:

1. [GitHub](https://github.com/new) — create an empty repository named `govsignal` (public or private).
2. [Supabase](https://supabase.com/dashboard) — create a project and copy its Project URL, anon/public key, and service-role key.
3. [Google AI Studio](https://aistudio.google.com/app/apikey) — create a Gemini API key. Availability and free quotas depend on your account, model, region, and current Google terms.
4. [ntfy](https://ntfy.sh/) — install the phone app and subscribe to a new, hard-to-guess topic.
5. [Render](https://dashboard.render.com/static/new) — connect the GitHub repository as a Static Site.

Do not paste service-role keys, Gemini keys, Telegram tokens, or ntfy topic names into chat, source files, or a public repository.

## 2. Create the database

In Supabase, open **SQL Editor**, paste the complete contents of [`supabase/schema.sql`](supabase/schema.sql), and run it. This creates the tables, indexes, source registry, and read-only policies.

The public Supabase project URL is set directly in the collector workflow. The collector needs the private service-role key and runs in GitHub Actions. Never expose the service-role key in browser code or public website environment variables.

## 3. Configure GitHub Actions secrets

In the GitHub repository, open **Settings → Secrets and variables → Actions → New repository secret** and add:

| Secret | Required | Purpose |
|---|---:|---|
| `SUPABASE_SERVICE_ROLE_KEY` | Yes | Collector database write access |
| `GEMINI_API_KEY` | Yes | Gemini AI analysis |
| `GEMINI_MODEL` | No | Defaults to `gemini-3.8-flash`; set to a model available to your AI Studio project |
| `NTFY_TOPIC` | No | Private, hard-to-guess ntfy topic used for phone push alerts |
| `TELEGRAM_BOT_TOKEN` | No | Optional Telegram fallback |
| `TELEGRAM_CHAT_ID` | No | Optional Telegram destination chat/channel ID |
| `OPENFDA_API_KEY` | No | Optional higher openFDA quota; no key is needed for low-volume use |

If neither ntfy nor Telegram is configured, collection and database storage still work; push alert delivery is skipped. See [NOTIFICATIONS.md](NOTIFICATIONS.md) to set up ntfy.

## 4. Configure Render

Create a Render Static Site from `akeemimatrix-art/Govnot`, branch `main`, using build command `npm run build` and publish directory `dist`. Add `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_ANON_KEY` in the Render service Environment settings. Never add the service-role key or Gemini key to the public website. Render automatically rebuilds after pushes to `main`.


## 5. Enable and test automation

1. In GitHub, open **Actions** and enable workflows if prompted.
2. Run **GovSignal Collector → Run workflow** manually once.
3. Check the run logs for source status, inserted records, AI analysis, and ntfy notification delivery.
4. Confirm new rows appear in Supabase `intelligence_items`.
5. Open the Render URL on your phone and add it to your home screen.

Changes to `config/sources.json` on `main` also trigger an immediate collector run. The collector processes up to five new publications per source per run by default, skipping completed duplicates before downloading full article text or calling Gemini. If both AI models are temporarily unavailable, a publication is stored with pending analysis and retried automatically on a later run. This keeps AI usage and run time bounded; any remaining recent items are picked up by later runs. The scheduled collector runs every four hours. GitHub scheduled jobs use UTC and may be delayed during high load; do not treat this as a guaranteed real-time alerting service. The World Bank macro snapshot workflow runs monthly.

## 6. Initial sources and the 22-agency registry

`config/sources.json` is the source of truth. It includes all 22 agencies. The default enabled adapters are limited to sources with documented machine-readable interfaces configured in this initial release:

- US Federal Register API, FDA agency documents.
- FDA openFDA Drugs@FDA submissions, 510(k) clearances, and PMA decisions.
- EMA RSS news and new human medicines.
- MHRA GOV.UK Atom feed.
- SEC EDGAR form-filtered sources for S-1, F-1, S-1/A and EFFECT filing milestones are retained for manual review; the collector's automated requests returned HTTP 403, so they are not counted as live feeds.
- Health Canada Drug Products RSS and health-product recalls/safety alerts.
- Australian TGA RSS endpoints were tested but returned access failures; those entries are disabled for automated collection pending a stable alternative.

The other 17 agencies remain listed with official websites and approval/database pages where identified, but are disabled until a robust feed/API adapter is verified. Some regulators publish PDF lists or searchable web applications rather than RSS/API feeds. Those should be integrated with agency-specific parsers and tested against the agency's publication terms; a generic RSS URL must not be guessed.

These bodies are not all identical legal equivalents of the US FDA. Some are national competent authorities, some have narrower product mandates, and the EMA operates EU-wide centralised procedures alongside national systems. GovSignal records the authority and jurisdiction for each publication rather than assuming all 22 agencies use the same approval process.

The source registry is intentionally extensible. To enable a source, add a supported `adapter` and documented URL in `config/sources.json`, test it with `python collector.py --source SOURCE_ID`, then set `enabled` to `true`.

## 7. Source validation and signal quality

- Only official agency/government domains are in the registry.
- Collection is limited to recent publications (`MAX_AGE_DAYS`, default 14) to avoid old notices being treated as breaking news.
- Official source URL and publication date are retained for every item.
- Approval, clearance, denial, warning, recall, withdrawal, and proposed-rule events are separate classifications.
- AI is instructed not to invent tickers. Tickers should be empty unless they are explicit or confidently identifiable from the evidence.
- A high impact score means potentially material research relevance, not an expected return or a buy/sell recommendation.

## Local run

Python 3.11+ is recommended.

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
cp .env.example .env      # then fill in values locally; do not commit .env
python collector.py --dry-run
```

The collector reads environment variables; GitHub Actions supplies them from repository secrets. For local use, export them in your shell or use your preferred private environment loader.

Build the dashboard locally:

```bash
npm run build
```

The static output is written to `dist/`.

## Project files

- `collector.py` — official news/regulatory data ingestion, AI classification, Postgres persistence, ntfy push alerts (with optional Telegram fallback).
- `macro_collector.py` — monthly World Bank country indicator snapshots.
- `config/sources.json` — 22 regulator registry and enabled adapters.
- `config/world_bank_indicators.json` — macro indicator definitions.
- `supabase/schema.sql` — database migration and RLS.
- `.github/workflows/collector.yml` — four-hour scheduled collector.
- `.github/workflows/world-bank-monthly.yml` — monthly macro snapshot.
- `public/` — responsive PWA dashboard.
- `scripts/build-web.mjs` — injects public Supabase config from Render build environment at build time.

## Current limitations

This is a deployable first release, not a claim that all 22 regulators already have live adapters. Before enabling additional agencies, verify the endpoint, publication-date semantics, pagination, language coverage, update frequency, anti-bot rules, and reuse terms. Some approvals are published after the legal decision date; the database keeps the publication date and source text distinct wherever available.


## Expanded approval and public-market coverage

GovSignal is being expanded beyond medicines and medical devices to monitor market-entry and public-company milestones in biotech and pharma, regulated software and AI, public offerings and IPOs, finance and fintech, telecom hardware, aerospace, energy and nuclear, chemicals and agriculture, and automotive/mobility. The AI classifier distinguishes filing/application milestones from final decisions (for example, an IPO registration statement filing is not the same as effectiveness).

The source registry includes additional official US sources for SEC public-offering filings, FCC equipment authorisations, FAA aircraft certification, EPA pesticide and TSCA chemical reviews, FERC energy licences and NRC nuclear licensing. These new records are **manual-review only** until a reliable incremental feed or API is validated. Do not represent them as automated live sources yet. The existing enabled automated feeds remain the sources that are actually polled.

Ordinary general-purpose software is not assumed to need a universal pre-market product approval. Software is tracked as a regulated catalyst where the source supports a regulated intended use or product category (for example, certain medical-device software functions), or as part of a company’s public-offering process.


## Stock and market-impact analysis

Each analysed publication is enriched with a structured stock_implications list. Where the source supports a company match, it records the issuer or indirect relationship, ticker, exchange, potential fundamental direction, causal mechanism, evidence basis and confidence. Tickers are cleared when the company is private, the match is unconfirmed, or the item only describes sector-level exposure.

Cards and ntfy/Telegram alerts show stocks in focus, how the event could affect business expectations, and evidence-linked market-move drivers. A positive/negative label describes potential fundamental exposure, not a forecast of the share-price reaction or a buy/sell instruction.

The database includes market_analysis_status so existing complete intelligence items can be re-analysed for stock implications. The collector will revisit complete records whose market analysis is still pending when they remain present in the enabled source feeds. Historical items no longer returned by those feeds may need a separate backfill process.


## Catalyst Forecasts, Polymarket and performance tracking

The forecast engine runs every four hours. It uses Polymarket's public Gamma/CLOB market data to look for **event-matched** prediction markets. It stores market probability, liquidity, volume, best bid/ask and observation time. A market that only mentions the same company but asks a different question is not used as a probability comparison.

AI catalyst probabilities are separate from share-price probabilities. The former estimates whether a still-unresolved, measurable event occurs within a stated horizon. The latter is calculated from historical price returns and, when configured, an options-implied lognormal model. Options-implied probabilities are risk-neutral approximations, not guaranteed real-world outcome frequencies. Every forecast preserves its reference price and timestamp and is evaluated at 1, 7, 30 and 90 days. Price forecasts are later scored with Brier scores and realised returns.

### Market-price data and licensing

The Alpaca adapter is optional. Add ALPACA_API_KEY and ALPACA_API_SECRET as GitHub Actions secrets to connect a supported account. Optional ALPACA_STOCK_FEED defaults to iex; ALPACA_OPTIONS_FEED defaults to indicative. Indicative option quotes are derived and may be delayed or modified; they are not OPRA consolidated executable quotes.

**Do not set MARKET_DATA_PUBLIC_DISPLAY_LICENSED=true until the provider has explicitly confirmed that the selected plan and exchange agreements permit display/redistribution to GovSignal website and app users.** Otherwise, the engine deliberately does not publish stock/options quotes or price-derived forecasts. Individual-use subscriptions do not automatically confer redistribution rights. The dashboard then shows an awaiting-price-feed status rather than fabricated prices.

Personal $1–$100 paper allocations are stored in the browser on that device; they do not move money or place orders. The default simulation amount is $50. Live order execution, user accounts, broker onboarding and regulatory approvals are separate future work.


## Company activity monitoring

A separate SEC company-activity collector follows public tickers that GovSignal has linked to regulatory catalysts. It reads the official SEC ticker/CIK directory and company submissions JSON, then classifies selected filings including 8-K, 10-Q, 10-K, Form 4 insider transactions, 13D/13G ownership disclosures, 13F-HR, registration statements, proxy and merger filings. It stores each official filing as an intelligence item and includes the company/ticker context for research.

To activate it, add a GitHub Actions secret named SEC_USER_AGENT with a descriptive app/company identification and a working contact email (for example, GovSignal Research contact@example.com). Do not put a fake email or use an unidentifiable generic user-agent. Until this is configured, the source registry remains manual-review and the collector exits without making SEC requests. The SEC collector runs every four hours, limits requests to 50 tracked issuers and 20 new filings per run, and uses a conservative request interval.

This is activity monitoring, not a full prediction of undisclosed management intentions. SEC filings provide evidence of actions and disclosures already made, not a way to know confidential future plans.


## Additional company activity feeds

The company-activity workflow also queries two public official sources for the tracked public-company sponsors/recipients:

- **ClinicalTrials.gov:** trial registrations and recent status updates, phases, sponsor, interventions, completion dates and posted results. Searches use the official Sponsor/Collaborator query area, and records are matched to the company name before being attributed to a ticker. ClinicalTrials.gov updates its data on weekdays, generally by around 9 a.m. Eastern, and provides a data timestamp.
- **USAspending.gov:** recent federal contract and assistance awards to tracked recipients. Records include recipient, award amount, agency, award type, description and dates. Recipient names are checked against the tracked company before matching. USAspending's public API does not require authorization.

These records help distinguish trial progress, new government business and funding changes from actual regulatory approvals. Trial registration does not mean the trial succeeded; an announced government award is not the same as cash revenue already received. The collector is rate-limited and caps tracked issuers and per-source items each run.
