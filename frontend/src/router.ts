import { useEffect, useState } from "react";

// Tiny hash router: #/holdings, #/brief, #/ask, #/ownership, #/events, #/company/1045810, #/status.
// Hash URLs work on any static host without server rewrites, and links can be shared.

export type Route =
  | { page: "holdings" }
  | { page: "brief" }
  | { page: "ask" }
  | { page: "ownership" }
  | { page: "events" }
  | { page: "status" }
  | { page: "company"; cik: number };

export function parseRoute(hash: string): Route {
  const parts = hash.replace(/^#\/?/, "").split("/");
  if (parts[0] === "company" && /^\d+$/.test(parts[1] ?? "")) {
    return { page: "company", cik: Number(parts[1]) };
  }
  if (["brief", "ask", "ownership", "events", "status"].includes(parts[0])) {
    return { page: parts[0] as "brief" | "ask" | "ownership" | "events" | "status" };
  }
  return { page: "holdings" };
}

export function useRoute(): Route {
  const [route, setRoute] = useState(() => parseRoute(window.location.hash));
  useEffect(() => {
    const on = () => {
      setRoute(parseRoute(window.location.hash));
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}

export const companyHref = (cik: number) => `#/company/${cik}`;
