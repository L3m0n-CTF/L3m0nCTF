"""tests/support/l3mon_testday.py: the pretend day of the plugin tests must always lie after the real clock, whatever the real day is.

The plugin tests run inside CTFd's image (tools/run-ctfd-tests.sh), but the helper is plain Python, so it is tested here with the tools' tests.
"""
from __future__ import annotations

import datetime
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "tests" / "support" / "l3mon_testday.py"
RUNNER = ROOT / "tools" / "run-ctfd-tests.sh"


def load(monkeypatch, real_now=None, forced=None):
    """Import a fresh copy of the helper, as a test process would, with the real clock and the override set as the test says."""
    if forced is None:
        monkeypatch.delenv("L3MON_TEST_DAY", raising=False)
    else:
        monkeypatch.setenv("L3MON_TEST_DAY", forced)
    spec = importlib.util.spec_from_file_location("l3mon_testday_under_test", HELPER)
    module = importlib.util.module_from_spec(spec)
    if real_now is not None:
        class Clock(datetime.datetime):
            @classmethod
            def utcnow(cls):
                return real_now

        monkeypatch.setattr(datetime, "datetime", Clock)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("today", [datetime.datetime(2026, 11, 20, 9), datetime.datetime(2026, 12, 3, 17), datetime.datetime(2027, 2, 28, 23, 59), datetime.datetime(2031, 12, 31, 0, 1), datetime.datetime(2032, 2, 29, 12)])
def test_the_pretend_day_lies_after_the_real_day_whatever_the_real_day_is(monkeypatch, today):
    helper = load(monkeypatch, real_now=today)
    assert helper.DAY == today.date() + datetime.timedelta(days=60)
    assert helper.DAY > today.date()


def test_moments_on_the_pretend_day_are_naive_utc_and_epochs_agree(monkeypatch):
    helper = load(monkeypatch, real_now=datetime.datetime(2026, 12, 3, 17))
    assert helper.DAY == datetime.date(2027, 2, 1)
    moment = helper.at(3, 30)
    assert moment == datetime.datetime(2027, 2, 1, 3, 30, 0) and moment.tzinfo is None
    assert helper.epoch(3, 30) == int(moment.replace(tzinfo=datetime.timezone.utc).timestamp())
    assert helper.epoch(3, 30, days=1) - helper.epoch(3, 30) == 24 * 3600
    assert helper.at(23, 59, 59, days=1) == datetime.datetime(2027, 2, 2, 23, 59, 59)


def test_a_later_day_can_be_forced_to_reproduce_a_run(monkeypatch):
    helper = load(monkeypatch, real_now=datetime.datetime(2026, 12, 3, 17), forced="2027-03-14")
    assert helper.DAY == datetime.date(2027, 3, 14)


@pytest.mark.parametrize("forced", ["2026-12-03", "2026-11-28", "2020-01-01"])
def test_a_forced_day_that_is_not_after_today_is_refused(monkeypatch, forced):
    with pytest.raises(RuntimeError, match="not after today"):
        load(monkeypatch, real_now=datetime.datetime(2026, 12, 3, 17), forced=forced)


@pytest.mark.parametrize("forced", ["tomorrow", "2027-13-01", "03/14/2027"])
def test_a_forced_day_that_is_not_a_day_is_refused(monkeypatch, forced):
    with pytest.raises(RuntimeError, match="not a day"):
        load(monkeypatch, real_now=datetime.datetime(2026, 12, 3, 17), forced=forced)


def test_the_runner_puts_the_helper_on_the_path_of_the_plugin_tests():
    text = RUNNER.read_text(encoding="utf-8")
    assert "tests/support" in text and "PYTHONPATH" in text, "the plugin tests import l3mon_testday; the runner must mount it and put it on the path"
