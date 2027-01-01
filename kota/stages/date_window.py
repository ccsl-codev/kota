"""Measure the contribution values of a published run again in a date window, without touching
``tables/``.

    python -m kota.stages.date_window v7.3 --window 2021-01-01..2023-01-01 [--filter code]

The window is ``<start>..<end>`` of ``kota.datewindow``: start < author time <= end, an empty
side is open. For each history attribution (``history-token-lineages`` and
``history-commits``; default both) and affiliation of the run config, the measure stage runs on
the units inside the window, on every published rule and every rule of ``tables/extra/`` (or the
rules of ``--rule``), and writes under ``runs/<tag>/measure-extra/date-window-<window>[-<filter>]/
<attribution>/<identity>/<affiliation>/``. The parts are merged into ``tables/extra/``
(``extra_rule.merge``); there every row then has a ``date_window`` column, ``all`` for the rows
of the whole history. The subsystems of each path are those of the main tables
(``Runner.history_subsystems``, on every unit of the history), so a window changes the counted
units only. The surviving-code values get no window: they count one snapshot at the tag.
"""

from __future__ import annotations

import argparse
import json
import time

from kota.datewindow import date_window
from kota.filetypes import unit_filter
from kota.sources.token_history import HISTORY_ATTRIBUTIONS


def part_name(window: str, filter_name: str) -> str:
    return f"date-window-{window}" + ("" if filter_name == "all" else f"-{filter_name}")


def main(argv: list[str] | None = None) -> int:
    from kota import cost
    from kota.runner import Runner, load_config
    from kota.stages.extra_rule import build_adapter, merge
    from kota.stages.measure import measure
    from kota.stages.unit_filter import extra_rules

    ap = argparse.ArgumentParser(prog="python -m kota.stages.date_window", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tag")
    ap.add_argument("--window", required=True)
    ap.add_argument("--filter", default="all")
    ap.add_argument("--attribution", action="append", dest="attributions", choices=HISTORY_ATTRIBUTIONS)
    ap.add_argument("--affiliation", action="append", dest="affiliations")
    ap.add_argument("--rule", action="append", dest="rules")
    ap.add_argument("--memory-limit", default="1500MB")
    ap.add_argument("--min-available-gb", type=float, default=6.0)
    ap.add_argument("--merge-only", action="store_true")
    args = ap.parse_args(argv)
    try:
        window = date_window(args.window)
        uf = unit_filter(args.filter)
    except ValueError as e:
        ap.error(str(e))
    if window is None:
        ap.error("the whole history ('all') is in the published tables; name a window '<start>..<end>'")

    config = load_config()
    config["memory_limit"] = args.memory_limit
    runner = Runner(args.tag, config)
    name = part_name(window.name, args.filter)
    if not args.merge_only:
        identity_name = config["identities"][0] if isinstance(config.get("identities"), list) else "cregit-unify"
        published = runner._subsystems_for(identity_name)
        names = {a.name for a in published}
        adapters = published + [build_adapter(r, runner.dir, args.memory_limit)
                                for r in extra_rules(runner.dir, args.memory_limit) if r not in names]
        if args.rules:
            unknown = sorted(set(args.rules) - {a.name for a in adapters})
            if unknown:
                ap.error(f"unknown rules {unknown}")
            adapters = [a for a in adapters if a.name in args.rules]
        print(json.dumps({"window": window.name, "filter": args.filter, "rules": [a.name for a in adapters]}),
              flush=True)
        identity = None
        for attr in args.attributions or list(HISTORY_ATTRIBUTIONS):
            for aff in args.affiliations or list(config["affiliations"]):
                while (avail := runner.system.mem_available_gb()) < args.min_available_gb:
                    print(f"MemAvailable {avail:.1f} GB < {args.min_available_gb} GB, waiting 300 s", flush=True)
                    time.sleep(300)
                identity = identity or runner._identity(identity_name)
                out = runner.dir / "measure-extra" / name / attr / identity_name / aff
                settings = {"memory_limit": args.memory_limit, "tie_break": config["tie_break"],
                            "date_window": window.name, "unit_filter": args.filter,
                            "rules": [a.name for a in adapters]}
                with cost.measure(runner.dir / "measure-extra" / "cost", args.tag,
                                  f"measure.{name}.{attr}.{identity_name}.{aff}", settings, out_dir=out) as row:
                    measure(runner._units_path(attr), release=args.tag, attribution=attr,
                            subsystems=runner.history_subsystems(attr, adapters),
                            identity=identity, affiliation=runner._affiliation(aff), out_dir=out,
                            memory_limit=args.memory_limit, tie_break=config["tie_break"], unit_filter=uf,
                            date_window=window)
                print(json.dumps({"step": f"{attr}.{aff}", "wall_s": row.get("wall_s"), "out": str(out)}), flush=True)
    print(json.dumps({"merged": merge(runner.dir, name, args.memory_limit)}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
