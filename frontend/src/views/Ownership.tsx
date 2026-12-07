import { useState } from "react";
import { api, type OwnershipRow } from "../api";
import { Loading } from "../components";
import { shortDate } from "../format";
import { useAsync } from "../useAsync";

function Stake({ r }: { r: OwnershipRow }) {
  if (r.stake_pct === null) {
    return (
      <span className="badge warn" title={r.parse_note ?? ""}>
        not parsed
      </span>
    );
  }
  return <span className="mono">{r.stake_pct.toFixed(1)}%</span>;
}

export function OwnershipTable({ rows }: { rows: OwnershipRow[] }) {
  return (
    <table className="table">
      <thead>
        <tr>
          <th>Company</th>
          <th>Report</th>
          <th>Filed</th>
          <th>Event date</th>
          <th className="num">Stake</th>
          <th>Status</th>
          <th>Filing</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.accession}>
            <td>
              {r.issuer_name ?? <span className="muted">unknown issuer</span>}
              {r.in_holdings && (
                <span className="badge" title="Also one of the top 13F holdings tracked here">
                  top-15 holding
                </span>
              )}
            </td>
            <td>
              <span title={r.form}>{r.kind}</span>
              {r.form.endsWith("/A") && <span className="muted small"> · amendment</span>}
            </td>
            <td className="mono small nowrap">{shortDate(r.filed_at)}</td>
            <td className="mono small nowrap">{r.event_date ? shortDate(r.event_date) : "—"}</td>
            <td className="num">
              <Stake r={r} />
            </td>
            <td className={r.status === "below 5% (exit)" ? "muted nowrap" : "nowrap"}>{r.status}</td>
            <td>
              <a href={r.url} target="_blank" rel="noreferrer" className="mono small">
                SEC ↗
              </a>
              {r.source === "text" && (
                <span className="muted small" title="Old free-text filing: stake read by pattern">
                  {" "}
                  · text
                </span>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function OwnershipView() {
  const [view, setView] = useState<"latest" | "all">("latest");
  const { data, error, loading } = useAsync(() => api.ownership(view), [view]);
  return (
    <section>
      <div className="page-head">
        <h1>Ownership (13D / 13G)</h1>
        <p className="filters">
          <label>
            Show
            <select value={view} onChange={(e) => setView(e.target.value as "latest" | "all")}>
              <option value="latest">latest report per company</option>
              <option value="all">every report</option>
            </select>
          </label>
        </p>
      </div>
      <p className="muted small">
        Anson's own public reports of stakes above 5% (13D: may seek to influence the company;
        13G: passive). Public filings are made days to weeks after the change, so internal
        records are always ahead of this page. Reports before 2025 are free text: their stake
        is read by pattern and left blank when it can't be found.
      </p>
      <Loading error={error} loading={loading && !data} />
      {data && (
        <>
          <p className="muted small">{data.length} row(s)</p>
          <OwnershipTable rows={data} />
        </>
      )}
    </section>
  );
}
