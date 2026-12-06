  // ---------- gitdm treeplot: the image of the release, with zoom and pan ----------
  // The SVG is in the lazy patch flow block (rel.patchflow.gitdm.svg). build.py rebuilt it from an
  // allowlist (kota/site/gitdm.py); the page parses it as SVG and drops any script again.
  const GD_SHORT = (c) => (c ? c.slice(0, 7) : 'not known');
  function gitdmViewer(g, opts = {}) {
    const holder = el('div', { class: 'pf-canvas gd-canvas', tabindex: '0', role: 'group', style: `height:${opts.height || 640}px`,
      'aria-label': 'gitdm treeplot image. Drag to pan, use the mouse wheel or the plus and minus keys to zoom, the arrow keys to pan, 0 to fit, Home to reset.' });
    const doc = new DOMParser().parseFromString(g.svg, 'image/svg+xml');
    let svg = doc.documentElement;
    if (!svg || svg.nodeName.toLowerCase() !== 'svg') return el('p', { class: 'error', text: 'The gitdm image did not parse.' });
    svg.querySelectorAll('script, foreignObject, a, image, use').forEach((n) => n.remove());
    for (const n of svg.querySelectorAll('*')) for (const a of [...n.attributes]) if (/^on/i.test(a.name) || /href$/i.test(a.name)) n.removeAttribute(a.name);
    svg = document.importNode(svg, true);
    const full = g.viewbox || [0, 0, 1000, 1000];
    const [W, H] = [full[2], full[3]];
    svg.removeAttribute('width'); svg.removeAttribute('height');
    svg.setAttribute('width', '100%'); svg.setAttribute('height', '100%');
    svg.setAttribute('preserveAspectRatio', 'xMinYMin meet');
    svg.setAttribute('class', 'gd-svg');
    svg.setAttribute('aria-hidden', 'true');
    holder.append(svg);
    const z = { x: 0, y: 0, w: W, h: H };
    const size = () => { const r = holder.getBoundingClientRect(); return [r.width || 800, r.height || 640]; };
    const apply = () => { svg.setAttribute('viewBox', `${z.x} ${z.y} ${z.w} ${z.h}`); out.textContent = `${Math.round(scale() * 100)}%`; };
    const scale = () => size()[0] / z.w * 0.75;  // px per px of the image at 96 dpi: 1 pt = 4/3 px
    const minW = () => Math.max(W, H * size()[0] / size()[1]) * 1.5;
    const setW = (w, cx, cy) => {
      const [cw, ch] = size();
      w = Math.min(minW(), Math.max(cw * 0.75 / 8, w));
      const wx = z.x + cx / cw * z.w, wy = z.y + cy / ch * z.h;
      z.w = w; z.h = w * ch / cw;
      z.x = wx - cx / cw * z.w; z.y = wy - cy / ch * z.h;
      apply();
    };
    const zoomAt = (f, cx, cy) => setW(z.w / f, cx, cy);
    const fit = () => {
      const [cw, ch] = size();
      const s = Math.min(cw / W, ch / H);
      z.w = cw / s; z.h = ch / s; z.x = (W - z.w) / 2; z.y = (H - z.h) / 2; apply();
    };
    const reset = () => { const [cw, ch] = size(); z.w = cw * 0.75; z.h = ch * 0.75; z.x = (W - z.w) / 2; z.y = 0; apply(); };
    const pan = (dx, dy) => { const [cw] = size(); const k = z.w / cw; z.x -= dx * k; z.y -= dy * k; apply(); };
    let drag = null;
    holder.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      drag = { x: e.clientX, y: e.clientY, id: e.pointerId };
      holder.setPointerCapture(e.pointerId); holder.classList.add('dragging');
    });
    holder.addEventListener('pointermove', (e) => { if (!drag) return; pan(e.clientX - drag.x, e.clientY - drag.y); drag.x = e.clientX; drag.y = e.clientY; });
    const end = () => { if (drag) { try { holder.releasePointerCapture(drag.id); } catch (err) { /* gone */ } } drag = null; holder.classList.remove('dragging'); };
    holder.addEventListener('pointerup', end);
    holder.addEventListener('pointercancel', end);
    holder.addEventListener('wheel', (e) => {
      e.preventDefault();
      const r = holder.getBoundingClientRect();
      zoomAt(Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.0015)), e.clientX - r.left, e.clientY - r.top);
    }, { passive: false });
    holder.addEventListener('keydown', (e) => {
      const [cw, ch] = size();
      const step = 0.1 * cw;
      if (e.key === '+' || e.key === '=') zoomAt(1.25, cw / 2, ch / 2);
      else if (e.key === '-' || e.key === '_') zoomAt(1 / 1.25, cw / 2, ch / 2);
      else if (e.key === '0') fit();
      else if (e.key === 'Home') reset();
      else if (e.key === 'ArrowLeft') pan(step, 0);
      else if (e.key === 'ArrowRight') pan(-step, 0);
      else if (e.key === 'ArrowUp') pan(0, step);
      else if (e.key === 'ArrowDown') pan(0, -step);
      else return;
      e.preventDefault();
    });
    const b = (label, text, fn) => el('button', { type: 'button', 'aria-label': label, title: label, onclick: fn }, text);
    const out = el('output', { class: 'small muted', 'aria-live': 'polite' }, '');
    const bar = el('div', { class: 'pf-bar' }, el('span', { class: 'pf-zoom' },
      b('Zoom out', '−', () => { const [cw, ch] = size(); zoomAt(1 / 1.25, cw / 2, ch / 2); }),
      b('Zoom in', '+', () => { const [cw, ch] = size(); zoomAt(1.25, cw / 2, ch / 2); }),
      b('Fit the image to the frame', 'Fit', fit), b('Reset the zoom to 100% at the mainline', 'Reset', reset)), out);
    const box = el('div', { class: 'gd' }, bar, holder);
    box._api = { fit, reset, zoomAt, pan, state: z };
    requestAnimationFrame(() => { if (opts.fit === false) reset(); else fit(); });
    return box;
  }
  function gitdmCaption(g) {
    return `Made with gitdm's treeplot (commit ${GD_SHORT(g.commit)}), the same tool as LWN's "Patch flow into the mainline" diagrams. Window ${g.window || R().tag}. A box is a git tree; the number on a line is the count of patches that went to the next tree. A red box is a tree with no signed merge in the window. The labels are repository paths only.`;
  }
  function gitdmFacts(g) {
    return el('details', { id: 'gitdm-facts' }, el('summary', null, 'How the gitdm image was made (facts from its README)'),
      el('dl', { class: 'pf-dl' }, el('dt', null, 'gitdm commit'), el('dd', { class: 'mono' }, g.commit || '–'),
        el('dt', null, 'window'), el('dd', { class: 'mono' }, g.window || '–'),
        el('dt', null, 'image'), el('dd', { class: 'mono' }, `runs/${R().tag}/${g.source}`),
        el('dt', null, 'README'), el('dd', { class: 'mono' }, g.readme ? `runs/${R().tag}/${g.readme}` : '–'),
        el('dt', null, 'red boxes'), el('dd', null, fInt(g.red))),
      g.tools ? el('h4', { text: 'Tools' }) : null, g.tools ? el('pre', { class: 'gd-pre' }, g.tools) : null,
      g.commands ? el('h4', { text: 'Commands' }) : null, g.commands ? el('pre', { class: 'gd-pre' }, g.commands) : null,
      el('p', { class: 'caption', text: 'treeplot runs unchanged. A wrapper answers its git describe calls from one batched git name-rev and writes the SVG with the system dot. The page shows the SVG with scripts, links and event attributes removed.' }));
  }
  function gitdmSection() {
    const pf = R().patchflow;
    const g = pf && pf.gitdm;
    if (!g) return placeholder('No gitdm image for this release', [`The builder reads runs/${R().tag}/patchflow/gitdm/patchflow-${R().tag}-gitdm.svg at the next build.`]);
    return el('div', { class: 'gd-section' },
      el('p', { class: 'small' }, gitdmCaption(g), ' ', el('a', { href: '#gitdm-facts', onclick: (e) => { e.preventDefault(); const d = document.getElementById('gitdm-facts'); if (d) { d.open = true; d.scrollIntoView(); } } }, 'Tools and commands'), '.'),
      gitdmViewer(g, { height: 680 }), gitdmFacts(g));
  }
