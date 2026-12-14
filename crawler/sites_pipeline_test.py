#!/usr/bin/env python3
"""python3 crawler/sites_pipeline_test.py

Needs: pip install -r requirements.txt

build_sites.py writes every configured country (including 0 sites), and
merge_shards.py publishes every time-zone group when a country file is missing,
empty, or freshly generated.
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from build_sites import COUNTRIES, build, configured_countries  # noqa: E402
from merge_shards import country_list, load_country_sites  # noqa: E402
from run_shard import ORDER, countries_for_run, order_countries  # noqa: E402
from tzgroups import GROUP_ORDER, GROUPS, countries_of  # noqa: E402

EXPECTED = {
    "FR", "US", "GB", "CA", "CH", "DE", "BE", "AU", "BR", "CI", "CM", "CD", "SN", "BJ", "TG", "BF", "MG",
    "IT", "NL", "PT", "IE", "LU", "GN", "ES", "ZA", "AR", "CO", "KR", "NZ", "SG", "PH",
}


def run(cmd, cwd=ROOT):
    proc = subprocess.run(cmd, cwd=cwd, text=True, capture_output=True)
    assert proc.returncode == 0, proc.stderr or proc.stdout
    return proc


def merge(group, sites_dir, shards_dir, shards):
    out = tempfile.mkdtemp(prefix="merged-")
    proc = run([
        sys.executable, os.path.join(ROOT, "crawler", "merge_shards.py"),
        "--group", group, "--sites-dir", sites_dir, "--shards-dir", shards_dir,
        "--shards", str(shards), "--out", out, "--run-url", "test",
    ])
    summary = json.load(open(os.path.join(out, "summary.json"), encoding="utf-8"))
    return summary, out, proc.stderr


def test_country_sets():
    assert configured_countries() == COUNTRIES
    assert set(COUNTRIES) == EXPECTED
    assert len(COUNTRIES) == len(EXPECTED)
    grouped = []
    for group in GROUP_ORDER:
        for cc in countries_of(group):
            if cc not in grouped:
                grouped.append(cc)
    assert COUNTRIES == grouped
    assert len(GROUPS) == 10
    for group in GROUPS:
        assert countries_for_run(group) == [cc for cc in ORDER if cc in set(countries_of(group))]
        assert set(country_list(group)) == set(countries_of(group))
    assert countries_for_run("")[-1] == "US"
    assert set(countries_for_run("")) == EXPECTED
    # A country added to a group but not yet listed in ORDER is still crawled, before US.
    assert order_countries(["FR", "US", "ZZ"]) == ["FR", "ZZ", "US"]
    assert order_countries(["KR"]) == ["KR"]


def test_committed_files_cover_every_country():
    for cc in COUNTRIES:
        path = os.path.join(ROOT, "sites", f"{cc}.json")
        assert os.path.isfile(path), cc
        data = json.load(open(path, encoding="utf-8"))
        assert isinstance(data, list), cc


def test_build_writes_every_country_including_empty():
    src = tempfile.mkdtemp(prefix="osm-")
    out = tempfile.mkdtemp(prefix="sites-")
    optout = os.path.join(out, "optout.json")
    json.dump({"churchIds": [], "slugs": [], "hosts": ["opted.example.org"]}, open(optout, "w"))
    shard = {
        "kr1": {
            "id": "kr1", "slug": "seoul-bible", "name": "Seoul Bible Church",
            "website": "https://seoul-bible.example.org", "cc": "KR",
            "region": "Seoul", "city": "Seoul", "lat": 37.57, "lng": 126.98,
        },
        "nz-out": {
            "id": "nz-out", "slug": "opted-nz", "name": "Opted Fellowship",
            "website": "https://www.opted.example.org", "cc": "NZ", "city": "Auckland",
        },
        "sg-noweb": {
            "id": "sg-noweb", "slug": "no-web", "name": "No Website Chapel", "cc": "SG", "website": "",
        },
        "it-mail": {
            "id": "it-mail", "slug": "mail", "name": "Mail Chapel", "cc": "IT", "website": "pastor@example.org",
        },
        "co-hid": {
            "id": "co-hid", "slug": "hidden", "name": "Hidden Church", "cc": "CO", "hid": True,
            "website": "https://hidden.example.org",
        },
        "ar-cath": {
            "id": "ar-cath", "slug": "paroisse", "name": "Paroisse Saint Pierre", "cc": "AR",
            "den": "catholic", "website": "https://paroisse.example.org",
        },
        "nl1": {
            "id": "nl1", "slug": "amsterdam-bible", "name": "Amsterdam Bible Church",
            "website": "https://amsterdam-bible.example.org", "cc": "NL", "city": "Amsterdam",
            "lat": 52.37, "lng": 4.9,
        },
        "xx": {
            "id": "xx", "slug": "other", "name": "Other Bible Church", "cc": "XX",
            "website": "https://other.example.org",
        },
    }
    json.dump(shard, open(os.path.join(src, "0.json"), "w"))
    # An empty shard directory still has to emit a file per country.
    empty_out = tempfile.mkdtemp(prefix="sites-empty-")
    empty = build(tempfile.mkdtemp(prefix="osm-empty-"), empty_out, optout)
    assert empty["total"] == 0
    assert set(empty["sites"]) == EXPECTED
    for cc in EXPECTED:
        assert json.load(open(os.path.join(empty_out, f"{cc}.json"), encoding="utf-8")) == []

    summary = build(src, out, optout)
    assert summary["sites"]["KR"] == 1
    assert summary["sites"]["NL"] == 1
    assert summary["sites"]["NZ"] == 0
    assert summary["sites"]["SG"] == 0
    assert summary["sites"]["IT"] == 0
    assert summary["sites"]["CO"] == 0
    assert summary["sites"]["AR"] == 0
    assert "XX" not in summary["sites"]
    assert summary["skipped"].get("optout") == 1
    assert summary["skipped"].get("not-a-website") == 1
    assert summary["skipped"].get("non-evangelical") == 1
    kr = json.load(open(os.path.join(out, "KR.json"), encoding="utf-8"))
    assert kr == [{
        "id": "kr1", "slug": "seoul-bible", "name": "Seoul Bible Church",
        "website": "https://seoul-bible.example.org", "cc": "KR",
        "region": "Seoul", "city": "Seoul", "lat": 37.57, "lng": 126.98,
    }]
    # CLI path used by refresh-sites: positional shard dir, files land in --out.
    cli_out = tempfile.mkdtemp(prefix="sites-cli-")
    run([sys.executable, os.path.join(ROOT, "crawler", "build_sites.py"), src, "--out", cli_out, "--optout", optout])
    assert json.load(open(os.path.join(cli_out, "KR.json"), encoding="utf-8"))[0]["id"] == "kr1"
    assert os.path.isfile(os.path.join(cli_out, "GN.json"))
    return out


def test_merge_missing_empty_and_generated(generated_sites):
    # Missing files: every group still publishes one document per country.
    for group, meta in GROUPS.items():
        sites = tempfile.mkdtemp(prefix=f"missing-{group}-")
        shards = tempfile.mkdtemp(prefix=f"shards-{group}-")
        summary, out, err = merge(group, sites, shards, meta["shards"])
        assert summary["group"] == group
        assert set(summary["countries"]) == set(countries_of(group))
        first = countries_of(group)[0]
        assert set(summary["countries"][first]["shardsMissing"]) == set(range(meta["shards"]))
        for cc in countries_of(group):
            info = summary["countries"][cc]
            assert info["sites"] == 0 and info["events"] == 0, (group, cc, info)
            doc = json.load(open(os.path.join(out, f"{cc}.json"), encoding="utf-8"))
            assert doc["country"] == cc and doc["events"] == [] and doc["siteIds"] == []
        assert "missing" in err
        shutil.rmtree(out)

    # Empty list, invalid JSON, and a non-list are 0 sites, not a crash.
    sites = tempfile.mkdtemp(prefix="odd-")
    open(os.path.join(sites, "KR.json"), "w").write("[]\n")
    open(os.path.join(sites, "NZ.json"), "w").write("{")
    open(os.path.join(sites, "AU.json"), "w").write("{}\n")
    open(os.path.join(sites, "SG.json"), "w").write("[]\n")
    open(os.path.join(sites, "AR.json"), "w").write("[]\n")
    open(os.path.join(sites, "BR.json"), "w").write("[]\n")
    assert load_country_sites(sites, "KR") == []
    err_buf = io.StringIO()
    with contextlib.redirect_stderr(err_buf):
        assert load_country_sites(sites, "NOPE") == []
    assert "missing" in err_buf.getvalue()
    for group in ("kr", "nz", "au-e", "au-w", "br"):
        summary, out, err = merge(group, sites, tempfile.mkdtemp(), GROUPS[group]["shards"])
        for cc, info in summary["countries"].items():
            assert info["sites"] == 0 and info["events"] == 0, (group, cc)
        shutil.rmtree(out)
    # au-e reads AU.json (`{}`) on its own merge; check that warning explicitly.
    _, _, au_err = merge("au-e", sites, tempfile.mkdtemp(), 1)
    assert "not a list" in au_err
    _, _, nz_err = merge("nz", sites, tempfile.mkdtemp(), 1)
    assert "could not be read" in nz_err

    # Freshly generated lists: the owning shard's event is kept, another group's event is not.
    shards = tempfile.mkdtemp(prefix="shard-kr-")
    folder = os.path.join(shards, "shard-kr-0")
    os.makedirs(os.path.join(folder, "out"))
    os.makedirs(os.path.join(folder, "log"))
    json.dump({
        "shard": 0,
        "countries": {"KR": {"sitesAttempted": 1, "sitesFinished": 1, "seconds": 1.2, "status": {"ok": 1}}},
    }, open(os.path.join(folder, "summary.json"), "w"))
    json.dump({"events": [
        {"id": "ev-kr", "churchId": "kr1", "date": "2026-12-20", "title": "Service", "start": "10:00"},
        {"id": "ev-other", "churchId": "not-in-list", "date": "2026-12-20", "title": "Other", "start": "11:00"},
        {"id": "ev-us", "churchId": "us-church", "date": "2026-12-20", "title": "US", "start": "09:00"},
    ]}, open(os.path.join(folder, "out", "KR.json"), "w"))
    json.dump([{"id": "kr1", "status": "ok"}], open(os.path.join(folder, "log", "KR.json"), "w"))
    summary, out, err = merge("kr", generated_sites, shards, 1)
    assert "missing" not in err
    assert summary["countries"]["KR"]["sites"] == 1
    assert summary["countries"]["KR"]["events"] == 1
    assert summary["countries"]["KR"]["sitesReadOk"] == 1
    doc = json.load(open(os.path.join(out, "KR.json"), encoding="utf-8"))
    assert [ev["id"] for ev in doc["events"]] == ["ev-kr"]
    assert doc["siteIds"] == ["kr1"]
    assert doc["readIds"] == ["kr1"]
    # The same generated directory publishes the other groups without crashing.
    for group, meta in GROUPS.items():
        summary, group_out, _ = merge(group, generated_sites, tempfile.mkdtemp(), meta["shards"])
        assert set(summary["countries"]) == set(countries_of(group))
        shutil.rmtree(group_out)
    shutil.rmtree(out)


def test_merge_real_site_lists():
    """Dry run over the committed sites/*.json for all 10 groups. No network."""
    us = json.load(open(os.path.join(ROOT, "sites", "US.json"), encoding="utf-8"))
    ca = json.load(open(os.path.join(ROOT, "sites", "CA.json"), encoding="utf-8"))
    au = json.load(open(os.path.join(ROOT, "sites", "AU.json"), encoding="utf-8"))
    counts = {"US": {}, "CA": {}, "AU": {}}
    for group, meta in GROUPS.items():
        summary, out, err = merge(group, os.path.join(ROOT, "sites"), tempfile.mkdtemp(), meta["shards"])
        assert set(summary["countries"]) == set(countries_of(group)), group
        assert "Traceback" not in err
        for cc, info in summary["countries"].items():
            assert info["events"] == 0  # no shard output in this dry run
            if cc in counts:
                counts[cc][group] = info["sites"]
        shutil.rmtree(out)
    assert sum(counts["US"].values()) == len(us)
    assert sum(counts["CA"].values()) == len(ca)
    assert sum(counts["AU"].values()) == len(au)
    assert counts["US"]["na-e"] > 0 and counts["US"]["na-c"] > 0
    assert counts["AU"]["au-e"] > 0 and counts["AU"]["au-w"] > 0
    # Wave-3 files that were missing in git are empty until refresh-sites rebuilds them,
    # and merge still publishes the group.
    for group, cc in (("kr", "KR"), ("nz", "NZ"), ("br", "AR"), ("na-e", "CO"), ("au-w", "SG"), ("eu-af", "IT")):
        summary, out, err = merge(group, os.path.join(ROOT, "sites"), tempfile.mkdtemp(), GROUPS[group]["shards"])
        assert summary["countries"][cc]["sites"] == 0
        assert "missing" not in err
        shutil.rmtree(out)


def test_artifact_copy_layouts_and_workflow():
    """The crawl and publish jobs copy sites-refreshed whether the zip is flat or nested."""
    for layout in ("flat", "nested"):
        art = tempfile.mkdtemp(prefix=f"art-{layout}-")
        dest = tempfile.mkdtemp(prefix=f"dest-{layout}-")
        open(os.path.join(dest, "OLD.json"), "w").write("[]\n")
        folder = art if layout == "flat" else os.path.join(art, "sites")
        os.makedirs(folder, exist_ok=True)
        json.dump([{"id": "kr1"}], open(os.path.join(folder, "KR.json"), "w"))
        json.dump([], open(os.path.join(folder, "NZ.json"), "w"))
        proc = subprocess.run(
            "n=$(find \"$ART\" -name '*.json' | wc -l); test \"$n\" -gt 0; "
            "find \"$ART\" -name '*.json' -exec cp -f {} \"$DEST\"/ \\;",
            shell=True, check=False, env={**os.environ, "ART": art, "DEST": dest},
        )
        assert proc.returncode == 0, layout
        assert json.load(open(os.path.join(dest, "KR.json"))) == [{"id": "kr1"}]
        assert json.load(open(os.path.join(dest, "NZ.json"))) == []
        assert os.path.isfile(os.path.join(dest, "OLD.json"))

    wf = open(os.path.join(ROOT, ".github", "workflows", "nightly-crawl.yml"), encoding="utf-8").read()
    ci = open(os.path.join(ROOT, "ci", "nightly-crawl.yml"), encoding="utf-8").read()
    assert ci == wf, "ci/nightly-crawl.yml is the copy installed as .github/workflows/nightly-crawl.yml"
    refresh = wf.split("\n  refresh-sites:", 1)[1].split("\n  crawl:", 1)[0]
    publish = wf.split("\n  publish:", 1)[1]
    assert refresh.index("pip install -r requirements.txt") < refresh.index("build_sites.py")
    assert "from build_sites import COUNTRIES" in refresh
    assert "sites-refreshed" in refresh
    assert publish.index("sites-refreshed") < publish.index("merge_shards.py")
    assert "needs: [plan, refresh-sites, crawl]" in publish
    for gid, meta in GROUPS.items():
        minute, hour = meta["cron"].split()
        assert f'cron: "{minute} {hour} * * *"' in wf, gid


def main():
    test_country_sets()
    test_committed_files_cover_every_country()
    generated = test_build_writes_every_country_including_empty()
    test_merge_missing_empty_and_generated(generated)
    test_merge_real_site_lists()
    test_artifact_copy_layouts_and_workflow()
    print("ok", len(GROUPS), "groups", len(COUNTRIES), "countries")


if __name__ == "__main__":
    main()
