"""定期定額測試（不連網）：手刻價格、短均線，買進日與金額都能手算。"""
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from test_trend import write_data  # noqa: E402
from twbt.backtest import NO_COST, BuyHold, TaiwanCost  # noqa: E402
from twbt.backtest.dca import DcaBacktest, irr  # noqa: E402


def make(close, **kw):
    with tempfile.TemporaryDirectory() as d:
        write_data(Path(d), np.asarray(close, dtype=float))
        bh = BuyHold(d)
    kw.setdefault("cost", NO_COST)
    return DcaBacktest(bh, ma=3, **kw)


class TestDca(unittest.TestCase):
    # 2020-01-01 起的平日：2 月第一個交易日 = 第 23 天，3 月 = 第 43 天，4 月 = 第 65 天
    def test_flat_price_same_result(self):
        r = make([10] * 90).run("0050")
        for p in ("time", "band"):
            self.assertEqual(r[p]["stats"]["投入本金"], 40_000)
            self.assertAlmostEqual(r[p]["stats"]["期末金額"], 40_000)
            self.assertAlmostEqual(r[p]["stats"]["年化IRR"], 0, places=6)
            self.assertEqual(r[p]["stats"]["買進次數"], 4)      # 2、3、4、5 月

    def test_waits_then_buys_all(self):
        # 2 月初（第 23 天）起每天漲 10%，離 3 日均線約 +10% → 不買；第 45 天起持平，均線追上來才買
        close = [10.0] * 23
        while len(close) < 45:
            close.append(close[-1] * 1.1)
        close += [close[-1]] * 45
        bt = make(close)
        r = bt.run("0050")
        b = r["band"]["buys"]
        self.assertEqual(r["time"]["buys"]["日期"].iloc[0], bt.idx[23].date())
        self.assertEqual(b["日期"].iloc[0], bt.idx[45].date())     # 均線 = (P/1.1 + P + P)/3，P 高 3.1% → 進區間
        self.assertAlmostEqual(b["金額"].iloc[0], 20_000, delta=close[-1])       # 2、3 月兩筆一起買
        self.assertLess(r["band"]["stats"]["期末金額"], r["time"]["stats"]["期末金額"])

    def test_lower_bound(self):
        close = [10.0] * 23
        while len(close) < 45:
            close.append(close[-1] * 0.9)
        close += [close[-1]] * 45
        first = lambda **kw: make(close, **kw).run("0050")["band"]["buys"]["日期"].iloc[0]  # noqa: E731
        idx = make(close).idx
        self.assertEqual(first(), idx[45].date())                    # 跌太多也等
        self.assertEqual(first(lower=False), idx[23].date())         # 不設下限：當天就買

    def test_monthly_check_skips_midmonth(self):
        close = [10.0] * 22 + [11.0] * 68                            # 第 23 天均線 10.67（+3.1%）
        close[23] = 12.0                                             # 投入日離均線 +9.1% → 錯過
        bt = make(close, check="monthly")
        self.assertEqual(bt.run("0050")["band"]["buys"]["日期"].iloc[0], bt.idx[43].date())
        daily = make(close).run("0050")["band"]["buys"]["日期"].iloc[0]
        self.assertLess(daily, bt.idx[43].date())

    def test_cost_and_no_lookahead(self):
        close = 10 + np.sin(np.arange(200) / 7)
        cost = TaiwanCost(min_fee=1.0)
        r = make(close, cost=cost).run("0050")["time"]
        self.assertTrue((r["cash"] >= 0).all())
        self.assertLessEqual(r["buys"]["金額"].iloc[0], 10_000)
        cut = make(np.r_[close[:120], close[120:] * 3], cost=cost).run("0050")["band"]["buys"]
        full = make(close, cost=cost).run("0050")["band"]["buys"]
        day = make(close).idx[118].date()
        self.assertEqual(list(cut[cut["日期"] <= day]["日期"]), list(full[full["日期"] <= day]["日期"]))

    def test_irr(self):
        self.assertAlmostEqual(irr([100], [2], 121), 0.1, places=6)
        self.assertAlmostEqual(irr([100, 100], [2, 1], 121 + 110), 0.1, places=6)


if __name__ == "__main__":
    unittest.main()
