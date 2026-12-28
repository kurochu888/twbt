"""定期定額比較：每月 1 日準時買，跟「錢先累積、收盤在半年線 ±5% 以內才一次買進」。

    python scripts/dca.py                                   # 0050、00631L，幾個不同起點 + 所有 10 年區間
    python scripts/dca.py --asset 00685L --start 2018-04-01
    python scripts/dca.py --band 0.1 --check monthly        # 改成 ±10%、只在每月投入日檢查
    python scripts/dca.py --no-lower                        # 不設下限：只要不高於半年線 5% 就買
輸出 data/dca/：每日資產（*_daily.csv）、每次買進（*_buys.csv）、滾動區間（*_rolling.csv）、比較圖（*.png）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from twbt.backtest import BuyHold, TaiwanCost  # noqa: E402
from twbt.backtest.dca import PLANS, DcaBacktest  # noqa: E402

STARTS = ["1990-01-01", "2003-01-01", "2015-01-01", "2018-01-01"]
FMT = {"投入本金": "{:,.0f}", "期末金額": "{:,.0f}", "買進次數": "{:.0f}", "平均成本": "{:.2f}", "最長沒買(月)": "{:.1f}",
       "年化IRR": "{:.2%}"}


def table(res: dict) -> str:
    a, b = (res[p]["stats"] for p in PLANS)
    lines = [f"  {'':<14}{PLANS['time']:>14}{PLANS['band']:>14}"]
    for k in a:
        f = FMT.get(k, "{:.1%}")
        lines.append(f"  {k:<14}{f.format(a[k]):>16}{f.format(b[k]):>18}")
    d = b["期末金額"] - a["期末金額"]
    lines.append(f"  期末差（均線 − 準時）：{d:+,.0f} 元（{d / a['期末金額']:+.1%}）")
    return "\n".join(lines)


def plot(res: dict, asset: str, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    a, b = res["time"], res["band"]
    fig, (x1, x2, x3) = plt.subplots(3, 1, figsize=(11, 9), sharex=True, gridspec_kw={"height_ratios": [3, 1.3, 1.3]})
    x1.plot(a["value"], label="Buy on the 1st", color="#1f77b4", lw=1.4)
    x1.plot(b["value"], label="Buy near MA", color="#d62728", lw=1.4, ls="--")
    x1.plot(a["paid"], label="Money put in", color="#7f7f7f", lw=1)
    x1.set_yscale("log")
    x1.set_ylabel("NTD (log)")
    x1.set_title(f"{asset} monthly investing")
    x1.legend()
    x2.plot((b["value"] / a["value"] - 1) * 100, color="#d62728", lw=1)
    x2.axhline(0, color="k", lw=0.8)
    x2.set_ylabel("MA plan vs 1st, %")
    x3.fill_between(b["cash"].index, b["cash"], color="#ff7f0e", alpha=0.6, lw=0)
    x3.set_ylabel("Waiting cash, NTD")
    for x in (x1, x2, x3):
        x.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--asset", nargs="+", default=["0050", "00631L"], choices=["0050", "00631L", "00675L", "00685L"])
    ap.add_argument("--start", nargs="+", default=STARTS, help="一個或多個起始日")
    ap.add_argument("--end", default="2100-01-01")
    ap.add_argument("--amount", type=float, default=10_000, help="每月投入金額")
    ap.add_argument("--ma", type=int, default=120, help="均線天數（半年線 = 120）")
    ap.add_argument("--band", type=float, default=0.05, help="離均線多近才買，0.05 = ±5%%")
    ap.add_argument("--check", choices=["daily", "monthly"], default="daily", help="每天檢查，或只在每月投入日檢查")
    ap.add_argument("--no-lower", action="store_true", help="不設下限：跌破均線再多也買")
    ap.add_argument("--discount", type=float, default=1.0, help="手續費折扣，0.28 = 2.8 折")
    ap.add_argument("--min-fee", type=float, default=1.0, help="最低手續費")
    ap.add_argument("--cash-rate", type=float, default=0.0, help="等待中的現金年利率，0.015 = 1.5%%")
    ap.add_argument("--years", type=int, default=10, help="滾動區間幾年；0 = 不跑")
    ap.add_argument("--data", default=str(ROOT / "data/adjusted"))
    ap.add_argument("--out", default=str(ROOT / "data/dca"))
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    bt = DcaBacktest(BuyHold(a.data), a.amount, a.ma, a.band, a.check, not a.no_lower,
                     TaiwanCost(discount=a.discount, min_fee=a.min_fee), a.cash_rate)
    for asset in a.asset:
        for start in a.start:
            res = bt.run(asset, start, a.end)
            v = res["time"]["value"]
            s, e = v.index[0], v.index[-1]
            sim = bt.bh.syn.loc[s:e, asset].mean()
            print(f"\n=== {asset}  {s.date()} ~ {e.date()}" + (f"（{sim:.0%} 是上市前模擬）" if sim else "") + " ===")
            print(table(res))
            name = f"{asset}_{s.date()}"
            pd.DataFrame({f"{PLANS[p]}_{c}": res[p][k] for p in PLANS for k, c in
                          (("value", "資產"), ("cash", "現金"))}).assign(投入本金=res["time"]["paid"]
                                                                       ).round(0).to_csv(out / f"{name}_daily.csv")
            pd.concat([res[p]["buys"].assign(做法=PLANS[p]) for p in PLANS]).to_csv(out / f"{name}_buys.csv", index=False)
            plot(res, asset, out / f"{name}.png")
        if a.years:
            w = bt.rolling(asset, a.years)
            if len(w):
                w.to_csv(out / f"{asset}_rolling{a.years}y.csv", index=False)
                q = w["期末差"].quantile([.05, .5, .95])
                print(f"\n{asset} 所有 {a.years} 年區間（{len(w)} 個起點，區間互相重疊）："
                      f"均線贏 {(w['期末差'] > 0).mean():.0%}；期末差 中位數 {q[.5]:+.1%}、"
                      f"最差 5% {q[.05]:+.1%}、最好 5% {q[.95]:+.1%}")
    print(f"\n明細與圖：{out}")


if __name__ == "__main__":
    main()
