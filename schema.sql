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
