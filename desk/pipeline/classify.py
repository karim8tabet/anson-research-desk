"""M4 step 1: rule-based baseline from 8-K item codes, and the LLM prompt that refines it."""

from __future__ import annotations

import re
from typing import Literal, get_args

from pydantic import BaseModel, Field

EventType = Literal["M&A", "Financing", "Earnings/Guidance", "Management change",
                    "Activism/Proxy", "Legal/Regulatory", "Other"]

# 8-K item code -> (plain label, default event type). SEC defines what each item means.
ITEM_RULES: dict[str, tuple[str, EventType]] = {
    "1.01": ("Material agreement", "Other"),  # could be M&A, a loan, a contract: LLM decides
    "1.02": ("Terminated agreement", "Other"),
    "2.01": ("Acquisition or disposal completed", "M&A"),
    "2.02": ("Results of operations", "Earnings/Guidance"),
    "2.03": ("New debt obligation", "Financing"),
    "3.02": ("Unregistered equity sale", "Financing"),
    "5.02": ("Executive or director change", "Management change"),
    "5.07": ("Shareholder vote", "Activism/Proxy"),
    "7.01": ("Reg FD disclosure", "Other"),
    "8.01": ("Other events", "Other"),
}
# When a filing has several items, the most specific one sets the baseline.
_PRIORITY = ["2.01", "3.02", "2.03", "5.02", "2.02", "5.07", "1.01", "1.02", "8.01", "7.01"]


def baseline(items: list[str]) -> tuple[str, EventType]:
    """Rule label and default type. 6-Ks and 8-Ks without known items fall back to Other."""
    for code in _PRIORITY:
        if code in items:
            return ITEM_RULES[code]
    return ("No item codes" if not items else "Exhibits only", "Other")


# Fields to extract per event type. Every field the model returns needs a verbatim quote.
FIELDS_BY_TYPE: dict[str, list[str]] = {
    "M&A": ["counterparty", "role (acquirer or target)", "price_per_share", "deal_value",
            "premium", "consideration (cash/stock)", "expected_close"],
    "Financing": ["amount", "instrument", "price", "investors", "use_of_proceeds"],
    "Earnings/Guidance": ["period", "revenue", "eps", "net_income", "guidance"],
    "Management change": ["person", "role", "change (appointed/departed)", "effective_date"],
    "Activism/Proxy": ["party", "proposal_or_demand", "outcome"],
    "Legal/Regulatory": ["matter", "counterparty_or_agency", "amount", "status"],
    "Other": ["key_fact"],
}


class ExtractedField(BaseModel):
    name: str
    value: str = Field(description="as written in the filing, e.g. '$325.0 million'")
    quote: str = Field(description="exact sentence or phrase from the filing containing value")


class FilingAnalysis(BaseModel):
    event_type: EventType
    summary: str = Field(description="one or two plain sentences: what happened")
    fields: list[ExtractedField]
    tone: Literal["positive", "neutral", "negative"]
    tone_reason: str = Field(description="one sentence")
    tone_quote: str = Field(description="exact phrase from the filing supporting the tone")


PROMPT_VERSION = "v3"

SYSTEM = f"""You read SEC filings (8-K and 6-K current reports) for analysts at an \
event-driven hedge fund. Classify the main event, summarize it, and extract key fields.

Event types: {", ".join(get_args(EventType))}.
Fields to extract for each type (only fields the filing actually states; skip the rest):
{chr(10).join(f"- {t}: {', '.join(f)}" for t, f in FIELDS_BY_TYPE.items())}

Rules:
- Every field must have "quote": text copied WORD FOR WORD from the filing that contains the \
value. Copy ONE continuous passage: no "...", no joining separate sentences, no paraphrasing or \
fixing typos. Keep quotes under 300 characters.
- "value" must be written as in the quote (same numbers and units).
- Never infer or compute a number that is not written in the filing. If unsure, omit the field.
- Tone is the event's likely effect on the company's shareholders, judged from the filing.
- SEC item codes are strong evidence (2.02 means results were reported). Override them only \
when the text clearly shows a different main event."""


def _section(text: str, start_pat: str, end_pat: str, limit: int) -> str:
    """From the first `start_pat` to `end_pat`, capped at `limit` chars. Skips cover pages and
    signature blocks so the token budget goes to the part that says what happened."""
    m = re.search(start_pat, text)
    body = text[m.start():] if m else text
    e = re.search(end_pat, body)
    return (body[:e.start()] if e else body)[:limit]


def filing_body(primary_text: str, limit: int) -> str:
    """The 8-K's own text: first "Item x.xx" up to the signature block."""
    return _section(primary_text, r"Item\s+\d\.\d\d", r"\nSIGNATURES?\n", limit)


def build_user_prompt(form: str, items: list[str], company: str, primary_text: str,
                      ex99_text: str | None, primary_chars: int, ex99_chars: int) -> str:
    label, _ = baseline(items)
    hints = ", ".join(f"{c} ({ITEM_RULES[c][0]})" for c in items if c in ITEM_RULES) or "none"
    parts = [f"Company: {company}\nForm: {form}\nSEC item codes: {hints} (rule label: {label})",
             "=== FILING ===\n" + filing_body(primary_text, primary_chars)]
    if ex99_text:
        parts.append("=== PRESS RELEASE (Exhibit 99.1) ===\n" + ex99_text[:ex99_chars])
    return "\n\n".join(parts)
