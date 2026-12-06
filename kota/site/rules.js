  // ---------- Method: the subsystem rules ----------
  // Reference text of each rule of the app; the numbers come from rel.rule_stats (the subsystem
  // tables of the bundle), rel.overlap and rel.rule_example (one real path of the release).
  const RULE_DOC = {
    'maintainers-section': {
      what: 'A subsystem is one section of the MAINTAINERS file at the release tag. The title of the section is the name of the subsystem.',
      steps: [
        'KOTA reads MAINTAINERS at the release tag. Every section with an F: line or an N: line takes part.',
        'For each file, KOTA tests the F: patterns and the N: regular expressions of each section, as scripts/get_maintainer.pl does. An X: pattern that matches removes the section from the file.',
        'Each match has a depth: the number of “/” in the pattern, plus 1 when the pattern does not end in “/”. A pattern that starts with “*” has depth −1. An N: match has depth 0.',
        'The sections with the largest depth win. When two or more sections have the same largest depth, the file is in all of them.',
        'A file that no section matches is in no subsystem.',
      ],
      strengths: [
        'The kernel community writes and keeps the sections. Each section names its maintainers, its lists and its trees.',
        'The match is the one of get_maintainer.pl, which developers use to find the recipients of a patch.',
      ],
      limits: [
        'A file can be in more than one section. A sum over subsystems then counts the file more than once.',
        'The sizes of the sections differ by several orders of magnitude.',
        'Broad sections (for example THE REST) hold the files that no specific section matches.',
        'A title can change between releases. KOTA matches the subsystems of two releases by title.',
      ],
    },
    'maintainers-list': {
      what: 'A subsystem is one mailing list (an L: line) of MAINTAINERS. Two or more sections can name the same list, so one subsystem can join two or more sections. The subsystem is the community of the list.',
      steps: [
        'KOTA keeps the sections that have one or more L: lines.',
        'KOTA matches each file to these sections with the depth rule of maintainers-section.',
        'The file is in every list of the sections that win.',
        'A section with no list takes no part. When the deepest section of a file has no list, a less deep section with a list can win.',
      ],
      strengths: [
        'A list is the place where the review of a patch happens.',
        'The rule gives fewer and larger subsystems than maintainers-section, and joins the sections that one community reviews.',
      ],
      limits: [
        'Many sections name general lists (for example linux-kernel), so a file is often in more than one subsystem.',
        'The sizes of the lists differ by several orders of magnitude.',
        'A file of a section with no list goes to the list of a broader section.',
      ],
    },
    'adaptive-dir-50k-2m': {
      what: 'A subsystem is a folder of the source tree, or a group of small folders. KOTA splits the large folders until each part holds at most 2 M units.',
      steps: [
        'KOTA sums the cregit-tokens units of the files of each folder.',
        'KOTA starts at the root folder. A folder with more than 2 M units splits into its subfolders and its own files. A folder with at most 2 M units is one subsystem.',
        'The parts of a split folder with fewer than 50 k units join into one subsystem, “<folder>/(other)”. When that group holds fewer than 50 k units, the smallest sibling that does not split again joins it.',
        'A folder whose files are exactly the files of one MAINTAINERS section (by the F: lines of the section) stays one subsystem up to 8 M units.',
        'Each file is in exactly one subsystem.',
      ],
      strengths: [
        'No file is in two subsystems, so a sum over subsystems counts each file once.',
        'The sizes of the subsystems are in a known range.',
        'The rule does not need a MAINTAINERS entry for a file.',
      ],
      limits: [
        'A folder is not always the code of one group of maintainers.',
        'The bounds (50 k, 2 M and 8 M units) are choices of KOTA, not values from the data.',
        'The sizes come from the cregit-tokens units. The folders are the same for every attribution, but the sizes in lines are different.',
        'An “(other)” group can join folders that have no relation.',
      ],
    },
    'patchflow-tree-top-2y': {
      what: 'A subsystem is a maintainer git tree that Linus pulls (a tree at level 1 of the patch flow), or the mainline itself.',
      steps: [
        'KOTA takes the releases whose tag is at most 2 years older than the release tag. Each release brings the patches (non-merge commits) of <previous release>..<release>.',
        'For each release, the merge walk of the patch flow gives each patch the tree that Linus pulled to bring it in. A patch that Linus applied himself goes to “mainline”.',
        'For each file of the release, KOTA counts the patches of the window that touched the file, tree by tree.',
        'The file goes to the tree with the most patches. Ties: the tree with the latest patch, then the tree id.',
        'A file that no patch of the window touched takes the tree of most files of its folder. A file with no such folder goes to “(no recent patch)”.',
        'Each file is in exactly one subsystem.',
      ],
      strengths: [
        'The rule follows the path that the patches take, not the declared structure.',
        'No file is in two subsystems.',
        'Each subsystem is a tree, and each tree has an owner.',
      ],
      limits: [
        'A tree is a repository and a branch or a tag. One group of maintainers can use two or more branches (for example a fixes branch and a next branch).',
        'A file with few patches gets its tree from few data points.',
        'The folder step expects the files of one folder to take the same path.',
        'The result depends on the 2-year window. KOTA reads the paths without renames: a patch counts for the path that it touched.',
      ],
    },
    'patchflow-tree-leaf-2y': {
      what: 'A subsystem is the git tree that applied the patches (the leaf of the merge walk), at any level of the patch flow.',
      steps: [
        'KOTA takes the releases of the same 2-year window as patchflow-tree-top-2y.',
        'For each release, the merge walk gives each patch the tree that applied it: the tree of the merge that holds the patch. A patch that Linus applied himself goes to “mainline”.',
        'For each file of the release, KOTA counts the patches of the window that touched the file, tree by tree.',
        'The file goes to the tree with the most patches. Ties: the tree with the latest patch, then the tree id.',
        'A file that no patch of the window touched takes the tree of most files of its folder, else “(no recent patch)”.',
        'Each file is in exactly one subsystem.',
      ],
      strengths: [
        'The rule is finer than patchflow-tree-top-2y: a tree below a level-1 tree is a subsystem of its own.',
        'No file is in two subsystems.',
      ],
      limits: [
        'The limits of patchflow-tree-top-2y apply.',
        'Small trees with few patches give small subsystems.',
        'One group can apply patches in two or more trees.',
      ],
    },
  };
  const RULE_CMP = {
    'maintainers-section': ['a MAINTAINERS section', 'MAINTAINERS at the tag', 'no'],
    'maintainers-list': ['a mailing list of MAINTAINERS', 'MAINTAINERS at the tag', 'no'],
    'adaptive-dir-50k-2m': ['a folder or a group of small folders', 'folders and cregit-tokens units', 'no'],
    'patchflow-tree-top-2y': ['a tree that Linus pulls', 'merges and patches of 2 years', 'yes (2 years)'],
    'patchflow-tree-leaf-2y': ['the tree that applied the patches', 'merges and patches of 2 years', 'yes (2 years)'],
  };
  const ruleDocKey = (r) => (RULE_DOC[r] ? r : r.startsWith('adaptive-dir') ? 'adaptive-dir-50k-2m' : null);
  const qLabel = (q) => (q === 0 ? 'min' : q === 1 ? 'max' : q === 0.5 ? 'median' : `${Math.round(q * 100)}%`);

  function ruleStatsLine(rule, rel = R()) {
    const st = (rel.rule_stats || {})[subKey(rule, rel)] || (rel.rule_stats || {})[baseKey(rule)];
    const o = (rel.overlap || {})[rule];
    if (!st) return el('p', { class: 'caption', text: `This file has no subsystem table of ${rule} for the selection.` });
    const unit = /lines/.test(S.attr) ? 'lines' : 'tokens';
    return el('div', null,
      el('p', null, `At ${rel.tag}, with ${S.attr}: ${fInt(st.subsystems)} subsystems. The files of the subsystems sum to ${fInt(st.sum_files)}` +
        (o ? `; ${fInt(o.files)} files have a subsystem, ${fInt(o.multi_files)} of them (${fPct(o.multi_files / (o.files || 1))}) are in more than one, and ${fInt(o.no_subsystem_files)} files are in none (counted with ${o.attribution}).` : '.')),
      table([{ key: 'k', label: '' }].concat(st.q.map((q, j) => ({ key: 'q' + j, label: qLabel(q), num: true, fmt: (x) => fBig(x) }))),
        [Object.assign({ k: `units (${unit}) per subsystem` }, Object.fromEntries(st.units.map((x, j) => ['q' + j, x]))),
          Object.assign({ k: 'files per subsystem' }, Object.fromEntries(st.files.map((x, j) => ['q' + j, x])))]));
  }

  function ruleExample(rule, rel = R()) {
    const ex = rel.rule_example;
    if (!ex || !ex.subsystems || !ex.subsystems[rule]) return el('p', { class: 'caption', text: 'This file has no example path for this rule.' });
    const subs = ex.subsystems[rule];
    const rows = rowsOf(rel, rule);
    const units = (name) => { const r = rows.find((x) => x.name === name); return r ? r.units : null; };
    const items = [el('li', null, 'File: ', el('code', null, ex.path), `, ${fInt(ex.units)} units (${ex.attribution}).`)];
    if (rule === 'maintainers-section' || rule === 'maintainers-list') {
      const si = secIndex(rel);
      const secs = (ex.subsystems['maintainers-section'] || []);
      for (const title of secs) {
        const i = si ? si.byTitle.get(title) : undefined;
        const f = i !== undefined ? entryValues(secRow(i), 'F').slice(0, 6) : [];
        items.push(el('li', null, 'The deepest matching section is ', el('strong', null, title), f.length ? '; its F: lines start with ' : '.', f.length ? el('code', null, f.join('  ')) : null));
      }
      if (rule === 'maintainers-list') {
        items.push(el('li', null, `The lists of the winning section${secs.length > 1 ? 's' : ''} give the subsystems: `, subs.map((s, j) => [j ? ', ' : '', el('code', null, s)])));
        for (const s of subs) {
          const n = si && si.byList.get(s) ? si.byList.get(s).length : null;
          if (n != null) items.push(el('li', null, el('code', null, s), ` is the list of ${fInt(n)} sections at ${rel.tag}.`));
        }
      }
    } else if (rule.startsWith('adaptive-dir')) {
      for (const [f, u] of ex.ancestors || []) {
        items.push(el('li', null, el('code', null, f), ` holds ${fBig(u)} units: ${u > 2e6 ? 'more than 2 M, so it splits.' : 'at most 2 M, so it stays whole.'}`));
        if (u <= 2e6) break;
      }
    } else if (rule.startsWith('patchflow-tree')) {
      const t = (ex.trees || {})[rule];
      if (t && t.source === 'patch') items.push(el('li', null, `${fInt(t.patches_total)} patches of the window touched the file; ${fInt(t.patches)} of them came through `, el('code', null, t.tree), ', the largest count.'));
      else if (t) items.push(el('li', null, `No patch of the window touched the file (source: ${t.source}); it takes `, el('code', null, t.tree), '.'));
    }
    items.push(el('li', null, 'Subsystem: ', subs.map((s, j) => [j ? ', ' : '', namesOf(rel, rule).includes(s) ? el('a', { href: linkTo({ view: 'subsystem', rule, sub: s }), target: '_self' }, s) : el('code', null, s),
      isNum(units(s)) ? ` (${fBig(units(s))} units)` : '']), '.'));
    return el('ul', { class: 'small' }, items);
  }

  function methodRules() {
    const rel = R();
    const rules = rulesOf(rel);
    const box = el('div');
    box.append(el('h2', { text: 'Subsystem rules' }),
      para([`A subsystem rule maps each file to zero, one or more subsystems. The app offers ${fInt(rules.length)} rules. Each section below says what a subsystem is, how a file gets its subsystem, the numbers of the rule at ${rel.tag}, its strengths, its limits and one example from the data. The numbers use the attribution of the selection.`]));
    const cmp = rules.map((r) => {
      const st = (rel.rule_stats || {})[subKey(r, rel)] || {};
      const o = (rel.overlap || {})[r] || {};
      const c = RULE_CMP[ruleDocKey(r)] || ['–', '–', '–'];
      return { rule: r, what: c[0], src: c[1], win: c[2], n: st.subsystems, med: st.units ? st.units[2] : null, multi: o.multi_files, none: o.no_subsystem_files, files: o.files };
    });
    box.append(el('h3', { text: 'The rules side by side' }),
      table([{ key: 'rule', label: 'rule', cell: (x) => el('button', { type: 'button', class: 'link', onclick: () => { const t = document.getElementById('rule-' + x.rule); if (t) t.scrollIntoView(); } }, x.rule) }, { key: 'what', label: 'a subsystem is' },
        { key: 'src', label: 'comes from' }, { key: 'win', label: 'time window' },
        { key: 'n', label: `subsystems at ${rel.tag}`, num: true, fmt: fInt }, { key: 'med', label: 'median units', num: true, fmt: fBig },
        { key: 'multi', label: 'files in more than one', num: true, cell: (x) => (isNum(x.multi) ? `${fInt(x.multi)} (${fPct(x.multi / (x.files || 1))})` : '–') },
        { key: 'none', label: 'files in none', num: true, fmt: fInt }], cmp));
    for (const r of rules) {
      const d = RULE_DOC[ruleDocKey(r)];
      const sec = el('section', { class: 'rule-doc', id: 'rule-' + r }, el('h3', null, el('code', null, r), ` · ${ruleShort(r)}`));
      if (!d) { sec.append(para([ADAPT(r) + '.'])); box.append(sec); continue; }
      sec.append(el('h4', { text: 'What a subsystem is' }), para([d.what]),
        el('h4', { text: 'How a file gets its subsystem' }), el('ol', null, d.steps.map((s) => el('li', null, s))),
        el('h4', { text: `Numbers at ${rel.tag}` }), ruleStatsLine(r, rel),
        el('h4', { text: 'Strengths' }), el('ul', null, d.strengths.map((s) => el('li', null, s))),
        el('h4', { text: 'Limits' }), el('ul', null, d.limits.map((s) => el('li', null, s))),
        el('h4', { text: 'Example' }), ruleExample(r, rel));
      box.append(sec);
    }
    return box;
  }
