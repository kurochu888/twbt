import fs from 'fs';
import * as E from './engine.mjs';
const data = E.prepare(JSON.parse(fs.readFileSync(process.argv[3])));
const ref = JSON.parse(fs.readFileSync(process.argv[2]));
const NAMES = { TAIEX: '大盤（含息）', '0050': '0050', '00631L': '00631L 台灣50正2', '00675L': '00675L 加權正2', '00685L': '00685L 群益加權正2' };
let n = 0, bad = [];
let worst = 0;
const close = (a, b) => { n++; const d = Math.abs(a - b) / Math.max(1, Math.abs(b)); if (d > worst) worst = d; return d < 1e-6; };
const q50 = a => E.quantile([...a].sort((x, y) => x - y), 0.5);
for (const x of ref) {
  const c = x.case;
  if (x.error) { bad.push(['python 例外', x.error]); continue; }
  const opts = { useSynthetic: c.syn, tw50Excess: c.excess, cost: E.makeCost({ discount: c.disc }), capital: c.capital, signalPrice: c.sp, follow: !!c.fol };
  const custom = { 1: c.custom['1'], 2: c.custom['2'] };
  try {
    if (c.type === 'bh') {
      const r = E.period(data, ['TAIEX', '0050', '00631L', '00675L', '00685L'], c.start, c.end, opts);
      for (const code of ['TAIEX', '0050', '00631L', '00675L', '00685L']) {
        const py = x.period[code], js = r.results?.find(y => y.code === code);
        if (!py !== !js) { bad.push(['bh 有無不同', code, c, py, !!js]); continue; }
        if (!py) continue;
        if (js.stats.start !== py[0] || !close(js.stats.final, py[1]) || !close(js.stats.mdd, py[2]) || !close(js.stats.uw, py[3])
          || js.stats.mddTop !== py[4] || (js.stats.mddRecovery ?? '尚未') !== py[5]) bad.push(['bh', code, c.start, c.end, js.stats.start, py[0], js.stats.final, py[1], js.stats.uw, py[3], js.stats.mddTop, py[4], js.stats.mddRecovery, py[5]]);
      }
      if (c.roll) { const rows = E.rolling(data, ['TAIEX', '0050', '00631L', '00675L', '00685L'], c.roll, opts);
        for (const [code, nm] of Object.entries(NAMES)) { const g = rows.filter(r => r.code === code), py = x.roll[nm];
          if ((g.length || 0) !== (py ? py[0] : 0) || (py && (!close(q50(g.map(r => r.cagr)), py[1]) || !close(q50(g.map(r => r.uw)), py[2])
            || g.filter(r => r.uwOpen).length !== py[3]))) bad.push(['bh roll', code, g.length, py]); } }
    } else if (c.type === 'trend') {
      const r = E.trendPeriod(data, ['0050', '00631L', '00675L', '00685L'], c.start, c.end, opts, custom);
      for (const code of ['0050', '00631L', '00675L', '00685L']) {
        const py = x.period[code], js = r.results?.find(y => y.code === code);
        if (!py !== !js) { bad.push(['trend 有無不同', code, c.start, c.end, c.custom, py, js ? js.stats.start : r.error]); continue; }
        if (!py) continue;
        if (js.stats.start !== py[0] || !close(js.stats.final, py[1]) || !close(js.stats.mdd, py[2]) || js.events.length !== py[3] || !close(js.stats.uw, py[4])) bad.push(['trend', code, c.start, c.end, js.stats.start, py[0], js.stats.final, py[1], js.events.length, py[3], js.stats.uw, py[4]]);
      }
      if (c.roll) { const rows = E.trendWindows(data, ['0050', '00631L', '00675L', '00685L'], E.rollingWins(data, c.roll), opts, custom);
        for (const code of ['0050', '00631L', '00675L', '00685L']) { const g = rows.filter(r => r.code === code), py = x.roll[NAMES[code]];
          if ((g.length || 0) !== (py ? py[0] : 0) || (py && (!close(q50(g.map(r => r.cagr)), py[1]) || !close(q50(g.map(r => r.uw)), py[2])
            || !close(q50(g.map(r => r.bhUw)), py[3])))) bad.push(['trend roll', code, c.roll, g.length, py]); } }
    } else if (c.type === 'dca') {
      const cfg = { amount: c.amount, ma: c.ma, band: c.band, check: c.check, lower: c.lower, cashRate: c.cash };
      const o = { ...opts, cost: E.makeCost({ discount: c.disc, minFee: 1 }) }, py = x.period;
      const js = E.dcaPeriod(data, [c.asset], c.start, c.end, cfg, o).results?.[0];
      if (!py !== !js) bad.push(['dca 有無不同', c, py, !!js]);
      else if (py) {
        const v = ['time', 'band'].flatMap(p => { const s = js[p]; return [s.invested, s.final, s.total, s.cagr, s.mdd, s.worst, s.buys, s.avgCost, s.cashShare, s.gapMonths]; });
        const ok = v.map((a, i) => py[i + 1] === null ? (n++, Number.isNaN(a)) : close(a, py[i + 1]));
        if (js.start !== py[0] || v.length !== py.length - 1 || ok.includes(false)) bad.push(['dca', c, js.start, v, py]);
      }
      if (c.roll) { const w = E.dcaWindows(data, [c.asset], { years: c.roll }, cfg, o), sum = k => w.reduce((a, r) => a + r[k], 0);
        if (w.length !== x.roll[0] || (w.length && ![sum('timeCagr'), sum('bandCagr'), sum('diff')].every((a, i) => close(a, x.roll[i + 1])))) bad.push(['dca roll', c, w.length, sum('diff'), x.roll]); }
    } else if (c.type === 'robust') {
      const py = x.robust, sw = E.paramSweep(data, c.asset, opts, custom, c.grid);
      const t = E.sweepTable(sw), sp = E.sweepSplit(sw, py[0], c.obj), wf = E.sweepWalkForward(sw, py[1], c.step, c.obj);
      const sum = k => t.rows.reduce((a, r) => a + r[k], 0);
      const js = [py[0], py[1], E.dayToIso(sw.days[0]), t.windows, sw.def >= 0 ? sw.def : null, sum('cagr'), sum('mdd'), sum('uw'), t.windows ? sum('rollWin') : null, sum('trades'),
        sp.corr, sp.bestRank, sp.defRank, wf.summary.wf.cagr, wf.summary.bh.mdd, wf.blocks.length,
        E.sweepSuggest(sw, t.rows, c.obj).i, E.sweepWalkForward(sw, py[1], c.step, c.obj, 'plateau').summary.wf.cagr];
      const ok = js.every((v, i) => typeof v === 'number' && typeof py[i] === 'number' ? close(v, py[i]) : (n++, v === py[i]));
      if (!ok) bad.push(['robust', c.asset, c.grid, js, py]);
    } else {
      const cfg = { weights: c.weights, freq: c.freq, band: c.band, cashRate: c.cash, trend: c.rtrend };
      const r = E.rebalPeriod(data, cfg, c.start, c.end, opts, custom);
      const py = x.period;
      if (!py !== !!r.error) bad.push(['rebal 有無不同', c.start, c.end, py, r.error]);
      else if (py) {
        const js = [E.dayToIso(r.dayIdx[0]), r.main.eq[r.main.eq.length - 1], r.stats.mdd, r.main.trades, r.flat.eq[r.flat.eq.length - 1], r.stats.uw];
        if (js[0] !== py[0] || !close(js[1], py[1]) || !close(js[2], py[2]) || js[3] !== py[3] || !close(js[4], py[4]) || !close(js[5], py[5])) bad.push(['rebal', JSON.stringify(cfg), c.start, js, py]);
      }
      if (c.roll) { const rows = E.rebalWindows(data, cfg, E.rollingWins(data, c.roll), opts, custom);
        if (rows.length !== x.roll[0] || (rows.length && (!close(q50(rows.map(r => r.cagr)), x.roll[1]) || !close(q50(rows.map(r => r.uw)), x.roll[2])
          || !close(q50(rows.map(r => r.flatUw)), x.roll[3])))) bad.push(['rebal roll', rows.length, x.roll]); }
    }
  } catch (e) { bad.push(['js 例外', c.type, e.message, c]); }
}
console.log(`隨機 ${ref.length} 組、比對 ${n} 個數字，不一致 ${bad.length} 個；最大相對誤差 ${worst.toExponential(1)}`);
for (const b of bad.slice(0, 12)) console.log(' ', JSON.stringify(b).slice(0, 400));
