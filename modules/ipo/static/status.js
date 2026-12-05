/* IPO Status tab — renders /ipo/api/status.
   One row per company; click a row for its document timeline. */
document.addEventListener('DOMContentLoaded', async function () {
  const $ = (sel, root = document) => root.querySelector(sel);
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, ch => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  const fmtDate = (iso) => {
    if (!iso) return '<span class="st-muted">—</span>';
    const d = new Date(iso + 'T00:00:00');
    return isNaN(d) ? esc(iso) : d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: '2-digit' });
  };

  const STAGE_ORDER = ['prefiling', 'drhp', 'approved', 'udrhp', 'rhp', 'issue', 'left', 'unknown'];
  const STAGE_LABELS = {
    prefiling: 'Pre-filing', drhp: 'DRHP filed', approved: 'Approved', udrhp: 'UDRHP filed',
    rhp: 'RHP filed', issue: 'Issue announced', left: 'Left pipeline', unknown: 'Unknown',
  };
  const COLSPAN = 10;

  const loader = $('#loaderOverlay');
  const alertEl = $('#statusAlert');
  const tbody = $('#ipoStatusTable tbody');
  const segSel = $('#stSegment');
  const stageSel = $('#stStage');
  const indSel = $('#stIndustry');
  const search = $('#stSearch');
  const tpSel = $('#stTwoPager');
  const hideStale = $('#stHideStale');
  const countEl = $('#stCount');
  const metaEl = $('#stMeta');

  let all = [];
  let sort = { key: 'last_event_date', dir: 'desc' };
  const open = new Set();

  function showAlert(message, type = 'danger') {
    alertEl.className = `alert alert-${type}`;
    alertEl.textContent = message;
    alertEl.classList.remove('d-none');
    setTimeout(() => alertEl.classList.add('d-none'), 8000);
  }

  // ── Row pieces ────────────────────────────────────────────────────────
  function stepper(r) {
    return '<div class="st-stepper">' + r.stages.map((s, i) => {
      const next = r.stages[i + 1];
      const reached = s.done || s.implied;
      const cls = ['st-node', s.done ? 'done' : '', s.implied ? 'implied' : '', s.current ? 'current' : ''].join(' ');
      const tip = s.done ? `${s.label}: ${s.date}` : (s.implied ? `${s.label}: implied by a later filing` : `${s.label}: not yet`);
      const bar = next ? `<span class="st-bar ${reached && (next.done || next.implied) ? 'done' : ''}"></span>` : '';
      return `<span class="${cls}" title="${esc(tip)}"><span class="st-lbl">${esc(s.label)}</span></span>${bar}`;
    }).join('') + '</div>';
  }

  function verdictCell(r) {
    const v = (r.two_pager || {}).action_verdict;
    if (!v) return '<span class="st-muted">—</span>';
    return `<span class="av av-${esc(String(v).toLowerCase().replace(/\s+/g, '-'))}">${esc(v)}</span>`;
  }

  function twoPagerCell(r) {
    const tp = r.two_pager;
    if (!tp || !tp.two_pager_id) return '<span class="st-muted">—</span>';
    return `<button type="button" class="st-tp st-tp-open" data-tp="${tp.two_pager_id}"><i class="bi bi-file-earmark-text"></i> Open</button>`;
  }

  function badge(value) {
    if (!value) return '<span class="st-muted">—</span>';
    return `<span class="badge badge-${esc(value.toLowerCase().replace(/\s+/g, '-'))}">${esc(value)}</span>`;
  }

  function rowHtml(r) {
    const tags = [];
    if (r.is_new) tags.push('<span class="st-tag st-tag-new">New</span>');
    if (r.newly_approved) tags.push('<span class="st-tag st-tag-appr">Approved this week</span>');
    if (!r.in_pipeline) tags.push('<span class="st-tag" title="Not in the Chittorgarh DRHP-filed feed: already past that stage, or the SEBI name did not match">SEBI only</span>');
    if (r.previous_attempts.length) tags.push(`<span class="st-tag" title="Earlier IPO attempt on record">Re-filed</span>`);
    const seg = `<span class="st-seg ${r.segment === 'SME' ? 'sme' : ''}">${esc(r.segment)}</span>`;
    const name = r.chittorgarh_url
      ? `<a href="${esc(r.chittorgarh_url)}" target="_blank" rel="noopener" title="Open on Chittorgarh">${esc(r.company)}</a>`
      : esc(r.company);
    const isOpen = open.has(r.key);
    return `<tr data-key="${esc(r.key)}" class="${r.is_stale ? 'st-stale' : ''}">
      <td class="st-toggle-cell"><button type="button" class="st-toggle ${isOpen ? 'open' : ''}" aria-label="Toggle details"><i class="bi bi-chevron-right"></i></button></td>
      <td class="st-company"><div class="st-name">${name}</div><div class="st-sub">${seg}${tags.join('')}</div></td>
      <td>${stepper(r)}</td>
      <td>${verdictCell(r)}</td>
      <td>${twoPagerCell(r)}</td>
      <td>${esc(r.industry || '—')}</td>
      <td>${esc(r.lead_manager || '—')}</td>
      <td class="st-size">${esc(r.issue_size || '—')}</td>
      <td>${esc(r.analyst || '—')}</td>
      <td>${badge(r.admin_decision)}</td>
    </tr>${isOpen ? detailsHtml(r) : ''}`;
  }

  function detailsHtml(r) {
    const events = r.events.slice().reverse().map(e => {
      const src = e.source === 'sebi' ? 'SEBI' : 'Chittorgarh';
      const link = e.url ? ` <a class="st-ev-link" href="${esc(e.url)}" target="_blank" rel="noopener" title="Open source"><i class="bi bi-box-arrow-up-right"></i></a>` : '';
      const note = e.note ? `<span class="st-muted" style="font-size:.74rem;">${esc(e.note)}</span>` : '';
      return `<li class="st-ev ${e.stage ? 'stage' : 'amend'}"><span class="st-ev-date">${fmtDate(e.date)}</span><span class="st-src st-src-${esc(e.source)}">${src}</span><span class="st-ev-label">${esc(e.label)}${link}</span>${note}</li>`;
    }).join('');
    const facts = [
      ['Exchange', r.exchange], ['Offer type', r.offer_type], ['Sale type', r.sale_type],
      ['Issue size', r.issue_size], ['Lead manager', r.lead_manager], ['Industry', r.industry],
      ['Days since DRHP', r.days_since_drhp != null ? `${r.days_since_drhp} days` : null],
      ['SEBI documents', r.doc_count || null],
      ['Analyst', r.analyst], ['Analyst decision', r.analyst_decision], ['Analyst view', r.analyst_view],
      ['Admin decision', r.admin_decision], ['Admin comment', r.admin_comment],
    ].filter(f => f[1] !== null && f[1] !== undefined && f[1] !== '');
    const prev = r.previous_attempts.length ? `<div class="st-prev"><strong>Earlier attempt${r.previous_attempts.length > 1 ? 's' : ''}:</strong> ${
      r.previous_attempts.map(p => `${esc(p.segment)} · DRHP ${fmtDate(p.drhp_date)}${p.approval_date ? ` · approved ${fmtDate(p.approval_date)}` : ''}${p.url ? ` <a href="${esc(p.url)}" target="_blank" rel="noopener">link</a>` : ''}`).join('; ')
    }</div>` : '';
    const research = r.research_pdf ? `<a href="${esc(r.research_pdf)}" target="_blank" rel="noopener" class="btn btn-sm btn-outline-primary"><i class="bi bi-file-earmark-text me-1"></i>Research report</a>` : '';
    return `<tr class="st-details" data-for="${esc(r.key)}"><td colspan="${COLSPAN}">
      <div class="st-details-wrap" style="max-width:${panelWidth()}px"><div class="st-details-grid">
        <div><div class="st-details-h">Timeline</div><ul class="st-timeline">${events || '<li class="st-ev st-muted">No dated events yet</li>'}</ul>${prev}</div>
        <div><div class="st-details-h">Details</div><dl class="st-facts">${facts.map(f => `<dt>${esc(f[0])}</dt><dd>${esc(f[1])}</dd>`).join('')}</dl>${research}</div>
      </div></div></td></tr>`;
  }

  // ── Filtering / sorting ───────────────────────────────────────────────
  const sortValue = (r, key) => {
    switch (key) {
      case 'agent_verdict': return (r.two_pager || {}).action_verdict || '';
      default: return r[key] ?? '';
    }
  };
  function sortRows(rows) {
    const mul = sort.dir === 'desc' ? -1 : 1;
    rows.sort((a, b) => {
      const va = sortValue(a, sort.key), vb = sortValue(b, sort.key);
      if (va === vb) return a.company.localeCompare(b.company);
      if (va === '' || va === null) return 1;      // blanks last either way
      if (vb === '' || vb === null) return -1;
      return (typeof va === 'number' ? va - vb : String(va).localeCompare(String(vb))) * mul;
    });
  }

  function rebuildStageOptions(base) {
    const counts = {};
    base.forEach(r => { counts[r.status.stage] = (counts[r.status.stage] || 0) + 1; });
    const cur = stageSel.value;
    stageSel.innerHTML = '<option value="">All statuses</option>' + STAGE_ORDER
      .filter(s => counts[s])
      .map(s => `<option value="${s}">${STAGE_LABELS[s]} (${counts[s]})</option>`).join('');
    stageSel.value = counts[cur] ? cur : '';
  }

  function apply() {
    let rows = all.slice();
    const wantListed = window.ST_LIST_MODE === 'listed';
    rows = rows.filter(r => !!r.listed === wantListed);
    if (segSel.value) rows = rows.filter(r => r.segment === segSel.value);
    if (hideStale.checked) rows = rows.filter(r => !r.is_stale);
    if (indSel.value) rows = rows.filter(r => (r.industry || '') === indSel.value);
    if (tpSel && tpSel.value === 'has') rows = rows.filter(r => (r.two_pager || {}).two_pager_id);
    const q = search.value.trim().toLowerCase();
    if (q) rows = rows.filter(r => [r.company, r.industry, r.lead_manager, r.analyst, r.exchange, r.analyst_view, r.admin_comment]
      .some(v => (v || '').toLowerCase().includes(q)));
    rebuildStageOptions(rows);
    if (stageSel.value) rows = rows.filter(r => r.status.stage === stageSel.value);
    sortRows(rows);
    tbody.innerHTML = rows.map(rowHtml).join('')
      || `<tr><td colspan="${COLSPAN}" class="text-center st-muted py-4">No IPOs match these filters.</td></tr>`;
    const pool = all.filter(r => !!r.listed === wantListed).length;
    countEl.textContent = `${rows.length} of ${pool}`;
    countEl.title = `${rows.length} companies shown of ${pool} ${wantListed ? 'listed' : 'in the pipeline'} (${all.length} tracked in total)`;
    syncScrollbarWidth();
  }

  // ── Events ────────────────────────────────────────────────────────────
  let debounce;
  segSel.addEventListener('change', apply);
  stageSel.addEventListener('change', apply);
  indSel.addEventListener('change', apply);
  if (tpSel) tpSel.addEventListener('change', apply);
  hideStale.addEventListener('change', apply);
  search.addEventListener('input', () => { clearTimeout(debounce); debounce = setTimeout(apply, 250); });

  document.querySelectorAll('#ipoStatusTable thead th.sortable').forEach(th => {
    th.addEventListener('click', () => {
      const k = th.dataset.key;
      sort = { key: k, dir: sort.key === k && sort.dir === 'asc' ? 'desc' : 'asc' };
      document.querySelectorAll('#ipoStatusTable thead th.sortable').forEach(t => t.classList.remove('asc', 'desc'));
      th.classList.add(sort.dir);
      apply();
    });
  });

  tbody.addEventListener('click', (e) => {
    const tpBtn = e.target.closest('.st-tp');
    if (tpBtn) {
      e.stopPropagation();
      if (tpBtn.dataset.tp && window.stOpenTwoPager) window.stOpenTwoPager(parseInt(tpBtn.dataset.tp, 10));
      return;
    }
    if (e.target.closest('a')) return;
    const tr = e.target.closest('tr[data-key]');
    if (!tr) return;
    const key = tr.dataset.key;
    const r = all.find(x => x.key === key);
    if (!r) return;
    const btn = tr.querySelector('.st-toggle');
    const next = tr.nextElementSibling;
    if (open.has(key)) {
      open.delete(key);
      btn.classList.remove('open');
      if (next && next.classList.contains('st-details')) next.remove();
    } else {
      open.add(key);
      btn.classList.add('open');
      tr.insertAdjacentHTML('afterend', detailsHtml(r));
    }
  });

  // Top scrollbar mirrors the table's horizontal scroll (same as other IPO tabs).
  const topScrollbar = $('.scroll-wrapper');
  const tableContainer = $('.table-container');
  // Expanded panels are pinned (sticky) to the visible part of the scroll container.
  function panelWidth() { return Math.max(480, (tableContainer ? tableContainer.clientWidth : 900)); }
  window.addEventListener('resize', () => {
    document.querySelectorAll('.st-details-wrap').forEach(el => { el.style.maxWidth = panelWidth() + 'px'; });
  });
  function syncScrollbarWidth() {
    const table = tableContainer && tableContainer.querySelector('table');
    if (topScrollbar && table) topScrollbar.querySelector('.scroll-wrapper-inner').style.width = table.offsetWidth + 'px';
  }
  if (topScrollbar && tableContainer) {
    topScrollbar.addEventListener('scroll', () => { if (tableContainer.scrollLeft !== topScrollbar.scrollLeft) tableContainer.scrollLeft = topScrollbar.scrollLeft; });
    tableContainer.addEventListener('scroll', () => { if (topScrollbar.scrollLeft !== tableContainer.scrollLeft) topScrollbar.scrollLeft = tableContainer.scrollLeft; });
    window.addEventListener('resize', syncScrollbarWidth);
  }

  // ── Load ──────────────────────────────────────────────────────────────
  window.stReload = async function () {
    try {
      const res = await fetch('/ipo/api/status', { credentials: 'same-origin' });
      const data = await res.json();
      if (res.ok) { all = data.data || []; apply(); }
    } catch (e) { console.warn('status reload failed', e); }
  };
  loader.classList.remove('d-none');
  try {
    const res = await fetch('/ipo/api/status', { credentials: 'same-origin' });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    all = data.data || [];
    const m = data.meta || {};
    metaEl.textContent = [
      m.feed_last_run ? `Feed last updated ${m.feed_last_run}` : null,
      m.pipeline_rows != null ? `${m.pipeline_rows} pipeline rows` : null,
      m.doc_rows != null ? `${m.doc_rows} SEBI documents` : null,
    ].filter(Boolean).join(' · ');
    const industries = [...new Set(all.map(r => r.industry).filter(Boolean))].sort((a, b) => a.localeCompare(b));
    indSel.innerHTML = '<option value="">All industries</option>' + industries.map(i => `<option value="${esc(i)}">${esc(i)}</option>`).join('');
    apply();
  } catch (err) {
    console.error('IPO status load failed:', err);
    showAlert('Failed to load IPO status: ' + err.message);
    tbody.innerHTML = `<tr><td colspan="${COLSPAN}" class="text-center st-muted py-4">Could not load data.</td></tr>`;
  } finally {
    loader.classList.add('d-none');
  }
});
