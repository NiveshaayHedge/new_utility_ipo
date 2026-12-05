/* Two-pager drawer: renders a brief from its JSON, lets admins Approve /
   Reject with structured feedback, shows versions, reviews and methodology. */
document.addEventListener('DOMContentLoaded', () => {
  const $ = (s, r = document) => r.querySelector(s);
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const toast = (m, t) => (window.showToast ? window.showToast(m, t) : alert(m));
  const fmt = iso => { if (!iso) return '—'; const d = new Date(iso); return isNaN(d) ? esc(iso) : d.toLocaleString('en-IN', {day:'2-digit',month:'short',year:'2-digit',hour:'2-digit',minute:'2-digit'}); };
  const fmtD = iso => { if (!iso) return '—'; const d = new Date(iso.length === 10 ? iso + 'T00:00:00' : iso); return isNaN(d) ? esc(iso) : d.toLocaleDateString('en-IN', {day:'2-digit',month:'short',year:'2-digit'}); };
  const MOAT = {High:'#0d3d21', Medium:'#1f7a42', Low:'#be123c', Unclear:'#b45309'};
  const ACTION = {'TOP PRIORITY':'#0d3d21','HIGH PRIORITY':'#1f7a42','STRONG FIT':'#22913f','Second tier':'#1d4ed8','NEEDS REVIEW':'#b45309','Skip':'#be123c','AVOID':'#7f1d1d'};
  const STATUS_CLS = {pending_review:'tp-pending_review', approved:'tp-approved', rejected:'tp-rejected', regeneration_required:'tp-regeneration_required', superseded:''};

  const drawer = $('#tpDrawer'), backdrop = $('#tpBackdrop'), head = $('#tpHead'), main = $('#tpMain'), side = $('#tpSide');
  // The page scrolls inside #pageMain, which carries a CSS transform. A position:fixed element inside a transformed
  // ancestor is positioned relative to that ancestor and scrolls away with it, so the drawer must live directly under <body>.
  document.body.appendChild(backdrop); document.body.appendChild(drawer);
  const pageMain = document.getElementById('pageMain');
  let view = 'brief';  // 'brief' | 'pdf'

  // numbers out of strings like 'Rs 521.53 crore', '36.83%', '+404 bps', '1,744.90'
  const num = v => {
    const s = String(v ?? '');
    if (!s || /not disclosed|n\.a\.|^\s*-\s*$|\[.\]/i.test(s) || (/shares/i.test(s) && !/%/.test(s))) return null;
    const m = s.replace(/,/g, '').match(/[-+]?\d+(?:\.\d+)?/);
    return m ? parseFloat(m[0]) : null;
  };
  const fy = y => { const m = String(y || '').match(/(?:FY|Fiscal)\s*(\d{2,4})/i); return m ? 'FY' + m[1].slice(-2) : String(y || '').slice(0, 10); };
  const fmtN = (v, kind) => v == null ? '—' : kind === 'pct' ? `${v.toFixed(1)}%` : kind === 'ratio' ? `${v.toFixed(2)}x` : Math.abs(v) >= 1000 ? v.toLocaleString('en-IN', {maximumFractionDigits: 0}) : v.toFixed(1);
  const NAVY = '#1e3a5f', NAVY_L = '#c7d2e3', GREEN = '#22913f', GREEN_DK = '#0d3d21', AMBER = '#b45309', RED = '#be123c', GREY = '#94a3b8';

  // paired horizontal bars: rows [{label, prev, latest, abs}]
  function svgHBars(rows, years) {
    rows = rows.filter(r => r.prev != null || r.latest != null).slice(0, 7);
    if (!rows.length) return '';
    const W = 640, rowH = 30, labelW = 210, barW = W - labelW - 170, max = Math.max(1, ...rows.flatMap(r => [r.prev ?? 0, r.latest ?? 0]));
    const H = rows.length * rowH + 18;
    let g = `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px;display:block;font-family:inherit">`;
    g += `<rect x="${labelW}" y="2" width="14" height="6" fill="${NAVY_L}"/><text x="${labelW + 18}" y="8" font-size="9" fill="${GREY}">${esc(fy(years[0]) || 'prev')}</text>`;
    g += `<rect x="${labelW + 70}" y="2" width="14" height="6" fill="${NAVY}"/><text x="${labelW + 88}" y="8" font-size="9" fill="${GREY}">${esc(fy(years[1]) || 'latest')}</text>`;
    rows.forEach((r, i) => {
      const y = 18 + i * rowH;
      g += `<text x="0" y="${y + 17}" font-size="10.5" fill="#0f172a">${esc(r.label.slice(0, 36))}</text>`;
      if (r.prev != null) g += `<rect x="${labelW}" y="${y + 4}" width="${barW * r.prev / max}" height="8" fill="${NAVY_L}"/><text x="${labelW + barW * r.prev / max + 4}" y="${y + 11}" font-size="9" fill="${GREY}">${r.prev.toFixed(1)}%</text>`;
      if (r.latest != null) g += `<rect x="${labelW}" y="${y + 14}" width="${barW * r.latest / max}" height="10" fill="${NAVY}"/><text x="${labelW + barW * r.latest / max + 4}" y="${y + 22.5}" font-size="10" font-weight="700" fill="#0f172a">${r.latest.toFixed(1)}%${r.abs ? ` · Rs ${esc(r.abs)} cr` : ''}</text>`;
    });
    return g + '</svg>';
  }
  // grouped vertical bars: cats years, series [{name, vals, color}]
  function svgGrouped(cats, series, kind = 'pct') {
    series = series.filter(s => s.vals.some(v => v != null));
    if (!cats.length || !series.length) return '';
    const W = 420, H = 150, padL = 6, padB = 26, padT = 22, plotW = W - padL - 6, plotH = H - padB - padT;
    const max = Math.max(1, ...series.flatMap(s => s.vals.filter(v => v != null))) * 1.15;
    const groupW = plotW / cats.length, barW = Math.min(26, groupW * 0.7 / series.length);
    let g = `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px;display:block">`;
    let lx = padL; series.forEach(s => { g += `<rect x="${lx}" y="4" width="12" height="6" fill="${s.color}"/><text x="${lx + 16}" y="10" font-size="9" fill="${GREY}">${esc(s.name)}</text>`; lx += 16 + s.name.length * 5.6 + 14; });
    g += `<line x1="${padL}" y1="${H - padB}" x2="${padL + plotW}" y2="${H - padB}" stroke="#e2e8f0"/>`;
    cats.forEach((c, ci) => {
      const gx = padL + ci * groupW + (groupW - barW * series.length) / 2;
      g += `<text x="${padL + ci * groupW + groupW / 2}" y="${H - padB + 14}" font-size="10" text-anchor="middle" fill="${GREY}">${esc(fy(c))}</text>`;
      series.forEach((s, si) => { const v = s.vals[ci]; if (v == null) return; const bh = plotH * v / max; g += `<rect x="${gx + si * barW}" y="${H - padB - bh}" width="${barW * 0.86}" height="${bh}" fill="${s.color}"/><text x="${gx + si * barW + barW * 0.43}" y="${H - padB - bh - 3}" font-size="9" text-anchor="middle" fill="#0f172a">${fmtN(v, kind)}</text>`; });
    });
    return g + '</svg>';
  }
  // revenue bars with growth + margins
  function svgRevenue(years, rev, em, pm) {
    const pts = rev.filter(v => v != null); if (pts.length < 2) return '';
    const W = 420, H = 170, padL = 6, padB = 40, padT = 18, plotW = W - padL - 6, plotH = H - padB - padT, max = Math.max(...pts) * 1.12, slot = plotW / years.length, barW = Math.min(64, slot * 0.55);
    let g = `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px;display:block"><line x1="${padL}" y1="${H - padB}" x2="${padL + plotW}" y2="${H - padB}" stroke="#e2e8f0"/>`;
    years.forEach((y, i) => {
      const r = rev[i], cx = padL + i * slot + slot / 2;
      g += `<text x="${cx}" y="${H - padB + 14}" font-size="10.5" font-weight="700" text-anchor="middle" fill="#0f172a">${esc(fy(y))}</text>`;
      const sub = [em[i] != null ? `EBITDA ${em[i].toFixed(1)}%` : '', pm[i] != null ? `PAT ${pm[i].toFixed(1)}%` : ''].filter(Boolean).join('  ');
      g += `<text x="${cx}" y="${H - padB + 27}" font-size="9" text-anchor="middle" fill="${GREY}">${esc(sub)}</text>`;
      if (r == null) return;
      const bh = plotH * r / max;
      g += `<rect x="${cx - barW / 2}" y="${H - padB - bh}" width="${barW}" height="${bh}" fill="${NAVY}"/><text x="${cx}" y="${H - padB - bh - 4}" font-size="10" font-weight="700" text-anchor="middle" fill="#0f172a">${fmtN(r)}</text>`;
      if (i > 0 && rev[i - 1]) { const gr = (r / rev[i - 1] - 1) * 100; g += `<text x="${cx - slot / 2}" y="${padT}" font-size="10" font-weight="700" text-anchor="middle" fill="${gr >= 0 ? GREEN : RED}">${gr >= 0 ? '+' : ''}${gr.toFixed(0)}%</text>`; }
    });
    return g + '</svg>';
  }
  function kpiTile(label, years, vals, kind, higherBetter = true) {
    const nums = vals.filter(v => v != null); const latest = [...vals].reverse().find(v => v != null); const prev = [...vals.slice(0, -1)].reverse().find(v => v != null);
    let delta = '';
    if (latest != null && prev != null) {
      const d = latest - prev, good = higherBetter ? d >= 0 : d <= 0;
      const txt = kind === 'pct' ? `${d >= 0 ? '+' : ''}${(d * 100).toFixed(0)} bps` : kind === 'ratio' ? `${d >= 0 ? '+' : ''}${d.toFixed(2)}x` : (prev ? `${d >= 0 ? '+' : ''}${((latest / prev - 1) * 100).toFixed(0)}%` : '');
      delta = `<span style="color:${good ? GREEN : RED};font-weight:700;font-size:.7rem">${d >= 0 ? '▲' : '▼'} ${esc(txt)}</span>`;
    }
    let bars = '';
    if (nums.length) {
      const lo = Math.min(0, ...nums), hi = Math.max(0, ...nums), rng = (hi - lo) || 1, W = 100, H = 26, n = vals.length, gap = W / n, bw = Math.min(18, gap * 0.6), zero = H - (0 - lo) / rng * H;
      bars = `<svg viewBox="0 0 ${W} ${H + 10}" width="100%" style="display:block">` + vals.map((v, i) => { if (v == null) return ''; const top = H - (v - lo) / rng * H; const y0 = Math.min(top, zero), h = Math.max(1, Math.abs(zero - top)); const col = v < 0 ? (i === n - 1 ? RED : '#fecdd3') : (i === n - 1 ? NAVY : NAVY_L); return `<rect x="${i * gap + (gap - bw) / 2}" y="${y0}" width="${bw}" height="${h}" fill="${col}"/><text x="${i * gap + gap / 2}" y="${H + 9}" font-size="7" text-anchor="middle" fill="${GREY}">${esc(fy(years[i]))}</text>`; }).join('') + '</svg>';
    }
    return `<div class="tp-kpi"><div class="tp-kpi-l">${esc(label)}</div><div class="tp-kpi-v">${fmtN(latest, kind)} ${delta}</div>${bars}</div>`;
  }
  function svgStacked(parts, title) {
    parts = parts.filter(p => p.v > 0); const total = parts.reduce((a, p) => a + p.v, 0); if (!parts.length || total <= 0) return '';
    const W = 420, H = 34; let x = 0;
    let g = `<div class="tp-sub" style="font-weight:700;color:#475569">${esc(title)}</div><svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px;display:block">`;
    parts.forEach(p => { const w = W * p.v / total; g += `<rect x="${x}" y="0" width="${w}" height="16" fill="${p.color}" stroke="#fff"/>`; if (w > 30) g += `<text x="${x + w / 2}" y="12" font-size="9.5" font-weight="700" text-anchor="middle" fill="#fff">${(p.v / total * 100).toFixed(0)}%</text>`; x += w; });
    let lx = 0; parts.forEach(p => { g += `<rect x="${lx}" y="24" width="10" height="7" fill="${p.color}"/><text x="${lx + 13}" y="31" font-size="9" fill="${GREY}">${esc(p.label)} ${(p.v / total * 100).toFixed(0)}%</text>`; lx += 13 + (p.label.length + 4) * 5.6 + 12; });
    return g + '</svg>';
  }
  function svgTimeline(events) {
    events = events.filter(e => e.d).sort((a, b) => a.d - b.d).slice(0, 8); if (events.length < 2) return '';
    const W = 640, H = 96, x0 = 20, x1 = W - 20, t0 = events[0].d, span = Math.max(1, events[events.length - 1].d - t0), ay = 50;
    const xs = []; let last = -100; events.forEach(e => { let x = x0 + (x1 - x0) * (e.d - t0) / span; if (x - last < 12) x = last + 12; xs.push(x); last = x; }); const shift = Math.max(0, xs[xs.length - 1] - x1); 
    let g = `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:${W}px;display:block"><line x1="${x0}" y1="${ay}" x2="${x1}" y2="${ay}" stroke="${GREY}" stroke-width="1.5"/>`;
    events.forEach((e, i) => { const x = xs[i] - shift; const lane = i % 3; const yl = lane === 0 ? ay - 14 : lane === 1 ? ay + 26 : ay - 34; const anchor = x > x0 + (x1 - x0) * 0.72 ? 'end' : x < x0 + (x1 - x0) * 0.28 ? 'start' : 'middle';
      g += `<circle cx="${x}" cy="${ay}" r="6" fill="${e.color}" stroke="#fff" stroke-width="2"/><text x="${x}" y="${yl}" font-size="9.5" font-weight="700" text-anchor="${anchor}" fill="#0f172a">${esc(e.label.slice(0, 34))}</text><text x="${x}" y="${yl + 10}" font-size="8.5" text-anchor="${anchor}" fill="${GREY}">${e.d.toLocaleDateString('en-IN', {month: 'short', year: 'numeric'})}</text>`; });
    return g + '</svg>';
  }
  function testsStrip(findings) {
    const flags = {}; (findings || []).forEach(f => { flags[f.test_id] = f.flag || 'none'; });
    const names = {1: 'unique', 2: 'niche share', 3: 'share pays', 4: 'growth', 5: 'whose number', 6: 'unproven', 7: 'ratings', 8: 'period', 9: 'margin trap', 10: 'offer money', 11: 'concentration', 12: 'clock', 13: 'confidential'};
    let h = '<div class="tp-tests">';
    for (let i = 1; i <= 13; i++) { const fl = flags[i] || 'missing'; h += `<span class="tp-test tp-test-${fl}" title="Test ${i} · ${names[i]} · ${fl}">${i}</span>`; }
    const reds = Object.entries(flags).filter(([, v]) => v === 'red').map(([k]) => `${k} ${names[k]}`);
    return h + `</div><div class="tp-sub" style="justify-content:flex-end">13 tests · green ok · amber note · red flag${reds.length ? ' · red: ' + esc(reds.join(', ')) : ''}</div>`;
  }
  const parseDate = s => { const d = new Date(String(s || '')); if (!isNaN(d)) return d; const m = String(s || '').match(/(20\d\d)/); return m ? new Date(+m[1], 5, 30) : null; };
  let current = null;
  let fb = { tags: new Set(), sections: {} };

  async function api(url, opts) {
    const r = await fetch(url, Object.assign({credentials: 'same-origin', headers: {'Content-Type': 'application/json'}}, opts || {}));
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
    return d;
  }
  function open() { drawer.classList.add('open'); backdrop.classList.add('open'); drawer.setAttribute('aria-hidden', 'false'); document.body.style.overflow = 'hidden'; if (pageMain) pageMain.style.overflow = 'hidden'; }
  function close() { drawer.classList.remove('open'); backdrop.classList.remove('open'); drawer.setAttribute('aria-hidden', 'true'); document.body.style.overflow = ''; if (pageMain) pageMain.style.overflow = ''; }
  backdrop.addEventListener('click', close);
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && drawer.classList.contains('open')) close(); });

  // ── Brief rendering ────────────────────────────────────────────────────
  const tbl = (header, rows) => rows && rows.length
    ? `<table class="tp-tbl"><thead><tr>${header.map(h => `<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(r => `<tr>${r.map(c => `<td>${esc(c)}</td>`).join('')}</tr>`).join('')}</tbody></table>`
    : '<div class="note">not disclosed in DRHP</div>';
  const sec = (n, title, body, derived) => `<div class="tp-sec" id="tp-s${n}"><h4><span class="n">${n}</span>${esc(title)}${derived ? '<span class="d">derived from DRHP</span>' : ''}</h4>${body}</div>`;
  const note = t => t ? `<div class="note">${esc(t)}</div>` : '';

  function renderBrief(d) {
    const L = d.section_labels || {};
    const b = d.brief || {}, p1 = b.page1 || {}, p2 = b.page2 || {}, sc = d.screen || {}, derived = new Set(b.derived_fields || d.derived_fields || []);
    const y = (p1.s04_years || ['', '']).concat(['', '']);
    let h = `<div class="tp-band">PAGE 1 · THE BUSINESS <span>What it does and who buys it</span></div>`;
    h += sec('01', L.s01, `<p>${esc(p1.s01_one_line)}</p>`);
    h += sec('02', L.s02, `<p>${esc(p1.s02_what_it_does)}</p>`);
    h += sec('03', L.s03, `<p>${esc(p1.s03_how_it_makes_money)}</p>`);
    const rows04 = (p1.s04_revenue_split || []).map(r => ({label: r.segment + (r.is_trading ? ' (trading)' : ''), prev: num(r.prev_year_pct), latest: num(r.latest_year_pct), abs: num(r.latest_year_rs_cr) != null ? fmtN(num(r.latest_year_rs_cr)) : ''}));
    const ch04 = svgHBars(rows04, y);
    h += sec('04', L.s04 + (y[0] && y[1] ? ` · share of revenue, ${fy(y[0])} vs ${fy(y[1])}` : ''), (ch04 || tbl(['Product / segment', `${y[0]} Rs cr`, '%', `${y[1]} Rs cr`, '%', 'Source'],
      (p1.s04_revenue_split || []).map(r => [r.segment + (r.is_trading ? ' (trading)' : ''), r.prev_year_rs_cr, r.prev_year_pct, r.latest_year_rs_cr, r.latest_year_pct, r.source]))) + note(p1.s04_note));
    const util = t => { const v = num(t); if (v == null) return esc(t || 'n/d'); const c = v >= 75 ? GREEN : v >= 50 ? AMBER : RED; return `<span class="tp-util"><span class="tp-util-bar"><span style="width:${Math.min(100, v)}%;background:${c}"></span></span><b>${v.toFixed(0)}%</b></span>`; };
    h += sec('05', L.s05, ((p1.s05_plants || []).length ? `<table class="tp-tbl"><thead><tr><th>Location</th><th>What it makes</th><th>Installed capacity</th><th>Utilisation</th><th>Notes</th></tr></thead><tbody>${(p1.s05_plants || []).map(r => `<tr><td>${esc(r.location)}</td><td>${esc(r.what_it_makes)}</td><td>${esc(r.installed_capacity)}</td><td>${util(r.utilisation)}</td><td>${esc(r.notes)}</td></tr>`).join('')}</tbody></table>` : '<div class="note">not disclosed in DRHP</div>') + note(p1.s05_note));
    const cy = p1.s06_years || [];
    const crow = (lbl, vals) => [lbl].concat(cy.map((_, i) => (vals || [])[i] ?? ''));
    const ch06 = cy.length ? svgGrouped(cy, [{name: 'Largest', vals: (p1.s06_largest || []).map(num), color: NAVY}, {name: 'Top 5', vals: (p1.s06_top5 || []).map(num), color: GREEN}, {name: 'Top 10', vals: (p1.s06_top10 || []).map(num), color: NAVY_L}]) : '';
    const active06 = (p1.s06_active || []).filter(a => a && !/not disclosed/i.test(a));
    h += sec('06', L.s06 + ' · % of revenue', (ch06 || (cy.length ? tbl([''].concat(cy), [crow('Largest customer, % of revenue', p1.s06_largest), crow('Top 5, % of revenue', p1.s06_top5), crow('Top 10, % of revenue', p1.s06_top10)]) : '')) + note([active06.length ? `Active customers: ${active06.join(' / ')}.` : '', p1.s06_note, p1.s06_source ? `Source: ${p1.s06_source}` : ''].filter(Boolean).join(' ') || (cy.length ? '' : 'not disclosed in DRHP')));
    h += sec('07', L.s07, tbl(['The claim', 'Exact scope', 'Source', 'Commissioned by issuer?'], (p1.s07_claims || []).map(c => [c.claim, c.exact_scope, c.source, c.commissioned_by_issuer])) + note(p1.s07_note));
    h += sec('08', L.s08, `<p>${esc((p1.s08_competitors || []).map(c => `${c.name}${c.listed === 'yes' ? ' (listed)' : ''}${c.note ? ': ' + c.note : ''}`).join('; ') || 'not disclosed in DRHP')}</p>` + note(p1.s08_differentiation));

    h += `<div class="tp-band">PAGE 2 · THE NUMBERS AND THE OFFER <span>What it earns and what it is raising</span></div>`;
    const cols = p2.s09_columns || [];
    const rowmap = {}; (p2.s09_rows || []).forEach(r => { rowmap[(r.metric || '').toLowerCase()] = (r.values || []).map(num); });
    const series = (...keys) => { for (const [k, v] of Object.entries(rowmap)) if (keys.some(kk => k.includes(kk))) return cols.map((_, i) => v[i] ?? null); return cols.map(() => null); };
    const rev = series('revenue'), ebm = series('ebitda margin'), pam = series('pat margin'), roce = series('capital employed', 'roce'), ronw = series('net worth %', 'ronw', 'return on net worth', 'roe'), de = series('debt/equity', 'debt to equity', 'debt-equity');
    const kpis = cols.length ? `<div class="tp-kpis">${kpiTile('Revenue, Rs cr', cols, rev, 'cr')}${kpiTile('EBITDA margin', cols, ebm, 'pct')}${kpiTile('PAT margin', cols, pam, 'pct')}${kpiTile('RoCE', cols, roce, 'pct')}${kpiTile('RoNW', cols, ronw, 'pct')}${kpiTile('Debt / equity', cols, de, 'ratio', false)}</div>` : '';
    const ch09 = svgRevenue(cols, rev, ebm, pam);
    const secRows = (p2.s09_rows || []).filter(r => /ebitda$|^ebitda|^pat|profit after tax|net worth$|borrowing|cash conversion|cash from operations|operating cash|cfo/i.test((r.metric || '').replace(/,? ?rs cr/i, '')) && !/margin|equity|%/.test(r.metric || ''));
    h += sec('09', L.s09, kpis + `<div class="tp-grid2"><div>${ch09}</div><div>${tbl(['Rs crore'].concat(cols.map(fy)), secRows.map(r => [r.metric].concat(cols.map((_, i) => (r.values || [])[i] || '—'))))}</div></div>` + note(p2.s09_note));
    h += sec('10', L.s10, ((p2.s10_margin_moves || []).length ? `<table class="tp-tbl"><thead><tr><th>Period</th><th>Metric</th><th>Move</th><th>Mechanism</th><th>Quantified</th></tr></thead><tbody>${p2.s10_margin_moves.map(m => { const b = num(m.move_bps); return `<tr><td>${esc(m.period)}</td><td>${esc(m.metric)}</td><td style="color:${(b ?? 0) >= 0 ? GREEN : RED};font-weight:700;white-space:nowrap">${b == null ? '' : (b >= 0 ? '▲' : '▼')} ${esc(m.move_bps)}</td><td>${esc(m.mechanism || 'unexplained in DRHP')}</td><td>${esc(m.quantified)}</td></tr>`; }).join('')}</tbody></table>` : `<div class="tp-call tp-call-ok"><b>No margin move over 300 bps</b><div>${esc(p2.s10_note || 'No EBITDA or PAT margin move exceeded 300 basis points in the disclosed years.')}</div></div>`) + ((p2.s10_margin_moves || []).length ? note(p2.s10_note) : ''));
    h += sec('11', L.s11, `<p>${esc(p2.s11_forward_visibility || 'not disclosed in DRHP')}</p>`);
    // draw order: promoter, promoter group, PE/VC, institutional, other (matching is done on the most specific key first)
    const HOLDER = [['promoter', NAVY, 'Promoter'], ['promoter group', '#3b5b8a', 'Promoter group'], ['pe/vc', GREEN, 'PE/VC'], ['institutional', '#1d4ed8', 'Institutional'], ['other', GREY, 'Other']];
    const holderKey = ht => ht.includes('group') ? 'promoter group' : (HOLDER.find(([key]) => ht.includes(key)) || HOLDER[4])[0];
    const buckets = {}; (p2.s12_cap_table || []).forEach(c => { const v = num(c.pct_pre_issue); if (v == null) return; const k = holderKey((c.holder_type || 'other').toLowerCase()); buckets[k] = (buckets[k] || 0) + v; });
    const tot = Object.values(buckets).reduce((a, b) => a + b, 0); if (tot > 0 && tot < 99.5) buckets.other = (buckets.other || 0) + (100 - tot);
    const ch12 = svgStacked(HOLDER.filter(([k]) => buckets[k]).map(([k, color, label]) => ({label, v: buckets[k], color})), 'Pre-issue holding by type');
    h += sec('12', L.s12, ch12 + tbl(['Shareholder', '% pre-issue', 'Type', 'Year in', 'Avg cost / share', 'Source'], (p2.s12_cap_table || []).map(c => [c.shareholder, c.pct_pre_issue, c.holder_type, c.year_in, c.avg_cost_per_share, c.source])) + note(p2.s12_last_valuation));
    const objs = p2.s13_objects || [], objTotal = objs.reduce((a, o) => a + (num(o.rs_cr) || 0), 0), maxObj = Math.max(1, ...objs.map(o => num(o.rs_cr) || 0));
    const ofsRs = (p2.s13_ofs || []).reduce((a, o) => a + (/share/i.test(o.rs_cr_or_shares || '') ? 0 : (num(o.rs_cr_or_shares) || 0)), 0);
    let offerViz = '';
    if (objTotal && ofsRs) offerViz = svgStacked([{label: 'Fresh issue', v: objTotal, color: GREEN}, {label: 'Offer for sale', v: ofsRs, color: AMBER}], 'Fresh vs OFS, Rs cr');
    else if (objTotal && !(p2.s13_ofs || []).length) offerViz = `<div class="tp-call tp-call-ok"><b>100% fresh issue</b><div>Nobody is selling: a real fundraise.</div></div>`;
    const objTbl = objs.length ? `<table class="tp-tbl"><thead><tr><th>Object of the fresh issue</th><th>Rs cr</th><th style="width:26%"></th><th>Starts paying off</th></tr></thead><tbody>${objs.map(o => { const v = num(o.rs_cr); return `<tr><td>${esc(o.object)}</td><td>${v == null ? esc(o.rs_cr || '—') : fmtN(v)}</td><td>${v ? `<span class="tp-util-bar" style="width:100%"><span style="width:${100 * v / maxObj}%;background:${/general corporate/i.test(o.object) ? GREY : GREEN}"></span></span>` : ''}</td><td>${esc(o.starts_paying_off)}</td></tr>`; }).join('')}</tbody></table>` : '';
    h += sec('13', L.s13, `<p>${esc(p2.s13_offer_summary)}</p>` + offerViz + objTbl + ((p2.s13_ofs || []).length ? tbl(['Selling shareholder', 'Amount', '% of their holding', 'Promoter or investor', 'Source'], p2.s13_ofs.map(o => [o.seller, o.rs_cr_or_shares, o.pct_of_holding, o.holder_type, o.source])) : '') + note(p2.s13_note));
    const evs = (p2.s14_ratings || []).map(r => { const act = (r.action || '').toLowerCase(); const bad = /downgrad|not co|withdraw|suspend/.test(act) || !!(r.red_flag || '').trim() && !/^(no|none)$/i.test(r.red_flag.trim()); return {d: parseDate(r.date), label: `${r.agency || ''} ${r.rating || ''} · ${r.action || ''}`.trim(), color: bad ? RED : (/upgrad/.test(act) ? AMBER : GREEN)}; });
    const ch14 = svgTimeline(evs);
    const flags14 = (p2.s14_ratings || []).map(r => (r.red_flag || '').trim()).filter(f => f && !/^(no|none)$/i.test(f));
    h += sec('14', L.s14, (ch14 || ((p2.s14_ratings || []).length ? tbl(['Agency', 'Date', 'Rating', 'Outlook', 'Action', 'Remark / red flag'], p2.s14_ratings.map(r => [r.agency, r.date, r.rating, r.outlook, r.action, r.red_flag || r.note])) : '')) + (flags14.length ? `<div class="note" style="color:${RED}"><b>Red flags:</b> ${esc(flags14.slice(0, 3).join('; '))}</div>` : '') + note(p2.s14_note || ((p2.s14_ratings || []).length ? '' : 'no ratings found')));
    h += sec('15', L.s15, `<div class="tp-grid3">${(p2.s15_risks || []).slice(0, 3).map((r, i) => `<div class="tp-call ${i === 0 ? 'tp-call-red' : ''}"><b>Risk ${i + 1}</b><div>${esc(r)}</div></div>`).join('')}</div>` + note(p2.s15_note), derived.has('s15'));
    h += sec('16', L.s16, `<p>${esc(p2.s16_legal)}</p>` + ((p2.s16_related_party || []).length ? tbl(['Related party', 'Revenue %', 'Purchases %', 'Other', 'Source'], p2.s16_related_party.map(r => [r.year, r.revenue_pct, r.purchases_pct, r.other, r.source])) : ''));
    h += sec('17', L.s17, `<p>${esc(p2.s17_status)}</p>`, derived.has('s17'));

    h += `<div class="tp-screen"><div class="tp-h" style="color:#1e3a5f;">Screen · two verdicts, kept separate</div><dl style="margin:0;">
      <dt>Moat</dt><dd><b>${esc(sc.moat_verdict)}</b>. ${esc(sc.moat_reason)}</dd>
      <dt>Action</dt><dd><b>${esc(sc.action_verdict)}</b>. ${esc(sc.action_reason)}</dd>
      ${sc.deciding_fact ? `<dt>Deciding fact</dt><dd>${esc(sc.deciding_fact)}</dd>` : ''}
      ${(sc.traps_flagged || []).length ? `<dt>Traps flagged</dt><dd>${esc(sc.traps_flagged.join('; '))}</dd>` : ''}
      ${(sc.open_questions || []).length ? `<dt>Open questions</dt><dd>${esc(sc.open_questions.join('; '))}${sc.who_can_answer ? ` <span class="note">(who can answer: ${esc(sc.who_can_answer)})</span>` : ''}</dd>` : ''}
      <dt>Confidence</dt><dd>${esc(sc.confidence)}</dd></dl></div>`;
    h += `<details class="tp-findings"><summary>The 13 tests (${(d.findings || []).length} findings)</summary>${(d.findings || []).map(f => `<div class="tp-finding"><b>${f.test_id}. ${esc(f.title)}</b> ${f.flag && f.flag !== 'none' ? `<span class="fl-${esc(f.flag)}">[${esc(f.flag)}]</span>` : ''}<div>${esc(f.answer)}</div>${(f.evidence || []).map(e => `<q>${esc(e.quote)} — ${esc(e.source)}</q>`).join('')}${f.where_looked ? `<div class="wl">Where we looked: ${esc(f.where_looked)}</div>` : ''}</div>`).join('')}</details>`;
    return h;
  }

  // ── Side panel ────────────────────────────────────────────────────────
  function renderSide(d) {
    const canReview = d.can_review && ['pending_review', 'rejected'].includes(d.status);
    const L = d.section_labels || {};
    let h = '';
    if (d.can_review) {
      h += `<div class="card"><div class="tp-h">Review</div>`;
      if (canReview) {
        h += `<div style="display:flex;gap:8px;margin-bottom:10px;"><button type="button" class="tp-btn-approve" id="tpApproveToggle"><i class="bi bi-check2-circle me-1"></i>Approve…</button><button type="button" class="tp-btn-reject" id="tpRejectToggle"><i class="bi bi-x-circle me-1"></i>Reject…</button></div>
          <div style="font-size:.74rem;color:#64748b;margin-bottom:6px;">Approving records that this research approach and structure were acceptable; tell the agent what worked and it will keep doing it. A rejection must say what was wrong; the agent learns from both.</div>
          <div id="tpRejectForm" style="display:none;" data-mode="">
            <label class="tp-h" style="margin-top:8px;" id="tpOverallLabel">What should change</label>
            <textarea id="tpOverall" class="form-control" rows="4" style="font-size:.8rem;" placeholder="What was incorrect or missing, what research should have been done, which sections were not useful, what to add or remove, whether the analysis, structure, style or conclusions need to change…"></textarea>
            <label class="tp-h" style="margin-top:10px;">Tags</label>
            <div class="tp-tags" id="tpTags">${(d.review_tags || []).map(t => `<span class="tp-tag" data-tag="${esc(t)}">${esc(t.replace(/_/g, ' '))}</span>`).join('')}</div>
            <label class="tp-h" style="margin-top:10px;">Section by section <span style="font-weight:500;text-transform:none;letter-spacing:0;">(optional: thumbs, then a comment)</span></label>
            <div class="tp-secfb" id="tpSecFb">${Object.keys(L).map(k => `<div class="lbl">${esc(k === 'screen' ? 'Screen' : k.replace('s0', '').replace('s', ''))} · ${esc(L[k])}</div><div class="rt" data-key="${k}"><button type="button" data-r="good" title="good">&#128077;</button><button type="button" data-r="bad" title="needs work">&#128078;</button></div><input type="text" data-key="${k}" placeholder="comment on ${esc(L[k])}…">`).join('')}</div>
            <label style="display:flex;gap:8px;align-items:center;font-size:.8rem;margin-top:10px;" id="tpRegenWrap"><input type="checkbox" id="tpRegen" class="form-check-input" checked> Regenerate a new version with this feedback</label>
            <div style="margin-top:10px;padding-top:10px;border-top:1px solid #e2e8f0;">
              <label class="tp-h">Your verdict on the company <span style="font-weight:500;text-transform:none;letter-spacing:0;">(optional; feeds the divergence log)</span></label>
              <div style="display:flex;gap:6px;"><select id="tpCompanyVerdict" class="form-select form-select-sm" style="font-size:.78rem;max-width:130px;"><option value="">—</option><option value="accept">Accept</option><option value="hold">Hold</option><option value="reject">Reject</option></select><input type="text" id="tpCompanyReason" class="form-control form-control-sm" style="font-size:.78rem;" placeholder="one line on why"></div>
            </div>
            <button type="button" class="tp-btn-reject" id="tpRejectSubmit" style="margin-top:12px;width:100%;">Submit rejection</button>
            <button type="button" class="tp-btn-approve" id="tpApproveSubmit" style="margin-top:12px;width:100%;display:none;">Confirm approval</button>
          </div>`;
      } else if (d.status === 'approved') {
        h += `<div style="font-size:.8rem;color:#047857;"><i class="bi bi-check-circle-fill me-1"></i>Approved by ${esc(d.reviewed_by || '')} on ${fmt(d.reviewed_at)}.</div>`;
      } else if (d.status === 'regeneration_required') {
        h += `<div style="font-size:.8rem;color:#4338ca;"><span class="st-tp-spin"></span> Regeneration requested by ${esc(d.reviewed_by || '')}; a new version will appear here when ready.</div>`;
      } else if (d.status === 'superseded') {
        h += `<div style="font-size:.8rem;color:#64748b;">This version was superseded. Use the version switcher above to open the latest.</div>`;
      }
      h += `</div>`;
    }
    h += `<div class="card"><div class="tp-h">Review history</div>${(d.reviews || []).length ? d.reviews.map(r => `<div class="tp-review ${esc(r.decision)}"><div><b>${r.decision === 'approve' ? 'Approved' : 'Rejected'}</b> v${(d.versions.find(v => v.id === r.two_pager_id) || {}).version || '?'} <span class="who">· ${esc(r.reviewer)} · ${fmt(r.created_at)}${r.regenerate ? ' · regeneration requested' : ''}</span></div>${r.overall_feedback ? `<div>${esc(r.overall_feedback)}</div>` : ''}${(r.tags || []).length ? `<div class="who">tags: ${esc(r.tags.join(', '))}</div>` : ''}${r.section_feedback ? Object.entries(r.section_feedback).filter(([, v]) => v.comment || v.rating).map(([k, v]) => `<div class="who">${esc(k)}: ${esc(v.rating)} ${esc(v.comment || '')}</div>`).join('') : ''}${r.company_verdict ? `<div class="who">company: ${esc(r.company_verdict)} — ${esc(r.company_verdict_reason || '')}</div>` : ''}${r.lessons && r.lessons.length ? `<div class="who">${r.lessons.length} lesson update${r.lessons.length > 1 ? 's' : ''} distilled</div>` : ''}</div>`).join('') : '<div class="tp-meta">No reviews yet.</div>'}</div>`;
    return h;
  }

  function renderHead(d) {
    const pill = (l, v, c) => `<span class="tp-pill" style="background:${c || '#64748b'}">${esc(l)}: ${esc(v || '?')}</span>`;
    return `<div style="min-width:0;flex:1;">
        <div class="tp-title">${esc(d.company_name)}</div>
        <div class="tp-sub">
          <span class="tp-ver">${(d.versions || []).map(v => `<button type="button" data-v="${v.id}" class="${v.id === d.id ? 'on' : ''}" title="${esc(v.status)} · ${fmt(v.generated_at)}">v${v.version}</button>`).join('')}</span>
          <span>DRHP listed ${fmtD(d.filing && d.filing.report_date)}</span>
          ${d.filing && d.filing.sebi_page_url ? `<a href="${esc(d.filing.sebi_page_url)}" target="_blank" rel="noopener">SEBI page</a>` : ''}
          <span class="tp-ver" style="margin-left:6px"><button type="button" data-view="brief" class="${view === 'brief' ? 'on' : ''}">Brief</button><button type="button" data-view="pdf" class="${view === 'pdf' ? 'on' : ''}">PDF</button></span>
          ${d.pdf_url ? `<a href="${esc(d.pdf_url)}" target="_blank" rel="noopener"><i class="bi bi-file-earmark-pdf me-1"></i>Download PDF</a>` : ''}
          ${d.md_url ? `<a href="${esc(d.md_url)}" rel="noopener">Markdown</a>` : ''}
        </div>
      </div>
      <div style="display:flex;flex-direction:column;gap:4px;align-items:flex-end;">
        <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;justify-content:flex-end;">
          ${pill('Moat', d.moat_verdict, MOAT[d.moat_verdict])}${pill('Action', d.action_verdict, ACTION[d.action_verdict])}${pill('Confidence', d.confidence, '#475569')}
          <button type="button" class="tp-close" id="tpClose" aria-label="Close">×</button>
        </div>
        ${testsStrip(d.findings)}
      </div>`;
  }

  async function load(id) {
    head.innerHTML = '<div class="tp-title">Loading…</div>'; main.innerHTML = ''; side.innerHTML = '';
    open();
    try {
      const d = await api(`/ipo/agent/api/two-pagers/${id}`);
      current = d; fb = { tags: new Set(), sections: {} };
      renderMain(d);
      main.scrollTop = 0;
    } catch (err) { head.innerHTML = `<div class="tp-title">Could not load</div><button type="button" class="tp-close" id="tpClose">×</button>`; main.innerHTML = `<p style="color:#be123c">${esc(err.message)}</p>`; }
  }
  function renderMain(d) {
    head.innerHTML = renderHead(d);
    side.innerHTML = renderSide(d);
    if (view === 'pdf' && d.pdf_url) {
      main.innerHTML = `<div class="tp-pdfbar">Two-page PDF · v${esc(d.version)} · <a href="${esc(d.pdf_url)}" target="_blank" rel="noopener">open in a new tab</a> if it does not display below.</div><iframe class="tp-pdf" src="${esc(d.pdf_url)}#view=FitH" title="Two-pager PDF"></iframe>`;
      main.style.padding = '0';
    } else {
      main.style.padding = '';
      main.innerHTML = renderBrief(d);
    }
  }
  window.stOpenTwoPager = load;

  async function submit(decision) {
    if (!current) return;
    const payload = { decision };
    payload.overall_feedback = ($('#tpOverall') || {}).value || '';
    payload.tags = [...fb.tags];
    payload.section_feedback = {};
    Object.entries(fb.sections).forEach(([k, v]) => { if (v.rating || v.comment) payload.section_feedback[k] = v; });
    $('#tpSecFb') && $('#tpSecFb').querySelectorAll('input[data-key]').forEach(i => { if (i.value.trim()) { payload.section_feedback[i.dataset.key] = Object.assign({}, payload.section_feedback[i.dataset.key] || {}, {comment: i.value.trim()}); } });
    payload.regenerate = decision === 'reject' && !!($('#tpRegen') && $('#tpRegen').checked);
    payload.company_verdict = ($('#tpCompanyVerdict') || {}).value || '';
    payload.company_verdict_reason = ($('#tpCompanyReason') || {}).value || '';
    try {
      const r = await api(`/ipo/agent/api/two-pagers/${current.id}/review`, {method: 'POST', body: JSON.stringify(payload)});
      toast(decision === 'approve' ? (payload.overall_feedback ? 'Approved with feedback. The agent will keep what you liked.' : 'Approved. The agent will treat this brief as an exemplar.') : (r.regenerate ? 'Rejected. A new version is being generated with your feedback.' : 'Rejected. Feedback saved for the agent.'));
      await load(current.id);
      if (window.stReload) window.stReload();
    } catch (err) { toast(err.message, 'error'); }
  }

  drawer.addEventListener('click', async e => {
    if (e.target.closest('#tpClose')) return close();
    const vw = e.target.closest('.tp-ver button[data-view]');
    if (vw) { view = vw.dataset.view; if (current) renderMain(current); return; }
    const vb = e.target.closest('.tp-ver button[data-v]');
    if (vb) return load(parseInt(vb.dataset.v, 10));
    const setMode = (mode) => {
      const f = $('#tpRejectForm'); if (!f) return;
      const same = f.dataset.mode === mode && f.style.display !== 'none';
      f.style.display = same ? 'none' : 'block';
      if (same) return;
      f.dataset.mode = mode;
      const approve = mode === 'approve';
      $('#tpOverallLabel').textContent = approve ? 'What worked well (optional)' : 'What should change';
      $('#tpOverall').placeholder = approve
        ? 'What you liked: the research that was on point, sections that read well, the level of detail, how the verdict was argued… the agent will keep doing it.'
        : 'What was incorrect or missing, what research should have been done, which sections were not useful, what to add or remove, whether the analysis, structure, style or conclusions need to change…';
      $('#tpRegenWrap').style.display = approve ? 'none' : 'flex';
      $('#tpRejectSubmit').style.display = approve ? 'none' : 'block';
      $('#tpApproveSubmit').style.display = approve ? 'block' : 'none';
    };
    if (e.target.closest('#tpApproveToggle')) { setMode('approve'); return; }
    if (e.target.closest('#tpRejectToggle')) { setMode('reject'); return; }
    if (e.target.closest('#tpRejectSubmit')) return submit('reject');
    if (e.target.closest('#tpApproveSubmit')) return submit('approve');
    const tag = e.target.closest('.tp-tag');
    if (tag) { tag.classList.toggle('on'); tag.classList.contains('on') ? fb.tags.add(tag.dataset.tag) : fb.tags.delete(tag.dataset.tag); return; }
    const rt = e.target.closest('.tp-secfb .rt button');
    if (rt) {
      const key = rt.parentElement.dataset.key, r = rt.dataset.r;
      const cur = fb.sections[key] || {};
      const same = cur.rating === r;
      fb.sections[key] = Object.assign({}, cur, {rating: same ? '' : r});
      rt.parentElement.querySelectorAll('button').forEach(b => b.classList.remove('on-good', 'on-bad'));
      if (!same) rt.classList.add(r === 'good' ? 'on-good' : 'on-bad');
      const inp = $(`#tpSecFb input[data-key="${key}"]`);
      if (inp) inp.classList.toggle('show', !same || !!inp.value);
      return;
    }
  });
  side.addEventListener('input', e => {
    const inp = e.target.closest('.tp-secfb input[data-key]');
    if (inp) fb.sections[inp.dataset.key] = Object.assign({}, fb.sections[inp.dataset.key] || {}, {comment: inp.value});
  });
});
