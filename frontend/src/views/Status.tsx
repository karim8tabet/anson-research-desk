import { useEffect, useState } from "react";
import { api } from "../api";
import { Loading } from "../components";
import { dateTime, minutesBetween } from "../format";
import { useAsync } from "../useAsync";

export function StatusView() {
  const runs = useAsync(api.runs, []);
  const status = useAsync(api.pipelineStatus, []);
  const [startError, setStartError] = useState<string | null>(null);
  const running = status.data?.running ?? false;

  // While a run is going, check every 3 s; refresh the run list when it ends.
  useEffect(() => {
    if (!running) return;
    const t = setInterval(status.reload, 3000);
    return () => {
      clearInterval(t);
      runs.reload();
    };
  }, [running, status.reload, runs.reload]);

  const start = async () => {
    setStartError(null);
    try {
      await api.runPipeline();
    } catch (e) {
      setStartError(e instanceof Error ? e.message : String(e));
    }
    status.reload();
  };

  const last = runs.data?.[0];
  return (
    <section>
      <div className="page-head">
        <h1>Pipeline status</h1>
        <div className="filters">
          <button className="primary" onClick={start} disabled={running}>
            {running ? "Running…" : "Run pipeline now"}
          </button>
          {status.data?.last_error && (
            <span className="error">Last run failed: {status.data.last_error}</span>
          )}
          {startError && <span className="error">{startError}</span>}
        </div>
      </div>
      <Loading error={runs.error} loading={runs.loading && !runs.data} />
      {last && (
        <div className="stats">
          <div>
            <span className="muted small">Last run</span>
            <strong>{dateTime(last.started_at)}</strong>
          </div>
          <div>
            <span className="muted small">Filings processed</span>
            <strong className="mono">{last.filings_processed}</strong>
          </div>
          <div>
            <span className="muted small">Errors</span>
            <strong className="mono">{last.errors.length}</strong>
          </div>
          <div>
            <span className="muted small">Cost</span>
            <strong className="mono">${last.cost_usd.toFixed(4)}</strong>
          </div>
        </div>
      )}
      {runs.data && (
        <table className="table">
          <thead>
            <tr>
              <th className="num">Run</th>
              <th>Started</th>
              <th>Took</th>
              <th className="num">Filings</th>
              <th className="num">LLM calls</th>
              <th className="num">Tokens in / out</th>
              <th className="num">Cost</th>
              <th>Errors</th>
            </tr>
          </thead>
          <tbody>
            {runs.data.map((r) => (
              <tr key={r.id}>
                <td className="num mono">{r.id}</td>
                <td>{dateTime(r.started_at)}</td>
                <td>{r.finished_at ? minutesBetween(r.started_at, r.finished_at) : "running"}</td>
                <td className="num mono">{r.filings_processed}</td>
                <td className="num mono">{r.llm_calls}</td>
                <td className="num mono">
                  {r.llm_tokens_in.toLocaleString("en-US")} /{" "}
                  {r.llm_tokens_out.toLocaleString("en-US")}
                </td>
                <td className="num mono">${r.cost_usd.toFixed(4)}</td>
                <td className="small">
                  {r.errors.length === 0 ? "—" : r.errors.map((x) => <div key={x}>{x}</div>)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="muted small">
        Cost is $0 on Groq's free tier; set LLM_PRICE_IN_PER_M / LLM_PRICE_OUT_PER_M to see
        paid-tier cost.
      </p>
    </section>
  );
}
