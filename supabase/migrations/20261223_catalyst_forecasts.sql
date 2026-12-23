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
