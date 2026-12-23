-- GovSignal initial database schema.
-- Run once in the Supabase SQL Editor for a new project.

create extension if not exists pgcrypto;

create table if not exists public.source_registry (
  id text primary key,
  name text not null,
  country text not null,
  country_code text,
  agency text,
  acronym text,
  official_home_url text,
  approval_info_url text,
  source_url text,
  adapter text not null default 'manual_review',
  enabled boolean not null default false,
  description text,
  last_checked_at timestamptz,
  last_success_at timestamptz,
  last_error text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.intelligence_items (
  id uuid primary key default gen_random_uuid(),
  source_id text references public.source_registry(id) on delete set null,
  canonical_url text not null unique,
  external_id text,
  title text not null,
  summary text,
  body_text text,
  published_at timestamptz,
  first_seen_at timestamptz not null default now(),
  country text,
  country_code text,
  agency text,
  acronym text,
  sector text,
  product_type text,
  event_type text,
  decision_status text,
  sentiment text check (sentiment in ('Bullish', 'Bearish', 'Neutral')),
  impact_score smallint check (impact_score between 1 and 10),
  why_it_matters text,
  assets_affected jsonb not null default '[]'::jsonb,
  companies jsonb not null default '[]'::jsonb,
  tickers jsonb not null default '[]'::jsonb,
  market_impact_summary text,
  market_move_drivers jsonb not null default '[]'::jsonb,
  stock_implications jsonb not null default '[]'::jsonb,
  market_analysis_status text not null default 'pending',
  market_analysis_error text,
  market_analysis_updated_at timestamptz,
  ai_confidence numeric(4,3),
  is_investment_relevant boolean not null default false,
  analysis_status text not null default 'pending' check (analysis_status in ('pending', 'complete', 'failed')),
  analysis_error text,
  raw_metadata jsonb not null default '{}'::jsonb,
  content_hash text,
  telegram_alerted_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists intelligence_items_published_at_idx
  on public.intelligence_items (published_at desc nulls last);
create index if not exists intelligence_items_impact_idx
  on public.intelligence_items (impact_score desc nulls last, published_at desc nulls last);
create index if not exists intelligence_items_country_idx
  on public.intelligence_items (country_code, published_at desc nulls last);
create index if not exists intelligence_items_sector_idx
  on public.intelligence_items (sector, published_at desc nulls last);
create index if not exists intelligence_items_event_type_idx
  on public.intelligence_items (event_type, published_at desc nulls last);
create index if not exists intelligence_items_market_analysis_status_idx
  on public.intelligence_items (market_analysis_status, published_at desc nulls last);
create index if not exists intelligence_items_stock_implications_gin_idx
  on public.intelligence_items using gin (stock_implications);

create table if not exists public.macro_observations (
  id uuid primary key default gen_random_uuid(),
  country_code text not null,
  country_name text not null,
  indicator_code text not null,
  indicator_name text not null,
  category text,
  year integer not null,
  value numeric,
  unit text,
  source_url text,
  fetched_at timestamptz not null default now(),
  unique (country_code, indicator_code, year)
);

create index if not exists macro_observations_country_idx
  on public.macro_observations (country_code, year desc);
create index if not exists macro_observations_indicator_idx
  on public.macro_observations (indicator_code, year desc);

create table if not exists public.collector_runs (
  id uuid primary key default gen_random_uuid(),
  workflow text not null,
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  status text not null default 'running' check (status in ('running', 'success', 'partial', 'failed')),
  sources_checked integer not null default 0,
  items_seen integer not null default 0,
  items_inserted integer not null default 0,
  alerts_sent integer not null default 0,
  errors jsonb not null default '[]'::jsonb,
  metadata jsonb not null default '{}'::jsonb
);

-- Prevent public clients from changing the research feed. The collector uses
-- the Supabase service-role key, which bypasses RLS; it must never be public.
alter table public.source_registry enable row level security;
alter table public.intelligence_items enable row level security;
alter table public.macro_observations enable row level security;
alter table public.collector_runs enable row level security;

drop policy if exists "Public read source registry" on public.source_registry;
create policy "Public read source registry"
  on public.source_registry for select to anon, authenticated using (true);

drop policy if exists "Public read intelligence items" on public.intelligence_items;
create policy "Public read intelligence items"
  on public.intelligence_items for select to anon, authenticated using (true);

drop policy if exists "Public read macro observations" on public.macro_observations;
create policy "Public read macro observations"
  on public.macro_observations for select to anon, authenticated using (true);

-- Operational logs are intentionally not readable by the public dashboard.
-- Supabase service role retains full access.

grant select on public.source_registry to anon, authenticated;
grant select on public.intelligence_items to anon, authenticated;
grant select on public.macro_observations to anon, authenticated;

-- Helpful metadata: let PostgREST expose a generous but bounded page size.
comment on table public.intelligence_items is
  'Official government and regulator publications enriched with AI research signals. Scores are not investment advice.';
comment on table public.macro_observations is
  'World Bank country-level indicator snapshots. These are statistical observations, not breaking news.';


-- Catalyst Forecast & Performance Ledger (keep aligned with latest migration).
-- GovSignal Catalyst Forecast & Performance Ledger
-- 2026-12-23

alter table public.intelligence_items
  add column if not exists catalyst_forecast_status text not null default 'pending'
    check (catalyst_forecast_status in ('pending','forecastable','resolved','unforecastable')),
  add column if not exists catalyst_forecast_question text,
  add column if not exists catalyst_probability_pct numeric(5,2),
  add column if not exists catalyst_probability_horizon_days integer,
  add column if not exists catalyst_probability_confidence_pct numeric(5,2),
  add column if not exists catalyst_probability_rationale text,
  add column if not exists catalyst_probability_drivers jsonb not null default '[]'::jsonb,
  add column if not exists catalyst_forecast_updated_at timestamptz;

create table if not exists public.market_price_snapshots (
  id uuid primary key default gen_random_uuid(),
  symbol text not null,
  exchange text,
  currency text not null default 'USD',
  price numeric(20,8) not null,
  bid numeric(20,8),
  ask numeric(20,8),
  volume numeric(24,4),
  provider text not null,
  feed text not null,
  quote_timestamp timestamptz not null,
  observed_at timestamptz not null default now(),
  data_delay_seconds integer,
  data_rights_scope text not null default 'internal_only'
    check (data_rights_scope in ('internal_only','licensed_public_display','public_domain_or_open')),
  raw_payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  unique(symbol, provider, feed, quote_timestamp)
);
create index if not exists market_price_snapshots_symbol_time_idx
  on public.market_price_snapshots(symbol, quote_timestamp desc);

create table if not exists public.prediction_market_observations (
  id uuid primary key default gen_random_uuid(),
  provider text not null default 'polymarket',
  external_market_id text not null,
  external_event_id text,
  question text not null,
  slug text,
  market_url text,
  description text,
  outcomes jsonb not null default '[]'::jsonb,
  outcome_prices jsonb not null default '[]'::jsonb,
  yes_probability_pct numeric(5,2),
  best_yes_bid numeric(8,6),
  best_yes_ask numeric(8,6),
  spread_pct numeric(8,4),
  liquidity_usd numeric(20,4),
  volume_usd numeric(20,4),
  open_interest_usd numeric(20,4),
  end_date timestamptz,
  resolution_source text,
  matched_tickers text[] not null default '{}',
  matched_companies text[] not null default '{}',
  matched_item_ids uuid[] not null default '{}',
  observed_at timestamptz not null default now(),
  raw_payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);
create index if not exists prediction_market_observations_market_time_idx
  on public.prediction_market_observations(provider, external_market_id, observed_at desc);
create index if not exists prediction_market_observations_tickers_gin_idx
  on public.prediction_market_observations using gin(matched_tickers);

create table if not exists public.catalyst_forecasts (
  id uuid primary key default gen_random_uuid(),
  intelligence_item_id uuid not null references public.intelligence_items(id) on delete cascade,
  company text not null,
  ticker text not null,
  exchange text,
  relationship text,
  catalyst_direction text,
  catalyst_question text,
  catalyst_probability_pct numeric(5,2),
  catalyst_probability_horizon_days integer,
  catalyst_probability_confidence_pct numeric(5,2),
  catalyst_probability_rationale text,
  catalyst_probability_drivers jsonb not null default '[]'::jsonb,
  polymarket_market_id text,
  polymarket_question text,
  polymarket_probability_pct numeric(5,2),
  polymarket_liquidity_usd numeric(20,4),
  polymarket_volume_usd numeric(20,4),
  market_probability_gap_pct numeric(6,2),
  baseline_price numeric(20,8),
  baseline_price_at timestamptz,
  price_provider text,
  price_feed text,
  currency text not null default 'USD',
  realized_volatility_20d_pct numeric(9,4),
  realized_volatility_60d_pct numeric(9,4),
  options_implied_volatility_pct numeric(9,4),
  options_expected_move_pct numeric(9,4),
  options_expiration timestamptz,
  options_feed text,
  historical_return_probabilities jsonb not null default '{}'::jsonb,
  forecast_return_probabilities jsonb not null default '{}'::jsonb,
  forecast_status text not null default 'awaiting_price_data'
    check (forecast_status in ('ready','awaiting_price_data','event_only','evaluated','stale','failed')),
  model_version text,
  forecast_as_of timestamptz not null default now(),
  next_evaluation_at timestamptz,
  last_evaluated_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique(intelligence_item_id, ticker)
);
create index if not exists catalyst_forecasts_ticker_time_idx
  on public.catalyst_forecasts(ticker, forecast_as_of desc);
create index if not exists catalyst_forecasts_status_idx
  on public.catalyst_forecasts(forecast_status, forecast_as_of desc);

create table if not exists public.forecast_price_checks (
  id uuid primary key default gen_random_uuid(),
  forecast_id uuid not null references public.catalyst_forecasts(id) on delete cascade,
  horizon_code text not null check (horizon_code in ('1d','7d','30d','90d')),
  scheduled_for timestamptz not null,
  baseline_price numeric(20,8) not null,
  observed_price numeric(20,8),
  price_provider text,
  price_feed text,
  observed_at timestamptz,
  actual_return_pct numeric(12,6),
  hit_up_1pct boolean,
  hit_up_2pct boolean,
  hit_up_4pct boolean,
  hit_down_1pct boolean,
  hit_down_2pct boolean,
  hit_down_4pct boolean,
  brier_up_1pct numeric(12,8),
  brier_up_2pct numeric(12,8),
  brier_up_4pct numeric(12,8),
  check_status text not null default 'pending'
    check (check_status in ('pending','complete','missing_price','invalidated')),
  created_at timestamptz not null default now(),
  unique(forecast_id, horizon_code)
);
create index if not exists forecast_price_checks_due_idx
  on public.forecast_price_checks(check_status, scheduled_for);

alter table public.market_price_snapshots enable row level security;
alter table public.prediction_market_observations enable row level security;
alter table public.catalyst_forecasts enable row level security;
alter table public.forecast_price_checks enable row level security;

drop policy if exists "Public read licensed market price snapshots" on public.market_price_snapshots;
create policy "Public read licensed market price snapshots"
  on public.market_price_snapshots for select to anon, authenticated
  using (data_rights_scope in ('licensed_public_display','public_domain_or_open'));

drop policy if exists "Public read prediction market observations" on public.prediction_market_observations;
create policy "Public read prediction market observations"
  on public.prediction_market_observations for select to anon, authenticated using (true);

drop policy if exists "Public read catalyst forecasts" on public.catalyst_forecasts;
create policy "Public read catalyst forecasts"
  on public.catalyst_forecasts for select to anon, authenticated using (true);

drop policy if exists "Public read forecast price checks" on public.forecast_price_checks;
create policy "Public read forecast price checks"
  on public.forecast_price_checks for select to anon, authenticated using (true);

grant select on public.market_price_snapshots to anon, authenticated;
grant select on public.prediction_market_observations to anon, authenticated;
grant select on public.catalyst_forecasts to anon, authenticated;
grant select on public.forecast_price_checks to anon, authenticated;


-- Options snapshots and extra forecast metadata.
alter table public.catalyst_forecasts
  add column if not exists options_context jsonb not null default '{}'::jsonb,
  add column if not exists historical_sample_count jsonb not null default '{}'::jsonb,
  add column if not exists market_data_quality text not null default 'unavailable';

create table if not exists public.option_price_snapshots (
  id uuid primary key default gen_random_uuid(),
  underlying_symbol text not null,
  contract_symbol text not null,
  option_type text not null check (option_type in ('call','put')),
  expiration date not null,
  strike numeric(20,8) not null,
  bid numeric(20,8),
  ask numeric(20,8),
  midpoint numeric(20,8),
  last_price numeric(20,8),
  implied_volatility_pct numeric(9,4),
  delta numeric(12,8),
  gamma numeric(12,8),
  theta numeric(12,8),
  vega numeric(12,8),
  open_interest bigint,
  volume bigint,
  underlying_price numeric(20,8),
  provider text not null,
  feed text not null,
  quote_timestamp timestamptz not null,
  observed_at timestamptz not null default now(),
  data_rights_scope text not null default 'internal_only'
    check (data_rights_scope in ('internal_only','licensed_public_display','public_domain_or_open')),
  raw_payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  unique(contract_symbol,provider,feed,quote_timestamp)
);
create index if not exists option_price_snapshots_underlying_time_idx
  on public.option_price_snapshots(underlying_symbol, quote_timestamp desc);
create index if not exists option_price_snapshots_contract_time_idx
  on public.option_price_snapshots(contract_symbol, quote_timestamp desc);

alter table public.option_price_snapshots enable row level security;
drop policy if exists "Public read licensed option snapshots" on public.option_price_snapshots;
create policy "Public read licensed option snapshots"
  on public.option_price_snapshots for select to anon, authenticated
  using (data_rights_scope in ('licensed_public_display','public_domain_or_open'));
grant select on public.option_price_snapshots to anon, authenticated;
select 'options schema ready' as status;
-- Extra Polymarket provenance fields on catalyst forecasts.
alter table public.catalyst_forecasts
 add column if not exists polymarket_market_url text,
 add column if not exists polymarket_match_confidence_pct numeric(5,2),
 add column if not exists polymarket_spread_pct numeric(8,4),
 add column if not exists polymarket_end_date timestamptz,
 add column if not exists polymarket_resolution_source text;


create table if not exists public.forecast_option_checks (
  id uuid primary key default gen_random_uuid(),
  forecast_id uuid not null references public.catalyst_forecasts(id) on delete cascade,
  contract_symbol text not null,
  option_type text not null check(option_type in ('call','put')),
  expiration date not null,
  horizon_code text not null check(horizon_code in ('1d','7d','30d','90d')),
  scheduled_for timestamptz not null,
  baseline_bid numeric(20,8),
  baseline_ask numeric(20,8),
  baseline_midpoint numeric(20,8) not null,
  observed_bid numeric(20,8),
  observed_ask numeric(20,8),
  observed_midpoint numeric(20,8),
  observed_at timestamptz,
  actual_return_pct numeric(12,6),
  check_status text not null default 'pending'
    check(check_status in ('pending','complete','missing_price','invalidated','expired')),
  created_at timestamptz not null default now(),
  unique(forecast_id,contract_symbol,horizon_code)
);
create index if not exists forecast_option_checks_due_idx
 on public.forecast_option_checks(check_status,scheduled_for);
alter table public.forecast_option_checks enable row level security;
drop policy if exists "Public read forecast option checks" on public.forecast_option_checks;
create policy "Public read forecast option checks"
 on public.forecast_option_checks for select to anon, authenticated using (true);
grant select on public.forecast_option_checks to anon, authenticated;
select 'option performance checks ready' as status;

-- Forecast-card source metadata.
alter table public.catalyst_forecasts
 add column if not exists intelligence_item_title text,
 add column if not exists canonical_url text,
 add column if not exists sector text,
 add column if not exists event_type text,
 add column if not exists decision_status text,
 add column if not exists impact_score smallint;

-- Event-forecast analysis state for forecast cards.
alter table public.catalyst_forecasts
 add column if not exists catalyst_event_status text not null default 'pending'
 check (catalyst_event_status in ('pending','forecastable','resolved','unforecastable'));

update public.catalyst_forecasts f
set catalyst_event_status = coalesce(i.catalyst_forecast_status,'pending'),
    catalyst_question = coalesce(i.catalyst_forecast_question,f.catalyst_question),
    catalyst_probability_pct = case when i.catalyst_forecast_status='forecastable' then i.catalyst_probability_pct else null end,
    catalyst_probability_horizon_days = case when i.catalyst_forecast_status='forecastable' then i.catalyst_probability_horizon_days else null end,
    catalyst_probability_confidence_pct = case when i.catalyst_forecast_status='forecastable' then i.catalyst_probability_confidence_pct else null end,
    catalyst_probability_rationale = coalesce(i.catalyst_probability_rationale,f.catalyst_probability_rationale),
    catalyst_probability_drivers = coalesce(i.catalyst_probability_drivers,f.catalyst_probability_drivers)
from public.intelligence_items i
where f.intelligence_item_id=i.id;


-- Downside Brier scores for forecast evaluation.
alter table public.forecast_price_checks
 add column if not exists brier_down_1pct numeric(12,8),
 add column if not exists brier_down_2pct numeric(12,8),
 add column if not exists brier_down_4pct numeric(12,8);
