/* Descriptive, source-aware cadastral analysis. The case table works even without D3. */
let INSIGHT_DATA = null;
const nfmt = v => v == null ? '–' : fmt.format(Math.round(v));

async function loadInsights(){
  const status = $('#insight-status');
  status.textContent = 'Loading observed cadastral changes…';
  try {
    const from = $('#insight-from'), to = $('#insight-to');
    if (!from.options.length) {
      const meta = await api('/api/history/meta');
      if (!meta.ready) {
        status.innerHTML = 'There is no historical archive yet. Open <b>Evolution</b> and import the AGENCYP delivery first.';
        return;
      }
      const firstExpiry = +(meta.first_expiry_in_archive || meta.first_observed).slice(0,4);
      const years = meta.timeline.filter(r => r.year >= firstExpiry).map(r => r.year);
      from.innerHTML = years.map(y => `<option>${y}</option>`).join('');
      to.innerHTML = from.innerHTML;
      const saved = new URLSearchParams(location.search);
      from.value = years.includes(+saved.get('from')) ? saved.get('from') : years.includes(2024) ? '2024' : String(years[0]);
      to.value = years.includes(+saved.get('to')) ? saved.get('to') : years.includes(2025) ? '2025' : String(years[years.length - 1]);
      if ([...$('#insight-min-area').options].some(o => o.value === saved.get('min_area')))
        $('#insight-min-area').value = saved.get('min_area');
    }
    if (+from.value > +to.value) {
      status.textContent = 'Choose a starting year no later than the ending year.';
      return;
    }
    const q = new URLSearchParams({from:from.value, to:to.value, min_area:$('#insight-min-area').value});
    const data = await api('/api/insights?' + q);
    if (!$('#p-insights').classList.contains('on')) return;
    const url = new URL(location.href);
    q.forEach((value,key) => url.searchParams.set(key,value));
    history.replaceState(null,'',url);
    INSIGHT_DATA = data;
    if (!data.ready) { status.textContent = 'No historical polygons have been imported.'; return; }
    renderInsights(data);
  } catch (e) { status.textContent = `Analysis unavailable: ${e.message}`; }
}

function renderInsights(data){
  const s = data.summary, period = data.period;
  $('#insight-status').innerHTML = `<b>Observed archive · ${period.first}–${period.last}</b> · ${fmt.format(data.archive.versions)} stored geometry versions · source through ${esc(data.archive.last_observed)}.
    ${data.warnings.map(w => `<div>• ${esc(w)}</div>`).join('')}`;
  const stats = [
    [nfmt(s.split_families),'substantive split families','Each extinguished parent is counted once.'],
    [nfmt(s.significant_children),'distinct resulting parcels','Child IDs may have more than one parent.'],
    [s.median_parent_area_m2 == null ? '–' : nfmt(s.median_parent_area_m2) + ' m²','median parent area','Among the selected split families.'],
    [s.median_child_area_m2 == null ? '–' : nfmt(s.median_child_area_m2) + ' m²','median child area','Among distinct significant child versions.']
  ];
  $('#insight-stats').innerHTML = stats.map(([v,l,h]) => `<div class="insight-stat" title="${esc(h)}"><div class="value">${v}</div><div class="label">${l}</div></div>`).join('');
  const small = data.child_area_bins.slice(0,2).reduce((n,b) => n+b.count, 0);
  const pctSmall = s.significant_children ? Math.round(100*small/s.significant_children) : null;
  const many = data.cases.filter(c => c.n_children >= 3).length;
  const annual = data.yearly.filter(r => r.year >= period.first && r.year <= period.last);
  const comparable = annual.filter(r => r.calendar_complete && r.coverage !== 'fragmentary');
  $('#insight-narrative').innerHTML = `<h3>What stands out in this selection</h3>
    <ul class="insight-list">
      <li>${s.split_families ? `${many} of ${s.split_families} observed split families produced at least three significant parts.` : 'No split families meet these filters in the archive.'}</li>
      <li>${pctSmall == null ? 'No child-area distribution is available.' : `${pctSmall}% of distinct significant children measure under 500 m² on the cadastral map.`}</li>
      <li>${s.median_balance == null ? 'No balance score is available.' : `Median division-balance score: ${s.median_balance.toFixed(2)} (1 is an even split, 0 is highly unequal).`}</li>
      <li>${comparable.length >= 2 ? comparable.map(r => `${r.year}: ${r.splits} recorded splits`).join(' · ') + '. These are observations, not approval rates or proof of a policy effect.' : 'Too few full calendar years for a year-on-year comparison.'}</li>
    </ul><p>Use the plots and case table below to inspect exceptions. The missing pre-2023 parcel histories prevent a reliable long-term regional growth curve.</p>`;
  chartAnnual(data.yearly);
  chartHorizontal('#insight-areas', data.child_area_bins, 'Resulting parcel area (m²)', '#4f9872');
  chartHorizontal('#insight-balance', data.balance_bins, 'Balance score (0–1)', '#a56b42');
  chartShapes(data.cases);
  chartSpatial(data);
  $('#insight-annual-table').innerHTML = `<details class="guide"><summary>Data table · yearly events</summary><table><thead><tr><th>year</th><th class="r">splits</th><th class="r">shape changes</th><th>coverage</th></tr></thead><tbody>${data.yearly.map(r =>
    `<tr><td>${r.year}</td><td class="r">${r.coverage === 'fragmentary' ? '–' : fmt.format(r.splits)}</td><td class="r">${r.coverage === 'fragmentary' ? '–' : fmt.format(r.shape_changes)}</td><td>${esc(r.coverage)}${r.calendar_complete ? '' : ' · partial year/data'}</td></tr>`).join('')}</tbody></table></details>`;
  $('#insight-areas-table').innerHTML = binTable(data.child_area_bins, 'area (m²)');
  $('#insight-balance-table').innerHTML = binTable(data.balance_bins, 'balance');
  renderInsightCases();
  $('#insight-method').innerHTML = `<p>${esc(data.methodology.split)}. The area filter applies to split families and distributions; yearly event bars always show all recorded sizes.</p>
    <p>${esc(data.methodology.balance)}. ${esc(data.methodology.compactness)}. ${esc(data.methodology.size)}.</p>
    <p>Study area: ${esc(data.methodology.scope)}. Source: AGENCYP AGENCYU Kadastrale Kaart. Earlier extinct parcels may be missing; registry changes do not certify land-use permission or housing numbers.</p>`;
}

function binTable(bins, name){
  return `<details class="guide"><summary>Data table · ${esc(name)}</summary><table><thead><tr><th>${esc(name)}</th><th class="r">parcels</th></tr></thead>
    <tbody>${bins.map(b => `<tr><td>${esc(b.label)}</td><td class="r">${fmt.format(b.count)}</td></tr>`).join('')}</tbody></table></details>`;
}

function chartAnnual(rows){
  const container = $('#insight-annual');
  container.innerHTML = '';
  if (typeof d3 === 'undefined') { container.textContent = 'Chart unavailable offline; see the data table below.'; return; }
  const width=660,height=250,m={top:25,right:12,bottom:42,left:46};
  const svg=d3.select(container).append('svg').attr('viewBox',`0 0 ${width} ${height}`)
    .attr('role','img').attr('aria-label','Recorded split events by year; years before the first expiry are incomplete');
  svg.append('title').text('Recorded split events by year');
  const g=svg.append('g').attr('transform',`translate(${m.left},${m.top})`), w=width-m.left-m.right,h=height-m.top-m.bottom;
  const x=d3.scaleBand().domain(rows.map(r=>String(r.year))).range([0,w]).padding(.25);
  const eligible=rows.filter(r=>r.coverage!=='fragmentary');
  const y=d3.scaleLinear().domain([0,Math.max(1,d3.max(eligible,r=>r.splits)||0)]).nice().range([h,0]);
  const gap=rows.filter(r=>r.coverage==='fragmentary');
  if (gap.length) {
    g.append('rect').attr('x',x(String(gap[0].year))).attr('width',x(String(gap[gap.length-1].year))+x.bandwidth()-x(String(gap[0].year)))
      .attr('height',h).attr('fill','var(--warn-soft)');
    g.append('text').attr('x',x(String(gap[0].year))+6).attr('y',18).attr('fill','var(--warn)').attr('font-size',11).text('fragmentary records');
  }
  g.append('g').attr('transform',`translate(0,${h})`).call(d3.axisBottom(x).tickSizeOuter(0));
  g.append('g').call(d3.axisLeft(y).ticks(5).tickFormat(d3.format('d')));
  g.selectAll('.annual-bar').data(eligible).join('rect').attr('class','annual-bar')
    .attr('x',r=>x(String(r.year))).attr('y',r=>y(r.splits)).attr('width',x.bandwidth()).attr('height',r=>h-y(r.splits))
    .attr('fill',r=>r.calendar_complete?'var(--accent)':'var(--warn)').attr('opacity',r=>r.calendar_complete?.86:.7)
    .attr('tabindex',0).attr('role','button').attr('aria-label',r=>`${r.year}: ${r.splits} recorded splits; ${r.calendar_complete?'full calendar year':'partial year'}`)
    .on('click',(_,r)=>focusInsightYear(r.year)).on('keydown',(e,r)=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();focusInsightYear(r.year);}})
    .append('title').text(r=>`${r.year}: ${r.splits} recorded splits · ${r.coverage}${r.calendar_complete?'':' · partial year'}`);
}

function chartHorizontal(selector,bins,label,color){
  const container=$(selector); container.innerHTML='';
  if (typeof d3 === 'undefined') { container.textContent='Chart unavailable offline; see the data table below.'; return; }
  const width=600,height=bins.length*35+22,m={top:10,right:38,bottom:15,left:115};
  const svg=d3.select(container).append('svg').attr('viewBox',`0 0 ${width} ${height}`)
    .attr('role','img').attr('aria-label',`${label}: ${bins.map(b=>`${b.label}, ${b.count}`).join('; ')}`);
  svg.append('title').text(label);
  const g=svg.append('g').attr('transform',`translate(${m.left},${m.top})`),w=width-m.left-m.right,h=height-m.top-m.bottom;
  const x=d3.scaleLinear().domain([0,Math.max(1,d3.max(bins,b=>b.count)||0)]).range([0,w]);
  const y=d3.scaleBand().domain(bins.map(b=>b.label)).range([0,h]).padding(.22);
  g.selectAll('rect').data(bins).join('rect').attr('x',0).attr('y',b=>y(b.label))
    .attr('width',b=>x(b.count)).attr('height',y.bandwidth()).attr('fill',color);
  g.selectAll('text.value').data(bins).join('text').attr('class','value').attr('x',b=>x(b.count)+5)
    .attr('y',b=>y(b.label)+y.bandwidth()/2).attr('dominant-baseline','middle').attr('font-size',11).attr('fill','var(--ink)')
    .text(b=>b.count);
  g.append('g').call(d3.axisLeft(y).tickSize(0)).select('.domain').remove();
}

function chartShapes(cases){
  const container=$('#insight-shapes'); container.innerHTML='';
  if (typeof d3 === 'undefined') { container.textContent='Chart unavailable offline; cases below include shape changes.'; return; }
  if (!cases.length) { container.textContent='No split families in this cohort.'; return; }
  const width=600,height=335,m={top:15,right:20,bottom:45,left:50};
  const svg=d3.select(container).append('svg').attr('viewBox',`0 0 ${width} ${height}`)
    .attr('role','img').attr('aria-label','Parent compactness versus weighted child compactness; case table below contains the underlying values');
  svg.append('title').text('Shape before and after observed splits');
  const g=svg.append('g').attr('transform',`translate(${m.left},${m.top})`),w=width-m.left-m.right,h=height-m.top-m.bottom;
  const x=d3.scaleLinear().domain([0,1]).range([0,w]),y=d3.scaleLinear().domain([0,1]).range([h,0]);
  g.append('line').attr('x1',x(0)).attr('y1',y(0)).attr('x2',x(1)).attr('y2',y(1))
    .attr('stroke','var(--muted)').attr('stroke-dasharray','4 4');
  g.append('g').attr('transform',`translate(0,${h})`).call(d3.axisBottom(x).ticks(5));
  g.append('g').call(d3.axisLeft(y).ticks(5));
  g.append('text').attr('x',w/2).attr('y',h+40).attr('text-anchor','middle').attr('font-size',11).attr('fill','var(--muted)').text('Parent compactness');
  g.append('text').attr('transform','rotate(-90)').attr('x',-h/2).attr('y',-36).attr('text-anchor','middle').attr('font-size',11).attr('fill','var(--muted)').text('Child compactness (weighted)');
  g.selectAll('circle').data(cases).join('circle').attr('cx',c=>x(c.parent_compactness)).attr('cy',c=>y(c.child_compactness_weighted))
    .attr('r',c=>3+Math.min(c.n_children,8)*.35).attr('fill','var(--accent)').attr('opacity',.62)
    .attr('stroke','var(--surface)').attr('stroke-width',.5).attr('tabindex',0).attr('role','button')
    .attr('aria-label',c=>`${c.ref}, ${c.year}: parent ${c.parent_compactness}, children ${c.child_compactness_weighted}`)
    .on('click',(_,c)=>openInsightCase(c)).on('keydown',(e,c)=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();openInsightCase(c);}})
    .append('title').text(c=>`${c.ref} · ${c.n_children} children · compactness ${c.parent_compactness} → ${c.child_compactness_weighted}`);
}

function chartSpatial(data){
  const container=$('#insight-spatial'); container.innerHTML='';
  if (typeof d3 === 'undefined') { container.textContent='Map unavailable offline; use the case table below.'; return; }
  if (!data.cases.length) { container.textContent='No split families in this cohort.'; return; }
  const width=600,height=320;
  const svg=d3.select(container).append('svg').attr('viewBox',`0 0 ${width} ${height}`)
    .attr('role','img').attr('aria-label',`Map of ${data.cases.length} recorded split families within the Example District plan boundary`);
  svg.append('title').text('Locations of recorded split families');
  const outline={type:'Feature',geometry:data.outline_wgs84,properties:{}};
  const projection=d3.geoMercator().fitExtent([[20,18],[width-20,height-18]],outline);
  const path=d3.geoPath(projection);
  svg.append('path').datum(outline).attr('d',path).attr('fill','var(--farm)').attr('stroke','var(--accent)').attr('stroke-width',1.5);
  svg.selectAll('circle').data(data.cases).join('circle')
    .attr('cx',c=>projection(c.center_wgs84)[0]).attr('cy',c=>projection(c.center_wgs84)[1])
    .attr('r',c=>2+Math.sqrt(c.n_children)*1.4).attr('fill',c=>c.n_children>=4?'var(--sel)':'var(--accent)')
    .attr('stroke','var(--surface)').attr('stroke-width',.7).attr('opacity',.78)
    .attr('tabindex',0).attr('role','button').attr('aria-label',c=>`${c.ref}: ${c.n_children} significant children in ${c.year}`)
    .on('click',(_,c)=>openInsightCase(c)).on('keydown',(e,c)=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();openInsightCase(c);}})
    .append('title').text(c=>`${c.ref} · ${c.year} · ${c.n_children} child parcels`);
  d3.select(container).append('div').attr('class','muted').style('font-size','12px')
    .text('Points may overlap; this is not a population-density or permit map.');
}

function renderInsightCases(){
  if (!INSIGHT_DATA?.ready) return;
  const query=$('#insight-search').value.toUpperCase().replace(/\s+/g,'');
  const sort=$('#insight-sort').value;
  const cases=INSIGHT_DATA.cases.filter(c=>!query||c.ref.toUpperCase().replace(/\s+/g,'').includes(query));
  cases.sort((a,b)=>sort==='uneven'?a.balance-b.balance:sort==='area'?b.parent_area_m2-a.parent_area_m2:
    sort==='date'?b.date.localeCompare(a.date):b.n_children-a.n_children||b.parent_area_m2-a.parent_area_m2);
  $('#insight-cases').innerHTML = `<div class="muted" style="margin:8px 0">Showing ${Math.min(cases.length,40)} of ${cases.length} matching cases · select a row to see its polygons</div>
    <div class="insight-table-wrap"><table><thead><tr><th>parent</th><th>date</th><th class="r">parent m²</th><th class="r">parts</th><th class="r">median child m²</th><th class="r">balance</th><th class="r">Δ shape</th></tr></thead><tbody>${cases.slice(0,40).map(c=>
      `<tr data-id="${esc(c.id)}"><td><button type="button" class="case-open" data-id="${esc(c.id)}" aria-label="Open ${esc(c.ref)} in Evolution">${esc(c.ref)}</button></td><td>${esc(c.date.slice(0,10))}</td><td class="r">${nfmt(c.parent_area_m2)}</td><td class="r">${c.n_children}</td><td class="r">${nfmt(c.median_child_area_m2)}</td><td class="r">${c.balance.toFixed(2)}</td><td class="r">${c.compactness_delta>0?'+':''}${c.compactness_delta.toFixed(2)}</td></tr>`).join('')}</tbody></table></div>`;
  document.querySelectorAll('#insight-cases .case-open').forEach(button=>{
    button.onclick=()=>openInsightCase(cases.find(c=>c.id===button.dataset.id));
  });
}

function focusInsightYear(year){
  $('#insight-from').value=String(year);
  $('#insight-to').value=String(year);
  loadInsights();
}
async function openInsightCase(c){
  if (!c) return;
  await tab('history');
  const day=c.date.slice(0,10);
  $('#history-date').value=day;
  await drawHistory(day);
  await historyParcel(c.id);
}
document.querySelector('#insight-refresh').onclick=loadInsights;
document.querySelector('#insight-search').oninput=renderInsightCases;
document.querySelector('#insight-sort').onchange=renderInsightCases;
