(() => {
  'use strict';

  const config = window.GOVSIGNAL_CONFIG || {};
  const state = {
    items: [],
    view: 'all',
    quick: '',
    bookmarks: new Set(JSON.parse(localStorage.getItem('govsignal:bookmarks') || '[]')),
    loading: false,
  };

  const $ = (id) => document.getElementById(id);
  const els = {
    loading: $('loadingState'), feed: $('feedList'), empty: $('emptyState'), notice: $('connectionNotice'),
    search: $('searchInput'), country: $('countryFilter'), sector: $('sectorFilter'), event: $('eventFilter'),
    sort: $('sortSelect'), resultCount: $('resultCount'), bookmarkCount: $('bookmarkCount'), lastUpdated: $('lastUpdated'),
  };

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  }
  function pretty(value) {
    return String(value || 'Other').replaceAll('_', ' ').replace(/\b\w/g, (c) => c.toUpperCase());
  }
  function formatDate(value) {
    if (!value) return 'Date unavailable';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return 'Date unavailable';
    return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(date);
  }
  function updateBookmarkCount() { els.bookmarkCount.textContent = state.bookmarks.size; }

  async function loadFeed() {
    state.loading = true;
    els.loading.classList.remove('hidden');
    els.notice.classList.add('hidden');
    els.feed.innerHTML = '';
    if (!config.supabaseUrl || !config.supabaseAnonKey) {
      els.loading.classList.add('hidden');
      els.notice.textContent = 'Database connection is not configured yet. Add NEXT_PUBLIC_SUPABASE_URL and NEXT_PUBLIC_SUPABASE_ANON_KEY to the Vercel project environment variables, then redeploy.';
      els.notice.classList.remove('hidden');
      state.items = [];
      render();
      return;
    }
    try {
      const endpoint = `${config.supabaseUrl.replace(/\/$/, '')}/rest/v1/intelligence_items?select=id,title,canonical_url,summary,published_at,country,country_code,agency,acronym,sector,product_type,event_type,decision_status,sentiment,impact_score,why_it_matters,assets_affected,companies,tickers,ai_confidence&order=published_at.desc.nullslast&limit=300`;
      const response = await fetch(endpoint, {
        headers: { apikey: config.supabaseAnonKey, Authorization: `Bearer ${config.supabaseAnonKey}` },
        cache: 'no-store',
      });
      if (!response.ok) throw new Error(`Supabase returned ${response.status}. Check the project URL, anon key and read-only SQL policies.`);
      state.items = await response.json();
      populateFilters();
      els.lastUpdated.textContent = `Updated ${new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`;
    } catch (error) {
      state.items = [];
      els.notice.textContent = `Could not load the database feed: ${error.message}`;
      els.notice.classList.remove('hidden');
    } finally {
      state.loading = false;
      els.loading.classList.add('hidden');
      render();
    }
  }

  function populateFilters() {
    const preserve = { country: els.country.value, sector: els.sector.value, event: els.event.value };
    const unique = (items, key) => [...new Set(items.map((item) => item[key]).filter(Boolean))].sort((a, b) => String(a).localeCompare(String(b)));
    const options = [
      [els.country, 'All countries', unique(state.items, 'country')],
      [els.sector, 'All sectors', unique(state.items, 'sector')],
      [els.event, 'All event types', unique(state.items, 'event_type')],
    ];
    for (const [select, label, values] of options) {
      select.innerHTML = `<option value="">${label}</option>` + values.map((value) => `<option value="${escapeHtml(value)}">${escapeHtml(pretty(value))}</option>`).join('');
    }
    els.country.value = preserve.country;
    els.sector.value = preserve.sector;
    els.event.value = preserve.event;
  }

  function itemText(item) {
    return [item.title, item.summary, item.why_it_matters, item.country, item.agency, item.acronym, item.sector,
      ...(Array.isArray(item.assets_affected) ? item.assets_affected : []),
      ...(Array.isArray(item.companies) ? item.companies : []), ...(Array.isArray(item.tickers) ? item.tickers : [])]
      .join(' ').toLowerCase();
  }

  function filteredItems() {
    const search = els.search.value.trim().toLowerCase();
    let items = state.items.filter((item) => {
      if (state.view === 'bookmarks' && !state.bookmarks.has(item.id)) return false;
      if (els.country.value && item.country !== els.country.value) return false;
      if (els.sector.value && item.sector !== els.sector.value) return false;
      if (els.event.value && item.event_type !== els.event.value) return false;
      if (search && !itemText(item).includes(search)) return false;
      if (state.quick === 'high' && Number(item.impact_score || 0) < 8) return false;
      if (state.quick && state.quick !== 'high' && item.event_type !== state.quick) {
        if (state.quick === 'approval' && !['approval','clearance','authorization'].includes(item.event_type)) return false;
        if (state.quick === 'rejection' && !['rejection','complete_response_letter'].includes(item.event_type)) return false;
        if (state.quick === 'recall' && !['recall','safety_warning','withdrawal','suspension'].includes(item.event_type)) return false;
        if (state.quick === 'regulatory_change' && !['regulatory_change','consultation','macro_policy'].includes(item.event_type)) return false;
        if (!['approval','rejection','recall','regulatory_change'].includes(state.quick)) return false;
      }
      return true;
    });
    items.sort((a, b) => {
      if (els.sort.value === 'impact') return Number(b.impact_score || 0) - Number(a.impact_score || 0) || new Date(b.published_at || 0) - new Date(a.published_at || 0);
      return new Date(b.published_at || 0) - new Date(a.published_at || 0);
    });
    return items;
  }

  function cardHtml(item) {
    const score = Number(item.impact_score || 0);
    const level = score >= 8 ? 'high' : score >= 5 ? 'medium' : 'low';
    const event = item.event_type || 'other';
    const approval = ['approval','clearance','authorization'].includes(event);
    const negative = ['rejection','complete_response_letter','recall','safety_warning','withdrawal','suspension'].includes(event);
    const sentimentClass = item.sentiment === 'Bullish' ? 'bullish' : item.sentiment === 'Bearish' ? 'bearish' : '';
    const saved = state.bookmarks.has(item.id);
    const assets = Array.isArray(item.assets_affected) ? item.assets_affected.slice(0, 3) : [];
    const tickers = Array.isArray(item.tickers) ? item.tickers.slice(0, 3) : [];
    const companies = Array.isArray(item.companies) ? item.companies.slice(0, 2) : [];
    const tags = [
      `<span class="tag ${approval ? 'approval' : negative ? 'negative' : ''}">${escapeHtml(pretty(event))}</span>`,
      item.decision_status && `<span class="tag">${escapeHtml(pretty(item.decision_status))}</span>`,
      item.sector && `<span class="tag">${escapeHtml(item.sector)}</span>`,
      item.sentiment && `<span class="tag ${sentimentClass}">${escapeHtml(item.sentiment)}</span>`,
      ...assets.map((v) => `<span class="tag">${escapeHtml(v)}</span>`),
      ...companies.map((v) => `<span class="tag">${escapeHtml(v)}</span>`),
      ...tickers.map((v) => `<span class="tag">$${escapeHtml(v.replace(/^\$/,''))}</span>`),
    ].filter(Boolean).join('');
    return `<article class="signal-card">
      <div class="signal-top">
        <div class="signal-main">
          <div class="signal-source">${escapeHtml(item.acronym || item.agency || 'Official regulator')} <span class="source-country">· ${escapeHtml(item.country || '')}</span></div>
          <a class="signal-title" href="${escapeHtml(item.canonical_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(item.title)}</a>
          <p class="signal-summary">${escapeHtml(item.summary || '')}</p>
        </div>
        <div class="impact-badge ${level}" title="AI research-materiality score"><strong>${score || '—'}</strong><span>IMPACT</span></div>
      </div>
      ${item.why_it_matters ? `<p class="signal-why">${escapeHtml(item.why_it_matters)}</p>` : ''}
      <div class="signal-footer"><div class="tag-row">${tags}</div><div class="tag-row"><span class="signal-date">${escapeHtml(formatDate(item.published_at))}</span><button class="bookmark-btn ${saved ? 'saved' : ''}" data-bookmark="${escapeHtml(item.id)}" aria-label="${saved ? 'Remove bookmark' : 'Bookmark this signal'}">${saved ? '★ Saved' : '☆ Save'}</button></div></div>
    </article>`;
  }

  function render() {
    const items = filteredItems();
    $('metricTotal').textContent = state.items.length.toLocaleString();
    $('metricHigh').textContent = state.items.filter((item) => Number(item.impact_score || 0) >= 8).length.toLocaleString();
    $('metricCountries').textContent = new Set(state.items.map((item) => item.country_code || item.country).filter(Boolean)).size.toLocaleString();
    $('metricApprovals').textContent = state.items.filter((item) => ['approval','clearance','authorization'].includes(item.event_type)).length.toLocaleString();
    updateBookmarkCount();
    els.resultCount.textContent = `${items.length} publication${items.length === 1 ? '' : 's'}`;
    els.feed.innerHTML = items.map(cardHtml).join('');
    els.empty.classList.toggle('hidden', items.length !== 0 || state.loading);
  }

  function setView(view) {
    state.view = view;
    document.querySelectorAll('.view-btn').forEach((button) => button.classList.toggle('active', button.dataset.view === view));
    render();
  }
  function setQuick(quick) {
    state.quick = quick;
    document.querySelectorAll('.chip').forEach((button) => button.classList.toggle('active', button.dataset.quick === quick));
    render();
  }
  function saveBookmarks() {
    localStorage.setItem('govsignal:bookmarks', JSON.stringify([...state.bookmarks]));
    updateBookmarkCount();
  }

  document.querySelectorAll('.view-btn').forEach((button) => button.addEventListener('click', () => setView(button.dataset.view)));
  document.querySelectorAll('.chip').forEach((button) => button.addEventListener('click', () => setQuick(button.dataset.quick)));
  [els.search, els.country, els.sector, els.event, els.sort].forEach((input) => input.addEventListener('input', render));
  $('refreshBtn').addEventListener('click', loadFeed);
  $('clearFiltersBtn').addEventListener('click', () => {
    els.search.value = ''; els.country.value = ''; els.sector.value = ''; els.event.value = ''; els.sort.value = 'newest'; setQuick(''); setView('all');
  });
  els.feed.addEventListener('click', (event) => {
    const button = event.target.closest('[data-bookmark]');
    if (!button) return;
    const id = button.dataset.bookmark;
    if (state.bookmarks.has(id)) state.bookmarks.delete(id); else state.bookmarks.add(id);
    saveBookmarks(); render();
  });

  if ('serviceWorker' in navigator) window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch(() => {}));
  loadFeed();
})();
