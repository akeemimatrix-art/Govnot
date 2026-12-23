(() => {
  'use strict';

  const config = window.GOVSIGNAL_CONFIG || {};
  const safeRead = (key, fallback) => {
    try {
      const value = JSON.parse(localStorage.getItem(key) || 'null');
      return value === null ? fallback : value;
    } catch (_) {
      return fallback;
    }
  };

  const categories = [
    {id:'biotech',name:'Biotech & pharma',detail:'Clinical trials, drug applications, approvals and safety decisions.'},
    {id:'software',name:'Software & AI',detail:'Regulated AI, medical software, safety-critical software and product authorisations.'},
    {id:'devices',name:'Medical devices',detail:'Device clearances, authorisations, recalls and changes.'},
    {id:'public',name:'Public listings & IPOs',detail:'Registration statements, amendments, effectiveness and prospectuses.'},
    {id:'energy',name:'Energy & nuclear',detail:'Power project permits, nuclear licences and operating approvals.'},
    {id:'aerospace',name:'Aerospace & aviation',detail:'Aircraft type certificates, production approvals and operating permissions.'},
    {id:'telecom',name:'Telecom & hardware',detail:'Radio equipment authorisations and communications licences.'},
    {id:'chemicals',name:'Chemicals & agriculture',detail:'Pesticide registrations, chemical reviews and product permissions.'},
    {id:'finance',name:'Finance & fintech',detail:'Financial licences, regulated offerings and market infrastructure approvals.'},
    {id:'automotive',name:'Automotive & mobility',detail:'Vehicle safety, emissions and autonomous system approvals.'}
  ];

  const state = {
    items: [],
    sources: [],
    quick: '',
    activeTab: 'feed',
    bookmarks: new Set(safeRead('govsignal:bookmarks', [])),
    watchlist: safeRead('govsignal:watchlist', []),
    alertPrefs: safeRead('govsignal:alertPrefs', categories.map(x => x.id))
  };

  const $ = id => document.getElementById(id);
  const els = {
    feed: $('feedList'),
    notice: $('connectionNotice'),
    loading: $('loadingState'),
    empty: $('emptyState'),
    search: $('searchInput'),
    country: $('countryFilter'),
    sector: $('sectorFilter'),
    event: $('eventFilter'),
    sort: $('sortSelect')
  };

  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({
    '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
  }[c]));
  const pretty = value => String(value || 'Other').replaceAll('_',' ').replace(/\b\w/g,c=>c.toUpperCase());
  const array = value => Array.isArray(value) ? value : (typeof value === 'string' ? [value] : []);
  const stockRows = item => array(item.stock_implications).filter(s => s && typeof s === 'object' && s.company);
  const dateText = value => value
    ? new Intl.DateTimeFormat(undefined,{dateStyle:'medium',timeStyle:'short'}).format(new Date(value))
    : 'Date unavailable';

  const relativeDate = value => {
    if (!value) return 'Date unavailable';
    const diff = Math.max(0, Date.now() - new Date(value).getTime());
    const mins = Math.floor(diff / 60000);
    if (mins < 1) return 'Just now';
    if (mins < 60) return mins + ' min' + (mins === 1 ? '' : 's') + ' ago';
    const hours = Math.floor(mins / 60);
    if (hours < 24) return hours + ' hr' + (hours === 1 ? '' : 's') + ' ago';
    const days = Math.floor(hours / 24);
    return days + ' day' + (days === 1 ? '' : 's') + ' ago';
  };

  const hasAny = (hay, needles) => needles.some(n => hay.includes(n));
  const isApproval = item => [
    'approval','clearance','authorization','clinical_trial_authorized','license_granted',
    'certification_granted','environmental_approval','product_registration','public_offering_effective'
  ].includes(item.event_type);
  const isNegative = item => [
    'rejection','complete_response_letter','recall','safety_warning','withdrawal','suspension'
  ].includes(item.event_type);

  const sectorText = item => [
    item.sector,item.product_type,item.title,item.summary,item.why_it_matters,
    item.market_impact_summary
  ].join(' ').toLowerCase();

  function matchesCategory(item, category) {
    const stocks = stockRows(item);
    const stockText = stocks.map(s => [s.company,s.ticker,s.mechanism].join(' ')).join(' ');
    const combined = sectorText(item) + ' ' + array(item.companies).join(' ') + ' ' + stockText;
    const rules = {
      biotech: ['biotech','biotechnology','pharma','pharmaceutical','drug','medicine','clinical trial','gene therapy','cell therapy','vaccine','therapeutic','biologic'],
      software: ['software','artificial intelligence','machine learning','ai-enabled','algorithm','digital health','saas','cybersecurity','medical software','samd'],
      devices: ['medical device','medical devices','device','510(k)','pma','de novo','implant','diagnostic system'],
      public: ['ipo','initial public offering','public offering','registration statement','form s-1','form f-1','prospectus','edgar','securities offering'],
      energy: ['energy','electricity','power plant','hydropower','nuclear','reactor','grid','lng','pipeline','renewable'],
      aerospace: ['aircraft','aviation','aerospace','type certificate','airworthiness','drone','unmanned aircraft','space launch'],
      telecom: ['telecom','telecommunications','radio frequency','radiofrequency','fcc','spectrum','wireless','equipment authorization'],
      chemicals: ['chemical','pesticide','herbicide','fungicide','agrochemical','tsca','substance registration'],
      finance: ['fintech','financial services','banking','securities','broker-dealer','exchange','payment institution','digital asset'],
      automotive: ['automotive','vehicle','motor vehicle','emissions','autonomous driving','self-driving','nhtsa']
    };
    return hasAny(combined, rules[category] || []);
  }

  function matchesQuick(item) {
    if (!state.quick) return true;
    if (state.quick === 'high') return Number(item.impact_score || 0) >= 8;
    if (state.quick === 'approvals') return isApproval(item);
    if (state.quick === 'public') return matchesCategory(item,'public');
    if (state.quick === 'biotech') return matchesCategory(item,'biotech');
    if (state.quick === 'software') return matchesCategory(item,'software');
    if (state.quick === 'saved') return state.bookmarks.has(item.id);
    return true;
  }

  function filtered() {
    const q = els.search.value.trim().toLowerCase();
    const rows = state.items.filter(item => {
      const stocks = stockRows(item);
      const hay = [
        item.title,item.summary,item.why_it_matters,item.market_impact_summary,item.country,
        item.agency,item.acronym,item.sector,item.product_type,
        ...array(item.assets_affected),...array(item.companies),...array(item.tickers),
        ...array(item.market_move_drivers),
        ...stocks.flatMap(s => [s.company,s.ticker,s.exchange,s.relationship,s.mechanism])
      ].join(' ').toLowerCase();
      return (!q || hay.includes(q))
        && (!els.country.value || item.country === els.country.value)
        && (!els.sector.value || matchesCategory(item, els.sector.value))
        && (!els.event.value || item.event_type === els.event.value)
        && matchesQuick(item);
    });
    rows.sort((a,b) => els.sort.value === 'impact'
      ? Number(b.impact_score || 0) - Number(a.impact_score || 0)
      : new Date(b.published_at || 0) - new Date(a.published_at || 0));
    return rows;
  }

  function followButton(item) {
    const stocks = stockRows(item);
    const stock = stocks.find(s => s.ticker && s.listing_status === 'public');
    const names = array(item.companies);
    const tickers = array(item.tickers);
    const name = (stock && stock.company) || names[0] || tickers[0] || '';
    const ticker = (stock && stock.ticker) || tickers[0] || '';
    if (!name && !ticker) return '';
    const exists = state.watchlist.some(w =>
      (ticker && w.ticker && w.ticker.toLowerCase() === ticker.toLowerCase())
      || (w.name && w.name.toLowerCase() === String(name).toLowerCase())
    );
    if (exists) return '<span class="follow-company">✓ Following</span>';
    return '<button class="follow-company" data-follow-name="' + esc(name)
      + '" data-follow-ticker="' + esc(ticker) + '">+ Follow company</button>';
  }

  function marketImpact(item) {
    const stocks = stockRows(item);
    const drivers = array(item.market_move_drivers).filter(Boolean);
    const directionLabel = {
      positive:'Potentially positive exposure',
      negative:'Potentially negative exposure',
      mixed:'Mixed exposure',
      unclear:'Direction unclear'
    };
    const relationshipLabel = {
      direct_issuer:'Direct issuer / applicant',
      parent_company:'Listed parent company',
      competitor:'Competitor',
      supplier:'Supplier',
      customer:'Customer',
      partner:'Partner',
      sector_peer:'Sector peer',
      asset_or_index:'Asset / index',
      other:'Related company'
    };
    const evidenceLabel = {
      named_in_publication:'Named in official notice',
      clearly_identified:'Company match',
      sector_level_only:'Sector-level link',
      unconfirmed:'Unconfirmed link'
    };

    const pending = item.market_analysis_status !== 'complete';
    let stockHtml = '';
    if (pending) {
      stockHtml = '<div class="market-pending">Stock mapping is awaiting analysis. GovSignal is enriching this signal with listed companies and market-impact pathways.</div>';
    } else if (!stocks.length) {
      stockHtml = '<p class="no-stock-match">No listed company could be identified confidently from this publication. GovSignal will show the sector-level channel rather than guessing a ticker.</p>';
    } else {
      stockHtml = stocks.map(s => {
        const tickerLine = s.ticker
          ? '<span class="stock-ticker">&#36;' + esc(s.ticker) + (s.exchange ? ' &middot; ' + esc(s.exchange) : '') + '</span><span class="ticker-qualifier">AI ticker match - verify issuer</span>'
          : '<span class="stock-ticker unverified">Ticker not verified</span>';
        const listing = s.listing_status && s.listing_status !== 'unknown' ? pretty(s.listing_status) : 'Listing status unknown';
        const direction = s.direction || 'unclear';
        const confidence = Math.round(Math.max(0,Math.min(1,Number(s.confidence || 0))) * 100);
        return '<div class="stock-impact-row">'
          + '<div class="stock-impact-top"><div class="stock-company"><strong>' + esc(s.company) + '</strong><div>'
          + tickerLine
          + '<span class="stock-relationship">' + esc(relationshipLabel[s.relationship] || 'Related company')
          + ' · ' + esc(listing) + '</span></div></div>'
          + '<span class="stock-direction ' + esc(direction) + '">' + esc(directionLabel[direction] || 'Direction unclear') + '</span></div>'
          + '<p><b>Why it could matter:</b> ' + esc(s.mechanism || 'No specific financial transmission channel was established.') + '</p>'
          + '<small class="stock-evidence">' + esc(evidenceLabel[s.evidence_basis] || 'Evidence not classified')
          + ' · Link confidence ' + confidence + '%</small></div>';
      }).join('');
    }

    const summary = item.market_impact_summary
      ? '<p class="market-summary">' + esc(item.market_impact_summary) + '</p>'
      : '';
    const driverHtml = drivers.length
      ? '<div class="market-drivers"><strong>What could move expectations</strong><ul>'
        + drivers.map(x => '<li>' + esc(x) + '</li>').join('')
        + '</ul></div>'
      : '';
    return '<details class="market-impact-panel" open><summary><span>STOCKS &amp; MARKET IMPACT</span><span class="market-panel-toggle">View analysis</span></summary>'
      + '<div class="market-impact-content">' + stockHtml + summary + driverHtml
      + '<p class="market-caveat">These are potential business-impact pathways, not share-price forecasts or buy/sell instructions. Actual market reactions depend on expectations, valuation, funding, competition and other news.</p>'
      + '</div></details>';
  }

  function card(item) {
    const score = Number(item.impact_score || 0);
    const level = score >= 8 ? 'high' : score >= 5 ? 'mid' : 'low';
    const event = item.event_type || '';
    const stocks = stockRows(item);
    const tags = [
      event && '<span class="tag ' + (isApproval(item) ? 'positive' : isNegative(item) ? 'negative' : '') + '">' + esc(pretty(event)) + '</span>',
      item.decision_status && '<span class="tag">' + esc(pretty(item.decision_status)) + '</span>',
      item.sector && '<span class="tag">' + esc(item.sector) + '</span>',
      ...stocks.filter(s => s.ticker).slice(0,2).map(s => '<span class="tag ticker">$' + esc(s.ticker) + '</span>')
    ].filter(Boolean).join('');
    const saved = state.bookmarks.has(item.id);
    return '<article class="signal-card"><div class="card-head"><div class="card-main"><div class="source">'
      + esc(item.acronym || item.agency || 'Official source') + ' · ' + esc(item.country || '')
      + '</div><a class="headline" target="_blank" rel="noopener noreferrer" href="'
      + esc(item.canonical_url || '#') + '">' + esc(item.title)
      + '</a></div><div class="score ' + level + '"><b>' + score + '</b><small>CATALYST</small></div></div>'
      + (item.summary ? '<p class="summary">' + esc(item.summary) + '</p>' : '')
      + (item.why_it_matters ? '<p class="why">' + esc(item.why_it_matters) + '</p>' : '')
      + marketImpact(item)
      + '<div class="card-foot"><div class="tags">' + tags + '</div><div class="foot-right"><time title="'
      + esc(dateText(item.published_at)) + '">' + esc(relativeDate(item.published_at))
      + '</time><div class="card-actions">' + followButton(item)
      + '<button class="save ' + (saved ? 'saved' : '') + '" data-save="' + esc(item.id) + '">'
      + (saved ? '★ Saved' : '☆ Save') + '</button></div></div></div></article>';
  }

  function fillFilters() {
    const old = els.country.value;
    const countries = [...new Set(state.items.map(x => x.country).filter(Boolean))].sort();
    els.country.innerHTML = '<option value="">All countries</option>'
      + countries.map(x => '<option value="' + esc(x) + '">' + esc(x) + '</option>').join('');
    els.country.value = old;
  }

  function renderMetrics() {
    $('metricTotal').textContent = state.items.length.toLocaleString();
    $('metricHigh').textContent = state.items.filter(x => Number(x.impact_score || 0) >= 8).length.toLocaleString();
    $('metricCountries').textContent = new Set(state.items.map(x => x.country_code || x.country).filter(Boolean)).size.toLocaleString();
    $('metricApprovals').textContent = state.items.filter(isApproval).length.toLocaleString();
  }

  function renderFeed() {
    const rows = filtered();
    $('resultCount').textContent = rows.length + ' publication' + (rows.length === 1 ? '' : 's');
    els.feed.innerHTML = rows.map(card).join('');
    els.empty.classList.toggle('hidden', rows.length > 0);
  }

  function saveWatchlist() {
    localStorage.setItem('govsignal:watchlist', JSON.stringify(state.watchlist));
  }

  function addWatch(name, ticker) {
    name = String(name || '').trim();
    ticker = String(ticker || '').trim().toUpperCase().replace(/^\$/,'');
    if (!name && !ticker) return;
    if (!name) name = ticker;
    const exists = state.watchlist.some(w =>
      (ticker && w.ticker && w.ticker === ticker) || w.name.toLowerCase() === name.toLowerCase()
    );
    if (exists) return;
    state.watchlist.push({name,ticker,addedAt:new Date().toISOString()});
    saveWatchlist();
    renderWatchlist();
  }

  function renderWatchlist() {
    const list = $('watchlistList');
    list.innerHTML = state.watchlist.map((w,i) =>
      '<div class="watch-item"><div class="watch-symbol">' + esc((w.ticker || w.name).slice(0,4).toUpperCase())
      + '</div><div class="watch-info"><strong>' + esc(w.name) + '</strong><small>'
      + (w.ticker ? '$' + esc(w.ticker) + ' · ' : '') + 'Saved on this device</small></div>'
      + '<button class="remove-watch" data-remove-watch="' + i + '">Remove</button></div>'
    ).join('');
    const matches = state.items.filter(item => state.watchlist.some(w => {
      const stocks = stockRows(item);
      const tickers = [...array(item.tickers), ...stocks.map(s => s.ticker)].filter(Boolean).map(x => String(x).toLowerCase());
      const companies = [...array(item.companies), ...stocks.map(s => s.company)].filter(Boolean).map(x => String(x).toLowerCase());
      return (w.ticker && tickers.includes(w.ticker.toLowerCase()))
        || companies.some(x => x === w.name.toLowerCase() || x.includes(w.name.toLowerCase()) || w.name.toLowerCase().includes(x));
    })).sort((a,b) => new Date(b.published_at || 0) - new Date(a.published_at || 0));
    $('watchlistFeed').innerHTML = matches.map(card).join('');
    $('watchlistEmpty').classList.toggle('hidden', matches.length > 0);
  }

  function renderAlertOptions() {
    $('alertSectorOptions').innerHTML = categories.map(c =>
      '<label class="alert-option"><input type="checkbox" data-alert-category="' + c.id + '" '
      + (state.alertPrefs.includes(c.id) ? 'checked' : '')
      + '><span><strong>' + c.name + '</strong><small>' + c.detail + '</small></span></label>'
    ).join('');
  }

  function renderAccount() {
    const automatic = state.sources.filter(s => s.enabled && s.adapter !== 'manual_review').length;
    const manual = state.sources.filter(s => !s.enabled || s.adapter === 'manual_review').length;
    $('automatedSourceCount').textContent = automatic.toLocaleString();
    $('manualSourceCount').textContent = manual.toLocaleString();
  }

  function setTab(tab) {
    state.activeTab = tab;
    document.querySelectorAll('.nav-item').forEach(btn => {
      const active = btn.dataset.tab === tab;
      btn.classList.toggle('active', active);
      if (active) btn.setAttribute('aria-current','page');
      else btn.removeAttribute('aria-current');
    });
    $('feedView').classList.toggle('hidden', !['feed','search'].includes(tab));
    $('watchlistView').classList.toggle('hidden', tab !== 'watchlist');
    $('alertsView').classList.toggle('hidden', tab !== 'alerts');
    $('accountView').classList.toggle('hidden', tab !== 'account');
    $('feedHeading').innerHTML = tab === 'search' ? 'Search <span>intelligence</span>' : 'Latest official <span>signals</span>';
    if (tab === 'search') setTimeout(() => els.search.focus(), 30);
    window.scrollTo({top:0,behavior:'smooth'});
  }

  async function loadFeed() {
    els.loading.classList.remove('hidden');
    els.notice.classList.add('hidden');
    if (!config.supabaseUrl || !config.supabaseAnonKey) {
      els.loading.classList.add('hidden');
      els.notice.textContent = 'Database connection is not configured. Add the public Supabase URL and publishable/anon key to the Render build environment, then redeploy.';
      els.notice.classList.remove('hidden');
      return;
    }
    const root = config.supabaseUrl.replace(/\/$/,'');
    try {
      const fields = 'id,title,canonical_url,summary,published_at,country,country_code,agency,acronym,sector,product_type,event_type,decision_status,sentiment,impact_score,why_it_matters,assets_affected,companies,tickers,market_impact_summary,market_move_drivers,stock_implications,market_analysis_status,market_analysis_error,is_investment_relevant,analysis_status';
      const url = root + '/rest/v1/intelligence_items?select=' + fields
        + '&analysis_status=eq.complete&order=published_at.desc.nullslast&limit=500';
      const res = await fetch(url,{headers:{apikey:config.supabaseAnonKey},cache:'no-store'});
      if (!res.ok) throw new Error('Supabase returned HTTP ' + res.status);
      state.items = await res.json();
      fillFilters();
      renderMetrics();
      $('lastUpdated').textContent = 'Updated ' + new Date().toLocaleTimeString();
      $('updatedClock').textContent = 'Updated ' + new Date().toLocaleTimeString();
    } catch(e) {
      els.notice.textContent = 'Could not load the feed: ' + e.message + '. Check the network connection and public database permissions.';
      els.notice.classList.remove('hidden');
    } finally {
      els.loading.classList.add('hidden');
      renderFeed();
      renderWatchlist();
    }
  }

  async function loadSources() {
    if (!config.supabaseUrl || !config.supabaseAnonKey) return;
    try {
      const root = config.supabaseUrl.replace(/\/$/,'');
      const res = await fetch(root + '/rest/v1/source_registry?select=id,enabled,adapter&limit=500',
        {headers:{apikey:config.supabaseAnonKey},cache:'no-store'});
      if (res.ok) {
        state.sources = await res.json();
        renderAccount();
      }
    } catch (_) {}
  }

  document.querySelectorAll('.nav-item,[data-tab="account"].icon-button').forEach(btn =>
    btn.addEventListener('click', () => setTab(btn.dataset.tab))
  );
  document.querySelectorAll('.chip').forEach(btn => btn.addEventListener('click', () => {
    state.quick = btn.dataset.quick || '';
    document.querySelectorAll('.chip').forEach(x => x.classList.toggle('active', x === btn));
    renderFeed();
  }));
  [els.search,els.country,els.sector,els.event,els.sort].forEach(el => el.addEventListener('input',renderFeed));
  $('refreshBtn').addEventListener('click',loadFeed);
  $('clearFiltersBtn').addEventListener('click',() => {
    els.search.value = '';
    els.country.value = '';
    els.sector.value = '';
    els.event.value = '';
    els.sort.value = 'newest';
    state.quick = '';
    document.querySelectorAll('.chip').forEach((x,i) => x.classList.toggle('active',i === 0));
    renderFeed();
  });

  function handleFeedAction(e, renderAfter) {
    const save = e.target.closest('[data-save]');
    const follow = e.target.closest('[data-follow-name]');
    if (save) {
      const id = save.dataset.save;
      if (state.bookmarks.has(id)) state.bookmarks.delete(id);
      else state.bookmarks.add(id);
      localStorage.setItem('govsignal:bookmarks',JSON.stringify([...state.bookmarks]));
      renderAfter();
    }
    if (follow) addWatch(follow.dataset.followName,follow.dataset.followTicker);
  }
  els.feed.addEventListener('click',e => handleFeedAction(e,renderFeed));
  $('watchlistFeed').addEventListener('click',e => handleFeedAction(e,renderWatchlist));

  $('watchlistForm').addEventListener('submit',e => {
    e.preventDefault();
    const value = $('watchInput').value.trim();
    if (!value) return;
    if (/^[A-Z][A-Z0-9.-]{0,9}$/.test(value.toUpperCase())) addWatch(value.toUpperCase(),value.toUpperCase());
    else addWatch(value,'');
    $('watchInput').value = '';
  });

  $('watchlistList').addEventListener('click',e => {
    const btn = e.target.closest('[data-remove-watch]');
    if (!btn) return;
    state.watchlist.splice(Number(btn.dataset.removeWatch),1);
    saveWatchlist();
    renderWatchlist();
  });

  $('alertSectorOptions').addEventListener('change',e => {
    const input = e.target.closest('[data-alert-category]');
    if (!input) return;
    if (input.checked && !state.alertPrefs.includes(input.dataset.alertCategory)) state.alertPrefs.push(input.dataset.alertCategory);
    if (!input.checked) state.alertPrefs = state.alertPrefs.filter(x => x !== input.dataset.alertCategory);
    localStorage.setItem('govsignal:alertPrefs',JSON.stringify(state.alertPrefs));
    $('alertPreferenceNote').textContent = 'Saved on this device: ' + state.alertPrefs.length + ' sector preferences selected. Personalised server-side push filtering by these selections is not yet connected.';
  });

  if ('serviceWorker' in navigator) {
    window.addEventListener('load',() => navigator.serviceWorker.register('/sw.js').catch(() => {}));
  }
  renderAlertOptions();
  renderWatchlist();
  loadFeed();
  loadSources();
})();
 + esc(s.ticker) + (s.exchange ? ' · ' + esc(s.exchange) : '') + '</span><span class="ticker-qualifier">AI ticker match · verify issuer</span>'
          : '<span class="stock-ticker unverified">Ticker not verified</span>';
        const listing = s.listing_status && s.listing_status !== 'unknown'
          ? pretty(s.listing_status)
          : 'Listing status unknown';
        const direction = s.direction || 'unclear';
        const confidence = Math.round(Math.max(0,Math.min(1,Number(s.confidence || 0))) * 100);
        return '<div class="stock-impact-row">'
          + '<div class="stock-impact-top"><div class="stock-company"><strong>' + esc(s.company) + '</strong><div>'
          + tickerLine
          + '<span class="stock-relationship">' + esc(relationshipLabel[s.relationship] || 'Related company')
          + ' · ' + esc(listing) + '</span></div></div>'
          + '<span class="stock-direction ' + esc(direction) + '">' + esc(directionLabel[direction] || 'Direction unclear') + '</span></div>'
          + '<p><b>Why it could matter:</b> ' + esc(s.mechanism || 'No specific financial transmission channel was established.') + '</p>'
          + '<small class="stock-evidence">' + esc(evidenceLabel[s.evidence_basis] || 'Evidence not classified')
          + ' · Link confidence ' + confidence + '%</small></div>';
      }).join('');
    }

    const summary = item.market_impact_summary
      ? '<p class="market-summary">' + esc(item.market_impact_summary) + '</p>'
      : '';
    const driverHtml = drivers.length
      ? '<div class="market-drivers"><strong>What could move expectations</strong><ul>'
        + drivers.map(x => '<li>' + esc(x) + '</li>').join('')
        + '</ul></div>'
      : '';
    return '<details class="market-impact-panel" open><summary><span>STOCKS &amp; MARKET IMPACT</span><span class="market-panel-toggle">View analysis</span></summary>'
      + '<div class="market-impact-content">' + stockHtml + summary + driverHtml
      + '<p class="market-caveat">These are potential business-impact pathways, not share-price forecasts or buy/sell instructions. Actual market reactions depend on expectations, valuation, funding, competition and other news.</p>'
      + '</div></details>';
  }

  function card(item) {
    const score = Number(item.impact_score || 0);
    const level = score >= 8 ? 'high' : score >= 5 ? 'mid' : 'low';
    const event = item.event_type || '';
    const stocks = stockRows(item);
    const tags = [
      event && '<span class="tag ' + (isApproval(item) ? 'positive' : isNegative(item) ? 'negative' : '') + '">' + esc(pretty(event)) + '</span>',
      item.decision_status && '<span class="tag">' + esc(pretty(item.decision_status)) + '</span>',
      item.sector && '<span class="tag">' + esc(item.sector) + '</span>',
      ...stocks.filter(s => s.ticker).slice(0,2).map(s => '<span class="tag ticker">$' + esc(s.ticker) + '</span>')
    ].filter(Boolean).join('');
    const saved = state.bookmarks.has(item.id);
    return '<article class="signal-card"><div class="card-head"><div class="card-main"><div class="source">'
      + esc(item.acronym || item.agency || 'Official source') + ' · ' + esc(item.country || '')
      + '</div><a class="headline" target="_blank" rel="noopener noreferrer" href="'
      + esc(item.canonical_url || '#') + '">' + esc(item.title)
      + '</a></div><div class="score ' + level + '"><b>' + score + '</b><small>CATALYST</small></div></div>'
      + (item.summary ? '<p class="summary">' + esc(item.summary) + '</p>' : '')
      + (item.why_it_matters ? '<p class="why">' + esc(item.why_it_matters) + '</p>' : '')
      + marketImpact(item)
      + '<div class="card-foot"><div class="tags">' + tags + '</div><div class="foot-right"><time title="'
      + esc(dateText(item.published_at)) + '">' + esc(relativeDate(item.published_at))
      + '</time><div class="card-actions">' + followButton(item)
      + '<button class="save ' + (saved ? 'saved' : '') + '" data-save="' + esc(item.id) + '">'
      + (saved ? '★ Saved' : '☆ Save') + '</button></div></div></div></article>';
  }

  function fillFilters() {
    const old = els.country.value;
    const countries = [...new Set(state.items.map(x => x.country).filter(Boolean))].sort();
    els.country.innerHTML = '<option value="">All countries</option>'
      + countries.map(x => '<option value="' + esc(x) + '">' + esc(x) + '</option>').join('');
    els.country.value = old;
  }

  function renderMetrics() {
    $('metricTotal').textContent = state.items.length.toLocaleString();
    $('metricHigh').textContent = state.items.filter(x => Number(x.impact_score || 0) >= 8).length.toLocaleString();
    $('metricCountries').textContent = new Set(state.items.map(x => x.country_code || x.country).filter(Boolean)).size.toLocaleString();
    $('metricApprovals').textContent = state.items.filter(isApproval).length.toLocaleString();
  }

  function renderFeed() {
    const rows = filtered();
    $('resultCount').textContent = rows.length + ' publication' + (rows.length === 1 ? '' : 's');
    els.feed.innerHTML = rows.map(card).join('');
    els.empty.classList.toggle('hidden', rows.length > 0);
  }

  function saveWatchlist() {
    localStorage.setItem('govsignal:watchlist', JSON.stringify(state.watchlist));
  }

  function addWatch(name, ticker) {
    name = String(name || '').trim();
    ticker = String(ticker || '').trim().toUpperCase().replace(/^\$/,'');
    if (!name && !ticker) return;
    if (!name) name = ticker;
    const exists = state.watchlist.some(w =>
      (ticker && w.ticker && w.ticker === ticker) || w.name.toLowerCase() === name.toLowerCase()
    );
    if (exists) return;
    state.watchlist.push({name,ticker,addedAt:new Date().toISOString()});
    saveWatchlist();
    renderWatchlist();
  }

  function renderWatchlist() {
    const list = $('watchlistList');
    list.innerHTML = state.watchlist.map((w,i) =>
      '<div class="watch-item"><div class="watch-symbol">' + esc((w.ticker || w.name).slice(0,4).toUpperCase())
      + '</div><div class="watch-info"><strong>' + esc(w.name) + '</strong><small>'
      + (w.ticker ? '$' + esc(w.ticker) + ' · ' : '') + 'Saved on this device</small></div>'
      + '<button class="remove-watch" data-remove-watch="' + i + '">Remove</button></div>'
    ).join('');
    const matches = state.items.filter(item => state.watchlist.some(w => {
      const stocks = stockRows(item);
      const tickers = [...array(item.tickers), ...stocks.map(s => s.ticker)].filter(Boolean).map(x => String(x).toLowerCase());
      const companies = [...array(item.companies), ...stocks.map(s => s.company)].filter(Boolean).map(x => String(x).toLowerCase());
      return (w.ticker && tickers.includes(w.ticker.toLowerCase()))
        || companies.some(x => x === w.name.toLowerCase() || x.includes(w.name.toLowerCase()) || w.name.toLowerCase().includes(x));
    })).sort((a,b) => new Date(b.published_at || 0) - new Date(a.published_at || 0));
    $('watchlistFeed').innerHTML = matches.map(card).join('');
    $('watchlistEmpty').classList.toggle('hidden', matches.length > 0);
  }

  function renderAlertOptions() {
    $('alertSectorOptions').innerHTML = categories.map(c =>
      '<label class="alert-option"><input type="checkbox" data-alert-category="' + c.id + '" '
      + (state.alertPrefs.includes(c.id) ? 'checked' : '')
      + '><span><strong>' + c.name + '</strong><small>' + c.detail + '</small></span></label>'
    ).join('');
  }

  function renderAccount() {
    const automatic = state.sources.filter(s => s.enabled && s.adapter !== 'manual_review').length;
    const manual = state.sources.filter(s => !s.enabled || s.adapter === 'manual_review').length;
    $('automatedSourceCount').textContent = automatic.toLocaleString();
    $('manualSourceCount').textContent = manual.toLocaleString();
  }

  function setTab(tab) {
    state.activeTab = tab;
    document.querySelectorAll('.nav-item').forEach(btn => {
      const active = btn.dataset.tab === tab;
      btn.classList.toggle('active', active);
      if (active) btn.setAttribute('aria-current','page');
      else btn.removeAttribute('aria-current');
    });
    $('feedView').classList.toggle('hidden', !['feed','search'].includes(tab));
    $('watchlistView').classList.toggle('hidden', tab !== 'watchlist');
    $('alertsView').classList.toggle('hidden', tab !== 'alerts');
    $('accountView').classList.toggle('hidden', tab !== 'account');
    $('feedHeading').innerHTML = tab === 'search' ? 'Search <span>intelligence</span>' : 'Latest official <span>signals</span>';
    if (tab === 'search') setTimeout(() => els.search.focus(), 30);
    window.scrollTo({top:0,behavior:'smooth'});
  }

  async function loadFeed() {
    els.loading.classList.remove('hidden');
    els.notice.classList.add('hidden');
    if (!config.supabaseUrl || !config.supabaseAnonKey) {
      els.loading.classList.add('hidden');
      els.notice.textContent = 'Database connection is not configured. Add the public Supabase URL and publishable/anon key to the Render build environment, then redeploy.';
      els.notice.classList.remove('hidden');
      return;
    }
    const root = config.supabaseUrl.replace(/\/$/,'');
    try {
      const fields = 'id,title,canonical_url,summary,published_at,country,country_code,agency,acronym,sector,product_type,event_type,decision_status,sentiment,impact_score,why_it_matters,assets_affected,companies,tickers,market_impact_summary,market_move_drivers,stock_implications,market_analysis_status,market_analysis_error,is_investment_relevant,analysis_status';
      const url = root + '/rest/v1/intelligence_items?select=' + fields
        + '&analysis_status=eq.complete&order=published_at.desc.nullslast&limit=500';
      const res = await fetch(url,{headers:{apikey:config.supabaseAnonKey},cache:'no-store'});
      if (!res.ok) throw new Error('Supabase returned HTTP ' + res.status);
      state.items = await res.json();
      fillFilters();
      renderMetrics();
      $('lastUpdated').textContent = 'Updated ' + new Date().toLocaleTimeString();
      $('updatedClock').textContent = 'Updated ' + new Date().toLocaleTimeString();
    } catch(e) {
      els.notice.textContent = 'Could not load the feed: ' + e.message + '. Check the network connection and public database permissions.';
      els.notice.classList.remove('hidden');
    } finally {
      els.loading.classList.add('hidden');
      renderFeed();
      renderWatchlist();
    }
  }

  async function loadSources() {
    if (!config.supabaseUrl || !config.supabaseAnonKey) return;
    try {
      const root = config.supabaseUrl.replace(/\/$/,'');
      const res = await fetch(root + '/rest/v1/source_registry?select=id,enabled,adapter&limit=500',
        {headers:{apikey:config.supabaseAnonKey},cache:'no-store'});
      if (res.ok) {
        state.sources = await res.json();
        renderAccount();
      }
    } catch (_) {}
  }

  document.querySelectorAll('.nav-item,[data-tab="account"].icon-button').forEach(btn =>
    btn.addEventListener('click', () => setTab(btn.dataset.tab))
  );
  document.querySelectorAll('.chip').forEach(btn => btn.addEventListener('click', () => {
    state.quick = btn.dataset.quick || '';
    document.querySelectorAll('.chip').forEach(x => x.classList.toggle('active', x === btn));
    renderFeed();
  }));
  [els.search,els.country,els.sector,els.event,els.sort].forEach(el => el.addEventListener('input',renderFeed));
  $('refreshBtn').addEventListener('click',loadFeed);
  $('clearFiltersBtn').addEventListener('click',() => {
    els.search.value = '';
    els.country.value = '';
    els.sector.value = '';
    els.event.value = '';
    els.sort.value = 'newest';
    state.quick = '';
    document.querySelectorAll('.chip').forEach((x,i) => x.classList.toggle('active',i === 0));
    renderFeed();
  });

  function handleFeedAction(e, renderAfter) {
    const save = e.target.closest('[data-save]');
    const follow = e.target.closest('[data-follow-name]');
    if (save) {
      const id = save.dataset.save;
      if (state.bookmarks.has(id)) state.bookmarks.delete(id);
      else state.bookmarks.add(id);
      localStorage.setItem('govsignal:bookmarks',JSON.stringify([...state.bookmarks]));
      renderAfter();
    }
    if (follow) addWatch(follow.dataset.followName,follow.dataset.followTicker);
  }
  els.feed.addEventListener('click',e => handleFeedAction(e,renderFeed));
  $('watchlistFeed').addEventListener('click',e => handleFeedAction(e,renderWatchlist));

  $('watchlistForm').addEventListener('submit',e => {
    e.preventDefault();
    const value = $('watchInput').value.trim();
    if (!value) return;
    if (/^[A-Z][A-Z0-9.-]{0,9}$/.test(value.toUpperCase())) addWatch(value.toUpperCase(),value.toUpperCase());
    else addWatch(value,'');
    $('watchInput').value = '';
  });

  $('watchlistList').addEventListener('click',e => {
    const btn = e.target.closest('[data-remove-watch]');
    if (!btn) return;
    state.watchlist.splice(Number(btn.dataset.removeWatch),1);
    saveWatchlist();
    renderWatchlist();
  });

  $('alertSectorOptions').addEventListener('change',e => {
    const input = e.target.closest('[data-alert-category]');
    if (!input) return;
    if (input.checked && !state.alertPrefs.includes(input.dataset.alertCategory)) state.alertPrefs.push(input.dataset.alertCategory);
    if (!input.checked) state.alertPrefs = state.alertPrefs.filter(x => x !== input.dataset.alertCategory);
    localStorage.setItem('govsignal:alertPrefs',JSON.stringify(state.alertPrefs));
    $('alertPreferenceNote').textContent = 'Saved on this device: ' + state.alertPrefs.length + ' sector preferences selected. Personalised server-side push filtering by these selections is not yet connected.';
  });

  if ('serviceWorker' in navigator) {
    window.addEventListener('load',() => navigator.serviceWorker.register('/sw.js').catch(() => {}));
  }
  renderAlertOptions();
  renderWatchlist();
  loadFeed();
  loadSources();
})();
 + esc(s.ticker) + (s.exchange ? ' · ' + esc(s.exchange) : '') + '</span><span class="ticker-qualifier">AI ticker match · verify issuer</span>'
          : '<span class="stock-ticker unverified">Ticker not verified</span>';
        const listing = s.listing_status && s.listing_status !== 'unknown'
          ? pretty(s.listing_status)
          : 'Listing status unknown';
        const direction = s.direction || 'unclear';
        const confidence = Math.round(Math.max(0,Math.min(1,Number(s.confidence || 0))) * 100);
        return '<div class="stock-impact-row">'
          + '<div class="stock-impact-top"><div class="stock-company"><strong>' + esc(s.company) + '</strong><div>'
          + tickerLine
          + '<span class="stock-relationship">' + esc(relationshipLabel[s.relationship] || 'Related company')
          + ' · ' + esc(listing) + '</span></div></div>'
          + '<span class="stock-direction ' + esc(direction) + '">' + esc(directionLabel[direction] || 'Direction unclear') + '</span></div>'
          + '<p><b>Why it could matter:</b> ' + esc(s.mechanism || 'No specific financial transmission channel was established.') + '</p>'
          + '<small class="stock-evidence">' + esc(evidenceLabel[s.evidence_basis] || 'Evidence not classified')
          + ' · Link confidence ' + confidence + '%</small></div>';
      }).join('');
    }

    const summary = item.market_impact_summary
      ? '<p class="market-summary">' + esc(item.market_impact_summary) + '</p>'
      : '';
    const driverHtml = drivers.length
      ? '<div class="market-drivers"><strong>What could move expectations</strong><ul>'
        + drivers.map(x => '<li>' + esc(x) + '</li>').join('')
        + '</ul></div>'
      : '';
    return '<details class="market-impact-panel" open><summary><span>STOCKS &amp; MARKET IMPACT</span><span class="market-panel-toggle">View analysis</span></summary>'
      + '<div class="market-impact-content">' + stockHtml + summary + driverHtml
      + '<p class="market-caveat">These are potential business-impact pathways, not share-price forecasts or buy/sell instructions. Actual market reactions depend on expectations, valuation, funding, competition and other news.</p>'
      + '</div></details>';
  }

  function card(item) {
    const score = Number(item.impact_score || 0);
    const level = score >= 8 ? 'high' : score >= 5 ? 'mid' : 'low';
    const event = item.event_type || '';
    const stocks = stockRows(item);
    const tags = [
      event && '<span class="tag ' + (isApproval(item) ? 'positive' : isNegative(item) ? 'negative' : '') + '">' + esc(pretty(event)) + '</span>',
      item.decision_status && '<span class="tag">' + esc(pretty(item.decision_status)) + '</span>',
      item.sector && '<span class="tag">' + esc(item.sector) + '</span>',
      ...stocks.filter(s => s.ticker).slice(0,2).map(s => '<span class="tag ticker">$' + esc(s.ticker) + '</span>')
    ].filter(Boolean).join('');
    const saved = state.bookmarks.has(item.id);
    return '<article class="signal-card"><div class="card-head"><div class="card-main"><div class="source">'
      + esc(item.acronym || item.agency || 'Official source') + ' · ' + esc(item.country || '')
      + '</div><a class="headline" target="_blank" rel="noopener noreferrer" href="'
      + esc(item.canonical_url || '#') + '">' + esc(item.title)
      + '</a></div><div class="score ' + level + '"><b>' + score + '</b><small>CATALYST</small></div></div>'
      + (item.summary ? '<p class="summary">' + esc(item.summary) + '</p>' : '')
      + (item.why_it_matters ? '<p class="why">' + esc(item.why_it_matters) + '</p>' : '')
      + marketImpact(item)
      + '<div class="card-foot"><div class="tags">' + tags + '</div><div class="foot-right"><time title="'
      + esc(dateText(item.published_at)) + '">' + esc(relativeDate(item.published_at))
      + '</time><div class="card-actions">' + followButton(item)
      + '<button class="save ' + (saved ? 'saved' : '') + '" data-save="' + esc(item.id) + '">'
      + (saved ? '★ Saved' : '☆ Save') + '</button></div></div></div></article>';
  }

  function fillFilters() {
    const old = els.country.value;
    const countries = [...new Set(state.items.map(x => x.country).filter(Boolean))].sort();
    els.country.innerHTML = '<option value="">All countries</option>'
      + countries.map(x => '<option value="' + esc(x) + '">' + esc(x) + '</option>').join('');
    els.country.value = old;
  }

  function renderMetrics() {
    $('metricTotal').textContent = state.items.length.toLocaleString();
    $('metricHigh').textContent = state.items.filter(x => Number(x.impact_score || 0) >= 8).length.toLocaleString();
    $('metricCountries').textContent = new Set(state.items.map(x => x.country_code || x.country).filter(Boolean)).size.toLocaleString();
    $('metricApprovals').textContent = state.items.filter(isApproval).length.toLocaleString();
  }

  function renderFeed() {
    const rows = filtered();
    $('resultCount').textContent = rows.length + ' publication' + (rows.length === 1 ? '' : 's');
    els.feed.innerHTML = rows.map(card).join('');
    els.empty.classList.toggle('hidden', rows.length > 0);
  }

  function saveWatchlist() {
    localStorage.setItem('govsignal:watchlist', JSON.stringify(state.watchlist));
  }

  function addWatch(name, ticker) {
    name = String(name || '').trim();
    ticker = String(ticker || '').trim().toUpperCase().replace(/^\$/,'');
    if (!name && !ticker) return;
    if (!name) name = ticker;
    const exists = state.watchlist.some(w =>
      (ticker && w.ticker && w.ticker === ticker) || w.name.toLowerCase() === name.toLowerCase()
    );
    if (exists) return;
    state.watchlist.push({name,ticker,addedAt:new Date().toISOString()});
    saveWatchlist();
    renderWatchlist();
  }

  function renderWatchlist() {
    const list = $('watchlistList');
    list.innerHTML = state.watchlist.map((w,i) =>
      '<div class="watch-item"><div class="watch-symbol">' + esc((w.ticker || w.name).slice(0,4).toUpperCase())
      + '</div><div class="watch-info"><strong>' + esc(w.name) + '</strong><small>'
      + (w.ticker ? '$' + esc(w.ticker) + ' · ' : '') + 'Saved on this device</small></div>'
      + '<button class="remove-watch" data-remove-watch="' + i + '">Remove</button></div>'
    ).join('');
    const matches = state.items.filter(item => state.watchlist.some(w => {
      const stocks = stockRows(item);
      const tickers = [...array(item.tickers), ...stocks.map(s => s.ticker)].filter(Boolean).map(x => String(x).toLowerCase());
      const companies = [...array(item.companies), ...stocks.map(s => s.company)].filter(Boolean).map(x => String(x).toLowerCase());
      return (w.ticker && tickers.includes(w.ticker.toLowerCase()))
        || companies.some(x => x === w.name.toLowerCase() || x.includes(w.name.toLowerCase()) || w.name.toLowerCase().includes(x));
    })).sort((a,b) => new Date(b.published_at || 0) - new Date(a.published_at || 0));
    $('watchlistFeed').innerHTML = matches.map(card).join('');
    $('watchlistEmpty').classList.toggle('hidden', matches.length > 0);
  }

  function renderAlertOptions() {
    $('alertSectorOptions').innerHTML = categories.map(c =>
      '<label class="alert-option"><input type="checkbox" data-alert-category="' + c.id + '" '
      + (state.alertPrefs.includes(c.id) ? 'checked' : '')
      + '><span><strong>' + c.name + '</strong><small>' + c.detail + '</small></span></label>'
    ).join('');
  }

  function renderAccount() {
    const automatic = state.sources.filter(s => s.enabled && s.adapter !== 'manual_review').length;
    const manual = state.sources.filter(s => !s.enabled || s.adapter === 'manual_review').length;
    $('automatedSourceCount').textContent = automatic.toLocaleString();
    $('manualSourceCount').textContent = manual.toLocaleString();
  }

  function setTab(tab) {
    state.activeTab = tab;
    document.querySelectorAll('.nav-item').forEach(btn => {
      const active = btn.dataset.tab === tab;
      btn.classList.toggle('active', active);
      if (active) btn.setAttribute('aria-current','page');
      else btn.removeAttribute('aria-current');
    });
    $('feedView').classList.toggle('hidden', !['feed','search'].includes(tab));
    $('watchlistView').classList.toggle('hidden', tab !== 'watchlist');
    $('alertsView').classList.toggle('hidden', tab !== 'alerts');
    $('accountView').classList.toggle('hidden', tab !== 'account');
    $('feedHeading').innerHTML = tab === 'search' ? 'Search <span>intelligence</span>' : 'Latest official <span>signals</span>';
    if (tab === 'search') setTimeout(() => els.search.focus(), 30);
    window.scrollTo({top:0,behavior:'smooth'});
  }

  async function loadFeed() {
    els.loading.classList.remove('hidden');
    els.notice.classList.add('hidden');
    if (!config.supabaseUrl || !config.supabaseAnonKey) {
      els.loading.classList.add('hidden');
      els.notice.textContent = 'Database connection is not configured. Add the public Supabase URL and publishable/anon key to the Render build environment, then redeploy.';
      els.notice.classList.remove('hidden');
      return;
    }
    const root = config.supabaseUrl.replace(/\/$/,'');
    try {
      const fields = 'id,title,canonical_url,summary,published_at,country,country_code,agency,acronym,sector,product_type,event_type,decision_status,sentiment,impact_score,why_it_matters,assets_affected,companies,tickers,market_impact_summary,market_move_drivers,stock_implications,market_analysis_status,market_analysis_error,is_investment_relevant,analysis_status';
      const url = root + '/rest/v1/intelligence_items?select=' + fields
        + '&analysis_status=eq.complete&order=published_at.desc.nullslast&limit=500';
      const res = await fetch(url,{headers:{apikey:config.supabaseAnonKey},cache:'no-store'});
      if (!res.ok) throw new Error('Supabase returned HTTP ' + res.status);
      state.items = await res.json();
      fillFilters();
      renderMetrics();
      $('lastUpdated').textContent = 'Updated ' + new Date().toLocaleTimeString();
      $('updatedClock').textContent = 'Updated ' + new Date().toLocaleTimeString();
    } catch(e) {
      els.notice.textContent = 'Could not load the feed: ' + e.message + '. Check the network connection and public database permissions.';
      els.notice.classList.remove('hidden');
    } finally {
      els.loading.classList.add('hidden');
      renderFeed();
      renderWatchlist();
    }
  }

  async function loadSources() {
    if (!config.supabaseUrl || !config.supabaseAnonKey) return;
    try {
      const root = config.supabaseUrl.replace(/\/$/,'');
      const res = await fetch(root + '/rest/v1/source_registry?select=id,enabled,adapter&limit=500',
        {headers:{apikey:config.supabaseAnonKey},cache:'no-store'});
      if (res.ok) {
        state.sources = await res.json();
        renderAccount();
      }
    } catch (_) {}
  }

  document.querySelectorAll('.nav-item,[data-tab="account"].icon-button').forEach(btn =>
    btn.addEventListener('click', () => setTab(btn.dataset.tab))
  );
  document.querySelectorAll('.chip').forEach(btn => btn.addEventListener('click', () => {
    state.quick = btn.dataset.quick || '';
    document.querySelectorAll('.chip').forEach(x => x.classList.toggle('active', x === btn));
    renderFeed();
  }));
  [els.search,els.country,els.sector,els.event,els.sort].forEach(el => el.addEventListener('input',renderFeed));
  $('refreshBtn').addEventListener('click',loadFeed);
  $('clearFiltersBtn').addEventListener('click',() => {
    els.search.value = '';
    els.country.value = '';
    els.sector.value = '';
    els.event.value = '';
    els.sort.value = 'newest';
    state.quick = '';
    document.querySelectorAll('.chip').forEach((x,i) => x.classList.toggle('active',i === 0));
    renderFeed();
  });

  function handleFeedAction(e, renderAfter) {
    const save = e.target.closest('[data-save]');
    const follow = e.target.closest('[data-follow-name]');
    if (save) {
      const id = save.dataset.save;
      if (state.bookmarks.has(id)) state.bookmarks.delete(id);
      else state.bookmarks.add(id);
      localStorage.setItem('govsignal:bookmarks',JSON.stringify([...state.bookmarks]));
      renderAfter();
    }
    if (follow) addWatch(follow.dataset.followName,follow.dataset.followTicker);
  }
  els.feed.addEventListener('click',e => handleFeedAction(e,renderFeed));
  $('watchlistFeed').addEventListener('click',e => handleFeedAction(e,renderWatchlist));

  $('watchlistForm').addEventListener('submit',e => {
    e.preventDefault();
    const value = $('watchInput').value.trim();
    if (!value) return;
    if (/^[A-Z][A-Z0-9.-]{0,9}$/.test(value.toUpperCase())) addWatch(value.toUpperCase(),value.toUpperCase());
    else addWatch(value,'');
    $('watchInput').value = '';
  });

  $('watchlistList').addEventListener('click',e => {
    const btn = e.target.closest('[data-remove-watch]');
    if (!btn) return;
    state.watchlist.splice(Number(btn.dataset.removeWatch),1);
    saveWatchlist();
    renderWatchlist();
  });

  $('alertSectorOptions').addEventListener('change',e => {
    const input = e.target.closest('[data-alert-category]');
    if (!input) return;
    if (input.checked && !state.alertPrefs.includes(input.dataset.alertCategory)) state.alertPrefs.push(input.dataset.alertCategory);
    if (!input.checked) state.alertPrefs = state.alertPrefs.filter(x => x !== input.dataset.alertCategory);
    localStorage.setItem('govsignal:alertPrefs',JSON.stringify(state.alertPrefs));
    $('alertPreferenceNote').textContent = 'Saved on this device: ' + state.alertPrefs.length + ' sector preferences selected. Personalised server-side push filtering by these selections is not yet connected.';
  });

  if ('serviceWorker' in navigator) {
    window.addEventListener('load',() => navigator.serviceWorker.register('/sw.js').catch(() => {}));
  }
  renderAlertOptions();
  renderWatchlist();
  loadFeed();
  loadSources();
})();
 + esc(s.ticker) + (s.exchange ? ' · ' + esc(s.exchange) : '') + '</span><span class="ticker-qualifier">AI ticker match · verify issuer</span>'
          : '<span class="stock-ticker unverified">Ticker not verified</span>';
        const listing = s.listing_status && s.listing_status !== 'unknown'
          ? pretty(s.listing_status)
          : 'Listing status unknown';
        const direction = s.direction || 'unclear';
        const confidence = Math.round(Math.max(0,Math.min(1,Number(s.confidence || 0))) * 100);
        return '<div class="stock-impact-row">'
          + '<div class="stock-impact-top"><div class="stock-company"><strong>' + esc(s.company) + '</strong><div>'
          + tickerLine
          + '<span class="stock-relationship">' + esc(relationshipLabel[s.relationship] || 'Related company')
          + ' · ' + esc(listing) + '</span></div></div>'
          + '<span class="stock-direction ' + esc(direction) + '">' + esc(directionLabel[direction] || 'Direction unclear') + '</span></div>'
          + '<p><b>Why it could matter:</b> ' + esc(s.mechanism || 'No specific financial transmission channel was established.') + '</p>'
          + '<small class="stock-evidence">' + esc(evidenceLabel[s.evidence_basis] || 'Evidence not classified')
          + ' · Link confidence ' + confidence + '%</small></div>';
      }).join('');
    }

    const summary = item.market_impact_summary
      ? '<p class="market-summary">' + esc(item.market_impact_summary) + '</p>'
      : '';
    const driverHtml = drivers.length
      ? '<div class="market-drivers"><strong>What could move expectations</strong><ul>'
        + drivers.map(x => '<li>' + esc(x) + '</li>').join('')
        + '</ul></div>'
      : '';
    return '<details class="market-impact-panel" open><summary><span>STOCKS &amp; MARKET IMPACT</span><span class="market-panel-toggle">View analysis</span></summary>'
      + '<div class="market-impact-content">' + stockHtml + summary + driverHtml
      + '<p class="market-caveat">These are potential business-impact pathways, not share-price forecasts or buy/sell instructions. Actual market reactions depend on expectations, valuation, funding, competition and other news.</p>'
      + '</div></details>';
  }

  function card(item) {
    const score = Number(item.impact_score || 0);
    const level = score >= 8 ? 'high' : score >= 5 ? 'mid' : 'low';
    const event = item.event_type || '';
    const stocks = stockRows(item);
    const tags = [
      event && '<span class="tag ' + (isApproval(item) ? 'positive' : isNegative(item) ? 'negative' : '') + '">' + esc(pretty(event)) + '</span>',
      item.decision_status && '<span class="tag">' + esc(pretty(item.decision_status)) + '</span>',
      item.sector && '<span class="tag">' + esc(item.sector) + '</span>',
      ...stocks.filter(s => s.ticker).slice(0,2).map(s => '<span class="tag ticker">$' + esc(s.ticker) + '</span>')
    ].filter(Boolean).join('');
    const saved = state.bookmarks.has(item.id);
    return '<article class="signal-card"><div class="card-head"><div class="card-main"><div class="source">'
      + esc(item.acronym || item.agency || 'Official source') + ' · ' + esc(item.country || '')
      + '</div><a class="headline" target="_blank" rel="noopener noreferrer" href="'
      + esc(item.canonical_url || '#') + '">' + esc(item.title)
      + '</a></div><div class="score ' + level + '"><b>' + score + '</b><small>CATALYST</small></div></div>'
      + (item.summary ? '<p class="summary">' + esc(item.summary) + '</p>' : '')
      + (item.why_it_matters ? '<p class="why">' + esc(item.why_it_matters) + '</p>' : '')
      + marketImpact(item)
      + '<div class="card-foot"><div class="tags">' + tags + '</div><div class="foot-right"><time title="'
      + esc(dateText(item.published_at)) + '">' + esc(relativeDate(item.published_at))
      + '</time><div class="card-actions">' + followButton(item)
      + '<button class="save ' + (saved ? 'saved' : '') + '" data-save="' + esc(item.id) + '">'
      + (saved ? '★ Saved' : '☆ Save') + '</button></div></div></div></article>';
  }

  function fillFilters() {
    const old = els.country.value;
    const countries = [...new Set(state.items.map(x => x.country).filter(Boolean))].sort();
    els.country.innerHTML = '<option value="">All countries</option>'
      + countries.map(x => '<option value="' + esc(x) + '">' + esc(x) + '</option>').join('');
    els.country.value = old;
  }

  function renderMetrics() {
    $('metricTotal').textContent = state.items.length.toLocaleString();
    $('metricHigh').textContent = state.items.filter(x => Number(x.impact_score || 0) >= 8).length.toLocaleString();
    $('metricCountries').textContent = new Set(state.items.map(x => x.country_code || x.country).filter(Boolean)).size.toLocaleString();
    $('metricApprovals').textContent = state.items.filter(isApproval).length.toLocaleString();
  }

  function renderFeed() {
    const rows = filtered();
    $('resultCount').textContent = rows.length + ' publication' + (rows.length === 1 ? '' : 's');
    els.feed.innerHTML = rows.map(card).join('');
    els.empty.classList.toggle('hidden', rows.length > 0);
  }

  function saveWatchlist() {
    localStorage.setItem('govsignal:watchlist', JSON.stringify(state.watchlist));
  }

  function addWatch(name, ticker) {
    name = String(name || '').trim();
    ticker = String(ticker || '').trim().toUpperCase().replace(/^\$/,'');
    if (!name && !ticker) return;
    if (!name) name = ticker;
    const exists = state.watchlist.some(w =>
      (ticker && w.ticker && w.ticker === ticker) || w.name.toLowerCase() === name.toLowerCase()
    );
    if (exists) return;
    state.watchlist.push({name,ticker,addedAt:new Date().toISOString()});
    saveWatchlist();
    renderWatchlist();
  }

  function renderWatchlist() {
    const list = $('watchlistList');
    list.innerHTML = state.watchlist.map((w,i) =>
      '<div class="watch-item"><div class="watch-symbol">' + esc((w.ticker || w.name).slice(0,4).toUpperCase())
      + '</div><div class="watch-info"><strong>' + esc(w.name) + '</strong><small>'
      + (w.ticker ? '$' + esc(w.ticker) + ' · ' : '') + 'Saved on this device</small></div>'
      + '<button class="remove-watch" data-remove-watch="' + i + '">Remove</button></div>'
    ).join('');
    const matches = state.items.filter(item => state.watchlist.some(w => {
      const stocks = stockRows(item);
      const tickers = [...array(item.tickers), ...stocks.map(s => s.ticker)].filter(Boolean).map(x => String(x).toLowerCase());
      const companies = [...array(item.companies), ...stocks.map(s => s.company)].filter(Boolean).map(x => String(x).toLowerCase());
      return (w.ticker && tickers.includes(w.ticker.toLowerCase()))
        || companies.some(x => x === w.name.toLowerCase() || x.includes(w.name.toLowerCase()) || w.name.toLowerCase().includes(x));
    })).sort((a,b) => new Date(b.published_at || 0) - new Date(a.published_at || 0));
    $('watchlistFeed').innerHTML = matches.map(card).join('');
    $('watchlistEmpty').classList.toggle('hidden', matches.length > 0);
  }

  function renderAlertOptions() {
    $('alertSectorOptions').innerHTML = categories.map(c =>
      '<label class="alert-option"><input type="checkbox" data-alert-category="' + c.id + '" '
      + (state.alertPrefs.includes(c.id) ? 'checked' : '')
      + '><span><strong>' + c.name + '</strong><small>' + c.detail + '</small></span></label>'
    ).join('');
  }

  function renderAccount() {
    const automatic = state.sources.filter(s => s.enabled && s.adapter !== 'manual_review').length;
    const manual = state.sources.filter(s => !s.enabled || s.adapter === 'manual_review').length;
    $('automatedSourceCount').textContent = automatic.toLocaleString();
    $('manualSourceCount').textContent = manual.toLocaleString();
  }

  function setTab(tab) {
    state.activeTab = tab;
    document.querySelectorAll('.nav-item').forEach(btn => {
      const active = btn.dataset.tab === tab;
      btn.classList.toggle('active', active);
      if (active) btn.setAttribute('aria-current','page');
      else btn.removeAttribute('aria-current');
    });
    $('feedView').classList.toggle('hidden', !['feed','search'].includes(tab));
    $('watchlistView').classList.toggle('hidden', tab !== 'watchlist');
    $('alertsView').classList.toggle('hidden', tab !== 'alerts');
    $('accountView').classList.toggle('hidden', tab !== 'account');
    $('feedHeading').innerHTML = tab === 'search' ? 'Search <span>intelligence</span>' : 'Latest official <span>signals</span>';
    if (tab === 'search') setTimeout(() => els.search.focus(), 30);
    window.scrollTo({top:0,behavior:'smooth'});
  }

  async function loadFeed() {
    els.loading.classList.remove('hidden');
    els.notice.classList.add('hidden');
    if (!config.supabaseUrl || !config.supabaseAnonKey) {
      els.loading.classList.add('hidden');
      els.notice.textContent = 'Database connection is not configured. Add the public Supabase URL and publishable/anon key to the Render build environment, then redeploy.';
      els.notice.classList.remove('hidden');
      return;
    }
    const root = config.supabaseUrl.replace(/\/$/,'');
    try {
      const fields = 'id,title,canonical_url,summary,published_at,country,country_code,agency,acronym,sector,product_type,event_type,decision_status,sentiment,impact_score,why_it_matters,assets_affected,companies,tickers,market_impact_summary,market_move_drivers,stock_implications,market_analysis_status,market_analysis_error,is_investment_relevant,analysis_status';
      const url = root + '/rest/v1/intelligence_items?select=' + fields
        + '&analysis_status=eq.complete&order=published_at.desc.nullslast&limit=500';
      const res = await fetch(url,{headers:{apikey:config.supabaseAnonKey},cache:'no-store'});
      if (!res.ok) throw new Error('Supabase returned HTTP ' + res.status);
      state.items = await res.json();
      fillFilters();
      renderMetrics();
      $('lastUpdated').textContent = 'Updated ' + new Date().toLocaleTimeString();
      $('updatedClock').textContent = 'Updated ' + new Date().toLocaleTimeString();
    } catch(e) {
      els.notice.textContent = 'Could not load the feed: ' + e.message + '. Check the network connection and public database permissions.';
      els.notice.classList.remove('hidden');
    } finally {
      els.loading.classList.add('hidden');
      renderFeed();
      renderWatchlist();
    }
  }

  async function loadSources() {
    if (!config.supabaseUrl || !config.supabaseAnonKey) return;
    try {
      const root = config.supabaseUrl.replace(/\/$/,'');
      const res = await fetch(root + '/rest/v1/source_registry?select=id,enabled,adapter&limit=500',
        {headers:{apikey:config.supabaseAnonKey},cache:'no-store'});
      if (res.ok) {
        state.sources = await res.json();
        renderAccount();
      }
    } catch (_) {}
  }

  document.querySelectorAll('.nav-item,[data-tab="account"].icon-button').forEach(btn =>
    btn.addEventListener('click', () => setTab(btn.dataset.tab))
  );
  document.querySelectorAll('.chip').forEach(btn => btn.addEventListener('click', () => {
    state.quick = btn.dataset.quick || '';
    document.querySelectorAll('.chip').forEach(x => x.classList.toggle('active', x === btn));
    renderFeed();
  }));
  [els.search,els.country,els.sector,els.event,els.sort].forEach(el => el.addEventListener('input',renderFeed));
  $('refreshBtn').addEventListener('click',loadFeed);
  $('clearFiltersBtn').addEventListener('click',() => {
    els.search.value = '';
    els.country.value = '';
    els.sector.value = '';
    els.event.value = '';
    els.sort.value = 'newest';
    state.quick = '';
    document.querySelectorAll('.chip').forEach((x,i) => x.classList.toggle('active',i === 0));
    renderFeed();
  });

  function handleFeedAction(e, renderAfter) {
    const save = e.target.closest('[data-save]');
    const follow = e.target.closest('[data-follow-name]');
    if (save) {
      const id = save.dataset.save;
      if (state.bookmarks.has(id)) state.bookmarks.delete(id);
      else state.bookmarks.add(id);
      localStorage.setItem('govsignal:bookmarks',JSON.stringify([...state.bookmarks]));
      renderAfter();
    }
    if (follow) addWatch(follow.dataset.followName,follow.dataset.followTicker);
  }
  els.feed.addEventListener('click',e => handleFeedAction(e,renderFeed));
  $('watchlistFeed').addEventListener('click',e => handleFeedAction(e,renderWatchlist));

  $('watchlistForm').addEventListener('submit',e => {
    e.preventDefault();
    const value = $('watchInput').value.trim();
    if (!value) return;
    if (/^[A-Z][A-Z0-9.-]{0,9}$/.test(value.toUpperCase())) addWatch(value.toUpperCase(),value.toUpperCase());
    else addWatch(value,'');
    $('watchInput').value = '';
  });

  $('watchlistList').addEventListener('click',e => {
    const btn = e.target.closest('[data-remove-watch]');
    if (!btn) return;
    state.watchlist.splice(Number(btn.dataset.removeWatch),1);
    saveWatchlist();
    renderWatchlist();
  });

  $('alertSectorOptions').addEventListener('change',e => {
    const input = e.target.closest('[data-alert-category]');
    if (!input) return;
    if (input.checked && !state.alertPrefs.includes(input.dataset.alertCategory)) state.alertPrefs.push(input.dataset.alertCategory);
    if (!input.checked) state.alertPrefs = state.alertPrefs.filter(x => x !== input.dataset.alertCategory);
    localStorage.setItem('govsignal:alertPrefs',JSON.stringify(state.alertPrefs));
    $('alertPreferenceNote').textContent = 'Saved on this device: ' + state.alertPrefs.length + ' sector preferences selected. Personalised server-side push filtering by these selections is not yet connected.';
  });

  if ('serviceWorker' in navigator) {
    window.addEventListener('load',() => navigator.serviceWorker.register('/sw.js').catch(() => {}));
  }
  renderAlertOptions();
  renderWatchlist();
  loadFeed();
  loadSources();
})();
