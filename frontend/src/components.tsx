import { useState } from "react";
import type { EventBrief, EventOut, Field } from "./api";
import { signed, shortDate } from "./format";
import { companyHref } from "./router";

/** LLM tone + FinBERT score side by side; amber when the two disagree. */
export function Sentiment({ e }: { e: EventBrief }) {
  return (
    <span className="sentiment">
      <span className={`badge tone-${e.tone_llm}`} title="LLM tone">
        {e.tone_llm}
      </span>
      {e.finbert_score !== null && (
        <span
          className={`badge tone-${e.finbert_label} mono`}
          title={`FinBERT score ${signed(e.finbert_score)} (-1 to +1)`}
        >
          FinBERT {signed(e.finbert_score)}
        </span>
      )}
      {e.sentiment_disagrees && (
        <span className="badge warn" title="FinBERT and the LLM disagree: worth a human look">
          disagree
        </span>
      )}
    </span>
  );
}

export function UnverifiedWarning({ count }: { count: number }) {
  if (count === 0) return null;
  return (
    <span className="badge warn" title="Fields whose quote could not be found in the filing">
      ⚠ {count} unverified
    </span>
  );
}

function FieldRow({ f }: { f: Field }) {
  const [open, setOpen] = useState(false);
  return (
    <li className={f.verified ? "field" : "field unverified"}>
      <button className="field-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="field-name">{f.name.replace(/_/g, " ")}</span>
        <span className="field-value">{f.value}</span>
        <span className={f.verified ? "check ok" : "check bad"}>
          {f.verified ? "✓ verified" : `⚠ unverified (${Math.round(f.quote_score)})`}
        </span>
      </button>
      {open && <blockquote className="quote">“{f.quote || "(no quote)"}”</blockquote>}
    </li>
  );
}

export function FieldList({ fields }: { fields: Field[] }) {
  if (fields.length === 0) return <p className="muted small">No key fields extracted.</p>;
  return (
    <ul className="fields">
      {fields.map((f, i) => (
        <FieldRow key={`${f.name}-${i}`} f={f} />
      ))}
    </ul>
  );
}

export function EventCard({ e, showCompany = true }: { e: EventOut; showCompany?: boolean }) {
  const [toneOpen, setToneOpen] = useState(false);
  const unverified = e.fields.filter((f) => !f.verified).length;
  return (
    <article className="card">
      <header className="card-head">
        <span className="date mono">{shortDate(e.filed_at)}</span>
        {showCompany && (
          <a className="company" href={companyHref(e.cik)}>
            {e.ticker ?? e.company}
          </a>
        )}
        <span className="type">{e.event_type}</span>
        <span className="muted small">
          {e.form}
          {e.items.length > 0 && ` · items ${e.items.join(", ")}`}
        </span>
        <span className="spacer" />
        <Sentiment e={e} />
        <UnverifiedWarning count={unverified} />
      </header>
      <p className="summary">{e.summary}</p>
      <FieldList fields={e.fields} />
      <footer className="card-foot">
        <button className="link" onClick={() => setToneOpen(!toneOpen)}>
          {toneOpen ? "hide" : "why"} {e.tone_llm}?
        </button>
        <a href={e.url} target="_blank" rel="noreferrer">
          SEC filing ↗
        </a>
        {e.ex99_url && (
          <a href={e.ex99_url} target="_blank" rel="noreferrer">
            press release ↗
          </a>
        )}
        <span className="muted small mono">{e.accession}</span>
      </footer>
      {toneOpen && (
        <div className="tone-why">
          <p>{e.tone_reason}</p>
          <blockquote className="quote">“{e.tone_quote}”</blockquote>
        </div>
      )}
    </article>
  );
}

export function Loading({ error, loading }: { error: string | null; loading: boolean }) {
  if (error) return <p className="error">Could not load: {error}</p>;
  if (loading) return <p className="muted">Loading…</p>;
  return null;
}
