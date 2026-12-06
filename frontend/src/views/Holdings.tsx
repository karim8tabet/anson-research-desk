import { useMemo, useState } from "react";
import { api, type Holding } from "../api";
import { Loading, Sentiment, UnverifiedWarning } from "../components";
import { shortDate, usd } from "../format";
import { companyHref } from "../router";
import { useAsync } from "../useAsync";

type SortKey = "rank" | "name" | "value_usd" | "events" | "latest";

const sorters: Record<SortKey, (a: Holding, b: Holding) => number> = {
  rank: (a, b) => a.rank - b.rank,
  name: (a, b) => a.name.localeCompare(b.name),
  value_usd: (a, b) => a.value_usd - b.value_usd,
  events: (a, b) => a.events - b.events,
  latest: (a, b) =>
    (a.latest_event?.filed_at ?? "").localeCompare(b.latest_event?.filed_at ?? ""),
};

export function sortHoldings(rows: Holding[], key: SortKey, asc: boolean): Holding[] {
  const s = [...rows].sort(sorters[key]);
  return asc ? s : s.reverse();
}

export function HoldingsTable({ rows }: { rows: Holding[] }) {
  const [key, setKey] = useState<SortKey>("rank");
  const [asc, setAsc] = useState(true);
  const sorted = useMemo(() => sortHoldings(rows, key, asc), [rows, key, asc]);

  const th = (k: SortKey, label: string, cls = "") => (
    <th className={`sortable ${cls}`}>
      <button
        onClick={() => {
          if (k === key) setAsc(!asc);
          else {
            setKey(k);
            setAsc(k === "rank" || k === "name");
          }
        }}
      >
        {label}
        {k === key ? (asc ? " ▲" : " ▼") : ""}
      </button>
    </th>
  );

  return (
    <table className="table">
      <thead>
        <tr>
          {th("rank", "#", "num")}
          {th("name", "Company")}
          {th("value_usd", "Value", "num")}
          {th("events", "Events", "num")}
          {th("latest", "Latest event")}
          <th>Sentiment</th>
          <th>Checks</th>
        </tr>
      </thead>
      <tbody>
        {sorted.map((h) => (
          <tr key={h.cusip}>
            <td className="num mono">{h.rank}</td>
            <td>
              {h.cik ? <a href={companyHref(h.cik)}>{h.name}</a> : h.name}
              {h.ticker && <span className="ticker mono">{h.ticker}</span>}
            </td>
            <td className="num mono">{usd(h.value_usd)}</td>
            <td className="num mono">{h.events}</td>
            <td>
              {h.latest_event ? (
                <>
                  <span className="mono small">{shortDate(h.latest_event.filed_at)}</span>{" "}
                  {h.latest_event.event_type}
                </>
              ) : (
                <span className="muted">none in window</span>
              )}
            </td>
            <td>{h.latest_event && <Sentiment e={h.latest_event} />}</td>
            <td>
              {h.needs_review && (
                <span className="badge warn" title={h.review_reason ?? ""}>
                  CIK needs review
                </span>
              )}
              <UnverifiedWarning count={h.unverified_fields} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function HoldingsView() {
  const { data, error, loading } = useAsync(api.holdings, []);
  const total = data?.reduce((s, h) => s + h.value_usd, 0) ?? 0;
  return (
    <section>
      <div className="page-head">
        <h1>Holdings</h1>
        {data && data.length > 0 && (
          <p className="muted">
            Top {data.length} equity positions from Anson's 13F for the quarter ended{" "}
            {shortDate(data[0].report_date)} · these {data.length} total {usd(total)} · public
            data, up to 45 days old
          </p>
        )}
      </div>
      <Loading error={error} loading={loading && !data} />
      {data && <HoldingsTable rows={data} />}
    </section>
  );
}
