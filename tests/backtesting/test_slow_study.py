import json

import pytest

from btcpm.research.slow_study import _ts, bets, fade_yes, favourite, longshot_no, mondays, parse_market, snapshots, summarize

T = _ts("2026-11-02T12:00:00Z")  # a Monday
RAW = {"id": "1", "question": "q", "outcomes": '["Yes", "No"]', "outcomePrices": '["0", "1"]', "closed": True,
       "closedTime": "2026-11-20 00:00:00+00", "clobTokenIds": '["a", "b"]', "startDate": "2026-10-20T00:00:00Z",
       "endDate": "2026-11-25T00:00:00Z", "volumeNum": 1e5, "feeSchedule": {"rate": 0.01}, "events": [{"id": "9"}],
       "tags": [{"slug": "politics"}]}


def test_parse_market_filters_and_outcome():
    m = parse_market(RAW)
    assert (m["yes"], m["fee"], m["cat"], m["event"], m["token"]) == (0.0, 0.01, "politics", "9", "a")
    assert parse_market({**RAW, "tags": [{"slug": "games"}]}) is None
    assert parse_market({**RAW, "outcomes": json.dumps(["Over", "Under"])}) is None
    assert parse_market({**RAW, "closed": False})["yes"] is None


def test_snapshot_uses_only_prices_known_at_the_time():
    assert mondays(T - 1, T + 8 * 86400) == [T, T + 7 * 86400]
    pt = lambda ts, p, r=10800: {"timestamp": ts, "price": p, "resolution_seconds": r}
    m = {"start": T - 9 * 86400, "end": T + 3 * 86400, "closed": T + 2 * 86400}
    hist = [pt(T - 10800, 0.10), pt(T - 5000, 0.50), pt(T + 60, 0.12), pt(T + 86400, 1.0, 0)]
    s = snapshots(m, hist)
    assert s[-1] == {"t": T, "p": 0.10, "p_next": 0.12}    # the bucket still open at T is not used
    assert snapshots({**m, "closed": T - 60}, hist) == []  # closed before Monday: no bet


def test_bets_and_costs():
    m = {**parse_market(RAW), "snaps": [{"t": T, "p": 0.40, "p_next": 0.40}, {"t": T + 7 * 86400, "p": 0.10, "p_next": 0.12}]}
    (b,) = bets([m], longshot_no)
    assert (b["side"], b["t"], b["win"]) == ("No", T + 7 * 86400, 1.0)
    assert b["best"] == pytest.approx(10 / 0.9 * (0.1 - 0.01 * 0.09))
    assert b["realistic"] == pytest.approx(10 / 0.89 * (0.11 - 0.01 * 0.89 * 0.11))
    assert b["worst"] < b["realistic"]
    lost = bets([{**m, "yes": 1.0}], longshot_no)[0]
    assert lost["best"] < -10 + 1e-9
    assert bets([{**m, "yes": None}], longshot_no) == []
    assert favourite(0.9) == "Yes" and favourite(0.5) is None and fade_yes(0.9) == "No"
    assert summarize([b, lost])["events"] == 1
