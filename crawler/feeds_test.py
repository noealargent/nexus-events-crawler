#!/usr/bin/env python3
"""python3 crawler/feeds_test.py

Agenda links, public calendar feeds, and merge_into_site country discovery.
No network.
"""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from bs4 import BeautifulSoup  # noqa: E402

import import_events as ie  # noqa: E402
from merge_into_site import crawl_countries, site_filename  # noqa: E402


def test_agenda_links():
    html = """
    <a href="/about">About</a>
    <a href="/blog/a-story-about-events">Read</a>
    <a href="https://calendar.google.com/calendar/embed?src=a%40gmail.com">Add</a>
    <a href="/eventos/">Eventos</a>
    <a href="/calendario-de-actividades/">Calendario de actividades</a>
    """
    url = ie.find_agenda(BeautifulSoup(html, "html.parser"), "https://church.example/")
    # /eventos/ is a listing path, so it wins over a calendario article slug.
    assert url == "https://church.example/eventos/", url
    both = ie.agenda_candidates(BeautifulSoup(html, "html.parser"), "https://church.example/")
    assert "https://church.example/calendario-de-actividades/" in both
    # A listing path beats an earlier incidental "events" mention.
    html = """
    <a href="/news/events-roundup">Events roundup</a>
    <a href="/calendar/">Calendar</a>
    """
    url = ie.find_agenda(BeautifulSoup(html, "html.parser"), "https://church.example/")
    assert url == "https://church.example/calendar/", url
    # French listing still matches.
    html = '<a href="/agenda">Agenda</a>'
    assert ie.find_agenda(BeautifulSoup(html, "html.parser"), "https://eglise.example/") == "https://eglise.example/agenda"


def test_google_embed_reads_every_public_calendar():
    html = (
        '<iframe src="https://calendar.google.com/calendar/embed?src=iep%40gmail.com'
        '&amp;src=abc123%40group.calendar.google.com&amp;ctz=Europe%2FMadrid"></iframe>'
        '<iframe src="https://calendar.google.com/calendar/embed?src=secret%2Fprivate-token"></iframe>'
    )
    urls = ie.public_google_calendar_ics(html)
    assert urls == [
        "https://calendar.google.com/calendar/ical/iep@gmail.com/public/basic.ics",
        "https://calendar.google.com/calendar/ical/abc123@group.calendar.google.com/public/basic.ics",
    ], urls


def test_churchsuite_public_feed_only():
    html = """
    <iframe src="https://maranathachurch.churchsuite.com/-/calendar/0859b8a1-9b21-4569-bcbf-b0f777d88134"></iframe>
    <a href="https://login.churchsuite.com/">login</a>
    <a href="https://demo.churchsuite.com/embed">demo</a>
    """
    assert ie.churchsuite_embed_ics(html) == [
        "https://maranathachurch.churchsuite.com/ical/embed.ics",
    ]


def test_squarespace_upcoming():
    payload = {"upcoming": [{
        "title": "Christmas Eve Service",
        "startDate": 1798104600371,
        "endDate": 1798108200371,
        "fullUrl": "/events/christmas-eve-service",
        "location": {"addressTitle": "", "addressLine1": "", "mapLat": 40.72, "mapLng": -74.0},
    }]}
    got = ie.squarespace_events(payload, "https://www.picckorea.com/events", ZoneInfo("Asia/Seoul"))
    assert len(got) == 1
    assert got[0]["title"] == "Christmas Eve Service"
    assert got[0]["via"] == "squarespace"
    assert got[0]["place"] == ""
    assert got[0]["url"] == "https://www.picckorea.com/events/christmas-eve-service"
    assert got[0]["start"].astimezone(dt.timezone.utc).date().isoformat() == "2026-12-24"
    assert ie.squarespace_json_url("https://www.picckorea.com/events?x=1") == \
        "https://www.picckorea.com/events?x=1&format=json"


def test_merge_creates_files_for_countries_it_has_not_seen():
    crawl = tempfile.mkdtemp(prefix="crawl-")
    site = tempfile.mkdtemp(prefix="site-")
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    def doc(church, title):
        return {
            "updatedAt": now, "complete": True, "group": "eu-af",
            "siteIds": [church], "orgIds": [], "readIds": [church], "htmlReadIds": [],
            "events": [{
                "id": "imp-" + church, "title": title, "date": "2026-12-20", "start": "11:00",
                "churchId": church, "source": "gcal",
            }],
        }

    for cc, church, title in (
        ("FR", "fr1", "Culte"), ("ES", "es1", "Culto"), ("ZA", "za1", "Service"),
        ("PH", "ph1", "Service"), ("QQ", "qq1", "Gathering"),
    ):
        json.dump(doc(church, title), open(os.path.join(crawl, f"{cc}.json"), "w"))
    json.dump({"group": "eu-af"}, open(os.path.join(crawl, "summary.json"), "w"))
    json.dump({"updatedAt": "", "events": [], "counts": {"total": 0}}, open(os.path.join(site, "index.json"), "w"))
    assert crawl_countries(crawl) == ["FR", "ES", "PH", "QQ", "ZA"]
    assert site_filename("FR") == "index.json"
    assert site_filename("ES") == "es.json"
    summary = os.path.join(tempfile.mkdtemp(), "public-crawl.json")
    proc = subprocess.run(
        [sys.executable, os.path.join(HERE, "merge_into_site.py"),
         "--crawl", crawl, "--site", site, "--summary", summary],
        text=True, capture_output=True,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    report = json.loads(proc.stdout)
    for cc in ("ES", "ZA", "PH", "QQ", "FR"):
        assert "before" in report["countries"][cc], report["countries"][cc]
    assert "summary" not in report["countries"]
    fr = json.load(open(os.path.join(site, "index.json"), encoding="utf-8"))
    assert fr["events"][0]["churchId"] == "fr1"
    for cc, church in (("es", "es1"), ("za", "za1"), ("ph", "ph1"), ("qq", "qq1")):
        path = os.path.join(site, f"{cc}.json")
        assert os.path.isfile(path), cc
        assert json.load(open(path, encoding="utf-8"))["events"][0]["churchId"] == church


def test_publish_script_commits_every_event_file_and_keeps_the_guard():
    text = open(os.path.join(ROOT, "ci", "publish-site.sh"), encoding="utf-8").read()
    assert "public/events/*.json" in text
    assert "public/events/es.json" not in text
    assert "tzgroups.GROUP_ORDER" in text
    # The deploy guard is unchanged: non-data commits still refuse to deploy.
    assert "CODE_FILES=$(git diff --name-only \"$DEPLOYED\" \"$TIP\"" in text
    assert ":(exclude)public/events" in text
    assert '[ "$CODE_FILES" -gt 0 ] && [ "$ALLOW_CODE" != 1 ]' in text
    assert "fail 4" in text


def main():
    test_agenda_links()
    test_google_embed_reads_every_public_calendar()
    test_churchsuite_public_feed_only()
    test_squarespace_upcoming()
    test_merge_creates_files_for_countries_it_has_not_seen()
    test_publish_script_commits_every_event_file_and_keeps_the_guard()
    print("ok")


if __name__ == "__main__":
    main()
