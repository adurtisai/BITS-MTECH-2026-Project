import { Component, ReactNode, useEffect, useMemo, useState } from "react";
import {
  Area, Bar, BarChart, CartesianGrid, Cell, ComposedChart, Legend, Line, LineChart, ReferenceLine,
  ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis, ZAxis,
} from "recharts";
import { ClsMetrics, ConfusionCounts, download, Metrics, MlCurves, MlMetricsEnvelope, MlMetricsResponse, mlMetrics, toCsv } from "../api";

const SKY = "#29b5e8", ORANGE = "#ff9f36", PURPLE = "#7d44cf", GREEN = "#3fb97c", RED = "#f0645a";
const MODEL_COLORS: Record<string, string> = { holt_winters: SKY, seasonal_naive: ORANGE, linear_weekday: PURPLE };
const MODEL_SHORT: Record<string, string> = { holt_winters: "Holt-Winters", seasonal_naive: "Seasonal naive", linear_weekday: "Linear + weekday" };

const fx = (v: unknown, d = 2) => typeof v === "number" ? v.toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: d }) : "-";
const pc = (v: unknown, d = 1) => typeof v === "number" ? `${(v * 100).toFixed(d)} %` : "-";
const pp = (v: unknown, d = 1) => typeof v === "number" ? `${v.toFixed(d)} %` : "-";
const label = (k: string) => k.replace(/_/g, " ");
const tip = { contentStyle: { background: "#18212b", border: "1px solid #3a4757", borderRadius: 8 }, labelStyle: { color: "#e6ebf0" } };

type Tab = "overview" | "forecast" | "detector" | "agreement" | "glossary";
const TABS: { id: Tab; label: string }[] = [
  { id: "overview", label: "Overview" }, { id: "forecast", label: "Forecast · regression" },
  { id: "detector", label: "Anomaly detector · classification" }, { id: "agreement", label: "Reference agreement & baseline" },
  { id: "glossary", label: "Metric guide" },
];

const GLOSSARY: { group: string; name: string; formula: string; meaning: string; better: string }[] = [
  { group: "Regression", name: "MAE", formula: "mean(|actual - predicted|)", meaning: "Average miss in credits.", better: "lower" },
  { group: "Regression", name: "MSE / RMSE", formula: "mean(e²) / √MSE", meaning: "Like MAE but punishes large misses.", better: "lower" },
  { group: "Regression", name: "Median AE / Max error", formula: "median(|e|) / max(|e|)", meaning: "Typical and worst single-day miss.", better: "lower" },
  { group: "Regression", name: "MAPE", formula: "mean(|e| / actual) over days with actual > 0", meaning: "Average % miss; inflated on near-zero days.", better: "lower" },
  { group: "Regression", name: "sMAPE", formula: "mean(2|e| / (|actual| + |predicted|))", meaning: "Symmetric % miss, bounded 0-200 %.", better: "lower" },
  { group: "Regression", name: "WAPE", formula: "Σ|e| / Σ actual", meaning: "Share of total spend that was mis-forecast; robust to small days.", better: "lower" },
  { group: "Regression", name: "MASE", formula: "MAE / MAE of in-sample seasonal naive", meaning: "< 1 beats last-week's-value; scale-free.", better: "lower (< 1 is good)" },
  { group: "Regression", name: "RMSLE", formula: "√mean((log1p p - log1p a)²)", meaning: "Relative error on a log scale.", better: "lower" },
  { group: "Regression", name: "R²", formula: "1 - Σe² / Σ(actual - mean)²", meaning: "Share of day-to-day variance explained.", better: "higher (1 is perfect)" },
  { group: "Regression", name: "Explained variance / Correlation", formula: "1 - var(e)/var(actual) / Pearson r", meaning: "Shape agreement, ignoring constant bias.", better: "higher" },
  { group: "Regression", name: "Bias", formula: "mean(predicted - actual)", meaning: "> 0 over-forecasts, < 0 under-forecasts.", better: "near 0" },
  { group: "Regression", name: "Interval coverage / width", formula: "share of actuals inside [lo, hi]", meaning: "Should match the nominal interval (e.g. 90 %).", better: "close to nominal; narrower at equal coverage" },
  { group: "Classification", name: "Confusion matrix", formula: "TP, FP, TN, FN", meaning: "Detector flag vs the true label for every scored day.", better: "-" },
  { group: "Classification", name: "Precision (PPV)", formula: "TP / (TP + FP)", meaning: "Of the days flagged, how many were real.", better: "higher" },
  { group: "Classification", name: "Recall (sensitivity, TPR)", formula: "TP / (TP + FN)", meaning: "Of the real anomalies, how many were caught.", better: "higher" },
  { group: "Classification", name: "Specificity (TNR) / FPR", formula: "TN / (TN + FP) / FP / (FP + TN)", meaning: "Normal days left alone / falsely flagged.", better: "specificity higher, FPR lower" },
  { group: "Classification", name: "FNR / FDR / NPV / FOR", formula: "FN/(FN+TP), FP/(FP+TP), TN/(TN+FN), FN/(FN+TN)", meaning: "Miss, false-discovery, negative-predictive and false-omission rates.", better: "FNR, FDR, FOR lower; NPV higher" },
  { group: "Classification", name: "Accuracy / Balanced accuracy", formula: "(TP+TN)/N / (recall + specificity)/2", meaning: "Accuracy is flattered by rare anomalies; balanced is not.", better: "higher" },
  { group: "Classification", name: "F1 / F2 / F0.5", formula: "2TP / (2TP + FP + FN) ; F2 favours recall, F0.5 precision", meaning: "Single score balancing precision and recall.", better: "higher" },
  { group: "Classification", name: "MCC", formula: "(TP·TN - FP·FN) / √((TP+FP)(TP+FN)(TN+FP)(TN+FN))", meaning: "Correlation of flag and label, robust to class imbalance.", better: "higher (-1 to 1)" },
  { group: "Classification", name: "Cohen's kappa", formula: "(po - pe) / (1 - pe)", meaning: "Agreement beyond chance.", better: "higher" },
  { group: "Classification", name: "Informedness / Markedness / G-mean / Jaccard", formula: "recall+spec-1 / prec+NPV-1 / √(recall·spec) / TP/(TP+FP+FN)", meaning: "Complementary balance scores.", better: "higher" },
  { group: "Classification", name: "ROC AUC", formula: "area under TPR vs FPR", meaning: "Ranking quality across every threshold; 0.5 is random.", better: "higher" },
  { group: "Classification", name: "PR AUC (average precision)", formula: "area under precision vs recall", meaning: "Ranking quality when anomalies are rare.", better: "higher" },
];

function Kpi({ title, value, sub, tone }: { title: string; value: string; sub?: string; tone?: "good" | "warn" | "bad" }) {
  return (
    <div className="card kpi">
      <div className="kpi-title">{title}</div>
      <div className="kpi-value" style={tone ? { color: tone === "good" ? GREEN : tone === "warn" ? ORANGE : RED } : undefined}>{value}</div>
      {sub && <div className="kpi-sub">{sub}</div>}
    </div>
  );
}

function Panel({ title, note, children, action }: { title: string; note?: string; children: React.ReactNode; action?: React.ReactNode }) {
  return (
    <section className="card" style={{ marginTop: 18 }}>
      <div className="card-head"><h3>{title}</h3>{note && <span className="muted">{note}</span>}{action}</div>
      {children}
    </section>
  );
}

function Grid({ children }: { children: React.ReactNode }) {
  return <div className="grid2">{children}</div>;
}

function Table({ rows, columns, format = {}, best }: {
  rows: Record<string, unknown>[]; columns: string[]; format?: Record<string, (v: unknown) => string>; best?: Record<string, "min" | "max">;
}) {
  const winner = (c: string) => {
    if (!best?.[c]) return undefined;
    const vals = rows.map(r => r[c]).filter((v): v is number => typeof v === "number");
    return vals.length ? (best[c] === "min" ? Math.min(...vals) : Math.max(...vals)) : undefined;
  };
  const wins = Object.fromEntries(columns.map(c => [c, winner(c)]));
  return (
    <div className="scroll-x">
      <table>
        <thead><tr>{columns.map(c => <th key={c}>{label(c)}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => (
          <tr key={i}>{columns.map(c => (
            <td key={c} className="wrap" style={wins[c] !== undefined && r[c] === wins[c] ? { color: GREEN, fontWeight: 600 } : undefined}>
              {(format[c] ?? ((v: unknown) => typeof v === "number" ? fx(v, 3) : String(v ?? "-")))(r[c])}
            </td>))}</tr>
        ))}</tbody>
      </table>
    </div>
  );
}

function ConfusionMatrix({ c, positive = "Anomaly", negative = "Normal", actualLabel = "Actual", predictedLabel = "Predicted by detector" }: {
  c: ConfusionCounts; positive?: string; negative?: string; actualLabel?: string; predictedLabel?: string;
}) {
  const max = Math.max(c.tp, c.fp, c.tn, c.fn, 1);
  const cell = (n: number, good: boolean, name: string, rowTotal: number) => (
    <div className="cm-cell" style={{ background: `${good ? "rgba(63,185,124," : "rgba(240,100,90,"}${(0.12 + 0.6 * n / max).toFixed(2)})` }}>
      <div className="cm-name">{name}</div>
      <div className="cm-n">{n.toLocaleString()}</div>
      <div className="cm-p">{rowTotal ? `${(n / rowTotal * 100).toFixed(1)} % of actual` : "-"}</div>
    </div>
  );
  return (
    <div className="cm">
      <div className="cm-axis cm-top">{predictedLabel}</div>
      <div className="cm-grid">
        <div />
        <div className="cm-head">{positive}</div>
        <div className="cm-head">{negative}</div>
        <div className="cm-head cm-side">{actualLabel}<br />{positive}</div>
        {cell(c.tp, true, "True positive", c.tp + c.fn)}
        {cell(c.fn, false, "False negative", c.tp + c.fn)}
        <div className="cm-head cm-side">{actualLabel}<br />{negative}</div>
        {cell(c.fp, false, "False positive", c.fp + c.tn)}
        {cell(c.tn, true, "True negative", c.fp + c.tn)}
      </div>
    </div>
  );
}

const CLS_BARS: [string, string][] = [
  ["precision", "Precision"], ["recall", "Recall"], ["specificity", "Specificity"], ["npv", "NPV"], ["accuracy", "Accuracy"],
  ["balanced_accuracy", "Balanced acc."], ["f1", "F1"], ["f2", "F2"], ["f0_5", "F0.5"], ["jaccard", "Jaccard"], ["g_mean", "G-mean"],
  ["fowlkes_mallows", "Fowlkes-Mallows"],
];

function ClassificationBlock({ m, positive, negative, actualLabel, predictedLabel }: {
  m: ClsMetrics; positive?: string; negative?: string; actualLabel?: string; predictedLabel?: string;
}) {
  const bars = CLS_BARS.map(([k, name]) => ({ name, value: typeof m[k] === "number" ? (m[k] as number) : 0 }));
  const signed = ["mcc", "cohen_kappa", "informedness", "markedness"].map(k => ({ k, v: m[k] }));
  const rates: [string, unknown][] = [["FPR", m.fpr], ["FNR", m.fnr], ["FDR", m.fdr], ["FOR", m.for]];
  return (
    <Grid>
      <section className="card">
        <div className="card-head"><h3>Confusion matrix</h3><span className="muted">{m.n.toLocaleString()} scored days</span></div>
        <ConfusionMatrix c={m.confusion} positive={positive} negative={negative} actualLabel={actualLabel} predictedLabel={predictedLabel} />
        <div className="chips">
          {signed.map(s => <span key={s.k} className="chip"><b>{label(s.k)}</b> {fx(s.v, 3)}</span>)}
          {rates.map(([k, v]) => <span key={k} className="chip"><b>{k}</b> {pc(v)}</span>)}
          <span className="chip"><b>prevalence</b> {pc(m.prevalence)}</span>
          <span className="chip"><b>flag rate</b> {pc(m.predicted_positive_rate)}</span>
        </div>
      </section>
      <section className="card">
        <div className="card-head"><h3>Metric profile</h3><span className="muted">0 - 100 %</span></div>
        <ResponsiveContainer width="100%" height={330}>
          <BarChart data={bars} layout="vertical" margin={{ left: 24, right: 24 }}>
            <CartesianGrid strokeDasharray="3 3" />
            <XAxis type="number" domain={[0, 1]} tickFormatter={v => `${Math.round(v * 100)}%`} />
            <YAxis type="category" dataKey="name" width={110} tick={{ fontSize: 12 }} />
            <Tooltip {...tip} formatter={(v: number) => pc(v)} />
            <Bar dataKey="value" radius={[0, 4, 4, 0]}>{bars.map((b, i) => <Cell key={i} fill={b.value >= 0.9 ? GREEN : b.value >= 0.7 ? SKY : b.value >= 0.5 ? ORANGE : RED} />)}</Bar>
          </BarChart>
        </ResponsiveContainer>
      </section>
    </Grid>
  );
}

function CurvePanels({ curves }: { curves: MlCurves }) {
  return (
    <Grid>
      <section className="card">
        <div className="card-head"><h3>ROC curve</h3><span className="muted">AUC {fx(curves.roc_auc, 3)}</span></div>
        <ResponsiveContainer width="100%" height={300}>
          <ComposedChart data={curves.roc} margin={{ left: 4, right: 16 }}>
            <CartesianGrid strokeDasharray="3 3" />
            <XAxis type="number" dataKey="fpr" domain={[0, 1]} label={{ value: "False positive rate", position: "insideBottom", offset: -4 }} />
            <YAxis type="number" domain={[0, 1]} label={{ value: "True positive rate", angle: -90, position: "insideLeft" }} />
            <Tooltip {...tip} formatter={(v: number) => fx(v, 3)} />
            <ReferenceLine segment={[{ x: 0, y: 0 }, { x: 1, y: 1 }]} stroke="#7d8894" strokeDasharray="5 4" />
            <Area type="stepAfter" dataKey="tpr" stroke={SKY} fill={SKY} fillOpacity={0.18} strokeWidth={2} dot={false} />
          </ComposedChart>
        </ResponsiveContainer>
      </section>
      <section className="card">
        <div className="card-head"><h3>Precision-recall curve</h3><span className="muted">AP {fx(curves.pr_auc, 3)}</span></div>
        <ResponsiveContainer width="100%" height={300}>
          <ComposedChart data={curves.pr} margin={{ left: 4, right: 16 }}>
            <CartesianGrid strokeDasharray="3 3" />
            <XAxis type="number" dataKey="recall" domain={[0, 1]} label={{ value: "Recall", position: "insideBottom", offset: -4 }} />
            <YAxis type="number" domain={[0, 1]} label={{ value: "Precision", angle: -90, position: "insideLeft" }} />
            <Tooltip {...tip} formatter={(v: number) => fx(v, 3)} />
            <ReferenceLine y={curves.baseline_precision ?? 0} stroke="#7d8894" strokeDasharray="5 4" label={{ value: "no-skill", fill: "#7d8894", fontSize: 11 }} />
            <Area type="stepAfter" dataKey="precision" stroke={GREEN} fill={GREEN} fillOpacity={0.18} strokeWidth={2} dot={false} />
          </ComposedChart>
        </ResponsiveContainer>
      </section>
    </Grid>
  );
}

// ---------------------------------------------------------------- tabs
function Overview({ d, go }: { d: MlMetricsResponse; go: (t: Tab) => void }) {
  const f = d.forecast, s = d.anomaly.reference;
  const hw = f.available ? f.overall[f.primary] : undefined;
  const naive = f.available ? f.overall.seasonal_naive : undefined;
  const skill = hw?.mae && naive?.mae ? (1 - hw.mae / naive.mae) * 100 : undefined;
  const cmp = f.available ? ["mae", "rmse"].map(k => ({ metric: k.toUpperCase(), ...Object.fromEntries(Object.entries(f.overall).map(([m, v]) => [m, v[k]])) })) : [];
  return (
    <>
      <div className="note">
        <strong>How quality is measured.</strong> Forecasts are scored with a rolling-origin backtest (refit in the past, predict days the model has not seen).
        The anomaly detector is scored on real history with spikes of known size injected, so every day has a true label; it is also compared with independent
        STL / IsolationForest detectors. Snowflake ML ({d.snowflake_ml.eligible ? "enabled" : "not enabled"}) builds billable models and is not backtested here.
      </div>
      <h3 style={{ marginTop: 22 }}>Forecast quality <span className="muted">· Holt-Winters on {f.headline_series ?? "TOTAL"}, {f.horizon_days ?? "-"}-day horizon</span></h3>
      {f.available && hw ? (
        <section className="kpis llm-kpis" style={{ marginTop: 0 }}>
          <Kpi title="MAE" value={`${fx(hw.mae)} cr`} sub={`${d.currency} ${fx(hw.mae_usd)} per day`} />
          <Kpi title="RMSE" value={`${fx(hw.rmse)} cr`} sub={`${d.currency} ${fx(hw.rmse_usd)}`} />
          <Kpi title="WAPE" value={pp(hw.wape_pct)} sub={`MAPE ${pp(hw.mape_pct)} · sMAPE ${pp(hw.smape_pct)}`}
               tone={(hw.wape_pct ?? 99) < 10 ? "good" : (hw.wape_pct ?? 99) < 25 ? "warn" : "bad"} />
          <Kpi title="R²" value={fx(hw.r2, 3)} sub={`MASE ${fx(hw.mase, 2)}`} tone={(hw.r2 ?? 0) > 0.8 ? "good" : (hw.r2 ?? 0) > 0.5 ? "warn" : "bad"} />
          <Kpi title="Bias" value={`${(hw.bias ?? 0) > 0 ? "+" : ""}${fx(hw.bias)} cr`} sub={(hw.bias ?? 0) > 0 ? "over-forecasts" : "under-forecasts"} />
          <Kpi title="Interval coverage" value={pp(hw.interval_coverage_pct)} sub={`nominal ${(f.interval * 100).toFixed(0)} %`} />
          <Kpi title="Skill vs seasonal naive" value={skill === undefined ? "-" : `${skill > 0 ? "+" : ""}${skill.toFixed(1)} %`}
               sub="MAE improvement" tone={skill === undefined ? undefined : skill > 0 ? "good" : "bad"} />
          <Kpi title="Backtest" value={`${f.folds} folds`} sub={`${hw.n} predictions`} />
        </section>
      ) : <div className="note">{f.reason ?? "Forecast backtest unavailable."}</div>}
      {f.available && (
        <Panel title="Model comparison" note="MAE and RMSE in credits (lower is better)" action={<button className="link" onClick={() => go("forecast")}>Full forecast metrics →</button>}>
          <ResponsiveContainer width="100%" height={240}>
            <BarChart data={cmp}><CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="metric" /><YAxis /><Tooltip {...tip} formatter={(v: number) => fx(v)} /><Legend formatter={(v: string) => MODEL_SHORT[v] ?? v} />
              {Object.keys(f.models).map(m => <Bar key={m} dataKey={m} fill={MODEL_COLORS[m]} radius={[4, 4, 0, 0]} />)}</BarChart>
          </ResponsiveContainer>
        </Panel>
      )}
      <h3 style={{ marginTop: 26 }}>Anomaly detector quality <span className="muted">· same-weekday robust z, injected-spike benchmark</span></h3>
      {s.available ? (
        <>
          <section className="kpis llm-kpis" style={{ marginTop: 0 }}>
            <Kpi title="Precision" value={pc(s.overall.precision)} sub="flagged days that were real" />
            <Kpi title="Recall" value={pc(s.overall.recall)} sub="real spikes caught" tone={(s.overall.recall ?? 0) > 0.85 ? "good" : "warn"} />
            <Kpi title="F1" value={fx(s.overall.f1, 3)} sub={`F2 ${fx(s.overall.f2, 3)} · F0.5 ${fx(s.overall.f0_5, 3)}`} />
            <Kpi title="MCC" value={fx(s.overall.mcc, 3)} sub={`kappa ${fx(s.overall.cohen_kappa, 3)}`} />
            <Kpi title="Specificity" value={pc(s.overall.specificity)} sub={`FPR ${pc(s.overall.fpr)}`} />
            <Kpi title="Balanced accuracy" value={pc(s.overall.balanced_accuracy)} sub={`accuracy ${pc(s.overall.accuracy)}`} />
            <Kpi title="ROC AUC" value={fx(s.curves?.roc_auc, 3)} sub={`PR AUC ${fx(s.curves?.pr_auc, 3)}`} />
            <Kpi title="Best F1 threshold" value={fx(s.best_f1_threshold, 1)} sub={`configured ${fx(s.threshold, 1)}`} />
          </section>
          <Panel title="Confusion matrix" action={<button className="link" onClick={() => go("detector")}>Full detector metrics →</button>}>
            <ConfusionMatrix c={s.overall.confusion} />
          </Panel>
        </>
      ) : <div className="note">{s.reason ?? "Detector benchmark unavailable."}</div>}
    </>
  );
}

function ForecastTab({ d }: { d: MlMetricsResponse }) {
  const f = d.forecast;
  const [fold, setFold] = useState<number>(f.available ? f.folds : 1);
  const [metric, setMetric] = useState<"mae" | "rmse">("mae");
  if (!f.available) return <div className="note">{f.reason}</div>;
  const hw = f.overall[f.primary];
  const models = Object.keys(f.models);
  const allKeys = ["n", "mae", "mse", "rmse", "median_ae", "max_error", "mape_pct", "smape_pct", "wape_pct", "mase", "rmsle", "r2", "explained_variance",
    "correlation", "bias", "bias_pct", "nrmse_pct", "interval_coverage_pct", "interval_avg_width"];
  const lowerBetter = new Set(["mae", "mse", "rmse", "median_ae", "max_error", "mape_pct", "smape_pct", "wape_pct", "mase", "rmsle", "nrmse_pct"]);
  const higherBetter = new Set(["r2", "explained_variance", "correlation"]);
  const metricRows = allKeys.map(k => ({
    metric: k, ...Object.fromEntries(models.map(m => [m, f.overall[m][k]])),
    best: lowerBetter.has(k) || higherBetter.has(k)
      ? models.reduce((a, b) => {
          const av = f.overall[a][k], bv = f.overall[b][k];
          if (typeof av !== "number") return b; if (typeof bv !== "number") return a;
          return (lowerBetter.has(k) ? bv < av : bv > av) ? b : a;
        }) : "",
  }));
  const foldPoints = f.points.filter(p => p.fold === fold).map(p => ({ ...p, band: [p.lo, p.hi] }));
  const scatter = f.points.map(p => ({ actual: p.actual, predicted: p.holt_winters, ds: p.ds }));
  const axisMax = Math.ceil(Math.max(1, ...scatter.flatMap(p => [p.actual, p.predicted])));
  const pctBars = ["mape_pct", "smape_pct", "wape_pct"].map(k => ({ metric: label(k).replace(" pct", ""), ...Object.fromEntries(models.map(m => [m, f.overall[m][k]])) }));
  const resid = f.residual_histogram;
  return (
    <>
      <section className="kpis llm-kpis" style={{ marginTop: 0 }}>
        <Kpi title="MAE" value={fx(hw.mae)} sub={`${d.currency} ${fx(hw.mae_usd)}`} />
        <Kpi title="RMSE" value={fx(hw.rmse)} sub={`MSE ${fx(hw.mse)}`} />
        <Kpi title="Median AE" value={fx(hw.median_ae)} sub={`max ${fx(hw.max_error)}`} />
        <Kpi title="MAPE" value={pp(hw.mape_pct)} sub={`sMAPE ${pp(hw.smape_pct)}`} />
        <Kpi title="WAPE" value={pp(hw.wape_pct)} sub={`NRMSE ${pp(hw.nrmse_pct)}`} />
        <Kpi title="MASE" value={fx(hw.mase, 3)} sub={(hw.mase ?? 9) < 1 ? "beats seasonal naive" : "worse than seasonal naive"} tone={(hw.mase ?? 9) < 1 ? "good" : "bad"} />
        <Kpi title="R²" value={fx(hw.r2, 3)} sub={`explained var ${fx(hw.explained_variance, 3)} · r ${fx(hw.correlation, 3)}`} />
        <Kpi title="Interval coverage" value={pp(hw.interval_coverage_pct)} sub={`nominal ${(f.interval * 100).toFixed(0)} % · width ${fx(hw.interval_avg_width)}`} />
      </section>

      <Panel title="Model comparison" note={`${f.headline_series} · ${f.folds} rolling origins × ${f.horizon_days}-day horizon · best value in green`}
             action={<button className="link" onClick={() => download("ml_forecast_metrics.csv", toCsv(metricRows))}>Export CSV</button>}>
        <Table rows={metricRows} columns={["metric", ...models, "best"]}
               format={{ metric: v => label(String(v)), best: v => (v ? MODEL_SHORT[String(v)] : "-") }} />
        <Grid>
          <div>
            <div className="muted" style={{ margin: "14px 0 6px" }}>Absolute error (credits)</div>
            <ResponsiveContainer width="100%" height={250}>
              <BarChart data={["mae", "rmse", "median_ae", "max_error"].map(k => ({ metric: label(k), ...Object.fromEntries(models.map(m => [m, f.overall[m][k]])) }))}>
                <CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="metric" /><YAxis /><Tooltip {...tip} formatter={(v: number) => fx(v)} />
                <Legend formatter={(v: string) => MODEL_SHORT[v] ?? v} />
                {models.map(m => <Bar key={m} dataKey={m} fill={MODEL_COLORS[m]} radius={[4, 4, 0, 0]} />)}
              </BarChart>
            </ResponsiveContainer>
          </div>
          <div>
            <div className="muted" style={{ margin: "14px 0 6px" }}>Percentage error</div>
            <ResponsiveContainer width="100%" height={250}>
              <BarChart data={pctBars}>
                <CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="metric" /><YAxis unit="%" /><Tooltip {...tip} formatter={(v: number) => pp(v)} />
                <Legend formatter={(v: string) => MODEL_SHORT[v] ?? v} />
                {models.map(m => <Bar key={m} dataKey={m} fill={MODEL_COLORS[m]} radius={[4, 4, 0, 0]} />)}
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Grid>
      </Panel>

      <Panel title="Predicted vs actual over time" note="Each backtest fold predicts days the model never saw"
             action={<label className="fld" style={{ minWidth: 150 }}><span>Fold</span>
               <select value={fold} onChange={e => setFold(Number(e.target.value))}>
                 {f.by_fold.map(b => <option key={String(b.fold)} value={Number(b.fold)}>#{String(b.fold)} · from {String(b.origin)}</option>)}
               </select></label>}>
        <ResponsiveContainer width="100%" height={300}>
          <ComposedChart data={foldPoints}>
            <CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="ds" tickFormatter={v => String(v).slice(5)} /><YAxis />
            <Tooltip {...tip} formatter={(v: number | number[]) => Array.isArray(v) ? `${fx(v[0])} - ${fx(v[1])}` : fx(v)} />
            <Legend formatter={(v: string) => v === "band" ? `${(f.interval * 100).toFixed(0)} % interval` : (MODEL_SHORT[v] ?? v)} />
            <Area dataKey="band" stroke="none" fill={SKY} fillOpacity={0.15} />
            <Line dataKey="actual" stroke="#e6ebf0" strokeWidth={2.5} dot={{ r: 3 }} />
            {models.map(m => <Line key={m} dataKey={m} stroke={MODEL_COLORS[m]} strokeWidth={2} dot={false} strokeDasharray={m === f.primary ? undefined : "5 4"} />)}
          </ComposedChart>
        </ResponsiveContainer>
      </Panel>

      <Grid>
        <section className="card">
          <div className="card-head"><h3>Actual vs predicted</h3><span className="muted">Holt-Winters · diagonal = perfect</span></div>
          <ResponsiveContainer width="100%" height={320}>
            <ScatterChart margin={{ left: 4, right: 16 }}>
              <CartesianGrid strokeDasharray="3 3" />
              <XAxis type="number" dataKey="actual" name="Actual" domain={[0, axisMax]} label={{ value: "Actual credits", position: "insideBottom", offset: -4 }} />
              <YAxis type="number" dataKey="predicted" name="Predicted" domain={[0, axisMax]} label={{ value: "Predicted", angle: -90, position: "insideLeft" }} />
              <ZAxis range={[40, 40]} />
              <Tooltip {...tip} cursor={{ strokeDasharray: "3 3" }} formatter={(v: number) => fx(v)} />
              <ReferenceLine segment={[{ x: 0, y: 0 }, { x: axisMax, y: axisMax }]} stroke={ORANGE} strokeDasharray="5 4" />
              <Scatter data={scatter} fill={SKY} fillOpacity={0.65} />
            </ScatterChart>
          </ResponsiveContainer>
        </section>
        <section className="card">
          <div className="card-head"><h3>Residual distribution</h3><span className="muted">actual − predicted, credits</span></div>
          <ResponsiveContainer width="100%" height={320}>
            <BarChart data={resid}>
              <CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="mid" tickFormatter={v => fx(v, 0)} /><YAxis allowDecimals={false} />
              <Tooltip {...tip} labelFormatter={v => `≈ ${fx(v)} credits`} />
              <ReferenceLine x={resid.reduce((best, r) => Math.abs(r.mid) < Math.abs(best.mid) ? r : best, resid[0]).mid} stroke={ORANGE} />
              <Bar dataKey="count" radius={[4, 4, 0, 0]}>{resid.map((r, i) => <Cell key={i} fill={r.mid >= 0 ? SKY : PURPLE} />)}</Bar>
            </BarChart>
          </ResponsiveContainer>
        </section>
      </Grid>

      <Grid>
        <section className="card">
          <div className="card-head"><h3>Error by forecast horizon</h3>
            <div className="seg">{(["mae", "rmse"] as const).map(k => <button key={k} className={metric === k ? "on" : ""} onClick={() => setMetric(k)}>{k}</button>)}</div></div>
          <ResponsiveContainer width="100%" height={300}>
            <LineChart data={f.by_horizon}>
              <CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="h" label={{ value: "Days ahead", position: "insideBottom", offset: -4 }} /><YAxis />
              <Tooltip {...tip} formatter={(v: number) => fx(v)} /><Legend formatter={(v: string) => MODEL_SHORT[v.replace(`_${metric}`, "")] ?? v} />
              {models.map(m => <Line key={m} dataKey={`${m}_${metric}`} stroke={MODEL_COLORS[m]} strokeWidth={2} dot={false} />)}
            </LineChart>
          </ResponsiveContainer>
        </section>
        <section className="card">
          <div className="card-head"><h3>Error by backtest fold</h3><span className="muted">MAE per origin</span></div>
          <ResponsiveContainer width="100%" height={300}>
            <BarChart data={f.by_fold}>
              <CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="origin" tickFormatter={v => String(v).slice(5)} /><YAxis />
              <Tooltip {...tip} formatter={(v: number) => fx(v)} /><Legend formatter={(v: string) => MODEL_SHORT[v.replace("_mae", "")] ?? v} />
              {models.map(m => <Bar key={m} dataKey={`${m}_mae`} fill={MODEL_COLORS[m]} radius={[4, 4, 0, 0]} />)}
            </BarChart>
          </ResponsiveContainer>
        </section>
      </Grid>

      <Panel title="Horizon-total accuracy" note="Absolute % error of the summed forecast over the horizon, per fold">
        <ResponsiveContainer width="100%" height={240}>
          <BarChart data={f.by_fold}>
            <CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="origin" tickFormatter={v => String(v).slice(5)} /><YAxis unit="%" />
            <Tooltip {...tip} formatter={(v: number) => pp(v)} /><Legend formatter={(v: string) => MODEL_SHORT[v.replace("_total_ape_pct", "")] ?? v} />
            {models.map(m => <Bar key={m} dataKey={`${m}_total_ape_pct`} fill={MODEL_COLORS[m]} radius={[4, 4, 0, 0]} />)}
          </BarChart>
        </ResponsiveContainer>
      </Panel>

      <Panel title="Per-series accuracy" note="Holt-Winters unless noted; skill = MAE improvement over seasonal naive"
             action={<button className="link" onClick={() => download("ml_forecast_per_series.csv", toCsv(f.per_series.map(s => ({
               series: s.series, folds: s.folds, ...Object.fromEntries(Object.entries(s.models[f.primary]).map(([k, v]) => [k, v])), skill_vs_naive_pct: s.skill_vs_naive_pct, best_model: s.best_model }))))}>Export CSV</button>}>
        <Table rows={f.per_series.map(s => ({ series: s.series, predictions: s.n, ...pickMetrics(s.models[f.primary], ["mae", "rmse", "mape_pct", "smape_pct", "wape_pct", "mase", "r2", "bias", "interval_coverage_pct"]),
          skill_vs_naive_pct: s.skill_vs_naive_pct, best_model: s.best_model }))}
               columns={["series", "predictions", "mae", "rmse", "mape_pct", "smape_pct", "wape_pct", "mase", "r2", "bias", "interval_coverage_pct", "skill_vs_naive_pct", "best_model"]}
               format={{ series: v => String(v), best_model: v => MODEL_SHORT[String(v)] ?? String(v), predictions: v => String(v) }} />
      </Panel>
    </>
  );
}

const pickMetrics = (m: Metrics, keys: string[]) => Object.fromEntries(keys.map(k => [k, m[k]]));

function DetectorTab({ d }: { d: MlMetricsResponse }) {
  const s = d.anomaly.reference;
  if (!s.available) return <div className="note">{s.reason}</div>;
  return (
    <>
      <div className="note">
        <strong>Benchmark.</strong> {s.trials} trials × {s.series.length} series ({s.series.join(", ")}): {s.spikes_per_trial} spikes per trial, each day's credits ×{" "}
        {s.spike_factors.join(" / ")}, scored by the production same-weekday robust-z rule (z &gt; {s.threshold}, credits ≥ {s.min_credits}).
        {" "}{s.ambiguous_days_excluded.toLocaleString()} day(s) the independent STL reference already flagged on the clean series were excluded because their true label is unknown.
      </div>
      <ClassificationBlock m={s.overall} />
      {s.curves && <CurvePanels curves={s.curves} />}
      <Grid>
        <section className="card">
          <div className="card-head"><h3>Threshold sweep</h3><span className="muted">configured {s.threshold} · best F1 at {s.best_f1_threshold}</span></div>
          <ResponsiveContainer width="100%" height={300}>
            <LineChart data={s.threshold_sweep}>
              <CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="threshold" /><YAxis domain={[0, 1]} tickFormatter={v => `${Math.round(v * 100)}%`} />
              <Tooltip {...tip} formatter={(v: number) => pc(v)} /><Legend />
              <ReferenceLine x={s.threshold} stroke={ORANGE} strokeDasharray="5 4" />
              <Line dataKey="precision" stroke={GREEN} strokeWidth={2} /><Line dataKey="recall" stroke={SKY} strokeWidth={2} />
              <Line dataKey="f1" stroke={PURPLE} strokeWidth={2} /><Line dataKey="fpr" stroke={RED} strokeWidth={2} strokeDasharray="5 4" />
            </LineChart>
          </ResponsiveContainer>
        </section>
        <section className="card">
          <div className="card-head"><h3>Recall by spike size</h3><span className="muted">share of injected spikes detected</span></div>
          <ResponsiveContainer width="100%" height={300}>
            <BarChart data={s.recall_by_spike_size}>
              <CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="label" /><YAxis domain={[0, 1]} tickFormatter={v => `${Math.round(v * 100)}%`} />
              <Tooltip {...tip} formatter={(v: number) => pc(v)} />
              <Bar dataKey="recall" radius={[4, 4, 0, 0]}>{s.recall_by_spike_size.map((r, i) => <Cell key={i} fill={r.recall >= 0.9 ? GREEN : r.recall >= 0.6 ? ORANGE : RED} />)}</Bar>
            </BarChart>
          </ResponsiveContainer>
        </section>
      </Grid>
      <Panel title="Threshold sweep table" note="Pick the threshold that matches your tolerance for false alarms vs misses"
             action={<button className="link" onClick={() => download("ml_threshold_sweep.csv", toCsv(s.threshold_sweep))}>Export CSV</button>}>
        <Table rows={s.threshold_sweep} columns={["threshold", "tp", "fp", "tn", "fn", "precision", "recall", "f1", "fpr", "mcc"]}
               format={{ threshold: v => String(v), tp: v => String(v), fp: v => String(v), tn: v => String(v), fn: v => String(v) }}
               best={{ f1: "max", mcc: "max" }} />
      </Panel>
      <Panel title="Per-series detector metrics">
        <Table rows={s.per_series} columns={["series", "tp", "fp", "tn", "fn", "precision", "recall", "f1", "mcc", "fpr"]}
               format={{ series: v => String(v), tp: v => String(v), fp: v => String(v), tn: v => String(v), fn: v => String(v) }} />
      </Panel>
    </>
  );
}

const REF_NAMES: Record<string, string> = { stl: "STL residual detector", isolation_forest: "IsolationForest on residuals" };

function AgreementTab({ d }: { d: MlMetricsResponse }) {
  const a = d.anomaly.agreement, b = d.anomaly.baseline;
  return (
    <>
      <div className="note">
        <strong>Agreement, not accuracy.</strong> There are no human labels, so the detector's flags on the last {a.window_days} days of real history are compared
        with independent statistical detectors. High agreement means the methods corroborate each other; disagreement shows where to look.
      </div>
      {Object.entries(a.references).map(([key, r]) => (
        <div key={key}>
          <h3 style={{ marginTop: 24 }}>vs {REF_NAMES[key] ?? key}</h3>
          {r.available && r.overall ? (
            <>
              <ClassificationBlock m={r.overall} positive="Flagged" negative="Not flagged" actualLabel="Reference" predictedLabel="Robust-z detector" />
              <Panel title="Per-series agreement">
                <Table rows={r.per_series ?? []} columns={["series", "tp", "fp", "tn", "fn", "precision", "recall", "f1", "accuracy"]}
                       format={{ series: v => String(v), tp: v => String(v), fp: v => String(v), tn: v => String(v), fn: v => String(v) }} />
              </Panel>
            </>
          ) : <div className="note">{r.reason ?? "Unavailable."}</div>}
        </div>
      ))}
      <h3 style={{ marginTop: 28 }}>Detector baseline accuracy <span className="muted">· same-weekday median as the expected value (regression)</span></h3>
      {b.available && b.overall ? (
        <>
          <section className="kpis llm-kpis" style={{ marginTop: 0 }}>
            <Kpi title="MAE" value={fx(b.overall.mae)} sub={`RMSE ${fx(b.overall.rmse)}`} />
            <Kpi title="MAPE" value={pp(b.overall.mape_pct)} sub={`sMAPE ${pp(b.overall.smape_pct)}`} />
            <Kpi title="WAPE" value={pp(b.overall.wape_pct)} sub={`bias ${fx(b.overall.bias)}`} />
            <Kpi title="R²" value={fx(b.overall.r2, 3)} sub={`${b.overall.n} days · ${b.headline_series}`} />
          </section>
          <Panel title="Actual vs expected (same-weekday median)" note={b.headline_series}>
            <ResponsiveContainer width="100%" height={300}>
              <LineChart data={b.points}>
                <CartesianGrid strokeDasharray="3 3" /><XAxis dataKey="ds" tickFormatter={v => String(v).slice(5)} minTickGap={24} /><YAxis />
                <Tooltip {...tip} formatter={(v: number) => fx(v)} /><Legend />
                <Line dataKey="actual" stroke="#e6ebf0" strokeWidth={2} dot={false} /><Line dataKey="expected" stroke={SKY} strokeWidth={2} dot={false} strokeDasharray="5 4" />
              </LineChart>
            </ResponsiveContainer>
          </Panel>
          <Panel title="Per-series baseline error">
            <Table rows={b.per_series ?? []} columns={["series", "n", "mae", "rmse", "mape_pct", "wape_pct", "r2", "bias"]} format={{ series: v => String(v), n: v => String(v) }} />
          </Panel>
        </>
      ) : <div className="note">{b.reason}</div>}
    </>
  );
}

function Glossary() {
  return (
    <Panel title="Metric guide" note="What every number on this page means">
      <Table rows={GLOSSARY} columns={["group", "name", "formula", "meaning", "better"]}
             format={{ group: v => String(v), name: v => String(v), formula: v => String(v), meaning: v => String(v), better: v => String(v) }} />
    </Panel>
  );
}

function Skeleton({ message }: { message: string }) {
  const box = (h: number) => <div className="skeleton" style={{ height: h }} />;
  return (
    <div aria-busy="true">
      <div className="note"><span className="spinner" /> {message}</div>
      <section className="kpis llm-kpis" style={{ marginTop: 0 }}>
        {Array.from({ length: 8 }, (_, i) => <div key={i} className="card kpi">{box(14)}<div style={{ height: 10 }} />{box(30)}</div>)}
      </section>
      <Grid>
        <section className="card">{box(18)}<div style={{ height: 14 }} />{box(260)}</section>
        <section className="card">{box(18)}<div style={{ height: 14 }} />{box(260)}</section>
      </Grid>
    </div>
  );
}

class Boundary extends Component<{ children: ReactNode }, { error?: Error }> {
  state: { error?: Error } = {};
  static getDerivedStateFromError(error: Error) { return { error }; }
  render() {
    return this.state.error
      ? <div className="error">This view failed to render: {this.state.error.message}. Use "Re-run evaluation" or export the JSON.</div>
      : this.props.children;
  }
}

const ago = (t: number | null) => {
  if (!t) return "never";
  const s = Math.max(0, Date.now() / 1000 - t);
  return s < 90 ? "just now" : s < 5400 ? `${Math.round(s / 60)} min ago` : s < 129600 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} d ago`;
};

export default function MlModelMetrics() {
  const [env, setEnv] = useState<MlMetricsEnvelope>();
  const [error, setError] = useState<string>();
  const [tab, setTab] = useState<Tab>("overview");

  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = (first: Promise<MlMetricsEnvelope>) => first.then(r => {
      if (!live) return;
      setEnv(r);
      setError(undefined);
      if (r.status === "computing" || r.status === "refreshing") timer = setTimeout(() => poll(mlMetrics.get()), 3000);
    }).catch(e => { if (live) setError((e as Error).message); });
    poll(mlMetrics.get());
    return () => { live = false; clearTimeout(timer); };
  }, []);

  const rerun = () => {
    setError(undefined);
    mlMetrics.refresh().then(r => {
      setEnv(r);
      const loop = () => mlMetrics.get().then(x => { setEnv(x); if (x.status === "computing" || x.status === "refreshing") setTimeout(loop, 3000); }).catch(e => setError((e as Error).message));
      setTimeout(loop, 3000);
    }).catch(e => setError((e as Error).message));
  };

  const data = env?.data ?? undefined;
  const working = env?.status === "computing" || env?.status === "refreshing";
  const summary = useMemo(() => data ? `${data.history.days} days of history (${data.history.first_date ?? "?"} → ${data.history.last_date ?? "?"})` : "", [data]);

  return (
    <div>
      <header className="page-head">
        <div>
          <h2>ML Model Metrics</h2>
          <p className="muted">
            Quality of every ML calculation the Cost Agent makes: regression metrics and a backtest for the forecast, classification metrics and a
            confusion matrix for the anomaly detector. Computed on the local daily cost history{summary && <> · {summary}</>}.
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          {env?.computed_at && <span className="muted">Stored result · computed {ago(env.computed_at)}</span>}
          {data && <button className="link" onClick={() => download("ml_model_metrics.json", JSON.stringify(data, null, 2), "application/json")}>Export JSON</button>}
          <button onClick={rerun} disabled={working} aria-busy={working}>{working ? "Evaluating…" : "Re-run evaluation"}</button>
        </div>
      </header>
      {error && <div className="error">{error}</div>}
      {env?.error && <div className="error">Last evaluation failed: {env.error}</div>}
      {!data && !env?.error && <Skeleton message={error ? "Waiting for the API…" : "Running backtests and the anomaly benchmark in the background - results are stored in SQLite and shown instantly next time (about 30 seconds the first time)."} />}
      {data && <>
        {working && <div className="note"><span className="spinner" /> Showing the stored result while a fresh evaluation runs in the background…</div>}
        {data.notes.map((n, i) => <div key={i} className="note">{n}</div>)}
        <div className="tabs">{TABS.map(t => <button key={t.id} className={tab === t.id ? "on" : ""} onClick={() => setTab(t.id)}>{t.label}</button>)}</div>
        <Boundary key={tab}>
          {tab === "overview" && <Overview d={data} go={setTab} />}
          {tab === "forecast" && <ForecastTab d={data} />}
          {tab === "detector" && <DetectorTab d={data} />}
          {tab === "agreement" && <AgreementTab d={data} />}
          {tab === "glossary" && <Glossary />}
        </Boundary>
      </>}
    </div>
  );
}
