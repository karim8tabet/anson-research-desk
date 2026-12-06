import { useState } from "react";
import { api, EVENT_TYPES } from "../api";
import { EventCard, Loading } from "../components";
import { useAsync } from "../useAsync";

export function EventsView() {
  const [type, setType] = useState("");
  const [cik, setCik] = useState("");
  const [since, setSince] = useState("");
  const holdings = useAsync(api.holdings, []);
  const events = useAsync(() => api.events({ type, cik, since }), [type, cik, since]);

  return (
    <section>
      <div className="page-head">
        <h1>Event feed</h1>
        <div className="filters">
          <label>
            Type
            <select value={type} onChange={(e) => setType(e.target.value)}>
              <option value="">All</option>
              {EVENT_TYPES.map((t) => (
                <option key={t}>{t}</option>
              ))}
            </select>
          </label>
          <label>
            Company
            <select value={cik} onChange={(e) => setCik(e.target.value)}>
              <option value="">All</option>
              {holdings.data
                ?.filter((h) => h.cik)
                .map((h) => (
                  <option key={h.cusip} value={String(h.cik)}>
                    {h.ticker ?? h.name}
                  </option>
                ))}
            </select>
          </label>
          <label>
            Since
            <input type="date" value={since} onChange={(e) => setSince(e.target.value)} />
          </label>
          {events.data && <span className="muted">{events.data.length} events</span>}
        </div>
      </div>
      <Loading error={events.error} loading={events.loading && !events.data} />
      {events.data?.length === 0 && <p className="muted">No events match these filters.</p>}
      {events.data?.map((e) => (
        <EventCard key={e.accession} e={e} />
      ))}
    </section>
  );
}
