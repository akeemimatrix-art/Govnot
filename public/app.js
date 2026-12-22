(() => {
  'use strict';
  const config = window.GOVSIGNAL_CONFIG || {};
  const state = {items:[], quick:'', view:'all', bookmarks:new Set(JSON.parse(localStorage.getItem('govsignal:bookmarks') || '[]'))};
  const $ = id => document.getElementById(id);
  const els = {feed:$('feedList'), notice:$('connectionNotice'), loading:$('loadingState'), empty:$('emptyState'),
    search:$('searchInput'), country:$('countryFilter'), sector:$('sectorFilter'), event:$('eventFilter'), sort:$('sortSelect')};
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const pretty = value => String(value || 'Other').replaceAll('_',' ').replace(/\b\w/g,c=>c.toUpperCase());
  const dateText = value => value ? new Intl.DateTimeFormat(undefined,{dateStyle:'medium',timeStyle:'short'}).format(new Date(value)) : 'Date unavailable';

  function fillFilters() {
    for (const [select,key,label] of [[els.country,'country','All countries'],[els.sector,'sector','All sectors'],[els.event,'event_type','All event types']]) {
      const old = select.value;
      const vals = [...new Set(state.items.map(x=>x[key]).filter(Boolean))].sort();
      select.innerHTML = '<option value="">'+label+'</option>'+vals.map(x=>'<option value="'+esc(x)+'">'+esc(pretty(x))+'</option>').join('');
      select.value = old;
    }
  }
  function matchesQuick(item) {
    const e=item.event_type||'';
    if (!state.quick) return true;
    if (state.quick==='high') return Number(item.impact_score||0)>=8;
    if (state.quick==='approval') return ['approval','clearance','authorization'].includes(e);
    if (state.quick==='rejection') return ['rejection','complete_response_letter'].includes(e);
    if (state.quick==='recall') return ['recall','safety_warning','withdrawal','suspension'].includes(e);
    if (state.quick==='regulatory_change') return ['regulatory_change','consultation','macro_policy'].includes(e);
    if (state.quick==='bookmarks') return state.bookmarks.has(item.id);
    return true;
  }
  function filtered() {
    const q=els.search.value.trim().toLowerCase();
    const rows=state.items.filter(item=>{
      const hay=[item.title,item.summary,item.why_it_matters,item.country,item.agency,item.acronym,item.sector,
        ...(item.assets_affected||[]),...(item.companies||[]),...(item.tickers||[])].join(' ').toLowerCase();
      return (!q||hay.includes(q))&&(!els.country.value||item.country===els.country.value)&&
        (!els.sector.value||item.sector===els.sector.value)&&(!els.event.value||item.event_type===els.event.value)&&matchesQuick(item);
    });
    rows.sort((a,b)=>els.sort.value==='impact' ? Number(b.impact_score||0)-Number(a.impact_score||0) : new Date(b.published_at||0)-new Date(a.published_at||0));
    return rows;
  }
  function card(item) {
    const score=Number(item.impact_score||0), level=score>=8?'high':score>=5?'mid':'low';
    const approval=['approval','clearance','authorization'].includes(item.event_type);
    const negative=['rejection','complete_response_letter','recall','safety_warning','withdrawal','suspension'].includes(item.event_type);
    const tags=[item.event_type&&'<span class="tag '+(approval?'positive':negative?'negative':'')+'">'+esc(pretty(item.event_type))+'</span>',
      item.decision_status&&'<span class="tag">'+esc(pretty(item.decision_status))+'</span>',item.sector&&'<span class="tag">'+esc(item.sector)+'</span>',
      item.sentiment&&'<span class="tag">'+esc(item.sentiment)+'</span>',...(item.assets_affected||[]).slice(0,2).map(x=>'<span class="tag">'+esc(x)+'</span>'),
      ...(item.tickers||[]).slice(0,2).map(x=>'<span class="tag">$'+esc(x.replace(/^\$/,''))+'</span>')].filter(Boolean).join('');
    const saved=state.bookmarks.has(item.id);
    return '<article class="signal-card"><div class="card-head"><div><div class="source">'+esc(item.acronym||item.agency||'Official source')+' · '+esc(item.country||'')+'</div><a class="headline" target="_blank" rel="noopener noreferrer" href="'+esc(item.canonical_url)+'">'+esc(item.title)+'</a></div><div class="score '+level+'"><b>'+score+'</b><small>IMPACT</small></div></div>'+
      '<p class="summary">'+esc(item.summary||'')+'</p>'+(item.why_it_matters?'<p class="why">'+esc(item.why_it_matters)+'</p>':'')+
      '<div class="card-foot"><div class="tags">'+tags+'</div><div class="foot-right"><time>'+esc(dateText(item.published_at))+'</time><button class="save '+(saved?'saved':'')+'" data-save="'+esc(item.id)+'">'+(saved?'★ Saved':'☆ Save')+'</button></div></div></article>';
  }
  function render() {
    const rows=filtered();
    $('metricTotal').textContent=state.items.length.toLocaleString();
    $('metricHigh').textContent=state.items.filter(x=>Number(x.impact_score||0)>=8).length.toLocaleString();
    $('metricCountries').textContent=new Set(state.items.map(x=>x.country_code||x.country).filter(Boolean)).size.toLocaleString();
    $('metricApprovals').textContent=state.items.filter(x=>['approval','clearance','authorization'].includes(x.event_type)).length.toLocaleString();
    $('resultCount').textContent=rows.length+' publication'+(rows.length===1?'':'s');
    els.feed.innerHTML=rows.map(card).join('');
    els.empty.classList.toggle('hidden',rows.length>0);
  }
  async function loadFeed() {
    els.loading.classList.remove('hidden'); els.notice.classList.add('hidden');
    if (!config.supabaseUrl||!config.supabaseAnonKey) {
      els.loading.classList.add('hidden');
      els.notice.textContent='Database connection is not configured. Add NEXT_PUBLIC_SUPABASE_URL and NEXT_PUBLIC_SUPABASE_ANON_KEY in the Render service Environment settings, then redeploy.';
      els.notice.classList.remove('hidden'); return;
    }
    try {
      const url=config.supabaseUrl.replace(/\/$/,'')+'/rest/v1/intelligence_items?select=id,title,canonical_url,summary,published_at,country,country_code,agency,acronym,sector,event_type,decision_status,sentiment,impact_score,why_it_matters,assets_affected,companies,tickers&order=published_at.desc.nullslast&limit=300';
      const res=await fetch(url,{headers:{apikey:config.supabaseAnonKey,Authorization:'Bearer '+config.supabaseAnonKey},cache:'no-store'});
      if(!res.ok) throw new Error('Supabase returned HTTP '+res.status);
      state.items=await res.json(); fillFilters();
      $('lastUpdated').textContent='Updated '+new Date().toLocaleTimeString();
    } catch(e) { els.notice.textContent='Could not load the feed: '+e.message; els.notice.classList.remove('hidden'); }
    finally { els.loading.classList.add('hidden'); render(); }
  }
  document.querySelectorAll('.chip').forEach(btn=>btn.addEventListener('click',()=>{
    state.quick=btn.dataset.quick||'';document.querySelectorAll('.chip').forEach(x=>x.classList.toggle('active',x===btn));render();
  }));
  [els.search,els.country,els.sector,els.event,els.sort].forEach(el=>el.addEventListener('input',render));
  $('refreshBtn').addEventListener('click',loadFeed);
  $('clearFiltersBtn').addEventListener('click',()=>{els.search.value='';els.country.value='';els.sector.value='';els.event.value='';els.sort.value='newest';state.quick='';document.querySelectorAll('.chip').forEach((x,i)=>x.classList.toggle('active',i===0));render();});
  els.feed.addEventListener('click',e=>{
    const btn=e.target.closest('[data-save]');if(!btn)return;const id=btn.dataset.save;
    if(state.bookmarks.has(id))state.bookmarks.delete(id);else state.bookmarks.add(id);
    localStorage.setItem('govsignal:bookmarks',JSON.stringify([...state.bookmarks]));render();
  });
  if('serviceWorker' in navigator)window.addEventListener('load',()=>navigator.serviceWorker.register('/sw.js').catch(()=>{}));
  loadFeed();
})();
