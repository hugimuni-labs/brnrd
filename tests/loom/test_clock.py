"""What a person reads is told on the machine's own clock; the Z stays beside it for the body."""

import time
from datetime import datetime, timezone

import pytest

from brr.loom.runtime.clock import beside_z, person_time
from brr.loom.runtime.update_now import rate_limited

import urllib.error


@pytest.fixture
def zone(monkeypatch):
    def use(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()
    yield use
    monkeypatch.delenv("TZ", raising=False)
    time.tzset()


def test_person_time_names_the_machines_zone(zone):
    zone("Europe/Paris")
    at = datetime(2026, 12, 11, 7, 0, tzinfo=timezone.utc)
    assert person_time(at) == "08:00 CET"
    assert person_time(at.timestamp()) == "08:00 CET"
    assert person_time(at, "%Y-%m-%d %H:%M") == "2026-12-11 08:00 CET"
    zone("Asia/Tokyo")
    assert person_time(at) == "16:00 JST"


def test_beside_z_adds_the_local_time_only_off_utc(zone):
    at = datetime(2026, 12, 11, 7, 0, tzinfo=timezone.utc)
    zone("Europe/Paris")
    assert beside_z(at) == " (08:00 CET)"
    zone("UTC")
    assert beside_z(at) == ""


def test_the_github_rate_limit_is_told_in_local_time(zone):
    zone("Europe/Paris")
    reset = int(datetime(2026, 12, 11, 7, 0, tzinfo=timezone.utc).timestamp())
    exc = urllib.error.HTTPError("u", 429, "x", {"X-RateLimit-Reset": str(reset)}, None)
    assert "again after 08:00 CET." in rate_limited(exc)
