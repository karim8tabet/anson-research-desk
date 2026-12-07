import { useRoute, type Route } from "./router";
import { AskView } from "./views/Ask";
import { BriefView } from "./views/Brief";
import { CompanyView } from "./views/Company";
import { EventsView } from "./views/Events";
import { HoldingsView } from "./views/Holdings";
import { OwnershipView } from "./views/Ownership";
import { StatusView } from "./views/Status";

const NAV: { page: Route["page"]; label: string }[] = [
  { page: "holdings", label: "Holdings" },
  { page: "brief", label: "Morning Brief" },
  { page: "events", label: "Event feed" },
  { page: "ask", label: "Ask" },
  { page: "ownership", label: "Ownership" },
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
        {route.page === "brief" && <BriefView />}
        {route.page === "events" && <EventsView />}
        {route.page === "ask" && <AskView />}
        {route.page === "ownership" && <OwnershipView />}
        {route.page === "status" && <StatusView />}
        {route.page === "company" && <CompanyView cik={route.cik} />}
      </main>
    </>
  );
}
