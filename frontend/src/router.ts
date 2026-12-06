import { useEffect, useState } from "react";

// Tiny hash router: #/holdings, #/brief, #/events, #/company/1045810, #/status.
// Hash URLs work on any static host without server rewrites, and links can be shared.

export type Route =
  | { page: "holdings" }
  | { page: "brief" }
  | { page: "events" }
  | { page: "status" }
  | { page: "company"; cik: number };

export function parseRoute(hash: string): Route {
  const parts = hash.replace(/^#\/?/, "").split("/");
  if (parts[0] === "company" && /^\d+$/.test(parts[1] ?? "")) {
    return { page: "company", cik: Number(parts[1]) };
  }
  if (parts[0] === "brief" || parts[0] === "events" || parts[0] === "status") {
    return { page: parts[0] };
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
