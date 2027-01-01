  // ---------- all-time history: the lazy block, the History page and the subsystem section ----------
  // The all-time tables of a release are in script.kota-alltime (build.py, kota/site/alltime.py); the
  // main bundle has a stub { lazy: true, affs, rules }. loadAlltime decodes the blocks.
  const ATB = new Map();
  const AT_VIEWS = ['history', 'subsystem'];
  const atPending = () => B.releases.some((r) => r.alltime && r.alltime.lazy);
  function loadAlltime() {
    return Promise.all(B.releases.filter((r) => r.alltime && r.alltime.lazy).map((r) => {
      if (!ATB.has(r.tag)) {
        const node = [...document.querySelectorAll('script.kota-alltime')].find((s) => s.dataset.tag === r.tag);
        ATB.set(r.tag, (node ? decodeB64(node.textContent) : Promise.resolve(null))
          .then((d) => { r.alltime = d && d.alltime ? d.alltime : null; })
          .catch((e) => { r.alltime = null; throw e; }));
      }
      return ATB.get(r.tag);
    }));
  }
  const AT_LIMITS = [1, 4, 15, 16];
  const atAdd = (root, ...kids) => root.append(...kids.flat().filter((k) => k != null && k !== false));
  const atFirm = (rel, f) => (f === -1 ? 'other firms' : f == null ? '–' : firmName(rel, f));

  // The all-time data of the selection: the affiliation of the settings, or the first one.
  function atOf(rel = R()) {
    const at = rel.alltime;
    if (!at || at.lazy || !at.affs) return null;
    const affs = Object.keys(at.affs);
    const aff = affs.includes(S.aff) ? S.aff : affs[0];
    const a = at.affs[aff];
    const rule = a.rules[S.rule] ? S.rule : null;
    return { at, aff, a, rule, t: rule ? a.rules[rule] : null, affNote: aff !== S.aff };
  }
  const atRow = (tab, i) => {
    if (!tab) return null;
    const j = tab.i.indexOf(i);
    if (j < 0) return null;
    const o = {};
    for (const c of Object.keys(tab)) o[c] = tab[c][j];
    return o;
  };
  const atNone = () => placeholder('No full token history for this release', [
    `The History views need the full token history (kota.stages.history_measures). In this file only ${B.releases.filter((r) => r.alltime).map((r) => r.tag).join(', ') || 'no release'} has it. ${R().tag} shows no all-time values.`,
    'Select a release with the full history in the settings to see these views.']);

  // ---- tables ----
  const AT_MEASURES = [
    ['truck factor', 'p_tf', 'f_tf', fInt],
    ['Pony Factor (persons) / Elephant Factor (firms)', 'p_pony', 'f_ef', fInt],
    ['HHI', 'p_hhi', 'f_hhi', (x) => fNum(x, 3)],
    ['effective holders', 'p_eff', 'f_eff', (x) => fNum(x, 1)],
    ['Gini', 'p_gini', 'f_gini', (x) => fNum(x, 3)],
    ['holders', 'p_holders', 'f_holders', fInt],
  ];
  // The position of column c of the all-time row s among all subsystems of the rule table t, from
  // the exact ranks rk_<c> of alltime.py (the kernel row and the deleted paths have none).
  const ATPOS = new WeakMap();
  function atPos(t, s, c) {
    const rk = s && s['rk_' + c];
    if (!t || !isNum(rk)) return null;
    let st = ATPOS.get(t);
    if (!st) { st = {}; ATPOS.set(t, st); }
    if (!st[c]) {
      const eq = new Map();
      let n = 0;
      for (const v of t.subs['rk_' + c] || []) if (isNum(v)) { n++; eq.set(v, (eq.get(v) || 0) + 1); }
      st[c] = { n, eq };
    }
    const { n, eq } = st[c], equal = eq.get(rk), lower = n - (rk - 1) - equal;
    return { rank: rk, n, lower, equal, pct: (2 * lower + equal) / (2 * n) };
  }
  function atMeasureTable(s, t) {
    const rows = AT_MEASURES.map(([label, p, f, fmt]) => ({ label, pa: 'a_' + p, ps: 's_' + p, fa: 'a_' + f, fs: 's_' + f, fmt }));
    rows.push({ label: 'ratio (person-TF / firm-TF)', fa: 'a_f_ratio', fs: 's_f_ratio', fmt: (x) => fNum(x, 3) });
    rows.push({ label: 'log2 ratio', fa: 'a_f_log2', fs: 's_f_log2', fmt: (x) => fSigned(x, 2) });
    const rev = (w) => (isNum(s[w + '_p_tf']) && isNum(s[w + '_f_tf']) ? (s[w + '_p_tf'] < s[w + '_f_tf'] ? 'yes' : 'no') : '–');
    rows.push({ label: 'reversed (person-TF < firm-TF)', fa: '_rev_a', fs: '_rev_s', fmt: (x) => x, rev: true });
    const c = (k) => ({ key: k, num: true, cell: (r) => (r[k] === undefined ? '' : r.rev ? rev(r[k].slice(-1)) : withPos(r.fmt(s[r[k]]), atPos(t, s, r[k]))) });
    return table([{ key: 'label', label: 'measure' },
      Object.assign(c('pa'), { label: 'persons, all-time' }), Object.assign(c('ps'), { label: 'persons, surviving' }),
      Object.assign(c('fa'), { label: 'firms, all-time' }), Object.assign(c('fs'), { label: 'firms, surviving' })], rows);
  }
  const atEqual = (s, label) => el('p', { class: 'equal-holders' }, `Equal-holders unit, ${label}: all-time, the person layer ${equalHolders(s.a_p_eff, 'persons')} and the firm layer ${equalHolders(s.a_f_eff, 'firms')}; ` +
    `surviving, the person layer ${equalHolders(s.s_p_eff, 'persons')} and the firm layer ${equalHolders(s.s_f_eff, 'firms')}.`);
  const AT_MEANINGS = ['alltime', 'tokens', 'self_deletion', 'fate', 'survival', 'holders', 'tf', 'ef', 'hhi', 'eff', 'gini', 'ratio', 'log2_ratio', 'reversed'];
  // Exact positions of the shares of the tiles among all subsystems of the rule table t (i >= 0):
  // deleted / added, same firm / firm code, same person / removed.
  const ATSHARE = new WeakMap();
  function atSharePos(t, i) {
    if (!t || !(i >= 0)) return {};
    if (!ATSHARE.has(t)) {
      const pos = (tab, fn) => {
        const js = tab.i.map((x, j) => j).filter((j) => tab.i[j] >= 0);
        const ps = exactPositions(js.map((j) => fn(tab, j)));
        return new Map(js.map((j, k) => [tab.i[j], ps[k]]));
      };
      ATSHARE.set(t, { ds: pos(t.subs, (a, j) => frac(a.deleted[j], a.added[j])),
        sf: pos(t.selfdel, (a, j) => frac(a.same_firm[j], a.firm_code[j])), sp: pos(t.selfdel, (a, j) => frac(a.same_person[j], a.removed[j])) });
    }
    const m = ATSHARE.get(t);
    return { ds: m.ds.get(i), sf: m.sf.get(i), sp: m.sp.get(i) };
  }
  function atTiles(s, sd, t) {
    const p = atSharePos(t, s.i);
    return el('div', { class: 'tiles' },
      tile(fBig(s.added), 'tokens ever added'), tile(fBig(s.alive), 'tokens alive at the tag'),
      tile(fBig(s.deleted), 'tokens deleted'), tile(fPct(s.added ? s.deleted / s.added : null), withPos('deleted share', p.ds)),
      sd ? tile(fPct(sd.same_firm_share), withPos('firm code removed by the same firm', p.sf)) : null,
      sd ? tile(fPct(sd.removed ? sd.same_person / sd.removed : null), withPos('removed tokens removed by their author', p.sp)) : null);
  }
  function atMatrix(rel, t, i) {
    const j = t.mats.i.indexOf(i);
    if (j < 0) return el('p', { class: 'caption', text: 'No token of this code was removed by a known remover.' });
    const cats = t.mats.f[j], m = t.mats.m[j], n = cats.length;
    const col = cats.map((_, b) => { let s = 0; for (let a = 0; a < n; a++) s += m[a * n + b]; return s; });
    const head = el('tr', null, el('th', { scope: 'col', class: 'at-corner' }, 'remover ↓ / original →'),
      cats.map((f) => el('th', { scope: 'col', class: 'n' }, atFirm(rel, f))));
    const body = cats.map((f, a) => el('tr', null, el('th', { scope: 'row' }, atFirm(rel, f)), cats.map((g, b) => {
      const v = m[a * n + b], sh = col[b] ? v / col[b] : 0;
      return el('td', { class: 'n at-cell' + (a === b ? ' at-self' : ''), style: `--at:${Math.min(1, sh * 1.6).toFixed(3)}`,
        title: `${atFirm(rel, f)} removed ${fInt(v)} tokens of ${atFirm(rel, g)} (${fPct(sh)} of the removed tokens of ${atFirm(rel, g)})` }, v ? fBig(v) : '·');
    })));
    return el('div', { class: 'tablewrap' }, el('table', { class: 'at-matrix' }, el('thead', null, head), el('tbody', null, body)));
  }
  function atPairs(rel, t, i, n) {
    const rows = [];
    for (let j = 0; j < t.pairs.i.length; j++) if (t.pairs.i[j] === i) rows.push({ r: t.pairs.r[j], o: t.pairs.o[j], n: t.pairs.n[j], s: t.pairs.s[j] });
    if (!rows.length) return el('p', { class: 'caption', text: 'No firm removed tokens of another firm here.' });
    return table([{ key: 'k', label: 'rank', num: true }, { key: 'r', label: 'remover firm', fmt: (f) => atFirm(rel, f) },
      { key: 'o', label: 'original firm', fmt: (f) => atFirm(rel, f) }, { key: 'n', label: 'tokens removed', num: true, fmt: fInt },
      { key: 's', label: "share of the original firm's removed tokens", num: true, fmt: (x) => fPct(x) }],
    rows.slice(0, n).map((x, k) => Object.assign(x, { k: k + 1 })));
  }
  const FATE_PARTS = [['alive', 'alive', '--persons'], ['same', 'removed by the same firm', '--firms'],
    ['other', 'removed by another firm', '--div-pos'], ['unaff', 'removed by a non-firm', '--pf-transitioning'], ['none', 'no remover', '--mute']];
  function fateBar(r) {
    return el('div', { class: 'at-bar', role: 'img', 'aria-label': FATE_PARTS.map(([k, l]) => `${l} ${fPct(r[k])}`).join(', ') },
      FATE_PARTS.map(([k, l, v]) => el('span', { style: `width:${((r[k] || 0) * 100).toFixed(2)}%;background:${css(v)}`, title: `${l}: ${fPct(r[k])}` })));
  }
  const fateLegend = () => el('div', { class: 'legend' }, FATE_PARTS.map(([, l, v]) => el('span', null, el('span', { class: 'sw', style: `background:${css(v)}` }), l)));
  // The position of fate share k of row i among all subsystems of the rule with a row of the same
  // layer and group, from the exact ranks rk_<k> of alltime.py (the kernel row has none). A rank is
  // an integer; its negative orders the rows in the same way, rank 1 first.
  const FATEPOS = new WeakMap();
  function fatePos(tab, i, k) {
    if (!tab || !(i >= 0) || !tab['rk_' + k]) return null;
    let st = FATEPOS.get(tab);
    if (!st) { st = {}; FATEPOS.set(tab, st); }
    if (!st[k]) st[k] = exactPositions(tab['rk_' + k].map((v) => (isNum(v) ? -v : null)));
    const j = tab.i.indexOf(i);
    return j < 0 ? null : st[k][j];
  }
  function atFate(t, i) {
    const rows = [];
    for (const layer of ['person', 'firm']) for (const g of ['leaver', 'active']) {
      const tab = t.fate[`${layer}|${g}`], r = atRow(tab, i);
      if (r) rows.push(Object.assign(r, { _tab: tab, who: `${layer === 'person' ? 'persons' : 'firms'}, ${g === 'leaver' ? 'leavers' : 'active'}` }));
    }
    if (!rows.length) return el('p', { class: 'caption', text: 'No fate rows for this code.' });
    return el('div', null, fateLegend(), table([{ key: 'who', label: 'group' }, { key: 'h', label: 'holders', num: true, fmt: fInt },
      { key: 'u', label: 'tokens added', num: true, fmt: fBig }, { key: 'bar', label: 'fate of the tokens', cell: fateBar },
      ...FATE_PARTS.map(([k, l]) => ({ key: k, label: l, num: true, cell: (x) => withPos(fPct(x[k]), fatePos(x._tab, i, k)) }))], rows));
  }
  // The survival ratio of one holder: surviving units / contributed units (alive / added token
  // lineages). None when the holder contributed no unit. The decimal is for display only: the page
  // keeps the two integer counts and orders no row by the decimal.
  const survival = (alive, added) => (isInt(alive) && isInt(added) && added > 0 ? alive / added : null);
  const fSurv = (alive, added) => {
    const x = survival(alive, added);
    return x === null ? 'none'
      : alive > 0 && 1000 * alive < added ? '< 0.001'
      : alive < added && 1000 * alive > 999 * added ? '> 0.999'
      : fNum(x, 3);
  };
  const SURV_ROUND = 'The survival ratio is alive / added, two integer counts of token lineages. The page shows it as a decimal with 3 digits, rounded for display only; the integer counts are in the table, and no order on the page uses the rounded decimal. A ratio above 0.999 and below 1 shows as “> 0.999”, and a ratio above 0 and below 0.001 shows as “< 0.001”, so 1.000 shows only for the exact value 1 and 0.000 only for the exact value 0. A holder with 0 tokens added has no ratio (none), not 0 and not an infinite value.';
  function atSurvival(rel, x, s, i) {
    const t = x.t.surv;
    const j = t ? t.i.indexOf(i) : -1;
    if (j < 0) {
      const det = Object.keys(x.at.affs).filter((k) => x.at.affs[k].detail).join(', ') || 'no affiliation';
      return el('p', { class: 'caption', text: x.a.detail || i === -1 ? 'No survival rows for this code.'
        : `The file holds the survival ratio of the holders of each subsystem for ${det} only (page size). Select that affiliation in the settings.` });
    }
    const all = { who: 'all holders together', added: s ? s.added : null, alive: s ? s.alive : null };
    const rows = (flat, step, firms) => {
      const out = [all];
      for (let k = 0; k < flat.length; k += step) {
        const o = firms ? { who: atFirm(rel, flat[k]), added: flat[k + 1], alive: flat[k + 2] } : { who: `P${k / step + 1}`, added: flat[k], alive: flat[k + 1] };
        out.push(Object.assign(o, { rank: k / step + 1 }));
      }
      return out;
    };
    const cols = (who) => [{ key: 'rank', label: 'rank by tokens added', num: true, fmt: (k) => (k == null ? '–' : fInt(k)) }, { key: 'who', label: who },
      { key: 'added', label: 'tokens added (contributed)', num: true, fmt: fInt }, { key: 'alive', label: 'tokens alive at the tag (surviving)', num: true, fmt: fInt },
      { key: 'r', label: 'survival ratio (alive / added)', num: true, cell: (o) => fSurv(o.alive, o.added) }];
    const fr = rows(t.f[j], 3, true), pr = rows(t.p[j], 2, false);
    return el('div', null,
      el('div', { class: 'grid2' },
        el('div', null, el('h4', { text: `Firm layer: the ${fInt(fr.length - 1)} holders with the most tokens added` }), table(cols('firm or pseudo holder'), fr)),
        el('div', null, el('h4', { text: `Person layer: the ${fInt(pr.length - 1)} holders with the most tokens added` }), table(cols('person (anonymous rank)'), pr))),
      el('p', { class: 'caption', text: `Each layer lists its ${fInt(SURV_N(x))} holders with the most tokens added in this code (ties: more tokens alive first). P1 here is the person with the most tokens added; it is not the P1 of “Largest holders”, which ranks the surviving units of the selected attribution. Pseudo holders (independent, free-provider, pre-git-import, unknown) are rows of their own on the firm layer; they are not firms. The row “all holders together” is the sum over all holders of the person layer. The survival ratio of one holder has no position: a position compares subsystems, not holders. KOTA sets no limit on the survival ratio.` }),
      el('p', { class: 'caption', text: SURV_ROUND }),
      meaningList(['survival']));
  }
  const SURV_N = (x) => x.at.survival_holders || 10;
  function atHolders(rel, h, key, firms) {
    const t = h[key];
    if (!t || !t.rank.length) return el('p', { class: 'caption', text: 'No rows.' });
    const rows = t.rank.map((_, j) => { const o = {}; for (const c of Object.keys(t)) o[c] = t[c][j]; return o; });
    const cols = [firms ? { key: 'firm', label: 'firm', fmt: (f) => atFirm(rel, f) } : { key: 'rank', label: 'person', fmt: (k) => `P${k}` },
      { key: 'added', label: 'tokens added', num: true, fmt: fBig }, { key: 'alive', label: 'alive', num: true, fmt: fBig },
      { key: 'deleted_share', label: 'deleted share', num: true, fmt: (x) => fPct(x) },
      { key: 'surv', label: 'survival ratio (alive / added)', num: true, cell: (o) => fSurv(o.alive, o.added) },
      { key: 'leaver', label: 'leaver', fmt: (x) => (x === true ? 'yes' : x === false ? 'no' : '–') }];
    if (firms) cols.push({ key: 'last_year', label: 'last commit', num: true, fmt: (x) => (x == null ? '–' : String(x)) });
    cols.push({ key: 'same_firm', label: 'removed by the same firm', num: true, fmt: fBig },
      { key: 'other_firm', label: 'removed by another firm', num: true, fmt: fBig },
      { key: 'unaffiliated', label: 'removed by a non-firm', num: true, fmt: fBig });
    return table(cols, rows);
  }
  function atSubsTable(rel, t) {
    const names = namesOf(rel);
    const inc = included();
    const rows = [];
    for (let j = 0; j < t.subs.i.length; j++) {
      const i = t.subs.i[j];
      if (i < 0 || !inc.has(i)) continue;
      const o = {}; for (const c of Object.keys(t.subs)) o[c] = t.subs[c][j];
      o.name = names[i];
      o.ds = o.added ? o.deleted / o.added : null;
      rows.push(o);
    }
    rows.sort((a, b) => (b.added || 0) - (a.added || 0) || a.name.localeCompare(b.name));
    const shown = rows.slice(0, tableLimit);
    const pc = (key, label, fmt) => ({ key, label, num: true, cell: (r) => withPos(fmt(r[key]), atPos(t, r, key)) });
    return el('div', null, table([{ key: 'name', label: 'subsystem', cell: (r) => subLink(r.name) },
      { key: 'added', label: 'tokens added', num: true, fmt: fBig }, { key: 'alive', label: 'alive', num: true, fmt: fBig },
      { key: 'ds', label: 'deleted share', num: true, fmt: (x) => fPct(x) },
      pc('a_p_tf', 'person-TF all-time', fInt), pc('s_p_tf', 'person-TF surviving', fInt),
      pc('a_f_tf', 'firm-TF all-time', fInt), pc('s_f_tf', 'firm-TF surviving', fInt),
      pc('a_p_pony', 'Pony Factor all-time', fInt), pc('s_p_pony', 'Pony Factor surviving', fInt),
      pc('a_f_ef', 'Elephant Factor all-time', fInt), pc('s_f_ef', 'Elephant Factor surviving', fInt),
      pc('a_f_hhi', 'firm HHI all-time', (x) => fNum(x, 3)), pc('s_f_hhi', 'firm HHI surviving', (x) => fNum(x, 3)),
      { key: 'a_f_eff', label: 'equal-holders unit, firms, all-time', cls: 'small', cell: (r) => withPos(equalHolders(r.a_f_eff, 'firms'), atPos(t, r, 'a_f_eff')) },
      { key: 's_f_eff', label: 'equal-holders unit, firms, surviving', cls: 'small', cell: (r) => withPos(equalHolders(r.s_f_eff, 'firms'), atPos(t, r, 's_f_eff')) },
      pc('a_f_log2', 'log2 ratio all-time', (x) => fSigned(x, 2)), pc('s_f_log2', 'log2 ratio surviving', (x) => fSigned(x, 2))], shown),
    el('p', { class: 'caption', text: `${shown.length < rows.length ? `The ${fInt(shown.length)} subsystems` : `All ${fInt(rows.length)} subsystems`} of the selection with the most tokens ever added (${fInt(rows.length)} with all-time rows). The position under a value compares it with the all-time rows of all subsystems of the rule, not only the included ones; the row of the deleted paths is not in that population. The subsystem page shows all measures of one subsystem with their positions.` }),
    rows.length > shown.length ? el('p', { class: 'more' }, el('button', { type: 'button', onclick: () => { tableLimit += 200; render(); } }, `Show 200 more (${fInt(rows.length - shown.length)} not shown)`)) : null);
  }

  // ---- method text (neutral reference text) ----
  function atMethod(x) {
    const ps = (x.at.meta.path_sources || {})[x.rule] || {};
    const months = x.at.meta.leaver_months || 12;
    return [
      'Source. The full token history of cregit in moves mode, up to the tag. Only tokens that reached the mainline count. The ICSME content rule of the token history applies.',
      'Lineages. A moved token is one lineage: its rows share the origin path and the origin token id along a chain of moves. The first birth of the lineage (its origin commit) gets the credit. A rename or a move is not an addition and not a deletion.',
      'Alive and deleted. A lineage is alive when one of its tokens is alive at the tag. A dead lineage is removed by the commit that removed its last token on the mainline. When that token has no removing commit, the lineage has no remover.',
      `Subsystem of a path. A path that holds alive tokens at the tag gets the subsystems of the rule. A deleted path gets the subsystems of its nearest parent folder that holds a path at the tag: the set of subsystems that most paths under that folder have. A path with no such folder goes to "(deleted path)". Under ${x.rule}: ${fInt(ps.tag)} paths at the tag, ${fInt(ps.folder)} deleted paths placed by a folder, ${fInt(ps.none)} with no folder.`,
      `Holders. Persons and firms are as in the measure stage (${x.a.identity}, ${x.aff}). The firm is the firm of the author at that commit. Non-firms (independent, free-provider, unknown, pre-git-import) are rows of their own; they are not firms in the firm measures and they are never a "same firm" remover.`,
      `Leavers. A leaver is a holder with no commit in the ${months} months before the tag (cutoff ${(x.at.meta.leaver_cutoff || '').slice(0, 10)}). A holder with no valid author date is neither a leaver nor active. Bad author dates stay in all counts; they never count as a last commit (limit 4).`,
      `Measures. The all-time values use every token ever added; the surviving values use the tokens alive at the tag. Both use the share rule with τ = ${x.a.tau} (${x.a.expert_rule}). The ratio is person-TF / firm-TF; the log2 ratio is its base-2 logarithm; reversed means person-TF < firm-TF.`,
      'Limits. Code from before 2005 belongs to the first git commit and so to pre-git-import on the firm layer (limit 1). The organization database gives every kernel.org address to the Linux Foundation; this makes the Linux Foundation numbers large (limit 15). The stored text of 4,979 tokens is wrong in the full history; counts are not affected (limit 16).',
    ];
  }

  // ---- History page ----
  function historyPage(root) {
    atAdd(root, el('h1', { text: 'History' }),
      el('p', { class: 'lede', text: 'All the code ever added to the kernel, not only the code alive at the tag: who added it, who removed it, and what became of the code of holders who left.' }));
    const rel = R();
    const x = atOf(rel);
    if (!x) { root.append(atNone()); return; }
    if (!x.t) { root.append(placeholder('No all-time rows for this rule', [`The all-time tables have the rules ${Object.keys(x.a.rules).join(', ')}. Select one of them in the settings.`])); return; }
    if (x.affNote) root.append(el('p', { class: 'caption', text: `The all-time tables have no rows for ${S.aff}; this page shows ${x.aff}.` }));
    const s = atRow(x.t.subs, -1) || {}, sd = atRow(x.t.selfdel, -1), del = atRow(x.t.subs, -2);
    const h = x.a.holders || {};
    atAdd(root, el('nav', { class: 'toc small', 'aria-label': 'Sections' }, [['at-alive', 'All-time and surviving'], ['at-deletes', 'Who deletes whose code'], ['at-fate', "Fate of leavers' code"], ['at-method', 'Method']]
      .flatMap(([id, t], k) => [k ? ' · ' : '', el('a', { href: '#' + makeHash() , onclick: (e) => { e.preventDefault(); document.getElementById(id).scrollIntoView(); } }, t)])));
    atAdd(root, el('h2', { id: 'at-alive', text: 'All-time and surviving code' }), atTiles(s, sd),
      del ? el('p', { class: 'caption', text: `${fBig(del.added)} tokens were added in paths that have no subsystem under ${x.rule} ("(deleted path)").` }) : null,
      el('h3', { text: 'KOTA measures, kernel-wide' }), atMeasureTable(s, x.t), atEqual(s, 'kernel-wide'), kernelNote(),
      el('h3', { text: 'Subsystems of the selection' }), atSubsTable(rel, x.t),
      el('h3', { text: 'Largest firms by tokens ever added' }), atHolders(rel, h, 'firm_top', true),
      el('h3', { text: 'Largest persons by tokens ever added' }), atHolders(rel, h, 'person_top', false),
      el('p', { class: 'caption', text: 'Persons are anonymous ranks (P1 is the person with the most tokens added); the page holds no person id or name.' }),
      el('p', { class: 'caption', text: SURV_ROUND }),
      meaningBlock(AT_MEANINGS));
    atAdd(root, el('h2', { id: 'at-deletes', text: 'Who deletes whose code' }),
      el('p', { class: 'small', text: `Rows are the firm of the remover; columns are the firm of the original author. The ${fInt(x.t.mats.f[x.t.mats.i.indexOf(-1)] ? x.t.mats.f[x.t.mats.i.indexOf(-1)].length : 0)} groups are the 10 firms that removed or lost the most tokens, then each non-firm, then the other firms together. A cell is the count of removed tokens; the shade is the share of the column (the removed tokens of the original firm). The diagonal is self-deletion.` }),
      atMatrix(rel, x.t, -1),
      sd ? el('div', { class: 'tiles' }, tile(fBig(sd.removed), 'tokens removed'), tile(fBig(sd.firm_code), 'of firm code'),
        tile(fBig(sd.same_firm), 'removed by the same firm'), tile(fPct(sd.same_firm_share), 'self-deletion share (firms)'),
        tile(fBig(sd.same_person), 'removed by the same person'), tile(fBig(sd.no_remover), 'with no remover')) : null,
      el('h3', { text: 'Largest cross-firm pairs' }), atPairs(rel, x.t, -1, 25));
    atAdd(root, el('h2', { id: 'at-fate', text: "Fate of leavers' code" }),
      el('p', { class: 'small', text: `A leaver has no commit in the ${x.at.meta.leaver_months || 12} months before the tag. Of ${fInt(h.person_count)} persons, ${fInt(h.person_leaver_count)} are leavers; of ${fInt(h.firm_count)} firms and non-firms, ${fInt(h.firm_leaver_count)} are leavers. The bars show what became of the tokens that each group added. "Same firm" is the firm of the author at the commit that added the token.` }),
      atFate(x.t, -1),
      el('h3', { text: 'Leaver firms with the most tokens added' }), atHolders(rel, h, 'firm_leavers', true),
      el('h3', { text: 'Leaver persons with the most tokens added' }), atHolders(rel, h, 'person_leavers', false));
    atAdd(root, el('h2', { id: 'at-method', text: 'Method' }), para(atMethod(x)));
    atAdd(root, notes({
      shows: 'The all-time measures of the full token history: the tokens ever added, alive and deleted, the KOTA measures of all-time code next to surviving code, who removes whose code, and the fate of the code of leavers.',
      read: [
        'All-time values count every token that reached the mainline; surviving values count the tokens alive at the tag. The surviving values here come from the same token history, so they can differ a little from the measure tables of the release.',
        'The matrix and the pairs use the firm layer only. Non-firms are rows and columns of their own.',
        'Persons appear only as counts and as anonymous ranks.',
      ],
      computed: [
        `Release ${rel.tag}; all-time tables ${(rel.meta.sources.alltime || []).join(', ')} (kota.stages.history_measures).`,
        `Units: tokens of ${x.a.attribution}, credit ${x.a.credit}. Persons: ${x.a.identity}. Firms: ${x.aff}. Subsystems: ${x.rule}.`,
        `Tag time ${(x.at.meta.tag_time || '').slice(0, 10)}; tokens ever added ${fInt((x.at.meta.tokens || {}).added)}, alive ${fInt((x.at.meta.tokens || {}).alive)}.`,
      ],
      limits: AT_LIMITS,
    }));
  }

  // ---- Subsystem page section ----
  function subsystemHistory(r) {
    const rel = R();
    const x = atOf(rel);
    if (!x) return atNone();
    if (!x.t) return el('p', { class: 'caption', text: `The all-time tables have no rows for ${S.rule}.` });
    const s = atRow(x.t.subs, r.i);
    if (!s) return el('p', { class: 'caption', text: `The all-time tables have no row for this subsystem under ${S.rule}.` });
    const sd = atRow(x.t.selfdel, r.i);
    return el('div', null,
      x.affNote ? el('p', { class: 'caption', text: `The all-time tables have no rows for ${S.aff}; this section shows ${x.aff}.` }) : null,
      atTiles(s, sd, x.t), atMeasureTable(s, x.t), atEqual(s, 'this subsystem'),
      el('p', { class: 'caption', text: 'The position under a value compares it with the all-time rows of all subsystems of the rule. The meanings of these values are on the History page and under "Measures of both layers".' }),
      meaningList(['alltime', 'tokens', 'self_deletion', 'fate']),
      el('p', { class: 'caption', text: 'The position under a share of the fate of leavers\' code compares it with the rows of all subsystems of the rule with the same layer and group. The share is the integer count of tokens / the tokens added, so the order is exact.' }),
      el('h3', { text: 'Who deletes whose code' }),
      el('p', { class: 'small', text: 'Rows are the firm of the remover; columns are the firm of the original author: the 6 firms that removed or lost the most tokens here, each non-firm, then the other firms. The shade is the share of the column.' }),
      ...(x.a.detail ? [atMatrix(rel, x.t, r.i), el('h3', { text: 'Largest cross-firm pairs' }), atPairs(rel, x.t, r.i, 8)]
        : [el('p', { class: 'caption', text: `The file holds the matrix and the pairs of each subsystem for ${Object.keys(x.at.affs).filter((k) => x.at.affs[k].detail).join(', ') || 'no affiliation'} only (page size). Select that affiliation in the settings.` })]),
      el('h3', { text: "Fate of leavers' code" }), atFate(x.t, r.i),
      el('h3', { id: 'sec-survival', text: 'Survival ratio per holder' }),
      el('p', { class: 'small', text: 'Per holder, the tokens alive at the tag (surviving) / the tokens that the holder ever added (contributed), on the person layer and the firm layer. Both counts are token lineages of the same full token history, with the credit to the first birth, so the two counts are in one unit. The surviving count is the token lineages alive at the tag; it is not the surviving code of cregit-tokens or of the blame values.' }),
      atSurvival(rel, x, s, r.i),
      el('p', { class: 'small' }, el('a', { href: linkTo({ view: 'history' }), target: '_self' }, 'Open the History page'), ' for the kernel-wide values and the method.'));
  }
