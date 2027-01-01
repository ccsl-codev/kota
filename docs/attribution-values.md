# Attribution values

The attribution value of a run sets what one unit is. The config key is `attributions`
(`kota/runner.py`). Every value gives a units table with the same columns, and the measure
stage (`kota/stages/measure.py`) computes every measure from it with the same code.

## Values

| Value | Concept | One unit |
| --- | --- | --- |
| `cregit-tokens` | Authorship concentration (surviving code at the tag) | One token alive at the tag, credited to the commit that added it (cregit) |
| `git-blame-lines-c100` | Authorship concentration (surviving code at the tag) | One line alive at the tag, credited by `git blame -C100` |
| `git-blame-lines-plain` | Authorship concentration (surviving code at the tag) | One line alive at the tag, credited by plain `git blame` |
| `history-token-lineages` | Contribution concentration (activity) | One token lineage of the token history, alive or deleted, credited to the commit of its first birth. A token and its moves count once |
| `history-commits` | Contribution concentration (activity) | One file change: a pair of a file and a commit that added or removed at least one token of the file (moves too) |

Authorship concentration counts the code that survives at the tag. Contribution concentration
counts activity: deleted code counts the same as surviving code. A holder has at least 1 unit.

The two history values count all activity up to the tag (date window: the whole history up to
the tag). This is the default.

## Date windows

`python -m kota.stages.date_window <tag> --window <start>..<end> [--filter code]` measures the two
history values again with only the units inside the window (`kota/datewindow.py`):

- A unit counts when its author time `t` is in start < t <= end: the start is out and the end is
  in, as for the age slices (`kota/stages/ages.py`). Two windows that share an end count a unit
  on that end once.
- Each end is `YYYY-MM-DD` (00:00:00 of that day) or `YYYY-MM-DDTHH:MM:SS`. An empty side is
  open (`..2020-01-01`, `2020-01-01..`). A window with start >= end is refused.
- A unit with no author time counts in no window. The whole history (`all`) counts every unit.
- The subsystems of each file are those of the whole history, so a window changes the counted
  units only.
- The rows go to `tables/extra/` with a `date_window` column (`all` for the whole history). The
  explorer puts them under the keys that end in `@<window>`, with no firm units, no person or firm
  curves and no expert-rule sweep (page size), and lets the reader select the window.
- The surviving-code values get no date window: they count one snapshot at the tag. The measure
  stage refuses a window for them.

KOTA has no preset window. The windows of a run are the ones that the stage was run with.

## Sources of the history values

- `history-token-lineages`: the lineage parts of `python -m kota.stages.history_measures`
  (`runs/<tag>/history-views/alltime/lineages/part-*.parquet`) and the commits table
  (`history/<tag>/commits.parquet`). Code: `kota.sources.token_history.write_lineage_units`.
  The path of a lineage is the path of its alive token, or the last path of a deleted lineage.
- `history-commits`: the token history in moves mode (`history/<tag>/replay/history-moves.parquet`)
  and the commits table. Code: `kota.sources.token_history.write_commit_units`. The ICSME content
  rule applies, and only tokens that reached the mainline count, as for the lineages.

Both units tables add the column `at_tag`: true when the path holds a token that is alive at the
tag. The two values are in the default config (`attributions`). Run the history stages first:
without their output the units step stops with an error that names the missing input.

## Subsystems of deleted files

A file that does not exist at the tag has no subsystem of its own. For the history values, the
measure step uses `kota.stages.history_measures.HistoryPathAdapter`: a path that exists at the
tag gets the subsystems of the rule; any other path gets the subsystems of its nearest parent
folder that holds existing paths (the subsystem set that most of those paths have); a path with
no such folder is in the subsystem `(deleted path)`. This is the rule of the all-time view.

The same rule applies to every measure of the history values: the measure step of the runner,
the extra subsystem rules (`python -m kota.stages.extra_rule`) and the unit filters
(`python -m kota.stages.unit_filter`). All three take the rules from
`Runner.history_subsystems`. So a deleted file has the same subsystems in `tables/` and in
`tables/extra/`. The unit filter `code` takes the type of a path from its name only
(`kota.filetypes`), so a deleted file has a type too.

## Which measures apply

| Measure | Surviving-code values | `history-token-lineages` | `history-commits` |
| --- | --- | --- | --- |
| HHI, effective holders, Gini, Lorenz curve, CR1/CR4/CR10 | Yes | Yes | Yes |
| Pony Factor, Elephant Factor, major and minor owners, owner densities | Yes | Yes | Yes |
| Firm coverage (firm units / all units) | Yes | Yes | Yes |
| Truck Factor, share rule (τ of the units of each file) | Yes | Yes: files include deleted files | Yes: the commits of each file; files include deleted files |
| Truck Factor, DOA rule (`doa-avelino-2016`) | Yes | No | No |
| Extra subsystem rules and the unit filter `code` (`tables/extra/`) | Yes | Yes | Yes |
| Expert-rule sweep (`scripts/sweep.py`: several τ and the DOA rule) | Yes | No | No |
| Age slices, heat tree, type mix | `cregit-tokens` only | No | No |
| Survival ratio per holder (alive / added token lineages) | No: no contributed count in the same unit | In the all-time view only (`contribution`) | No: a file change does not survive |

The DOA rule does not apply to the history values: its history covers the files of the tag only,
so a deleted file would have no expert. `measure` raises an error for that pair, and
`scripts/sweep.py` refuses the history values. The site states that these rows are absent. The truck
factor of a history value counts deleted files in the files that can become orphan files.

For `history-commits`, a commit that changes n files counts n times, and the sum over a
subsystem counts file changes, not distinct commits. The files table column `commits` gives the
distinct commits of each file.

## Survival ratio per holder

The survival ratio of a holder is its surviving units / its contributed units. The numerator and
the denominator must count the same unit. KOTA uses the two integer columns of the all-time
`contribution` table (`kota.stages.history_measures`): `alive` (token lineages of the holder that
are alive at the tag) / `added` (all token lineages of the holder). Both come from the same
lineages with the same credit (first birth), so `alive <= added` and the ratio is from 0 to 1.
A holder with 0 units added has no ratio (none, not 0 and not infinite).

Other pairs are not used:

- `cregit-tokens` / `history-token-lineages`: both count tokens, but cregit credits a token in
  another way than the lineage credit (first birth through moves). So a holder can have more
  cregit tokens than lineages, or cregit tokens and no lineage.
- The two blame values count lines. No contributed value counts lines, so they have no ratio.
- `history-commits` counts file changes. A file change does not survive, so it has no ratio.

The explorer (`kota/site/alltime.py`, `surv`) keeps the two integers for the `SURVIVAL_HOLDERS`
holders of each layer with the most tokens added, per subsystem for the affiliations of
`DETAIL_AFFS` and for the kernel row of the others (page size), and shows the ratio on the
Subsystem page. Its decimal is for display only. A ratio that is not exactly 0 or 1 never shows
as 0.000 or 1.000: it shows as `< 0.001` or `> 0.999`, and two integer comparisons decide this.

## Tests

`tests/test_history_measures.py` (the measures of `history-token-lineages` equal the all-time
measures of the history stage; the file changes of `history-commits` on a fixture; the measures
on them), `tests/test_history_attribution_properties.py` (property tests against a direct
oracle, and the order and chunk invariance), `tests/test_runner.py` (the runner steps end to
end) and `tests/test_site.py` (the page shows both values and the concept of each value).
