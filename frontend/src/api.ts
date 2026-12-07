// Types mirror desk/api/schemas.py. All requests go to /api, which Vite forwards to FastAPI.

export interface Field {
  name: string;
  value: string;
  quote: string;
  quote_score: number;
  verified: boolean;
}

export interface EventBrief {
  accession: string;
  filed_at: string;
  form: string;
  event_type: string;
  summary: string;
  tone_llm: string;
  finbert_score: number | null;
  finbert_label: string | null;
  sentiment_disagrees: boolean | null;
  verified: boolean;
}

export interface EventOut extends EventBrief {
  cik: number;
  company: string;
  ticker: string | null;
  items: string[];
  rule_type: string;
  url: string;
  ex99_url: string | null;
  tone_reason: string;
  tone_quote: string;
  fields: Field[];
}

export interface Holding {
  rank: number;
  report_date: string;
  cusip: string;
  name: string;
  ticker: string | null;
  cik: number | null;
  value_usd: number;
  shares: number;
  needs_review: boolean;
  review_reason: string | null;
  events: number;
  unverified_fields: number;
  latest_event: EventBrief | null;
}

export interface Company {
  cik: number;
  name: string;
  ticker: string | null;
  sec_name: string | null;
  holding: Holding | null;
  events: EventOut[];
}

export interface Run {
  id: number;
  stage: string;
  started_at: string;
  finished_at: string | null;
  filings_processed: number;
  llm_calls: number;
  llm_tokens_in: number;
  llm_tokens_out: number;
  cost_usd: number;
  errors: string[];
}

export interface PipelineStatus {
  running: boolean;
  started_at: string | null;
  finished_at: string | null;
  last_summary: Record<string, unknown> | null;
  last_error: string | null;
}

export interface BriefCompany {
  rank: number | null;
  name: string;
  ticker: string | null;
  cik: number;
  value_usd: number | null;
  events: EventOut[];
}

export interface AttentionItem {
  accession: string;
  ticker: string | null;
  company: string;
  reason: string;
}

export interface Brief {
  day: string;
  window_start: string;
  window_end: string;
  generated_at: string;
  events_count: number;
  by_type: Record<string, number>;
  attention: AttentionItem[];
  companies: BriefCompany[];
  quiet: string[];
  last_run: Run | null;
}

export interface AskCitation {
  accession: string;
  company: string;
  ticker: string | null;
  quote: string;
  verified: boolean;
  score: number;
  url: string | null;
}

export interface AskSource {
  accession: string;
  company: string;
  ticker: string | null;
  form: string;
  filed_at: string;
  source: string;
  distance: number;
  text: string;
  url: string;
}

export interface AskOut {
  question: string;
  found: boolean;
  answer: string;
  citations: AskCitation[];
  sources: AskSource[];
  warning: string | null;
  tokens_in: number;
  tokens_out: number;
}

export interface OwnershipRow {
  accession: string;
  form: string;
  kind: string;
  filed_at: string;
  event_date: string | null;
  issuer_name: string | null;
  issuer_cik: number | null;
  cusip: string | null;
  stake_pct: number | null;
  shares: number | null;
  status: string;
  source: string;
  parse_note: string | null;
  in_holdings: boolean;
  url: string;
}

export const EVENT_TYPES = [
  "M&A",
  "Financing",
  "Earnings/Guidance",
  "Management change",
  "Activism/Proxy",
  "Legal/Regulatory",
  "Other",
];

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, init);
  if (!res.ok) {
    const body = await res.text();
    throw new Error(`${res.status} ${res.statusText}: ${body}`);
  }
  return (await res.json()) as T;
}

export const api = {
  holdings: () => request<Holding[]>("/holdings"),
  events: (q: { type?: string; cik?: string; since?: string } = {}) => {
    const params = new URLSearchParams(
      Object.entries(q).filter((e): e is [string, string] => Boolean(e[1])),
    );
    return request<EventOut[]>(`/events?${params}`);
  },
  company: (cik: number) => request<Company>(`/companies/${cik}`),
  brief: (day: string) => request<Brief>(`/brief?date=${day}`),
  ask: (question: string, cik: number | null) =>
    request<AskOut>("/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, cik }),
    }),
  ownership: (view: "latest" | "all") => request<OwnershipRow[]>(`/ownership?view=${view}`),
  runs: () => request<Run[]>("/runs"),
  pipelineStatus: () => request<PipelineStatus>("/pipeline/status"),
  runPipeline: () => request<PipelineStatus>("/pipeline/run", { method: "POST" }),
};
