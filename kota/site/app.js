/* KOTA explorer app. The data is the gzip JSON bundle in #kota-bundle (and one history bundle per
   release in script.kota-history); nothing loads from the network. Every view uses the global
   selection: release, attribution, affiliation, subsystem rule and the included subsystems. */
'use strict';
(function () {
  const SCHEMA = 2;
  const VL = 'https://vega.github.io/schema/vega-lite/v5.json';
  let B = null;
  const S = {};
  const charts = [];
  const cache = new Map();
  const HIST = new Map();
  const SWB = new Map();
  const SWD = new Map();
  let tableLimit = 100;
  let renderToken = 0;

  // ---------- small helpers ----------
  const el = (tag, props, ...kids) => {
    const e = document.createElement(tag);
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v == null || v === false) continue;
        if (k === 'class') e.className = v;
        else if (k === 'text') e.textContent = v;
        else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
        else e.setAttribute(k, v === true ? '' : String(v));
      }
    }
    for (const c of kids.flat(Infinity)) {
      if (c == null || c === false) continue;
      e.append(c instanceof Node ? c : String(c));
    }
    return e;
  };
  const svgEl = (tag, attrs, ...kids) => {
    const e = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v != null) e.setAttribute(k, String(v));
    for (const c of kids.flat()) if (c != null) e.append(c instanceof Node ? c : String(c));
    return e;
  };
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const isNum = (x) => typeof x === 'number' && isFinite(x);
  const fInt = (x) => (isNum(x) ? Math.round(x).toLocaleString('en-US') : '–');
  const fNum = (x, d = 2) => (isNum(x) ? x.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d }) : '–');
  const fPct = (x, d = 1) => (isNum(x) ? (x * 100).toFixed(d) + '%' : '–');
  const fBig = (x) => {
    if (!isNum(x)) return '–';
    if (x >= 1e6) return (x / 1e6).toFixed(x >= 1e8 ? 0 : 1) + ' M';
    if (x >= 1e4) return (x / 1e3).toFixed(0) + ' k';
    return fInt(x);
  };
  const fSigned = (x, d = 2) => (isNum(x) ? (x > 0 ? '+' : '') + fNum(x, d) : '–');
  const median = (a) => quantile(a, 0.5);
  function quantile(arr, q) {
    const a = arr.filter(isNum).sort((x, y) => x - y);
    if (!a.length) return null;
    const pos = (a.length - 1) * q, lo = Math.floor(pos), hi = Math.ceil(pos);
    return a[lo] + (a[hi] - a[lo]) * (pos - lo);
  }
  const uniq = (a) => [...new Set(a)];
  const sum = (a) => a.reduce((s, x) => s + (isNum(x) ? x : 0), 0);
  const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
  const plural = (n, w, ws) => `${fInt(n)} ${n === 1 ? w : (ws || w + 's')}`;

  // ---------- vocabulary ----------
  const RULE_LABEL = {
    'maintainers-section': 'MAINTAINERS sections',
    'maintainers-list': 'MAINTAINERS lists (communities)',
    'patchflow-tree-top-2y': 'maintainer trees, pulled by Linus (2 years)',
    'patchflow-tree-leaf-2y': 'maintainer trees, applying tree (2 years)',
  };
  const ruleShort = (r) => RULE_LABEL[r] || (r.startsWith('adaptive-dir') ? 'adaptive folders' : r);
  const ruleLabel = (r) => `${ruleShort(r)} (${r})`;
  const FOLDER_RULE = (r) => r.startsWith('adaptive-dir');
  const RULE_ORDER = (r) => ['maintainers-section', 'adaptive-dir', 'patchflow-tree-top', 'patchflow-tree-leaf', 'maintainers-list']
    .findIndex((p) => r.startsWith(p));
  const ATTR_LABEL = {
    'cregit-tokens': 'tokens (cregit-tokens)',
    'git-blame-lines-c100': 'lines, git blame -C100',
    'git-blame-lines-plain': 'lines, plain git blame',
    'history-token-lineages': 'all-time token lineages (contribution)',
    'history-commits': 'file changes of commits (contribution)',
  };
  const attrLabel = (a) => ATTR_LABEL[a] || a;
  const expLabel = (e) => {
    if (!e) return '';
    if (e.startsWith('share ')) return `share rule, τ = ${e.slice(6)}`;
    if (e === 'doa-avelino-2016') return 'DOA (Avelino et al. 2016)';
    return e;
  };
  const PSEUDO = [
    ['x_independent', 'independent', 'developers with no firm'],
    ['x_free_provider', 'free-provider', 'e-mail addresses of free mail providers'],
    ['x_pre_git_import', 'pre-git-import', 'the first git commit of 2005'],
    ['x_unknown', 'unknown', 'e-mail addresses with no organization'],
  ];
  const PF_CLASSES = [
    ['Hoarded', 'PF 1', '--pf-hoarded', '#fff'],
    ['Transitioning', 'PF 2', '--pf-transitioning', null],
    ['Team', 'PF 3 to 5', '--pf-team', null],
    ['Community', 'PF more than 5', '--pf-community', null],
  ];
  const KW = 'kernel-wide (all files)';

  const VIEWS = [
    { id: 'overview', title: 'Overview', group: 'Selection' },
    { id: 'subsystem', title: 'Subsystem', group: 'Selection' },
    { id: 'measures', title: 'Measures', group: 'Selection' },
    { id: 'heat-tree', title: 'Heat tree', group: 'Selection' },
    { id: 'orgs', title: 'Organizations', group: 'Selection' },
    { id: 'expert', title: 'Expert rule', group: 'Selection' },
    { id: 'patchflow', title: 'Patch flow', group: 'Release' },
    { id: 'history', title: 'History', group: 'Release' },
    { id: 'method', title: 'Method', group: 'Reference' },
    { id: 'tree-names', title: 'Tree names', group: 'Reference' },
    { id: 'limits', title: 'Limitations', group: 'Reference' },
    { id: 'glossary', title: 'Glossary', group: 'Reference' },
  ];

  // ---------- data access ----------
  const relOf = (tag) => B.releases.find((r) => r.tag === tag) || null;
  const R = () => relOf(S.rel) || B.releases[0];
  const meta = () => R().meta;
  const comboKey = () => [S.attr, S.ident, S.aff].join('|');
  const baseKey = (rule = S.rule) => [S.attr, S.ident, S.aff, rule].join('|');
  // With a unit filter (S.ft, e.g. code), the keys of the filtered rows end in '#<filter>'; where
  // those rows do not exist, the page keeps the rows of all files.
  const ftOn = (rel = R(), rule = S.rule) => S.ft !== 'all' && !!rel.subsystems[baseKey(rule) + '#' + S.ft];
  const ftPart = (rel = R(), rule = S.rule) => (ftOn(rel, rule) ? '#' + S.ft : '');
  // With a date window (S.dw, kota.stages.date_window), the keys end in '@<window>', after the
  // unit filter. Only the contribution values (history attributions) have a window; where the
  // rows of the window do not exist, the page keeps the rows of the whole history.
  const HISTORY_ATTRS = ['history-token-lineages', 'history-commits'];
  const dwOn = (rel = R(), rule = S.rule) => S.dw !== 'all' && !!rel.subsystems[baseKey(rule) + ftPart(rel, rule) + '@' + S.dw];
  const subKey = (rule = S.rule, rel = R()) => baseKey(rule) + ftPart(rel, rule) + (dwOn(rel, rule) ? '@' + S.dw : '');
  const dwOf = (rel = R(), rule = S.rule) => (dwOn(rel, rule) ? S.dw : 'all');
  const dwEnd = (t) => String(t).replace('T00:00:00', '');
  const dwLabel = (name, rel = R()) => {
    const w = (rel.date_windows || []).find((x) => x.name === name);
    if (!w) return 'the whole history up to the tag';
    return `${w.start ? 'after ' + dwEnd(w.start) : 'no start'}, ${w.end ? 'up to and including ' + dwEnd(w.end) : 'no end'} (author time)`;
  };
  const FT_LABEL = { all: 'all files', code: 'code files only' };
  const ftLabel = (f) => FT_LABEL[f] || f;
  const defaultExp = () => `${meta().default_expert.rule} ${meta().default_expert.tau}`;
  // The sweep of a release is in the main bundle, or (sweep_lazy) in script.kota-sweep: then the
  // bundle has the expert rules of each key only, and SWD the decoded sweep (loadSweeps).
  const sweepFor = (rel = R(), rule = S.rule) => {
    const k = subKey(rule, rel);
    return ((rel.sweep_lazy && SWD.has(rel.tag) ? SWD.get(rel.tag) : rel.expert_sweep)[k]) || null;
  };
  const ftOf = (rel = R(), rule = S.rule) => (ftOn(rel, rule) ? S.ft : 'all');
  const expOptions = () => { const s = sweepFor(); return s ? s.experts : [defaultExp()]; };
  const ADAPT = (name) => (B.text.adapters[name] || (name.startsWith('adaptive-dir') ? B.text.adapters['adaptive-dir'] : null) || name);
  const namesOf = (rel = R(), rule = S.rule) => rel.names[rule] || [];
  const firmName = (rel, i) => { const id = rel.firm_ids[i]; return (rel.firm_labels && rel.firm_labels[id]) || id; };
  const firmLabel = (rel, id) => (rel.firm_labels && rel.firm_labels[id]) || id;
  const subInfo = (name, rel = R(), rule = S.rule) => ((rel.sub_labels || {})[rule] || {})[name] || null;
  const subText = (name, rel = R(), rule = S.rule) => { const x = subInfo(name, rel, rule); return x ? x[0] : name; };
  const treeNameNote = (x) => ({ maintainers: `name: the MAINTAINERS section ${x[2]}, whose T: line is this tree`,
    hand: `name: KOTA's hand table of tree names (${x[2] || 'no reason given'})`, fixed: 'name: fixed by KOTA',
    none: `no name: ${x[2] || 'no MAINTAINERS section has this tree in a T: line'}` })[x[1]] || '';
  const subByText = (v, rel = R(), rule = S.rule) => (rel.names[rule] || []).find((n) => n === v || subText(n, rel, rule) === v) || null;

  function rowsOf(rel = R(), rule = S.rule, exp = S.exp) {
    const key = `rows#${rel.tag}#${subKey(rule, rel)}#${exp}`;
    if (cache.has(key)) return cache.get(key);
    const t = rel.subsystems[subKey(rule, rel)];
    const names = namesOf(rel, rule);
    const out = [];
    if (t) {
      const cols = Object.keys(t);
      const sw = sweepFor(rel, rule);
      const ei = sw && sw.p_tf && exp !== `${rel.meta.default_expert.rule} ${rel.meta.default_expert.tau}` ? sw.experts.indexOf(exp) : -1;
      for (let i = 0; i < names.length; i++) {
        if (!isNum(t.units[i])) continue;
        const r = { i, name: names[i] };
        for (const c of cols) r[c] = t[c][i];
        if (ei >= 0) { r.p_tf = sw.p_tf[ei][i]; r.f_tf = sw.f_tf[ei][i]; }
        r.ratio = r.f_tf ? r.p_tf / r.f_tf : null;
        r.log2_ratio = r.f_tf && r.p_tf ? Math.log2(r.p_tf / r.f_tf) : null;
        r.reversed = !!(r.f_tf && isNum(r.p_tf) && r.p_tf < r.f_tf);
        out.push(r);
      }
      if (ei >= 0) for (const c of ['p_tf', 'f_tf']) intRanks(out, c);
      setPositions(out, 'ratio', (r) => frac(r.p_tf, r.f_tf));
      setPositions(out, 'log2_ratio', (r) => (r.p_tf > 0 ? frac(r.p_tf, r.f_tf) : null));
    }
    cache.set(key, out);
    return out;
  }
  // Ranks as kota.metrics.position: rank 1 = highest value, equal values share a rank. Used for
  // the truck factor of another expert rule, an integer; a row with no rank keeps none.
  function intRanks(list, c) {
    const vals = list.filter((r) => isNum(r['rk_' + c]) && Number.isInteger(r[c])).map((r) => r[c]).sort((a, b) => b - a);
    const first = new Map();
    vals.forEach((v, j) => { if (!first.has(v)) first.set(v, j + 1); });
    for (const r of list) r['rk_' + c] = isNum(r['rk_' + c]) && Number.isInteger(r[c]) ? first.get(r[c]) : null;
  }
  // Position of a row among the rows of its list (all subsystems of the rule), from the integer
  // ranks of the bundle: higher = rank - 1, equal = rows of the same rank, lower = the rest.
  function posOf(r, c, list = rows()) {
    if (!list.rankStats) {
      const st = {};
      for (const x of list) for (const k of Object.keys(x)) if (k.startsWith('rk_') && isNum(x[k])) {
        const s = st[k] || (st[k] = { n: 0, eq: new Map() });
        s.n++; s.eq.set(x[k], (s.eq.get(x[k]) || 0) + 1);
      }
      list.rankStats = st;
    }
    const rk = r && r['rk_' + c], s = list.rankStats['rk_' + c];
    if (!isNum(rk) || !s) return null;
    const equal = s.eq.get(rk), lower = s.n - (rk - 1) - equal;
    return { rank: rk, n: s.n, lower, equal, pct: (2 * lower + equal) / (2 * s.n) };
  }
  const fPos = (p) => (p ? `${fInt(p.rank)} of ${fInt(p.n)}${p.equal > 1 ? ` (tie of ${fInt(p.equal)})` : ''} · percentile ${fNum(100 * p.pct, 1)}` : '–');
  // Positions computed in the page, as kota.metrics.position: a value is an integer or a fraction
  // [numerator, denominator] of integers (denominator above 0); null is no value. The order
  // decisions compare BigInt cross products of integers. A float value throws a TypeError.
  function exactPositions(vals) {
    const big = (x) => { if (!Number.isInteger(x)) throw new TypeError(`a position needs integers, not ${x}`); return BigInt(x); };
    const ks = vals.map((v) => (v == null ? null : Array.isArray(v) ? [big(v[0]), big(v[1])] : [big(v), 1n]));
    for (const k of ks) if (k && k[1] <= 0n) throw new RangeError('a fraction needs a denominator above 0');
    const cmp = (a, b) => { const x = a[0] * b[1], y = b[0] * a[1]; return x < y ? -1 : x > y ? 1 : 0; };
    const idx = ks.map((k, j) => j).filter((j) => ks[j]).sort((a, b) => cmp(ks[a], ks[b]) || a - b);
    const n = idx.length, out = vals.map(() => null);
    for (let j = 0; j < n;) {
      let k = j;
      while (k + 1 < n && cmp(ks[idx[k + 1]], ks[idx[j]]) === 0) k++;
      const p = { rank: n - k, n, lower: j, equal: k - j + 1, pct: (2 * j + (k - j + 1)) / (2 * n) };
      for (let t = j; t <= k; t++) out[idx[t]] = p;
      j = k + 1;
    }
    return out;
  }
  // Sets r['pos_' + c] on each row of list: the position of value(r) among the values of list.
  function setPositions(list, c, value) {
    const ps = exactPositions(list.map(value));
    list.forEach((r, j) => { r['pos_' + c] = ps[j]; });
    return list;
  }
  const isInt = (x) => Number.isInteger(x);
  const frac = (a, b) => (isInt(a) && isInt(b) && b > 0 ? [a, b] : null);
  // The position of column c of a row: computed in the page (pos_c) or from the ranks of the bundle.
  const posAny = (r, c, list) => (r && r['pos_' + c] !== undefined ? r['pos_' + c] : posOf(r, c, list));
  // A table cell: the value, then its position on a second line.
  const withPos = (text, p) => (p ? el('span', null, text, el('br'), el('span', { class: 'small muted' }, `position ${fPos(p)}`)) : text);
  const rows = () => rowsOf();
  function kernelOf(rel = R(), rule = S.rule) {
    const k = rel.kernel[subKey(rule, rel)];
    if (!k) return null;
    const r = Object.assign({ name: '(all)' }, k);
    const sw = sweepFor(rel, rule);
    if (sw && S.exp !== defaultExp()) {
      const kr = rel.expert_kernel.filter((x) => x.attribution === S.attr && x.identity === S.ident && x.affiliation === S.aff &&
        (x.unit_filter || 'all') === ftOf(rel, rule) && `${x.expert_rule}${x.tau != null ? ' ' + x.tau : ''}` === S.exp);
      for (const x of kr) { if (x.layer === 'person') r.p_tf = x.truck_factor; else r.f_tf = x.truck_factor; }
    }
    r.ratio = r.f_tf ? r.p_tf / r.f_tf : null;
    r.log2_ratio = r.f_tf && r.p_tf ? Math.log2(r.p_tf / r.f_tf) : null;
    r.reversed = !!(r.f_tf && isNum(r.p_tf) && r.p_tf < r.f_tf);
    return r;
  }
  const kernelRow = () => kernelOf();
  const rowByName = (name, rel = R(), rule = S.rule) => rowsOf(rel, rule).find((r) => r.name === name) || null;
  const firmsOf = (i, rel = R()) => ((rel.firm_units[subKey(S.rule, rel)] || [])[i]) || [];
  const hasFirmUnits = (rel = R()) => !!rel.firm_units[subKey(S.rule, rel)];
  // Person curves come from the bundle; firm curves from the firm units of the subsystem.
  function curveOf(layer, i, rel = R()) {
    if (layer === 'person') return ftOn(rel) || dwOn(rel) ? null : ((rel.person_curves[[S.attr, S.ident, S.rule].join('|')] || {})[i === -1 ? 'all' : String(i)]) || null;
    const a = i >= 0 ? firmsOf(i, rel) : [];
    if (!a.length) return null;
    const n = a.length / 2;
    let tot = 0;
    for (let j = 1; j < a.length; j += 2) tot += a[j];
    const k = [], s = [];
    let cum = 0;
    for (let r = 1; r <= n; r++) {
      cum += a[2 * r - 1];
      if (r <= 10 || r === n || Math.floor(Math.log(r) / Math.log(n) * 50) !== Math.floor(Math.log(r - 1) / Math.log(n) * 50)) { k.push(r); s.push(Math.round(cum / tot * 10000)); }
    }
    return { n, k, s };
  }

  // ---------- the selection (included subsystems) ----------
  // S.sel: '' = all included; 'i:<ranges>' = only these; 'x:<ranges>' = all but these. Ranges are
  // indices into names[rule] of the release, e.g. 0-4.9.12-40.
  const encRanges = (idx) => {
    const a = [...idx].sort((x, y) => x - y), out = [];
    for (let j = 0; j < a.length; j++) {
      let k = j;
      while (k + 1 < a.length && a[k + 1] === a[k] + 1) k++;
      out.push(k > j ? `${a[j]}-${a[k]}` : String(a[j]));
      j = k;
    }
    return out.join('.');
  };
  const decRanges = (s, n) => {
    const out = new Set();
    for (const part of String(s || '').split('.')) {
      if (!part) continue;
      const m = part.match(/^(\d+)(?:-(\d+))?$/);
      if (!m) continue;
      const lo = +m[1], hi = Math.min(n - 1, m[2] != null ? +m[2] : lo);
      for (let i = lo; i <= hi; i++) out.add(i);
    }
    return out;
  };
  function present() {
    const key = `present#${S.rel}#${subKey()}`;
    if (!cache.has(key)) cache.set(key, new Set(rows().map((r) => r.i)));
    return cache.get(key);
  }
  function included() {
    const key = `inc#${S.rel}#${subKey()}#${S.sel}`;
    if (cache.has(key)) return cache.get(key);
    const all = present();
    let out;
    if (!S.sel) out = new Set(all);
    else {
      const n = namesOf().length;
      const set = decRanges(S.sel.slice(2), n);
      out = S.sel.startsWith('i:') ? new Set([...set].filter((i) => all.has(i))) : new Set([...all].filter((i) => !set.has(i)));
    }
    cache.set(key, out);
    return out;
  }
  function selFrom(inc) {
    const all = present();
    const ex = [...all].filter((i) => !inc.has(i));
    if (!ex.length) return '';
    if (inc.size <= ex.length) return 'i:' + encRanges(inc);
    return 'x:' + encRanges(ex);
  }
  const incRows = () => { const inc = included(); return rows().filter((r) => inc.has(r.i)); };
  function setIncluded(inc) { go({ sel: selFrom(inc) }, false); }

  function selectionAgg() {
    const key = `agg#${S.rel}#${subKey()}#${S.sel}#${S.exp}`;
    if (cache.has(key)) return cache.get(key);
    const list = incRows();
    const units = sum(list.map((r) => r.units)), files = sum(list.map((r) => r.files)), fUnits = sum(list.map((r) => r.f_units));
    const noFirm = !hasFirmUnits();
    const firm = new Map();
    for (const r of list) {
      const a = firmsOf(r.i);
      for (let j = 0; j < a.length; j += 2) firm.set(a[j], (firm.get(a[j]) || 0) + a[j + 1]);
    }
    const tot = sum([...firm.values()]);
    const ranked = [...firm.entries()].sort((a, b) => b[1] - a[1]);
    const shares = ranked.map(([, u]) => u / (tot || 1));
    const hhi = tot && !noFirm ? sum(shares.map((s) => s * s)) : null;
    const cr = (k) => (tot ? sum(shares.slice(0, k)) : null);
    let cum = 0, ef = 0;
    for (const [, u] of ranked) { if (2 * cum >= tot) break; cum += u; ef++; }
    const pseudo = {};
    for (const [k] of PSEUDO) pseudo[k] = units ? sum(list.map((r) => (r[k] || 0) * r.units)) / units : null;
    const out = { n: list.length, total: present().size, units, files, fUnits, coverage: units ? fUnits / units : null,
      firms: ranked.length, firmUnits: tot, hhi, neff: hhi ? 1 / hhi : null, cr1: cr(1), cr4: cr(4), cr10: cr(10), ef: tot ? ef : null,
      ranked, pseudo, list, noFirm };
    cache.set(key, out);
    return out;
  }
  const overlapNote = () => {
    const o = (R().overlap || {})[S.rule];
    if (!o) return '';
    if (!o.multi_files) return `Under ${S.rule}, each file is in at most one subsystem, so the sums count each file once.` +
      (o.no_subsystem_files ? ` ${fInt(o.no_subsystem_files)} files are in no subsystem of this rule.` : '');
    return `Under ${S.rule}, ${fInt(o.multi_files)} of ${fInt(o.files)} files (${fPct(o.multi_units_share)} of their units, ${o.attribution}) are in more than one subsystem. A sum over subsystems counts such a file once for each of its subsystems.`;
  };

  // ---------- history bundle (decoded on demand) ----------
  async function decodeB64(b64) {
    const bin = Uint8Array.from(atob(b64.trim()), (c) => c.charCodeAt(0));
    const stream = new Blob([bin]).stream().pipeThrough(new DecompressionStream('gzip'));
    return JSON.parse(await new Response(stream).text());
  }
  function historyOf(tag) {
    if (!HIST.has(tag)) {
      const node = [...document.querySelectorAll('script.kota-history')].find((s) => s.dataset.tag === tag);
      HIST.set(tag, node ? decodeB64(node.textContent) : Promise.resolve(null));
    }
    return HIST.get(tag);
  }
  // A packed key holds the TFs of the expert rules of 'keep', subsystem by subsystem; a rule
  // left out (the default) has the values of the subsystem table of the key.
  function unpackSweep(rel, packed) {
    const out = {};
    for (const [key, { keep, v }] of Object.entries(packed)) {
      const idx = rel.expert_sweep[key];
      if (!idx) continue;
      const t = rel.subsystems[key] || {};
      const m = keep.length, n = m ? v.length / (2 * m) : 0;
      const p_tf = idx.experts.map(() => t.p_tf), f_tf = idx.experts.map(() => t.f_tf);
      keep.forEach((e, j) => {
        const p = new Array(n), f = new Array(n);
        for (let i = 0; i < n; i++) { p[i] = v[2 * (i * m + j)]; f[i] = v[2 * (i * m + j) + 1]; }
        p_tf[e] = p; f_tf[e] = f;
      });
      out[key] = Object.assign({}, idx, { p_tf, f_tf });
    }
    return out;
  }
  const sweepPending = () => B.releases.some((r) => r.sweep_lazy && !SWD.has(r.tag));
  function loadSweeps() {
    return Promise.all(B.releases.filter((r) => r.sweep_lazy && !SWD.has(r.tag)).map((r) => {
      if (!SWB.has(r.tag)) {
        const node = [...document.querySelectorAll('script.kota-sweep')].find((s) => s.dataset.tag === r.tag);
        SWB.set(r.tag, (node ? decodeB64(node.textContent) : Promise.resolve(null))
          .then((d) => { SWD.set(r.tag, unpackSweep(r, (d && d.packed) || {})); cache.clear(); }));
      }
      return SWB.get(r.tag);
    }));
  }
  function histRows(h, view, key, i) {
    const t = h && h[view] && h[view][key];
    if (!t) return null;
    const cols = Object.keys(t), out = [];
    for (let j = 0; j < t.i.length; j++) {
      if (t.i[j] !== i) continue;
      const r = {};
      for (const c of cols) r[c] = t[c][j];
      out.push(r);
    }
    return out;
  }
  // The rows of subsystem i, each with pos_<c>: the position of specs[c](row) among the rows of all
  // subsystems (i >= 0) of the same group (the slice, the year or the trailer).
  const HPOS = new WeakMap();
  function histRowsPos(h, view, key, i, group, specs) {
    const t = h && h[view] && h[view][key];
    if (!t) return null;
    let all = HPOS.get(t);
    if (!all) {
      const cols = Object.keys(t);
      all = [];
      for (let j = 0; j < t.i.length; j++) {
        if (t.i[j] < 0) continue;
        const r = {};
        for (const c of cols) r[c] = t[c][j];
        all.push(r);
      }
      const groups = new Map();
      for (const r of all) { if (!groups.has(r[group])) groups.set(r[group], []); groups.get(r[group]).push(r); }
      for (const list of groups.values()) for (const [c, fn] of Object.entries(specs)) setPositions(list, c, fn);
      HPOS.set(t, all);
    }
    return all.filter((r) => r.i === i);
  }

  // ---------- state and URL ----------
  const DEFAULTS = {
    view: 'overview', rel: '', attr: '', ident: '', aff: '', rule: '', exp: '', sel: '', q: '', min: '0',
    sort: 'units', dir: 'desc', sub: '', xs: 'linear', meas: 'hhi', root: '/', lv: '2', col: 'firm', tiles: '60',
    base: 'firm', zoom: '10', org: '', om: 'commits', layer: 'person', lim: '', open: '', tr: 'Reviewed-by', ft: 'all',
    tree: '', pfc: '', pfd: 'kota', dw: 'all',
  };
  const ALWAYS = ['view', 'rel', 'attr', 'ident', 'aff', 'rule'];
  const pick = (v, allowed, ...pref) => {
    if (allowed.includes(v)) return v;
    for (const p of pref) if (allowed.includes(p)) return p;
    return allowed[0] || '';
  };
  const SORT_KEYS = ['name', 'units', 'files', 'p_holders', 'f_holders', 'p_tf', 'f_tf', 'ratio', 'log2_ratio', 'reversed',
    'pony', 'f_ef', 'coverage', 'p_hhi', 'f_hhi', 'f_eff', 'f_cr1', 'top_firm'];
  const rulesOf = (rel = R()) => rel.rules.filter((r) => rel.subsystems[subKey(r, rel)]).sort((a, b) => RULE_ORDER(a) - RULE_ORDER(b) || a.localeCompare(b));

  function validate() {
    S.view = pick(S.view, VIEWS.map((v) => v.id));
    S.rel = pick(S.rel, B.releases.map((r) => r.tag));
    const combos = R().combos;
    S.attr = pick(S.attr, uniq(combos.map((c) => c.attribution)), 'cregit-tokens');
    S.ident = pick(S.ident, uniq(combos.filter((c) => c.attribution === S.attr).map((c) => c.identity)), 'cregit-unify');
    S.aff = pick(S.aff, uniq(combos.filter((c) => c.attribution === S.attr && c.identity === S.ident).map((c) => c.affiliation)), 'orgdb-4.9');
    S.ft = pick(S.ft, ['all'].concat(R().unit_filters || []));
    S.dw = HISTORY_ATTRS.includes(S.attr) ? pick(S.dw, ['all'].concat((R().date_windows || []).map((w) => w.name))) : 'all';
    S.rule = pick(S.rule, rulesOf(), 'maintainers-section');
    S.exp = pick(S.exp, expOptions(), defaultExp());
    if (!/^([ix]:[0-9.\-]*)?$/.test(S.sel || '')) S.sel = '';
    S.q = String(S.q || '').slice(0, 200);
    S.min = String(Math.max(0, parseInt(S.min, 10) || 0));
    S.sort = pick(S.sort, SORT_KEYS, 'units');
    S.dir = pick(S.dir, ['desc', 'asc']);
    const names = namesOf();
    if (S.sub && !names.includes(S.sub)) S.sub = '';
    S.xs = pick(S.xs, ['linear', 'log']);
    S.meas = pick(S.meas, ['hhi', 'eff', 'gini', 'cr1', 'cr4', 'cr10', 'tf', 'pf']);
    const tree = R().tree[comboKey()];
    S.root = tree && tree.node.includes(S.root) ? S.root : '/';
    S.lv = pick(S.lv, ['2', '1']);
    S.col = pick(S.col, ['firm', 'person']);
    S.tiles = String(Math.min(120, Math.max(10, parseInt(S.tiles, 10) || 60)));
    S.base = pick(S.base, ['firm', 'all']);
    S.zoom = String(Math.min(10, Math.max(1, parseFloat(S.zoom) || 10)));
    S.org = /^[\w.\-]{1,80}$/.test(S.org || '') ? S.org : '';
    S.om = pick(S.om, ['commits', 'persons', 'files']);
    S.layer = pick(S.layer, ['person', 'firm']);
    S.lim = /^\d{1,3}$/.test(S.lim) ? S.lim : '';
    S.open = S.open === '1' ? '1' : '';
    S.tr = /^[A-Za-z-]{1,30}$/.test(S.tr) ? S.tr : 'Reviewed-by';
    S.tree = /^[\w$.:\/@+~,\-]{1,200}$/.test(S.tree || '') ? S.tree : '';
    S.pfc = /^(n|\d{1,4}(\.\d{1,4}){0,600})$/.test(S.pfc || '') ? S.pfc : '';
    S.pfd = pick(S.pfd, ['kota', 'gitdm']);
  }
  function readHash() {
    let p;
    try { p = new URLSearchParams(location.hash.slice(1)); } catch (e) { p = new URLSearchParams(); }
    for (const k of Object.keys(DEFAULTS)) S[k] = p.has(k) ? p.get(k) : DEFAULTS[k];
    validate();
  }
  function makeHash(over) {
    const st = Object.assign({}, S, over || {});
    const p = new URLSearchParams();
    for (const k of Object.keys(DEFAULTS)) {
      const v = st[k];
      if (v == null || v === '') continue;
      if (!ALWAYS.includes(k) && String(v) === String(DEFAULTS[k])) continue;
      p.set(k, v);
    }
    return p.toString();
  }
  // A link to another page or subsystem starts the patch flow diagram from its default state.
  const linkTo = (over) => '#' + makeHash(Object.assign(over && ('view' in over || 'sub' in over) ? { tree: '', pfc: '' } : {}, over));
  // A change of release, rule, attribution or affiliation keeps the included subsystems by name.
  function carrySelection(over) {
    const moves = ['rel', 'rule', 'attr', 'ident', 'aff'].some((k) => k in over && over[k] !== S[k]);
    if (!moves || 'sel' in over || !S.sel) return over;
    const oldNames = namesOf(), inc = included();
    const keepNames = new Set([...inc].map((i) => oldNames[i]));
    const sameRule = !('rule' in over) || over.rule === S.rule;
    const next = Object.assign({}, S, over);
    if (!sameRule) return Object.assign({}, over, { sel: '' });
    const rel = relOf(next.rel) || R();
    const newNames = rel.names[next.rule] || [];
    const keys = [next.attr, next.ident, next.aff, next.rule].join('|');
    const base = keys + (next.ft !== 'all' && rel.subsystems[keys + '#' + next.ft] ? '#' + next.ft : '');
    const t = (next.dw !== 'all' && rel.subsystems[base + '@' + next.dw]) || rel.subsystems[base];
    const all = new Set();
    if (t) newNames.forEach((n, i) => { if (isNum(t.units[i])) all.add(i); });
    const inc2 = new Set([...all].filter((i) => keepNames.has(newNames[i])));
    const ex = [...all].filter((i) => !inc2.has(i));
    const sel = !ex.length ? '' : inc2.size <= ex.length ? 'i:' + encRanges(inc2) : 'x:' + encRanges(ex);
    return Object.assign({}, over, { sel });
  }
  function go(over, push = true) {
    over = carrySelection(over || {});
    const viewChange = over.view && over.view !== S.view;
    Object.assign(S, over);
    validate();
    const h = makeHash();
    if (viewChange) tableLimit = 100;
    if (push && '#' + h !== location.hash) { location.hash = h; return; }
    if (!push) history.replaceState(null, '', '#' + h);
    render();
  }

  // ---------- charts ----------
  function vlConfig() {
    const font = css('--font-sans');
    return {
      background: css('--surface'), font,
      view: { stroke: null },
      axis: { labelColor: css('--mute'), titleColor: css('--ink-2'), gridColor: css('--grid'), domainColor: css('--axis'),
        tickColor: css('--axis'), labelFontSize: 11, titleFontSize: 12, titleFontWeight: 500 },
      legend: { labelColor: css('--ink-2'), titleColor: css('--ink-2'), labelFontSize: 12, titleFontSize: 12, titleFontWeight: 500 },
      title: { color: css('--ink'), subtitleColor: css('--mute'), fontSize: 13, subtitleFontSize: 11.5, anchor: 'start', fontWeight: 600 },
      header: { labelColor: css('--ink-2'), titleColor: css('--ink-2') },
      text: { color: css('--ink-2'), fontSize: 11 },
      point: { size: 64 },
      line: { strokeWidth: 2 },
    };
  }
  function vl(container, spec) {
    spec.$schema = VL;
    spec.config = Object.assign(vlConfig(), spec.config || {});
    if (spec.width === undefined) spec.width = 'container';
    if (spec.autosize === undefined) spec.autosize = { type: 'fit-x', contains: 'padding' };
    return window.vegaEmbed(container, spec, { actions: false, renderer: 'svg' })
      .then((r) => { charts.push(r); return r; })
      .catch((e) => {
        container.append(el('p', { class: 'error', text: 'The chart did not render: ' + e.message }));
        console.error(e);
      });
  }
  function clearCharts() { for (const c of charts.splice(0)) { try { c.finalize(); } catch (e) { /* gone */ } } }
  const chartBox = (cls = 'chart') => el('div', { class: cls });
  const COLOR_LAYER = () => ({ domain: ['persons', 'firms'], range: [css('--persons'), css('--firms')] });
  const divergingScale = () => ({ domainMid: 0, interpolate: 'lab', range: [css('--div-neg'), css('--div-mid'), css('--div-pos')] });

  // ---------- shared blocks ----------
  const para = (t) => {
    if (!Array.isArray(t)) return el('p', null, t);
    const f = document.createDocumentFragment();
    f.append(...t.filter(Boolean).map((x) => el('p', null, x)));
    return f;
  };
  function computedCommon(o = {}) {
    const m = meta();
    const out = [
      `Release ${R().tag}, commit ${m.commit ? m.commit.slice(0, 12) : 'not known'}.`,
      `Units: ${S.attr}: ${ADAPT(S.attr)}.`,
      `Persons: ${ADAPT(S.ident)}. Firms: ${ADAPT(S.aff)}.`,
    ];
    if (!o.noRule) out.push(`Subsystems: ${S.rule}: ${ADAPT(S.rule)}.`);
    out.push(ftOn() ? `Files: ${ftLabel(S.ft)} (unit filter ${S.ft}: the files of that type of kota/filetypes.py; no person curves and no expert-rule sweep for these rows).` : 'Files: all files.');
    out.push(dwSentence());
    if (!o.noSel) out.push(selSentence());
    if (!o.noExpert) {
      out.push(`Experts: ${expLabel(S.exp)}. The truck factor breaks ties by units (more units first), then by holder id (tie rule: ${(m.tie_break || []).join(', ')}).`);
    }
    if (!o.noSource) out.push(`Source: the ${m.sources.label} of KOTA (${m.sources.metrics.length} metrics tables, ${m.sources.holders.length} holders tables).`);
    return out;
  }
  function selSentence() {
    const a = selectionAgg();
    return a.n === a.total ? `Selection: all ${fInt(a.total)} subsystems of the rule are included.`
      : `Selection: ${fInt(a.n)} of ${fInt(a.total)} subsystems are included (${S.sel.startsWith('x:') ? 'some excluded' : 'a chosen set'}).`;
  }
  function limitLinks(nums) {
    const items = B.text.limitations;
    return el('ul', null, nums.map((n) => {
      const it = items.find((x) => x.n === n);
      return it ? el('li', null, el('a', { href: linkTo({ view: 'limits', lim: String(n) }), target: '_self' }, `${n}. ${it.title}`)) : null;
    }));
  }
  function notes(o) {
    return el('div', { class: 'notes' },
      el('section', null, el('h3', { text: 'What it shows' }), para(o.shows)),
      el('section', null, el('h3', { text: 'How to read it' }), para(o.read)),
      el('section', null, el('h3', { text: 'How it was computed' }), el('ul', null, o.computed.filter(Boolean).map((x) => el('li', null, x)))),
      el('section', { class: 'limits' }, el('h3', { text: 'Limits that apply' }), o.limits && o.limits.length ? limitLinks(o.limits) : el('p', { text: 'No special limits.' })));
  }
  const tile = (v, k, cls) => el('div', { class: 'tile' + (cls ? ' ' + cls : '') }, el('div', { class: 'v' }, v), el('div', { class: 'k' }, k));
  function table(cols, data, opts = {}) {
    const head = el('tr', null, cols.map((c) => {
      const th = el('th', { class: c.num ? 'n' : null, scope: 'col', title: c.title || null });
      if (opts.sortable && c.sort !== false) {
        if (S.sort === c.key) th.setAttribute('aria-sort', S.dir === 'asc' ? 'ascending' : 'descending');
        th.append(el('button', { class: 'sort', type: 'button', onclick: () => go({ sort: c.key, dir: S.sort === c.key && S.dir === 'desc' ? 'asc' : 'desc' }) }, c.label));
      } else th.append(c.label);
      return th;
    }));
    const body = el('tbody', null, data.map((r) => el('tr', { class: opts.rowClass ? opts.rowClass(r) : null },
      cols.map((c) => el('td', { class: [c.num ? 'n' : '', c.cls || ''].join(' ').trim() || null }, c.cell ? c.cell(r) : c.fmt ? c.fmt(r[c.key], r) : (r[c.key] ?? '–'))))));
    return el('div', { class: 'tablewrap' }, el('table', null, opts.caption ? el('caption', { class: 'caption', text: opts.caption }) : null, el('thead', null, head), body));
  }
  function seg(label, key, options) {
    return el('div', { class: 'ctl' }, el('span', { class: 'muted small' }, label), el('div', { class: 'seg', role: 'group', 'aria-label': label },
      options.map(([v, t]) => el('button', { type: 'button', 'aria-pressed': String(S[key] === v), onclick: () => go({ [key]: v }) }, t))));
  }
  function selectCtl(label, key, options, opts = {}) {
    const s = el('select', { disabled: opts.disabled || options.length < 2 ? true : null, onchange: (e) => go({ [key]: e.target.value }) },
      options.map(([v, t]) => el('option', { value: v, selected: v === S[key] ? true : null }, t)));
    return el('label', { class: 'ctl', title: opts.title || null }, label, s);
  }
  function slider(label, key, min, max, step, suffix = '') {
    const r = el('input', { type: 'range', min, max, step, value: S[key], 'aria-label': label });
    const out = el('output', null, S[key] + suffix);
    r.addEventListener('input', () => { out.textContent = r.value + suffix; });
    r.addEventListener('change', () => go({ [key]: r.value }, false));
    return el('label', { class: 'ctl' }, label, el('span', { style: 'display:flex;gap:8px;align-items:center' }, r, out));
  }
  const placeholder = (title, text) => el('div', { class: 'placeholder' }, el('h3', { text: title }), para(text));
  const subLink = (name, text) => el('a', { href: linkTo({ view: 'subsystem', sub: name }), target: '_self', title: subInfo(name) ? name : null }, text || subText(name));

  // ---------- the global selection panel ----------
  const SEL_SHOW = 400;
  function renderSettings() {
    const box = document.getElementById('settings');
    box.replaceChildren();
    const v = VIEWS.find((x) => x.id === S.view);
    if (v.group === 'Reference' && S.view !== 'method') {
      box.append(el('p', { class: 'small muted' }, `Release ${R().tag}. The reference pages do not use the selection.`));
      return;
    }
    const combos = R().combos;
    const idents = uniq(combos.filter((c) => c.attribution === S.attr).map((c) => c.identity));
    box.append(el('div', { class: 'selrow' },
      B.releases.length > 1 ? selectCtl('Release', 'rel', B.releases.map((r) => [r.tag, r.tag])) : null,
      selectCtl('Attribution', 'attr', uniq(combos.map((c) => c.attribution)).map((a) => [a, attrLabel(a)])),
      idents.length > 1 ? selectCtl('Identity', 'ident', idents.map((a) => [a, a])) : null,
      selectCtl('Affiliation', 'aff', uniq(combos.filter((c) => c.attribution === S.attr && c.identity === S.ident).map((c) => c.affiliation)).map((a) => [a, a])),
      selectCtl('Subsystem rule', 'rule', rulesOf().map((r) => [r, ruleLabel(r)])),
      (R().unit_filters || []).length ? selectCtl('File types', 'ft', ['all'].concat(R().unit_filters).map((f) => [f, ftLabel(f)]),
        { title: 'Code files only: the measures of the .c, .rs and assembly files (kota/filetypes.py), where the run has them.' }) : null,
      dwCtl(),
      expertCtl()));
    if (S.ft !== 'all' && !ftOn()) {
      box.append(el('p', { class: 'small muted' }, `No ${ftLabel(S.ft)} rows for ${S.attr}, ${S.aff} and ${S.rule} in ${R().tag}: the page shows all files.`));
    }
    if (S.dw !== 'all' && !dwOn()) {
      box.append(el('p', { class: 'small muted' }, `No rows of the date window ${S.dw} for ${S.attr}, ${S.aff}, ${S.rule} and ${ftLabel(S.ft)} in ${R().tag}: the page shows the whole history.`));
    }
    box.append(subsetPanel());
  }
  function dwSentence() {
    if (!HISTORY_ATTRS.includes(S.attr)) return `Date window: none. ${S.attr} counts the surviving code at the tag (authorship concentration), one snapshot, so a date window does not apply to it.`;
    if (!dwOn()) return 'Date window: the whole history up to the tag (every unit, also the units with no valid author time).';
    return `Date window: ${S.dw}, ${dwLabel(S.dw)}: only the units with an author time after the start and up to and including the end count. A unit with no author time is in no window. The subsystems of the files are those of the whole history. No person curves, no firm curves and no expert-rule sweep for these rows.`;
  }
  function dwCtl() {
    if (!HISTORY_ATTRS.includes(S.attr)) {
      return el('span', { class: 'small muted ctl-note', id: 'dw-none' }, 'Date window: none for this attribution (surviving code at the tag, one snapshot).');
    }
    const names = ['all'].concat((R().date_windows || []).map((w) => w.name));
    const opts = names.map((n) => [n, n === 'all' ? 'whole history up to the tag' : `${n}: ${dwLabel(n)}`]);
    if (names.length < 2) {
      const s = el('select', { disabled: true, 'aria-label': 'Date window', id: 'dw-select' }, el('option', { value: 'all', selected: true }, opts[0][1]));
      return el('div', { class: 'ctl-group' }, el('label', { class: 'ctl' }, 'Date window', s),
        el('span', { class: 'small muted ctl-note' }, `${R().tag} has no other date window (kota.stages.date_window makes them).`));
    }
    return selectCtl('Date window', 'dw', opts, { title: 'Only the activity with an author time after the start and up to and including the end counts.' });
  }
  function expertCtl() {
    const note = el('span', { class: 'small muted ctl-note' }, 'Only the truck factors (person-TF, firm-TF) and their ratio depend on the expert rule.');
    if (sweepFor()) {
      return el('div', { class: 'ctl-group' },
        selectCtl('Expert rule', 'exp', expOptions().map((e) => [e, expLabel(e)]), { title: 'The expert rule changes the truck factors only.' }), note);
    }
    const reason = `no τ sweep for ${attrLabel(S.attr)}, ${S.aff}, ${ruleShort(S.rule)}, ${ftLabel(ftOf())} in ${R().tag}`;
    const s = el('select', { disabled: true, 'aria-label': 'Expert rule' },
      el('option', { value: defaultExp(), selected: true, disabled: true }, `${expLabel(defaultExp())} (${reason})`));
    return el('div', { class: 'ctl-group' }, el('label', { class: 'ctl' }, 'Expert rule', s),
      el('span', { class: 'small ctl-note ctl-reason' }, `${reason}: the page uses the default rule.`), note);
  }
  function subsetPanel() {
    const all = rows(), inc = included(), a = selectionAgg();
    const det = el('details', { class: 'subset', open: S.open ? true : null });
    det.addEventListener('toggle', () => { if ((det.open ? '1' : '') !== S.open) { S.open = det.open ? '1' : ''; history.replaceState(null, '', '#' + makeHash()); if (det.open) fill(); } });
    const exNames = all.filter((r) => !inc.has(r.i)).map((r) => subText(r.name));
    const incNames = all.filter((r) => inc.has(r.i)).map((r) => subText(r.name));
    const short = (list, w) => {
      const head = list.slice(0, 4).join(' · ');
      return `${w} (${fInt(list.length)}): ${head}${list.length > 4 ? ` · and ${fInt(list.length - 4)} more` : ''}`;
    };
    const summaryText = a.n === a.total ? `all ${fInt(a.total)} subsystems`
      : `${fInt(a.n)} of ${fInt(a.total)} subsystems (${fPct(a.units / (sum(all.map((r) => r.units)) || 1))} of the summed units)`;
    det.append(el('summary', null, el('strong', null, 'Subsystems in the selection: '), summaryText, ' · ',
      el('span', { class: 'small muted' }, a.n === a.total ? 'select to include or exclude subsystems'
        : (exNames.length <= incNames.length ? short(exNames, 'excluded') : short(incNames, 'included')))));
    const body = el('div', { class: 'subset-body' });
    det.append(body);
    function fill() {
      body.replaceChildren();
      const q = S.q.toLowerCase(), min = +S.min;
      const shown = all.filter((r) => r.units >= min && (!q || r.name.toLowerCase().includes(q) || subText(r.name).toLowerCase().includes(q)));
      shown.sort((x, y) => y.units - x.units);
      const search = el('input', { type: 'search', value: S.q, placeholder: 'Part of a name', 'aria-label': 'Search subsystems' });
      search.addEventListener('input', debounce(() => { S.q = search.value; history.replaceState(null, '', '#' + makeHash()); fill(); search.focus(); }, 250));
      const minIn = el('input', { type: 'number', min: 0, step: 1000, value: S.min, inputmode: 'numeric', style: 'width:9em', 'aria-label': 'Minimum size in units' });
      minIn.addEventListener('change', () => { S.min = String(Math.max(0, parseInt(minIn.value, 10) || 0)); history.replaceState(null, '', '#' + makeHash()); fill(); });
      const shownSet = new Set(shown.map((r) => r.i));
      body.append(el('div', { class: 'controls' },
        el('label', { class: 'ctl' }, 'Search', search),
        el('label', { class: 'ctl' }, 'Minimum size (units)', minIn),
        el('div', { class: 'ctl' }, el('span', { class: 'muted small' }, 'All subsystems'), el('div', { class: 'btns' },
          el('button', { type: 'button', onclick: () => setIncluded(new Set(present())) }, 'Include all'),
          el('button', { type: 'button', onclick: () => setIncluded(new Set()) }, 'Exclude all'))),
        el('div', { class: 'ctl' }, el('span', { class: 'muted small' }, `The ${fInt(shown.length)} shown`), el('div', { class: 'btns' },
          el('button', { type: 'button', onclick: () => setIncluded(new Set([...inc, ...shownSet])) }, 'Include shown'),
          el('button', { type: 'button', onclick: () => setIncluded(new Set([...inc].filter((i) => !shownSet.has(i)))) }, 'Exclude shown'),
          el('button', { type: 'button', onclick: () => setIncluded(new Set(shownSet)) }, 'Only the shown')))));
      const list = el('ul', { class: 'checks', 'aria-label': 'Subsystems' });
      for (const r of shown.slice(0, SEL_SHOW)) {
        const cb = el('input', { type: 'checkbox', checked: inc.has(r.i) ? true : null });
        cb.addEventListener('change', () => { const s = new Set(inc); if (cb.checked) s.add(r.i); else s.delete(r.i); setIncluded(s); });
        list.append(el('li', null, el('label', null, cb, ' ', el('span', { class: 'nm', title: subInfo(r.name) ? r.name : null }, subText(r.name)), el('span', { class: 'u' }, fBig(r.units)))));
      }
      body.append(list,
        el('p', { class: 'caption' }, `${fInt(shown.length)} subsystems match the search and the size filter` +
          (shown.length > SEL_SHOW ? `; the ${SEL_SHOW} largest are in the list. “Include shown”, “Exclude shown” and “Only the shown” act on all ${fInt(shown.length)}.` : '.') +
          ' Each check box includes or excludes one subsystem. The selection is in the address of the page, so a link keeps it.'));
    }
    if (S.open) fill();
    return det;
  }

  // ---------- views ----------
  const V = {};

  function topFirmName(r) {
    const a = firmsOf(r.i);
    return a.length ? firmName(R(), a[0]) : null;
  }
  function topFirmShare(r) {
    const a = firmsOf(r.i);
    if (!a.length) return null;
    let t = 0;
    for (let j = 1; j < a.length; j += 2) t += a[j];
    return t ? a[1] / t : null;
  }

  function selectionTiles(a, k) {
    return el('div', null,
      el('h2', { text: 'The selection' }),
      el('div', { class: 'tiles' },
        tile(`${fInt(a.n)} / ${fInt(a.total)}`, 'subsystems included'),
        tile(fBig(a.units), 'units, summed'), tile(fInt(a.files), 'files, summed'),
        tile(fPct(a.coverage), 'firm coverage'), tile(fInt(a.firms), 'firms with units'),
        tile(fNum(a.hhi, 3), 'firm HHI'), tile(fNum(a.neff, 1), 'effective number of firms (1/HHI)'),
        tile(fPct(a.cr1), 'firm CR1'), tile(fPct(a.cr4), 'firm CR4'), tile(fPct(a.cr10), 'firm CR10'),
        tile(fInt(a.ef), 'Elephant Factor (firms)')),
      el('p', { class: 'caption' }, 'These numbers come from the included subsystems: the units, files and firm units are sums, and the firm shares come from the units of each firm summed over the included subsystems. ' + overlapNote() +
        (a.noFirm ? ` This file has no firm units per subsystem for ${S.attr} with ${S.aff}, so the firm shares of the selection are not available.` : '')),
      el('h3', { text: KW }),
      el('div', { class: 'tiles' },
        tile(fInt(k && k.p_tf), 'person-TF'), tile(fInt(k && k.f_tf), 'firm-TF'), tile(fNum(k && k.ratio, 2), 'ratio'),
        tile(fInt(k && k.pony), 'Pony Factor'), tile(fInt(k && k.f_ef), 'Elephant Factor (firms)'),
        tile(fNum(k && k.p_hhi, 4), 'person HHI'), tile(fNum(k && k.p_eff, 0), 'effective persons'), tile(fBig(k && k.units), 'units')),
      el('p', { class: 'caption' }, 'The truck factor, the Pony Factor and the person measures are not sums of subsystem values. They come from the kernel-wide row (all files) of the rule and do not change with the selection.'),
      el('p', { class: 'equal-holders' }, `Equal-holders unit, the selection: the firm layer ${equalHolders(a.neff, 'firms')}.`),
      kernelEqual(k),
      el('p', { class: 'caption selection-position' }, B.text.selection_position || ''), kernelNote());
  }

  V.overview = (root) => {
    const a = selectionAgg(), k = kernelRow();
    root.append(el('h1', { text: 'Overview' }),
      el('p', { class: 'lede' }, `The included subsystems of ${ruleLabel(S.rule)} at ${R().tag}: their measures, person-TF against firm-TF, and the distribution of the log2 ratio.`));
    root.append(selectionTiles(a, k));
    root.append(overviewFlow());
    if (a.ranked.length) {
      const top = a.ranked.slice(0, 10).map(([f, u], j) => ({ firm: firmName(R(), f), share: u / a.firmUnits, all: u / (a.units || 1), rank: j + 1 }));
      const c = chartBox();
      root.append(el('h3', { text: 'The 10 largest firms of the selection (share of the firm units of the selection)' }), c);
      vl(c, { height: top.length * 22, data: { values: top }, mark: { type: 'bar', color: css('--firms'), cornerRadiusEnd: 2 },
        encoding: { y: { field: 'firm', type: 'nominal', sort: null, title: null },
          x: { field: 'share', type: 'quantitative', axis: { format: '.0%' }, title: 'share of the firm units of the selection' },
          tooltip: [{ field: 'firm' }, { field: 'share', format: '.2%', title: 'share of firm units' }, { field: 'all', format: '.2%', title: 'share of all units' }] } });
    }
    // table
    const list = sortRows(incRows().map((r) => Object.assign(r, { top_firm: topFirmName(r), top_share: topFirmShare(r) })));
    root.append(el('h2', { text: `Subsystems of the selection (${fInt(list.length)})` }));
    const pc = (key, label, fmt) => ({ key, label, num: true, cell: (r) => withPos(fmt(r[key]), posAny(r, key)) });
    const cols = [
      { key: 'name', label: 'subsystem', cls: 'name', cell: (r) => subLink(r.name) },
      { key: 'units', label: 'units', num: true, fmt: fInt }, { key: 'files', label: 'files', num: true, fmt: fInt },
      { key: 'p_holders', label: 'persons', num: true, fmt: fInt }, { key: 'f_holders', label: 'firms', num: true, fmt: fInt },
      pc('p_tf', 'person-TF', fInt), pc('f_tf', 'firm-TF', fInt),
      pc('ratio', 'ratio', (x) => fNum(x)), pc('log2_ratio', 'log2 ratio', (x) => fNum(x)),
      { key: 'reversed', label: 'reversed', fmt: (x) => (x ? 'yes' : '') },
      pc('pony', 'Pony Factor', fInt), pc('f_ef', 'Elephant Factor', fInt),
      pc('coverage', 'firm coverage', (x) => fPct(x)),
      pc('f_hhi', 'firm HHI', (x) => fNum(x, 3)),
      { key: 'f_eff', label: 'equal-holders unit, firms', cls: 'small', cell: (r) => withPos(equalHolders(r.f_eff, 'firms'), posAny(r, 'f_eff')) },
      pc('f_cr1', 'firm CR1', (x) => fPct(x)),
      { key: 'top_firm', label: 'largest firm', cell: (r) => r.top_firm ? `${r.top_firm} (${fPct(r.top_share, 0)})` : '–' },
    ];
    root.append(table(cols, list.slice(0, tableLimit), { sortable: true }));
    if (list.length > tableLimit) root.append(el('p', { class: 'more' }, el('button', { type: 'button', onclick: () => { tableLimit += 200; render(); } }, `Show 200 more (${fInt(list.length - tableLimit)} not shown)`)));
    root.append(el('p', { class: 'caption' }, `The position under a value compares it with all ${fInt(rows().length)} subsystems of ${ruleLabel(S.rule)}, not only the included ones. The largest firm and its share are a name and the CR1 of the firm layer.`),
      meaningBlock(['units', 'holders', 'tf', 'ratio', 'log2_ratio', 'reversed', 'ef', 'coverage', 'hhi', 'eff', 'cr1', 'cr4', 'cr10']));
    // scatter
    const log = S.xs === 'log';
    const pts = list.filter((r) => isNum(r.p_tf) && isNum(r.f_tf) && (!log || (r.p_tf > 0 && r.f_tf > 0))).map((r) => ({ ...r, label: subText(r.name) }));
    const dropped = list.length - pts.length;
    root.append(el('h2', { text: 'Person-TF against firm-TF' }), el('div', { class: 'controls' }, seg('Axes', 'xs', [['linear', 'linear'], ['log', 'log']])));
    const c2 = chartBox('chart tall');
    root.append(c2);
    const mx = Math.max(2, ...pts.map((r) => Math.max(r.p_tf, r.f_tf)));
    vl(c2, { height: 400, layer: [
      { data: { values: [{ v: log ? 1 : 0 }, { v: mx }] }, mark: { type: 'line', strokeDash: [4, 4], color: css('--mute'), strokeWidth: 1 },
        encoding: { x: { field: 'v', type: 'quantitative' }, y: { field: 'v', type: 'quantitative' } } },
      { data: { values: pts }, mark: { type: 'circle', opacity: 0.75 },
        encoding: { x: { field: 'f_tf', type: 'quantitative', scale: log ? { type: 'log' } : { zero: true }, title: `firm-TF${log ? ' (log scale)' : ''}` },
          y: { field: 'p_tf', type: 'quantitative', scale: log ? { type: 'log' } : { zero: true }, title: `person-TF${log ? ' (log scale)' : ''}` },
          size: { field: 'units', type: 'quantitative', scale: { type: 'sqrt', range: [12, 500] }, legend: null },
          color: { field: 'reversed', type: 'nominal', scale: { domain: [false, true], range: [css('--persons'), css('--div-pos')] }, legend: { orient: 'bottom', title: 'reversed (person-TF < firm-TF)' } },
          href: { field: 'href' },
          tooltip: [{ field: 'label', title: 'subsystem' }, { field: 'p_tf', title: 'person-TF' }, { field: 'f_tf', title: 'firm-TF' }, { field: 'log2_ratio', format: '.2f', title: 'log2 ratio' }, { field: 'units', format: ',', title: 'units' }] } },
    ] }).then((r) => { if (r && r.view) r.view.addEventListener('click', (ev, item) => { if (item && item.datum && item.datum.name) go({ view: 'subsystem', sub: item.datum.name }); }); });
    root.append(el('p', { class: 'caption' }, `${fInt(pts.length)} subsystems. The dashed line is person-TF = firm-TF; points under it are reversed. Select a point to open its subsystem page.` + (dropped ? ` ${fInt(dropped)} subsystems with no truck factor${log ? ' or a truck factor of 0' : ''} are not in the chart.` : '')));
    // ratio distribution
    const lr = list.map((r) => r.log2_ratio).filter(isNum);
    const h = chartBox();
    root.append(el('h2', { text: 'Distribution of the log2 ratio' }), h);
    vl(h, { height: 200, data: { values: lr.map((v) => ({ v })) },
      mark: { type: 'bar', color: css('--accent') },
      encoding: { x: { field: 'v', type: 'quantitative', bin: { step: 0.25 }, title: 'log2 ratio = log2(person-TF / firm-TF)' },
        y: { aggregate: 'count', type: 'quantitative', title: 'subsystems' }, tooltip: [{ aggregate: 'count', title: 'subsystems' }] } });
    const rev = list.filter((r) => r.reversed).length;
    root.append(el('div', { class: 'tiles' },
      tile(fInt(lr.length), 'subsystems with a log2 ratio'), tile(fNum(median(lr), 2), 'median log2 ratio'),
      tile(fNum(quantile(lr, 0.25), 2), 'first quartile'), tile(fNum(quantile(lr, 0.75), 2), 'third quartile'),
      tile(fInt(rev), 'reversed'), tile(fInt(list.filter((r) => r.f_tf && r.p_tf === r.f_tf).length), 'person-TF = firm-TF')));
    root.append(notes({
      shows: 'The included subsystems of the selection: summed numbers of the selection, the kernel-wide numbers of the rule, the largest firms of the selection, a table with the main measures of each subsystem, person-TF against firm-TF, and the distribution of the log2 ratio.',
      read: [
        'The tiles “The selection” change when you include or exclude subsystems. The tiles “' + KW + '” do not change: they are the kernel-wide row of the rule.',
        'Select a column title to sort the table. Select a subsystem name to open its subsystem page.',
        'In the scatter plot, one point is one subsystem. The x axis is firm-TF and the y axis is person-TF. The area of a point is the units of the subsystem. The axes are linear by default; the log option helps when the values go from 1 to several hundred.',
        'Log2 ratio 0: person-TF equals firm-TF. Log2 ratio 1: person-TF is 2 times firm-TF. A negative log2 ratio is a reversed subsystem.',
      ],
      computed: computedCommon().concat([
        'Ratio = person-TF / firm-TF; log2 ratio = log2(ratio); both are empty when firm-TF is 0.',
        'Selection firm HHI = Σ s², with s the share of each firm of the summed firm units of the included subsystems. Effective number of firms = 1 / HHI. CR1, CR4, CR10: the shares of the 1, 4 and 10 largest firms of the selection.',
        overlapNote()]),
      limits: [1, 5, 6, 9],
    }));
  };
  function sortRows(list) {
    const k = S.sort, d = S.dir === 'asc' ? 1 : -1;
    return list.slice().sort((a, b) => {
      const x = a[k], y = b[k];
      if (k === 'name' || k === 'top_firm') return d * String(x || '').localeCompare(String(y || ''));
      const xn = isNum(x) ? x : (typeof x === 'boolean' ? +x : -Infinity), yn = isNum(y) ? y : (typeof y === 'boolean' ? +y : -Infinity);
      return d * (xn - yn) || a.name.localeCompare(b.name);
    });
  }

  // ---- MAINTAINERS panels ----
  function secIndex(rel = R()) {
    const st = rel.sections;
    if (!st) return null;
    const key = 'sec|' + rel.tag;
    if (!cache.has(key)) {
      const t = st.table, byTitle = new Map(), byList = new Map();
      t.title.forEach((x, i) => {
        byTitle.set(x, i);
        for (const l of t.subsystem_lists[i] || []) (byList.get(l) || byList.set(l, []).get(l)).push(i);
      });
      cache.set(key, { t, byTitle, byList });
    }
    return cache.get(key);
  }
  function secRow(i) {
    const { t } = secIndex();
    const r = {};
    for (const k of Object.keys(t)) r[k] = t[k][i];
    return r;
  }
  const entryText = (r) => [r.title, ...r.entries.map(([t, v]) => `${t}:\t${v}`)].join('\n');
  const entryValues = (r, tag) => r.entries.filter((e) => e[0] === tag).map((e) => e[1]);
  const linkOrText = (v) => (/^https?:\/\//.test(v) ? el('a', { href: v, rel: 'noopener' }, v) : v);
  const people = (list) => (list || []).map(([name, email, org, parent]) => ({ name, email, org, parent }));
  function peopleTable(label, list) {
    if (!list.length) return el('p', { class: 'small' }, `${label}: none in the entry.`);
    return table([{ key: 'name', label: 'name' }, { key: 'email', label: 'e-mail', cls: 'mono' },
      { key: 'org', label: 'organization (orgdb-4.9)' }, { key: 'parent', label: 'top parent (orgdb-4.9-parent)' }], list, { caption: label });
  }
  function sectionPanel(r, open) {
    const box = el('details', { class: 'panel maint', open: open ? true : null });
    const ms = people(r.maintainers), rs = people(r.reviewers);
    const links = [['W', 'web page'], ['B', 'bug reports'], ['C', 'chat'], ['Q', 'patchwork'], ['P', 'profile']]
      .flatMap(([tag, what]) => entryValues(r, tag).map((v) => ({ what, tag, v })));
    box.append(el('summary', null, el('strong', null, 'MAINTAINERS entry: ' + r.title), ` · ${r.status || 'no status'} · ${plural(ms.length, 'maintainer')}, ${plural(rs.length, 'reviewer')}`),
      el('p', { class: 'small' }, `Line ${fInt(r.line)} of MAINTAINERS at ${R().tag}: `, el('a', { href: r.source_url, rel: 'noopener' }, r.source_url)),
      el('div', { class: 'tiles' }, tile(r.status || '–', 'status (S:)'), tile(fInt(ms.length), 'maintainers (M:)'),
        tile(fInt(rs.length), 'reviewers (R:)'), tile(fInt(r.tree_files), 'files in the tree'),
        tile(fInt(r.matched_files), 'files with tokens'), tile(fInt(r.matched_tokens), 'tokens'), tile(fInt(r.matched_lines), 'lines (git blame)')),
      el('pre', { class: 'entry', 'aria-label': 'The MAINTAINERS entry' }, entryText(r)),
      el('dl', { class: 'meta' },
        el('dt', null, 'Mailing lists (L:)'), el('dd', null, entryValues(r, 'L').join(' · ') || '–'),
        el('dt', null, 'Trees (T:)'), el('dd', { class: 'mono' }, entryValues(r, 'T').join(' · ') || '–'),
        el('dt', null, 'Links'), el('dd', null, links.length ? links.map((x, i) => [i ? ' · ' : '', `${x.what} (${x.tag}:) `, linkOrText(x.v)]) : '–'),
        el('dt', null, 'Maintainer organizations'), el('dd', null, (r.maintainer_orgs || []).map(([o, n]) => `${o} (${n})`).join(' · ') || '–')),
      peopleTable('Maintainers (M:)', ms), peopleTable('Reviewers (R:)', rs),
      el('p', { class: 'caption' }, 'Files in the tree: the files at the tag whose most specific MAINTAINERS section is this one. Files with tokens and tokens: the same files in the token tables (cregit-tokens). Lines: the git blame lines of these files (git-blame-lines-plain). Names and e-mails come from the public MAINTAINERS file; the organization comes from the e-mail domain.'));
    return box;
  }
  const LIST_SECTIONS = 60;
  function listPanel(name, idx, open) {
    const list = (idx.byList.get(name) || []).map(secRow);
    const box = el('details', { class: 'panel maint', open: open ? true : null });
    box.append(el('summary', null, el('strong', null, `MAINTAINERS sections of the list ${name}`), ` · ${fInt(list.length)} sections`));
    if (!list.length) {
      box.append(el('p', { class: 'small', text: 'No MAINTAINERS section names this list.' }));
      return box;
    }
    list.sort((a, b) => (b.matched_tokens || 0) - (a.matched_tokens || 0) || a.line - b.line);
    box.append(table([
      { key: 'title', label: 'section', cell: (x) => el('a', { href: linkTo({ view: 'subsystem', rule: 'maintainers-section', sub: x.title, sel: '' }), target: '_self' }, x.title) },
      { key: 'status', label: 'status' },
      { key: 'maintainers', label: 'maintainers (M:)', cell: (x) => people(x.maintainers).map((p) => p.name || p.email).join(', ') || '–' },
      { key: 'orgs', label: 'organizations', cell: (x) => (x.maintainer_orgs || []).map(([o, n]) => `${o} (${n})`).join(', ') || '–' },
      { key: 'matched_files', label: 'files with tokens', num: true, fmt: fInt },
      { key: 'matched_tokens', label: 'tokens', num: true, fmt: fInt },
      { key: 'line', label: 'source', cell: (x) => el('a', { href: x.source_url, rel: 'noopener' }, `line ${fInt(x.line)}`) }], list.slice(0, LIST_SECTIONS)),
    el('p', { class: 'caption' }, (list.length > LIST_SECTIONS ? `The ${LIST_SECTIONS} sections with the most tokens are in the table; ${fInt(list.length - LIST_SECTIONS)} more are not. ` : '') +
      'A section is in the list when one of its L: lines names the list. Select a section to open its subsystem page under maintainers-section.'));
    return box;
  }
  function maintPanel(name, rule, open) {
    const idx = secIndex();
    if (!idx || name === '(all)') return null;
    if (rule === 'maintainers-section') {
      const i = idx.byTitle.get(name);
      return i == null ? null : sectionPanel(secRow(i), open);
    }
    if (rule === 'maintainers-list') return listPanel(name, idx, open);
    return null;
  }

  // ---- treemap (heat tree) ----
  function squarify(items, x, y, w, h) {
    const total = items.reduce((s, d) => s + d.value, 0);
    const out = [];
    if (total <= 0 || w <= 0 || h <= 0) return out;
    const nodes = items.filter((d) => d.value > 0).map((d) => Object.assign({}, d, { a: d.value * (w * h) / total }));
    let rect = { x, y, w, h }, row = [], i = 0;
    const worst = (r, side) => {
      if (!r.length) return Infinity;
      const s = r.reduce((t, d) => t + d.a, 0);
      let mx = -Infinity, mn = Infinity;
      for (const d of r) { mx = Math.max(mx, d.a); mn = Math.min(mn, d.a); }
      return Math.max(side * side * mx / (s * s), (s * s) / (side * side * mn));
    };
    const lay = (r) => {
      const s = r.reduce((t, d) => t + d.a, 0);
      if (rect.w >= rect.h) {
        const cw = s / rect.h; let yy = rect.y;
        for (const d of r) { const hh = d.a / cw; out.push(Object.assign(d, { x: rect.x, y: yy, w: cw, h: hh })); yy += hh; }
        rect = { x: rect.x + cw, y: rect.y, w: rect.w - cw, h: rect.h };
      } else {
        const rh = s / rect.w; let xx = rect.x;
        for (const d of r) { const ww = d.a / rh; out.push(Object.assign(d, { x: xx, y: rect.y, w: ww, h: rh })); xx += ww; }
        rect = { x: rect.x, y: rect.y + rh, w: rect.w, h: rect.h - rh };
      }
    };
    while (i < nodes.length) {
      const side = Math.min(rect.w, rect.h);
      if (!row.length || worst(row.concat([nodes[i]]), side) <= worst(row, side)) { row.push(nodes[i]); i++; }
      else { lay(row); row = []; }
    }
    if (row.length) lay(row);
    return out;
  }
  function treeIndex(rel = R()) {
    const t = rel.tree[comboKey()];
    if (!t) return null;
    const key = 'tree#' + rel.tag + comboKey();
    if (cache.has(key)) return cache.get(key);
    const nodes = t.node.map((n, i) => { const o = {}; for (const c of Object.keys(t)) o[c] = t[c][i]; return o; });
    const by = new Map(nodes.map((n) => [n.node, n]));
    const kids = new Map();
    for (const n of nodes) if (n.parent != null) { if (!kids.has(n.parent)) kids.set(n.parent, []); kids.get(n.parent).push(n); }
    for (const v of kids.values()) v.sort((a, b) => b.units - a.units);
    // positions among the folders of the same depth, from the integer PF; no holder, no position
    const depths = new Map();
    for (const n of nodes) { if (!depths.has(n.depth)) depths.set(n.depth, []); depths.get(n.depth).push(n); }
    for (const list of depths.values()) {
      setPositions(list, 'person_pf', (n) => (n.person_holders > 0 && isInt(n.person_pf) ? n.person_pf : null));
      setPositions(list, 'firm_pf', (n) => (n.firm_holders > 0 && isInt(n.firm_pf) ? n.firm_pf : null));
    }
    const idx = { nodes, by, kids };
    cache.set(key, idx);
    return idx;
  }
  const pfColour = (cls) => {
    const c = PF_CLASSES.find((p) => p[0] === cls);
    return c ? [css(c[2]), c[3] || css('--ink')] : [css('--pf-none'), css('--ink')];
  };
  const pfLegend = () => el('div', { class: 'legend' }, PF_CLASSES.map(([name, pf, v]) => el('span', null, el('span', { class: 'sw', style: `background:${css(v)}` }), `${name} (${pf})`)),
    el('span', null, el('span', { class: 'sw', style: `background:${css('--pf-none')}` }), 'no firm units'));
  // leaves: [{n: node, g: group name or null}]; returns the svg element.
  function treemap(leaves, W, H, opts) {
    const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': opts.label || 'Treemap' });
    const cls = S.col === 'firm' ? 'firm_pf_class' : 'person_pf_class';
    const total = opts.total || leaves.reduce((s, d) => s + d.n.units, 0) || 1;
    const drawLeaf = (d) => {
      const n = d.n;
      const [fill, ink] = pfColour(n[cls]);
      const clickable = opts.onSelect && opts.clickable(n);
      const dim = opts.dim && opts.dim(n);
      const r = svgEl('rect', { class: 'tile-r' + (clickable ? ' click' : ''), x: d.x, y: d.y, width: Math.max(0, d.w), height: Math.max(0, d.h), fill, 'fill-opacity': dim ? 0.18 : null },
        svgEl('title', null, `${n.node}${dim ? ' (not in the selection)' : ''}\nunits ${fInt(n.units)} (${fPct(n.units / total)} of the shown root)\nperson PF ${fInt(n.person_pf)} (${n.person_pf_class || '–'}) · firm PF ${fInt(n.firm_pf)} (${n.firm_pf_class || '–'})\npersons ${fInt(n.person_holders)} · firms ${fInt(n.firm_holders)} · firm coverage ${fPct(n.firm_coverage)}\nlargest firm ${n.top_firm ? firmLabel(R(), n.top_firm) : '–'} (${fPct(n.top_firm_share)} of firm units)`));
      if (clickable) r.addEventListener('click', () => opts.onSelect(n));
      svg.append(r);
      if (d.w > 54 && d.h > 28) {
        const name = n.node.split('/').pop() || n.node;
        const maxCh = Math.floor((d.w - 8) / 6.6);
        svg.append(svgEl('text', { x: d.x + 4, y: d.y + 14, fill: dim ? css('--mute') : ink, 'font-size': 11.5, 'font-weight': 600, 'pointer-events': 'none' }, name.length > maxCh ? name.slice(0, maxCh - 1) + '…' : name),
          svgEl('text', { x: d.x + 4, y: d.y + 27, fill: dim ? css('--mute') : ink, 'font-size': 10.5, 'pointer-events': 'none' }, `PF ${fInt(n.person_pf)} → ${fInt(n.firm_pf)}`));
      }
    };
    if (leaves.some((d) => d.g)) {
      const gm = new Map();
      for (const d of leaves) { if (!gm.has(d.g)) gm.set(d.g, []); gm.get(d.g).push(d); }
      const gl = squarify([...gm.entries()].map(([g, ls]) => ({ g, ls, value: ls.reduce((s, d) => s + d.n.units, 0) })).sort((a, b) => b.value - a.value), 0, 0, W, H);
      for (const g of gl) {
        const head = g.h > 40 && g.w > 50 ? 16 : 0;
        svg.append(svgEl('rect', { x: g.x, y: g.y, width: g.w, height: g.h, fill: css('--surface'), stroke: css('--ink'), 'stroke-width': 1.2 }));
        if (head) svg.append(svgEl('text', { x: g.x + 4, y: g.y + 12, 'font-size': 11, 'font-weight': 700, fill: css('--ink'), 'pointer-events': 'none' }, String(g.g).split('/').pop()));
        for (const d of squarify(g.ls.map((d) => Object.assign(d, { value: d.n.units })), g.x + 1, g.y + head + 1, g.w - 2, g.h - head - 2)) drawLeaf(d);
      }
    } else {
      for (const d of squarify(leaves.map((d) => Object.assign(d, { value: d.n.units })), 0, 0, W, H)) drawLeaf(d);
    }
    return svg;
  }
  const treeCols = () => [{ key: 'node', label: 'folder', cls: 'mono' }, { key: 'units', label: 'units', num: true, fmt: fInt },
    { key: 'person_pf', label: 'person PF', num: true, cell: (x) => withPos(fInt(x.person_pf), x.pos_person_pf) }, { key: 'person_pf_class', label: 'person class' },
    { key: 'firm_pf', label: 'firm PF', num: true, cell: (x) => withPos(fInt(x.firm_pf), x.pos_firm_pf) }, { key: 'firm_pf_class', label: 'firm class' },
    { key: 'firm_coverage', label: 'firm coverage', num: true, fmt: (x) => fPct(x) },
    { key: 'top_firm', label: 'largest firm', fmt: (x) => (x ? firmLabel(R(), x) : '–') }];
  // The notes under a table of folders: position, equal-holders unit and meanings.
  const treeNotes = () => el('div', null,
    el('p', { class: 'caption' }, `${B.text.folder_position || ''} Firm coverage has no position: ${B.text.decimal_only || ''} The tree tables hold no HHI, so a folder has no equal-holders reading.`),
    el('h4', { text: 'What these values mean' }), meaningList(['pf_folder', 'coverage']));
  // The tree folders of a subsystem: the folder itself (folder rules) or the F: folders of its
  // MAINTAINERS sections. Returns {nodes, note}.
  function foldersOf(name, rule = S.rule) {
    const T = treeIndex();
    if (!T) return { nodes: [], note: 'This file has no tree table for this attribution and affiliation.' };
    if (FOLDER_RULE(rule)) {
      const base = name.endsWith('/(other)') ? name.slice(0, -8) : name;
      if (base === '(root)') return { nodes: [], note: 'The subsystem holds files of the root folder only; the tree has no node for it.' };
      if (T.by.has(base)) return { nodes: [T.by.get(base)], note: name.endsWith('/(other)') ? `The subsystem is the small folders and files of ${base} that are not subsystems of their own; the treemap shows all of ${base}.` : '' };
      let p = base;
      while (p.includes('/')) { p = p.slice(0, p.lastIndexOf('/')); if (T.by.has(p)) return { nodes: [T.by.get(p)], note: `The tree goes 3 levels deep; ${base} is below its node ${p}, which the treemap shows.` }; }
      return { nodes: [], note: `The tree has no folder ${base}.` };
    }
    const idx = secIndex();
    if (!idx) return { nodes: [], note: 'This file has no MAINTAINERS sections.' };
    const secs = rule === 'maintainers-section' ? [idx.byTitle.get(name)].filter((x) => x != null) : (idx.byList.get(name) || []);
    const fs = uniq(secs.flatMap((i) => entryValues(secRow(i), 'F')).filter((v) => v.endsWith('/')).map((v) => v.replace(/\/+$/, '')));
    const nodes = fs.map((f) => T.by.get(f)).filter(Boolean);
    const outside = fs.length - nodes.length;
    return { nodes: uniq(nodes).sort((a, b) => b.units - a.units),
      note: !fs.length ? 'The MAINTAINERS entry names no folder (F: lines with a trailing /).'
        : `The tiles are the ${plural(nodes.length, 'folder')} that the F: lines of the entry name${outside ? `; ${fInt(outside)} more are deeper than the tree (3 levels) or hold no units` : ''}. A folder can hold files of other sections too.` };
  }

  // ---- subsystem page ----
  function curvePoints(r, base) {
    const pc = curveOf('person', r.i), fc = curveOf('firm', r.i);
    const out = [];
    if (pc) for (let j = 0; j < pc.k.length; j++) out.push({ who: 'persons', k: pc.k[j], s: pc.s[j] / 10000, n: pc.n });
    if (fc) {
      const f = base === 'all' ? r.coverage : 1;
      for (let j = 0; j < fc.k.length; j++) out.push({ who: 'firms', k: fc.k[j], s: fc.s[j] / 10000 * f, n: fc.n });
    }
    return out;
  }
  function topkChart(box, r) {
    const pts = curvePoints(r, S.base);
    if (!pts.length) { box.append(el('p', { class: 'caption', text: `No top-k curve: the subsystem has fewer than ${fInt(R().curve_floor)} units.` })); return; }
    const nmax = Math.max(...pts.map((p) => p.n));
    const log = nmax > 50;
    const marks = [{ who: 'persons', k: r.pony, y: 0.5, label: `Pony Factor ${fInt(r.pony)}` }];
    if (S.base === 'firm') marks.push({ who: 'firms', k: r.f_ef, y: 0.5, label: `Elephant Factor ${fInt(r.f_ef)}` });
    vl(box, { height: 250, title: { text: 'Top-k curve', subtitle: `${fInt(r.p_holders)} persons · ${fInt(r.f_holders)} firms · firm coverage ${fPct(r.coverage)}` },
      layer: [
        { data: { values: [{ y: 0.5 }] }, mark: { type: 'rule', strokeDash: [2, 3], color: css('--mute') }, encoding: { y: { field: 'y', type: 'quantitative' } } },
        { data: { values: pts }, mark: { type: 'line', strokeWidth: 2 },
          encoding: { x: { field: 'k', type: 'quantitative', scale: { type: log ? 'log' : 'linear', domain: [1, nmax], nice: false }, title: `k, the number of largest holders${log ? ' (log scale)' : ''}` },
            y: { field: 's', type: 'quantitative', scale: { domain: [0, 1] }, axis: { format: '.0%' }, title: S.base === 'all' ? 'share of all units' : 'share of the units of the layer' },
            color: { field: 'who', type: 'nominal', scale: COLOR_LAYER(), legend: { orient: 'bottom', title: null } },
            tooltip: [{ field: 'who', title: 'layer' }, { field: 'k', title: 'k' }, { field: 's', title: 'share', format: '.1%' }] } },
        { data: { values: marks }, mark: { type: 'point', filled: true, size: 70, stroke: css('--surface'), strokeWidth: 2, opacity: 1 },
          encoding: { x: { field: 'k', type: 'quantitative' }, y: { field: 'y', type: 'quantitative' }, color: { field: 'who', type: 'nominal', scale: COLOR_LAYER() },
            tooltip: [{ field: 'label', title: 'value' }] } },
        { data: { values: marks.filter((m) => m.who === 'persons') }, mark: { type: 'text', align: 'left', dx: 6, dy: 14 },
          encoding: { x: { field: 'k', type: 'quantitative' }, y: { field: 'y', type: 'quantitative' }, text: { field: 'label' } } },
        { data: { values: marks.filter((m) => m.who === 'firms') }, mark: { type: 'text', align: 'right', dx: -6, dy: -9 },
          encoding: { x: { field: 'k', type: 'quantitative' }, y: { field: 'y', type: 'quantitative' }, text: { field: 'label' } } },
      ] });
  }
  function lorenzChart(box, r) {
    const z = +S.zoom / 100;
    const pc = curveOf('person', r.i), fc = curveOf('firm', r.i);
    if (!pc && !fc) { box.append(el('p', { class: 'caption', text: 'No Lorenz curve: the subsystem is below the curve size floor.' })); return; }
    const pts = [];
    const add = (c, who) => {
      if (!c) return;
      pts.push({ who, x: 1, y: 1, k: 0 });
      for (let j = 0; j < c.k.length; j++) {
        const x = 1 - c.k[j] / c.n;
        pts.push({ who, x, y: 1 - c.s[j] / 10000, k: c.k[j] });
        if (x < 1 - z) break;
      }
    };
    add(pc, 'persons'); add(fc, 'firms');
    const ymin = Math.min(...pts.filter((p) => p.x >= 1 - z - 1e-9).map((p) => p.y));
    vl(box, { height: 250, title: { text: `Lorenz curve, the largest ${S.zoom}% of the holders`, subtitle: `Gini: persons ${fNum(r.p_gini, 3)} · firms ${fNum(r.f_gini, 3)}` },
      data: { values: pts }, mark: { type: 'line', strokeWidth: 2, clip: true, point: false },
      encoding: { x: { field: 'x', type: 'quantitative', scale: { domain: [1 - z, 1], nice: false }, axis: { format: '.0%' }, title: 'share of the holders, smallest first' },
        y: { field: 'y', type: 'quantitative', scale: { domain: [Math.max(0, Math.floor(ymin * 20) / 20), 1], nice: false }, axis: { format: '.0%' }, title: 'share of the units held up to x' },
        color: { field: 'who', type: 'nominal', scale: COLOR_LAYER(), legend: { orient: 'bottom', title: null } },
        tooltip: [{ field: 'who', title: 'layer' }, { field: 'k', title: 'largest holders left out' }, { field: 'x', format: '.2%', title: 'x' }, { field: 'y', format: '.1%', title: 'y' }] } });
  }
  const MEASURE_ROWS = [
    ['units', 'units', 'units', 'f_units', fInt, 'units (all) / firm units'],
    ['holders', 'holders', 'p_holders', 'f_holders', fInt, 'persons / firms with units'],
    ['tf', 'truck factor (TF)', 'p_tf', 'f_tf', fInt, 'person-TF / firm-TF'],
    ['ef', 'Pony Factor / Elephant Factor', 'pony', 'f_ef', fInt, 'fewest holders with at least 50% of the kept units'],
    ['major', 'major owners', 'p_major', 'f_major', fInt, 'holders with strictly more than 50% together'],
    ['hhi', 'HHI', 'p_hhi', 'f_hhi', (x) => fNum(x, 4), 'sum of the squared shares'],
    ['eff', 'effective holders (1/HHI)', 'p_eff', 'f_eff', (x) => fNum(x, 1), 'on the firm layer: effective number of firms'],
    ['gini', 'Gini', 'p_gini', 'f_gini', (x) => fNum(x, 3), ''],
    ['cr1', 'CR1', 'p_cr1', 'f_cr1', (x) => fPct(x), 'share of the largest holder'],
    ['cr4', 'CR4', 'p_cr4', 'f_cr4', (x) => fPct(x), 'share of the 4 largest holders'],
    ['cr10', 'CR10', 'p_cr10', 'f_cr10', (x) => fPct(x), 'share of the 10 largest holders'],
  ];
  const meaning = (id) => (B.text.meanings || {})[id] || '';
  const equalHolders = (x, who) => (isNum(x) && x > 0 ? `behaves like ${fNum(x, 1)} equal ${who}` : `no ${who} with units`);
  function positionNote() {
    return el('div', { class: 'caption' }, para([B.text.position, B.text.equal_holders, B.text.holder_rule].filter(Boolean)));
  }
  function meaningList(ids) {
    return el('dl', { class: 'meanings' }, ids.flatMap((id) => {
      const row = MEASURE_ROWS.find((m) => m[0] === id);
      const name = (B.text.meaning_names || {})[id] || (row ? row[1] : id);
      return meaning(id) ? [el('dt', { text: name }), el('dd', { text: meaning(id) })] : [];
    }));
  }
  // "What these values mean" with the given meaning ids, and the notes on position and holders.
  const meaningBlock = (ids, extra = []) => el('div', { class: 'meaning-block' }, el('h3', { text: 'What these values mean' }), meaningList(ids),
    el('div', { class: 'caption' }, para(extra.concat([B.text.position, B.text.equal_holders, B.text.holder_rule]).filter(Boolean))));
  const kernelNote = () => el('p', { class: 'caption kernel-position' }, B.text.kernel_position || '');
  const kernelEqual = (k, label = KW) => el('p', { class: 'equal-holders' },
    `Equal-holders unit, ${label}: the person layer ${equalHolders(k && k.p_eff, 'persons')}; the firm layer ${equalHolders(k && k.f_eff, 'firms')}.`);
  const MAIN_MEANINGS = ['units', 'holders', 'tf', 'ratio', 'log2_ratio', 'reversed', 'ef', 'major', 'hhi', 'eff', 'gini', 'cr1', 'cr4', 'cr10', 'coverage'];
  function measureTable(r) {
    const pos = (c) => (c && (r['rk_' + c] !== undefined || r['pos_' + c] !== undefined) ? fPos(posAny(r, c)) : '');
    return table([{ key: 'label', label: 'measure' }, { key: 'p', label: 'persons', num: true }, { key: 'pp', label: 'position, persons', cls: 'small' },
      { key: 'f', label: 'firms', num: true }, { key: 'fp', label: 'position, firms', cls: 'small' }, { key: 'note', label: '', cls: 'small muted' }],
      MEASURE_ROWS.map(([, label, pk, fk, fmt, note]) => ({ label, p: fmt(r[pk]), pp: pos(pk), f: fmt(r[fk]), fp: pos(fk), note })).concat([
        { label: 'firm coverage', p: '–', pp: '', f: fPct(r.coverage), fp: pos('coverage'), note: 'firm units / all units' },
        { label: 'ratio', p: fNum(r.ratio), pp: pos('ratio'), f: '', fp: '', note: 'person-TF / firm-TF' },
        { label: 'log2 ratio', p: fNum(r.log2_ratio), pp: pos('log2_ratio'), f: '', fp: '', note: 'log2(person-TF / firm-TF)' },
        { label: 'reversed', p: r.reversed ? 'yes' : 'no', pp: '', f: '', fp: '', note: 'person-TF < firm-TF; a yes or no value has no position' }]));
  }

  function typeMixBlock(r, rel = R()) {
    const m = rel.type_mix && rel.type_mix[S.rule];
    const a = (m && m[r.i]) || [];
    const box = el('div', { class: 'typemix' }, el('h3', { text: 'File types (share of the cregit-tokens units, all files)' }));
    if (!a.length) { box.append(el('p', { class: 'caption', text: 'No type mix for this subsystem: it has no tokenized file in this release.' })); return box; }
    let tot = 0;
    for (let j = 1; j < a.length; j += 2) tot += a[j];
    const mix = [];
    for (let j = 0; j < a.length; j += 2) mix.push({ type: rel.filetypes[a[j]], units: a[j + 1], share: a[j + 1] / (tot || 1) });
    box.append(table([{ key: 'type', label: 'file type' }, { key: 'units', label: 'tokens', num: true, fmt: fInt },
      { key: 'share', label: 'share of the tokens', num: true, fmt: (x) => fPct(x, 1) },
      { key: 'bar', label: '', cell: (x) => el('span', { class: 'bar', style: `width:${Math.round(x.share * 160)}px` }) }], mix),
    el('p', { class: 'caption', text: 'Each file has one type from the path rules of kota/filetypes.py (the approach follows gitdm\'s FileTypeMap; no gitdm rule data is used). cregit tokenizes C, headers and some other sources only, so most documentation and build files have no tokens. ' +
      (ftOn() ? 'The measures of this page use the code files only.' : 'The measures of this page use all files.') }));
    return box;
  }

  function pickSub() {
    const inc = incRows();
    if (S.sub && rowByName(S.sub)) return rowByName(S.sub);
    const pool = inc.length ? inc : rows();
    return pool.slice().sort((a, b) => b.units - a.units)[0] || null;
  }

  V.subsystem = (root) => {
    const r = pickSub();
    root.append(el('h1', { text: 'Subsystem' }));
    if (!r) { root.append(placeholder('No subsystem', 'The rule has no subsystem with units for this attribution and affiliation.')); return; }
    const inc = included();
    const order = incRows().sort((a, b) => b.units - a.units);
    const pos = order.findIndex((x) => x.i === r.i);
    const listId = 'subpick';
    const inp = el('input', { type: 'search', list: listId, placeholder: 'Type a subsystem name', style: 'width:min(30em,100%)', 'aria-label': 'Open a subsystem' });
    const open = () => { const v = subByText(inp.value.trim()); if (v && rowByName(v)) go({ sub: v }); };
    inp.addEventListener('change', open);
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') open(); });
    root.append(el('div', { class: 'controls' },
      el('label', { class: 'ctl' }, 'Subsystem (all names of the rule)', inp),
      el('datalist', { id: listId }, rows().map((x) => el('option', { value: subText(x.name) }))),
      el('div', { class: 'ctl' }, el('span', { class: 'muted small' }, 'In the selection, by units'), el('div', { class: 'btns' },
        el('button', { type: 'button', disabled: pos <= 0 ? true : null, onclick: () => go({ sub: order[pos - 1].name }) }, '‹ larger'),
        el('button', { type: 'button', disabled: pos < 0 || pos >= order.length - 1 ? true : null, onclick: () => go({ sub: order[pos + 1].name }) }, 'smaller ›')))));
    const si = subInfo(r.name);
    root.append(el('h2', { class: 'subname', text: subText(r.name) }),
      si ? el('p', { class: 'small' }, el('span', { class: 'mono' }, r.name), ' · ', treeNameNote(si)) : null,
      el('p', { class: 'small muted' }, `${ruleLabel(S.rule)} · ${R().tag} · ${attrLabel(S.attr)} · ${S.aff}` +
        (inc.has(r.i) ? ` · number ${fInt(pos + 1)} of the ${fInt(order.length)} included subsystems by units` : ' · this subsystem is not in the selection'),
        inc.has(r.i) ? null : [' ', el('button', { class: 'link', type: 'button', onclick: () => { const s = new Set(inc); s.add(r.i); setIncluded(s); } }, 'Include it')]));
    const nav = [['sec-measures', 'Measures'], ['sec-holders', 'Largest holders'], ['sec-curves', 'Curves'], ['sec-tree', 'Folders'],
      ['sec-orgs', 'Organizations'], ['sec-history', 'History'], ['sec-alltime', 'All-time code'], ['sec-survival', 'Survival ratio'], ['sec-flow', 'Patch flow'], ['sec-compare', 'Releases']];
    root.append(el('nav', { class: 'toc', 'aria-label': 'Parts of the subsystem page' }, nav.map(([id, t], j) => [j ? ' · ' : '', el('a', { href: '#', target: '_self', onclick: (e) => { e.preventDefault(); const t2 = document.getElementById(id); if (t2) t2.scrollIntoView(); } }, t)])));
    root.append(el('div', { class: 'tiles' },
      tile(fInt(r.units), 'units'), tile(fInt(r.files), 'files'), tile(fInt(r.p_holders), 'persons'), tile(fInt(r.f_holders), 'firms'),
      tile(fInt(r.p_tf), withPos('person-TF', posAny(r, 'p_tf'))), tile(fInt(r.f_tf), withPos('firm-TF', posAny(r, 'f_tf'))),
      tile(fNum(r.ratio, 2), withPos('ratio', posAny(r, 'ratio'))), tile(fNum(r.log2_ratio, 2), withPos('log2 ratio', posAny(r, 'log2_ratio'))),
      tile(r.reversed ? 'yes' : 'no', 'reversed'), tile(fInt(r.pony), withPos('Pony Factor', posAny(r, 'pony'))),
      tile(fInt(r.f_ef), withPos('Elephant Factor (firms)', posAny(r, 'f_ef'))), tile(fPct(r.coverage), withPos('firm coverage', posAny(r, 'coverage')))),
      el('p', { class: 'equal-holders' }, `Equal-holders unit: the person layer ${equalHolders(r.p_eff, 'persons')}; the firm layer ${equalHolders(r.f_eff, 'firms')}. The meanings of these values are under “Measures of both layers”.`));
    root.append(typeMixBlock(r));
    const mp = maintPanel(r.name, S.rule, true);
    if (mp) root.append(mp);
    else if (S.rule === 'maintainers-section' || S.rule === 'maintainers-list') root.append(el('p', { class: 'caption', text: 'No MAINTAINERS entry for this name in this file.' }));
    // measures
    root.append(el('h2', { id: 'sec-measures', text: 'Measures of both layers' }), measureTable(r),
      el('p', { class: 'equal-holders' }, `Equal-holders unit: the person layer ${equalHolders(r.p_eff, 'persons')} (${fInt(r.p_holders)} persons hold units); ` +
        `the firm layer ${equalHolders(r.f_eff, 'firms')} (${fInt(r.f_holders)} firms hold units).`),
      positionNote(),
      el('h3', { text: 'What these values mean' }), meaningList(MAIN_MEANINGS));
    const parts = [{ who: 'firms', share: r.coverage, what: 'organizations of the database' }]
      .concat(PSEUDO.map(([k, id, what]) => ({ who: id, share: r[k], what })));
    root.append(el('h3', { text: 'Units by kind of firm-layer holder' }),
      table([{ key: 'who', label: 'holder' }, { key: 'what', label: 'what it is' },
        { key: 'share', label: 'share of the units', num: true, fmt: (x) => fPct(x) },
        { key: 'bar', label: '', cell: (x) => el('span', { class: 'bar', style: `width:${Math.round((x.share || 0) * 160)}px` }) }], parts));
    // holders
    root.append(el('h2', { id: 'sec-holders', text: 'Largest holders' }));
    const grid = el('div', { class: 'grid2' });
    root.append(grid);
    const fa = firmsOf(r.i);
    let ft = 0;
    for (let j = 1; j < fa.length; j += 2) ft += fa[j];
    const firms = [];
    for (let j = 0; j < Math.min(20, fa.length); j += 2) firms.push({ firm: firmName(R(), fa[j]), id: R().firm_ids[fa[j]], units: fa[j + 1], share: fa[j + 1] / (ft || 1), all: fa[j + 1] / (r.units || 1), rank: j / 2 + 1 });
    const c1 = chartBox();
    grid.append(el('div', null, el('h3', { text: `The ${firms.length} largest firms (share of the firm units)` }), c1));
    if (firms.length) {
      vl(c1, { height: Math.max(120, firms.length * 22), data: { values: firms },
        mark: { type: 'bar', color: css('--firms'), cornerRadiusEnd: 2 },
        encoding: { y: { field: 'firm', type: 'nominal', sort: null, title: null },
          x: { field: 'share', type: 'quantitative', axis: { format: '.0%' }, title: 'share of the firm units' },
          tooltip: [{ field: 'firm' }, { field: 'share', format: '.2%', title: 'share of firm units' }, { field: 'all', format: '.2%', title: 'share of all units' }, { field: 'units', format: ',' }] } });
    } else c1.append(el('p', { class: 'caption', text: 'No firm holds units of this subsystem.' }));
    const pc = curveOf('person', r.i);
    const c2 = chartBox();
    grid.append(el('div', null, el('h3', { text: 'The 10 largest persons (anonymous ranks, share of all units)' }), c2));
    if (pc) {
      const ps = [];
      for (let j = 0; j < Math.min(10, pc.k.length); j++) if (pc.k[j] === j + 1) ps.push({ rank: 'P' + (j + 1), share: (pc.s[j] - (j ? pc.s[j - 1] : 0)) / 10000 });
      vl(c2, { height: ps.length * 22, data: { values: ps },
        mark: { type: 'bar', color: css('--persons'), cornerRadiusEnd: 2 },
        encoding: { y: { field: 'rank', type: 'nominal', sort: null, title: null },
          x: { field: 'share', type: 'quantitative', axis: { format: '.0%' }, title: 'share of all units' },
          tooltip: [{ field: 'rank', title: 'person' }, { field: 'share', format: '.2%', title: 'share' }] } });
    } else c2.append(el('p', { class: 'caption', text: `No person ranks: the subsystem has fewer than ${fInt(R().curve_floor)} units.` }));
    // curves
    root.append(el('h2', { id: 'sec-curves', text: 'Concentration curves' }),
      el('div', { class: 'controls' }, seg('Firm curve base', 'base', [['firm', 'firm units only'], ['all', 'all units']]),
        slider('Lorenz zoom: the largest holders', 'zoom', 1, 10, 0.5, '%')));
    const g2 = el('div', { class: 'grid2' });
    root.append(g2);
    const b1 = chartBox(), b2 = chartBox();
    g2.append(b1, b2);
    topkChart(b1, r); lorenzChart(b2, r);
    // folders
    root.append(el('h2', { id: 'sec-tree', text: 'Heat tree of its folders' }));
    const fo = foldersOf(r.name);
    if (!fo.nodes.length) root.append(el('p', { class: 'caption', text: fo.note || 'No folder of the tree belongs to this subsystem.' }));
    else {
      const T = treeIndex();
      let leaves;
      let label;
      if (fo.nodes.length === 1) {
        const n = fo.nodes[0];
        const kids = T.kids.get(n.node) || [];
        leaves = kids.length ? kids.map((k) => ({ n: k, g: null })) : [{ n, g: null }];
        label = `the folders under ${n.node}`;
      } else { leaves = fo.nodes.map((n) => ({ n, g: null })); label = 'the folders of the entry'; }
      leaves = leaves.sort((a, b) => b.n.units - a.n.units).slice(0, 60);
      const box = el('div', { class: 'heattree' });
      root.append(el('div', { class: 'controls' }, seg('Colour', 'col', [['firm', 'firm PF class'], ['person', 'person PF class']])), pfLegend(), box);
      const W = Math.max(320, Math.min(1100, root.clientWidth || 900)), H = Math.round(Math.max(260, Math.min(520, W * 0.45)));
      box.append(treemap(leaves, W, H, { label: `Treemap of ${label}`, onSelect: (n) => go({ view: 'heat-tree', root: n.node }), clickable: (n) => T.kids.has(n.node) && n.depth <= 2 }));
      root.append(el('p', { class: 'caption' }, `The tiles are ${label}${leaves.length >= 60 ? ' (the 60 largest)' : ''}. The area is the units, the colour the PF class. ${fo.note} Select a tile to open it in the heat tree.`),
        el('details', null, el('summary', { class: 'small', text: 'Table of the tiles' }), table(treeCols(), leaves.map((d) => d.n)), treeNotes()));
    }
    // organizations
    root.append(el('h2', { id: 'sec-orgs', text: 'Its organizations' }));
    if (firms.length) {
      const orgRows = [];
      for (let j = 0; j < fa.length && orgRows.length < 25; j += 2) orgRows.push({ rank: j / 2 + 1, id: R().firm_ids[fa[j]], firm: firmName(R(), fa[j]), units: fa[j + 1], share: fa[j + 1] / (ft || 1), all: fa[j + 1] / (r.units || 1) });
      root.append(table([{ key: 'rank', label: 'rank', num: true }, { key: 'firm', label: 'firm', cell: (x) => el('a', { href: linkTo({ view: 'orgs', org: x.id }), target: '_self' }, x.firm) },
        { key: 'units', label: 'units', num: true, fmt: fInt }, { key: 'share', label: 'share of the firm units', num: true, fmt: (x) => fPct(x, 2) },
        { key: 'all', label: 'share of all units', num: true, fmt: (x) => fPct(x, 2) }], orgRows),
        el('p', { class: 'caption', text: `${fInt(fa.length / 2)} firms hold units of this subsystem; the 25 largest are in the table. Pseudo holders are not firms: see “Units by kind of firm-layer holder”.` }));
    }
    if (S.rule === 'maintainers-section' && secIndex() && secIndex().byTitle.has(r.name)) {
      const sr = secRow(secIndex().byTitle.get(r.name));
      root.append(el('p', { class: 'small' }, el('strong', null, 'Organizations of the maintainers (M:): '), (sr.maintainer_orgs || []).map(([o, n]) => `${o} (${n})`).join(' · ') || '–',
        el('br'), el('strong', null, 'Top parents (orgdb-4.9-parent): '), (sr.maintainer_orgs_parent || []).map(([o, n]) => `${o} (${n})`).join(' · ') || '–'));
    }
    if (S.rule === 'maintainers-list' && R().community_map[r.name]) {
      const secs = R().community_map[r.name];
      root.append(el('h3', { text: `MAINTAINERS sections in this community (${secs.length})` }),
        table([{ key: 0, label: 'section', cls: 'name', cell: (x) => el('a', { href: linkTo({ view: 'subsystem', rule: 'maintainers-section', sub: x[0] }), target: '_self' }, x[0]) },
          { key: 1, label: 'units in the community', num: true, fmt: fInt }], secs.slice(0, 15)),
        secs.length > 15 ? el('p', { class: 'caption', text: `${secs.length - 15} more sections are not in the table.` }) : null);
    }
    // history
    root.append(el('h2', { id: 'sec-history', text: 'History views' }));
    const hbox = el('div', null, el('p', { class: 'loading', role: 'status', text: 'The history views are loading.' }));
    root.append(hbox);
    const token = renderToken;
    historyOf(R().tag).then((h) => { if (token === renderToken) historySection(hbox, h, r); })
      .catch((e) => { console.error(e); hbox.replaceChildren(el('p', { class: 'error', text: 'The history views did not load: ' + e.message })); });
    // patch flow
    root.append(el('h2', { id: 'sec-alltime', text: 'All-time code, deletions and fate' }), subsystemHistory(r));
    root.append(el('h2', { id: 'sec-flow', text: "Trees that carried this subsystem's patches" }), subsystemFlow(r), flowSection(r));
    // comparison
    root.append(el('h2', { id: 'sec-compare', text: 'Releases compared' }), compareSection(r));
    root.append(notes({
      shows: 'One subsystem of the rule: its MAINTAINERS entry, the measures of both layers, the largest firms and persons, the top-k and Lorenz curves, its folders in the heat tree, its organizations, its history views, its all-time code with the survival ratio per holder, the trees that carried its patches, and the same measures in the other releases of this file.',
      read: [
        'Choose a subsystem with the name field, or step through the included subsystems with “larger” and “smaller”. The page can show a subsystem that is not in the selection; then a note says so.',
        'Blue is persons and orange is firms. Persons appear only as anonymous ranks (P1 is the person with the most units). “Share of the firm units” leaves out the pseudo holders; “share of all units” does not.',
        'In the top-k chart, the x axis is k, the number of largest holders (log scale when the subsystem has more than 50 holders); the y axis is the share of the units that they hold. The dotted line is 50%. In the Lorenz chart, the x axis is the share of the holders, smallest first, from 100% minus the zoom to 100%.',
      ],
      computed: computedCommon({ noSel: true }).concat([
        `Each curve keeps the first 10 ranks and then one rank for each of 50 steps of log(k) / log(n), with n the number of holders. Curves exist for the subsystems with at least ${fInt(R().curve_floor)} units.`,
        'The Pony Factor and the Elephant Factor marks are the values of the metrics table, not values read from the curve.',
        'The firm table and the firm chart come from the firm holders of the holders table (all firms with units).']),
      limits: [1, 5, 6, 8, 9, 10, 11],
    }));
  };

  // ---- subsystem page: history views ----
  function histKeys(h, view) { return h && h[view] ? Object.keys(h[view]) : []; }
  function historySection(box, h, r) {
    box.replaceChildren();
    if (!h) { box.append(placeholder('No history views in this file', `The history views of ${R().tag} are not in this file. The page holds them for the first release only, unless it is built with --compare-history; the stages kota.stages.ages, kota.stages.activity and kota.stages.trailers write them to runs/${R().tag}/history-views/.`)); return; }
    const tagYear = +((h.stats && h.stats.activity && h.stats.activity.tag_time) || (meta().published || '9999')).slice(0, 4) || 9999;
    // ages
    box.append(el('h3', { text: 'Age slices: who holds the code written in each period' }));
    const ak = `${S.attr}|${S.ident}|${S.aff}|${S.rule}`;
    const ages = histRowsPos(h, 'ages', ak, r.i, 'sl', { u: (x) => x.u, ph: (x) => x.ph, fh: (x) => x.fh, ptf: (x) => x.ptf, ftf: (x) => x.ftf, pony: (x) => x.pony, cov: (x) => frac(x.cu, x.ca) });
    if (!ages) {
      const have = uniq(histKeys(h, 'ages').map((k) => k.split('|')).filter((k) => k[3] === S.rule).map((k) => `${k[0]} with ${k[2]}`));
      box.append(el('p', { class: 'caption', text: `No age slices for ${S.attr}, ${S.aff} and ${S.rule}. ` + (have.length ? `They exist for: ${have.join('; ')}.` : `Age slices exist for the rules ${uniq(histKeys(h, 'ages').map((k) => k.split('|')[3])).join(', ') || 'none'}.`) }));
    } else {
      const sl = h.slices || {};
      const list = ages.filter((x) => x.sl !== 0).map((x) => Object.assign(x, { label: (sl[String(x.sl)] || {}).label || String(x.sl) })).sort((a, b) => a.sl - b.sl);
      const c = chartBox();
      box.append(c);
      const tf = [];
      for (const x of list) { tf.push({ slice: x.label, who: 'persons', v: x.ptf }); tf.push({ slice: x.label, who: 'firms', v: x.ftf }); }
      const order = list.map((x) => x.label);
      vl(c, { height: 220, hconcat: [
        { width: 260, data: { values: list }, mark: { type: 'bar', color: css('--accent') }, title: { text: 'Share of the units', subtitle: 'units of the slice / all units of the subsystem' },
          encoding: { x: { field: 'label', type: 'nominal', sort: order, title: null, axis: { labelAngle: -30 } }, y: { field: 'sh', type: 'quantitative', axis: { format: '.0%' }, title: 'share of the units' },
            tooltip: [{ field: 'label', title: 'slice' }, { field: 'sh', format: '.1%', title: 'share' }, { field: 'u', format: ',', title: 'units' }] } },
        { width: 300, data: { values: tf }, mark: { type: 'line', point: { filled: true, size: 50 } }, title: { text: 'Truck factor of the slice', subtitle: 'the code of the slice only' },
          encoding: { x: { field: 'slice', type: 'nominal', sort: order, title: null, axis: { labelAngle: -30 } }, y: { field: 'v', type: 'quantitative', title: 'truck factor', scale: { zero: true } },
            color: { field: 'who', type: 'nominal', scale: COLOR_LAYER(), legend: { orient: 'bottom', title: null } }, tooltip: [{ field: 'slice' }, { field: 'who' }, { field: 'v', title: 'TF' }] } },
      ], width: undefined, autosize: { type: 'pad' } });
      const hp = (key, label, fmt) => ({ key, label, num: true, cell: (x) => withPos(fmt(x[key]), x['pos_' + key]) });
      box.append(table([{ key: 'label', label: 'slice' }, hp('u', 'units', fInt), { key: 'sh', label: 'share', num: true, fmt: (x) => fPct(x) },
        hp('ph', 'persons', fInt), hp('fh', 'firms', fInt),
        hp('ptf', 'person-TF', fInt), hp('ftf', 'firm-TF', fInt), hp('pony', 'Pony Factor', fInt),
        hp('cov', 'firm coverage', (x) => fPct(x)),
        { key: 'pe', label: 'equal-holders unit', cls: 'small', cell: (x) => `persons: ${equalHolders(x.pe, 'persons')}; firms: ${equalHolders(x.fe, 'firms')}` },
        { key: 'tf', label: 'largest firm', cell: (x) => (isNum(x.tf) ? `${firmName(R(), x.tf)} (${fPct(x.tfs, 0)})` : '–') }], list),
      el('p', { class: 'caption', text: 'A slice holds the surviving units whose author time falls in the period, counted back from the commit date of the tag. The measures of a slice use the units of that slice only. The position under a value compares it with the same slice of all subsystems of the rule. The share of the largest firm and the equal-holders values have no position: ' + (B.text.decimal_only || '') }),
      meaningBlock(['slice', 'slice_share', 'holders', 'tf', 'ef', 'coverage', 'eff', 'top_firm_share']));
    }
    // activity
    box.append(el('h3', { text: 'Activity over time: commits per year' }));
    const act = histRowsPos(h, 'activity', `${S.ident}|${S.aff}|${S.rule}`, r.i, 'y', { c: (x) => x.c, pa: (x) => x.pa, fa: (x) => x.fa, f1: (x) => frac(x.tc, x.kc) });
    if (!act || !act.length) box.append(el('p', { class: 'caption', text: `No activity rows for ${S.aff} and ${S.rule}${histKeys(h, 'activity').length ? '' : ' (no activity table in this file)'}.` }));
    else {
      const ys = act.filter((x) => x.y >= 2005 && x.y <= tagYear).sort((a, b) => a.y - b.y);
      const pts = [];
      for (const x of ys) { pts.push({ y: String(x.y), who: 'persons', v: x.pa }); pts.push({ y: String(x.y), who: 'firms', v: x.fa }); }
      const g = el('div', { class: 'grid2' });
      const c1 = chartBox(), c2 = chartBox();
      g.append(c1, c2);
      box.append(g);
      vl(c1, { height: 200, title: { text: 'Commits that touch the subsystem' }, data: { values: ys.map((x) => ({ y: String(x.y), c: x.c })) }, mark: { type: 'bar', color: css('--accent') },
        encoding: { x: { field: 'y', type: 'ordinal', title: null, axis: { labelAngle: -45 } }, y: { field: 'c', type: 'quantitative', title: 'commits' }, tooltip: [{ field: 'y', title: 'year' }, { field: 'c', title: 'commits', format: ',' }] } });
      vl(c2, { height: 200, title: { text: 'Active holders (with a commit in the year)' }, data: { values: pts }, mark: { type: 'line', point: { size: 20 } },
        encoding: { x: { field: 'y', type: 'ordinal', title: null, axis: { labelAngle: -45 } }, y: { field: 'v', type: 'quantitative', title: 'holders' },
          color: { field: 'who', type: 'nominal', scale: COLOR_LAYER(), legend: { orient: 'bottom', title: null } }, tooltip: [{ field: 'y', title: 'year' }, { field: 'who' }, { field: 'v', title: 'holders' }] } });
      box.append(el('details', null, el('summary', { class: 'small', text: 'Table of the years' }),
        table([{ key: 'y', label: 'year' }, { key: 'c', label: 'commits', num: true, cell: (x) => withPos(fInt(x.c), x.pos_c) },
          { key: 'pa', label: 'active persons', num: true, cell: (x) => withPos(fInt(x.pa), x.pos_pa) },
          { key: 'fa', label: 'active firms', num: true, cell: (x) => withPos(fInt(x.fa), x.pos_fa) }, { key: 'f1', label: 'share of the top firm', num: true, cell: (x) => withPos(fPct(x.f1), x.pos_f1) },
          { key: 'ft', label: 'top firm', cell: (x) => (isNum(x.ft) ? firmName(R(), x.ft) : '–') }], ys.slice().reverse())),
        el('p', { class: 'caption', text: `One commit counts once in a year when it changes at least one file of the subsystem (no merges). Years before 2005 and after ${tagYear} are not shown. Firm shares are of the commits of firms (pseudo holders left out). The position under a value compares it with the same year of all subsystems of the rule. The activity tables hold no HHI, so this section has no equal-holders reading.` }),
        meaningBlock(['commits', 'active', 'top1_commits']));
    }
    // trailers
    box.append(el('h3', { text: 'Trailers: who signs off, reviews, acks and tests' }));
    const tk = `${S.ident}|${S.aff}|${S.rule}`;
    const tr = histRowsPos(h, 'trailers', tk, r.i, 'tr', { n: (x) => x.n, ph: (x) => x.ph, fh: (x) => x.fh, pef: (x) => x.pef, fef: (x) => x.fef });
    const tn = h.trailer_names || [];
    if (!tr || !tr.length) box.append(el('p', { class: 'caption', text: `No trailer rows for ${S.aff} and ${S.rule}.` }));
    else {
      box.append(table([{ key: 'tr', label: 'trailer', fmt: (x) => tn[x] || x }, { key: 'n', label: 'trailers', num: true, cell: (x) => withPos(fInt(x.n), x.pos_n) },
        { key: 'ph', label: 'persons', num: true, cell: (x) => withPos(fInt(x.ph), x.pos_ph) }, { key: 'fh', label: 'firms', num: true, cell: (x) => withPos(fInt(x.fh), x.pos_fh) },
        { key: 'pef', label: 'persons with 50%', num: true, cell: (x) => withPos(fInt(x.pef), x.pos_pef) }, { key: 'fef', label: 'firms with 50%', num: true, cell: (x) => withPos(fInt(x.fef), x.pos_fef) },
        { key: 'pe', label: 'equal-holders unit', cls: 'small', cell: (x) => `persons: ${equalHolders(x.pe, 'persons')}; firms: ${equalHolders(x.fe, 'firms')}` },
        { key: 'ft', label: 'top firm', cell: (x) => (isNum(x.ft) ? `${firmName(R(), x.ft)} (${fPct(x.ftop, 0)})` : '–') },
        ], tr.sort((a, b) => b.n - a.n || a.tr - b.tr)),
      el('p', { class: 'caption', text: 'A trailer is a footer line of a commit message (for example “Reviewed-by: name <address>”). “Persons with 50%” and “firms with 50%” are the fewest holders whose trailers reach half of the trailers (Elephant Factor on trailers). Firm shares leave out the pseudo holders. The position compares the value with the same trailer of all subsystems of the rule. The share of the top firm and the equal-holders values have no position: ' + (B.text.decimal_only || '') }),
      meaningBlock(['trailers', 'holders', 'trailer_ef', 'eff', 'top_firm_share']));
    }
    const sr = histRowsPos(h, 'self_review', tk, r.i, 'tr', { share: (x) => frac(x.same, x.pairs) });
    if (sr && sr.length) {
      box.append(el('h4', { text: 'Self-review share' }),
        table([{ key: 'tr', label: 'trailer', fmt: (x) => tn[x] || x }, { key: 'n', label: 'trailers', num: true, fmt: fInt },
          { key: 'pairs', label: 'firm pairs', num: true, fmt: fInt }, { key: 'same', label: 'same firm', num: true, fmt: fInt },
          { key: 'share', label: 'self-review share', num: true, cell: (x) => withPos(fPct(x.share), x.pos_share) }, { key: 'own', label: 'reviewer is the author', num: true, fmt: fInt }], sr),
        el('p', { class: 'caption', text: 'Firm pairs: the trailers where the reviewer and the author both map to a firm and the reviewer is not the author. Same firm: the pairs where it is the same firm. Self-review share = same firm / firm pairs. The position compares the share with the same trailer of all subsystems of the rule. The share is not a count of holders, so it has no equal-holders reading.' }),
        meaningList(['self_review']));
    }
  }

  // ---- subsystem page: patch flow ----
  const flowCell = (v) => {
    if (typeof v === 'number') return Number.isInteger(v) ? fInt(v) : fNum(v, 3);
    if (Array.isArray(v)) return v.map((x) => (Array.isArray(x) ? `${x[0]} (${isNum(x[2]) ? fPct(x[2], 0) : fInt(x[1])})` : String(x))).join(' · ');
    return v ?? '–';
  };
  function flowSection(r) {
    const pf = R().patchflow;
    if (!pf) return placeholder('No patch flow data in this file', [`The patch flow of ${R().tag} (the trees that carry patches into the mainline) is not in this file yet. The builder reads runs/${R().tag}/patchflow/ at the next build.`]);
    const hits = [];
    for (const [name, t] of Object.entries(pf.tables || {})) {
      const cols = Object.keys(t);
      const sc = cols.find((c) => c === 'subsystem') || cols.find((c) => c.includes('subsystem'));
      if (!sc) continue;
      const rc = cols.find((c) => c === 'subsystem_rule' || c === 'rule');
      const ac = cols.includes('affiliation') ? 'affiliation' : null;
      const idx = [];
      for (let j = 0; j < t[sc].length; j++) if (t[sc][j] === r.name && (!rc || t[rc][j] === S.rule) && (!ac || t[ac][j] === S.aff)) idx.push(j);
      const pref = ['hop', 'layer', 'patches', 'trees', 'top_tree', 'top_tree_share', 'tree_shares', 'holders', 'truck_factor', 'elephant_factor', 'top_share', 'top_owner_firm', 'top_code_firm', 'same_firm_share'];
      const rank = (c) => (pref.includes(c) ? pref.indexOf(c) : pref.length);
      const keep = cols.filter((c) => c !== sc && c !== rc && c !== ac && c !== 'identity' && !c.startsWith('rk_') && idx.some((j) => t[c][j] != null))
        .sort((a, b) => rank(a) - rank(b));
      if (idx.length) hits.push({ name, t, cols: keep, idx });
    }
    if (!hits.length) return el('p', { class: 'caption', text: `The patch flow tables (${pf.source}) have no rows for this subsystem under ${S.rule}.` });
    return el('div', null, hits.map((x) => {
      const pos = flowPositions(x.t);
      const cols = x.cols.map((c) => ({ key: c, label: c.replace(/_/g, ' '), num: typeof x.t[c][x.idx[0]] === 'number',
        cell: (o) => (pos[c] ? withPos(flowCell(o[c]), pos[c][o._j]) : flowCell(o[c])) }));
      if (x.cols.includes('effective_holders')) cols.push({ key: 'eq', label: 'equal-holders unit', cls: 'small', cell: (o) => equalHolders(o.effective_holders, o.layer === 'firm' ? 'firms' : 'persons') });
      return el('div', null, el('p', { class: 'small muted', text: `Table ${x.name} (${pf.source})` }),
        table(cols, x.idx.slice(0, 50).map((j) => { const o = { _j: j }; for (const c of x.cols) o[c] = x.t[c][j]; return o; })));
    }), el('p', { class: 'caption', text: `The position under a value compares it with the rows of all subsystems of the table with the same hop and layer (the row "${KERNEL_NAME}" left out). The top share, the HHI and the effective holders come from the integer patches of the owners: the table lists the 50 owners with the most patches. The top share is exact on each row. HHI and effective holders are exact only when the listed owners hold all the patches of the row; a row where the list stops at 50 owners has no position for them, and n leaves it out. The overlap, the cosine and the two shares of the firm alignment compare the firm shares of the code (the holder table of the release) with the firm shares of the patch owners. The patch flow table holds only their decimal result, and the page does not join the two tables, so they have no position. The same-firm share has no position: ${B.text.decimal_only || ''}` }),
    meaningBlock(['patches', 'trees', 'top_tree_share', 'owner_holders', 'tf', 'ef', 'hhi', 'eff', 'alignment', 'same_firm_share']));
  }
  // Exact positions of the patch flow columns: integer counts, and the top tree share as the
  // integer patches of the top tree / the patches of the row.
  const KERNEL_NAME = '(all)';
  const FLOW_POS = {
    truck_factor: (t, j) => t.truck_factor[j], elephant_factor: (t, j) => t.elephant_factor[j], holders: (t, j) => t.holders[j],
    patches: (t, j) => t.patches[j], trees: (t, j) => t.trees[j],
    top_tree_share: (t, j) => (t.tree_shares && Array.isArray(t.tree_shares[j]) && t.tree_shares[j][0] && t.patches ? frac(t.tree_shares[j][0][1], t.patches[j]) : null),
  };
  const FPOS = new WeakMap();
  function flowPositions(t) {
    if (FPOS.has(t)) return FPOS.get(t);
    const cols = Object.keys(t), sc = cols.find((c) => c === 'subsystem') || cols.find((c) => c.includes('subsystem'));
    const gk = ['identity', 'subsystem_rule', 'rule', 'affiliation', 'hop', 'layer'].filter((c) => cols.includes(c));
    const n = t[sc] ? t[sc].length : 0, groups = new Map(), out = {};
    for (let j = 0; j < n; j++) {
      if (t[sc][j] === KERNEL_NAME) continue;
      const g = gk.map((c) => t[c][j]).join('|');
      if (!groups.has(g)) groups.set(g, []);
      groups.get(g).push(j);
    }
    for (const [c, fn] of Object.entries(FLOW_POS)) {
      out[c] = new Array(n).fill(null);
      if (!cols.includes(c)) continue;
      for (const js of groups.values()) exactPositions(js.map((j) => fn(t, j))).forEach((p, k) => { out[c][js[k]] = p; });
    }
    // The exact ranks rk_<c> of the build (top share, HHI, effective holders): a rank is an
    // integer; its negative orders the rows in the same way, rank 1 first.
    for (const rc of cols.filter((x) => x.startsWith('rk_'))) {
      const c = rc.slice(3);
      if (!cols.includes(c)) continue;
      out[c] = new Array(n).fill(null);
      for (const js of groups.values()) exactPositions(js.map((j) => (isNum(t[rc][j]) ? -t[rc][j] : null))).forEach((p, k) => { out[c][js[k]] = p; });
    }
    FPOS.set(t, out);
    return out;
  }

  // ---- subsystem page: releases compared ----
  function compareSection(r) {
    const others = B.releases.filter((x) => x.tag !== R().tag);
    if (!others.length) return el('p', { class: 'caption', text: 'This file holds one release only.' });
    const rels = [R(), ...others].sort((a, b) => a.tag.localeCompare(b.tag, 'en', { numeric: true }));
    const per = rels.map((rel) => {
      const sw = sweepFor(rel);
      const expOk = S.exp === defaultExp() || (sw && sw.experts.includes(S.exp));
      const list = rowsOf(rel, S.rule, expOk ? S.exp : `${rel.meta.default_expert.rule} ${rel.meta.default_expert.tau}`);
      const row = list.find((x) => x.name === r.name) || null;
      let top = null;
      if (row) {
        const a = (rel.firm_units[subKey(S.rule, rel)] || [])[row.i] || [];
        let t = 0;
        for (let j = 1; j < a.length; j += 2) t += a[j];
        if (a.length) top = `${firmName(rel, a[0])} (${fPct(a[1] / (t || 1), 0)})`;
      }
      return { rel, row, top, expOk, list };
    });
    const M = [['units', 'units', fInt], ['files', 'files', fInt], ['p_holders', 'persons', fInt], ['f_holders', 'firms', fInt],
      ['p_tf', 'person-TF', fInt], ['f_tf', 'firm-TF', fInt], ['ratio', 'ratio', (x) => fNum(x)], ['log2_ratio', 'log2 ratio', (x) => fNum(x)],
      ['pony', 'Pony Factor', fInt], ['f_ef', 'Elephant Factor (firms)', fInt], ['coverage', 'firm coverage', (x) => fPct(x)],
      ['p_hhi', 'person HHI', (x) => fNum(x, 4)], ['f_hhi', 'firm HHI', (x) => fNum(x, 4)],
      ['p_eff', 'equal-holders unit, persons', (x) => equalHolders(x, 'persons')], ['f_eff', 'equal-holders unit, firms', (x) => equalHolders(x, 'firms')],
      ['f_cr1', 'firm CR1', (x) => fPct(x)], ['f_cr4', 'firm CR4', (x) => fPct(x)]];
    const first = per[0], last = per[per.length - 1];
    const data = M.map(([k, label, fmt]) => {
      const o = { label };
      for (const p of per) o[p.rel.tag] = p.row ? withPos(fmt(p.row[k]), posAny(p.row, k, p.list)) : 'not in this release';
      const a = first.row && first.row[k], b = last.row && last.row[k];
      o.change = isNum(a) && isNum(b) ? (k === 'coverage' || k.startsWith('f_cr') ? fSigned((b - a) * 100, 1) + ' points' : fSigned(b - a, Number.isInteger(a) && Number.isInteger(b) ? 0 : 3)) : '–';
      return o;
    });
    data.push(Object.assign({ label: 'largest firm', change: '' }, Object.fromEntries(per.map((p) => [p.rel.tag, p.top || '–']))));
    const cols = [{ key: 'label', label: 'measure' }, ...per.map((p) => ({ key: p.rel.tag, label: p.rel.tag + (p.rel.tag === R().tag ? ' (shown)' : ''), num: true })),
      { key: 'change', label: `change ${first.rel.tag} → ${last.rel.tag}`, num: true }];
    return el('div', null, table(cols, data),
      el('p', { class: 'caption' }, `The position under a value compares it with all subsystems of the rule in that release. The same subsystem name, rule, attribution and affiliation in each release. A subsystem can change its files between releases (MAINTAINERS changes, folders move), so a change of a measure can come from a change of the subsystem itself.` +
        (per.some((p) => !p.expOk) ? ` The expert rule ${expLabel(S.exp)} has no sweep in ${per.filter((p) => !p.expOk).map((p) => p.rel.tag).join(', ')}; there the truck factors use the default rule.` : '')));
  }

  // ---- measures across the selection ----
  const MEAS = {
    hhi: ['HHI', 'p_hhi', 'f_hhi', [0, 1]], eff: ['effective holders (1/HHI)', 'p_eff', 'f_eff', null], gini: ['Gini', 'p_gini', 'f_gini', [0, 1]],
    cr1: ['CR1', 'p_cr1', 'f_cr1', [0, 1]], cr4: ['CR4', 'p_cr4', 'f_cr4', [0, 1]], cr10: ['CR10', 'p_cr10', 'f_cr10', [0, 1]],
    tf: ['truck factor', 'p_tf', 'f_tf', null], pf: ['Pony Factor / Elephant Factor', 'pony', 'f_ef', null],
  };
  V.measures = (root) => {
    const [label, pk, fk, dom] = MEAS[S.meas];
    root.append(el('h1', { text: 'Measures' }),
      el('p', { class: 'lede', text: 'One concentration measure for persons and for firms, over the included subsystems: the person value against the firm value, and the distribution of each.' }),
      el('div', { class: 'controls' }, seg('Measure', 'meas', Object.entries(MEAS).map(([k, v]) => [k, v[0].split(' (')[0]])), seg('Axes', 'xs', [['linear', 'linear'], ['log', 'log']])));
    const log = S.xs === 'log';
    const list = incRows();
    const pts = list.filter((r) => isNum(r[pk]) && isNum(r[fk]) && (!log || (r[pk] > 0 && r[fk] > 0))).map((r) => ({ name: r.name, label: subText(r.name), x: r[fk], y: r[pk], units: r.units }));
    const mx = dom ? dom[1] : Math.max(1, ...pts.map((p) => Math.max(p.x, p.y)));
    const c = chartBox('chart tall');
    root.append(el('h2', { text: `${label}: persons against firms` }), c);
    const sc = (d) => (log ? { type: 'log' } : d ? { domain: d } : { zero: true });
    vl(c, { height: 400, layer: [
      { data: { values: [{ v: log ? Math.min(...pts.map((p) => Math.min(p.x, p.y)), 1) : 0 }, { v: mx }] }, mark: { type: 'line', strokeDash: [4, 4], color: css('--mute'), strokeWidth: 1 },
        encoding: { x: { field: 'v', type: 'quantitative' }, y: { field: 'v', type: 'quantitative' } } },
      { data: { values: pts }, mark: { type: 'circle', opacity: 0.7, color: css('--accent') },
        encoding: { x: { field: 'x', type: 'quantitative', scale: sc(dom), title: `${label}, firms${log ? ' (log scale)' : ''}` },
          y: { field: 'y', type: 'quantitative', scale: sc(dom), title: `${label}, persons${log ? ' (log scale)' : ''}` },
          size: { field: 'units', type: 'quantitative', scale: { type: 'sqrt', range: [12, 500] }, legend: null },
          tooltip: [{ field: 'label', title: 'subsystem' }, { field: 'y', title: 'persons', format: '.4~f' }, { field: 'x', title: 'firms', format: '.4~f' }, { field: 'units', format: ',' }] } },
    ] }).then((res) => { if (res && res.view) res.view.addEventListener('click', (ev, item) => { if (item && item.datum && item.datum.name) go({ view: 'subsystem', sub: item.datum.name }); }); });
    root.append(el('p', { class: 'caption', text: `${fInt(pts.length)} of ${fInt(list.length)} included subsystems. The dashed line is person value = firm value. Select a point to open its subsystem page.` }));
    const dist = [];
    for (const r of list) { if (isNum(r[pk])) dist.push({ who: 'persons', v: r[pk] }); if (isNum(r[fk])) dist.push({ who: 'firms', v: r[fk] }); }
    const h = chartBox();
    root.append(el('h2', { text: `Distribution of the ${label}` }), h);
    vl(h, { height: 180, data: { values: dist }, mark: { type: 'tick', thickness: 1.5, opacity: 0.5 },
      encoding: { x: { field: 'v', type: 'quantitative', scale: dom ? { domain: dom } : { zero: true }, title: label },
        y: { field: 'who', type: 'nominal', title: null }, color: { field: 'who', type: 'nominal', scale: COLOR_LAYER(), legend: null } } });
    const P = list.map((r) => r[pk]).filter(isNum), F = list.map((r) => r[fk]).filter(isNum);
    const k = kernelRow();
    root.append(table([{ key: 'who', label: '' }, { key: 'n', label: 'subsystems', num: true, fmt: fInt }, { key: 'q1', label: 'first quartile', num: true }, { key: 'md', label: 'median', num: true },
      { key: 'q3', label: 'third quartile', num: true }, { key: 'kw', label: KW, num: true }],
    [['persons', P, k && k[pk]], ['firms', F, k && k[fk]]].map(([who, a, kw]) => ({ who, n: a.length, q1: fNum(quantile(a, 0.25), 3), md: fNum(median(a), 3), q3: fNum(quantile(a, 0.75), 3), kw: fNum(kw, 3) }))));
    const mid = S.meas === 'pf' ? 'ef' : S.meas;
    const fmt = (MEASURE_ROWS.find((m) => m[0] === mid) || [])[4] || ((x) => fNum(x, 3));
    const sorted = list.slice().sort((a, b) => b.units - a.units || a.i - b.i);
    const shown = sorted.slice(0, tableLimit);
    root.append(el('h2', { text: 'What this value means' }), meaningList(mid === 'eff' ? ['eff', 'hhi'] : [mid, 'eff']),
      el('h2', { text: `Position of each subsystem among all subsystems of ${ruleLabel(S.rule)}` }),
      table([{ key: 'name', label: 'subsystem', cell: (x) => subLink(x.name) },
        { key: pk, label: 'persons', num: true, fmt: (v) => fmt(v) }, { key: 'pp', label: 'position, persons', cls: 'small', cell: (x) => fPos(posOf(x, pk)) },
        { key: 'pe', label: 'equal-holders unit, persons', cls: 'small', cell: (x) => equalHolders(x.p_eff, 'persons') },
        { key: fk, label: 'firms', num: true, fmt: (v) => fmt(v) }, { key: 'fp', label: 'position, firms', cls: 'small', cell: (x) => fPos(posOf(x, fk)) },
        { key: 'fe', label: 'equal-holders unit, firms', cls: 'small', cell: (x) => equalHolders(x.f_eff, 'firms') }], shown,
      { caption: `${shown.length < list.length ? `The ${fInt(shown.length)} largest of` : 'All'} ${fInt(list.length)} included subsystems, by units. The position compares each value with all ${fInt(rows().length)} subsystems of the rule, not only the included ones.` }),
      list.length > shown.length ? el('p', { class: 'more' }, el('button', { type: 'button', onclick: () => { tableLimit += 200; render(); } }, `Show 200 more (${fInt(list.length - shown.length)} not shown)`)) : null,
      positionNote(), kernelNote(), kernelEqual(k));
    root.append(notes({
      shows: 'One measure of concentration for the two layers, one point for each included subsystem, and the quartiles of the measure over the included subsystems.',
      read: [
        'The x axis is the value for firms and the y axis the value for persons. A point above the dashed line has a higher value for persons than for firms. The area of a point is the units of the subsystem.',
        'HHI goes from near 0 (many equal holders) to 1 (one holder). Effective holders = 1 / HHI; on the firm layer it is the effective number of firms. CR1, CR4 and CR10 are the shares of the 1, 4 and 10 largest holders. These are plain measures; this file applies no thresholds to them.',
        `The column “${KW}” is the kernel-wide row of the rule; it does not change with the selection.`,
      ],
      computed: computedCommon({ noExpert: S.meas !== 'tf' }).concat(['The firm layer leaves out the pseudo holders (independent, free-provider, pre-git-import, unknown).']),
      limits: [5, 6, 9, 11],
    }));
  };

  // ---- heat tree ----
  V['heat-tree'] = (root) => {
    root.append(el('h1', { text: 'Heat tree' }),
      el('p', { class: 'lede', text: 'A treemap of the folders under a root folder. The area of a tile is its units, and its colour is the Pony Factor (PF) class of the folder.' }));
    const T = treeIndex();
    if (!T) {
      root.append(placeholder('No tree table for this combination', `This file has no tree table for ${comboKey()} at ${R().tag}. The tree tables come from python -m kota.stages.tree ${R().tag}.`));
      return;
    }
    const rootNode = T.by.get(S.root) || T.by.get('/');
    const roots = T.nodes.filter((n) => n.depth <= 2 && T.kids.has(n.node)).sort((a, b) => (a.depth - b.depth) || (b.units - a.units));
    const levels = rootNode.depth >= 2 ? '1' : S.lv;
    root.append(el('div', { class: 'controls' },
      selectCtl('Root folder', 'root', roots.map((n) => [n.node, `${n.node} (${fBig(n.units)})`])),
      rootNode.depth >= 2 ? null : seg('Depth below the root', 'lv', [['1', '1 level'], ['2', '2 levels (groups)']]),
      seg('Colour', 'col', [['firm', 'firm PF class'], ['person', 'person PF class']]),
      slider('Largest tiles shown', 'tiles', 10, 120, 5)));
    const crumbs = [];
    for (let n = rootNode; n; n = n.parent != null ? T.by.get(n.parent) : null) crumbs.unshift(n);
    root.append(el('nav', { class: 'crumbs', 'aria-label': 'Root folder path' }, crumbs.map((n, i) => [i ? ' › ' : '',
      i === crumbs.length - 1 ? el('strong', null, n.node) : el('button', { class: 'link', type: 'button', onclick: () => go({ root: n.node }) }, n.node)])));
    root.append(pfLegend());
    // folder rules: tiles of folders outside the included subsystems are pale.
    let dim = null, dimNote = '';
    if (FOLDER_RULE(S.rule)) {
      const inc = included(), names = namesOf();
      const incNames = [...inc].map((i) => names[i]);
      const all = new Set(rows().map((r) => r.name));
      if (inc.size < present().size) {
        const prefixes = incNames.map((n) => (n.endsWith('/(other)') ? n.slice(0, -8) : n));
        dim = (n) => !prefixes.some((p) => n.node === p || n.node.startsWith(p + '/') || (p.startsWith(n.node + '/') && !all.has(n.node)));
        dimNote = ` Pale tiles hold no included subsystem of ${S.rule}.`;
      }
    } else dimNote = ` The tree follows folders, not ${S.rule}, so the selection does not change it.`;
    const box = el('div', { class: 'heattree' });
    root.append(box);
    const N = +S.tiles;
    const groups = T.kids.get(rootNode.node) || [];
    let leaves = [];
    if (levels === '2') for (const g of groups) for (const l of (T.kids.get(g.node) || [g])) leaves.push({ n: l, g: g.node });
    else leaves = groups.map((g) => ({ n: g, g: null }));
    leaves.sort((a, b) => b.n.units - a.n.units);
    const shown = leaves.slice(0, N);
    const W = Math.max(320, box.clientWidth || root.clientWidth || 900), H = Math.round(Math.max(360, Math.min(720, W * 0.58)));
    box.append(treemap(shown, W, H, { label: `Treemap of ${rootNode.node}`, total: rootNode.units, dim, onSelect: (n) => go({ root: n.node }), clickable: (n) => T.kids.has(n.node) && n.depth <= 2 }));
    const shownUnits = shown.reduce((s, d) => s + d.n.units, 0);
    root.append(el('p', { class: 'caption' }, `${shown.length} of ${leaves.length} folders are shown; they hold ${fPct(shownUnits / rootNode.units)} of the units of ${rootNode.node}. Select a tile to make it the root. Hover a tile for its numbers.` + dimNote));
    root.append(el('details', null, el('summary', { class: 'small', text: 'Table of the shown tiles' }),
      table(treeCols().concat([{ key: 'sub', label: 'subsystem page', cell: (x) => (rowByName(x.node) ? subLink(x.node, 'open') : '–') }]), shown.map((d) => d.n))),
      treeNotes());
    const ex = shown[0] && shown[0].n;
    root.append(notes({
      shows: 'A treemap of the folders under the root folder. Each tile is one folder. The data comes from the tree tables of KOTA, which give each folder its units and its Pony Factor on both layers.',
      read: [
        'The area of a tile is its units. The colour is the PF class of Pilone et al. (ICSME 2026, Section III): Hoarded (PF 1), Transitioning (PF 2), Team (PF 3 to 5), Community (PF more than 5). The background colour means that the folder has no firm units. The second label line is person PF → firm PF.',
        'With two levels, each framed group is a folder one level below the root, and its tiles are the folders under it. The view shows only the largest tiles (the slider), so the areas add up to the shown units only.',
        'Under a folder rule (adaptive-dir), the tiles of folders that hold no included subsystem are pale. Under the other rules the selection does not change this view.',
        ex ? `Example: ${ex.node} has ${fInt(ex.units)} units; ${fInt(ex.person_pf)} persons and ${fInt(ex.firm_pf)} firms hold half of them.` : '',
      ],
      computed: computedCommon({ noRule: true, noExpert: true, noSource: true, noSel: true }).concat([
        `Source: ${(R().meta.sources.tree || []).join(', ')}.`,
        'The PF of a folder is the fewest holders whose units reach 50% of the units of the folder, with the units summed over all files below it. The firm PF leaves out the pseudo holders. The tree goes 3 levels below the root of the source tree.']),
      limits: [1, 6, 11],
    }));
  };

  // ---- organizations ----
  function orgTables() {
    const o = R().orgs;
    if (!o || !o.tables) return null;
    return o.tables[comboKey()] || o.tables[['cregit-tokens', S.ident, S.aff].join('|')] || null;
  }
  V.orgs = (root) => {
    root.append(el('h1', { text: 'Organizations' }));
    const a = selectionAgg();
    const T = orgTables();
    const summ = new Map();
    if (T && T.org_summary) {
      const sm = T.org_summary;
      for (let i = 0; i < sm.org_id.length; i++) { const o = {}; for (const c of Object.keys(sm)) o[c] = sm[c][i]; summ.set(o.org_id, o); }
    }
    // firms of the selection
    const subsOf = new Map();
    for (const r of a.list) {
      const fa = firmsOf(r.i);
      for (let j = 0; j < fa.length; j += 2) subsOf.set(fa[j], (subsOf.get(fa[j]) || 0) + 1);
    }
    const firms = a.ranked.map(([f, u], j) => ({ rank: j + 1, idx: f, id: R().firm_ids[f], name: firmName(R(), f), units: u, share: u / (a.firmUnits || 1), all: u / (a.units || 1), subs: subsOf.get(f) || 0 }));
    root.append(el('p', { class: 'lede' }, `${fInt(firms.length)} firms of ${S.aff} hold units in the ${fInt(a.n)} included subsystems (${ruleLabel(S.rule)}, ${R().tag}).`));
    const dl = el('datalist', { id: 'orgnames' }, firms.map((o) => el('option', { value: o.name })));
    const inp = el('input', { type: 'search', list: 'orgnames', placeholder: 'Type an organization name', style: 'width:min(28em,100%)', value: '' });
    const choose = () => {
      const v = inp.value.trim().toLowerCase();
      const hit = firms.find((o) => o.name.toLowerCase() === v || o.id === v);
      if (hit) go({ org: hit.id });
    };
    inp.addEventListener('change', choose);
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') choose(); });
    root.append(el('div', { class: 'controls' }, el('label', { class: 'ctl' }, 'Organization', inp), dl,
      S.org ? el('button', { type: 'button', onclick: () => go({ org: '' }) }, 'Back to the list') : null));
    const o = firms.find((x) => x.id === S.org) || (S.org ? { id: S.org, name: firmLabel(R(), S.org), idx: R().firm_ids.indexOf(S.org), units: 0, share: 0, all: 0, subs: 0 } : null);
    if (!o) {
      root.append(el('h2', { text: 'Firms of the selection by units' }),
        table([{ key: 'rank', label: 'rank', num: true },
          { key: 'name', label: 'firm', cls: 'name', cell: (x) => el('button', { class: 'link', type: 'button', onclick: () => go({ org: x.id }) }, x.name) },
          { key: 'units', label: 'units in the selection', num: true, fmt: fInt }, { key: 'share', label: 'share of the firm units', num: true, fmt: (x) => fPct(x, 2) },
          { key: 'all', label: 'share of all units', num: true, fmt: (x) => fPct(x, 2) }, { key: 'subs', label: 'included subsystems with units', num: true, fmt: fInt },
          { key: 'kt', label: `kernel-wide share (all files)`, num: true, cell: (x) => { const s = summ.get(x.id); return s ? fPct(s.share, 2) : '–'; } }], firms.slice(0, 60)),
        el('p', { class: 'caption', text: `The 60 largest of ${fInt(firms.length)} firms. Type a name to open any firm. Pseudo holders are not firms; their shares are on the overview and the subsystem pages.` }));
      if (a.ranked.length) {
        const c = chartBox();
        root.append(el('h3', { text: 'Share of the firm units of the selection held by the k largest firms' }), c);
        let cum = 0;
        const pts = a.ranked.slice(0, 50).map(([, u], j) => { cum += u; return { k: j + 1, s: cum / a.firmUnits }; });
        vl(c, { height: 200, data: { values: pts }, mark: { type: 'line', point: { size: 20 }, color: css('--firms') },
          encoding: { x: { field: 'k', type: 'quantitative', title: 'k, the number of largest firms' }, y: { field: 's', type: 'quantitative', scale: { domain: [0, 1] }, axis: { format: '.0%' }, title: 'share of the firm units' },
            tooltip: [{ field: 'k' }, { field: 's', format: '.1%', title: 'share' }] } });
      }
    } else {
      const s = summ.get(o.id);
      root.append(el('h2', { text: o.name }),
        el('p', { class: 'caption' }, [s ? (s.is_firm ? (s.kind || 'firm') : 'pseudo holder (not a firm)') : 'firm', s && s.sector ? `sector ${s.sector}` : null, s && s.country ? `country ${s.country}` : null,
          s && s.parent_id && s.parent_id !== o.id ? `parent ${s.parent_id}` : null, `id ${o.id}`].filter(Boolean).join(' · ')),
        el('h3', { text: 'In the selection' }),
        el('div', { class: 'tiles' }, tile(fInt(o.units), 'units'), tile(fPct(o.share, 2), 'share of the firm units'), tile(fPct(o.all, 2), 'share of all units'),
          tile(o.rank ? fInt(o.rank) : '–', 'rank among the firms'), tile(fInt(o.subs), 'included subsystems with units')),
        el('h3', { text: KW }),
        s ? el('div', { class: 'tiles' },
          tile(fInt(s.tokens), 'units'), tile(fPct(s.share, 2), 'share of the kernel units'), tile(s.is_firm ? fPct(s.share_firm, 2) : '–', 'share of the firm units'),
          tile(fInt(s.rank), 'rank, all holders'), tile(s.is_firm ? fInt(s.rank_firm) : '–', 'rank, firms'), tile(fInt(s.persons), 'persons'), tile(fInt(s.files), 'files'),
          tile(fInt(s.doa_files), 'DOA author files'), tile(s.in_firm_tf ? `yes, step ${fInt(s.firm_tf_order)}` : 'no', 'in the kernel firm-TF'))
          : el('p', { class: 'caption', text: 'The organization tables of this file have no row for this firm.' }));
      // its subsystems in the selection
      const list = [];
      for (const r of a.list) {
        const fa = firmsOf(r.i);
        let t = 0, mine = 0, rank = null;
        for (let j = 0; j < fa.length; j += 2) { t += fa[j + 1]; if (fa[j] === o.idx) { mine = fa[j + 1]; rank = j / 2 + 1; } }
        if (mine) list.push({ name: r.name, units: mine, share: mine / (t || 1), all: mine / (r.units || 1), rank, total: r.units });
      }
      list.sort((x, y) => y.units - x.units);
      root.append(el('h3', { text: `Its included subsystems (${fInt(list.length)}), by its units` }),
        list.length ? table([{ key: 'name', label: 'subsystem', cls: 'name', cell: (x) => subLink(x.name) },
          { key: 'units', label: 'its units', num: true, fmt: fInt }, { key: 'share', label: 'share of the firm units', num: true, fmt: (x) => fPct(x, 2) },
          { key: 'all', label: 'share of all units', num: true, fmt: (x) => fPct(x, 2) }, { key: 'rank', label: 'rank among firms', num: true, fmt: fInt },
          { key: 'total', label: 'units of the subsystem', num: true, fmt: fInt }], list.slice(0, 100)) : el('p', { class: 'caption', text: 'No included subsystem.' }),
        list.length > 100 ? el('p', { class: 'caption', text: `The 100 largest of ${fInt(list.length)}.` }) : null);
      if (T) {
        const act = T.org_activity;
        const tagDate = R().orgs.stats && R().orgs.stats.tag_time ? R().orgs.stats.tag_time.slice(0, 10) : '9999';
        const pts = [];
        if (act) for (let i = 0; i < act.org_id.length; i++) {
          if (act.org_id[i] !== o.id) continue;
          const m = act.month[i];
          if (m < '2005-04-01' || m > tagDate) continue;
          pts.push({ month: m, v: act[S.om][i] });
        }
        const c = chartBox();
        root.append(el('h3', { text: `Monthly activity, ${KW}` }), el('div', { class: 'controls' }, seg('Activity measure', 'om', [['commits', 'commits'], ['persons', 'persons'], ['files', 'files']])), c);
        if (pts.length) {
          vl(c, { height: 200, data: { values: pts }, mark: { type: 'bar', color: css('--firms'), width: { band: 0.9 } },
            encoding: { x: { field: 'month', type: 'temporal', timeUnit: 'yearmonth', title: null, axis: { format: '%Y', tickCount: 'year' } },
              y: { field: 'v', type: 'quantitative', title: S.om },
              tooltip: [{ field: 'month', type: 'temporal', timeUnit: 'yearmonth', title: 'month' }, { field: 'v', title: S.om, format: ',' }] } });
        } else c.append(el('p', { class: 'caption', text: 'No monthly activity for this organization.' }));
        const rec = T.org_recent;
        if (rec) {
          const dims = {};
          for (let i = 0; i < rec.org_id.length; i++) {
            if (rec.org_id[i] !== o.id || rec.dimension[i] === '(all)') continue;
            (dims[rec.dimension[i]] = dims[rec.dimension[i]] || []).push({ area: rec.area[i], commits: rec.commits[i], files: rec.files[i] });
          }
          root.append(el('h3', { text: `Most committed areas in the last 12 months before the tag, ${KW}` }));
          const g = el('div', { class: 'grid2' });
          root.append(g);
          for (const [dim, l2] of Object.entries(dims)) {
            l2.sort((x, y) => y.commits - x.commits);
            g.append(el('div', null, el('p', { class: 'small muted', text: ruleLabel(dim) }),
              table([{ key: 'area', label: 'area', cls: 'name' }, { key: 'commits', label: 'commits', num: true, fmt: fInt }, { key: 'files', label: 'files', num: true, fmt: fInt }], l2)));
          }
          if (!Object.keys(dims).length) root.append(el('p', { class: 'caption', text: 'No commits in the last 12 months.' }));
        }
      }
    }
    const st = R().orgs && R().orgs.stats;
    root.append(notes({
      shows: 'The firms of the affiliation adapter in the included subsystems: their units summed over the selection, their shares, and for one firm its included subsystems, its kernel-wide numbers and its activity.',
      read: [
        'Type a name and press Enter, or select a name in the table. “Share of the firm units” leaves out the pseudo holders; “share of all units” does not.',
        `The parts marked “${KW}” come from the organization tables and do not change with the selection. The activity chart counts per month the commits, the persons or the files of the firm in the git history up to the tag; months before April 2005 are not shown.`,
      ],
      computed: computedCommon({ noExpert: true }).concat([
        'Units in the selection: the units of the firm summed over the included subsystems (holders table, firm layer). ' + overlapNote(),
        `Kernel-wide source: ${(R().meta.sources.orgs || []).join(', ') || 'none'} (stage kota.stages.orgs, cregit-tokens).`,
        'DOA author files: the files where the organization is an author under the Degree of Authorship of Avelino et al. (ICPC 2016), applied to firms (a KOTA extension).',
        st && st.recent_start ? `The last 12 months start at ${new Date(st.recent_start * 1000).toISOString().slice(0, 10)} and end at the tag (${(st.tag_time || '').slice(0, 10)}).` : '']),
      limits: [4, 5, 6, 8, 13, 14],
    }));
  };

  // ---- patch flow ----
  V.patchflow = (root) => patchflowPage(root);
  V.history = (root) => historyPage(root);

  // ---- expert rule ----
  V.expert = (root) => {
    root.append(el('h1', { text: 'Expert rule' }),
      el('p', { class: 'lede', text: 'The truck factor under each expert rule: the share rule at several values of τ, and the Degree of Authorship (DOA) rule.' }));
    const K = R().expert_kernel.filter((r) => r.attribution === S.attr && r.identity === S.ident && (r.unit_filter || 'all') === ftOf());
    const KWF = ftOf() === 'all' ? KW : `kernel-wide (${ftLabel(ftOf())})`;
    if (!K.length) {
      root.append(placeholder('No expert-rule sweep for this attribution', `The sweep tables of this file (${R().meta.sources.sweep || 'none'}) have no rows for ${S.attr}, ${S.ident} and ${ftLabel(ftOf())} at ${R().tag}. Select an attribution or a release with a sweep.`));
      return;
    }
    const keyOf = (r) => `${r.affiliation}|${r.expert_rule}|${r.tau}`;
    const pair = new Map();
    for (const r of K) {
      const o = pair.get(keyOf(r)) || { affiliation: r.affiliation, expert: r.tau != null ? `share ${r.tau}` : r.expert_rule, rule: r.expert_rule, tau: r.tau };
      if (r.layer === 'person') o.p_tf = r.truck_factor; else o.f_tf = r.truck_factor;
      pair.set(keyOf(r), o);
    }
    const kt = [...pair.values()].map((o) => Object.assign(o, { ratio: o.f_tf ? o.p_tf / o.f_tf : null, log2: o.f_tf && o.p_tf ? Math.log2(o.p_tf / o.f_tf) : null }));
    const g = el('div', { class: 'grid2' });
    root.append(el('h2', { text: `Truck factor against τ, ${KWF}` }), g);
    const share = kt.filter((o) => o.rule === 'share');
    const doa = kt.filter((o) => o.rule !== 'share');
    const affs = uniq(kt.map((o) => o.affiliation));
    const tauMax = Math.max(0.5, ...share.map((o) => o.tau));
    const affColour = { domain: [S.aff, ...affs.filter((a) => a !== S.aff)], range: [css('--firms'), css('--mute'), css('--ink-2')] };
    const c1 = chartBox(), c2 = chartBox();
    g.append(el('div', null, c1), el('div', null, c2));
    const pShare = share.filter((o) => o.affiliation === S.aff);
    const pDoa = doa.find((o) => o.affiliation === S.aff);
    vl(c1, { height: 240, title: { text: 'person-TF', subtitle: pDoa ? `dashed: DOA rule, person-TF ${pDoa.p_tf}` : '' }, layer: [
      { data: { values: pShare }, mark: { type: 'line', point: { filled: true, size: 50 }, color: css('--persons') },
        encoding: { x: { field: 'tau', type: 'quantitative', title: 'τ, the share threshold of the expert rule', scale: { domain: [0, tauMax] } },
          y: { field: 'p_tf', type: 'quantitative', title: 'person-TF', scale: { zero: true } },
          tooltip: [{ field: 'tau', title: 'τ' }, { field: 'p_tf', title: 'person-TF' }] } },
      pDoa ? { data: { values: [{ y: pDoa.p_tf }] }, mark: { type: 'rule', strokeDash: [5, 4], color: css('--persons') }, encoding: { y: { field: 'y', type: 'quantitative' } } } : null,
    ].filter(Boolean) });
    vl(c2, { height: 240, title: { text: 'firm-TF', subtitle: doa.length ? 'dashed: DOA rule, one line for each affiliation' : '' }, layer: [
      { data: { values: share }, mark: { type: 'line', point: { filled: true, size: 50 } },
        encoding: { x: { field: 'tau', type: 'quantitative', title: 'τ, the share threshold of the expert rule', scale: { domain: [0, tauMax] } },
          y: { field: 'f_tf', type: 'quantitative', title: 'firm-TF', scale: { zero: true } },
          color: { field: 'affiliation', type: 'nominal', scale: affColour, legend: { orient: 'bottom', title: null } },
          tooltip: [{ field: 'affiliation' }, { field: 'tau', title: 'τ' }, { field: 'f_tf', title: 'firm-TF' }] } },
      { data: { values: doa }, mark: { type: 'rule', strokeDash: [5, 4] },
        encoding: { y: { field: 'f_tf', type: 'quantitative' }, color: { field: 'affiliation', type: 'nominal', scale: affColour },
          tooltip: [{ field: 'affiliation' }, { field: 'f_tf', title: 'firm-TF (DOA)' }] } },
    ] });
    root.append(el('h3', { text: `The τ sweep and the DOA rule, ${KWF}` }),
      table([{ key: 'affiliation', label: 'affiliation' }, { key: 'expert', label: 'expert rule', fmt: (x) => expLabel(x) },
        { key: 'p_tf', label: 'person-TF', num: true, fmt: fInt }, { key: 'f_tf', label: 'firm-TF', num: true, fmt: fInt },
        { key: 'ratio', label: 'ratio', num: true, fmt: (x) => fNum(x) }, { key: 'log2', label: 'log2 ratio', num: true, fmt: (x) => fNum(x) }],
      kt.sort((a, b) => a.affiliation.localeCompare(b.affiliation) || (a.rule !== 'share') - (b.rule !== 'share') || (a.tau || 0) - (b.tau || 0))),
      kernelNote(), kernelEqual(kernelRow(), KWF));
    const sw = sweepFor();
    if (sw) {
      const xe = S.exp.startsWith('share') ? S.exp : defaultExp();
      const xi = sw.experts.indexOf(xe), yi = sw.experts.indexOf('doa-avelino-2016');
      root.append(el('h2', { text: `Per included subsystem: ${expLabel(xe)} against the DOA rule` }),
        el('div', { class: 'controls' }, seg('Layer', 'layer', [['person', 'persons'], ['firm', 'firms']]), seg('Axes', 'xs', [['linear', 'linear'], ['log', 'log']])));
      if (xi >= 0 && yi >= 0) {
        const names = namesOf(), inc = included();
        const M = S.layer === 'person' ? sw.p_tf : sw.f_tf;
        const log = S.xs === 'log';
        const pts = [];
        let dropped = 0;
        for (const r of rows()) {
          if (!inc.has(r.i)) continue;
          const x = M[xi][r.i], y = M[yi][r.i];
          if (!isNum(x) || !isNum(y)) continue;
          if (log && (x <= 0 || y <= 0)) { dropped++; continue; }
          pts.push({ name: names[r.i], x, y, units: r.units });
        }
        const mx = Math.max(2, ...pts.map((p) => Math.max(p.x, p.y)));
        const c3 = chartBox('chart tall');
        root.append(c3);
        const lab = S.layer === 'person' ? 'person-TF' : 'firm-TF';
        vl(c3, { height: 380, layer: [
          { data: { values: [{ v: log ? 1 : 0 }, { v: mx }] }, mark: { type: 'line', strokeDash: [4, 4], color: css('--mute'), strokeWidth: 1 },
            encoding: { x: { field: 'v', type: 'quantitative' }, y: { field: 'v', type: 'quantitative' } } },
          { data: { values: pts }, mark: { type: 'circle', opacity: 0.8, color: S.layer === 'person' ? css('--persons') : css('--firms') },
            encoding: { x: { field: 'x', type: 'quantitative', scale: log ? { type: 'log' } : { zero: true }, title: `${lab}, ${expLabel(xe)}${log ? ' (log scale)' : ''}` },
              y: { field: 'y', type: 'quantitative', scale: log ? { type: 'log' } : { zero: true }, title: `${lab}, DOA rule${log ? ' (log scale)' : ''}` },
              size: { field: 'units', type: 'quantitative', scale: { type: 'sqrt', range: [12, 400] }, legend: null },
              tooltip: [{ field: 'name', title: 'subsystem' }, { field: 'x', title: expLabel(xe) }, { field: 'y', title: 'DOA rule' }, { field: 'units', format: ',', title: 'units' }] } },
        ] });
        root.append(el('p', { class: 'caption' }, `${fInt(pts.length)} included subsystems.` + (dropped ? ` ${fInt(dropped)} with a truck factor of 0 are not on the log axes.` : '')));
        // positions among all subsystems of the rule, from the integer truck factors of the sweep
        const all = rows().map((r) => ({ r, x: M[xi][r.i], y: M[yi][r.i] }));
        setPositions(all, 'x', (o) => (isInt(o.x) ? o.x : null));
        setPositions(all, 'y', (o) => (isInt(o.y) ? o.y : null));
        const effKey = S.layer === 'person' ? 'p_eff' : 'f_eff', who = S.layer === 'person' ? 'persons' : 'firms';
        const tl = all.filter((o) => inc.has(o.r.i)).sort((a, b) => b.r.units - a.r.units || a.r.i - b.r.i);
        const shownT = tl.slice(0, tableLimit);
        root.append(el('h3', { text: `${lab} of each included subsystem and its position among all subsystems of ${ruleLabel(S.rule)}` }),
          table([{ key: 'name', label: 'subsystem', cell: (o) => subLink(o.r.name) },
            { key: 'x', label: `${lab}, ${expLabel(xe)}`, num: true, cell: (o) => withPos(fInt(o.x), o.pos_x) },
            { key: 'y', label: `${lab}, DOA rule`, num: true, cell: (o) => withPos(fInt(o.y), o.pos_y) },
            { key: 'e', label: `equal-holders unit, ${who}`, cls: 'small', cell: (o) => withPos(equalHolders(o.r[effKey], who), posOf(o.r, effKey)) }], shownT,
          { caption: `${shownT.length < tl.length ? `The ${fInt(shownT.length)} largest of` : 'All'} ${fInt(tl.length)} included subsystems, by units. The position compares each truck factor with the truck factors of all ${fInt(all.length)} subsystems of the rule under the same expert rule.` }),
          tl.length > shownT.length ? el('p', { class: 'more' }, el('button', { type: 'button', onclick: () => { tableLimit += 200; render(); } }, `Show 200 more (${fInt(tl.length - shownT.length)} not shown)`)) : null);
      }
    }
    root.append(meaningBlock(['tf', 'ratio', 'log2_ratio', 'eff']));
    root.append(notes({
      shows: 'How the truck factor changes with the expert rule. The share rule makes a holder an expert of a file when it holds at least τ of the units of the file. The DOA rule uses the Degree of Authorship from the history of the file.',
      read: [
        `In the line charts, the x axis is τ and the y axis is the kernel-wide truck factor; both axes are linear. These charts are ${KW} and do not change with the selection. The dashed line is the truck factor under the DOA rule, which has no τ. On the firm chart, each colour is one affiliation adapter; the affiliation of the selection is orange.`,
        'The scatter plot has one point for each included subsystem: the truck factor under the share rule of the selection (x) against the truck factor under the DOA rule (y). The dashed line is x = y.',
        'The expert rule of the selection changes the truck factors of all other pages.',
      ],
      computed: computedCommon({ noExpert: true }).concat([
        `Sweep source: ${R().meta.sources.sweep || 'none'}.`,
        'DOA = 3.293 + 1.098·FA + 0.164·DL − 0.321·ln(1 + AC). FA is 1 when the holder created the file, DL counts the changes of the holder and AC counts all other changes. A holder is an author (an expert) when its DOA divided by the largest DOA of the file is above 0.75 and its DOA is at least 3.293.',
        'Share rule: when no holder reaches τ in a file, the largest holder is its expert.']),
      limits: [10, 13, 14, 9],
    }));
  };

  // ---- method ----
  V.method = (root) => {
    const m = meta();
    const used = uniq(R().combos.flatMap((c) => [c.attribution, c.identity, c.affiliation]).concat(rulesOf()).concat(['share', 'doa-avelino-2016']));
    root.append(el('h1', { text: 'Method' }),
      el('p', { class: 'lede', text: 'How KOTA computes each measure, how the selection works, the adapters of this file and the run metadata.' }),
      el('h2', { text: 'Units, holders and layers' }),
      para(['KOTA takes the source files that are alive at the release tag. An attribution adapter cuts each file into units (tokens or lines) and gives each unit to one commit. An identity adapter maps the author of each commit to a person. An affiliation adapter maps the e-mail address of the author to an organization.',
        'The attributions cregit-tokens, git-blame-lines-c100 and git-blame-lines-plain count the surviving code at the tag: they measure authorship concentration. The attributions history-token-lineages and history-commits count the activity up to the tag (date window: the whole history up to the tag): they measure contribution concentration. Their files include the deleted files; a deleted file takes the subsystems of its nearest folder that exists at the tag, else the subsystem (deleted path). This rule applies in the main tables, in the extra subsystem rules and in the code unit filter. The same code computes every measure for all attributions. The expert-rule sweep (the τ values and the DOA rule), the age slices and the heat tree do not apply to the two history attributions, so those views have no rows for them. The Date window control selects another date window for the two history attributions where the run has one (kota.stages.date_window): then only the units with an author time after the start and up to and including the end count, a unit with no author time counts in no window, and the subsystems of the files stay those of the whole history. A date window does not apply to the surviving-code attributions: they count one snapshot at the tag.',
        'The person layer has persons as holders. The firm layer has organizations as holders. Four pseudo ids of the firm layer are not firms: independent, free-provider, pre-git-import and unknown. The firm measures leave them out. Firm coverage = units of firms / all units of the subsystem.',
        'A subsystem rule maps each file to zero, one or more subsystems. A file in two subsystems counts in both. Each rule also has the row (all), the whole kernel.']),
      methodRules(),
      el('h2', { text: 'The selection' }),
      para(['The selection at the top of each page sets the release, the attribution, the affiliation, the subsystem rule, the expert rule and the included subsystems. Every page uses only the included subsystems. The page address holds the selection, so a link opens the same view.',
        'Numbers of the selection that are sums: the units, the files and the firm units of the included subsystems, and the units of each firm. From the units of each firm the page computes the firm shares of the selection, the firm HHI, the effective number of firms (1/HHI), CR1, CR4, CR10 and the Elephant Factor of the selection. Under a rule where a file can be in more than one subsystem, a sum counts the file once for each subsystem.',
        `Numbers that are not sums: the truck factor, the Pony Factor and the person measures need the files and the persons of each file. The page shows them from the kernel-wide row of the rule and labels them “${KW}”. They do not change with the selection.`,
        'The firm units of each subsystem are in this file for every attribution with orgdb-4.9, and for cregit-tokens with orgdb-4.9-parent. With a line attribution and orgdb-4.9-parent, the firm numbers of the selection, the firm tables and the firm curves are not available.']),
      el('h2', { text: 'Persons and names' }),
      para(['Authorship holders are the persons who hold tokens or lines. They appear only as counts and as anonymous ranks (P1, P2, ...). Their pseudonym ids are not in this file: the build stops when one of them is in the data.',
        'Maintainer and reviewer names and e-mails come from the public MAINTAINERS file of the source code at the release tag (M: and R: lines). The subsystem page shows them with the MAINTAINERS entry. The organization of a maintainer comes from the e-mail domain, with the organization database (orgdb-4.9 and orgdb-4.9-parent).']),
      el('h2', { text: 'Truck factor' }),
      para(['First, an expert rule gives each file its experts. Then a greedy loop removes holders. Each step removes the holder that is the only expert of the most files; when no holder is the only expert of a file, the step removes the holder that is an expert of the most files that still have an expert. The loop stops when more than 50% of the files have no expert (orphan files). The truck factor (TF) is the number of holders removed.',
        'Ties: the holder with more units goes first, then the holder with the larger id. Person-TF is the TF of the person layer, firm-TF the TF of the firm layer.']),
      el('h2', { text: 'Pony Factor and Elephant Factor' }),
      para('The Elephant Factor is the fewest holders, largest first, whose units together reach at least 50% of the kept units. On the person layer it is the Pony Factor. On the firm layer the kept units are the firm units. Major owners are the same holders counted with strictly more than 50%; minor owners are all other holders. A holder has at least 1 unit. Holders with 0 units are not counted.'),
      para('For one subsystem or folder and one layer, KOTA does these steps:'),
      el('ol', null, [
        el('li', null, 'Add the units of each holder over all the files.'),
        el('li', null, 'Remove the excluded holders, from the holders and from the total.'),
        el('li', null, 'Sort the holders by units, largest first. Ties: more units over all files first, then the holder id.'),
        el('li', null, 'Count the holders from the top until their units reach at least 50% of the total. That count is the factor. With no kept units, the factor is 0.'),
      ]),
      table([{ key: 'k', label: '' }, { key: 'p', label: 'Pony Factor' }, { key: 'f', label: 'Elephant Factor (firms)' }], [
        { k: 'holder', p: 'person id (identity adapter)', f: 'organization id (affiliation adapter)' },
        { k: 'removed', p: 'nothing', f: 'independent, free-provider, pre-git-import, unknown' },
        { k: 'total', p: 'all units', f: 'firm units only (see firm coverage)' },
      ]),
      para(['A unit is a surviving token or line at the release tag, held by the last commit that changed it. The factors measure the code that is alive, not the commits.',
        'The factors use the unit totals only. The expert rule and τ do not change them.',
        'A folder of the heat tree adds the units of all its files first, then applies the same steps. It does not average the factors of the files (Pilone et al., ICSME 2026, Eq. 1).']),
      el('h2', { text: 'Ratio, log2 ratio and reversed' }),
      para('Ratio = person-TF / firm-TF. Log2 ratio = log2(person-TF / firm-TF). Both are empty when firm-TF is 0. A subsystem is reversed when firm-TF is above person-TF (ratio below 1, log2 ratio below 0).'),
      el('h2', { text: 'Concentration measures' }),
      para(['HHI = the sum of the squared shares of all kept holders, on the 0-1 scale. Effective holders = 1 / HHI; on the firm layer this is the effective number of firms. Gini = 2 Σ(i·v_i) / (n Σ v) − (n + 1) / n, with the n kept unit counts v sorted from smallest to largest and i from 1 to n. The Lorenz curve has the points (i / n, cumulative units / total). CR1, CR4 and CR10 are the shares of the 1, 4 and 10 largest holders.',
        'These are plain concentration measures. This file applies no thresholds to them.']),
      el('h2', { text: 'History views' }),
      para(['Age slices (kota.stages.ages): the surviving units of the tag, split by the author time of each unit into the last year, 1-2 years, 2-5 years, 5-10 years and more than 10 years before the commit date of the tag. Each slice has the measures of its own units. This file holds the age slices of cregit-tokens.',
        'Activity (kota.stages.activity): git log --no-merges up to the tag; a commit counts in a subsystem when it changes one of its files. The page shows the commits per year and the active persons and firms per year.',
        'Trailers (kota.stages.trailers): the footer lines of the commit messages (Signed-off-by, Reviewed-by, Acked-by, Tested-by, Reported-by, Suggested-by, Co-developed-by). The self-review share is the share of the Reviewed-by and Acked-by trailers, among those where reviewer and author both map to a firm and are not the same person, where the firm of the reviewer is the firm of the author.',
        'The history views exist for the rules maintainers-section and maintainers-list.']),
      el('h2', { text: 'Releases compared' }),
      para('The subsystem page puts the measures of each release of this file side by side: same subsystem name, rule, attribution and affiliation. A subsystem that is not in a release shows “not in this release”.'),
      el('h2', { text: 'Expert rules' }),
      para(['Share rule: a holder is an expert of a file when it holds at least τ of the units of the file. When no holder reaches τ, the largest holder is the expert. The default is τ = ' + m.default_expert.tau + '.',
        'DOA rule (doa-avelino-2016): DOA = 3.293 + 1.098·FA + 0.164·DL − 0.321·ln(1 + AC), from git log --no-merges --find-renames up to the tag. A holder is an author when DOA / (largest DOA of the file) is above 0.75 and DOA is at least 3.293. On the firm layer this is a KOTA extension.']),
      el('h2', { text: 'Adapters in this file' }),
      el('ul', null, used.map((a) => el('li', null, el('code', null, a), ': ', ADAPT(a)))),
      el('h2', { text: 'Run metadata' }),
      table([{ key: 'k', label: 'item' }, { key: 'v', label: 'value', cls: 'mono' }], [
        { k: 'releases in this file', v: B.releases.map((r) => r.tag).join(', ') },
        { k: 'release shown', v: R().tag }, { k: 'commit', v: m.commit || '–' },
        { k: 'data source', v: m.sources.label },
        { k: 'tie rule of the truck factor', v: (m.tie_break || []).join(', ') + ' (more units first, then holder id)' },
        { k: 'default expert rule', v: `${m.default_expert.rule}, τ = ${m.default_expert.tau}` },
        { k: 'expert rules of the sweep', v: (sweepFor() ? sweepFor().experts : []).join(', ') || '–' },
        { k: 'KOTA version of the run', v: m.kota_version || 'not recorded in these tables' },
        { k: 'KOTA commit of the run', v: m.kota_commit || 'not recorded in these tables' },
        { k: 'published', v: m.published || 'not published yet (no run.parquet)' },
        { k: 'curve size floor (units)', v: fInt(R().curve_floor) },
        { k: 'person curves', v: R().lite ? 'cregit-tokens only (a release to compare with)' : 'every attribution' },
        { k: 'file built', v: `${B.built}, KOTA ${B.builder.kota_version}, commit ${B.builder.kota_commit || '–'}` },
      ]),
      el('h3', { text: 'Source tables' }),
      el('ul', { class: 'small mono' }, [...m.sources.metrics, ...m.sources.holders, ...m.sources.files, m.sources.sweep, ...(m.sources.tree || []), ...(m.sources.orgs || []), m.sources.sections, m.sources.tree_names, ...(m.sources.history || []), m.sources.patchflow].filter(Boolean).map((p) => el('li', null, p))));
    if (m.adapters) {
      root.append(el('h3', { text: 'Adapter versions (run.parquet)' }),
        table([{ key: 'kind', label: 'kind' }, { key: 'name', label: 'name' }, { key: 'version', label: 'version', cls: 'mono' },
          { key: 'settings', label: 'settings', cls: 'mono', fmt: (x) => (x ? Object.entries(x).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(' ') : '–') }], m.adapters));
    }
    if (m.cost && m.cost.length) {
      root.append(el('h2', { text: 'Cost of the steps' }),
        table([{ key: 'release', label: 'release' }, { key: 'step', label: 'step', cls: 'mono' },
          { key: 'wall_s', label: 'wall time (s)', num: true, fmt: (x) => fNum(x, 1) }, { key: 'cpu_s', label: 'CPU time (s)', num: true, fmt: (x) => fNum(x, 1) },
          { key: 'peak_rss_mb', label: 'peak RSS (MB)', num: true, fmt: (x) => fNum(x, 0) }, { key: 'private_mb', label: 'private memory (MB)', num: true, fmt: (x) => fNum(x, 0) },
          { key: 'disk_mb', label: 'disk (MB)', num: true, fmt: (x) => fNum(x, 0) }], m.cost));
    }
    const lic = document.getElementById('vendor-licenses');
    root.append(el('h2', { text: 'Chart library' }),
      el('p', null, 'This file holds Vega 5.30.0, Vega-Lite 5.21.0 and vega-embed 6.26.0 (BSD 3-Clause licenses, University of Washington Interactive Data Lab). The licenses follow.'),
      el('pre', { class: 'lic' }, lic ? lic.textContent : ''));
  };

  V.limits = (root) => {
    root.append(el('h1', { text: 'Limitations' }),
      el('p', { class: 'lede', text: 'The known limits of the KOTA measures. Each item states the limit and its size. The number of an item does not change between builds.' }));
    const items = B.text.limitations;
    for (const g of uniq(items.map((x) => x.group))) {
      const list = items.filter((x) => x.group === g);
      root.append(el('h2', { text: g || 'Limits' }),
        el('ol', { class: 'limits', start: list[0].n }, list.map((x) => el('li', { id: `lim-${x.n}`, value: x.n, class: S.lim === String(x.n) ? 'hl' : null }, el('strong', null, x.title), ' ', x.text))));
    }
    root.append(el('h2', { text: 'Limits of this explorer' }),
      el('ul', null,
        el('li', null, `The selection recomputes sums only. The truck factor, the Pony Factor and the person measures of a selection need file-level data that this file does not hold; the pages show them ${KW}.`),
        el('li', null, 'Under maintainers-section and maintainers-list, one file can be in more than one subsystem, so a sum over subsystems counts such a file more than once.'),
        el('li', null, 'The age slices in this file are for cregit-tokens only. The history views exist for maintainers-section and maintainers-list only.'),
        el('li', null, 'With a line attribution and orgdb-4.9-parent, this file has no firm units per subsystem (page size).'),
        el('li', null, 'The releases to compare with hold person curves for cregit-tokens only.')));
  };

  const GLOSSARY = [
    ['Unit', 'The smallest piece of code or activity that KOTA counts. With cregit-tokens a unit is a token of the source code; with git blame it is a line. Each unit belongs to the commit that added it. With history-token-lineages a unit is a token lineage of the whole history, alive or deleted; with history-commits it is one file change of a commit.'],
    ['Authorship concentration', 'The degree to which few holders wrote the surviving code of a part of the kernel, at the tag. The attributions cregit-tokens, git-blame-lines-c100 and git-blame-lines-plain measure it.'],
    ['Contribution concentration', 'The degree to which few holders did the work on a part of the kernel, counted on activity. Deleted code counts the same as surviving code. The attributions history-token-lineages and history-commits measure it (date window: the whole history up to the tag). The Date window control selects another window where the run has one.'],
    ['Date window', 'The dates of the activity that a contribution value counts. A unit counts when its author time is after the start and up to and including the end. The default date window is the whole history up to the tag. A date window does not apply to the surviving-code values (authorship concentration): they count one snapshot at the tag.'],
    ['Holder', 'A person or an organization that holds units. A person holds the units of the commits that the person wrote. An organization holds the units of its persons.'],
    ['Layer', 'The person layer has persons as holders. The firm layer has organizations as holders.'],
    ['Pseudo holder', 'A holder of the firm layer that is not a firm: independent (a developer with no firm), free-provider (an address of a free mail provider), pre-git-import (the first git commit of 2005) and unknown. The firm measures leave them out.'],
    ['Coverage', 'On the firm layer: the units that firms hold divided by all units of the subsystem. On the person layer, coverage is always 1.'],
    ['Subsystem', 'A set of files given by a subsystem rule. A file can be in more than one subsystem.'],
    ['Selection', 'The release, attribution, affiliation, subsystem rule, expert rule and the included subsystems at the top of each page. Every page uses only the included subsystems.'],
    ['Included subsystem', 'A subsystem that is in the selection. Use the check boxes, “Include all” or “Exclude all” to change the set.'],
    ['Kernel-wide (all files)', 'A number of the (all) row of the rule: all files of the release. It does not change with the selection.'],
    ['Community', 'A mailing list (L:) of the MAINTAINERS file, with the files of the sections that name it (rule maintainers-list).'],
    ['Section', 'A section of the MAINTAINERS file, with its F: and N: patterns (rule maintainers-section).'],
    ['adaptive-dir', 'A folder rule: folders are split until each part holds at most 2 M units; parts below 50 k units of a split folder form “<folder>/(other)”.'],
    ['Expert', 'A holder that an expert rule assigns to a file. The truck factor removes experts.'],
    ['τ (tau)', 'The share threshold of the share rule. A holder is an expert of a file when it holds at least τ of the units of the file. The default is 0.05.'],
    ['DOA', 'Degree of Authorship (Avelino et al., ICPC 2016): 3.293 + 1.098·FA + 0.164·DL − 0.321·ln(1 + AC). The DOA rule has no τ.'],
    ['Truck factor (TF)', 'The number of holders that KOTA must remove before more than 50% of the files have no expert.'],
    ['person-TF', 'The truck factor of the person layer: a number of persons.'],
    ['firm-TF', 'The truck factor of the firm layer: a number of firms.'],
    ['Ratio', 'person-TF / firm-TF. It is empty when firm-TF is 0.'],
    ['Log2 ratio', 'log2(person-TF / firm-TF). Log2 ratio 0: person-TF equals firm-TF. Log2 ratio 1: person-TF is 2 times firm-TF. Log2 ratio 3: 8 times.'],
    ['Reversed', 'Firm-TF is above person-TF. Then the ratio is below 1 and the log2 ratio is below 0.'],
    ['Pony Factor', 'The fewest persons whose units together reach at least 50% of the units of the subsystem.'],
    ['Elephant Factor', 'The fewest holders whose units together reach at least 50% of the kept units. On the firm layer it is the CHAOSS Elephant Factor, on units of code, not on commits.'],
    ['Major owners', 'The largest holders whose units together are strictly more than 50%. Minor owners are all other holders.'],
    ['PF class', 'The class of a folder by its Pony Factor (Pilone et al., ICSME 2026): Hoarded (PF 1), Transitioning (PF 2), Team (PF 3 to 5), Community (PF more than 5).'],
    ['HHI', 'The sum of the squared shares of all holders, on the 0-1 scale. 1 means that one holder has all units.'],
    ['Effective holders', '1 / HHI: the number of equal holders that give the same HHI. On the firm layer: the effective number of firms (1/HHI).'],
    ['Gini', 'The Gini coefficient of the units of the holders, from 0 to 1. Gini 0: all holders have equal units. Gini near 1: few holders have almost all units.'],
    ['Lorenz curve', 'The holders in order of units, smallest first. The x axis is the share of holders, and the y axis is the share of units that they hold. The line y = x means equal units.'],
    ['Top-k curve', 'The share of the units that the k largest holders hold together, for k from 1 to the number of holders.'],
    ['CR1, CR4, CR10', 'Concentration ratios: the share of the 1, 4 or 10 largest holders.'],
    ['Age slice', 'The surviving units whose author time falls in one period before the tag (for example 1-2 years before the tag).'],
    ['Survival ratio', 'Of one holder: the tokens alive at the tag (surviving units) / the tokens that the holder ever added (contributed units), both counted as token lineages of the full token history. A holder with 0 tokens added has no ratio (none). The Subsystem page shows it per holder in “All-time code, deletions and fate”.'],
    ['Trailer', 'A footer line of a commit message, for example “Reviewed-by: name <address>”.'],
    ['Self-review share', 'Of the Reviewed-by or Acked-by trailers where the reviewer and the author both map to a firm and are not the same person: the share where it is the same firm.'],
    ['Patch flow', 'The trees (git repositories and branches) that carry patches into the mainline, and the merges between them.'],
    ['Attribution adapter', 'The adapter that splits files into units and gives each unit to a commit: cregit-tokens, git-blame-lines-c100 and git-blame-lines-plain (surviving code, authorship concentration); history-token-lineages and history-commits (the whole history, contribution concentration).'],
    ['Identity adapter', 'The adapter that maps commit authors to persons (for example cregit-unify).'],
    ['Affiliation adapter', 'The adapter that maps e-mail addresses to organizations (for example orgdb-4.9).'],
    ['Release', 'A kernel tag (for example v7.3). With the surviving-code attributions, each release measures the code that is alive at the tag. With the history attributions, it counts the history up to the tag.'],
  ];
  // ---------- tree names: the names of the patch-flow trees ----------
  const TN = { src: 'all', q: '', show: 250 };
  V['tree-names'] = (root) => {
    const labels = R().sub_labels || {};
    const rules = Object.keys(labels).sort();
    root.append(el('h2', { text: 'Tree names' }));
    if (!rules.length) { root.append(el('p', { text: 'This release has no names for the patch-flow trees.' })); return; }
    const rule = rules.includes(S.rule) ? S.rule : rules[0];
    root.append(el('p', null, 'A subsystem of a patch-flow rule is a maintainer git tree. Its name comes from one of four sources: ',
      el('strong', null, 'maintainers'), ' (the MAINTAINERS section whose T: line is the tree), ', el('strong', null, 'hand'),
      ' (the hand table kota/data/tree_names.csv), ', el('strong', null, 'fixed'), ' (mainline and “(no recent patch)”) or ',
      el('strong', null, 'none'), ' (the tree id).'));
    const units = new Map(rowsOf(R(), rule).map((r) => [r.name, r.units]));
    const all = Object.entries(labels[rule]).map(([tree, x]) => ({ tree, label: x[0], source: x[1], detail: x[2] || '', name: x[3] || '', units: units.get(tree) || 0 }));
    all.sort((a, b) => b.units - a.units || a.tree.localeCompare(b.tree));
    const counts = {}; for (const r of all) counts[r.source] = (counts[r.source] || 0) + 1;
    const ruleSel = el('select', { 'aria-label': 'Rule', onchange: (e) => go({ rule: e.target.value }) },
      rules.map((r) => el('option', { value: r, selected: r === rule ? true : null }, ruleLabel(r))));
    const srcSel = el('select', { 'aria-label': 'Source', onchange: (e) => { TN.src = e.target.value; render(); } },
      [['all', `all (${fInt(all.length)})`]].concat(['maintainers', 'hand', 'fixed', 'none'].map((k) => [k, `${k} (${fInt(counts[k] || 0)})`]))
        .map(([v, t]) => el('option', { value: v, selected: v === TN.src ? true : null }, t)));
    const search = el('input', { type: 'search', value: TN.q, placeholder: 'Part of a name or tree id', 'aria-label': 'Search trees' });
    search.addEventListener('input', debounce(() => { TN.q = search.value; render(); }, 300));
    root.append(el('div', { class: 'controls' }, el('label', { class: 'ctl' }, 'Rule', ruleSel), el('label', { class: 'ctl' }, 'Source', srcSel),
      el('label', { class: 'ctl' }, 'Search', search)));
    const q = TN.q.toLowerCase();
    const shown = all.filter((r) => (TN.src === 'all' || r.source === TN.src) && (!q || r.tree.toLowerCase().includes(q) || r.label.toLowerCase().includes(q)));
    root.append(table([
      { key: 'tree', label: 'tree id', cls: 'mono', cell: (r) => el('a', { href: linkTo({ view: 'subsystem', sub: r.tree, rule }), target: '_self' }, r.tree) },
      { key: 'label', label: 'name' },
      { key: 'source', label: 'source' },
      { key: 'detail', label: 'section or reason', cell: (r) => r.source === 'maintainers' ? 'MAINTAINERS section' + (r.detail !== r.name ? `: ${r.detail}` : '') : r.detail },
      { key: 'units', label: 'units', num: true, fmt: fInt },
    ], shown.slice(0, TN.show)));
    if (shown.length > TN.show) root.append(el('p', { class: 'caption' }, `The ${fInt(TN.show)} largest of ${fInt(shown.length)} trees are in the table. `,
      el('button', { class: 'link', type: 'button', onclick: () => { TN.show += 500; render(); } }, 'Show 500 more')));
  };

  V.glossary = (root) => {
    root.append(el('h1', { text: 'Glossary' }),
      el('dl', { class: 'gloss' }, GLOSSARY.map(([t, d]) => [el('dt', { id: 'g-' + t.toLowerCase().replace(/[^a-z0-9]+/g, '-') }, t), el('dd', null, d)])));
  };

/*@@INCLUDES@@*/

  // ---------- frame ----------
  function renderNav() {
    const ul = document.getElementById('nav');
    ul.replaceChildren();
    let g = null;
    for (const v of VIEWS) {
      if (v.group !== g) { g = v.group; ul.append(el('li', { class: 'group', 'aria-hidden': 'true' }, g)); }
      ul.append(el('li', null, el('a', { href: linkTo({ view: v.id, lim: '' }), target: '_self', 'aria-current': S.view === v.id ? 'page' : null }, v.title)));
    }
  }
  function render() {
    renderToken++;
    clearCharts();
    renderNav();
    renderSettings();
    const m = meta();
    document.getElementById('release-line').textContent = `Release ${R().tag} · commit ${m.commit ? m.commit.slice(0, 12) : '–'} · built ${B.built.slice(0, 10)}`;
    const root = document.getElementById('view');
    root.replaceChildren();
    const v = VIEWS.find((x) => x.id === S.view);
    document.title = `${v.title} · KOTA explorer ${R().tag}`;
    if ((S.view === 'expert' || S.exp !== defaultExp()) && sweepPending()) {
      const token = renderToken;
      root.append(el('p', { class: 'small muted', text: 'Decoding the expert-rule sweep…' }));
      loadSweeps().then(() => { if (token === renderToken) render(); }).catch((e) => {
        console.error(e);
        root.replaceChildren(el('p', { class: 'error', text: 'The expert-rule sweep did not load: ' + e.message }));
      });
      return;
    }
    if (PF_VIEWS.includes(S.view) && pfPending()) {
      const token = renderToken;
      root.append(el('p', { class: 'small muted', text: 'Decoding the patch flow…' }));
      loadFlows().then(() => { if (token === renderToken) render(); }).catch((e) => {
        console.error(e);
        if (token === renderToken) render();
      });
      return;
    }
    if (AT_VIEWS.includes(S.view) && atPending()) {
      const token = renderToken;
      root.append(el('p', { class: 'small muted', text: 'Decoding the all-time history…' }));
      loadAlltime().then(() => { if (token === renderToken) render(); }).catch((e) => {
        console.error(e);
        if (token === renderToken) render();
      });
      return;
    }
    try { V[S.view](root); } catch (e) {
      console.error(e);
      root.append(el('p', { class: 'error', text: 'This section did not render: ' + e.message }));
    }
    if (S.view === 'limits' && S.lim) { const t = document.getElementById('lim-' + S.lim); if (t) t.scrollIntoView(); }
    else if (lastView !== S.view) window.scrollTo(0, 0);
    lastView = S.view;
  }
  let lastView = null;

  async function load() {
    const data = await decodeB64(document.getElementById('kota-bundle').textContent);
    if (data.schema !== SCHEMA) throw new Error(`bundle schema ${data.schema}, app schema ${SCHEMA}`);
    return data;
  }

  load().then((data) => {
    B = data;
    window.KOTA = { bundle: B, state: S, history: historyOf, sweeps: loadSweeps, flows: loadFlows, alltime: loadAlltime, included, selectionAgg };
    readHash();
    history.replaceState(null, '', '#' + makeHash());
    render();
    addEventListener('hashchange', () => { readHash(); render(); });
    addEventListener('resize', debounce(() => { if (S.view === 'heat-tree' || S.view === 'subsystem') render(); }, 250));
    const mq = matchMedia('(prefers-color-scheme: dark)');
    if (mq.addEventListener) mq.addEventListener('change', () => render());
    document.documentElement.dataset.ready = '1';
  }).catch((e) => {
    console.error(e);
    document.getElementById('view').replaceChildren(el('p', { class: 'error', text: 'The data did not load: ' + e.message }));
    document.documentElement.dataset.ready = 'error';
  });
})();
