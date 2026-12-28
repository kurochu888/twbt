"""定期定額回測：每月 1 日固定投入，比較「準時買」跟「等到半年線附近才買」。

兩種做法每個月 1 日（遇假日順延到第一個交易日）都拿到同樣一筆錢，差別只在什麼時候買：
- 準時買（plan="time"）：錢進來當天收盤就買
- 等均線（plan="band"）：錢先放現金累積；每個交易日收盤檢查，收盤在均線 × (1 ± band) 以內，就把累積的現金全部買進
  check="monthly" 改成只在每月投入日檢查；lower=False 改成不設下限（只要不高於均線 × (1 + band) 就買）

其他規則：
- 零股買賣（以當時的 1 股為單位）、當天收盤成交；分割暫停交易的日子不買、不檢查，也不算進均線
- 均線看「只還原分割、不還原配息」的價格（跟均線趨勢策略一樣）
- 配息發現金，跟下一次買進一起投入；期末全部賣出（扣手續費、證交稅）
- 手續費最低 1 元（券商零股、定期定額的常見優惠），可以改

績效：
- 年化（IRR）：考慮每筆錢投入時間的年化報酬，沒買進的現金也算在內
- 最大回撤：把每月投入的影響拿掉後（時間加權淨值）的回撤，才不會被新投入的錢蓋掉
- 最低帳面損益：總資產 ÷ 已投入本金 − 1 的最低點（投入滿一年後才算，避免頭幾個月本金太少）
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .costs import TaiwanCost
from .data import KIND, NAMES
from .trend import _sma

PLANS = {"time": "每月1日買", "band": "半年線附近才買"}


def irr(flows, years, final: float) -> float:
    """年化內部報酬率。flows[i] 在 years[i]（距期末幾年）投入，期末拿回 final。"""
    flows, years = np.asarray(flows, float), np.asarray(years, float)
    lo, hi = -0.99, 10.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if (flows * (1 + mid) ** years).sum() < final:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


class DcaBacktest:
    """bh = BuyHold(...)，只借用它載入的價格資料。"""

    def __init__(self, bh, amount: float = 10_000, ma: int = 120, band: float = 0.05, check: str = "daily",
                 lower: bool = True, cost: TaiwanCost | None = None, cash_rate: float = 0.0):
        if check not in ("daily", "monthly"):
            raise ValueError("check 要是 daily 或 monthly")
        self.bh, self.amount, self.ma, self.band = bh, amount, ma, band
        self.check, self.lower, self.cash_rate = check, lower, cash_rate
        self.cost = cost or TaiwanCost(min_fee=1.0)
        self.idx = bh.rets.index
        ym = self.idx.year * 12 + self.idx.month
        self.payday = np.r_[False, ym[1:] != ym[:-1]]      # 每月第一個交易日（資料第一天不算，可能不是月初）
        gap = np.diff(self.idx.to_numpy()).astype("timedelta64[D]").astype(float)
        self.grow = np.r_[1.0, (1 + cash_rate) ** (gap / 365.25)].tolist()      # 現金每天的利息
        self._mean, self._arr = {}, {}

    def _arrays(self, asset: str) -> tuple:
        """逐日迴圈用的 list（比 numpy 逐格取值快很多）。"""
        if asset not in self._arr:
            L = self.bh.lots[asset]
            self._arr[asset] = (L["lot"].tolist(), L["lp"].tolist(), L["div"].tolist(), self.bh.halt[asset].tolist(),
                                self.in_band(asset).tolist(), self.payday.tolist())
        return self._arr[asset]

    def average(self, asset: str) -> np.ndarray:
        """每天的均線（現在的股價單位）；算不出來是 NaN。"""
        if asset not in self._mean:
            px = self.bh.lots[asset]["px"]
            pos = np.flatnonzero(~self.bh.halt[asset] & ~np.isnan(px))
            out = np.full(len(px), np.nan)
            out[pos] = _sma(px[pos], self.ma)
            self._mean[asset] = out
        return self._mean[asset]

    def in_band(self, asset: str) -> np.ndarray:
        px, m = self.bh.lots[asset]["px"], self.average(asset)
        with np.errstate(invalid="ignore"):
            ok = px <= m * (1 + self.band)
            return ok & (px >= m * (1 - self.band)) if self.lower else ok

    def bounds(self, asset: str, start, end) -> tuple[int, int]:
        """第一個投入日（均線已經算得出來）與最後一個交易日的位置。"""
        ready = np.flatnonzero(~np.isnan(self.average(asset)))
        si = int(self.idx.searchsorted(pd.Timestamp(start)))
        ei = int(self.idx.searchsorted(pd.Timestamp(end), side="right")) - 1
        if len(ready):
            days = np.flatnonzero(self.payday[max(si, ready[0]):ei]) + max(si, ready[0])
            if len(days):
                return int(days[0]), ei
        raise ValueError(f"{asset} 在 {start} ~ {end} 沒有足夠的資料")

    def simulate(self, asset: str, si: int, ei: int, plan: str) -> dict:
        if plan not in PLANS:
            raise ValueError(f"plan 要是 {list(PLANS)}")
        px, kind = self.bh.lots[asset]["px"], KIND[asset]
        lot, lp, div, halt, ok, payday = self._arrays(asset)
        grow = self.grow
        rate = self.cost.commission * self.cost.discount
        cash = shares = invested = spent = 0.0
        pending = False
        nav = prev = 1.0
        n = ei - si + 1
        value, paid, cash_hist, navs = np.empty(n), np.empty(n), np.empty(n), np.empty(n)
        flows, buys = [], []
        for t in range(si, ei + 1):
            if t > si:
                cash += shares * div[t]
                cash *= grow[t]
                now = cash + shares * lp[t] / lot[t]
                nav *= now / prev                          # 投入前的漲跌才算績效
            if payday[t]:
                cash += self.amount
                invested += self.amount
                flows.append(t)
                pending = True
            if plan == "time":
                go = pending
            else:
                go = ok[t] and (self.check == "daily" or pending)
            if go and not halt[t]:
                price = lp[t] / 1000                       # 當時的 1 股多少錢
                q = math.floor(cash / (price * (1 + rate)))
                while q > 0 and q * price + self.cost.buy_cost(q * price, kind) > cash:
                    q -= 1
                # 等均線：手上只剩零頭或少少的配息時不買，等下一筆錢進來（pending）再一起買
                if q > 0 and pending:
                    gross = q * price
                    out = gross + self.cost.buy_cost(gross, kind)
                    cash -= out
                    spent += out
                    shares += q * lot[t] / 1000
                    buys.append((t, out))
                    pending = False
            elif plan == "band" and self.check == "monthly" and not halt[t]:
                pending = False                            # 只在投入日檢查：這個月錯過就等下個月
            i = t - si
            prev = cash + shares * lp[t] / lot[t]
            value[i], paid[i], cash_hist[i], navs[i] = prev, invested, cash, nav
        gross = shares * lp[ei] / lot[ei]
        final = cash + gross - (self.cost.sell_cost(gross, kind) if gross > 0 else 0.0)
        navs[-1] *= final / value[-1]
        value[-1] = final
        end = self.idx[ei]
        yrs = [(end - self.idx[t]).days / 365.25 for t in flows]
        late = self.idx[si:ei + 1] >= self.idx[si] + pd.DateOffset(years=1)
        cum = np.maximum.accumulate(navs)
        marks = [si] + [t for t, _ in buys] + [ei]
        gaps = [(self.idx[b] - self.idx[a]).days / 30.4375 for a, b in zip(marks, marks[1:])]
        return {
            "value": pd.Series(value, index=self.idx[si:ei + 1]), "paid": pd.Series(paid, index=self.idx[si:ei + 1]),
            "cash": pd.Series(cash_hist, index=self.idx[si:ei + 1]), "nav": pd.Series(navs, index=self.idx[si:ei + 1]),
            "buys": pd.DataFrame([{"日期": self.idx[t].date(), "金額": a, "價格": px[t]} for t, a in buys],
                                 columns=["日期", "金額", "價格"]),
            "stats": {
                "投入本金": invested, "期末金額": final, "總損益": final / invested - 1, "年化IRR": irr([self.amount] * len(flows), yrs, final),
                "最大回撤": float((navs / cum - 1).min()),
                "最低帳面損益": float((value / paid - 1)[late].min()) if late.any() else float("nan"),
                "買進次數": len(buys), "平均成本": spent / shares if shares else float("nan"),
                "平均現金占比": float((cash_hist / value).mean()), "最長沒買(月)": max(gaps),
            }}

    def run(self, asset: str, start="1990-01-01", end="2100-01-01") -> dict:
        """兩種做法同一天開始、同樣的投入。回傳 {"time": ..., "band": ...}。"""
        si, ei = self.bounds(asset, start, end)
        return {p: self.simulate(asset, si, ei, p) for p in PLANS}

    def rolling(self, asset: str, years: int, start="1990-01-01") -> pd.DataFrame:
        """每個月當起點、投入 years 年，兩種做法的 IRR 與期末金額。"""
        s0, last = self.bounds(asset, start, self.idx[-1])
        rows = []
        for si in np.flatnonzero(self.payday[:last]):
            if si < s0:
                continue
            stop = self.idx[si] + pd.DateOffset(years=years)
            if stop > self.idx[last]:
                break
            ei = int(self.idx.searchsorted(stop, side="right")) - 1
            a, b = (self.simulate(asset, int(si), ei, p)["stats"] for p in PLANS)
            rows.append({"標的": NAMES[asset], "起始日": self.idx[si].date(), "準時IRR": a["年化IRR"], "均線IRR": b["年化IRR"],
                         "期末差": b["期末金額"] / a["期末金額"] - 1})
        return pd.DataFrame(rows)
