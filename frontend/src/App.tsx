import { useRoute, type Route } from "./router";
import { CompanyView } from "./views/Company";
import { EventsView } from "./views/Events";
import { HoldingsView } from "./views/Holdings";
import { StatusView } from "./views/Status";

const NAV: { page: Route["page"]; label: string }[] = [
  { page: "holdings", label: "Holdings" },
  { page: "events", label: "Event feed" },
  { page: "status", label: "Status" },
];

export function App() {
  const route = useRoute();
  return (
    <>
      <nav className="nav">
        <span className="brand">Anson Research Desk</span>
        {NAV.map((n) => (
          <a
            key={n.page}
            href={`#/${n.page}`}
            className={route.page === n.page ? "active" : ""}
          >
            {n.label}
          </a>
        ))}
        <span className="spacer" />
        <span className="muted small">Public SEC data · model output is checked, not final</span>
      </nav>
      <main>
        {route.page === "holdings" && <HoldingsView />}
        {route.page === "events" && <EventsView />}
        {route.page === "status" && <StatusView />}
        {route.page === "company" && <CompanyView cik={route.cik} />}
      </main>
    </>
  );
}
