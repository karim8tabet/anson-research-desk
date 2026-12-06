import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api, type EventOut } from "../api";
import { EventCard, Loading } from "../components";
import { shortDate, usd } from "../format";
import { useAsync } from "../useAsync";

const TONE_VALUE: Record<string, number> = { positive: 1, neutral: 0, negative: -1 };

function SentimentChart({ events }: { events: EventOut[] }) {
  const points = [...events]
    .reverse() // oldest first on the x axis
    .map((e) => ({
      date: shortDate(e.filed_at),
      type: e.event_type,
      finbert: e.finbert_score,
      llm: TONE_VALUE[e.tone_llm] ?? null,
    }));
  if (points.length < 2) {
    return <p className="muted small">Not enough events in the window for a trend.</p>;
  }
  return (
    <div className="chart">
      <ResponsiveContainer width="100%" height={220}>
        <LineChart data={points} margin={{ top: 8, right: 16, bottom: 0, left: -16 }}>
          <CartesianGrid stroke="#e5e7eb" vertical={false} />
          <XAxis dataKey="date" tick={{ fontSize: 11 }} padding={{ left: 24, right: 24 }} />
          <YAxis domain={[-1, 1]} ticks={[-1, -0.5, 0, 0.5, 1]} tick={{ fontSize: 11 }} />
          <ReferenceLine y={0} stroke="#9ca3af" />
          <Tooltip />
          <Legend wrapperStyle={{ fontSize: 12 }} />
          <Line name="FinBERT score" dataKey="finbert" stroke="#1d4ed8" strokeWidth={2} />
          <Line
            name="LLM tone (+1 / 0 / -1)"
            dataKey="llm"
            stroke="#9333ea"
            strokeDasharray="4 3"
            strokeWidth={1.5}
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

export function CompanyView({ cik }: { cik: number }) {
  const { data, error, loading } = useAsync(() => api.company(cik), [cik]);
  return (
    <section>
      <p className="crumb">
        <a href="#/holdings">← Holdings</a>
      </p>
      <Loading error={error} loading={loading && !data} />
      {data && (
        <>
          <div className="page-head">
            <h1>
              {data.sec_name ?? data.name}{" "}
              {data.ticker && <span className="ticker mono">{data.ticker}</span>}
            </h1>
            <p className="muted">
              CIK {data.cik}
              {data.holding &&
                ` · #${data.holding.rank} holding · ${usd(data.holding.value_usd)} · ` +
                  `${data.holding.shares.toLocaleString("en-US")} shares`}
              {" · "}
              <a
                href={`https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=${data.cik}`}
                target="_blank"
                rel="noreferrer"
              >
                EDGAR ↗
              </a>
            </p>
          </div>
          <h2>Sentiment over time</h2>
          <SentimentChart events={data.events} />
          <h2>Timeline ({data.events.length} events)</h2>
          {data.events.length === 0 && (
            <p className="muted">No filings in the lookback window.</p>
          )}
          {data.events.map((e) => (
            <EventCard key={e.accession} e={e} showCompany={false} />
          ))}
        </>
      )}
    </section>
  );
}
