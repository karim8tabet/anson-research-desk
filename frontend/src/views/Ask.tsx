import { useState, type FormEvent } from "react";
import { api, type AskOut } from "../api";
import { Loading } from "../components";
import { shortDate } from "../format";
import { useAsync } from "../useAsync";

export function AskView() {
  const holdings = useAsync(api.holdings, []);
  const [question, setQuestion] = useState("");
  const [cik, setCik] = useState("");
  const [result, setResult] = useState<AskOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showSources, setShowSources] = useState(false);

  async function submit(ev: FormEvent) {
    ev.preventDefault();
    if (question.trim().length < 3) return;
    setBusy(true);
    setError(null);
    setShowSources(false);
    try {
      setResult(await api.ask(question.trim(), cik ? Number(cik) : null));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section>
      <div className="page-head">
        <h1>Ask the filings</h1>
        <p className="muted">
          Answers come only from the collected 8-K / 6-K filings and press releases, with
          quotes checked against the text. If they don't hold the answer, it says so.
        </p>
      </div>
      <form className="ask-form" onSubmit={submit}>
        <textarea
          aria-label="Question"
          rows={2}
          maxLength={500}
          placeholder="e.g. How much did Five9 pay for Level AI?"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
        />
        <div className="filters">
          <label>
            Company
            <select value={cik} onChange={(e) => setCik(e.target.value)}>
              <option value="">all holdings</option>
              {holdings.data
                ?.filter((h) => h.cik !== null)
                .map((h) => (
                  <option key={h.cusip} value={String(h.cik)}>
                    {h.ticker ?? h.name}
                  </option>
                ))}
            </select>
          </label>
          <button type="submit" disabled={busy || question.trim().length < 3}>
            {busy ? "Asking…" : "Ask"}
          </button>
        </div>
      </form>
      <Loading error={error} loading={false} />
      {result && (
        <article className="card answer">
          <p className={result.found ? "summary" : "summary muted"}>{result.answer}</p>
          {result.warning && <p className="warn attention-item">⚠ {result.warning}</p>}
          {result.citations.length > 0 && (
            <ul className="fields">
              {result.citations.map((c, i) => (
                <li key={`${c.accession}-${i}`} className={c.verified ? "field" : "field unverified"}>
                  <div className="citation-head">
                    <b>{c.ticker ?? c.company}</b>{" "}
                    {c.url ? (
                      <a className="mono small" href={c.url} target="_blank" rel="noreferrer">
                        {c.accession} ↗
                      </a>
                    ) : (
                      <span className="mono small">{c.accession}</span>
                    )}{" "}
                    <span className={c.verified ? "check ok" : "check bad"}>
                      {c.verified ? "✓ verified" : `⚠ unverified (${Math.round(c.score)})`}
                    </span>
                  </div>
                  <blockquote className="quote">“{c.quote}”</blockquote>
                </li>
              ))}
            </ul>
          )}
          <footer className="card-foot">
            <button className="link" onClick={() => setShowSources(!showSources)}>
              {showSources ? "hide" : "show"} sources ({result.sources.length})
            </button>
            <span className="muted small mono">
              tokens {result.tokens_in} in / {result.tokens_out} out
            </span>
          </footer>
          {showSources && (
            <ol className="sources">
              {result.sources.map((s, i) => (
                <li key={i}>
                  <div className="small">
                    <b>{s.ticker ?? s.company}</b> {s.form} filed {shortDate(s.filed_at)} ·{" "}
                    {s.source} ·{" "}
                    <a className="mono" href={s.url} target="_blank" rel="noreferrer">
                      {s.accession} ↗
                    </a>{" "}
                    <span className="muted">distance {s.distance.toFixed(2)}</span>
                  </div>
                  <p className="source-text">{s.text}</p>
                </li>
              ))}
            </ol>
          )}
        </article>
      )}
    </section>
  );
}
