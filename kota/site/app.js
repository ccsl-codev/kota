/* KOTA explorer app. The data is the gzip JSON bundle in #kota-bundle; nothing loads from the network. */
'use strict';
(function () {
  const SCHEMA = 1;
  const VL = 'https://vega.github.io/schema/vega-lite/v5.json';
  let B = null;
  const S = {};
  const charts = [];
  const cache = new Map();
  let tableLimit = 100;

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
  const median = (a) => quantile(a, 0.5);
  function quantile(arr, q) {
    const a = arr.filter(isNum).sort((x, y) => x - y);
    if (!a.length) return null;
    const pos = (a.length - 1) * q, lo = Math.floor(pos), hi = Math.ceil(pos);
    return a[lo] + (a[hi] - a[lo]) * (pos - lo);
  }
  const uniq = (a) => [...new Set(a)];
  const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

  // ---------- vocabulary ----------
  const RULE_LABEL = {
    'maintainers-section': 'MAINTAINERS sections',
    'maintainers-list': 'MAINTAINERS lists (communities)',
    'top-dir-2': 'folders, 2 levels',
    'pilone-meirelles-2026': 'Pilone and Meirelles 2026',
  };
  const ATTR_LABEL = {
    'cregit-tokens': 'tokens (cregit-tokens)',
    'git-blame-lines-c100': 'lines, git blame -C100',
    'git-blame-lines-plain': 'lines, plain git blame',
  };
  const attrLabel = (a) => ATTR_LABEL[a] || a;
  const ruleLabel = (r) => (RULE_LABEL[r] ? `${RULE_LABEL[r]} (${r})` : r);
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

  const VIEWS = [
    { id: 'overview', title: 'Overview', group: 'Data' },
    { id: 'subsystems', title: 'Subsystems', group: 'Data', settings: true },
    { id: 'person-firm', title: 'Person vs firm', group: 'Data', settings: true },
    { id: 'heat-tree', title: 'Heat tree', group: 'Data', settings: true, noRule: true },
    { id: 'curves', title: 'Concentration curves', group: 'Data', settings: true },
    { id: 'measures', title: 'Concentration measures', group: 'Data', settings: true },
    { id: 'orgs', title: 'Organizations', group: 'Data', settings: true, noRule: true },
    { id: 'expert', title: 'Expert rule', group: 'Data', settings: true },
    { id: 'method', title: 'Method', group: 'Reference' },
    { id: 'limits', title: 'Limitations', group: 'Reference' },
    { id: 'glossary', title: 'Glossary', group: 'Reference' },
  ];
  VIEWS[0].settings = true;

  // ---------- data access ----------
  const R = () => B.releases.find((r) => r.tag === S.rel) || B.releases[0];
  const meta = () => R().meta;
  const comboKey = () => [S.attr, S.ident, S.aff].join('|');
  const subKey = (rule = S.rule) => [S.attr, S.ident, S.aff, rule].join('|');
  const defaultExp = () => `${meta().default_expert.rule} ${meta().default_expert.tau}`;
  const sweepFor = (rule = S.rule) => R().expert_sweep[subKey(rule)] || null;
  const expOptions = () => { const s = sweepFor(); return s ? s.experts : [defaultExp()]; };
  const ADAPT = (name) => (B.text.adapters[name] || name);

  function rows(rule = S.rule, exp = S.exp) {
    const key = `${S.rel}#${subKey(rule)}#${exp}`;
    if (cache.has(key)) return cache.get(key);
    const t = R().subsystems[subKey(rule)];
    if (!t) return [];
    const cols = Object.keys(t);
    const sw = sweepFor(rule);
    const ei = sw && exp !== defaultExp() ? sw.experts.indexOf(exp) : -1;
    const out = [];
    for (let i = 0; i < t.name.length; i++) {
      const o = { i };
      for (const c of cols) o[c] = t[c][i];
      if (ei >= 0) {
        o.p_tf = sw.p_tf[ei][i];
        o.f_tf = sw.f_tf[ei][i];
        o.ratio = o.f_tf ? o.p_tf / o.f_tf : null;
        o.log2_ratio = o.f_tf && o.p_tf ? Math.log2(o.p_tf / o.f_tf) : null;
        o.reversed = !!(o.f_tf && isNum(o.p_tf) && o.p_tf < o.f_tf);
      }
      out.push(o);
    }
    cache.set(key, out);
    return out;
  }
  const subRows = (rule) => rows(rule).filter((r) => r.name !== '(all)');
  const kernelRow = (rule) => rows(rule).find((r) => r.name === '(all)');
  const byName = (name, rule) => rows(rule).find((r) => r.name === name);
  const personCurve = (name) => ((R().person_curves[[S.attr, S.ident, S.rule].join('|')] || {})[name]) || null;
  const firmCurve = (name) => ((R().firm_curves[subKey()] || {})[name]) || null;

  function exampleRow(list) {
    const pref = { 'maintainers-list': 'netdev@vger.kernel.org', 'maintainers-section': 'NETWORKING DRIVERS', 'top-dir-2': 'drivers/net' };
    const sel = S.sub && list.find((r) => r.name === S.sub);
    if (sel) return sel;
    const p = list.find((r) => r.name === pref[S.rule]);
    if (p) return p;
    return [...list].sort((a, b) => b.units - a.units)[0];
  }

  // ---------- state and URL ----------
  const DEFAULTS = {
    view: 'overview', rel: '', attr: '', ident: '', aff: '', rule: '', exp: '', q: '', min: '0', comm: '',
    sort: 'units', dir: 'desc', sub: '', subs: [], xs: 'log', root: '/', lv: '2', col: 'firm', tiles: '60',
    base: 'firm', zoom: '10', meas: 'hhi', org: '', om: 'commits', layer: 'person', lim: '',
  };
  const ALWAYS = ['view', 'rel', 'attr', 'ident', 'aff', 'rule', 'exp'];
  const pick = (v, allowed, ...pref) => {
    if (allowed.includes(v)) return v;
    for (const p of pref) if (allowed.includes(p)) return p;
    return allowed[0] || '';
  };
  const SORT_KEYS = ['name', 'units', 'files', 'p_holders', 'f_holders', 'p_tf', 'f_tf', 'ratio', 'log2_ratio', 'reversed',
    'pony', 'f_ef', 'coverage', 'p_hhi', 'f_hhi', 'p_gini', 'f_gini', 'overlap'];

  function validate() {
    S.view = pick(S.view, VIEWS.map((v) => v.id));
    S.rel = pick(S.rel, B.releases.map((r) => r.tag));
    const combos = R().combos;
    S.attr = pick(S.attr, uniq(combos.map((c) => c.attribution)), 'cregit-tokens');
    S.ident = pick(S.ident, uniq(combos.filter((c) => c.attribution === S.attr).map((c) => c.identity)), 'cregit-unify');
    S.aff = pick(S.aff, uniq(combos.filter((c) => c.attribution === S.attr && c.identity === S.ident).map((c) => c.affiliation)), 'orgdb-4.9');
    S.rule = pick(S.rule, R().rules.filter((r) => R().subsystems[subKey(r)]), 'maintainers-section');
    S.exp = pick(S.exp, expOptions(), defaultExp());
    S.q = String(S.q || '').slice(0, 200);
    S.min = String(Math.max(0, parseInt(S.min, 10) || 0));
    S.comm = R().community_map[S.comm] ? S.comm : '';
    if (S.rule !== 'maintainers-section') S.comm = '';
    S.sort = pick(S.sort, SORT_KEYS, 'units');
    S.dir = pick(S.dir, ['desc', 'asc']);
    const names = new Set(rows().map((r) => r.name));
    S.sub = names.has(S.sub) && S.sub !== '(all)' ? S.sub : '';
    S.subs = uniq((Array.isArray(S.subs) ? S.subs : []).filter((n) => names.has(n))).slice(0, 8);
    S.xs = pick(S.xs, ['log', 'linear']);
    const tree = R().tree[comboKey()];
    S.root = tree && tree.node.includes(S.root) ? S.root : '/';
    S.lv = pick(S.lv, ['2', '1']);
    S.col = pick(S.col, ['firm', 'person']);
    S.tiles = String(Math.min(120, Math.max(10, parseInt(S.tiles, 10) || 60)));
    S.base = pick(S.base, ['firm', 'all']);
    S.zoom = String(Math.min(10, Math.max(1, parseFloat(S.zoom) || 10)));
    S.meas = pick(S.meas, ['hhi', 'gini', 'eff', 'cr1', 'cr4', 'cr10']);
    const orgs = orgTables();
    S.org = orgs && orgs.org_summary.org_id.includes(S.org) ? S.org : '';
    S.om = pick(S.om, ['commits', 'persons', 'files']);
    S.layer = pick(S.layer, ['person', 'firm']);
    S.lim = /^\d{1,3}$/.test(S.lim) ? S.lim : '';
  }

  function readHash() {
    let p;
    try { p = new URLSearchParams(location.hash.slice(1)); } catch (e) { p = new URLSearchParams(); }
    for (const k of Object.keys(DEFAULTS)) {
      if (k === 'subs') S.subs = p.getAll('subs');
      else S[k] = p.has(k) ? p.get(k) : DEFAULTS[k];
    }
    validate();
  }
  function makeHash(over) {
    const st = Object.assign({}, S, over || {});
    const p = new URLSearchParams();
    for (const k of Object.keys(DEFAULTS)) {
      if (k === 'subs') { for (const n of st.subs || []) p.append('subs', n); continue; }
      const v = st[k];
      if (v == null || v === '') continue;
      if (!ALWAYS.includes(k) && String(v) === String(DEFAULTS[k])) continue;
      p.set(k, v);
    }
    return p.toString();
  }
  const linkTo = (over) => '#' + makeHash(over);
  function go(over, push = true) {
    const viewChange = over && over.view && over.view !== S.view;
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
    f.append(...t.map((x) => el('p', null, x)));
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
    if (!o.noExpert) {
      out.push(`Experts: ${expLabel(S.exp)}. The truck factor breaks ties by units (more units first), then by holder id (tie rule: ${(m.tie_break || []).join(', ')}).`);
    }
    if (!o.noSource) out.push(`Source: the ${m.sources.label} of KOTA (${m.sources.metrics.length} metrics tables, ${m.sources.holders.length} holders tables).`);
    return out;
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
      el('section', null, el('h3', { text: 'How it was computed' }), el('ul', null, o.computed.map((x) => el('li', null, x)))),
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
  function minCtl() {
    const inp = el('input', { type: 'number', min: 0, step: 1000, value: S.min, inputmode: 'numeric', style: 'width:9em' });
    inp.addEventListener('change', () => go({ min: inp.value }, false));
    return el('label', { class: 'ctl' }, 'Minimum size (units)', inp);
  }
  function subsetPicker(withCurvesOnly) {
    const names = subRows().filter((r) => !withCurvesOnly || personCurve(r.name)).map((r) => r.name);
    const listId = 'subnames-' + S.rule.replace(/\W/g, '');
    const dl = el('datalist', { id: listId }, ['(all)', ...names].map((n) => el('option', { value: n })));
    const inp = el('input', { type: 'text', list: listId, placeholder: 'Type a subsystem name', style: 'width:min(28em,100%)', 'aria-label': 'Add a subsystem' });
    const add = () => {
      const v = inp.value.trim();
      if (v && (v === '(all)' || names.includes(v)) && !S.subs.includes(v)) go({ subs: [...S.subs, v].slice(0, 8) });
    };
    inp.addEventListener('change', add);
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') add(); });
    return el('div', null,
      el('label', { class: 'ctl' }, `Subsystems (up to 8${withCurvesOnly ? `; curves exist for subsystems with at least ${fInt(R().curve_floor)} units` : ''})`, inp), dl,
      el('div', { class: 'chips' }, S.subs.map((n) => el('span', { class: 'chip' }, n, el('button', { type: 'button', 'aria-label': `Remove ${n}`, onclick: () => go({ subs: S.subs.filter((x) => x !== n) }) }, '×')))));
  }
  function chosenSubs() {
    if (S.subs.length) return S.subs;
    const ex = exampleRow(subRows().filter((r) => personCurve(r.name)));
    return ['(all)', ex ? ex.name : null].filter(Boolean);
  }
  const placeholder = (title, text) => el('div', { class: 'placeholder' }, el('h3', { text: title }), para(text));

  // ---------- views ----------
  const V = {};

  V.overview = (root) => {
    const k = kernelRow();
    const m = meta();
    const orgStats = R().orgs && R().orgs.stats;
    root.append(el('h1', { text: 'Overview' }),
      el('p', { class: 'lede' }, 'KOTA measures how the knowledge of the Linux kernel source code is concentrated in persons and in firms. ',
        'It counts the units of code that are alive at one release tag, gives each unit to the person who wrote it and to the firm of that person, ',
        'and computes concentration measures per subsystem on two layers: the person layer and the firm layer.'),
      el('h2', { text: 'Data scope' }),
      el('div', { class: 'tiles' },
        tile(R().tag, 'release tag'),
        tile(m.commit ? m.commit.slice(0, 12) : '–', 'commit', 'mono-v'),
        orgStats && orgStats.tag_time ? tile(orgStats.tag_time.slice(0, 10), 'tag date') : null,
        tile(fInt(k && k.files), 'files with units'),
        tile(fBig(k && k.units), `units (${S.attr})`),
        tile(fInt(k && k.p_holders), 'persons'),
        tile(fInt(k && k.f_holders), 'firms'),
        R().rules.map((r) => tile(fInt(subRows(r).length), `subsystems: ${RULE_LABEL[r] || r}`))),
      el('h2', { text: 'Kernel-wide values' }),
      el('p', { class: 'caption' }, `The whole kernel as one subsystem, with the settings above (${expLabel(S.exp)}).`),
      el('div', { class: 'tiles' },
        tile(fInt(k && k.p_tf), 'person-TF'), tile(fInt(k && k.f_tf), 'firm-TF'),
        tile(fNum(k && k.ratio, 1), 'ratio (person-TF / firm-TF)'), tile(fNum(k && k.log2_ratio, 2), 'log2 ratio'),
        tile(fInt(k && k.pony), 'Pony Factor (persons)'), tile(fInt(k && k.f_ef), 'Elephant Factor (firms)'),
        tile(fPct(k && k.coverage), 'firm coverage'),
        tile(fNum(k && k.p_hhi, 4), 'person HHI'), tile(fNum(k && k.f_hhi, 4), 'firm HHI'),
        tile(fNum(k && k.p_gini, 3), 'person Gini'), tile(fNum(k && k.f_gini, 3), 'firm Gini')));
    const comboRows = R().combos.map((c) => {
      const t = R().subsystems[[c.attribution, c.identity, c.affiliation, S.rule].join('|')];
      if (!t) return null;
      const i = t.name.indexOf('(all)');
      const o = { combo: `${c.attribution} · ${c.identity} · ${c.affiliation}` };
      for (const key of Object.keys(t)) o[key] = t[key][i];
      return o;
    }).filter(Boolean);
    root.append(el('h3', { text: 'Kernel-wide values for each adapter combination (default expert rule)' }),
      table([
        { key: 'combo', label: 'attribution · identity · affiliation' },
        { key: 'units', label: 'units', num: true, fmt: fInt }, { key: 'p_holders', label: 'persons', num: true, fmt: fInt },
        { key: 'f_holders', label: 'firms', num: true, fmt: fInt }, { key: 'p_tf', label: 'person-TF', num: true, fmt: fInt },
        { key: 'f_tf', label: 'firm-TF', num: true, fmt: fInt }, { key: 'ratio', label: 'ratio', num: true, fmt: (x) => fNum(x, 1) },
        { key: 'log2_ratio', label: 'log2 ratio', num: true, fmt: (x) => fNum(x, 2) }, { key: 'pony', label: 'Pony F.', num: true, fmt: fInt },
        { key: 'f_ef', label: 'Elephant F.', num: true, fmt: fInt }, { key: 'coverage', label: 'coverage', num: true, fmt: (x) => fPct(x) },
      ], comboRows));
    const src = m.sources;
    root.append(el('h2', { text: 'The data in this file' }),
      table([{ key: 's', label: 'section' }, { key: 'd', label: 'data' }, { key: 'p', label: 'source tables', cls: 'mono' }], [
        { s: 'Subsystems, Person vs firm, Concentration curves and measures', d: `${src.label} of release ${R().tag}`, p: src.metrics.concat(src.holders).join(' · ') },
        { s: 'Expert rule', d: src.sweep ? 'the expert-rule sweep' : 'not in this build', p: src.sweep || '–' },
        { s: 'Heat tree', d: src.tree.length ? 'the tree tables' : 'not in this build', p: src.tree.join(' · ') || '–' },
        { s: 'Subsystems (community drill-down)', d: src.community_map || 'not in this build', p: '–' },
        { s: 'Subsystems (MAINTAINERS entries)', d: src.sections ? `the MAINTAINERS sections at ${R().tag}, with public maintainer and reviewer names` : 'not in this build', p: src.sections || '–' },
        { s: 'Organizations', d: src.orgs ? 'the organization tables' : 'not in this build', p: (src.orgs || []).join(' · ') || '–' },
      ]),
      el('p', { class: 'caption' }, `File built ${B.built} by KOTA ${B.builder.kota_version} (commit ${(B.builder.kota_commit || '').slice(0, 12)}).`),
      notes({
        shows: 'The release, the scope of the data and the kernel-wide values of the main measures, with no comment.',
        read: 'A tile gives one number and its name. The kernel-wide values treat the whole kernel as one subsystem. The table repeats the kernel-wide values for each combination of adapters in this file. Use the settings above to change the attribution, the identity, the affiliation, the subsystem rule and the expert rule. The Glossary defines each term.',
        computed: computedCommon(),
        limits: [1, 2, 5, 6, 8],
      }));
  };

  const SUB_COLS = () => [
    { key: 'name', label: 'subsystem', cls: 'name', cell: (r) => el('button', { class: 'link', type: 'button', onclick: () => go({ sub: r.name }) }, r.name) },
    { key: 'units', label: 'units', num: true, fmt: fInt },
    { key: 'files', label: 'files', num: true, fmt: fInt },
    { key: 'p_holders', label: 'persons', num: true, fmt: fInt },
    { key: 'f_holders', label: 'firms', num: true, fmt: fInt },
    { key: 'p_tf', label: 'person-TF', num: true, fmt: fInt },
    { key: 'f_tf', label: 'firm-TF', num: true, fmt: fInt },
    { key: 'ratio', label: 'ratio', num: true, fmt: (x) => fNum(x, 2) },
    { key: 'log2_ratio', label: 'log2 ratio', num: true, fmt: (x) => fNum(x, 2) },
    { key: 'reversed', label: 'reversed', fmt: (x) => (x ? 'yes' : '') },
    { key: 'pony', label: 'Pony F.', num: true, fmt: fInt, title: 'Pony Factor (persons)' },
    { key: 'f_ef', label: 'Elephant F.', num: true, fmt: fInt, title: 'Elephant Factor (firms)' },
    { key: 'coverage', label: 'coverage', num: true, fmt: (x) => fPct(x) },
    { key: 'p_hhi', label: 'HHI p', num: true, fmt: (x) => fNum(x, 3) },
    { key: 'f_hhi', label: 'HHI f', num: true, fmt: (x) => fNum(x, 3) },
    { key: 'p_gini', label: 'Gini p', num: true, fmt: (x) => fNum(x, 3) },
    { key: 'f_gini', label: 'Gini f', num: true, fmt: (x) => fNum(x, 3) },
  ];
  function filtered() {
    const min = +S.min;
    const q = S.q.toLowerCase();
    let list = subRows().filter((r) => r.units >= min && (!q || r.name.toLowerCase().includes(q)));
    if (S.comm) {
      const m = new Map(R().community_map[S.comm].map(([s, u]) => [s, u]));
      list = list.filter((r) => m.has(r.name)).map((r) => Object.assign({}, r, { overlap: m.get(r.name) }));
    }
    return list;
  }
  function sortRows(list) {
    const k = S.sort, d = S.dir === 'asc' ? 1 : -1;
    return [...list].sort((a, b) => {
      const x = a[k], y = b[k];
      if (k === 'name') return d * String(x).localeCompare(String(y));
      const xn = x == null ? -Infinity : +x, yn = y == null ? -Infinity : +y;
      return xn === yn ? a.name.localeCompare(b.name) : d * (xn - yn);
    });
  }

  V.subsystems = (root) => {
    const all = subRows();
    root.append(el('h1', { text: 'Subsystems' }),
      el('p', { class: 'lede' }, `${ruleLabel(S.rule)}: ${ADAPT(S.rule)}.`));
    const search = el('input', { type: 'search', value: S.q, placeholder: 'Part of a name', style: 'width:min(24em,100%)' });
    const commNames = Object.keys(R().community_map).sort();
    const ctl = el('div', { class: 'controls' },
      el('label', { class: 'ctl' }, 'Search', search), minCtl(),
      S.rule === 'maintainers-section' && commNames.length
        ? selectCtl('Community (MAINTAINERS list)', 'comm', [['', 'all sections'], ...commNames.map((c) => [c, c])]) : null);
    root.append(ctl);
    const host = el('div');
    root.append(host);
    const draw = () => {
      host.replaceChildren();
      if (S.sub) host.append(detail(S.sub));
      const list = sortRows(filtered());
      const cols = SUB_COLS();
      if (S.comm) cols.splice(2, 0, { key: 'overlap', label: 'units in the community', num: true, fmt: fInt, title: 'units of the files that are in this section and in the community' });
      host.append(el('p', { class: 'caption' }, `${fInt(list.length)} of ${fInt(all.length)} subsystems match.` + (S.comm ? ` The sections of the community ${S.comm}.` : '')),
        table(cols, list.slice(0, tableLimit), { sortable: true, rowClass: (r) => (r.name === S.sub ? 'sel' : null) }));
      if (list.length > tableLimit) {
        host.append(el('div', { class: 'more' }, el('button', { type: 'button', onclick: () => { tableLimit += 200; draw(); } }, `Show 200 more (${fInt(list.length - tableLimit)} not shown)`)));
      }
    };
    search.addEventListener('input', debounce(() => { S.q = search.value; tableLimit = 100; history.replaceState(null, '', '#' + makeHash()); draw(); }, 200));
    draw();
    const ex = exampleRow(all);
    root.append(notes({
      shows: `One row for each subsystem of the rule ${S.rule}, with the main measures of both layers. Select a name to see all measures of one subsystem.`,
      read: [
        'Select a column header to sort by it; select it again to change the order. The search keeps the names that hold the text. The minimum size keeps the subsystems with at least that number of units. With MAINTAINERS sections, the community list keeps the sections that share files with one MAINTAINERS list, and adds the units of these shared files.',
        'The “p” columns are the person layer and the “f” columns the firm layer. A subsystem is reversed when firm-TF is above person-TF.',
        ex ? `Example: ${ex.name} has ${fInt(ex.p_holders)} persons and ${fInt(ex.f_holders)} firms; ${fInt(ex.pony)} persons and ${fInt(ex.f_ef)} firms hold half of its units (Pony Factor and Elephant Factor). Its person-TF is ${fInt(ex.p_tf)} and its firm-TF is ${fInt(ex.f_tf)}.` : '',
      ],
      computed: computedCommon().concat(R().meta.sources.community_map ? [`Community drill-down: ${R().meta.sources.community_map}. A file is in a community when its MAINTAINERS section names the list.`] : [],
        R().meta.sources.sections ? [`MAINTAINERS entries: ${R().meta.sources.sections}, from MAINTAINERS at ${R().tag}. The entry text is rebuilt from the lines of the section in file order. Maintainer and reviewer names and e-mails come from this public file; the organization comes from the e-mail domain.`] : []),
      limits: [1, 2, 7, 9, 10, 11],
    }));
  };

  // ---------- MAINTAINERS metadata (public names and e-mails of the MAINTAINERS file) ----------
  function secIndex() {
    const st = R().sections;
    if (!st) return null;
    const key = 'sec|' + R().tag;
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
  const plural = (n, w) => `${fInt(n)} ${w}${n === 1 ? '' : 's'}`;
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
    const rows = (idx.byList.get(name) || []).map(secRow);
    const box = el('details', { class: 'panel maint', open: open ? true : null });
    box.append(el('summary', null, el('strong', null, `MAINTAINERS sections of the list ${name}`), ` · ${fInt(rows.length)} sections`));
    if (!rows.length) {
      box.append(el('p', { class: 'small', text: 'No MAINTAINERS section names this list.' }));
      return box;
    }
    rows.sort((a, b) => (b.matched_tokens || 0) - (a.matched_tokens || 0) || a.line - b.line);
    box.append(table([
      { key: 'title', label: 'section', cell: (x) => el('a', { href: linkTo({ view: 'subsystems', rule: 'maintainers-section', sub: x.title, q: '', comm: '' }), target: '_self' }, x.title) },
      { key: 'status', label: 'status' },
      { key: 'maintainers', label: 'maintainers (M:)', cell: (x) => people(x.maintainers).map((p) => p.name || p.email).join(', ') || '–' },
      { key: 'orgs', label: 'organizations', cell: (x) => (x.maintainer_orgs || []).map(([o, n]) => `${o} (${n})`).join(', ') || '–' },
      { key: 'matched_files', label: 'files with tokens', num: true, fmt: fInt },
      { key: 'matched_tokens', label: 'tokens', num: true, fmt: fInt },
      { key: 'line', label: 'source', cell: (x) => el('a', { href: x.source_url, rel: 'noopener' }, `line ${fInt(x.line)}`) }], rows.slice(0, LIST_SECTIONS)),
    el('p', { class: 'caption' }, (rows.length > LIST_SECTIONS ? `The ${LIST_SECTIONS} sections with the most tokens are in the table; ${fInt(rows.length - LIST_SECTIONS)} more are not. ` : '') +
      'A section is in the list when one of its L: lines names the list. Select a section to see its full entry.'));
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

  function maintSection(names) {
    const panels = names.map((n) => maintPanel(n, S.rule, false)).filter(Boolean);
    return el('div', null, panels.length ? [el('h2', { text: 'MAINTAINERS entries of the chosen subsystems' }), panels] : null);
  }

  function detail(name) {
    const r = byName(name);
    const box = el('section', { class: 'panel', 'aria-label': `Subsystem ${name}` });
    if (!r) return box;
    box.append(el('div', { style: 'display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;align-items:baseline' },
      el('h2', { style: 'margin:0', text: name }),
      el('div', null,
        el('a', { href: linkTo({ view: 'curves', subs: uniq([...S.subs.length ? S.subs : ['(all)'], name]) }), target: '_self' }, 'Concentration curves'), ' · ',
        el('button', { class: 'link', type: 'button', onclick: () => go({ sub: '' }) }, 'Close'))));
    box.append(el('div', { class: 'tiles' },
      tile(fInt(r.units), 'units'), tile(fInt(r.files), 'files'), tile(fInt(r.p_holders), 'persons'), tile(fInt(r.f_holders), 'firms'),
      tile(fInt(r.p_tf), 'person-TF'), tile(fInt(r.f_tf), 'firm-TF'), tile(fNum(r.ratio, 2), 'ratio'), tile(fNum(r.log2_ratio, 2), 'log2 ratio'),
      tile(r.reversed ? 'yes' : 'no', 'reversed'), tile(fInt(r.pony), 'Pony Factor'), tile(fInt(r.f_ef), 'Elephant Factor (firms)'),
      tile(fPct(r.coverage), 'firm coverage'), tile(fNum(r.p_eff, 1), 'effective persons'), tile(fNum(r.f_eff, 1), 'effective firms')),
      maintPanel(name, S.rule, true));
    const parts = [{ who: 'firms', share: r.coverage, what: 'organizations of the database' }]
      .concat(PSEUDO.map(([k, id, what]) => ({ who: id, share: r[k], what })));
    box.append(el('h3', { text: 'Units by kind of firm-layer holder' }),
      table([{ key: 'who', label: 'holder' }, { key: 'what', label: 'what it is' },
        { key: 'share', label: 'share of the units', num: true, fmt: (x) => fPct(x) },
        { key: 'bar', label: '', cell: (x) => el('span', { class: 'bar', style: `width:${Math.round((x.share || 0) * 160)}px` }) }], parts));
    const grid = el('div', { class: 'grid2' });
    box.append(grid);
    const tops = (R().top_firms[subKey()] || {})[name] || [];
    const firms = tops.map(([i, s], j) => ({ holder: R().firm_names[i], share: s / 10000, rank: j + 1 }));
    const c1 = chartBox();
    grid.append(el('div', null, el('h3', { text: `The ${firms.length} largest firms (share of firm units)` }), c1));
    if (firms.length) {
      vl(c1, { height: Math.max(120, firms.length * 22), data: { values: firms },
        mark: { type: 'bar', color: css('--firms'), cornerRadiusEnd: 2 },
        encoding: { y: { field: 'holder', type: 'nominal', sort: null, title: null },
          x: { field: 'share', type: 'quantitative', axis: { format: '.0%' }, title: 'share of the firm units' },
          tooltip: [{ field: 'holder', title: 'firm' }, { field: 'share', format: '.2%', title: 'share' }] } });
    }
    const pc = personCurve(name);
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
    if (S.rule === 'maintainers-list' && R().community_map[name]) {
      const secs = R().community_map[name];
      box.append(el('h3', { text: `MAINTAINERS sections in this community (${secs.length})` }),
        el('p', { class: 'small' }, el('a', { href: linkTo({ view: 'subsystems', rule: 'maintainers-section', comm: name, sub: '', q: '' }), target: '_self' }, 'Show these sections with their measures')),
        table([{ key: 0, label: 'section', cls: 'name' }, { key: 1, label: 'units in the community', num: true, fmt: fInt }], secs.slice(0, 15)),
        secs.length > 15 ? el('p', { class: 'caption', text: `${secs.length - 15} more sections are in the full list.` }) : null);
    }
    return box;
  }

  V['person-firm'] = (root) => {
    const min = +S.min;
    const all = subRows().filter((r) => r.units >= min);
    const log = S.xs === 'log';
    const pts = all.filter((r) => isNum(r.p_tf) && isNum(r.f_tf) && (!log || r.p_tf > 0));
    const dropped = all.length - pts.length;
    root.append(el('h1', { text: 'Person vs firm' }),
      el('p', { class: 'lede', text: 'Person-TF against firm-TF for each subsystem, the distribution of the ratio and the log2 ratio, and the list of reversed subsystems.' }),
      el('div', { class: 'controls' }, seg('person-TF axis', 'xs', [['log', 'log scale'], ['linear', 'linear']]), minCtl()));
    const c = chartBox('chart tall');
    root.append(c);
    const maxF = Math.max(2, ...pts.map((r) => r.f_tf));
    const maxP = Math.max(2, ...pts.map((r) => r.p_tf));
    const diag = [];
    for (let v = 1; v <= Math.min(maxF, maxP); v += Math.max(1, Math.floor(maxF / 60))) diag.push({ x: v, y: v });
    diag.push({ x: Math.min(maxF, maxP), y: Math.min(maxF, maxP) });
    vl(c, { height: 420, layer: [
      { data: { values: diag }, mark: { type: 'line', strokeDash: [4, 4], color: css('--mute'), strokeWidth: 1 },
        encoding: { x: { field: 'x', type: 'quantitative' }, y: { field: 'y', type: 'quantitative' } } },
      { data: { values: pts.map((r) => ({ name: r.name, p_tf: r.p_tf, f_tf: r.f_tf, log2: r.log2_ratio, ratio: r.ratio, units: r.units, persons: r.p_holders, firms: r.f_holders })) },
        mark: { type: 'circle', opacity: 0.85, stroke: css('--surface'), strokeWidth: 0.8 },
        encoding: {
          x: { field: 'p_tf', type: 'quantitative', scale: { type: log ? 'log' : 'linear', nice: false }, title: `person-TF: persons in the truck factor${log ? ' (log scale)' : ''}` },
          y: { field: 'f_tf', type: 'quantitative', scale: { zero: true }, title: 'firm-TF: firms in the truck factor' },
          color: { field: 'log2', type: 'quantitative', scale: divergingScale(), title: 'log2 ratio', legend: { orient: 'right', gradientLength: 160 } },
          size: { field: 'units', type: 'quantitative', scale: { type: 'sqrt', range: [12, 500] }, legend: null },
          tooltip: [{ field: 'name', title: 'subsystem' }, { field: 'p_tf', title: 'person-TF' }, { field: 'f_tf', title: 'firm-TF' },
            { field: 'ratio', title: 'ratio', format: '.2f' }, { field: 'log2', title: 'log2 ratio', format: '.2f' },
            { field: 'units', title: 'units', format: ',' }, { field: 'persons', title: 'persons', format: ',' }, { field: 'firms', title: 'firms', format: ',' }] } },
    ] });
    root.append(el('p', { class: 'caption' }, `${fInt(pts.length)} subsystems are on the chart.` + (dropped ? ` ${fInt(dropped)} subsystems are not: person-TF is 0 or empty, and a log axis has no 0.` : '')));
    const lr = all.map((r) => r.log2_ratio).filter(isNum);
    const h = chartBox();
    root.append(el('h2', { text: 'Log2 ratio distribution' }), h);
    vl(h, { height: 220, layer: [
      { data: { values: lr.map((v) => ({ v })) }, mark: { type: 'bar', color: css('--ink-2'), cornerRadiusTopLeft: 2, cornerRadiusTopRight: 2 },
        encoding: { x: { field: 'v', type: 'quantitative', bin: { step: 0.25 }, title: 'log2 ratio = log2(person-TF / firm-TF)' },
          y: { aggregate: 'count', type: 'quantitative', title: 'subsystems' },
          tooltip: [{ field: 'v', bin: { step: 0.25 }, title: 'log2 ratio' }, { aggregate: 'count', title: 'subsystems' }] } },
      { data: { values: [{ x: 0 }] }, mark: { type: 'rule', color: css('--div-neg'), strokeDash: [3, 3] }, encoding: { x: { field: 'x', type: 'quantitative' } } },
    ] });
    const sum = R().rules.filter((r) => R().subsystems[subKey(r)]).map((rule) => {
      const rs = subRows(rule).filter((r) => r.units >= min);
      const l = rs.map((r) => r.log2_ratio).filter(isNum);
      return { rule, n: rs.length, f0: rs.filter((r) => r.f_tf === 0).length, rev: rs.filter((r) => r.reversed).length,
        p10: quantile(l, 0.1), med: median(l), p90: quantile(l, 0.9), rmed: median(rs.map((r) => r.ratio)) };
    });
    root.append(el('h3', { text: 'Ratio and log2 ratio for each subsystem rule' }),
      table([{ key: 'rule', label: 'subsystem rule' }, { key: 'n', label: 'subsystems', num: true, fmt: fInt },
        { key: 'f0', label: 'firm-TF = 0', num: true, fmt: fInt }, { key: 'rev', label: 'reversed', num: true, fmt: fInt },
        { key: 'p10', label: 'log2 ratio p10', num: true, fmt: (x) => fNum(x) }, { key: 'med', label: 'log2 ratio median', num: true, fmt: (x) => fNum(x) },
        { key: 'p90', label: 'log2 ratio p90', num: true, fmt: (x) => fNum(x) }, { key: 'rmed', label: 'ratio median', num: true, fmt: (x) => fNum(x) }], sum));
    const rev = all.filter((r) => r.reversed).sort((a, b) => b.units - a.units);
    root.append(el('h2', { text: `Reversed subsystems (${rev.length})` }),
      rev.length ? table([{ key: 'name', label: 'subsystem', cls: 'name', cell: (r) => el('a', { href: linkTo({ view: 'subsystems', sub: r.name }), target: '_self' }, r.name) },
        { key: 'units', label: 'units', num: true, fmt: fInt }, { key: 'p_holders', label: 'persons', num: true, fmt: fInt },
        { key: 'f_holders', label: 'firms', num: true, fmt: fInt }, { key: 'p_tf', label: 'person-TF', num: true, fmt: fInt },
        { key: 'f_tf', label: 'firm-TF', num: true, fmt: fInt }, { key: 'ratio', label: 'ratio', num: true, fmt: (x) => fNum(x) },
        { key: 'log2_ratio', label: 'log2 ratio', num: true, fmt: (x) => fNum(x) }], rev.slice(0, 300)) : el('p', { text: 'No subsystem of this selection is reversed.' }));
    const ex = exampleRow(all.length ? all : subRows());
    root.append(notes({
      shows: 'One point for each subsystem of the rule. The point compares the truck factor of the person layer with the truck factor of the firm layer. Under the chart: the distribution of the log2 ratio, a summary for each rule, and the reversed subsystems.',
      read: [
        `The x axis is person-TF (a number of persons)${log ? ' on a log scale, because person-TF goes from 1 to several hundred' : ''}. The y axis is firm-TF (a number of firms) on a linear scale. The dashed line is person-TF = firm-TF. A point above the line is reversed: firm-TF is above person-TF. The colour is the log2 ratio: red above 0, grey near 0 and blue below 0 (reversed). The size of a point is the units of the subsystem.`,
        'In the histogram, each bar counts the subsystems in a log2 ratio bin of 0.25. The dashed line is log2 ratio 0. Log2 ratio 1: person-TF is 2 times firm-TF; log2 ratio 3: 8 times. A subsystem with firm-TF 0 has no ratio; the summary table counts it in “firm-TF = 0”. p10 and p90 are the 10th and 90th percentiles.',
        ex ? `Example: ${ex.name} has person-TF ${fInt(ex.p_tf)} and firm-TF ${fInt(ex.f_tf)}, so the ratio is ${fNum(ex.ratio)} and the log2 ratio is ${fNum(ex.log2_ratio)}.` : '',
      ],
      computed: computedCommon().concat(['ratio = person-TF / firm-TF; log2 ratio = log2(ratio); reversed when firm-TF is above person-TF. The page computes them from the two truck factors of the selected expert rule.']),
      limits: [5, 6, 8, 9, 10],
    }));
  };

  // ---- heat tree ----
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
  function treeIndex() {
    const t = R().tree[comboKey()];
    if (!t) return null;
    const key = 'tree#' + S.rel + comboKey();
    if (cache.has(key)) return cache.get(key);
    const nodes = t.node.map((n, i) => { const o = {}; for (const c of Object.keys(t)) o[c] = t[c][i]; return o; });
    const by = new Map(nodes.map((n) => [n.node, n]));
    const kids = new Map();
    for (const n of nodes) if (n.parent != null) { if (!kids.has(n.parent)) kids.set(n.parent, []); kids.get(n.parent).push(n); }
    for (const v of kids.values()) v.sort((a, b) => b.units - a.units);
    const idx = { nodes, by, kids };
    cache.set(key, idx);
    return idx;
  }
  const pfColour = (cls) => {
    const c = PF_CLASSES.find((p) => p[0] === cls);
    return c ? [css(c[2]), c[3] || css('--ink')] : [css('--pf-none'), css('--ink')];
  };

  V['heat-tree'] = (root) => {
    root.append(el('h1', { text: 'Heat tree' }),
      el('p', { class: 'lede', text: 'A treemap of the folders under a root folder. The area of a tile is its units, and its colour is the Pony Factor (PF) class of the folder.' }));
    const T = treeIndex();
    if (!T) {
      root.append(placeholder('No tree table for this combination', `This file has no tree table for ${comboKey()}. The tree tables come from python -m kota.stages.tree ${R().tag}.`));
      return;
    }
    const rootNode = T.by.get(S.root) || T.by.get('/');
    const roots = T.nodes.filter((n) => n.depth <= 2 && T.kids.has(n.node)).sort((a, b) => (a.depth - b.depth) || (b.units - a.units));
    const levels = rootNode.depth >= 2 ? '1' : S.lv;
    root.append(el('div', { class: 'controls' },
      selectCtl('Root folder', 'root', roots.map((n) => [n.node, `${n.node} (${fBig(n.units)})`])),
      rootNode.depth >= 2 ? null : seg('Depth below the root', 'lv', [['1', '1 level'], ['2', '2 levels (groups)']]),
      seg('Colour', 'col', [['firm', 'firm PF class'], ['person', 'person PF class']]),
      (() => {
        const r = el('input', { type: 'range', min: 10, max: 120, step: 5, value: S.tiles, 'aria-label': 'Largest tiles shown' });
        const out = el('output', null, S.tiles);
        r.addEventListener('input', () => { out.textContent = r.value; });
        r.addEventListener('change', () => go({ tiles: r.value }, false));
        return el('label', { class: 'ctl' }, 'Largest tiles shown', el('span', { style: 'display:flex;gap:8px;align-items:center' }, r, out));
      })()));
    const crumbs = [];
    for (let n = rootNode; n; n = n.parent != null ? T.by.get(n.parent) : null) crumbs.unshift(n);
    root.append(el('nav', { class: 'crumbs', 'aria-label': 'Root folder path' }, crumbs.map((n, i) => [i ? ' › ' : '',
      i === crumbs.length - 1 ? el('strong', null, n.node) : el('button', { class: 'link', type: 'button', onclick: () => go({ root: n.node }) }, n.node)])));
    root.append(el('div', { class: 'legend' }, PF_CLASSES.map(([name, pf, v]) => el('span', null, el('span', { class: 'sw', style: `background:${css(v)}` }), `${name} (${pf})`)),
      el('span', null, el('span', { class: 'sw', style: `background:${css('--pf-none')}` }), 'no firm units')));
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
    const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': `Treemap of ${rootNode.node}` });
    const cls = S.col === 'firm' ? 'firm_pf_class' : 'person_pf_class';
    const drawLeaf = (d) => {
      const n = d.n;
      const [fill, ink] = pfColour(n[cls]);
      const clickable = T.kids.has(n.node) && n.depth <= 2;
      const r = svgEl('rect', { class: 'tile-r' + (clickable ? ' click' : ''), x: d.x, y: d.y, width: Math.max(0, d.w), height: Math.max(0, d.h), fill },
        svgEl('title', null, `${n.node}\nunits ${fInt(n.units)} (${fPct(n.units / rootNode.units)} of the root)\nperson PF ${fInt(n.person_pf)} (${n.person_pf_class || '–'}) · firm PF ${fInt(n.firm_pf)} (${n.firm_pf_class || '–'})\npersons ${fInt(n.person_holders)} · firms ${fInt(n.firm_holders)} · firm coverage ${fPct(n.firm_coverage)}\nlargest firm ${n.top_firm || '–'} (${fPct(n.top_firm_share)} of firm units)`));
      if (clickable) r.addEventListener('click', () => go({ root: n.node }));
      svg.append(r);
      if (d.w > 54 && d.h > 28) {
        const name = n.node.split('/').pop() || n.node;
        const maxCh = Math.floor((d.w - 8) / 6.6);
        svg.append(svgEl('text', { x: d.x + 4, y: d.y + 14, fill: ink, 'font-size': 11.5, 'font-weight': 600, 'pointer-events': 'none' }, name.length > maxCh ? name.slice(0, maxCh - 1) + '…' : name),
          svgEl('text', { x: d.x + 4, y: d.y + 27, fill: ink, 'font-size': 10.5, 'pointer-events': 'none' }, `PF ${fInt(n.person_pf)} → ${fInt(n.firm_pf)}`));
      }
    };
    if (levels === '2') {
      const gm = new Map();
      for (const d of shown) { if (!gm.has(d.g)) gm.set(d.g, []); gm.get(d.g).push(d); }
      const gl = squarify([...gm.entries()].map(([g, ls]) => ({ g, ls, value: ls.reduce((s, d) => s + d.n.units, 0) })).sort((a, b) => b.value - a.value), 0, 0, W, H);
      for (const g of gl) {
        const head = g.h > 40 && g.w > 50 ? 16 : 0;
        svg.append(svgEl('rect', { x: g.x, y: g.y, width: g.w, height: g.h, fill: css('--surface'), stroke: css('--ink'), 'stroke-width': 1.2 }));
        if (head) svg.append(svgEl('text', { x: g.x + 4, y: g.y + 12, 'font-size': 11, 'font-weight': 700, fill: css('--ink'), 'pointer-events': 'none' }, g.g.split('/').pop()));
        for (const d of squarify(g.ls.map((d) => Object.assign(d, { value: d.n.units })), g.x + 1, g.y + head + 1, g.w - 2, g.h - head - 2)) drawLeaf(d);
      }
    } else {
      for (const d of squarify(shown.map((d) => Object.assign(d, { value: d.n.units })), 0, 0, W, H)) drawLeaf(d);
    }
    box.append(svg);
    const shownUnits = shown.reduce((s, d) => s + d.n.units, 0);
    root.append(el('p', { class: 'caption' }, `${shown.length} of ${leaves.length} folders are shown; they hold ${fPct(shownUnits / rootNode.units)} of the units of ${rootNode.node}. Select a tile to make it the root. Hover a tile for its numbers.`));
    root.append(el('details', null, el('summary', { class: 'small', text: 'Table of the shown tiles' }),
      table([{ key: 'node', label: 'folder', cls: 'mono' }, { key: 'units', label: 'units', num: true, fmt: fInt },
        { key: 'share', label: 'share of the root', num: true, fmt: (x) => fPct(x) },
        { key: 'person_pf', label: 'person PF', num: true, fmt: fInt }, { key: 'person_pf_class', label: 'person class' },
        { key: 'firm_pf', label: 'firm PF', num: true, fmt: fInt }, { key: 'firm_pf_class', label: 'firm class' },
        { key: 'firm_coverage', label: 'firm coverage', num: true, fmt: (x) => fPct(x) }, { key: 'top_firm', label: 'largest firm' }],
      shown.map((d) => Object.assign({}, d.n, { share: d.n.units / rootNode.units })))));
    const ex = shown[0] && shown[0].n;
    root.append(notes({
      shows: 'A treemap of the folders under the root folder. Each tile is one folder. The data comes from the tree tables of KOTA, which give each folder its units and its Pony Factor on both layers.',
      read: [
        'The area of a tile is its units. The colour is the PF class of Pilone et al. (ICSME 2026, Section III): Hoarded (PF 1), Transitioning (PF 2), Team (PF 3 to 5), Community (PF more than 5). The background colour means that the folder has no firm units. The second label line is person PF → firm PF.',
        'With two levels, each framed group is a folder one level below the root, and its tiles are the folders under it. The view shows only the largest tiles (the slider), so the areas add up to the shown units only.',
        ex ? `Example: ${ex.node} has ${fInt(ex.units)} units; ${fInt(ex.person_pf)} persons and ${fInt(ex.firm_pf)} firms hold half of them.` : '',
      ],
      computed: computedCommon({ noRule: true, noExpert: true, noSource: true }).concat([
        `Source: ${R().meta.sources.tree.join(', ')}.`,
        'The PF of a folder is the fewest holders whose units reach 50% of the units of the folder, with the units summed over all files below it. The firm PF leaves out the pseudo holders. The tree goes 3 levels below the root of the source tree.']),
      limits: [1, 6, 11],
    }));
  };

  // ---- concentration curves ----
  function curvePoints(name, base) {
    const r = byName(name);
    const pc = personCurve(name), fc = firmCurve(name);
    const out = [];
    if (pc) for (let j = 0; j < pc.k.length; j++) out.push({ who: 'persons', k: pc.k[j], s: pc.s[j] / 10000, n: pc.n });
    if (fc) {
      const f = base === 'all' && r ? r.coverage : 1;
      for (let j = 0; j < fc.k.length; j++) out.push({ who: 'firms', k: fc.k[j], s: fc.s[j] / 10000 * f, n: fc.n });
    }
    return out;
  }
  V.curves = (root) => {
    root.append(el('h1', { text: 'Concentration curves' }),
      el('p', { class: 'lede', text: 'The top-k curve of each chosen subsystem, for persons and for firms, and the top end of the Lorenz curve.' }),
      subsetPicker(true),
      el('div', { class: 'controls' },
        seg('Firm curve base', 'base', [['firm', 'firm units only'], ['all', 'all units']]),
        (() => {
          const r = el('input', { type: 'range', min: 1, max: 10, step: 0.5, value: S.zoom, 'aria-label': 'Lorenz zoom' });
          const out = el('output', null, S.zoom + '%');
          r.addEventListener('input', () => { out.textContent = r.value + '%'; });
          r.addEventListener('change', () => go({ zoom: r.value }, false));
          return el('label', { class: 'ctl' }, 'Lorenz zoom: the largest holders', el('span', { style: 'display:flex;gap:8px;align-items:center' }, r, out));
        })()));
    const names = chosenSubs();
    root.append(el('h2', { text: 'Top-k curves' }));
    const g = el('div', { class: 'grid2' });
    root.append(g);
    for (const name of names) {
      const r = byName(name);
      const pts = curvePoints(name, S.base);
      const box = chartBox();
      g.append(box);
      if (!pts.length || !r) { box.append(el('p', { class: 'caption', text: `${name}: no curve (fewer than ${fInt(R().curve_floor)} units).` })); continue; }
      const nmax = Math.max(...pts.map((p) => p.n));
      const log = nmax > 50;
      const marks = [{ who: 'persons', k: r.pony, y: 0.5, label: `Pony Factor ${fInt(r.pony)}` }];
      if (S.base === 'firm') marks.push({ who: 'firms', k: r.f_ef, y: 0.5, label: `Elephant Factor ${fInt(r.f_ef)}` });
      vl(box, { height: 250, title: { text: name, subtitle: `${fInt(r.p_holders)} persons · ${fInt(r.f_holders)} firms · firm coverage ${fPct(r.coverage)}` },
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
          { data: { values: marks }, mark: { type: 'text', align: 'left', dx: 6, dy: -9 },
            encoding: { x: { field: 'k', type: 'quantitative' }, y: { field: 'y', type: 'quantitative' }, text: { field: 'label' } } },
        ] });
    }
    root.append(el('h2', { text: `Lorenz curve, the largest ${S.zoom}% of the holders` }));
    const g2 = el('div', { class: 'grid2' });
    root.append(g2);
    const z = +S.zoom / 100;
    for (const name of names) {
      const r = byName(name);
      const box = chartBox();
      g2.append(box);
      const pc = personCurve(name), fc = firmCurve(name);
      if (!pc && !fc) continue;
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
      vl(box, { height: 230, title: { text: name, subtitle: r ? `Gini: persons ${fNum(r.p_gini, 3)} · firms ${fNum(r.f_gini, 3)}` : '' },
        data: { values: pts }, mark: { type: 'line', strokeWidth: 2, clip: true, point: false },
        encoding: { x: { field: 'x', type: 'quantitative', scale: { domain: [1 - z, 1], nice: false }, axis: { format: '.0%' }, title: 'share of the holders, smallest first' },
          y: { field: 'y', type: 'quantitative', scale: { domain: [Math.max(0, Math.floor(ymin * 20) / 20), 1], nice: false }, axis: { format: '.0%' }, title: 'share of the units held up to x' },
          color: { field: 'who', type: 'nominal', scale: COLOR_LAYER(), legend: { orient: 'bottom', title: null } },
          tooltip: [{ field: 'who', title: 'layer' }, { field: 'k', title: 'largest holders left out' }, { field: 'x', format: '.2%', title: 'x' }, { field: 'y', format: '.1%', title: 'y' }] } });
    }
    root.append(maintSection(names));
    const ex = byName(names.find((n) => n !== '(all)') || names[0]);
    root.append(notes({
      shows: 'For each chosen subsystem, the share of its units that the k largest holders hold together (the top-k curve), for persons and for firms. Under it, the top end of the Lorenz curve: the part with the largest holders.',
      read: [
        'In the top-k chart, the x axis is k, the number of largest holders; it uses a log scale when the subsystem has more than 50 holders. The y axis is the share of the units that these k holders hold. Blue is persons and orange is firms. The dotted line is 50%. The marked k on the person curve is the Pony Factor; the marked k on the firm curve is the Elephant Factor. With “all units”, the firm curve uses the share of all units, so it stops at the firm coverage, and the Elephant Factor mark is not shown.',
        `In the Lorenz chart, the x axis is the share of the holders, smallest first, from 100% minus the zoom to 100%. The y axis is the share of the units that the holders up to x hold. The drop from 100% at the right edge is the share of the largest holders.`,
        ex ? `Example: in ${ex.name}, ${fInt(ex.pony)} persons hold half of the units (Pony Factor) and ${fInt(ex.f_ef)} firms hold half of the firm units (Elephant Factor).` : '',
      ],
      computed: computedCommon({ noExpert: true }).concat([
        `Each curve keeps the first ${10} ranks and then one rank for each of 200 steps of log(k) / log(n), with n the number of holders; the line joins these points. The person curve uses the share of all units; the firm curve uses the share of firm units (pseudo holders left out). Curves exist for the subsystems with at least ${fInt(R().curve_floor)} units.`,
        'The Pony Factor and the Elephant Factor marks are the values of the KOTA metrics table, not values read from the curve.',
        'The Lorenz curve is the top-k curve seen from the other end: x = 1 − k / n and y = 1 − share of the k largest holders.']),
      limits: [6, 7, 11],
    }));
  };

  // ---- concentration measures ----
  const MEAS = { hhi: ['HHI', 'p_hhi', 'f_hhi', [0, 1]], gini: ['Gini', 'p_gini', 'f_gini', [0, 1]], eff: ['effective holders', 'p_eff', 'f_eff', null],
    cr1: ['CR1', 'p_cr1', 'f_cr1', [0, 1]], cr4: ['CR4', 'p_cr4', 'f_cr4', [0, 1]], cr10: ['CR10', 'p_cr10', 'f_cr10', [0, 1]] };
  V.measures = (root) => {
    root.append(el('h1', { text: 'Concentration measures' }),
      el('p', { class: 'lede', text: 'CR1, CR4 and CR10, HHI, effective holders and Gini, for persons and for firms.' }),
      subsetPicker(false));
    const names = chosenSubs();
    const sel = names.map((n) => byName(n)).filter(Boolean);
    const crs = [];
    for (const r of sel) for (const [lab, k] of [['CR1', 'cr1'], ['CR4', 'cr4'], ['CR10', 'cr10']]) {
      crs.push({ sub: r.name, cr: lab, who: 'persons', v: r['p_' + k] }, { sub: r.name, cr: lab, who: 'firms', v: r['f_' + k] });
    }
    const c = chartBox();
    root.append(el('h2', { text: 'Concentration ratios of the chosen subsystems' }), c);
    vl(c, { data: { values: crs }, height: Math.max(60, sel.length * 44),
      mark: { type: 'bar', cornerRadiusEnd: 2 },
      encoding: { y: { field: 'sub', type: 'nominal', title: null, sort: names }, yOffset: { field: 'who', sort: ['persons', 'firms'] },
        x: { field: 'v', type: 'quantitative', scale: { domain: [0, 1] }, axis: { format: '.0%' }, title: 'share of the units' },
        column: { field: 'cr', type: 'nominal', sort: ['CR1', 'CR4', 'CR10'], title: null },
        color: { field: 'who', type: 'nominal', scale: COLOR_LAYER(), legend: { orient: 'bottom', title: null } },
        tooltip: [{ field: 'sub', title: 'subsystem' }, { field: 'who', title: 'layer' }, { field: 'cr', title: 'measure' }, { field: 'v', title: 'value', format: '.1%' }] },
      width: 180, autosize: { type: 'pad' } });
    root.append(table([{ key: 'name', label: 'subsystem', cls: 'name' },
      { key: 'p_holders', label: 'persons', num: true, fmt: fInt }, { key: 'f_holders', label: 'firms', num: true, fmt: fInt },
      { key: 'p_cr1', label: 'CR1 p', num: true, fmt: (x) => fPct(x) }, { key: 'f_cr1', label: 'CR1 f', num: true, fmt: (x) => fPct(x) },
      { key: 'p_cr4', label: 'CR4 p', num: true, fmt: (x) => fPct(x) }, { key: 'f_cr4', label: 'CR4 f', num: true, fmt: (x) => fPct(x) },
      { key: 'p_cr10', label: 'CR10 p', num: true, fmt: (x) => fPct(x) }, { key: 'f_cr10', label: 'CR10 f', num: true, fmt: (x) => fPct(x) },
      { key: 'p_hhi', label: 'HHI p', num: true, fmt: (x) => fNum(x, 4) }, { key: 'f_hhi', label: 'HHI f', num: true, fmt: (x) => fNum(x, 4) },
      { key: 'p_eff', label: 'eff. p', num: true, fmt: (x) => fNum(x, 1) }, { key: 'f_eff', label: 'eff. f', num: true, fmt: (x) => fNum(x, 1) },
      { key: 'p_gini', label: 'Gini p', num: true, fmt: (x) => fNum(x, 3) }, { key: 'f_gini', label: 'Gini f', num: true, fmt: (x) => fNum(x, 3) }], sel));
    const [lab, pk, fk, dom] = MEAS[S.meas];
    const min = +S.min;
    const pts = subRows().filter((r) => r.units >= min && isNum(r[pk]) && isNum(r[fk]));
    root.append(el('h2', { text: `${lab}: persons against firms, all subsystems of the rule` }),
      el('div', { class: 'controls' }, selectCtl('Measure', 'meas', Object.entries(MEAS).map(([k, v]) => [k, v[0]])), minCtl()));
    const c2 = chartBox('chart tall');
    root.append(c2);
    const hi = new Set(names);
    const mx = dom ? dom[1] : Math.max(1, ...pts.map((r) => Math.max(r[pk], r[fk])));
    vl(c2, { height: 400, layer: [
      { data: { values: [{ x: 0, y: 0 }, { x: mx, y: mx }] }, mark: { type: 'line', strokeDash: [4, 4], color: css('--mute'), strokeWidth: 1 },
        encoding: { x: { field: 'x', type: 'quantitative' }, y: { field: 'y', type: 'quantitative' } } },
      { data: { values: pts.map((r) => ({ name: r.name, x: r[pk], y: r[fk], chosen: hi.has(r.name) ? 'chosen' : 'other', sz: hi.has(r.name) ? 110 : 18, persons: r.p_holders, firms: r.f_holders })) },
        mark: { type: 'circle', stroke: css('--surface'), strokeWidth: 0.8 },
        encoding: { x: { field: 'x', type: 'quantitative', scale: dom ? { domain: dom } : { zero: true }, title: `person ${lab}` },
          y: { field: 'y', type: 'quantitative', scale: dom ? { domain: dom } : { zero: true }, title: `firm ${lab}` },
          color: { field: 'chosen', type: 'nominal', scale: { domain: ['chosen', 'other'], range: [css('--firms'), css('--mute')] }, legend: null },
          size: { field: 'sz', type: 'quantitative', scale: null, legend: null },
          order: { field: 'chosen', sort: 'descending' },
          tooltip: [{ field: 'name', title: 'subsystem' }, { field: 'x', title: `person ${lab}`, format: '.3f' }, { field: 'y', title: `firm ${lab}`, format: '.3f' },
            { field: 'persons', title: 'persons', format: ',' }, { field: 'firms', title: 'firms', format: ',' }] } },
      { data: { values: pts.filter((r) => hi.has(r.name)).map((r) => ({ name: r.name, x: r[pk], y: r[fk] })) }, mark: { type: 'text', align: 'left', dx: 7, dy: -6 },
        encoding: { x: { field: 'x', type: 'quantitative' }, y: { field: 'y', type: 'quantitative' }, text: { field: 'name' } } },
    ] });
    root.append(el('p', { class: 'caption' }, `${fInt(pts.length)} subsystems. The chosen subsystems are orange, with their names.`));
    root.append(maintSection(names));
    const ex = sel.find((r) => r.name !== '(all)') || sel[0];
    root.append(notes({
      shows: 'The concentration ratios CR1, CR4 and CR10 of the chosen subsystems, a table of all concentration measures of these subsystems, and a scatter plot of one measure on the person layer against the same measure on the firm layer for all subsystems of the rule.',
      read: [
        'CRk is the share of the units that the k largest holders hold. For persons, the share is of all units; for firms, it is of firm units. In the bar chart, each column is one CR, each row one subsystem; blue is persons and orange is firms.',
        'HHI is on the 0-1 scale: 1 means that one holder has all units. Effective holders = 1 / HHI. Gini 0: all holders have equal units; Gini near 1: few holders have almost all units. In the scatter plot, both axes are linear; the dashed line is person value = firm value.',
        ex ? `Example: in ${ex.name}, the largest person holds ${fPct(ex.p_cr1)} of the units and the largest firm holds ${fPct(ex.f_cr1)} of the firm units; the 10 largest firms hold ${fPct(ex.f_cr10)}.` : '',
      ],
      computed: computedCommon({ noExpert: true }).concat([
        'HHI = sum of the squared shares of the holders. Gini = 2 Σ(i·v_i) / (n Σ v) − (n + 1) / n, with the units v sorted from smallest to largest. CRk comes from the holders table: the k largest holders by units, ties broken by holder id.',
        'These measures use units only; the expert rule does not change them. HHI and CRk are plain concentration measures here, with no thresholds.']),
      limits: [6, 7, 8],
    }));
  };

  // ---- organizations ----
  function orgTables() {
    const o = R().orgs;
    if (!o || !o.tables) return null;
    return o.tables[comboKey()] || null;
  }
  V.orgs = (root) => {
    root.append(el('h1', { text: 'Organizations' }));
    const T = orgTables();
    if (!T || !T.org_summary) {
      root.append(placeholder('The organization tables are not in this file',
        [`This build has no organization tables for ${comboKey()}. The stage kota.stages.orgs writes them to runs/${R().tag}/orgs/<affiliation>/.`,
          `Rebuild the file when they exist: python -m kota.site.build --release ${R().tag} --out <file>.`]));
      root.append(notes({ shows: 'One organization at a time: its share of the kernel, its subsystems, its persons, its DOA author files and its activity.', read: 'This section has no data in this build.', computed: computedCommon({ noRule: true, noExpert: true, noSource: true }), limits: [5, 6, 8, 13] }));
      return;
    }
    const sm = T.org_summary;
    const n = sm.org_id.length;
    const orgs = [];
    for (let i = 0; i < n; i++) { const o = {}; for (const c of Object.keys(sm)) o[c] = sm[c][i]; orgs.push(o); }
    orgs.sort((a, b) => b.tokens - a.tokens);
    root.append(el('p', { class: 'lede' }, `${fInt(orgs.filter((o) => o.is_firm).length)} firms and ${fInt(orgs.filter((o) => !o.is_firm).length)} pseudo holders of ${S.aff} hold units at ${R().tag}.`));
    const dl = el('datalist', { id: 'orgnames' }, orgs.map((o) => el('option', { value: o.name || o.org_id })));
    const inp = el('input', { type: 'search', list: 'orgnames', placeholder: 'Type an organization name', style: 'width:min(28em,100%)', value: '' });
    const choose = () => {
      const v = inp.value.trim().toLowerCase();
      const hit = orgs.find((o) => (o.name || '').toLowerCase() === v || o.org_id === v);
      if (hit) go({ org: hit.org_id });
    };
    inp.addEventListener('change', choose);
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') choose(); });
    root.append(el('div', { class: 'controls' }, el('label', { class: 'ctl' }, 'Organization', inp), dl,
      S.org ? el('button', { type: 'button', onclick: () => go({ org: '' }) }, 'Back to the list') : null,
      seg('Activity measure', 'om', [['commits', 'commits'], ['persons', 'persons'], ['files', 'files']])));
    const o = orgs.find((x) => x.org_id === S.org);
    const orgCols = [
      { key: 'rank', label: 'rank', num: true, fmt: fInt },
      { key: 'name', label: 'organization', cls: 'name', cell: (x) => el('button', { class: 'link', type: 'button', onclick: () => go({ org: x.org_id }) }, x.name || x.org_id) },
      { key: 'kind', label: 'kind', fmt: (x, r) => (r.is_firm ? x || 'firm' : 'pseudo holder') },
      { key: 'tokens', label: 'units', num: true, fmt: fInt }, { key: 'share', label: 'share of the kernel', num: true, fmt: (x) => fPct(x, 2) },
      { key: 'share_firm', label: 'share of firm units', num: true, fmt: (x) => fPct(x, 2) },
      { key: 'persons', label: 'persons', num: true, fmt: fInt }, { key: 'files', label: 'files', num: true, fmt: fInt },
      { key: 'doa_files', label: 'DOA author files', num: true, fmt: fInt },
      { key: 'firm_tf_order', label: 'firm-TF order', num: true, fmt: fInt, title: 'the step of the kernel firm-TF loop that removes this firm' },
    ];
    if (!o) {
      root.append(el('h2', { text: 'Organizations by units' }), table(orgCols, orgs.slice(0, 60)),
        el('p', { class: 'caption', text: `The 60 largest of ${fInt(orgs.length)}. Type a name to open any organization.` }));
    } else {
      root.append(el('h2', { text: o.name || o.org_id }),
        el('p', { class: 'caption' }, [o.is_firm ? (o.kind || 'firm') : 'pseudo holder (not a firm)', o.sector ? `sector ${o.sector}` : null, o.country ? `country ${o.country}` : null,
          o.parent_id && o.parent_id !== o.org_id ? `parent ${o.parent_id}` : null, `id ${o.org_id}`].filter(Boolean).join(' · ')),
        el('div', { class: 'tiles' },
          tile(fInt(o.tokens), 'units'), tile(fPct(o.share, 2), 'share of the kernel units'),
          tile(o.is_firm ? fPct(o.share_firm, 2) : '–', 'share of the firm units'),
          tile(fInt(o.rank), 'rank, all holders'), tile(o.is_firm ? fInt(o.rank_firm) : '–', 'rank, firms'),
          tile(fInt(o.persons), 'persons'), tile(fInt(o.files), 'files'),
          'subsystems_maintainers_list' in o ? tile(fInt(o.subsystems_maintainers_list), 'MAINTAINERS lists') : null,
          'subsystems_maintainers_section' in o ? tile(fInt(o.subsystems_maintainers_section), 'MAINTAINERS sections') : null,
          tile(fInt(o.doa_files), 'DOA author files'),
          tile(o.in_firm_tf ? `yes, step ${fInt(o.firm_tf_order)}` : 'no', 'in the kernel firm-TF')));
      const act = T.org_activity;
      const tagDate = R().orgs.stats && R().orgs.stats.tag_time ? R().orgs.stats.tag_time.slice(0, 10) : '9999';
      const pts = [];
      if (act) for (let i = 0; i < act.org_id.length; i++) {
        if (act.org_id[i] !== o.org_id) continue;
        const m = act.month[i];
        if (m < '2005-04-01' || m > tagDate) continue;
        pts.push({ month: m, v: act[S.om][i] });
      }
      const c = chartBox();
      root.append(el('h3', { text: `Monthly activity: ${S.om} per month` }), c);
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
          if (rec.org_id[i] !== o.org_id || rec.dimension[i] === '(all)') continue;
          (dims[rec.dimension[i]] = dims[rec.dimension[i]] || []).push({ area: rec.area[i], commits: rec.commits[i], files: rec.files[i] });
        }
        const allRow = (() => { for (let i = 0; i < rec.org_id.length; i++) if (rec.org_id[i] === o.org_id && rec.dimension[i] === '(all)') return rec; return null; })();
        root.append(el('h3', { text: 'Most committed areas in the last 12 months before the tag' }));
        const g = el('div', { class: 'grid2' });
        root.append(g);
        for (const [dim, list] of Object.entries(dims)) {
          list.sort((a, b) => b.commits - a.commits);
          g.append(el('div', null, el('p', { class: 'small muted', text: ruleLabel(dim) }),
            table([{ key: 'area', label: 'area', cls: 'name' }, { key: 'commits', label: 'commits', num: true, fmt: fInt }, { key: 'files', label: 'files', num: true, fmt: fInt }], list)));
        }
        if (!Object.keys(dims).length) root.append(el('p', { class: 'caption', text: allRow ? 'No area data.' : 'No commits in the last 12 months.' }));
      }
      const os = T.org_subsystems;
      if (os) {
        const list = [];
        for (let i = 0; i < os.org_id.length; i++) {
          if (os.org_id[i] !== o.org_id || os.subsystem_rule[i] !== S.rule) continue;
          list.push({ subsystem: os.subsystem[i], tokens: os.tokens[i], share: os.share[i], share_firm: os.share_firm[i], rank: o.is_firm ? os.rank_firm[i] : os.rank[i], persons: os.persons[i] });
        }
        list.sort((a, b) => b.tokens - a.tokens);
        root.append(el('h3', { text: `Subsystems with the most units of this organization (${ruleLabel(S.rule)})` }),
          el('div', { class: 'controls' }, selectCtl('Subsystem rule', 'rule', uniq(os.subsystem_rule).map((r) => [r, ruleLabel(r)]))),
          list.length ? table([{ key: 'subsystem', label: 'subsystem', cls: 'name', cell: (x) => el('a', { href: linkTo({ view: 'subsystems', sub: x.subsystem }), target: '_self' }, x.subsystem) },
            { key: 'tokens', label: 'units', num: true, fmt: fInt }, { key: 'share', label: 'share of the subsystem', num: true, fmt: (x) => fPct(x, 2) },
            { key: 'share_firm', label: 'share of its firm units', num: true, fmt: (x) => fPct(x, 2) },
            { key: 'rank', label: o.is_firm ? 'rank among firms' : 'rank', num: true, fmt: fInt }, { key: 'persons', label: 'persons', num: true, fmt: fInt }], list)
            : el('p', { class: 'caption', text: 'No subsystem of this rule.' }),
          el('p', { class: 'caption', text: `At most ${40} subsystems for each rule are in this file.` }));
      }
    }
    const ex = o || orgs.find((x) => x.is_firm);
    const st = R().orgs.stats;
    root.append(notes({
      shows: 'The organizations of the affiliation adapter, with their units, persons, DOA author files and activity. Select one to see its subsystems, its monthly activity and its most committed areas of the last 12 months.',
      read: [
        'Type a name and press Enter, or select a name in the list. “Share of the kernel” is of all units; “share of firm units” leaves out the pseudo holders. Pseudo holders (independent, free-provider, pre-git-import, unknown) are in the list but are not firms. “Firm-TF order” is the step of the kernel firm-TF loop that removes the firm; it is empty for a firm outside the kernel firm-TF.',
        'The activity chart counts per month the commits, the persons or the files of the organization in the git history up to the tag. Months before April 2005 (the start of the git history) and placeholder dates such as 1970-01 are not shown (limit 4).',
        ex ? `Example: ${ex.name || ex.org_id} holds ${fInt(ex.tokens)} units (${fPct(ex.share, 2)} of the kernel) from ${fInt(ex.persons)} persons.` : '',
      ],
      computed: computedCommon({ noRule: true, noExpert: true, noSource: true }).concat([
        `Source: ${(R().meta.sources.orgs || []).join(', ')} (stage kota.stages.orgs).`,
        'DOA author files: the files where the organization is an author under the Degree of Authorship of Avelino et al. (ICPC 2016), applied to firms (a KOTA extension).',
        st && st.recent_start ? `The last 12 months start at ${new Date(st.recent_start * 1000).toISOString().slice(0, 10)} and end at the tag (${(st.tag_time || '').slice(0, 10)}).` : '']).filter(Boolean),
      limits: [4, 5, 6, 8, 13, 14],
    }));
  };

  // ---- expert rule ----
  V.expert = (root) => {
    root.append(el('h1', { text: 'Expert rule' }),
      el('p', { class: 'lede', text: 'The truck factor under each expert rule: the share rule at several values of τ, and the Degree of Authorship (DOA) rule.' }));
    const K = R().expert_kernel.filter((r) => r.attribution === S.attr && r.identity === S.ident);
    if (!K.length) {
      root.append(placeholder('No expert-rule sweep for this attribution', `The sweep tables of this file (${R().meta.sources.sweep || 'none'}) have no rows for ${S.attr} and ${S.ident}. Select an attribution with a sweep, or rebuild the file after a sweep of this attribution.`));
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
    root.append(el('h2', { text: 'Kernel-wide truck factor against τ' }), g);
    const share = kt.filter((o) => o.rule === 'share');
    const doa = kt.filter((o) => o.rule !== 'share');
    const affs = uniq(kt.map((o) => o.affiliation));
    const affColour = { domain: [S.aff, ...affs.filter((a) => a !== S.aff)], range: [css('--firms'), css('--mute'), css('--ink-2')] };
    const c1 = chartBox(), c2 = chartBox();
    g.append(el('div', null, c1), el('div', null, c2));
    const pShare = share.filter((o) => o.affiliation === S.aff);
    const pDoa = doa.find((o) => o.affiliation === S.aff);
    vl(c1, { height: 240, title: { text: 'person-TF', subtitle: pDoa ? `dashed: DOA rule, person-TF ${pDoa.p_tf}` : '' }, layer: [
      { data: { values: pShare }, mark: { type: 'line', point: { filled: true, size: 50 }, color: css('--persons') },
        encoding: { x: { field: 'tau', type: 'quantitative', title: 'τ, the share threshold of the expert rule', scale: { domain: [0, 0.5] } },
          y: { field: 'p_tf', type: 'quantitative', title: 'person-TF', scale: { zero: true } },
          tooltip: [{ field: 'tau', title: 'τ' }, { field: 'p_tf', title: 'person-TF' }] } },
      pDoa ? { data: { values: [{ y: pDoa.p_tf }] }, mark: { type: 'rule', strokeDash: [5, 4], color: css('--persons') }, encoding: { y: { field: 'y', type: 'quantitative' } } } : null,
    ].filter(Boolean) });
    vl(c2, { height: 240, title: { text: 'firm-TF', subtitle: doa.length ? 'dashed: DOA rule, one line for each affiliation' : '' }, layer: [
      { data: { values: share }, mark: { type: 'line', point: { filled: true, size: 50 } },
        encoding: { x: { field: 'tau', type: 'quantitative', title: 'τ, the share threshold of the expert rule', scale: { domain: [0, 0.5] } },
          y: { field: 'f_tf', type: 'quantitative', title: 'firm-TF', scale: { zero: true } },
          color: { field: 'affiliation', type: 'nominal', scale: affColour, legend: { orient: 'bottom', title: null } },
          tooltip: [{ field: 'affiliation' }, { field: 'tau', title: 'τ' }, { field: 'f_tf', title: 'firm-TF' }] } },
      { data: { values: doa }, mark: { type: 'rule', strokeDash: [5, 4] },
        encoding: { y: { field: 'f_tf', type: 'quantitative' }, color: { field: 'affiliation', type: 'nominal', scale: affColour },
          tooltip: [{ field: 'affiliation' }, { field: 'f_tf', title: 'firm-TF (DOA)' }] } },
    ] });
    root.append(el('h3', { text: 'The τ sweep and the DOA rule, kernel-wide' }),
      table([{ key: 'affiliation', label: 'affiliation' }, { key: 'expert', label: 'expert rule', fmt: (x) => expLabel(x) },
        { key: 'p_tf', label: 'person-TF', num: true, fmt: fInt }, { key: 'f_tf', label: 'firm-TF', num: true, fmt: fInt },
        { key: 'ratio', label: 'ratio', num: true, fmt: (x) => fNum(x) }, { key: 'log2', label: 'log2 ratio', num: true, fmt: (x) => fNum(x) }],
      kt.sort((a, b) => a.affiliation.localeCompare(b.affiliation) || (a.rule !== 'share') - (b.rule !== 'share') || (a.tau || 0) - (b.tau || 0))));
    const sw = sweepFor();
    if (sw) {
      const xe = S.exp.startsWith('share') ? S.exp : defaultExp();
      const xi = sw.experts.indexOf(xe), yi = sw.experts.indexOf('doa-avelino-2016');
      root.append(el('h2', { text: `Per subsystem: ${expLabel(xe)} against the DOA rule` }),
        el('div', { class: 'controls' }, seg('Layer', 'layer', [['person', 'persons'], ['firm', 'firms']]), minCtl()));
      if (xi >= 0 && yi >= 0) {
        const names = R().subsystems[subKey()].name, units = R().subsystems[subKey()].units;
        const M = S.layer === 'person' ? sw.p_tf : sw.f_tf;
        const log = S.layer === 'person';
        const pts = [];
        let dropped = 0;
        for (let i = 0; i < names.length; i++) {
          if (names[i] === '(all)' || units[i] < +S.min) continue;
          const x = M[xi][i], y = M[yi][i];
          if (!isNum(x) || !isNum(y)) continue;
          if (log && (x <= 0 || y <= 0)) { dropped++; continue; }
          pts.push({ name: names[i], x, y, units: units[i] });
        }
        const mx = Math.max(2, ...pts.map((p) => Math.max(p.x, p.y)));
        const c3 = chartBox('chart tall');
        root.append(c3);
        const lab = S.layer === 'person' ? 'person-TF' : 'firm-TF';
        vl(c3, { height: 380, layer: [
          { data: { values: [{ v: 1 }, { v: mx }] }, mark: { type: 'line', strokeDash: [4, 4], color: css('--mute'), strokeWidth: 1 },
            encoding: { x: { field: 'v', type: 'quantitative' }, y: { field: 'v', type: 'quantitative' } } },
          { data: { values: pts }, mark: { type: 'circle', opacity: 0.8, color: S.layer === 'person' ? css('--persons') : css('--firms') },
            encoding: { x: { field: 'x', type: 'quantitative', scale: log ? { type: 'log' } : { zero: true }, title: `${lab}, ${expLabel(xe)}${log ? ' (log scale)' : ''}` },
              y: { field: 'y', type: 'quantitative', scale: log ? { type: 'log' } : { zero: true }, title: `${lab}, DOA rule${log ? ' (log scale)' : ''}` },
              size: { field: 'units', type: 'quantitative', scale: { type: 'sqrt', range: [12, 400] }, legend: null },
              tooltip: [{ field: 'name', title: 'subsystem' }, { field: 'x', title: expLabel(xe) }, { field: 'y', title: 'DOA rule' }, { field: 'units', format: ',', title: 'units' }] } },
        ] });
        root.append(el('p', { class: 'caption' }, `${fInt(pts.length)} subsystems.` + (dropped ? ` ${fInt(dropped)} with a truck factor of 0 are not on the log axes.` : '')));
      }
    }
    root.append(notes({
      shows: 'How the truck factor changes with the expert rule. The share rule makes a holder an expert of a file when it holds at least τ of the units of the file. The DOA rule uses the Degree of Authorship from the history of the file.',
      read: [
        'In the line charts, the x axis is τ and the y axis is the kernel-wide truck factor; both axes are linear. The dashed line is the truck factor under the DOA rule, which has no τ. On the firm chart, each colour is one affiliation adapter; the affiliation of the settings is orange.',
        'The scatter plot has one point for each subsystem: the truck factor under the share rule of the settings (x) against the truck factor under the DOA rule (y). The dashed line is x = y. Persons use log axes because their truck factors go from 1 to several hundred; firms use linear axes.',
        'The expert rule of the settings changes the truck factors of all other sections of this file.',
      ],
      computed: computedCommon({ noExpert: true }).concat([
        `Sweep source: ${R().meta.sources.sweep}.`,
        'DOA = 3.293 + 1.098·FA + 0.164·DL − 0.321·ln(1 + AC). FA is 1 when the holder created the file, DL counts the changes of the holder and AC counts all other changes. A holder is an author (an expert) when its DOA divided by the largest DOA of the file is above 0.75 and its DOA is at least 3.293.',
        'Share rule: when no holder reaches τ in a file, the largest holder is its expert.']),
      limits: [10, 13, 14, 9],
    }));
  };

  // ---- method ----
  V.method = (root) => {
    const m = meta();
    const used = uniq(R().combos.flatMap((c) => [c.attribution, c.identity, c.affiliation]).concat(R().rules).concat(['share', 'doa-avelino-2016']));
    root.append(el('h1', { text: 'Method' }),
      el('p', { class: 'lede', text: 'How KOTA computes each measure, the adapters of this file and the run metadata.' }),
      el('h2', { text: 'Units, holders and layers' }),
      para(['KOTA takes the source files that are alive at the release tag. An attribution adapter cuts each file into units (tokens or lines) and gives each unit to one commit. An identity adapter maps the author of each commit to a person. An affiliation adapter maps the e-mail address of the author to an organization.',
        'The person layer has persons as holders. The firm layer has organizations as holders. Four pseudo ids of the firm layer are not firms: independent, free-provider, pre-git-import and unknown. The firm measures leave them out. Firm coverage = units of firms / all units of the subsystem.',
        'A subsystem rule maps each file to zero, one or more subsystems. A file in two subsystems counts in both. Each rule also has the row (all), the whole kernel.']),
      el('h2', { text: 'Persons and names' }),
      para(['Authorship holders are the persons who hold tokens or lines. They appear only as counts and as anonymous ranks (P1, P2, ...). Their pseudonym ids are not in this file: the build stops when one of them is in the data.',
        'Maintainer and reviewer names and e-mails come from the public MAINTAINERS file of the source code at the release tag (M: and R: lines). The subsystem panels show them with the MAINTAINERS entry. The organization of a maintainer comes from the e-mail domain, with the organization database (orgdb-4.9 and orgdb-4.9-parent).']),
      el('h2', { text: 'Truck factor' }),
      para(['First, an expert rule gives each file its experts. Then a greedy loop removes holders. Each step removes the holder that is the only expert of the most files; when no holder is the only expert of a file, the step removes the holder that is an expert of the most files that still have an expert. The loop stops when more than 50% of the files have no expert (orphan files). The truck factor (TF) is the number of holders removed.',
        'Ties: the holder with more units goes first, then the holder with the larger id. Person-TF is the TF of the person layer, firm-TF the TF of the firm layer.']),
      el('h2', { text: 'Pony Factor and Elephant Factor' }),
      para('The Elephant Factor is the fewest holders, largest first, whose units together reach at least 50% of the kept units. On the person layer it is the Pony Factor. On the firm layer the kept units are the firm units. Major owners are the same holders counted with strictly more than 50%; minor owners are all other holders.'),
      el('h2', { text: 'Ratio, log2 ratio and reversed' }),
      para('Ratio = person-TF / firm-TF. Log2 ratio = log2(person-TF / firm-TF). Both are empty when firm-TF is 0. A subsystem is reversed when firm-TF is above person-TF (ratio below 1, log2 ratio below 0).'),
      el('h2', { text: 'Concentration measures' }),
      para(['HHI = the sum of the squared shares of all kept holders, on the 0-1 scale. Effective holders = 1 / HHI. Gini = 2 Σ(i·v_i) / (n Σ v) − (n + 1) / n, with the n kept unit counts v sorted from smallest to largest and i from 1 to n. The Lorenz curve has the points (i / n, cumulative units / total). CR1, CR4 and CR10 are the shares of the 1, 4 and 10 largest holders.',
        'These are plain concentration measures. This file applies no thresholds to them.']),
      el('h2', { text: 'Expert rules' }),
      para(['Share rule: a holder is an expert of a file when it holds at least τ of the units of the file. When no holder reaches τ, the largest holder is the expert. The default is τ = ' + m.default_expert.tau + '.',
        'DOA rule (doa-avelino-2016): DOA = 3.293 + 1.098·FA + 0.164·DL − 0.321·ln(1 + AC), from git log --no-merges --find-renames up to the tag. A holder is an author when DOA / (largest DOA of the file) is above 0.75 and DOA is at least 3.293. On the firm layer this is a KOTA extension.']),
      el('h2', { text: 'Adapters in this file' }),
      el('ul', null, used.map((a) => el('li', null, el('code', null, a), ': ', ADAPT(a)))),
      el('h2', { text: 'Run metadata' }),
      table([{ key: 'k', label: 'item' }, { key: 'v', label: 'value', cls: 'mono' }], [
        { k: 'release', v: R().tag }, { k: 'commit', v: m.commit || '–' },
        { k: 'data source', v: m.sources.label },
        { k: 'tie rule of the truck factor', v: (m.tie_break || []).join(', ') + ' (more units first, then holder id)' },
        { k: 'default expert rule', v: `${m.default_expert.rule}, τ = ${m.default_expert.tau}` },
        { k: 'expert rules of the sweep', v: (sweepFor() ? sweepFor().experts : []).join(', ') || '–' },
        { k: 'KOTA version of the run', v: m.kota_version || 'not recorded in these tables' },
        { k: 'KOTA commit of the run', v: m.kota_commit || 'not recorded in these tables' },
        { k: 'published', v: m.published || 'not published yet (no run.parquet)' },
        { k: 'curve size floor (units)', v: fInt(R().curve_floor) },
        { k: 'file built', v: `${B.built}, KOTA ${B.builder.kota_version}, commit ${B.builder.kota_commit || '–'}` },
      ]),
      el('h3', { text: 'Source tables' }),
      el('ul', { class: 'small mono' }, [...m.sources.metrics, ...m.sources.holders, ...m.sources.files, m.sources.sweep, ...m.sources.tree, ...(m.sources.orgs || []), m.sources.sections].filter(Boolean).map((p) => el('li', null, p))));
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
  };

  const GLOSSARY = [
    ['Unit', 'The smallest piece of code that KOTA counts. With cregit-tokens a unit is a token of the source code; with git blame it is a line. Each unit belongs to the commit that added it.'],
    ['Holder', 'A person or an organization that holds units. A person holds the units of the commits that the person wrote. An organization holds the units of its persons.'],
    ['Layer', 'The person layer has persons as holders. The firm layer has organizations as holders.'],
    ['Pseudo holder', 'A holder of the firm layer that is not a firm: independent (a developer with no firm), free-provider (an address of a free mail provider), pre-git-import (the first git commit of 2005) and unknown. The firm measures leave them out.'],
    ['Coverage', 'On the firm layer: the units that firms hold divided by all units of the subsystem. On the person layer, coverage is always 1.'],
    ['Subsystem', 'A set of files given by a subsystem rule. A file can be in more than one subsystem.'],
    ['Community', 'A mailing list (L:) of the MAINTAINERS file, with the files of the sections that name it (rule maintainers-list).'],
    ['Section', 'A section of the MAINTAINERS file, with its F: and N: patterns (rule maintainers-section).'],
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
    ['Effective holders', '1 / HHI: the number of equal holders that give the same HHI.'],
    ['Gini', 'The Gini coefficient of the units of the holders, from 0 to 1. Gini 0: all holders have equal units. Gini near 1: few holders have almost all units.'],
    ['Lorenz curve', 'The holders in order of units, smallest first. The x axis is the share of holders, and the y axis is the share of units that they hold. The line y = x means equal units.'],
    ['Top-k curve', 'The share of the units that the k largest holders hold together, for k from 1 to the number of holders.'],
    ['CR1, CR4, CR10', 'Concentration ratios: the share of the 1, 4 or 10 largest holders.'],
    ['Attribution adapter', 'The adapter that cuts files into units and gives each unit to a commit (cregit-tokens, git-blame-lines-c100, git-blame-lines-plain).'],
    ['Identity adapter', 'The adapter that maps commit authors to persons (for example cregit-unify).'],
    ['Affiliation adapter', 'The adapter that maps e-mail addresses to organizations (for example orgdb-4.9).'],
    ['Release', 'A kernel tag (for example v7.3). Each release measures the code that is alive at the tag.'],
  ];
  V.glossary = (root) => {
    root.append(el('h1', { text: 'Glossary' }),
      el('dl', { class: 'gloss' }, GLOSSARY.map(([t, d]) => [el('dt', { id: 'g-' + t.toLowerCase().replace(/[^a-z0-9]+/g, '-') }, t), el('dd', null, d)])));
  };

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
  function renderSettings() {
    const box = document.getElementById('settings');
    box.replaceChildren();
    const v = VIEWS.find((x) => x.id === S.view);
    if (!v.settings) return;
    const combos = R().combos;
    box.append(...[
      B.releases.length > 1 ? selectCtl('Release', 'rel', B.releases.map((r) => [r.tag, r.tag])) : null,
      selectCtl('Attribution', 'attr', uniq(combos.map((c) => c.attribution)).map((a) => [a, attrLabel(a)])),
      selectCtl('Identity', 'ident', uniq(combos.filter((c) => c.attribution === S.attr).map((c) => c.identity)).map((a) => [a, a])),
      selectCtl('Affiliation', 'aff', uniq(combos.filter((c) => c.attribution === S.attr && c.identity === S.ident).map((c) => c.affiliation)).map((a) => [a, a])),
      selectCtl('Subsystem rule', 'rule', R().rules.filter((r) => R().subsystems[subKey(r)]).map((r) => [r, ruleLabel(r)]), { disabled: v.noRule, title: v.noRule ? 'This section does not use the subsystem rule.' : null }),
      selectCtl('Expert rule', 'exp', expOptions().map((e) => [e, expLabel(e)]), { disabled: v.noRule || S.view === 'curves' || S.view === 'measures', title: 'The expert rule changes the truck factors only.' })].filter(Boolean));
  }
  function render() {
    clearCharts();
    renderNav();
    renderSettings();
    const m = meta();
    document.getElementById('release-line').textContent = `Release ${R().tag} · commit ${m.commit ? m.commit.slice(0, 12) : '–'} · built ${B.built.slice(0, 10)}`;
    const root = document.getElementById('view');
    root.replaceChildren();
    const v = VIEWS.find((x) => x.id === S.view);
    document.title = `${v.title} · KOTA explorer ${R().tag}`;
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
    const b64 = document.getElementById('kota-bundle').textContent.trim();
    const bin = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    const stream = new Blob([bin]).stream().pipeThrough(new DecompressionStream('gzip'));
    const text = await new Response(stream).text();
    const data = JSON.parse(text);
    if (data.schema !== SCHEMA) throw new Error(`bundle schema ${data.schema}, app schema ${SCHEMA}`);
    return data;
  }

  load().then((data) => {
    B = data;
    window.KOTA = { bundle: B, state: S };
    readHash();
    history.replaceState(null, '', '#' + makeHash());
    render();
    addEventListener('hashchange', () => { readHash(); render(); });
    addEventListener('resize', debounce(() => { if (S.view === 'heat-tree') render(); }, 250));
    const mq = matchMedia('(prefers-color-scheme: dark)');
    if (mq.addEventListener) mq.addEventListener('change', () => render());
    document.documentElement.dataset.ready = '1';
  }).catch((e) => {
    console.error(e);
    document.getElementById('view').replaceChildren(el('p', { class: 'error', text: 'The data did not load: ' + e.message }));
    document.documentElement.dataset.ready = 'error';
  });
})();
