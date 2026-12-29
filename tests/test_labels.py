"""Label tracing: a judgement word needs an approved limit entry with a method version.

The limits data here is an invented fixture. It is not a limit and no output uses it.
"""

from __future__ import annotations

import base64
import gzip
import json

import pytest

from kota import labels
from kota.site import build as site
from test_site import make_run

FIXTURE_LIMITS = {"limits": [{"label": "Dangerous", "method_version": "fixture-method-0",
                              "approved_by": "fixture-approver@example.org",
                              "approved_on": "2000-01-01"}]}


def _b64gz(text: str) -> str:
    return base64.b64encode(gzip.compress(text.encode(), mtime=0)).decode()


@pytest.mark.parametrize("word", labels.JUDGEMENT_WORDS)
def test_each_word_needs_an_entry(word):
    text = f"<p>The value is {word.upper()} here.</p>"
    assert labels.untraced(text) == {word: 1}


def test_measure_names_are_not_judgement_words():
    text = ("Concentration measures: authorship concentration, contribution concentration, "
            "HHI, effective holders. Dominance and health are not in the list; neither is "
            "concentrate or riskiness. <text dominant-baseline=\"middle\">x</text> "
            "<style>text { dominant-baseline : central; }</style>")
    assert labels.untraced(text) == {}


def test_technical_name_in_prose_is_a_hit():
    assert labels.untraced("The label is dominant-baseline aligned.") == {"dominant": 1}
    assert labels.untraced("<p>Dominant-baseline</p>") == {"dominant": 1}


def test_whole_words_and_spacing():
    assert labels.untraced("unconcentrated, healthyish") == {}
    assert labels.untraced("at\n  RISK") == {"at risk": 1}
    assert labels.untraced("unhealthy") == {"unhealthy": 1}


def test_approved_entry_traces_its_label_only():
    text = "dangerous and risky"
    assert labels.untraced(text, FIXTURE_LIMITS) == {"risky": 1}


@pytest.mark.parametrize("missing", labels.LIMIT_FIELDS)
def test_entry_without_a_field_is_not_approved(missing):
    entry = {k: v for k, v in FIXTURE_LIMITS["limits"][0].items() if k != missing}
    assert labels.untraced("dangerous", {"limits": [entry]}) == {"dangerous": 1}


def test_entry_with_empty_method_version_or_bad_date_is_not_approved():
    base = FIXTURE_LIMITS["limits"][0]
    for bad in ({**base, "method_version": " "}, {**base, "approved_on": "soon"}):
        assert labels.untraced("dangerous", {"limits": [bad]}) == {"dangerous": 1}


def test_limits_file_needs_a_list():
    with pytest.raises(labels.LimitsError):
        labels.approved_labels({"limits": "dangerous"})


def test_gzip_base64_runs_are_decoded_and_scanned():
    run = _b64gz(json.dumps({"ids": [f"{i * 7919:08x}" for i in range(100)], "text": "oligopoly"}))
    assert len(run) >= labels.BASE64_MIN
    assert labels.untraced(f"<script>{run}</script>") == {"oligopoly": 1}


def test_data_uri_base64_runs_and_vendored_text_are_removed():
    noise = "A" * 150 + "/monopoly/" + "B" * 150
    assert len(noise) >= labels.BASE64_MIN
    vendored = "var x = 'dominant captured';"
    page = f"<style>src: url(data:font/woff2;base64,{noise})</style> <script>{vendored}</script>"
    assert labels.untraced(page, vendor=[vendored]) == {}
    assert labels.untraced(vendored) == {"dominant": 1, "captured": 1}


def test_long_path_is_scanned():
    path = "/".join(["drivers", "net", "ethernet"] + ["x" * 20] * 9 + ["risky", "file.c"])
    assert len(path) >= labels.BASE64_MIN and labels._B64.fullmatch(path.replace(".", ""))
    assert labels.untraced(f"<td>{path}</td>") == {"risky": 1}
    run = "A" * 150 + "/oligopoly/" + "B" * 150
    assert labels.untraced(f"<pre>{run}</pre>") == {"oligopoly": 1}


def test_cli_status(tmp_path, capsys):
    out = tmp_path / "page.md"
    out.write_text("The subsystem is dangerous.")
    assert labels.main([str(out)]) == 1
    lim = tmp_path / "limits.json"
    lim.write_text(json.dumps(FIXTURE_LIMITS))
    assert labels.main([str(out), "--limits", str(lim)]) == 0
    lim.write_text("{}")
    assert labels.main([str(out), "--limits", str(lim)]) == 2
    assert "no approved limit entry" in capsys.readouterr().out


def test_built_site_has_no_judgement_word(tmp_path):
    make_run(tmp_path / "runs")
    out = tmp_path / "site" / "x.html"
    site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
    html = out.read_text()
    vendor = labels.vendor_texts(labels.DEFAULT_VENDOR)
    assert all((labels.DEFAULT_VENDOR / f).read_text() in html for f in site.VENDOR_FILES)
    texts = labels.scan_texts(html, vendor)
    assert len(texts) > 1, "the bundle was not decoded"
    assert labels.untraced(html, None, vendor) == {}
    assert labels.main([str(out)]) == 0
