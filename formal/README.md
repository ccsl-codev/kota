# KOTA formal definitions (Lean 4)

This folder holds Lean 4 definitions of the KOTA measures, proofs of their properties, and
`kota-oracle`, a compiled program that computes the measures from the same definitions.
`OracleDoa.lean` computes the DOA authors; the Lean interpreter runs it.

The definitions follow the Python code in `kota/metrics/` (and the CR query of
`kota/site/build.py`). They use exact arithmetic: natural numbers for counts and units,
rationals for shares. Where KOTA uses floats, the Lean value is the exact value.

## Toolchain

- Lean version: `lean-toolchain` (`leanprover/lean4:v4.37.1`).
- Mathlib: tag `v4.37.1` (`lakefile.toml`, `lake-manifest.json`). Use the Mathlib cache
  (`lake exe cache get`); do not build Mathlib from source.
- The kota devenv (`devenv.nix`) supplies `elan` and `bubblewrap`. elan reads `lean-toolchain`.

## Commands

Run from the root of the repository:

| Command | What it does |
| --- | --- |
| `devenv shell -- kota-lean-build` | `lake exe cache get`, then `lake build` (library and `kota-oracle`) |
| `devenv shell -- kota-lean-check` | rejects `sorry` and `admit`, builds, prints the axioms of every theorem (`Check.lean`), then `lake check --paranoid` |
| `devenv shell -- kota-lean-test` | builds, then runs `formal/tests` (the oracle against the Python measures) |

`lake check --paranoid` exports the build and replays it through the Lean kernel and the
external checkers that come with the toolchain (`leanchecker-paranoid`, `lean4lean`, `nanoda`,
`con-leche`, `con-ron`), inside a `bwrap` sandbox. It rejects any axiom other than `propext`,
`Classical.choice` and `Quot.sound`. It needs many GB of memory: check `free -g` first.

The oracle tests are not in the default suite (`devenv shell -- kota-test`), because that suite
does not build Lean. `tests/test_lean_oracle_compare.py` (default suite) tests the comparison
rules of `scripts/lean_oracle_compare.py`.

## Files

| File | Content |
| --- | --- |
| `Kota/Share.lean` | holder measures: units, holder counts, coverage, HHI, effective holders, Elephant Factor, Pony Factor, Gini, CR1/CR4/CR10, top share, major and minor owners and their densities |
| `Kota/ShareProps.lean` | order, zero units, scale, empty input, bounds, HHI merge |
| `Kota/Merge.lean` | merge and split for the prefix measures (Elephant and Pony Factor, CRk, major owners) |
| `Kota/Truck.lean` | file experts (share rule) and the greedy Truck Factor |
| `Kota/TruckProps.lean` | Truck Factor: bounds, empty input, order, scale, zero-unit holders, stop rule, greedy minimality, merge |
| `Kota/Ratio.lean` | TF ratio and survival ratio |
| `Kota/RatioProps.lean` | log2 ratio (on the reals) and the ratio properties |
| `Kota/Doa.lean` | DOA, DOA authors and file authors, and their properties |
| `Kota/DoaTruck.lean` | Truck Factor with given experts (DOA authors) and its order property |
| `Kota/Alias.lean` | the deprecated aliases `fold_ratio` and `gdi` |
| `Kota/SignLog.lean` | the exact sign of a rational minus multiples of logarithms, and its proof |
| `Kota/DoaDecide.lean` | the DOA decision of the oracle (`doaDecide`) and the proof that it equals `authors` |
| `Oracle.lean` | `kota-oracle`: holder measures, file experts and Truck Factor, TF ratio |
| `OracleDoa.lean` | the DOA authors of each file (`doaDecide`), run by the Lean interpreter |
| `Check.lean` | `#print axioms` of every theorem |
| `tests/test_oracle.py` | the oracle against the Python measures on seeded fixtures |

## Definitions and their KOTA source

A holder table is a list of (holder id, units). Holders with zero units are dropped (`pos`). On
the firm layer the pseudo holders `NON_FIRMS` are excluded before the measures; `units_all` and
`holders_all` keep them. Repeated holder rows are summed, as `holder_units` does.

| Lean | KOTA | Rule |
| --- | --- | --- |
| `hhi` | `core.hhi` | Σ v² / T²; 0 when T = 0 |
| `effective` | `core.effective_holders` | HHI⁻¹; 0 when HHI = 0 |
| `elephant share` | `core.elephant_factor` | fewest holders, by descending units, with Σ ≥ share·T; 0 when T = 0 |
| `pony` | `pony_factor` (person rows) | `elephant (1/2)` |
| `gini` | `core.gini` | 2 Σ i·vᵢ / (n T) − (n+1)/n, ascending; 0 when n = 0 |
| `cr k` | CR query of `site.subsystem_tables` | sum of the k largest shares; none when no holder has units |
| `topShare` | `patchflow._conc` `top_share` | `cr 1` |
| `coverage` | `summary` `coverage` | kept units / all units; 0 when there is no unit |
| `holders` | `holders_all`, `holders_kept` | holders with units > 0 |
| `major share strict total` | `owners.major_owners` | fewest holders, by descending units, with Σ/total > share (strict) or ≥ share; all kept holders when it never passes; 0 when total = 0 |
| `minor` | `owners.minor_owners` | kept holders − major owners |
| `majorDensity`, `minorDensity` | `owners.owner_counts` | count / total; none when total < 1 |
| `truckFactor`, `truckRemoved` | `core.truck_factor` | greedy removal, sole experts first, ties by (units, id) or id, stop when more than half of the files have no expert |
| `fileExperts`, `files` | `core.file_experts` | holders with ≥ τ of the file's kept units, τ = 1/20; largest holder as fallback |
| `tfRatio` | `core.tf_ratio` | person-TF / firm-TF; none when firm-TF = 0 |
| `log2Ratio` | `core.log2_ratio` | `Real.logb 2` of the ratio; none when the ratio is none or 0 |
| `survival` | none yet | surviving units / contributed units of one holder; none when contributed = 0 |
| `doa` | `doa.doa` | 3293/1000 + 1098/1000 FA + 164/1000 DL − 321/1000 `Real.log` (1 + AC), on the reals |
| `authors k m` | `doa.authors` | holders that are not excluded, with DOA / top > k and DOA ≥ m; none when top ≤ 0; FA counts as 1 when it is not 0; AC = all changes of the file − DL, excluded holders included; KOTA: k = `doaK` = 3/4, m = `doaM` = 3293/1000 |
| `topScore` | `top` in `doa.authors` | highest DOA of the holders that are not excluded; 0 when there is none |
| `fileAuthors` | `doa.file_authors` | `authors` of each file |
| `truckRemovedX`, `truckFactorX` | `core.truck_factor(..., experts=...)` | the greedy loop with the given experts of each file with kept units, less the excluded holders; candidates are the holders and the given experts, less the excluded holders |
| `truckRemovedDoa` | `core.truck_factor(fh, experts=doa.file_authors(fc))` | `truckRemovedX` with the DOA authors |
| `foldRatio`, `gdi` | `core.fold_ratio`, `core.gdi` | `tfRatio`, `log2Ratio` |

τ = 1/20 and the float `0.05` give the same expert sets: for integer units below 2⁵³ the float
quotient `c / t` has the sign of `c/t − 1/20`, and on equality it equals the float `0.05`.

## What is proved

All theorems use only `propext`, `Classical.choice` and `Quot.sound` (`Check.lean`).

- Order of holders: every holder measure is a function of the multiset of units
  (`vals_perm`, `hhi_perm`, `elephant_perm`, `gini_perm`, `cr_perm`, `major_perm`, ...).
- Zero-unit holders: they change no holder measure and no owner count (`*_add_zeros`,
  `vals_append_zeros`); files with no kept unit get no expert (`fileExperts_none_of_zero`).
- Scale of units by k > 0: HHI, effective holders, Elephant and Pony Factor, Gini, CRk, top
  share, coverage, holder counts, major and minor owners (with total scaled too), TF ratio,
  log2 ratio, survival ratio (`*_scale`).
- Empty input: HHI 0, effective holders 0, Elephant and Pony Factor 0, Gini 0, CRk none, top
  share none, coverage 0, owner counts 0, densities none, Truck Factor 0 (`*_zero`,
  `truckFactor_nil`, `truckFactor_of_no_files`).
- Bounds: 0 ≤ HHI ≤ 1 and 1/n ≤ HHI; 1 ≤ effective holders ≤ n; 1 ≤ Elephant Factor ≤ n;
  0 ≤ Gini ≤ 1 − 1/n; 0 ≤ CRk ≤ 1 and CR1 ≤ CR4 ≤ CR10 ≤ 1; major + minor = n;
  Truck Factor ≤ number of candidates; 0 ≤ survival ratio ≤ 1 when surviving ≤ contributed.
- The Elephant Factor reaches the share and no shorter prefix does (`elephant_spec`).
- Merge of two holders (a, b into a + b): HHI rises by exactly 2ab/T² (`hhi_merge`);
  effective holders do not rise; the Elephant Factor, the Pony Factor and the major owners do
  not rise and fall by at most one; CRk does not fall; the minor owners do not rise (holders
  with units). A split is the reverse of a merge (`*_split_*`).
- The Gini coefficient has no merge direction (`gini_no_merge_direction`): {1, 1, 2} has Gini
  1/6; the merge of the two holders with 1 gives {2, 2}, Gini 0; the merge of 1 and 2 gives
  {1, 3}, Gini 1/4.
- Reversed subsystem: log2 ratio < 0 exactly when person-TF < firm-TF (`reversed_iff`).

### DOA authors

The statements hold for every k, m and exclusion list, unless a hypothesis is named. They
are about the exact DOA on the reals (`Real.log`), not about a float.

- Coefficients (`doa_dl_succ`, `doa_fa_one`, `doa_ac_succ_lt`, `doa_zero`, `doa_anti_ac`):
  one more DL adds exactly 0.164; FA 1 adds exactly 1.098 to FA 0; one more AC lowers the DOA;
  DOA(0, 0, 0) = 3.293; the DOA does not rise when AC rises.
- Decision rule (`mem_authors`, `mem_authors_of_pos`, `mem_authors_kota`, `authors_sub`): for
  m > 0, a holder is an author exactly when it is not excluded, DOA / top > k and DOA ≥ m.
  The rule "no author when top ≤ 0" removes no such holder. Every author is a holder of the
  file that is not excluded.
- Top holder (`top_mem_authors`, `top_mem_authors_kota`, `authors_eq_nil_of_top_lt`): for
  k < 1 and m > 0, a holder with the highest DOA is an author when the highest DOA is at
  least m; when it is below m, the file has no author. With k = 0.75 and m = 3.293, a holder
  with the highest DOA is an author exactly when the highest DOA is at least 3.293.
- Limits (`authors_mono`): higher k and higher m give a subset of the authors.
- Order (`authors_perm`, `mem_authors_perm`): a permutation of the changes of a file gives a
  permutation of its authors, so the same set. No hypothesis on unique ids is needed.
- Developers with no change (`authors_add_zeros`, `zero_not_mem_authors`): adding entries with
  FA 0 and DL 0 does not change the authors, and such a developer that is not a holder of the
  file is no author. Hypotheses: some holder that is not excluded has DL > 0, and m ≥ 3.293
  (KOTA: m = 3.293). Reason: the DOA of a developer with no change is 3.293 − 0.321 ln(1 + T),
  below 3.293 when the file has T > 0 changes, and below the DOA of every holder with DL > 0.
- Empty input (`authors_nil`, `fileAuthors_nil`, `truckRemovedX_nil`, `truckFactorX_nil`): no
  author; no file; Truck Factor 0.
- File authors (`lookup_fileAuthors`): the authors of each file are `authors` of its changes.
- Truck Factor with DOA experts, order (`truckRemovedX_perm`, `truckFactorX_perm`,
  `truckRemovedDoa_perm`): a permutation of the files and of the holders inside each file
  (`FilePermN`, each file keeps its name), and the given experts of a file in any order, do
  not change the removed holders or their order. For DOA experts, the file names of the change
  table are unique (a Python dict). No hypothesis on unique holder ids is needed.

The DOA tests in `tests/test_metric_properties.py` have no scale or merge property, so none
is stated here.

### The DOA decision of the oracle

`OracleDoa.lean` runs `doaDecide` (`Kota/DoaDecide.lean`). It computes with integers,
rationals and `SignLog.signMinusLogs`, in the steps of `kota.metrics.doa.authors`. Run it from
`formal/` with `lake env lean --run OracleDoa.lean [--k n/d] [--m n/d]`: rows
`group, layer, file, holder, fa, dl` on stdin, rows `group, layer, file, authors` on stdout.
The proofs of `Kota/DoaDecide.lean` import the Mathlib analysis. A compiled program would need
the native code of all those Mathlib modules, so the Lean interpreter runs this file. It
evaluates the same definitions as the kernel checks.

- `doaDecide_eq`: `doaDecide k m ex cs = authors k m ex cs` for every rational k and m, every
  exclusion list and every change table. So the oracle's DOA authors are the authors of the
  definition on the reals, for every input.
- `signMinusLogs_eq`: `signMinusLogs r ts` is the sign of r − Σ c ln x for every rational r,
  integers c and natural numbers x. The procedure computes rational bounds of each ln x from
  the series −ln(1 − y) = Σ yⁱ⁺¹/(i+1) and its rest bound
  (`Real.abs_log_sub_add_sum_range_le`). It adds terms until the bounds of the value have one
  sign. When r = 0 it also tests Σ c ln x = 0 exactly, on natural numbers.
- `step_eventually`: the procedure stops for every input. For a value other than 0 the bounds
  close in on the value. A value 0 needs r = 0, because e^r is not a rational number for a
  rational r ≠ 0 (`r_eq_zero_of_val_eq_zero`, from the Lindemann theorem
  `Complex.transcendental_exp` of Mathlib).

### Deprecated aliases

`foldRatio` is `tfRatio` and `gdi` is `log2Ratio` (`foldRatio_eq`, `gdi_eq`). So they have the
same properties: scale (`foldRatio_scale`, `gdi_scale`), empty input (`foldRatio_zero_firm`,
`gdi_zero_firm`, `gdi_zero_person`), bounds (`foldRatio_nonneg`) and the reversed subsystem
(`gdi_reversed_iff`).

### Truck Factor

The statements are about `truckRemoved` (the removed holders, in removal order), so they also
hold for `truckFactor`, its length. They hold for every `TruckConfig` (τ, `orphanShare`,
fallback, tie rule) and every exclusion list, unless a hypothesis is named.

- Order (`truckRemoved_perm`, `truckFactor_perm`): a permutation of the files and of the
  holders inside each file (`FilePerm`) does not change the removed holders or their order.
  Hypothesis: holder ids are unique inside each file (a Python dict). The tie rule does not
  make the result depend on an order: the tie key ends with the holder id, so two candidates
  never have equal keys, and `argmax` gives the same holder for every order of the candidates.
  File names do not enter the definition.
- Scale (`truckRemoved_scale`, `truckFactor_scale`): multiplying all units by k > 0
  (`scaleFH`) does not change the removed holders. The expert sets do not change, because
  τ is a share, and the tie by units keeps its order.
- Zero units (`truckRemoved_add_zeros`, `truckFactor_add_zeros`): adding holders with 0 units
  at the end of the holder list of each file (`ZeroAdd`) does not change the removed holders.
  Hypotheses: holder ids are unique inside each file, τ > 0 and `orphanShare` < 1 (KOTA uses
  τ = 1/20 and 1/2). With the order theorem, the place of the new holders in the list does not
  matter. The hypotheses are needed (`truckFactor_add_zeros_needs_hyps`): with
  `orphanShare` = 1, or with τ = 0, a holder with 0 units raises the Truck Factor of
  {f: a 1} from 1 to 2.
- Stop rule (`truckRemoved_stop`): when some file has kept units, at the end more than
  `orphanShare` of the files have no expert left, or every candidate is removed. For
  `orphanShare` < 1 the first case always holds (`truckRemoved_stop_of_lt_one`). `orphE E r`
  is the number of files whose experts are all in `r` (`orphE_eq_countP_all`).
- Greedy minimality (`truckRemoved_prefix`): for every i < Truck Factor, the first i removed
  holders leave at most `orphanShare` of the files with no expert. This is minimality in the
  sense of the greedy order only; it does not say that no other set of fewer holders reaches
  the share.
- No holder is removed twice (`truckRemoved_nodup`).
- Merge has no direction (`truckFactor_no_merge_direction`). The merge of b into a in
  {f: a 1; g: b 1} lowers the Truck Factor from 2 to 1. The merge of d into a in
  {f0: c 3, b 1; f1: b 2, c 2; f2: a 3, d 3} raises it from 2 to 3 (after the merge, a is
  the sole expert of f2, and the loop removes a first). A split is the reverse of a merge, so
  it has no direction either.

The two counterexample theorems are proved by `decide +kernel`: the Lean kernel evaluates the
definitions. This adds no axiom.

## What is not proved

- Truck Factor: zero-unit holders for τ ≤ 0 or `orphanShare` ≥ 1 (false for τ = 0 and for
  `orphanShare` = 1, see above); order when holder ids repeat inside a file (not a case of the
  Python dict); minimality over all sets of holders (the greedy loop does not claim it).
- Truck Factor with given experts (DOA): only the order property is proved, because it is the
  only property that the tests check for this case. Bounds, the stop rule and the scale
  property are not stated for `truckRemovedX`.
- DOA authors: no scale or merge property, because DOA is not a share and the tests check
  none. The zero-change property needs m ≥ 3.293 and a holder with DL > 0 (see above). Each
  hypothesis is needed: with k = m = 0, a developer with no change becomes an author of
  {a: FA 0, DL 1} (`authors_add_zeros_needs_m`); with the KOTA limits, a developer with no
  change becomes an author of {a: FA 0, DL 0}, as both have the top DOA 3.293
  (`authors_add_zeros_needs_change`).
- The Lorenz curve: not defined here.
- The compiled oracle and `OracleDoa.lean`: Lean proves the definitions, not the compiler, the
  interpreter, the input parser or the output printer.

## Trusted base

The Lean kernel (and the external checkers of `lake check --paranoid`), the Mathlib definitions
that the measures use (ℚ, `Multiset.sort`, `Real.log`, `Real.logb`), the Lean compiler for
`kota-oracle`, the Lean interpreter for `OracleDoa.lean`, and, for a comparison with a run,
`scripts/lean_oracle_compare.py` and DuckDB.

## Comparison with a run

```
devenv shell -- kota-lean-build
devenv shell -- uv run --no-sync python scripts/lean_oracle_compare.py \
  --run RUN --oracle formal/.lake/build/bin/kota-oracle --tables tables --tables tables/extra --out OUT.md
```

The script reads the `holders` and `metrics` tables (read-only, pseudonymous ids only) and
reports every difference. Counts must be equal. A KOTA float agrees with the exact value when
the difference is at most 1e-9 of it (absolute below 1). 1e-9 is the default `rel_tol` of
Python `math.isclose` (https://docs.python.org/3/library/math.html#math.isclose). DuckDB runs
with one thread, so the float sums of the CR query add the rows in one order, and the report
repeats from run to run. The tables of a run keep no units or changes per file and holder, so
the script does not compare the Truck Factor and the DOA authors. To compare DOA authors, send
the change table of each file (`group, layer, file, holder, fa, dl`) to `OracleDoa.lean`.
