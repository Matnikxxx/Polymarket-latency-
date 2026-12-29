import pytest

from btcpm.research.maker_study import fill, grade, q_min, quotes, rivals, side_scores, simulate, spells, yes_view

M = {"cond": "c", "question": "q", "event": "1", "token": "yes", "min_size": 20.0, "spread": 0.04}
BOOK = {"t": 0.0, "bids": [(0.47, 100.0), (0.49, 5.0)], "asks": [(0.53, 100.0)], "tick": 0.01, "rate": 144.0}


def tr(t, side, price, size, token="yes"):
    return {"t": t, "token": token, "side": side, "price": price, "size": size}


def test_scoring_matches_the_documented_example():
    one, _ = side_scores({"bids": [(0.49, 100), (0.48, 200), (0.49, 100)], "asks": []}, 0.5, 0.03)
    assert one == pytest.approx((2 / 3) ** 2 * 100 + (1 / 3) ** 2 * 200 + (2 / 3) ** 2 * 100)
    assert q_min(90, 0, 0.5) == 30 and q_min(90, 0, 0.05) == 0 and q_min(90, 60, 0.5) == 60


def test_quotes_use_size_adjusted_mid_and_inventory_cap():
    assert quotes(BOOK, M, 0.5, 0) == (0.48, 0.52, 0.5)          # the 5-share order is below the minimum size
    assert quotes(BOOK, M, 0.5, 40)[0] is None and quotes(BOOK, M, 0.5, -40)[1] is None


def test_fill_needs_the_queue_or_a_trade_through():
    assert fill([("SELL", 0.48, 50)], "SELL", 0.48, 20, 60) == 0
    assert fill([("SELL", 0.48, 50), ("SELL", 0.48, 25)], "SELL", 0.48, 20, 60) == 15
    assert fill([("SELL", 0.47, 8)], "SELL", 0.48, 20, 60) == 8
    assert fill([("BUY", 0.60, 99)], "SELL", 0.48, 20, 0) == 0
    assert yes_view(tr(1, "BUY", 0.53, 1, "no"), "yes") == ("SELL", pytest.approx(0.47))


def test_simulate_rewards_and_bad_fill():
    books = [{**BOOK, "t": 60.0 * i} for i in range(3)]
    quiet = simulate(M, books, [], 180.0)
    ours = 0.25 * 20
    assert quiet["realistic"] == pytest.approx(3 * 0.1 * ours / (ours + rivals(BOOK, 0.5, 0.04)))
    hit = simulate(M, books, [tr(10, "SELL", 0.40, 500)], 180.0)
    assert hit["fills"] == 20 and hit["inventory"] == 20
    # leftover shares walk the book: 5 at 0.49, then 15 at 0.47
    assert hit["trading"] == pytest.approx(5 * 0.49 + 15 * 0.47 - 20 * 0.48 - 0.05 * (5 * 0.49 * 0.51 + 15 * 0.47 * 0.53))
    short = simulate(M, books, [tr(10, "BUY", 0.60, 500)], 180.0)
    assert short["trading"] == pytest.approx(20 * (0.52 - 0.53) - 20 * 0.05 * 0.53 * 0.47)
    assert hit["reward"] < quiet["reward"] and hit["worst"] < hit["realistic"] < hit["best"]
    gone = simulate(M, books, [tr(10, "SELL", 0.40, 500)], 5000.0)
    assert gone["book_gone"] and gone["trading"] == pytest.approx(-20 * 0.48)
    rec = {"start": 0.0, "end": 180.0, "markets": [M], "books": {"c": books}, "trades": {"c": []}}
    assert grade(rec)["switch"]["realistic"] == grade(rec)["stay"]["realistic"] == pytest.approx(quiet["realistic"])


def test_switching_sells_leftovers_when_it_leaves():
    picks = [{"t": 0.0, "conds": ["c", "d"]}, {"t": 120.0, "conds": ["d"]}, {"t": 180.0, "conds": ["c", "d"]}]
    assert sorted(spells(picks, 240.0)) == [("c", 0.0, 120.0), ("c", 180.0, 240.0), ("d", 0.0, 240.0)]
    books = [{**BOOK, "t": 60.0 * i} for i in range(4)]
    rec = {"start": 0.0, "end": 240.0, "markets": [M, {**M, "cond": "d"}], "picks": picks, "books": {"c": books, "d": books},
           "trades": {"c": [tr(10, "SELL", 0.40, 500)], "d": []}}
    g = grade(rec)
    first = next(r for r in g["switch"]["markets"] if r["to"] == 120.0)
    assert first["inventory"] == 20 and first["trading"] < 0      # sold into the book at minute 2, not carried
    assert len(g["switch"]["markets"]) == 3 and len(g["stay"]["markets"]) == 2
