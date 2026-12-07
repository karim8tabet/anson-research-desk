import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AskOut, Brief, EventOut, Holding, OwnershipRow } from "./api";
import { EventCard } from "./components";
import { shortDate, usd } from "./format";
import { parseRoute } from "./router";
import { AskView } from "./views/Ask";
import { BriefView, today } from "./views/Brief";
import { HoldingsTable, sortHoldings } from "./views/Holdings";
import { OwnershipTable, OwnershipView } from "./views/Ownership";

// Values taken from the live pipeline run (Anson 13F for 2026-09-30, Five9 8-K of 2026-11-24).
const five9Event: EventOut = {
  accession: "0001193125-26-475778",
  filed_at: "2026-11-24",
  form: "8-K",
  event_type: "M&A",
  summary: "Five9 completed its acquisition of Level AI, paying $325.0 million in cash.",
  tone_llm: "positive",
  finbert_score: 0.44,
  finbert_label: "positive",
  sentiment_disagrees: false,
  verified: false,
  cik: 1288847,
  company: "Five9 Inc",
  ticker: "FIVN",
  items: ["2.01", "7.01", "9.01"],
  rule_type: "M&A",
  url: "https://www.sec.gov/Archives/edgar/data/1288847/000119312526475778/d433495d8k.htm",
  ex99_url: null,
  tone_reason: "Completing an acquisition expands the business.",
  tone_quote: "the Company paid an aggregate purchase price of $325.0 million in cash",
  fields: [
    {
      name: "deal_value",
      value: "$325.0 million",
      quote: "the Company paid an aggregate purchase price of $325.0 million in cash",
      quote_score: 100,
      verified: true,
    },
    {
      name: "expected_close",
      value: "October 13, 2026",
      quote: "effective as of the Separation Date",
      quote_score: 100,
      verified: false,
    },
  ],
};

const holding = (rank: number, name: string, value: number, extra: Partial<Holding> = {}) =>
  ({
    rank,
    report_date: "2026-09-30",
    cusip: `C${rank}`,
    name,
    ticker: name.slice(0, 4).toUpperCase(),
    cik: 1000 + rank,
    value_usd: value,
    shares: 1,
    needs_review: false,
    review_reason: null,
    events: rank,
    unverified_fields: 0,
    latest_event: null,
    ...extra,
  }) satisfies Holding;

const rows = [
  holding(1, "Five9 Inc", 85_007_349, { unverified_fields: 1, latest_event: five9Event }),
  holding(2, "SPS Commerce Inc", 76_711_244),
  holding(3, "Cantor Equity Partners I Inc", 21_968_108, {
    cik: null,
    needs_review: true,
    review_reason: "ambiguous",
  }),
];

describe("format", () => {
  it("formats money and dates", () => {
    expect(usd(85_007_349)).toBe("$85.0M");
    expect(usd(1_824_108_184)).toBe("$1.82B");
    expect(shortDate("2026-11-24")).toBe("Nov 24, 2026");
  });
});

describe("router", () => {
  it("parses hash routes", () => {
    expect(parseRoute("#/company/1045810")).toEqual({ page: "company", cik: 1045810 });
    expect(parseRoute("#/events")).toEqual({ page: "events" });
    expect(parseRoute("#/brief")).toEqual({ page: "brief" });
    expect(parseRoute("#/ask")).toEqual({ page: "ask" });
    expect(parseRoute("#/ownership")).toEqual({ page: "ownership" });
    expect(parseRoute("")).toEqual({ page: "holdings" });
    expect(parseRoute("#/company/abc")).toEqual({ page: "holdings" });
  });
});

describe("holdings table", () => {
  it("sorts by any column", () => {
    expect(sortHoldings(rows, "value_usd", true).map((h) => h.rank)).toEqual([3, 2, 1]);
    expect(sortHoldings(rows, "name", true).map((h) => h.rank)).toEqual([3, 1, 2]);
  });

  it("re-sorts when a header is clicked", () => {
    render(<HoldingsTable rows={rows} />);
    const firstName = () => within(screen.getAllByRole("row")[1]).getAllByRole("cell")[1];
    expect(firstName()).toHaveTextContent("Five9");
    fireEvent.click(screen.getByRole("button", { name: /Value/ })); // largest first
    expect(firstName()).toHaveTextContent("Five9");
    fireEvent.click(screen.getByRole("button", { name: /Value/ })); // smallest first
    expect(firstName()).toHaveTextContent("Cantor");
  });

  it("shows warnings and links matched companies only", () => {
    render(<HoldingsTable rows={rows} />);
    expect(screen.getByText("⚠ 1 unverified")).toBeInTheDocument();
    expect(screen.getByText("CIK needs review")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Five9 Inc" })).toHaveAttribute("href", "#/company/1001");
    expect(screen.queryByRole("link", { name: /Cantor/ })).toBeNull();
  });
});

describe("event card", () => {
  it("shows fields, marks unverified ones, and expands quotes", () => {
    render(<EventCard e={five9Event} />);
    expect(screen.getByText("$325.0 million")).toBeInTheDocument();
    expect(screen.getByText("✓ verified")).toBeInTheDocument();
    expect(screen.getByText("⚠ unverified (100)")).toBeInTheDocument();
    expect(screen.queryByText(/aggregate purchase price/)).toBeNull();
    fireEvent.click(screen.getByText("$325.0 million"));
    expect(screen.getByText(/aggregate purchase price of \$325.0 million/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /SEC filing/ })).toHaveAttribute("href", five9Event.url);
  });

  it("flags FinBERT/LLM disagreement", () => {
    render(<EventCard e={{ ...five9Event, sentiment_disagrees: true, finbert_label: "neutral" }} />);
    expect(screen.getByText("disagree")).toBeInTheDocument();
  });
});

describe("morning brief", () => {
  afterEach(() => vi.unstubAllGlobals());

  const brief: Brief = {
    day: "2026-11-25",
    window_start: "2026-11-24",
    window_end: "2026-11-25",
    generated_at: "2026-11-25T06:31:00",
    events_count: 1,
    by_type: { "M&A": 1 },
    attention: [
      {
        accession: five9Event.accession,
        ticker: "FIVN",
        company: "Five9 Inc",
        reason: "unverified field(s): expected_close - check the quote before using",
      },
    ],
    companies: [
      { rank: 1, name: "Five9 Inc", ticker: "FIVN", cik: 1288847, value_usd: 85_000_000, events: [five9Event] },
    ],
    quiet: ["MTCH"],
    last_run: null,
  };

  it("uses the local calendar day", () => {
    expect(today(new Date(2026, 11, 7, 23, 30))).toBe("2026-12-07");
  });

  it("asks for the chosen day and shows attention, companies and quiet holdings", async () => {
    const fetchMock = vi.fn(async (_url: string) => new Response(JSON.stringify(brief)));
    vi.stubGlobal("fetch", fetchMock);
    render(<BriefView />);
    expect(await screen.findByText("Needs attention")).toBeInTheDocument();
    expect(fetchMock.mock.calls[0][0]).toBe(`/api/brief?date=${today()}`);
    expect(screen.getByText(/expected_close - check the quote/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Five9 Inc" })).toHaveAttribute("href", "#/company/1288847");
    expect(screen.getByText("MTCH")).toBeInTheDocument();
    expect(screen.getByText(/M&A: 1/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Day/), { target: { value: "2026-11-25" } });
    await screen.findByText("Needs attention");
    expect(fetchMock.mock.calls.at(-1)?.[0]).toBe("/api/brief?date=2026-11-25");
  });

  it("prints with the browser", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(brief))));
    const print = vi.spyOn(window, "print").mockImplementation(() => {});
    render(<BriefView />);
    fireEvent.click(screen.getByRole("button", { name: /Print/ }));
    expect(print).toHaveBeenCalledOnce();
  });
});

describe("ask", () => {
  afterEach(() => vi.unstubAllGlobals());

  const found: AskOut = {
    question: "How much did Five9 pay for Level AI?",
    found: true,
    answer: "Five9 agreed to acquire Level AI for approximately $325 million in cash.",
    citations: [
      {
        accession: "0001288847-26-000143",
        company: "Five9 Inc",
        ticker: "FIVN",
        quote: "Signed Definitive Agreement to Acquire Level AI for $325.0 million in cash",
        verified: true,
        score: 100,
        url: "https://www.sec.gov/x",
      },
    ],
    sources: [
      {
        accession: "0001288847-26-000143",
        company: "Five9 Inc",
        ticker: "FIVN",
        form: "8-K",
        filed_at: "2026-10-01",
        source: "press release",
        distance: 0.31,
        text: "Five9 Signed Definitive Agreement to Acquire Level AI ...",
        url: "https://www.sec.gov/x",
      },
    ],
    warning: null,
    tokens_in: 4923,
    tokens_out: 147,
  };

  function stub(answer: AskOut) {
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) =>
      new Response(JSON.stringify(url.startsWith("/api/holdings") ? [] : answer)),
    );
    vi.stubGlobal("fetch", fetchMock);
    return fetchMock;
  }

  it("posts the question and shows a cited answer with sources on demand", async () => {
    const fetchMock = stub(found);
    render(<AskView />);
    fireEvent.change(screen.getByLabelText("Question"), { target: { value: found.question } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByText(found.answer)).toBeInTheDocument();
    const call = fetchMock.mock.calls.find((c) => c[0] === "/api/ask");
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ question: found.question, cik: null });
    expect(screen.getByText("✓ verified")).toBeInTheDocument();
    expect(screen.queryByText(/Signed Definitive Agreement to Acquire Level AI \.\.\./)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /show sources \(1\)/ }));
    expect(screen.getByText(/Signed Definitive Agreement to Acquire Level AI \.\.\./)).toBeInTheDocument();
  });

  it("shows not-found plainly, with no citations", async () => {
    stub({ ...found, found: false, answer: "Not found in the filings.", citations: [] });
    render(<AskView />);
    fireEvent.change(screen.getByLabelText("Question"), { target: { value: "Anson's return?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByText("Not found in the filings.")).toBeInTheDocument();
    expect(screen.queryByText(/verified/)).toBeNull();
  });
});

describe("ownership", () => {
  afterEach(() => vi.unstubAllGlobals());

  // Values from the real filings used in the backend tests.
  const flyte: OwnershipRow = {
    accession: "0001193125-26-462764",
    form: "SCHEDULE 13G",
    kind: "13G passive",
    filed_at: "2026-11-16",
    event_date: "2026-09-30",
    issuer_name: "Flyte Aviation, Inc.",
    issuer_cik: 1716621,
    cusip: "74933X708",
    stake_pct: 6,
    shares: 1261874,
    status: "5% or more",
    source: "xml",
    parse_note: null,
    in_holdings: false,
    url: "https://www.sec.gov/x",
  };
  const mei: OwnershipRow = {
    ...flyte,
    accession: "0000921895-25-002023",
    form: "SCHEDULE 13D/A",
    kind: "13D active",
    issuer_name: "MEI Pharma, Inc.",
    stake_pct: 3.7,
    status: "below 5% (exit)",
    in_holdings: true,
  };
  const old: OwnershipRow = {
    ...flyte,
    accession: "0001193125-14-000001",
    form: "SC 13G",
    issuer_name: "Old Co",
    stake_pct: null,
    status: "not parsed",
    source: "text",
    parse_note: "percent of class not parsed from the text; open the filing",
  };

  it("shows stakes, exits, amendments, holdings overlap and unparsed rows", () => {
    render(<OwnershipTable rows={[flyte, mei, old]} />);
    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0]).getByText("6.0%")).toBeInTheDocument();
    expect(within(rows[1]).getByText("below 5% (exit)")).toBeInTheDocument();
    expect(within(rows[1]).getByText(/amendment/)).toBeInTheDocument();
    expect(within(rows[1]).getByText("top-15 holding")).toBeInTheDocument();
    expect(within(rows[2]).getByText("not parsed", { selector: ".badge" })).toHaveAttribute(
      "title",
      old.parse_note,
    );
  });

  it("asks for latest by default and every report on demand", async () => {
    const fetchMock = vi.fn(async (_url: string) => new Response(JSON.stringify([flyte])));
    vi.stubGlobal("fetch", fetchMock);
    render(<OwnershipView />);
    expect(await screen.findByText("Flyte Aviation, Inc.")).toBeInTheDocument();
    expect(fetchMock.mock.calls[0][0]).toBe("/api/ownership?view=latest");
    expect(screen.getByText(/internal\s+records are always ahead/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Show/), { target: { value: "all" } });
    await screen.findByText("Flyte Aviation, Inc.");
    expect(fetchMock.mock.calls.at(-1)?.[0]).toBe("/api/ownership?view=all");
  });
});
