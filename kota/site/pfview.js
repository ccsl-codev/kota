  // ---------- patch flow: the lazy block and the interactive diagram ----------
  // The patch flow of a release is in script.kota-patchflow (build.py); the main bundle has a
  // stub { lazy: true }. loadFlows decodes the blocks and puts the data in rel.patchflow.
  const PFB = new Map();
  const PF_VIEWS = ['overview', 'subsystem', 'patchflow'];
  const pfPending = () => B.releases.some((r) => r.patchflow && r.patchflow.lazy);
  function loadFlows() {
    return Promise.all(B.releases.filter((r) => r.patchflow && r.patchflow.lazy).map((r) => {
      if (!PFB.has(r.tag)) {
        const node = [...document.querySelectorAll('script.kota-patchflow')].find((s) => s.dataset.tag === r.tag);
        PFB.set(r.tag, (node ? decodeB64(node.textContent) : Promise.resolve(null))
          .then((d) => { r.patchflow = d && d.patchflow ? d.patchflow : null; cache.clear(); })
          .catch((e) => { r.patchflow = null; throw e; }));
      }
      return PFB.get(r.tag);
    }));
  }

  const PF = { BW: 184, BH: 40, GAPX: 12, GAPY: 30, ROWGAP: 18, IND: 24, TRUNK: 12, ASPECT: 2.2 };
  const pfShort = (id) => {
    if (id === 'mainline') return ['mainline (Linus)', ''];
    const c = id.lastIndexOf(':');
    const repo = c > 0 ? id.slice(0, c) : id, ref = c > 0 ? id.slice(c + 1) : '';
    const parts = repo.replace(/^\$KORG\//, '').split('/').filter(Boolean);
    const cut = (s, n) => (s.length > n ? s.slice(0, n - 1) + '…' : s);
    return [cut(parts.slice(-2).join('/'), 27), cut(ref, 19)];
  };
  const pfFirm = (v, f) => (f == null ? '–' : (v.firm_labels && v.firm_labels[v.firms[f]]) || v.firms[f]);
  const pfPseudo = (id) => PSEUDO.some(([, p]) => p === id);

  // The model of one release: children on the primary parents, subtree sizes, the index of ids.
  function pfModel(rel = R()) {
    const v = rel.patchflow && !rel.patchflow.lazy ? rel.patchflow.view : null;
    if (!v || !v.nodes || !v.nodes.id.length) return null;
    if (v._m) return v._m;
    const nd = v.nodes, N = nd.id.length;
    const kids = Array.from({ length: N }, () => []);
    for (let i = 0; i < N; i++) if (nd.parent[i] >= 0 && nd.parent[i] !== i) kids[nd.parent[i]].push(i);
    for (const k of kids) k.sort((a, b) => (kids[b].length > 0) - (kids[a].length > 0) || nd.patches[b] - nd.patches[a] || a - b);
    const below = new Array(N).fill(0);
    const order = [];
    const walk = [0];
    while (walk.length) { const i = walk.pop(); order.push(i); for (const k of kids[i]) walk.push(k); }
    for (let j = order.length - 1; j >= 0; j--) { const i = order[j]; for (const k of kids[i]) below[i] += 1 + below[k]; }
    const index = new Map(nd.id.map((id, i) => [id, i]));
    const extra = [];
    for (let j = 0; j < v.edges.s.length; j++) if (!v.edges.primary[j]) extra.push([v.edges.s[j], v.edges.t[j], v.edges.patches[j]]);
    v._m = { v, N, kids, below, index, extra, inner: order.filter((i) => kids[i].length) };
    return v._m;
  }
  const pfAncestors = (m, i) => { const out = []; let p = m.v.nodes.parent[i]; while (p >= 0 && out.length < 50) { out.push(p); p = m.v.nodes.parent[p]; } return out; };
  const pfSubtree = (m, i) => { const out = [], st = [i]; while (st.length) { const x = st.pop(); out.push(x); for (const k of m.kids[x]) st.push(k); } return out; };

  // Collapsed trees: S.pfc '' = the default of the view, 'n' = none, else the indices.
  function pfCollapsed(m, def, hl) {
    if (S.pfc === 'n') return new Set();
    if (S.pfc) return new Set(S.pfc.split('.').map(Number).filter((i) => i > 0 && i < m.N && m.kids[i].length));
    if (def === 'd1') return new Set(m.inner.filter((i) => i > 0));
    if (def === 'hl' && hl) {
      const keep = new Set();
      for (const i of hl.keys()) for (const a of pfAncestors(m, i)) keep.add(a);
      return new Set(m.inner.filter((i) => i > 0 && !keep.has(i)));
    }
    return new Set();
  }
  const pfEncode = (set) => (set.size ? [...set].sort((a, b) => a - b).join('.') : 'n');

  // Layout: each tree is a block; its children are wrapped into rows below it (shelf packing),
  // with a trunk on the left. Returns x, y (top left of each box), the edges and the size.
  function pfLayout(m, collapsed) {
    const { BW, BH, GAPX, GAPY, ROWGAP, IND, TRUNK, ASPECT } = PF;
    const meas = new Array(m.N);
    const kidsOf = (i) => (collapsed.has(i) ? [] : m.kids[i]);
    const measure = (i) => {
      const ks = kidsOf(i);
      if (!ks.length) return (meas[i] = { w: BW, h: BH });
      let area = 0, maxw = 0;
      for (const k of ks) { const b = measure(k); area += (b.w + GAPX) * (b.h + ROWGAP); maxw = Math.max(maxw, b.w); }
      const limit = Math.max(maxw, 2 * BW, Math.sqrt(area * ASPECT));
      const rows = [];
      let row = [], rw = 0;
      for (const k of ks) {
        if (row.length && rw + meas[k].w > limit) { rows.push(row); row = []; rw = 0; }
        row.push(k); rw += meas[k].w + GAPX;
      }
      rows.push(row);
      let w = 0, h = 0;
      const rh = rows.map((r) => Math.max(...r.map((k) => meas[k].h)));
      rows.forEach((r, j) => { w = Math.max(w, r.reduce((s, k) => s + meas[k].w + GAPX, -GAPX)); h += rh[j] + (j ? ROWGAP : 0); });
      return (meas[i] = { w: Math.max(BW, IND + w), h: BH + GAPY + h, rows, rh });
    };
    const x = new Float64Array(m.N).fill(NaN), y = new Float64Array(m.N).fill(NaN);
    const edges = [];
    const place = (i, x0, y0) => {
      x[i] = x0; y[i] = y0;
      const b = meas[i];
      if (!b.rows) return;
      let top = y0 + BH + GAPY;
      const px = x0 + TRUNK;
      b.rows.forEach((r, j) => {
        let cx = x0 + IND;
        const bus = top - (j ? ROWGAP : GAPY) / 2;
        for (const k of r) {
          place(k, cx, top);
          const kx = cx + Math.min(BW / 2, 40);
          edges.push([k, i, `M${px} ${y0 + BH}V${bus}H${kx}V${top}`]);
          cx += meas[k].w + GAPX;
        }
        top += b.rh[j] + ROWGAP;
      });
    };
    measure(0);
    place(0, 0, 0);
    return { x, y, edges, W: meas[0].w, H: meas[0].h };
  }

  // The diagram. opts: mode 'plain' | 'sub' (hl: Map tree -> patches, total), def (collapse
  // default), height, onPage (the patch flow page itself).
  function flowDiagram(opts) {
    const m = pfModel();
    if (!m) return null;
    const v = m.v, nd = v.nodes;
    const hl = opts.hl || null;
    let collapsed = pfCollapsed(m, opts.def, hl);
    let sel = m.index.has(S.tree) ? m.index.get(S.tree) : -1;
    const z = { k: 1, tx: 20, ty: 20 };
    let L = null;
    const maxShare = hl ? Math.max(...hl.values()) / (opts.total || 1) : 0;
    const canvas = el('div', { class: 'pf-canvas', tabindex: '0', role: 'group',
      'aria-label': 'Patch flow diagram. Drag to pan, use the mouse wheel or the plus and minus keys to zoom, the arrow keys to pan, 0 to fit.' });
    canvas.style.height = (opts.height || 560) + 'px';
    const g = svgEl('g');
    const svg = svgEl('svg', { class: 'pf-svg', width: '100%', height: '100%', 'aria-hidden': 'true' }, g);
    canvas.append(svg);
    const panel = el('aside', { class: 'pf-panel', 'aria-live': 'polite' });
    const apply = () => g.setAttribute('transform', `translate(${z.tx.toFixed(1)},${z.ty.toFixed(1)}) scale(${z.k.toFixed(4)})`);
    const size = () => [canvas.clientWidth || 800, canvas.clientHeight || (opts.height || 560)];
    const zoomAt = (f, cx, cy) => {
      const k = Math.min(4, Math.max(0.03, z.k * f));
      z.tx = cx - (cx - z.tx) * (k / z.k); z.ty = cy - (cy - z.ty) * (k / z.k); z.k = k; apply();
    };
    const fitBox = (x0, y0, x1, y1) => {
      const [cw, ch] = size();
      const k = Math.min(2, Math.max(0.03, Math.min(cw / (x1 - x0 + 40), ch / (y1 - y0 + 40))));
      z.k = k; z.tx = (cw - (x1 - x0) * k) / 2 - x0 * k; z.ty = (ch - (y1 - y0) * k) / 2 - y0 * k; apply();
    };
    const fit = () => fitBox(0, 0, L.W, L.H);
    const reset = () => { z.k = 1; z.tx = 20; z.ty = 20; apply(); };
    const centre = (i) => {
      const [cw, ch] = size();
      z.k = Math.max(z.k, 0.9); z.tx = cw / 2 - (L.x[i] + PF.BW / 2) * z.k; z.ty = ch / 2 - (L.y[i] + PF.BH / 2) * z.k; apply();
    };
    const saveHash = () => history.replaceState(null, '', '#' + makeHash());

    const draw = () => {
      L = pfLayout(m, collapsed);
      const path = new Set(sel >= 0 ? [sel, ...pfAncestors(m, sel)] : []);
      const hot = new Set();
      if (hl) for (const i of hl.keys()) { hot.add(i); for (const a of pfAncestors(m, i)) hot.add(a); }
      const fade = (i) => hl && !hot.has(i);
      const eNorm = svgEl('g', { class: 'pf-edges' }), eHot = svgEl('g', { class: 'pf-edges hot' });
      for (const [k, p, d] of L.edges) {
        const on = path.has(k) || (hl && hot.has(k) && hot.has(p));
        (on ? eHot : eNorm).append(svgEl('path', { d, class: (nd.signed[k] ? '' : 'unsigned') + (fade(k) ? ' faded' : '') }));
      }
      for (const [s, t] of m.extra) {
        if (isNaN(L.x[s]) || isNaN(L.x[t])) continue;
        const sx = L.x[s] + PF.BW / 2, sy = L.y[s], tx = L.x[t] + PF.BW / 2, ty = L.y[t] + PF.BH;
        eNorm.append(svgEl('path', { d: `M${sx} ${sy}C${sx} ${sy - 60},${tx} ${ty + 60},${tx} ${ty}`, class: 'second' + (fade(s) ? ' faded' : '') }));
      }
      const nodes = svgEl('g', { class: 'pf-nodes' });
      for (let i = 0; i < m.N; i++) {
        if (isNaN(L.x[i])) continue;
        const [a, b] = pfShort(nd.id[i]);
        const cls = ['pf-node', nd.signed[i] ? '' : 'unsigned', fade(i) ? 'faded' : '', path.has(i) ? 'onpath' : '', i === sel ? 'sel' : '', hl && hl.has(i) ? 'hit' : ''].filter(Boolean).join(' ');
        const rect = svgEl('rect', { width: PF.BW, height: PF.BH, rx: 4 });
        const pct = hl && hl.has(i) ? Math.round(12 + 78 * Math.sqrt(hl.get(i) / (opts.total || 1) / (maxShare || 1))) : 0;
        if (pct) rect.style.fill = `color-mix(in oklab, var(--accent) ${pct}%, var(--surface))`;
        const n = svgEl('g', { class: cls + (pct > 55 ? ' dark' : ''), transform: `translate(${L.x[i]},${L.y[i]})`, 'data-i': i },
          svgEl('title', null, `${nd.id[i]}: ${fInt(nd.patches[i])} patches${hl && hl.has(i) ? `; ${fInt(hl.get(i))} of the subsystem` : ''}`),
          rect,
          svgEl('text', { x: 8, y: 16, class: 'n1' }, a),
          svgEl('text', { x: 8, y: 32, class: 'n2' }, b ? ':' + b : ''),
          svgEl('text', { x: PF.BW - 8, y: 32, class: 'n3', 'text-anchor': 'end' }, hl && hl.has(i) ? `${fInt(hl.get(i))} / ${fInt(nd.patches[i])}` : fInt(nd.patches[i])));
        if (m.kids[i].length && i > 0) {
          const c = collapsed.has(i);
          n.append(svgEl('g', { class: 'pf-toggle', 'data-t': i, transform: `translate(${PF.BW - 18},4)` },
            svgEl('rect', { width: 14, height: 14, rx: 2 }), svgEl('text', { x: 7, y: 11, 'text-anchor': 'middle' }, c ? '+' : '−'),
            svgEl('title', null, c ? `Expand: ${fInt(m.below[i])} trees below` : 'Collapse the trees below')));
          if (c) n.append(svgEl('text', { x: PF.BW / 2, y: PF.BH + 12, class: 'n4', 'text-anchor': 'middle' }, `+${fInt(m.below[i])} below`));
        }
        nodes.append(n);
      }
      g.replaceChildren(eNorm, eHot, nodes);
    };

    const toggle = (i, on) => {
      const before = [L.x[i], L.y[i]];
      if (on == null) on = !collapsed.has(i);
      if (on) collapsed.add(i); else collapsed.delete(i);
      S.pfc = pfEncode(collapsed); saveHash();
      draw();
      if (!isNaN(L.x[i])) { z.tx += (before[0] - L.x[i]) * z.k; z.ty += (before[1] - L.y[i]) * z.k; apply(); }
      showPanel();
    };
    const select = (i, move) => {
      sel = i;
      for (const a of pfAncestors(m, i)) if (collapsed.has(a)) { collapsed.delete(a); S.pfc = pfEncode(collapsed); }
      S.tree = i >= 0 ? nd.id[i] : '';
      saveHash();
      draw();
      if (move && i >= 0) centre(i);
      showPanel();
    };

    function showPanel() {
      panel.replaceChildren();
      if (sel < 0) {
        panel.append(el('p', { class: 'small muted', text: 'Select a tree to see its numbers. The search box finds a tree by name.' }));
        return;
      }
      const i = sel, [a, b] = pfShort(nd.id[i]);
      const af = (v.aff || {})[S.aff] || (v.aff || {})[v.graph_affiliation] || null;
      const affName = (v.aff || {})[S.aff] ? S.aff : v.graph_affiliation;
      const p = nd.parent[i];
      const btn = (j, t) => el('button', { type: 'button', class: 'link', onclick: () => select(j, true) }, t || pfShort(nd.id[j]).filter(Boolean).join(':'));
      const kids = m.kids[i];
      const dl = (rows) => el('dl', { class: 'pf-dl' }, rows.filter(Boolean).flatMap(([k, val]) => [el('dt', null, k), el('dd', null, val)]));
      panel.append(el('h3', null, b ? `${a}:${b}` : a), el('p', { class: 'mono small', text: nd.id[i] }),
        dl([['level', fInt(nd.level[i])],
          p >= 0 ? ['pulled by', btn(p)] : null,
          ['trees below', `${fInt(m.below[i])} (${fInt(kids.length)} pulled directly)`],
          ['patches', `${fInt(nd.patches[i])} flowed out of it; ${fInt(nd.direct[i])} applied in it`],
          i > 0 ? ['merges', `${fInt(nd.signed_merges[i])} signed, ${fInt(nd.unsigned_merges[i])} unsigned`] : null,
          nd.first[i] ? ['first and last merge', `${nd.first[i]} to ${nd.last[i]}`] : null]));
      const acts = el('div', { class: 'pf-acts' });
      if (kids.length) {
        acts.append(el('button', { type: 'button', onclick: () => { const st = pfSubtree(m, i).filter((j) => !isNaN(L.x[j])); fitBox(Math.min(...st.map((j) => L.x[j])), Math.min(...st.map((j) => L.y[j])), Math.max(...st.map((j) => L.x[j] + PF.BW)), Math.max(...st.map((j) => L.y[j] + PF.BH))); } }, 'Zoom to its trees below'));
        if (i > 0) acts.append(el('button', { type: 'button', onclick: () => toggle(i) }, collapsed.has(i) ? 'Expand its trees below' : 'Collapse its trees below'));
      }
      if (!opts.onPage) acts.append(el('a', { href: linkTo({ view: 'patchflow', tree: nd.id[i] }), target: '_self' }, 'Open on the Patch flow page'));
      panel.append(acts);
      if (kids.length) {
        panel.append(el('h4', { text: 'Trees that it pulls' }),
          el('ul', { class: 'pf-kids' }, kids.slice(0, 25).map((j) => el('li', null, btn(j), ` ${fInt(nd.patches[j])}`)),
            kids.length > 25 ? el('li', { class: 'muted' }, `and ${fInt(kids.length - 25)} more`) : null));
      }
      if (af) {
        const au = af.authors[i] || [];
        const own = af.owner[i];
        panel.append(el('h4', { text: `Firms (${affName})` }),
          dl([['firm of the tree owner', pfFirm(v, own)],
            af.puller[i] != null && i > 0 ? ['firm of the puller', pfFirm(v, af.puller[i])] : null,
            ['patches from the owner’s firm', isNum(af.same[i]) ? fPct(af.same[i]) : '–'],
            af.author_firms[i] != null ? ['author firms', fInt(af.author_firms[i])] : null]));
        if (au.length) {
          panel.append(el('table', { class: 'pf-mini' }, el('thead', null, el('tr', null, el('th', null, 'author firm'), el('th', { class: 'num' }, 'patches'), el('th', { class: 'num' }, 'share'))),
            el('tbody', null, Array.from({ length: au.length / 2 }, (_, j) => el('tr', null,
              el('td', null, pfFirm(v, au[2 * j]) + (pfPseudo(v.firms[au[2 * j]]) ? ' (not a firm)' : '')),
              el('td', { class: 'num' }, fInt(au[2 * j + 1])), el('td', { class: 'num' }, fPct(au[2 * j + 1] / (nd.patches[i] || 1))))))));
        }
      }
      const sub = (v.subs || {})[S.rule];
      if (sub) {
        const set = new Set(pfSubtree(m, i));
        const here = [];
        sub.i.forEach((si, j) => {
          const t = sub.t[j];
          let n = 0, own = 0;
          for (let q = 0; q < t.length; q += 2) if (set.has(t[q])) { n += t[q + 1]; if (t[q] === i) own += t[q + 1]; }
          if (n) here.push([si, n, own, sub.n[j]]);
        });
        here.sort((x, y) => y[1] - x[1] || x[0] - y[0]);
        const names = namesOf();
        panel.append(el('h4', { text: `Subsystems of its patches (${ruleShort(S.rule)})` }),
          el('p', { class: 'small muted', text: `${fInt(here.length)} subsystems. Patches applied in this tree or in its trees below, of all the patches of the subsystem.` }),
          el('ul', { class: 'pf-kids' }, here.slice(0, 15).map(([si, n, , tot]) => el('li', null, subLink(names[si]), ` ${fInt(n)} of ${fInt(tot)}`)),
            here.length > 15 ? el('li', { class: 'muted' }, `and ${fInt(here.length - 15)} more`) : null));
      }
      if (hl && opts.total) {
        const set = pfSubtree(m, i);
        const thru = set.reduce((s, j) => s + (hl.get(j) || 0), 0);
        panel.append(el('h4', { text: 'Patches of the subsystem' }),
          dl([['applied in this tree', `${fInt(hl.get(i) || 0)} (${fPct((hl.get(i) || 0) / opts.total)})`],
            ['in this tree or below', `${fInt(thru)} (${fPct(thru / opts.total)})`]]));
      }
    }

    // search
    const dlId = 'pf-trees-' + Math.random().toString(36).slice(2, 8);
    const search = el('input', { type: 'search', list: dlId, placeholder: 'Find a tree, for example net-next', 'aria-label': 'Find a tree', class: 'pf-search' });
    const find = () => {
      const q = search.value.trim().toLowerCase();
      if (!q) return;
      let i = m.index.has(search.value.trim()) ? m.index.get(search.value.trim()) : -1;
      if (i < 0) i = nd.id.findIndex((id) => id.toLowerCase().includes(q));
      if (i >= 0) select(i, true);
      else search.setCustomValidity('No tree has this name'), search.reportValidity(), setTimeout(() => search.setCustomValidity(''), 1500);
    };
    search.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); find(); } });
    search.addEventListener('change', find);
    const b = (label, text, fn) => el('button', { type: 'button', 'aria-label': label, title: label, onclick: fn }, text);
    const bar = el('div', { class: 'pf-bar' }, search, el('datalist', { id: dlId }, nd.id.map((id) => el('option', { value: id }))),
      el('span', { class: 'pf-zoom' }, b('Zoom out', '−', () => { const [cw, ch] = size(); zoomAt(1 / 1.25, cw / 2, ch / 2); }),
        b('Zoom in', '+', () => { const [cw, ch] = size(); zoomAt(1.25, cw / 2, ch / 2); }),
        b('Fit the diagram to the frame', 'Fit', fit), b('Reset the zoom to 100%', 'Reset', reset)),
      b('Expand every tree', 'Expand all', () => { collapsed = new Set(); S.pfc = 'n'; saveHash(); draw(); fit(); showPanel(); }),
      b('Collapse to the trees that Linus pulls', 'Collapse all', () => { collapsed = new Set(m.inner.filter((i) => i > 0)); S.pfc = pfEncode(collapsed); saveHash(); draw(); fit(); showPanel(); }));

    // pointer: drag to pan, click to select, wheel to zoom
    let drag = null;
    canvas.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      drag = { x: e.clientX, y: e.clientY, tx: z.tx, ty: z.ty, moved: false };
      canvas.setPointerCapture && canvas.setPointerCapture(e.pointerId);
    });
    canvas.addEventListener('pointermove', (e) => {
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 4) drag.moved = true;
      if (drag.moved) { z.tx = drag.tx + dx; z.ty = drag.ty + dy; apply(); canvas.classList.add('dragging'); }
    });
    const end = (e) => {
      if (!drag) return;
      const moved = drag.moved;
      drag = null;
      canvas.classList.remove('dragging');
      if (moved || e.type !== 'pointerup') return;
      const hit = document.elementFromPoint(e.clientX, e.clientY);
      const t = hit && hit.closest && hit.closest('.pf-toggle');
      if (t) { toggle(Number(t.dataset.t)); return; }
      const n = hit && hit.closest && hit.closest('.pf-node');
      if (n) select(Number(n.dataset.i), false);
    };
    canvas.addEventListener('pointerup', end);
    canvas.addEventListener('pointercancel', end);
    canvas.addEventListener('wheel', (e) => {
      e.preventDefault();
      const r = canvas.getBoundingClientRect();
      zoomAt(Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.0015)), e.clientX - r.left, e.clientY - r.top);
    }, { passive: false });
    canvas.addEventListener('keydown', (e) => {
      const [cw, ch] = size();
      const keys = { ArrowLeft: [60, 0], ArrowRight: [-60, 0], ArrowUp: [0, 60], ArrowDown: [0, -60] };
      if (keys[e.key]) { z.tx += keys[e.key][0]; z.ty += keys[e.key][1]; apply(); }
      else if (e.key === '+' || e.key === '=') zoomAt(1.25, cw / 2, ch / 2);
      else if (e.key === '-' || e.key === '_') zoomAt(1 / 1.25, cw / 2, ch / 2);
      else if (e.key === '0') fit();
      else return;
      e.preventDefault();
    });

    const legend = el('div', { class: 'legend' },
      el('span', null, el('span', { class: 'sw pf-sw' }), 'tree with a signed merge'),
      el('span', null, el('span', { class: 'sw pf-sw unsigned' }), 'tree with no signed merge in the release'),
      el('span', null, el('span', { class: 'sw pf-sw onpath' }), 'selected tree and its path to the mainline'),
      el('span', null, el('span', { class: 'pf-dash' }), 'second puller of a tree'),
      hl ? el('span', null, el('span', { class: 'sw', style: 'background:color-mix(in oklab, var(--accent) 12%, var(--surface))' }),
        el('span', { class: 'sw', style: 'background:color-mix(in oklab, var(--accent) 50%, var(--surface))' }),
        el('span', { class: 'sw', style: 'background:var(--accent)' }),
        `share of the subsystem’s patches that the tree applied (square-root scale; darkest ${fPct(maxShare)})`) : null,
      el('span', { class: 'muted' }, 'number = patches that flowed out of the tree' + (hl ? ' (subsystem / all)' : '')));
    const box = el('div', { class: 'pf' }, bar, el('div', { class: 'pf-body' }, canvas, panel), legend);
    draw();
    showPanel();
    requestAnimationFrame(() => {
      if (sel >= 0 && !isNaN(L.x[sel])) centre(sel);
      else if (hl && hl.size) {
        const hs = [...hl.keys()].filter((j) => !isNaN(L.x[j]));
        const pts = [0, ...hs];
        fitBox(Math.min(...pts.map((j) => L.x[j])), 0, Math.max(...pts.map((j) => L.x[j] + PF.BW)), Math.max(...pts.map((j) => L.y[j] + PF.BH)));
      } else fit();
    });
    box._api = { fit, reset, select, toggle, zoomAt, state: z, model: m, find: (q) => { search.value = q; find(); } };
    return box;
  }

  const pfNone = (what) => placeholder('No patch flow data in this file', [`This build has no patch flow for ${R().tag}. ${what}`]);

  // ---- Overview: featured section ----
  function overviewFlow() {
    const pf = R().patchflow;
    const sec = el('section', { class: 'featured', 'aria-labelledby': 'pf-feature' }, el('h2', { id: 'pf-feature', text: 'Patch flow into the mainline' }));
    const m = pf ? pfModel() : null;
    if (!m) { sec.append(pfNone('The patch flow stage has not run for this release.')); return sec; }
    sec.append(el('p', { class: 'small', text: `The diagram shows the git trees that carried the ${fInt(m.v.nodes.patches[0])} patches of ${(pf.stats && pf.stats.from) || 'the previous release'}..${R().tag} into the mainline. Each box is a tree with the patches that flowed out of it; each line goes to the tree that pulled it. The trees below the trees that Linus pulls are collapsed.` }),
      flowDiagram({ mode: 'plain', def: 'd1', height: 460 }),
      el('p', { class: 'small' }, el('a', { href: linkTo({ view: 'patchflow' }), target: '_self' }, 'Open the Patch flow page'), ' for every level, the tables and the release statistics.'),
      pf.gitdm ? el('p', { class: 'small' }, el('a', { href: linkTo({ view: 'patchflow', pfd: 'gitdm' }), target: '_self', id: 'pf-gitdm-link' }, "Open gitdm's treeplot image of this window"),
        ' (the tool of LWN\'s "Patch flow into the mainline" diagrams), to compare with this drawing.') : '');
    return sec;
  }

  // ---- Subsystem page: the trees of the subsystem's patches ----
  function subsystemFlow(r) {
    const pf = R().patchflow;
    const m = pf ? pfModel() : null;
    if (!m) return pfNone('The subsystem page shows the trees of the subsystem when the data is in the file.');
    const sub = (m.v.subs || {})[S.rule];
    if (!sub) return el('p', { class: 'caption', text: `The patch flow data has no subsystem shares for ${S.rule}.` });
    const j = sub.i.indexOf(r.i);
    if (j < 0) return el('p', { class: 'caption', text: `No patch of ${R().tag} touched a file of this subsystem under ${S.rule}.` });
    const hl = new Map();
    const t = sub.t[j];
    for (let q = 0; q < t.length; q += 2) hl.set(t[q], t[q + 1]);
    const top = [...hl.entries()].sort((a, b) => b[1] - a[1]).slice(0, 3);
    return el('div', null,
      el('p', { class: 'small', text: `${fInt(sub.n[j])} patches of ${R().tag} touched a file of this subsystem. ${fInt(hl.size)} trees applied them. The fill shows the share that each tree applied; the lines from these trees to the mainline are dark; the other trees are faded. Trees with no patch of the subsystem are collapsed.` }),
      flowDiagram({ mode: 'sub', hl, total: sub.n[j], def: 'hl', height: 520 }),
      el('p', { class: 'caption', text: 'Largest: ' + top.map(([i, n]) => `${m.v.nodes.id[i]} ${fPct(n / sub.n[j])}`).join(' · ') + '.' }));
  }

  // ---- Patch flow page ----
  const RS_TITLES = [
    ['changesets', 'changesets'], ['changed', 'lines changed (added + removed)'], ['signoff', 'non-author Signed-off-by'],
    ['reviewed', 'Reviewed-by'], ['tested', 'Tested-by'], ['reported', 'Reported-by'],
  ];
  function releaseStats(st) {
    const out = el('div');
    const a = (st.affiliations || {})[S.aff] || Object.values(st.affiliations || {})[0];
    const affName = (st.affiliations || {})[S.aff] ? S.aff : Object.keys(st.affiliations || {})[0];
    if (!a) return out;
    const lab = (id) => (st.labels && st.labels[id]) || id;
    const ps = a.pseudo_changesets || {};
    out.append(el('div', { class: 'tiles' },
      tile(fInt(st.changesets), 'changesets (non-merge commits)'), tile(fInt(st.persons.changesets), 'developers (authors)'),
      tile(fInt(a.employers), `employers (${affName})`), tile(fBig(st.added), 'lines added'), tile(fBig(st.removed), 'lines removed'),
      tile(fPct(a.no_employer_share), 'changesets with no known employer'),
      tile(fInt(st.persons.signoff), 'persons with non-author sign-offs'), tile(fInt(st.persons.reviewed), 'reviewers (Reviewed-by)'),
      tile(fInt(st.persons.tested), 'testers (Tested-by)'), tile(fInt(st.persons.reported), 'reporters (Reported-by)')),
    el('p', { class: 'caption', text: `No known employer: ${PSEUDO.map(([, p, d]) => `${p} ${fInt(ps[p] || 0)}`).join(', ')} changesets (${affName}). The pseudo holders are not firms: ${PSEUDO.map(([, p, d]) => `${p} = ${d}`).join('; ')}.` }));
    const grid = el('div', { class: 'rs-grid' });
    for (const [k, title] of RS_TITLES) {
      const lst = (a.top || {})[k] || [];
      const tot = (a.totals || {})[k];
      grid.append(el('div', null, el('h4', { text: `Top employers by ${title}` }),
        table([{ key: 'rank', label: '#', num: true }, { key: 'org', label: 'organization', cell: (x) => pfPseudo(x.id) ? el('span', { class: 'muted' }, `${x.org} (not a firm)`) : (R().firm_ids.includes(x.id) ? el('a', { href: linkTo({ view: 'orgs', org: x.id }), target: '_self' }, x.org) : x.org) },
          { key: 'n', label: k === 'changed' ? 'lines' : 'count', num: true, fmt: fInt }, { key: 's', label: 'share', num: true, fmt: (x) => fPct(x) }],
        lst.slice(0, 15).map(([id, n, s], j) => ({ rank: j + 1, id, org: lab(id), n, s }))),
        el('p', { class: 'caption', text: `Total ${fInt(tot)}; ${fInt((a.organizations || {})[k])} organizations; the 10 largest firms hold ${fPct((a.top10_employer_share || {})[k])}.` })));
    }
    out.append(grid);
    const dev = st.developers || {};
    const n = Math.min(20, Math.max(...RS_TITLES.map(([k]) => (dev[k] || []).length)));
    out.append(el('h3', { text: 'Developers by rank (anonymous)' }),
      table([{ key: 'rank', label: 'rank', num: true }].concat(RS_TITLES.map(([k, t]) => ({ key: k, label: t, num: true, fmt: fInt }))),
        Array.from({ length: n }, (_, j) => Object.assign({ rank: `D${j + 1}` }, Object.fromEntries(RS_TITLES.map(([k]) => [k, (dev[k] || [])[j]]))))),
      el('p', { class: 'caption', text: `Each column has its own order: rank D1 of one column and D1 of another column can be different persons. Persons: ${RS_TITLES.map(([k, t]) => `${t} ${fInt((st.persons || {})[k])}`).join('; ')}. The 10 largest persons hold ${RS_TITLES.map(([k, t]) => `${fPct((st.top10_developer_share || {})[k])} of the ${t}`).join(', ')}.` }),
      kernelNote(),
      el('p', { class: 'caption equal-holders' }, 'The release statistics hold the 30 largest organizations and persons of each count, not all holders, so they give no HHI and no equal-holders reading.'),
      el('h4', { text: 'What these values mean' }), meaningList(['top10_share']));
    return out;
  }

  function patchflowPage(root) {
    root.append(el('h1', { text: 'Patch flow' }),
      el('p', { class: 'lede', text: 'The trees that carry patches into the mainline, and the development statistics of the release window.' }));
    const pf = R().patchflow;
    const st = R().release_stats;
    const m = pf ? pfModel() : null;
    if (!m) {
      root.append(pfNone('The builder reads runs/' + R().tag + '/patchflow/ (the patch flow stage) at the next build.'));
    } else {
      const v = m.v, nd = v.nodes, lv = v.levels || [];
      const merges = sum(nd.signed_merges) + sum(nd.unsigned_merges);
      root.append(el('div', { class: 'tiles' },
        tile(fInt(m.N - 1), 'trees'), tile(fInt(lv.length - 1), 'levels below the mainline'), tile(fInt(nd.patches[0]), 'patches'),
        tile(fInt(nd.direct[0]), 'applied in the mainline'), tile(fInt(merges), 'merges of trees'),
        tile(fPct(merges ? sum(nd.signed_merges) / merges : null), 'signed merges'),
        tile(fInt(nd.signed.filter((x) => !x).length), 'trees with no signed merge')),
      el('h2', { id: 'pf-drawing', text: 'Diagram' }),
      el('div', { class: 'controls' }, seg('Drawing', 'pfd', [['kota', 'KOTA'], ['gitdm', 'gitdm treeplot']])),
      ...(S.pfd === 'gitdm' ? [gitdmSection()] : [
        el('p', { class: 'small', text: 'Drag to pan. Use the mouse wheel or the buttons to zoom. Select a tree to see its numbers; the + and − marks expand and collapse the trees below a tree.' }),
        flowDiagram({ mode: 'plain', def: 'none', height: 640, onPage: true })]),
      el('h2', { text: 'Trees per level' }),
      table([{ key: 'level', label: 'level', num: true }, { key: 'trees', label: 'trees', num: true, fmt: fInt },
        { key: 'signed_trees', label: 'trees with a signed merge', num: true, fmt: fInt },
        { key: 'share', label: 'share', num: true, fmt: (x) => fPct(x) },
        { key: 'applied', label: 'patches applied', num: true, fmt: fInt },
        { key: 'signed_merges', label: 'signed merges', num: true, fmt: fInt }, { key: 'unsigned_merges', label: 'unsigned merges', num: true, fmt: fInt },
        { key: 'ms', label: 'share of signed merges', num: true, fmt: (x) => fPct(x) }],
      lv.map((x) => Object.assign({}, x, { share: x.trees ? x.signed_trees / x.trees : null, ms: (x.signed_merges + x.unsigned_merges) ? x.signed_merges / (x.signed_merges + x.unsigned_merges) : null }))),
      el('p', { class: 'caption', text: 'Level 0 is the mainline; level 1 holds the trees that Linus pulls. A tree is at the level of its first puller on the shortest path to the mainline.' }));
    }
    root.append(el('h2', { text: `Development statistics of ${st ? `${st.from}..${st.to}` : R().tag}` }));
    if (st) root.append(releaseStats(st));
    else root.append(placeholder('No release statistics in this file', [`The builder reads runs/${R().tag}/release-stats/stats.json (python -m kota.stages.release_stats) at the next build.`]));
    if (pf && pf.svg) {
      const holder = el('div', { class: 'flow-svg', role: 'img', 'aria-label': 'Static patch flow diagram' });
      const doc = new DOMParser().parseFromString(pf.svg, 'image/svg+xml');
      const svg = doc.documentElement;
      if (svg && svg.nodeName.toLowerCase() === 'svg') { svg.querySelectorAll('script, foreignObject').forEach((n) => n.remove()); holder.append(document.importNode(svg, true)); }
      root.append(el('details', null, el('summary', null, 'Static diagram of the patch flow stage'), holder, el('p', { class: 'caption', text: `Source: ${pf.svg_source}.` })));
    }
    if (pf && pf.tables) {
      const det = el('details', null, el('summary', null, 'Tables of the patch flow stage'));
      for (const [name, t] of Object.entries(pf.tables)) {
        const cols = Object.keys(t);
        const n = cols.length ? t[cols[0]].length : 0;
        const list = [];
        for (let j = 0; j < Math.min(n, 100); j++) { const o = {}; for (const c of cols) o[c] = t[c][j]; list.push(o); }
        det.append(el('h3', { text: `Table ${name}` }), table(cols.map((c) => ({ key: c, label: c.replace(/_/g, ' '), num: typeof t[c][0] === 'number', fmt: flowCell })), list),
          el('p', { class: 'caption', text: `${fInt(Math.min(n, 100))} of ${fInt(n)} rows.` }));
      }
      root.append(det);
    }
    root.append(notes({
      shows: 'The patch flow of the release: the trees (repository and branch or tag) that carry patches into the mainline, the pulls between them, and the counts of the changesets of the release window by organization and by anonymous developer rank.',
      read: [
        'A box is a tree. The number is the count of patches (non-merge commits) that flowed out of the tree into the mainline. A line goes from a tree to the tree that pulled it; a dashed line goes to a second puller. A red box is a tree with no signed merge (no mergetag signature) in the release.',
        'The diagram draws each tree under its primary puller: the puller with the most patches of the tree. The children of a tree wrap into rows below it.',
        'The statistics count changesets by the employer of the author (the affiliation adapter of the selection), and trailers by the employer of the person in the trailer. Developers appear only as ranks (D1, D2, ...) with counts.',
      ],
      computed: computedCommon({ noRule: true, noExpert: true, noSource: true, noSel: true }).concat([
        pf ? `Patch flow: ${pf.source} (kota.stages.patchflow); the merge walk follows gitdm treeplot.` : '',
        st ? `Release statistics: ${st.source} (kota.stages.release_stats): git log --no-merges --numstat --no-renames ${st.from}..${st.to}. Lines changed = added + removed; a rename counts as removed and added. A non-author Signed-off-by is a Signed-off-by line of a person who is not the author. One commit counts each person once per trailer.` : '']).filter(Boolean),
      limits: [5, 6],
    }));
  }
