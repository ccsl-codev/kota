# Exact arithmetic in the measures

This list names every comparison in `kota/` of a float sum, share, ratio, score or
cumulative value with a limit. It also names the counts that come from a float sum. Each entry
says what the code was, what it is now, or why it stays.

## The rule

A measure compares integer units or counts. A limit `n / d` (for example 1/2 or 1/20) is
tested as `count * d` against `n * total`. No float sum and no float share takes part in the
test. `kota.metrics.exact.ratio` gives `(n, d)` for a limit. It reads an int or a `Fraction`
as it is. It reads a float as its shortest decimal (`repr`), so `0.05` is 1/20 and `0.7` is
7/10. The binary value of the float is not used. The site can still show shares as decimals.

A score with a logarithm (DOA) is a rational `A` minus `c ln(a)`, with rational `c` and `a`.
A limit test on it is the sign of `r - sum(c_i ln(x_i))` for rationals `r`, `c_i`, `x_i`.
`kota.metrics.exact.sign_minus_logs` gives this sign exactly. The value is 0 only if `r` is 0
and the product of `x_i^(c_i D)` is 1 (`D` is the common denominator of the `c_i`): else the
sum of the logarithms is the logarithm of a rational other than 1 divided by `D`, which is
not rational (Hermite-Lindemann). The helper tests that case on integers, over a coprime base
of the numerators and denominators. In every other case it computes integer bounds on each
`ln(x_i) * 2^bits` (from the series of `atanh`, with a bound on the rest), and doubles `bits`
until the bounds of the value have the same sign.

## Comparisons that are now exact

| Place | Was | Is now | Effect on results |
| --- | --- | --- | --- |
| `kota/metrics/owners.py:68`, `major_owners` | Float shares `kept[h] / total` added in `acc`, then `acc > 0.5` (strict) or `acc >= 0.5` | Integer `cum` of the units, then `cum * d > n * total` or `cum * d >= n * total`, with `n / d` = `MAJOR_SHARE` = 1/2 | Changes a row when the top holders hold exactly 1/2 and the float sum passes or misses 0.5 by a rounding error. Also used by `owner_counts`, `minor_owners`, `owner_density`, `summary`. |
| `kota/metrics/doa.py`, `authors` | Float DOA scores `s`, the float maximum `top`, then `top <= 0`, `s / top > k` and `s >= m` | Each score is `(A, a)` with the rational `A = 3293/1000 + 1098/1000 FA + 164/1000 DL` and the integer `a = 1 + AC`. The maximum, `top > 0`, `s > k top` and `s >= m` are signs from `sign_minus_logs`, with `k` and `m` from `ratio` | Changes the authors when the float score or ratio is on the wrong side of the limit by a rounding error. Example: FA 0, DL 62, AC 57110691746429 gives the float DOA 3.293000000000001, but the DOA is 3.29299999999999941..., below `m` = 3.293. The float `doa` stays the value for display. |
| `kota/metrics/core.py:90`, `file_experts` | `c / total >= threshold` | `c * d >= n * total`, with `n / d` = τ | Same result for every file with fewer than about 2^50 units. Exact beyond that. |
| `kota/metrics/core.py:142`, `truck_factor` | `len(orphaned) <= orphan_share * n_files` | `len(orphaned) * d <= n * n_files`, with `n / d` = `orphan_share` | Same result for the default 1/2. Changes the Truck Factor for some other limits: 0.7 of 90 files is 62.99999999999999 as a float, so 63 orphaned files stopped the loop one step early. |
| `kota/metrics/core.py:181`, `elephant_factor` | `cum >= share * total` (float product) | `cum * d >= n * total`, with `n / d` = `share` | Same result for integer units below 2^53. Exact beyond that. The Pony Factor is the person-layer Elephant Factor, so it is exact too. `patchflow._conc` and `trailers._concentration` call this function. |
| `kota/stages/tree_names.py:116`, `name_trees` | `count / len(files) >= MIN_SHARE` | `count * d >= n * len(files)`, with `n / d` = `MIN_SHARE` = 1/20 | Same result for every practical tree size. A `Fraction` limit (for example 1/3) is now exact. The `share` column stays a rounded float for display. |
| `kota/stages/orgs.py:249`, `subsystems_<rule>` of `org_summary` | SQL `share >= 0.05`, where `share` is a DOUBLE of `tokens / sum(tokens)` | SQL `sub_tokens > 0 AND tokens * d >= n * sub_tokens`, on BIGINT tokens and their subsystem sum | Same result at practical sizes. The test no longer reads the DOUBLE share. |
| `kota/site/app.js:341`, `selectionAgg` (site Elephant Factor of a selection) | Float shares `u / tot` added in `half`, stop at `half >= 0.5` | Integer `cum` of the firm units, stop at `2 * cum >= tot` | Changes the count when the top firms hold exactly 1/2 and the float sum stays below 0.5. Example: units 36, 23, 22, 22, 21, 17, 12, 6, 3 gave 4, now 3, as `elephant_factor` gives. |
| `kota/metrics/position.py`, `positions` (rank and percentile of a subsystem among the subsystems of its rule, `rk_*` columns of `kota/site/build.py`) | New | Values are ints or `Fraction`s; a float raises `TypeError`. HHI, effective holders, Gini and CR-k come from integer unit sums of the holder table (`exact_values`), not from the stored floats. Ties are exact equality. `intRanks` in `kota/site/app.js` ranks the integer truck factor of another expert rule the same way | The site shows the rank, the tie size and the percentile `(lower + equal / 2) / n`; the percentile is rounded for display only. |
| `kota/site/build.py`, `exact_measures` (`rk_coverage`) | New | Firm coverage as the `Fraction` firm units kept / all firm units, from the integer columns of the measure table, not from the stored `coverage` | Same rank and tie rules as above. |
| `kota/site/alltime.py`, `exact_sums` and `exact_row` (`rk_*` columns of the all-time rows) | New | HHI, effective holders and Gini of the all-time and surviving tokens from HUGEINT sums of `contribution` (holders with at least 1 token, firm layer without the non-firms); truck factor, Pony Factor, Elephant Factor and holders as integers; the ratio and the log2 ratio as the `Fraction` person-TF / firm-TF | The History page and the subsystem page show the rank of each subsystem among all subsystems of the rule with an all-time row. |
| `kota/site/alltime.py`, `fate_share` (`rk_*` columns of the fate rows) | New | Each fate share as the `Fraction` of two BIGINT token counts of `fate` (alive, same firm, other firm, non-firm, no remover / tokens added) | The subsystem page shows the rank of each fate share among all subsystems of the rule with a row of the same layer and group. |
| `kota/site/build.py`, `flow_exact` and `flow_ranks` (`rk_*` columns of the patch flow `authority` rows) | New | Top share as the `Fraction` largest kept owner patches / `holder_patches`; HHI as the `Fraction` sum of the squared kept owner patches / `holder_patches`^2 and effective holders as its inverse, only when the kept owners of `owner_shares` (50 owners at most) sum to `holder_patches` | The ranks are computed before the build drops `owner_shares` (it holds person ids). A row where the list stops at 50 owners has no HHI and no effective-holders rank. |
| `kota/site/app.js`, `exactPositions` (positions computed in the page) | New | A value is an integer or a fraction `[numerator, denominator]` of integers; the order compares `BigInt` cross products; a float raises `TypeError`. Used for the ratio and the log2 ratio, the truck factors of the expert-rule sweep, the age slices (truck factors, Pony Factor, firm coverage as units kept / all firm units), the yearly share of the top firm (top firm commits / firm commits), the trailers (persons and firms with 50%), the self-review share (same firm / firm pairs), the patch flow rows (patches, trees, truck factor, Elephant Factor, holders, top tree share as top tree patches / patches) and the folder PF of the tree tables | Values that the run tables hold as decimals only (for example the share of the largest firm of a slice, the trailer top share, the patch flow same-firm share) get no position; the page says so. |

## Comparisons that were already exact (kept)

| Place | What it is | Reason |
| --- | --- | --- |
| `kota/stages/tree.py:68`, `_layer_sql` (tree Pony Factor) | `2 * coalesce(before, 0) < total` on BIGINT sums | Integer test, as in the Elephant Factor. |
| `kota/stages/tree.py:38`, `pf_class` and `_class_sql` | Class of an integer Pony Factor | Integer comparisons. |
| `kota/adapters/subsystem.py` (adaptive rules) | Units against `min_units`, `max_units`, `hard_max_units` | Integer comparisons. |
| `kota/adapters/identity.py`, `PiloneAlias2026._resolve_key` | `20 * min(...) < 7 * (...)` prefilter | Integer comparison. |
| `kota/site/app.js:168`, `:247` | `reversed` is `p_tf < f_tf` | Integer comparison. |

## Comparisons that stay floats (kept, with reason)

| Place | What it is | Reason |
| --- | --- | --- |
| `kota/adapters/identity.py`, `PiloneAlias2026._merges` | Levenshtein ratio `>= 0.9`, `>= 0.7`, Jaro-Winkler `> 0.9` | Not a measure. The alias rule replicates the float results of the python-Levenshtein library that the reference code uses. An exact test can merge other aliases than the reference. The identity `pilone-alias-2026-exact` (`PiloneAlias2026Exact`) makes the same tests with Fractions and lists the compared pairs where a float test gives another result. |
| `kota/adapters/identity.py`, `jaro_winkler` | `sim > 0.7` inside Jaro-Winkler | Same reason: part of the replicated library function. A Jaro of exactly 7/10 can be the float `0.7000000000000001`, so the float function adds the prefix. `jaro_winkler_exact` compares the Fraction with 7/10. |
| `kota/site/build.py:227` | `abs(coalesce(tau, 0.05) - 0.05) < 1e-9` | Not a measure limit. It selects the stored rows of the default τ. The stored τ is `float(0.05)`, so the test finds exactly those rows. |
| `kota/site/flowview.py:147`, `_author_firms` | `round(share * patches)` | Fallback for old tables that hold only a DOUBLE share. `round` gives back the integer count, as the float error is far below 0.5 for any patch count below 2^50. Newer tables hold the integer counts, and the code reads them first. |
| `kota/site/app.js:1131`, `lorenzChart` | `x < 1 - z` | Chart zoom cut of display points. Not a measure. |
| `kota/site/pfview.js:179` | `pct > 55` | Colour of a chart node. Not a measure. |
| `kota/stages/*` (`mem_available_gb() < min_available_gb`), `kota/stages/blame.py:188-190` | Memory and time guards | Not measures. |
| `kota/adapters/adaptive_report.py:73`, `quantile` | Index `int(q * (len(s) - 1) + 0.5)` | Not a limit test. It picks a quantile of the subsystem sizes for a report. For q in {0.1, 0.25, 0.5, 0.75, 0.9} and at most 100000 sizes, the index is the one that exact arithmetic gives. |
| `scripts/mutation_score.py:60` | Mutation score `s < m` | Outside `kota/`. Not a measure. |

## Displayed shares (kept as floats)

These values are shares that the tables and the site show. No limit test reads them:
`share`, `share_firm`, `top_share`, `top1_share`, `top_firm_share`, `person_top_share`,
`firm_top_share`, `subsystem_share`, `coverage`, `hhi`, `effective_holders`, `gini`, the
Lorenz curve, `major_density`, `minor_density`, CR1, CR4 and CR10 (`kota/site/build.py:311`),
the history shares (`deleted_share`, `alive_share`, `same_firm_share` and others), the
trailer shares, the release shares and `in_band_units` of `adaptive_report`.
