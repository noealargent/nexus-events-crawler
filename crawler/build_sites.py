#!/usr/bin/env python3
"""Build sites/<CC>.json from the Nexus directory shards (public/osm/c/*.json).

Keeps only church records that have a website, are not hidden, pass the importer's
evangelical policy and are not opted out. Only the fields the importer needs to
label an event are written (id, slug, name, website, cc, region, city, lat, lng);
all of them are already published on nexuschurches.com.

Every country configured in crawler/tzgroups.py gets a file, including a country
that currently has no churches (the file is an empty list). Publish treats a
missing file the same way, so a newly added country cannot fail the nightly merge.

Usage: python3 crawler/build_sites.py /path/to/public/osm/c [--out sites]
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from import_events import listed_churches, policy_skip  # noqa: E402
from collect import record_opted_out  # noqa: E402
from tzgroups import GROUP_ORDER, countries_of  # noqa: E402

FIELDS = ("id", "slug", "name", "website", "cc", "region", "city", "lat", "lng")
ROOT = os.path.dirname(HERE)


def configured_countries() -> list[str]:
    """Countries the nightly crawl publishes, in group order, each code once.

    Derived from tzgroups so a country added to a group is written here too,
    even when nobody edits this file.
    """
    seen: list[str] = []
    for group in GROUP_ORDER:
        for cc in countries_of(group):
            if cc not in seen:
                seen.append(cc)
    return seen


# Imported by the refresh-sites count check.
COUNTRIES = configured_countries()


def load_optout(path: str) -> dict:
    if not path or not os.path.isfile(path):
        return {}
    data = json.load(open(path, encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def build(src: str, out_dir: str, optout_path: str) -> dict:
    """Write one sites/<CC>.json per configured country. Returns the count summary."""
    optout = load_optout(optout_path)
    out_ids = set(optout.get("churchIds") or []) | set(optout.get("slugs") or [])
    out_hosts = {str(h).lower().removeprefix("www.") for h in (optout.get("hosts") or [])}
    countries = configured_countries()
    by_cc = {cc: [] for cc in countries}
    skipped: dict[str, int] = {}
    for rec in listed_churches(src, set(countries)):
        website = (rec.get("website") or "").strip()
        if not website:
            continue
        if "@" in website.split("//", 1)[-1].split("/", 1)[0] or "." not in website:
            skipped["not-a-website"] = skipped.get("not-a-website", 0) + 1   # e-mail typed as a website
            continue
        why = policy_skip(rec) or ("optout" if record_opted_out(rec, out_ids, out_hosts) else None)
        if why:
            skipped[why] = skipped.get(why, 0) + 1
            continue
        by_cc[rec["cc"]].append({k: rec[k] for k in FIELDS if rec.get(k) not in (None, "")})
    os.makedirs(out_dir, exist_ok=True)
    for cc, rows in by_cc.items():
        rows.sort(key=lambda r: r["id"])
        with open(os.path.join(out_dir, f"{cc}.json"), "w", encoding="utf-8") as fh:
            json.dump(rows, fh, ensure_ascii=False, separators=(",", ":"))
            fh.write("\n")
    return {"sites": {cc: len(rows) for cc, rows in by_cc.items()},
            "total": sum(map(len, by_cc.values())), "skipped": skipped}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src", nargs="?", default=os.path.join(ROOT, "..", "public", "osm", "c"))
    ap.add_argument("--out", default=os.path.join(ROOT, "sites"), help="directory for <CC>.json (default: sites/)")
    ap.add_argument("--optout", default=os.path.join(ROOT, "sites", "optout.json"))
    a = ap.parse_args(argv)
    print(json.dumps(build(a.src, a.out, a.optout)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
