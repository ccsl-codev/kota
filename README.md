# KOTA

KOTA (kNowledge Overhaul and Total Authorship) measures code ownership concentration in each
subsystem of the Linux kernel, at the person layer (truck factor family) and at the firm layer
(elephant factor family), for each upstream release.

## Test

```sh
uv run --python 3.12 pytest
```

Run uv with no `LD_LIBRARY_PATH` set.

With devenv: `devenv shell -- kota-test`.

## Correctness checks

- Property and metamorphic tests (`tests/test_metric_properties.py`, with Hypothesis): for each
  measure of `kota/metrics`, the order of holders and files does not change the result, a scale
  of all units keeps the share-based measures, a merge of two holders moves a measure only in the
  direction of its definition, holders with zero units change no share-based measure, and empty
  input gives a defined result. The tests are derandomized, so each run checks the same examples.
- Label tracing (`kota/labels.py`, `tests/test_labels.py`): KOTA makes no judgement of its own.
  `python -m kota.labels OUTPUT... [--limits FILE]` fails when an output holds a judgement word
  (the list is `kota.labels.JUDGEMENT_WORDS`) that has no approved entry in a limits file. An
  entry names the label, the method version, who approved it and the date. KOTA has no limits
  file; only the author of a study supplies one. The scan decodes the embedded bundles of the
  explorer and leaves out vendored libraries.
- Determinism (`tests/test_determinism.py`): the same tables give the same bytes twice, for the
  measure tables and for the explorer, also in new processes with other hash seeds and with the
  rows of each table in reverse order. Set `KOTA_SOURCE_DATE_EPOCH` (seconds since 1970, UTC) to
  fix the build time of the explorer; without it, the explorer records the real build time and
  only the build time differs. The build does not read `SOURCE_DATE_EPOCH`, because
  `devenv shell` always sets it to 1980-01-01.
- Mutation testing of `kota/metrics` (mutmut, configured in `pyproject.toml`):
  `devenv shell -- kota-mutate` runs at most 2 workers (`KOTA_MUTATE_CHILDREN`) and reports the
  score (killed and timed-out mutants over the tested mutants). The run fails when the score is
  below `min_score` in `[tool.kota.mutation]`: 0.80, the Stryker default `thresholds.high`
  (https://stryker-mutator.io/docs/stryker-js/configuration/), approved by the author.

## Privacy

Outputs use pseudonymous person ids only. No output, test or log shows a person's name.

## License

Apache License 2.0. See [LICENSE](LICENSE).
