# GovSignal

**Global Government & Regulatory Intelligence for Investors**

GovSignal monitors official government announcements and regulatory decisions, enriches new items with AI analysis, stores them in Supabase Postgres, and sends high-priority Telegram alerts. A responsive, installable web dashboard is deployed on Vercel.

> **Important:** GovSignal is an information and research tool, not investment advice. An approval, rejection, recall, or policy announcement does not guarantee a share-price move. Scores are heuristic AI assessments and must be checked against the original official source.

## What is included

- Official-source registry for the 22 medicine/device regulators in the supplied list.
- Working collectors for the US Federal Register FDA notices, FDA openFDA Drugs@FDA/510(k)/PMA datasets, EMA RSS feeds, and the UK MHRA GOV.UK Atom feed.
- A conservative source policy: agencies without a confirmed machine-readable feed/API are registered but disabled until their endpoint and terms are checked.
- Gemini structured-output analysis for country, regulator, sector, event type, approval/denial/safety action, impact score, sentiment, affected assets, companies/tickers, and a concise explanation.
- Supabase Postgres schema with public read-only dashboard access and service-role-only writes.
- GitHub Actions: collector every four hours, macro indicators monthly, and CI.
- Telegram alerts for scores at or above 8/10, with duplicate alerts prevented in Postgres.
- Mobile-first dashboard with search, filters, sort, source links, and local bookmarks.
- World Bank indicator snapshots stored separately from news events.

## Architecture

Official government APIs/RSS/Atom → GitHub Actions → Python collector → Gemini analysis → Supabase Postgres → read-only dashboard on Vercel; optional high-impact Telegram alerts.

## Setup

See .env.example and the workflows under .github/workflows/. Configure secrets in **Settings → Secrets and variables → Actions**. Required secrets are SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, and GEMINI_API_KEY. Optional Telegram secrets are TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID; optional OPENFDA_API_KEY may increase API quota. Never commit credentials.

For Vercel, import this repository and set NEXT_PUBLIC_SUPABASE_URL and NEXT_PUBLIC_SUPABASE_ANON_KEY as environment variables. The build writes public dashboard configuration to dist/config.js.

## Notifications

Telegram is optional. For push notifications without creating a bot, configure the `NTFY_TOPIC` GitHub Actions secret. See `NOTIFICATIONS.md` for phone setup. The topic name is an unguessable channel address: anyone who knows it can subscribe, so alerts contain only public-source headlines and links. Do not post the topic in the public repository.

## Supabase

The app uses source_registry, intelligence_items, macro_observations, and collector_runs. Run supabase/schema.sql only when creating a fresh database. The GovSignal Supabase project has already been provisioned separately and its source registry seeded. Do not run the schema against unrelated projects.

## Source coverage

config/sources.json contains 22 agencies (26 configured source records). Only verified machine-readable adapters are enabled initially. Other regulators are registered for future integration but remain disabled until their official feeds/APIs and data-use terms are confirmed. Do not assume all 22 sources are live.

## Local development

Python 3.11+ and Node.js 20+ are recommended.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Fill in credentials privately, then:
python collector.py --dry-run
npm install
npm run build
```

Do not commit .env, API keys, service-role keys, or Telegram bot tokens.

## Quality and safety notes

- Every alert links back to an official source.
- AI scores are heuristic research signals, not expected returns or buy/sell recommendations.
- Publication date and legal decision date may differ.
- Collection is scheduled rather than guaranteed real-time; public dataset refresh cycles may introduce delays.
- Verify new sources, pagination, language coverage, anti-bot rules, and reuse terms before enabling an adapter.
