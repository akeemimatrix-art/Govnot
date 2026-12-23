(() => {
  'use strict';

  const config = window.GOVSIGNAL_CONFIG || {};
  const $ = id => document.getElementById(id);
  const state = {
    forecasts: [],
    checks: [],
    optionChecks: [],
    polyMarkets: [],
    prices: new Map(),
    optionPrices: new Map(),
    paper: readPaper(),
    loaded: false
  };
  const safe = value => String(value ?? '').replace(/[&<>"']/g, c => ({
    '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
  }[c]));
  const arr = value => Array.isArray(value) ? value : [];
  const pretty = value => String(value || '').replaceAll('_',' ').replace(/\b\w/g, c => c.toUpperCase());
  const num = value => {
    const n = Number(value);
    return Number.isFinite(n) ? n : null;
  };
  const money = (value, digits = 2) => value === null || value === undefined || !Number.isFinite(Number(value))
    ? '—'
    : '$' + Number(value).toLocaleString(undefined,{minimumFractionDigits:digits,maximumFractionDigits:digits});
  const pct = value => value === null || value === undefined || !Number.isFinite(Number(value))
    ? '—'
    : Number(value).toFixed(1) + '%';
  const when = value => value ? new Intl.DateTimeFormat(undefined,{dateStyle:'medium',timeStyle:'short'}).format(new Date(value)) : 'Time unavailable';
  const relative = value => {
    if(!value) return 'Timestamp unavailable';
    const mins = Math.max(0,Math.round((Date.now()-new Date(value).getTime())/60000));
    if(mins < 60) return mins + 'm ago';
    if(mins < 1440) return Math.floor(mins/60) + 'h ago';
    return Math.floor(mins/1440) + 'd ago';
  };
  function readPaper() {
    try { return JSON.parse(localStorage.getItem('govsignal:paper_positions') || '[]'); }
    catch (_) { return []; }
  }
  function savePaper() {
    localStorage.setItem('govsignal:paper_positions',JSON.stringify(state.paper));
  }
  async function getRows(path) {
    const root = (config.supabaseUrl || '').replace(/\/$/,'');
    if(!root || !config.supabaseAnonKey) throw new Error('Public database connection is not configured.');
    const response = await fetch(root + path,{
      headers:{apikey:config.supabaseAnonKey},
      cache:'no-store'
    });
    if(!response.ok) throw new Error('Database returned HTTP ' + response.status);
    return response.json();
  }
  async function loadForecasts() {
    if(state.loaded) {
      render();
      return;
    }
    $('forecastLoading').classList.remove('hidden');
    $('forecastNotice').classList.add('hidden');
    try {
      const [forecasts,checks,optionChecks,polyMarkets,prices,options] = await Promise.all([
        getRows('/rest/v1/catalyst_forecasts?select=*&order=forecast_as_of.desc&limit=1000'),
        getRows('/rest/v1/forecast_price_checks?select=*&limit=5000'),
        getRows('/rest/v1/forecast_option_checks?select=*&limit=5000'),
        getRows('/rest/v1/prediction_market_observations?select=external_market_id,question,market_url,yes_probability_pct,liquidity_usd,volume_usd,matched_tickers,observed_at,end_date,matched_item_ids&order=observed_at.desc&limit=5000'),
        getRows('/rest/v1/market_price_snapshots?select=symbol,price,quote_timestamp,feed,provider,currency&order=quote_timestamp.desc&limit=5000'),
        getRows('/rest/v1/option_price_snapshots?select=underlying_symbol,contract_symbol,midpoint,bid,ask,implied_volatility_pct,delta,gamma,theta,vega,expiration,strike,option_type,feed,quote_timestamp&order=quote_timestamp.desc&limit=5000')
      ]);
      state.forecasts = forecasts;
      state.checks = checks;
      state.optionChecks = optionChecks;
      const seenMarkets = new Set();
      state.polyMarkets = [];
      for(const market of polyMarkets) {
        if(seenMarkets.has(market.external_market_id)) continue;
        seenMarkets.add(market.external_market_id);
        state.polyMarkets.push(market);
      }
      state.prices = new Map();
      for(const p of prices) if(!state.prices.has(p.symbol)) state.prices.set(p.symbol,p);
      state.optionPrices = new Map();
      for(const p of options) if(!state.optionPrices.has(p.contract_symbol)) state.optionPrices.set(p.contract_symbol,p);
      state.loaded = true;
      $('forecastUpdated').textContent = 'Updated ' + new Date().toLocaleTimeString();
    } catch(error) {
      $('forecastNotice').textContent = error.message;
      $('forecastNotice').classList.remove('hidden');
    } finally {
      $('forecastLoading').classList.add('hidden');
      render();
    }
  }
  function selectedForecasts() {
    const q = ($('forecastSearch').value || '').trim().toLowerCase();
    const status = $('forecastStatusFilter').value;
    const sort = $('forecastSort').value;
    const list = state.forecasts.filter(f => {
      const hay = [f.company,f.ticker,f.exchange,f.catalyst_question,f.polymarket_question].join(' ').toLowerCase();
      return (!q || hay.includes(q)) && (!status || f.forecast_status === status);
    });
    list.sort((a,b) => {
      if(sort === 'probability') return num(b.catalyst_probability_pct) - num(a.catalyst_probability_pct);
      if(sort === 'impact') return Number(b.catalyst_probability_confidence_pct || 0) - Number(a.catalyst_probability_confidence_pct || 0);
      return new Date(b.forecast_as_of || 0) - new Date(a.forecast_as_of || 0);
    });
    return list;
  }
  function calcStats() {
    const complete = state.checks.filter(x => x.check_status === 'complete');
    const briers = complete.map(x => num(x.brier_up_1pct)).filter(x => x !== null);
    const hit = complete.filter(x => x.hit_up_1pct === true).length;
    $('forecastTotal').textContent = state.forecasts.length.toLocaleString();
    $('forecastChecks').textContent = complete.length.toLocaleString();
    $('forecastHitRate').textContent = complete.length ? pct(hit/complete.length*100) : '—';
    $('forecastBrier').textContent = briers.length ? (briers.reduce((a,b)=>a+b,0)/briers.length).toFixed(3) : '—';
    $('forecastBrier').title = 'Lower is better. Brier score is available after the relevant price checkpoint has completed.';
  }
  function checkFor(forecastId) {
    return state.checks.filter(x => x.forecast_id === forecastId).sort((a,b) =>
      ['1d','7d','30d','90d'].indexOf(a.horizon_code)-['1d','7d','30d','90d'].indexOf(b.horizon_code)
    );
  }
  function forecastTable(f) {
    const values = f.forecast_return_probabilities || {};
    const rows = ['1d','7d','30d','90d'].filter(h => values[h]);
    if(!rows.length) return '<div class="market-pending">Stock-return probabilities are waiting for an approved public price feed and sufficient history.</div>';
    const sampleCounts = f.historical_sample_count || {};
    const cells = rows.map(h => {
      const x = values[h] || {};
      const down = x.down_4pct;
      return '<tr><td>' + h + '</td>'
        + '<td>' + pct(x.up_1pct) + '</td><td>' + pct(x.up_2pct) + '</td>'
        + '<td>' + pct(x.up_4pct) + '</td><td class="negative">' + pct(down) + '</td>'
        + '<td>' + safe(sampleCounts[h] ?? '—') + '</td></tr>';
    }).join('');
    const method = values.method === 'options_implied_lognormal'
      ? 'Options-implied lognormal approximation (risk-neutral, not a real-world probability).'
      : 'Recent historical drift and volatility model. This is a baseline estimate, not a calibrated catalyst forecast.';
    return '<div class="return-table-wrap"><table class="return-table"><thead><tr><th>Horizon</th><th>P(+1%)</th><th>P(+2%)</th><th>P(+4%)</th><th>P(−4%)</th><th>Sample n</th></tr></thead><tbody>' + cells + '</tbody></table></div>'
      + '<p class="probability-method">' + safe(method) + '</p>';
  }
  function priceChecks(f) {
    const checks = checkFor(f.id);
    if(!checks.length) return '';
    const rows = checks.map(c => {
      const stateText = c.check_status === 'complete'
        ? (c.actual_return_pct >= 0 ? '+' : '') + Number(c.actual_return_pct).toFixed(2) + '% actual'
        : c.check_status === 'pending' ? 'Due ' + when(c.scheduled_for) : pretty(c.check_status);
      const cls = c.check_status === 'complete' && Number(c.actual_return_pct) < 0 ? 'negative' : '';
      return '<span class="consensus-chip">' + safe(c.horizon_code) + ': <b class="' + cls + '">' + safe(stateText) + '</b></span>';
    }).join('');
    return '<div class="consensus-row"><span class="forecast-meta">Price checks</span>' + rows + '</div>';
  }
  function optionsHtml(f) {
    const contracts = arr((f.options_context || {}).contracts);
    if(!contracts.length) return '';
    const cards = contracts.map(c => {
      const current = state.optionPrices.get(c.contract_symbol);
      const liveMid = current ? num(current.midpoint) : null;
      const mid = liveMid ?? num(c.midpoint);
      const iv = current ? num(current.implied_volatility_pct) : num(c.implied_volatility_pct);
      const feed = current?.feed || c.feed || f.options_feed || 'unknown';
      const contractChecks = state.optionChecks.filter(x => x.forecast_id === f.id && x.contract_symbol === c.contract_symbol);
      const checkText = contractChecks.map(x => x.horizon_code + ': ' + (x.check_status === 'complete' && x.actual_return_pct !== null ? (x.actual_return_pct >= 0 ? '+' : '') + Number(x.actual_return_pct).toFixed(1) + '%' : x.check_status === 'pending' ? 'pending' : pretty(x.check_status))).join(' · ');
      return '<div class="option-chip"><strong>' + safe(c.option_type.toUpperCase()) + ' · ' + safe(c.contract_symbol) + '</strong>'
        + '<span>Strike ' + money(c.strike) + ' · Expiry ' + safe(c.expiration) + '</span>'
        + '<span>Bid / ask: ' + money(current?.bid ?? c.bid) + ' / ' + money(current?.ask ?? c.ask) + '</span>'
        + '<span>Mid: ' + money(mid) + ' · IV: ' + pct(iv) + ' · Delta: ' + pct(c.delta === null ? null : Number(c.delta)*100) + '</span>'
        + '<span>OI ' + safe(c.open_interest ?? '—') + ' · Vol ' + safe(c.volume ?? '—') + ' · ' + safe(feed) + '</span>'
        + (checkText ? '<span>Premium checkpoints: ' + safe(checkText) + '</span>' : '')
        + '<button class="track-button option-track-button" data-track-option="' + safe(f.id) + '" data-contract="' + safe(c.contract_symbol) + '" data-option-type="' + safe(c.option_type) + '" data-expiration="' + safe(c.expiration) + '" data-midpoint="' + safe(mid ?? '') + '">Track one whole contract</button></div>';
    }).join('');
    return '<div class="options-context"><div class="options-context-title">OPTIONS MARKET · NEAR-ATM CONTRACTS</div><div class="option-chips">' + cards + '</div>'
      + (f.options_expected_move_pct !== null ? '<p class="probability-method">Approximate one-standard-deviation move to ' + safe(f.options_expiration || 'selected expiry') + ': ±' + pct(f.options_expected_move_pct) + '. This is not a price target.</p>' : '')
      + '<p class="probability-method">One listed options contract typically represents 100 shares. Paper tracking uses whole contracts and the actual option premium; the saved quote is not a broker order.</p></div>';
  }
  function eventHtml(f) {
    if(f.catalyst_probability_pct === null || f.catalyst_probability_pct === undefined || !f.catalyst_question) {
      return '<div class="forecast-event"><div><small>EVENT PROBABILITY</small><p>No unresolved, measurable event was identified for a percentage forecast. The stock-impact assessment remains available in the Feed.</p></div><div class="probability-number">—</div></div>';
    }
    return '<div class="forecast-event"><div><small>AI CATALYST PROBABILITY · ' + safe(f.catalyst_probability_horizon_days || '—') + ' DAY HORIZON</small><p>' + safe(f.catalyst_question) + '</p><div class="forecast-meta">Confidence ' + pct(f.catalyst_probability_confidence_pct) + ' · ' + safe(forecastText(f.catalyst_probability_rationale)) + '</div></div><div><div class="probability-number">' + pct(f.catalyst_probability_pct) + '</div><div class="forecast-prob-confidence">MODEL ESTIMATE</div></div></div>';
  }
  function forecastText(value) {
    const s = String(value || '');
    return s.length > 260 ? s.slice(0,257) + '…' : s;
  }
  function companyMarketContext(f) {
    const markets = state.polyMarkets.filter(m => {
      const tickerMatch = arr(m.matched_tickers).includes(f.ticker);
      const notExpired = !m.end_date || new Date(m.end_date).getTime() > Date.now();
      return tickerMatch && notExpired && m.external_market_id !== f.polymarket_market_id;
    }).sort((a,b) => Number(b.liquidity_usd || 0) - Number(a.liquidity_usd || 0)
      || Number(b.volume_usd || 0) - Number(a.volume_usd || 0)).slice(0,3);
    if(!markets.length) return '';
    const cards = markets.map(m => {
      const liquidity = num(m.liquidity_usd);
      const volume = num(m.volume_usd);
      const thin = liquidity !== null && liquidity < 100;
      return '<div class="poly-context-row"><div class="poly-context-top"><strong>' + safe(m.question) + '</strong>'
        + '<span class="poly-context-prob">' + pct(m.yes_probability_pct) + '</span></div>'
        + '<div class="forecast-meta">Market probability · Liquidity ' + money(liquidity,0) + ' · Volume ' + money(volume,0)
        + (thin ? ' · Thin market' : '') + ' · Observed ' + safe(relative(m.observed_at)) + '</div>'
        + (m.market_url ? '<a class="consensus-link" href="' + safe(m.market_url) + '" target="_blank" rel="noopener">Open Polymarket question ↗</a>' : '')
        + '</div>';
    }).join('');
    return '<div class="poly-context"><div class="options-context-title">OTHER POLYMARKET QUESTIONS ABOUT ' + safe(f.ticker) + '</div>'
      + cards
      + '<p class="probability-method">These are separate event contracts that mention the company. Their percentages do not represent this regulatory catalyst or the probability that the stock rises.</p></div>';
  }

  function consensusHtml(f) {
    if(f.polymarket_probability_pct === null || f.polymarket_probability_pct === undefined) {
      return '<div class="consensus-row"><span class="forecast-meta">Prediction-market comparison</span><span class="consensus-chip">No sufficiently similar, active Polymarket event matched</span></div>';
    }
    const gap = num(f.market_probability_gap_pct);
    const gapText = gap === null ? 'No comparable event probability' : (gap > 0 ? 'Model +' : 'Model ') + Math.abs(gap).toFixed(1) + ' percentage points vs market';
    return '<div class="consensus-row"><span class="consensus-chip">Polymarket ' + pct(f.polymarket_probability_pct) + '</span>'
      + '<span class="consensus-gap">' + safe(gapText) + '</span>'
      + (f.polymarket_market_url ? '<a class="consensus-link" href="' + safe(f.polymarket_market_url) + '" target="_blank" rel="noopener">Open market ↗</a>' : '')
      + '<span class="forecast-meta">Liquidity ' + money(f.polymarket_liquidity_usd,0) + ' · Volume ' + money(f.polymarket_volume_usd,0) + ' · Spread ' + pct(f.polymarket_spread_pct) + '</span></div>'
      + '<p class="probability-method">Market price is crowd consensus for this specific contract, not an objective probability. Match confidence ' + pct(f.polymarket_match_confidence_pct) + '.</p>';
  }
  function paperScenario(amount, move) {
    const change = amount * move / 100;
    return (change >= 0 ? '+' : '−') + money(Math.abs(change));
  }
  function forecastCard(f) {
    const status = f.forecast_status || 'awaiting_price_data';
    const stateLabel = status === 'ready' ? 'Price model ready' : status === 'event_only' ? 'Event estimate only' : status === 'evaluated' ? 'Evaluated' : 'Awaiting price data';
    const snapshot = state.prices.get(f.ticker);
    const currentPrice = num(snapshot?.price);
    const baseline = num(f.baseline_price);
    const displayPrice = currentPrice ?? baseline;
    const quoteTime = snapshot?.quote_timestamp || f.baseline_price_at;
    const allocation = 50;
    const shares = baseline ? allocation / baseline : null;
    const dataFeed = snapshot?.feed || f.price_feed;
    const event = eventHtml(f);
    const consensus = consensusHtml(f);
    const trackDisabled = !baseline || status === 'awaiting_price_data';
    const checks = priceChecks(f);
    return '<article class="forecast-card" data-forecast-card="' + safe(f.id) + '">'
      + '<div class="forecast-card-head"><div class="forecast-company"><strong>' + safe(f.company) + '</strong>'
      + '<div class="forecast-symbol">$' + safe(f.ticker) + (f.exchange ? ' · ' + safe(f.exchange) : '') + '</div>'
      + '<div class="forecast-meta">' + safe(f.relationship || 'Listed company') + ' · ' + safe(f.sector || 'Sector unclassified') + ' · ' + safe(when(f.forecast_as_of)) + '</div>'
      + '<p class="forecast-meta">' + safe(f.intelligence_item_title || 'Regulatory/company activity catalyst') + '</p></div>'
      + '<span class="forecast-state ' + safe(status) + '">' + safe(stateLabel) + (f.impact_score ? ' · Impact ' + safe(f.impact_score) + '/10' : '') + '</span></div>'
      + event + consensus + companyMarketContext(f)
      + '<div class="quote-row"><span class="quote-price">' + money(displayPrice) + '</span><span>Reference price</span><span class="quote-source">' + safe(dataFeed || 'No price feed') + '</span><span class="forecast-meta">' + safe(quoteTime ? when(quoteTime) : 'No quote timestamp') + '</span>'
      + (currentPrice !== null && baseline !== null ? '<span class="quote-source">Since forecast ' + (currentPrice>=baseline?'+':'') + pct((currentPrice/baseline-1)*100) + '</span>' : '') + '</div>'
      + forecastTable(f)
      + optionsHtml(f)
      + checks
      + '<div class="paper-simulator"><div class="paper-simulator-head"><strong>HYPOTHETICAL SHARE ALLOCATION</strong><span class="paper-amount" data-paper-label>' + money(allocation,0) + '</span></div>'
      + '<input class="paper-slider" type="range" min="1" max="100" step="1" value="50" data-paper-slider aria-label="Paper allocation between one and one hundred US dollars">'
      + '<div class="paper-slider-labels"><span>$1</span><span>$100</span></div>'
      + '<div class="paper-scenarios"><div class="paper-scenario"><small>+1%</small><strong data-gain="1">' + paperScenario(allocation,1) + '</strong></div>'
      + '<div class="paper-scenario"><small>+2%</small><strong data-gain="2">' + paperScenario(allocation,2) + '</strong></div>'
      + '<div class="paper-scenario"><small>+4%</small><strong data-gain="4">' + paperScenario(allocation,4) + '</strong></div>'
      + '<div class="paper-scenario loss"><small>−4%</small><strong data-gain="-4">' + paperScenario(allocation,-4) + '</strong></div></div>'
      + '<p class="paper-simulator-foot">' + (shares !== null ? 'At the saved reference price, $50 represents about ' + shares.toFixed(4) + ' fractional shares. ' : 'A reference share price is required to calculate fractional shares. ') + 'Illustrative gross P/L before fees, taxes and FX; this is not an order or a buy recommendation.</p>'
      + '<button class="track-button" data-track-shares="' + safe(f.id) + '" ' + (trackDisabled ? 'disabled' : '') + '>Track paper shares</button>'
      + '</div><div class="forecast-meta">Official catalyst: <a class="forecast-source-link" href="' + safe(f.canonical_url || '#') + '" target="_blank" rel="noopener">Open original publication ↗</a></div>'
      + '</article>';
  }

  function trackOption(details) {
    const f = state.forecasts.find(x => x.id === details.forecastId);
    if(!f || !details.contract || !Number.isFinite(details.midpoint) || details.midpoint <= 0) return;
    const contractCost = details.midpoint * 100;
    const contracts = Math.floor(details.budget / contractCost);
    if(contracts < 1) return;
    if(state.paper.some(p => p.kind === 'option' && p.contract_symbol === details.contract)) return;
    const amountPaid = contracts * contractCost;
    state.paper.push({
      forecast_id: details.forecastId,
      company: f.company,
      ticker: f.ticker,
      kind: 'option',
      contract_symbol: details.contract,
      option_type: details.optionType,
      expiration: details.expiration,
      contracts,
      amount: amountPaid,
      amount_paid: amountPaid,
      entry_price: details.midpoint,
      entry_at: f.forecast_as_of,
      added_at: new Date().toISOString()
    });
    savePaper();
    renderPaperPortfolio();
    render();
  }
  function renderPaperPortfolio() {
    const host = $('paperPortfolio');
    host.innerHTML = state.paper.map((p,index) => {
      const current = p.kind === 'option'
        ? state.optionPrices.get(p.contract_symbol)
        : state.prices.get(p.ticker);
      const mark = p.kind === 'option' ? num(current?.midpoint) : num(current?.price);
      let pnl = null, value = null;
      if(p.kind === 'option' && mark !== null) {
        value = mark * 100 * Number(p.contracts || 1);
        pnl = value - Number(p.amount_paid || p.amount || 0);
      } else if(p.kind === 'shares' && mark !== null) {
        value = mark * Number(p.quantity || 0);
        pnl = value - Number(p.amount || 0);
      }
      const pnlText = pnl === null ? 'Waiting for quote' : (pnl >= 0 ? '+' : '−') + money(Math.abs(pnl));
      const returnText = pnl === null || !Number(p.amount) ? '' : ' · ' + pct(pnl/Number(p.amount)*100);
      return '<div class="paper-position"><div><strong>' + safe(p.company) + ' · ' + safe(p.ticker) + '</strong>'
        + '<small>' + safe(p.kind === 'option' ? p.contract_symbol : 'Shares') + ' · Paper amount ' + money(p.amount,0) + ' · Started ' + safe(when(p.entry_at))
        + (mark !== null ? ' · Mark ' + money(mark) + ' · Value ' + money(value) : ' · Quote unavailable') + '</small>'
        + '<button class="paper-remove" data-remove-paper="' + index + '">Remove paper position</button></div>'
        + '<div class="paper-pnl ' + (pnl !== null && pnl < 0 ? 'loss' : '') + '">' + safe(pnlText) + '<small>' + safe(returnText) + '</small></div></div>';
    }).join('');
    $('paperEmpty').classList.toggle('hidden', state.paper.length > 0);
  }
  function render() {
    calcStats();
    const rows = selectedForecasts();
    $('forecastList').innerHTML = rows.map(forecastCard).join('');
    $('forecastEmpty').classList.toggle('hidden', rows.length > 0);
    for(const card of document.querySelectorAll('[data-forecast-card]')) updatePaperScenario(card);
    renderPaperPortfolio();
  }
  function updatePaperScenario(card) {
    const slider = card.querySelector('[data-paper-slider]');
    if(!slider) return;
    const amount = Math.max(1,Math.min(100,Number(slider.value || 50)));
    const label = card.querySelector('[data-paper-label]');
    if(label) label.textContent = money(amount,0);
    for(const move of [1,2,4,-4]) {
      const node = card.querySelector('[data-gain="' + move + '"]');
      if(node) {
        const val = amount * move / 100;
        node.textContent = (val >= 0 ? '+' : '−') + money(Math.abs(val));
      }
    }
    const button = card.querySelector('[data-track-shares]');
    if(button) button.dataset.amount = String(amount);
    for(const optionButton of card.querySelectorAll('[data-track-option]')) {
      const midpoint = Number(optionButton.dataset.midpoint || 0);
      const required = midpoint * 100;
      const contracts = required > 0 ? Math.floor(amount / required) : 0;
      const alreadyTracked = state.paper.some(p => p.kind === 'option' && p.contract_symbol === optionButton.dataset.contract);
      optionButton.disabled = contracts < 1 || alreadyTracked;
      optionButton.textContent = alreadyTracked
        ? 'Contract already tracked'
        : contracts < 1
          ? 'One contract costs ' + money(required,0) + ' — above budget'
          : 'Track ' + contracts + ' contract' + (contracts === 1 ? '' : 's') + ' · ' + money(contracts*required,0);
    }
  }
  function trackShares(forecastId, amount) {
    const f = state.forecasts.find(x => x.id === forecastId);
    if(!f || !num(f.baseline_price)) return;
    const exists = state.paper.some(p => p.forecast_id === forecastId && p.kind === 'shares');
    if(exists) return;
    state.paper.push({
      forecast_id: forecastId,
      company: f.company,
      ticker: f.ticker,
      kind: 'shares',
      amount,
      quantity: amount / Number(f.baseline_price),
      entry_price: Number(f.baseline_price),
      entry_at: f.baseline_price_at || f.forecast_as_of,
      added_at: new Date().toISOString()
    });
    savePaper();
    renderPaperPortfolio();
  }
  function attachEvents() {
    document.querySelectorAll('.nav-item[data-tab]').forEach(btn => btn.addEventListener('click', () => {
      $('forecastsView').classList.toggle('hidden', btn.dataset.tab !== 'forecast');
      if(btn.dataset.tab === 'forecast') loadForecasts();
    }));
    $('forecastSearch').addEventListener('input',render);
    $('forecastStatusFilter').addEventListener('change',render);
    $('forecastSort').addEventListener('change',render);
    $('forecastList').addEventListener('input',e => {
      const slider = e.target.closest('[data-paper-slider]');
      if(slider) updatePaperScenario(slider.closest('[data-forecast-card]'));
    });
    $('forecastList').addEventListener('click',e => {
      const sharesButton = e.target.closest('[data-track-shares]');
      if(sharesButton && !sharesButton.disabled) {
        trackShares(sharesButton.dataset.trackShares,Number(sharesButton.dataset.amount || 50));
        return;
      }
      const optionButton = e.target.closest('[data-track-option]');
      if(optionButton && !optionButton.disabled) {
        const card = optionButton.closest('[data-forecast-card]');
        const amount = Number(card?.querySelector('[data-paper-slider]')?.value || 50);
        trackOption({
          forecastId: optionButton.dataset.trackOption,
          contract: optionButton.dataset.contract,
          optionType: optionButton.dataset.optionType,
          expiration: optionButton.dataset.expiration,
          midpoint: Number(optionButton.dataset.midpoint),
          budget: amount
        });
      }
    });
    $('paperPortfolio').addEventListener('click',e => {
      const button = e.target.closest('[data-remove-paper]');
      if(!button) return;
      state.paper.splice(Number(button.dataset.removePaper),1);
      savePaper();
      renderPaperPortfolio();
    });
  }
  function init() {
    if(!$('forecastsView')) return;
    attachEvents();
    if(document.querySelector('.nav-item[data-tab="forecast"].active')) loadForecasts();
    else $('forecastsView').classList.add('hidden');
  }
  init();
})();
 + safe(f.ticker) + (f.exchange ? ' · ' + safe(f.exchange) : '') + '</div><div class="forecast-meta">' + safe(f.relationship || 'Listed company') + ' · ' + safe(f.sector || 'Sector unclassified') + ' · ' + safe(when(f.forecast_as_of)) + '</div><p class="forecast-meta">' + safe(f.intelligence_item_title || 'Regulatory/company activity catalyst') + '</p></div><span class="forecast-state ' + safe(status) + '">' + safe(stateLabel) + (f.impact_score ? ' · Impact ' + safe(f.impact_score) + '/10' : '') + '</span></div>'
      + event + consensus
      + '<div class="quote-row"><span class="quote-price">' + money(displayPrice) + '</span><span>Reference price</span><span class="quote-source">' + safe(dataFeed || 'No price feed') + '</span><span class="forecast-meta">' + safe(quoteTime ? when(quoteTime) : 'No quote timestamp') + '</span>'
      + (currentPrice !== null && baseline !== null ? '<span class="quote-source">Since forecast ' + (currentPrice>=baseline?'+':'') + pct((currentPrice/baseline-1)*100) + '</span>' : '') + '</div>'
      + forecastTable(f)
      + optionsHtml(f)
      + checks
      + '<div class="paper-simulator"><div class="paper-simulator-head"><strong>HYPOTHETICAL SHARE ALLOCATION</strong><span class="paper-amount" data-paper-label>' + money(allocation,0) + '</span></div>'
      + '<input class="paper-slider" type="range" min="1" max="100" step="1" value="50" data-paper-slider aria-label="Paper allocation between one and one hundred US dollars">'
      + '<div class="paper-slider-labels"><span>$1</span><span>$100</span></div>'
      + '<div class="paper-scenarios"><div class="paper-scenario"><small>+1%</small><strong data-gain="1">' + paperScenario(allocation,1) + '</strong></div>'
      + '<div class="paper-scenario"><small>+2%</small><strong data-gain="2">' + paperScenario(allocation,2) + '</strong></div>'
      + '<div class="paper-scenario"><small>+4%</small><strong data-gain="4">' + paperScenario(allocation,4) + '</strong></div>'
      + '<div class="paper-scenario loss"><small>−4%</small><strong data-gain="-4">' + paperScenario(allocation,-4) + '</strong></div></div>'
      + '<p class="paper-simulator-foot">' + (shares !== null ? 'At the saved reference price, $50 represents about ' + shares.toFixed(4) + ' fractional shares. ' : 'A reference share price is required to calculate fractional shares. ') + 'Illustrative gross P/L before fees, taxes and FX; this is not an order or a buy recommendation.</p>'
      + '<button class="track-button" data-track-shares="' + safe(f.id) + '" ' + (trackDisabled ? 'disabled' : '') + '>Track paper shares</button>'
      + '</div><div class="forecast-meta">Official catalyst: <a class="forecast-source-link" href="' + safe(f.canonical_url || '#') + '" target="_blank" rel="noopener">Open original publication ↗</a></div>'
      + '</article>';
  }
  function trackOption(details) {
    const f = state.forecasts.find(x => x.id === details.forecastId);
    if(!f || !details.contract || !Number.isFinite(details.midpoint) || details.midpoint <= 0) return;
    const contractCost = details.midpoint * 100;
    const contracts = Math.floor(details.budget / contractCost);
    if(contracts < 1) return;
    if(state.paper.some(p => p.kind === 'option' && p.contract_symbol === details.contract)) return;
    const amountPaid = contracts * contractCost;
    state.paper.push({
      forecast_id: details.forecastId,
      company: f.company,
      ticker: f.ticker,
      kind: 'option',
      contract_symbol: details.contract,
      option_type: details.optionType,
      expiration: details.expiration,
      contracts,
      amount: amountPaid,
      amount_paid: amountPaid,
      entry_price: details.midpoint,
      entry_at: f.forecast_as_of,
      added_at: new Date().toISOString()
    });
    savePaper();
    renderPaperPortfolio();
    render();
  }
  function renderPaperPortfolio() {
    const host = $('paperPortfolio');
    host.innerHTML = state.paper.map((p,index) => {
      const current = p.kind === 'option'
        ? state.optionPrices.get(p.contract_symbol)
        : state.prices.get(p.ticker);
      const mark = p.kind === 'option' ? num(current?.midpoint) : num(current?.price);
      let pnl = null, value = null;
      if(p.kind === 'option' && mark !== null) {
        value = mark * 100 * Number(p.contracts || 1);
        pnl = value - Number(p.amount_paid || p.amount || 0);
      } else if(p.kind === 'shares' && mark !== null) {
        value = mark * Number(p.quantity || 0);
        pnl = value - Number(p.amount || 0);
      }
      const pnlText = pnl === null ? 'Waiting for quote' : (pnl >= 0 ? '+' : '−') + money(Math.abs(pnl));
      const returnText = pnl === null || !Number(p.amount) ? '' : ' · ' + pct(pnl/Number(p.amount)*100);
      return '<div class="paper-position"><div><strong>' + safe(p.company) + ' · ' + safe(p.ticker) + '</strong>'
        + '<small>' + safe(p.kind === 'option' ? p.contract_symbol : 'Shares') + ' · Paper amount ' + money(p.amount,0) + ' · Started ' + safe(when(p.entry_at))
        + (mark !== null ? ' · Mark ' + money(mark) + ' · Value ' + money(value) : ' · Quote unavailable') + '</small>'
        + '<button class="paper-remove" data-remove-paper="' + index + '">Remove paper position</button></div>'
        + '<div class="paper-pnl ' + (pnl !== null && pnl < 0 ? 'loss' : '') + '">' + safe(pnlText) + '<small>' + safe(returnText) + '</small></div></div>';
    }).join('');
    $('paperEmpty').classList.toggle('hidden', state.paper.length > 0);
  }
  function render() {
    calcStats();
    const rows = selectedForecasts();
    $('forecastList').innerHTML = rows.map(forecastCard).join('');
    $('forecastEmpty').classList.toggle('hidden', rows.length > 0);
    for(const card of document.querySelectorAll('[data-forecast-card]')) updatePaperScenario(card);
    renderPaperPortfolio();
  }
  function updatePaperScenario(card) {
    const slider = card.querySelector('[data-paper-slider]');
    if(!slider) return;
    const amount = Math.max(1,Math.min(100,Number(slider.value || 50)));
    const label = card.querySelector('[data-paper-label]');
    if(label) label.textContent = money(amount,0);
    for(const move of [1,2,4,-4]) {
      const node = card.querySelector('[data-gain="' + move + '"]');
      if(node) {
        const val = amount * move / 100;
        node.textContent = (val >= 0 ? '+' : '−') + money(Math.abs(val));
      }
    }
    const button = card.querySelector('[data-track-shares]');
    if(button) button.dataset.amount = String(amount);
    for(const optionButton of card.querySelectorAll('[data-track-option]')) {
      const midpoint = Number(optionButton.dataset.midpoint || 0);
      const required = midpoint * 100;
      const contracts = required > 0 ? Math.floor(amount / required) : 0;
      const alreadyTracked = state.paper.some(p => p.kind === 'option' && p.contract_symbol === optionButton.dataset.contract);
      optionButton.disabled = contracts < 1 || alreadyTracked;
      optionButton.textContent = alreadyTracked
        ? 'Contract already tracked'
        : contracts < 1
          ? 'One contract costs ' + money(required,0) + ' — above budget'
          : 'Track ' + contracts + ' contract' + (contracts === 1 ? '' : 's') + ' · ' + money(contracts*required,0);
    }
  }
  function trackShares(forecastId, amount) {
    const f = state.forecasts.find(x => x.id === forecastId);
    if(!f || !num(f.baseline_price)) return;
    const exists = state.paper.some(p => p.forecast_id === forecastId && p.kind === 'shares');
    if(exists) return;
    state.paper.push({
      forecast_id: forecastId,
      company: f.company,
      ticker: f.ticker,
      kind: 'shares',
      amount,
      quantity: amount / Number(f.baseline_price),
      entry_price: Number(f.baseline_price),
      entry_at: f.baseline_price_at || f.forecast_as_of,
      added_at: new Date().toISOString()
    });
    savePaper();
    renderPaperPortfolio();
  }
  function attachEvents() {
    document.querySelectorAll('.nav-item[data-tab]').forEach(btn => btn.addEventListener('click', () => {
      $('forecastsView').classList.toggle('hidden', btn.dataset.tab !== 'forecast');
      if(btn.dataset.tab === 'forecast') loadForecasts();
    }));
    $('forecastSearch').addEventListener('input',render);
    $('forecastStatusFilter').addEventListener('change',render);
    $('forecastSort').addEventListener('change',render);
    $('forecastList').addEventListener('input',e => {
      const slider = e.target.closest('[data-paper-slider]');
      if(slider) updatePaperScenario(slider.closest('[data-forecast-card]'));
    });
    $('forecastList').addEventListener('click',e => {
      const sharesButton = e.target.closest('[data-track-shares]');
      if(sharesButton && !sharesButton.disabled) {
        trackShares(sharesButton.dataset.trackShares,Number(sharesButton.dataset.amount || 50));
        return;
      }
      const optionButton = e.target.closest('[data-track-option]');
      if(optionButton && !optionButton.disabled) {
        const card = optionButton.closest('[data-forecast-card]');
        const amount = Number(card?.querySelector('[data-paper-slider]')?.value || 50);
        trackOption({
          forecastId: optionButton.dataset.trackOption,
          contract: optionButton.dataset.contract,
          optionType: optionButton.dataset.optionType,
          expiration: optionButton.dataset.expiration,
          midpoint: Number(optionButton.dataset.midpoint),
          budget: amount
        });
      }
    });
    $('paperPortfolio').addEventListener('click',e => {
      const button = e.target.closest('[data-remove-paper]');
      if(!button) return;
      state.paper.splice(Number(button.dataset.removePaper),1);
      savePaper();
      renderPaperPortfolio();
    });
  }
  function init() {
    if(!$('forecastsView')) return;
    attachEvents();
    if(document.querySelector('.nav-item[data-tab="forecast"].active')) loadForecasts();
    else $('forecastsView').classList.add('hidden');
  }
  init();
})();
