import { useState } from "react";
import { api } from "../api";
import { EventCard, Loading } from "../components";
import { dateTime, shortDate, usd } from "../format";
import { companyHref } from "../router";
import { useAsync } from "../useAsync";

/** Today's date as YYYY-MM-DD in the user's own time zone. */
export function today(now = new Date()): string {
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 10);
}

export function BriefView() {
  const [day, setDay] = useState(today());
  const { data, error, loading } = useAsync(() => api.brief(day), [day]);
  return (
    <section>
      <div className="page-head">
        <h1>Morning Brief</h1>
        <p className="filters">
          <label>
            Day{" "}
            <input type="date" value={day} onChange={(e) => e.target.value && setDay(e.target.value)} />
          </label>{" "}
          <button onClick={() => window.print()}>Print / save as PDF</button>{" "}
          <a href={`/api/brief?date=${day}&format=html`} target="_blank" rel="noreferrer">
            email-ready HTML ↗
          </a>
        </p>
        {data && (
          <p className="muted">
            Filings from {shortDate(data.window_start)} to {shortDate(data.window_end)} (since
            the previous business day) · {data.events_count} event(s)
            {Object.entries(data.by_type).map(([t, n]) => ` · ${t}: ${n}`)}
          </p>
        )}
      </div>
      <Loading error={error} loading={loading && !data} />
      {data && (
        <>
          {data.attention.length > 0 && (
            <>
              <h2>Needs attention</h2>
              <ul className="attention">
                {data.attention.map((a, i) => (
                  <li key={`${a.accession}-${i}`} className="warn attention-item">
                    <b>{a.ticker ?? a.company}</b> <span className="mono small">{a.accession}</span>
                    : {a.reason}
                  </li>
                ))}
              </ul>
            </>
          )}
          {data.companies.length === 0 && (
            <p className="muted">None of the tracked holdings filed in this window.</p>
          )}
          {data.companies.map((c) => (
            <div key={c.cik}>
              <h2>
                {c.rank && `#${c.rank} `}
                <a href={companyHref(c.cik)}>{c.name}</a>
                {c.ticker && <span className="ticker mono">{c.ticker}</span>}
                {c.value_usd !== null && <span className="muted small"> · {usd(c.value_usd)}</span>}
              </h2>
              {c.events.map((e) => (
                <EventCard key={e.accession} e={e} showCompany={false} />
              ))}
            </div>
          ))}
          {data.quiet.length > 0 && (
            <>
              <h2>No filings</h2>
              <p className="muted">{data.quiet.join(", ")}</p>
            </>
          )}
          {data.last_run && (
            <p className="muted small">
              Last pipeline run {dateTime(data.last_run.started_at)}:{" "}
              {data.last_run.filings_processed} filings, {data.last_run.errors.length} error(s).
            </p>
          )}
        </>
      )}
    </section>
  );
}
