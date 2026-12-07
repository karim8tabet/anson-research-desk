"""Parsers for EDGAR documents. Pure functions: bytes/dicts in, plain data out."""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from bs4 import BeautifulSoup


@dataclass(frozen=True)
class FilingRef:
    accession: str
    form: str
    filed: date
    report_date: date | None
    primary_document: str
    items: tuple[str, ...] = ()  # 8-K item codes, e.g. ("2.02", "9.01")


def recent_filings(submissions: dict[str, Any], forms: set[str]) -> list[FilingRef]:
    """Rows of `filings.recent` whose form is in `forms`, newest first."""
    r = submissions["filings"]["recent"]
    out = []
    for i, form in enumerate(r["form"]):
        if form in forms:
            rd = r["reportDate"][i]
            out.append(FilingRef(
                accession=r["accessionNumber"][i],
                form=form,
                filed=date.fromisoformat(r["filingDate"][i]),
                report_date=date.fromisoformat(rd) if rd else None,
                primary_document=r["primaryDocument"][i],
                items=tuple(x.strip() for x in (r.get("items") or [""] * len(r["form"]))[i]
                            .split(",") if x.strip()),
            ))
    return sorted(out, key=lambda f: f.filed, reverse=True)


def archive_dir(cik: int, accession: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/"


@dataclass(frozen=True)
class InfoTableRow:
    issuer: str
    title_of_class: str
    cusip: str
    value_usd: int  # 13F values are in dollars since 2023 (they used to be thousands)
    shares: int
    share_type: str  # SH (shares) or PRN (principal amount, e.g. convertible notes)
    put_call: str | None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(el: ET.Element, name: str) -> str | None:
    for c in el.iter():
        if _local(c.tag) == name:
            return (c.text or "").strip()
    return None


def parse_info_table(xml: bytes) -> list[InfoTableRow]:
    """Parse a 13F information table. Namespace-agnostic: filers use different prefixes."""
    root = ET.fromstring(xml)
    rows = []
    for el in root.iter():
        if _local(el.tag) != "infoTable":
            continue
        rows.append(InfoTableRow(
            issuer=_child_text(el, "nameOfIssuer") or "",
            title_of_class=_child_text(el, "titleOfClass") or "",
            cusip=(_child_text(el, "cusip") or "").upper(),
            value_usd=int(_child_text(el, "value") or 0),
            shares=int(_child_text(el, "sshPrnamt") or 0),
            share_type=_child_text(el, "sshPrnamtType") or "",
            put_call=_child_text(el, "putCall") or None,
        ))
    return rows


def find_info_table(index: dict[str, Any]) -> str | None:
    """The info table XML has an arbitrary file name; it's the .xml that isn't primary_doc."""
    names = [i["name"] for i in index["directory"]["item"]]
    xmls = [n for n in names if n.lower().endswith(".xml") and n != "primary_doc.xml"]
    return xmls[0] if len(xmls) == 1 else None


@dataclass(frozen=True)
class IndexDoc:
    type: str  # e.g. "8-K", "EX-99.1", "GRAPHIC"
    filename: str
    description: str


def parse_filing_index(html: str) -> list[IndexDoc]:
    """Documents listed on a filing's <accession>-index.html page (the only place that
    says which file is which exhibit; file names are chosen freely by each filer)."""
    soup = BeautifulSoup(html, "html.parser")
    docs = []
    for tr in soup.find_all("tr"):
        tds = tr.find_all("td")
        link = tds[2].find("a") if len(tds) >= 4 else None
        if link is None:
            continue
        docs.append(IndexDoc(type=tds[3].get_text(strip=True),
                             filename=link.get_text(strip=True),
                             description=tds[1].get_text(strip=True)))
    return docs


_EX99_1 = re.compile(r"^EX-99(\.0?1)?$", re.I)  # EX-99.1, EX-99.01, or a lone EX-99


def press_release(docs: list[IndexDoc]) -> IndexDoc | None:
    return next((d for d in docs if _EX99_1.match(d.type)), None)


def html_to_text(html: str) -> str:
    """Readable text from a filing. Drops scripts/styles and the hidden inline-XBRL header
    (machine-readable tags that would otherwise show up as noise)."""
    soup = BeautifulSoup(html, "html.parser")
    for el in soup.find_all(["script", "style", "ix:header"]):
        el.decompose()
    text = soup.get_text("\n")
    lines = (re.sub(r"[ \t\xa0]+", " ", ln).strip() for ln in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


# --- 13D / 13G ownership reports (M11) ---------------------------------------------------

@dataclass(frozen=True)
class ScheduleData:
    issuer_name: str | None
    issuer_cik: int | None
    cusip: str | None
    event_date: date | None
    stake_pct: float | None  # percent of the share class; None = not found, never guessed
    shares: int | None
    note: str | None = None  # why something is missing or how it was chosen


def _num(s: str | None) -> float | None:
    try:
        return float(s.replace(",", "")) if s else None
    except ValueError:
        return None


def _us_date(s: str | None) -> date | None:
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", (s or "").strip())
    return date(int(m[3]), int(m[1]), int(m[2])) if m else None


def parse_schedule_xml(xml: bytes) -> ScheduleData:
    """New structured SCHEDULE 13D / 13G (EDGAR XML since Dec 2024). Tag names differ
    between the two forms, so both spellings are read. Each reporting person has its own
    block; the stake is Anson's: the highest % among persons named "Anson..." (group
    filings also list partner funds and individuals)."""
    root = ET.fromstring(xml)

    def first(*names: str) -> str | None:
        for n in names:
            v = _child_text(root, n)
            if v:
                return v
        return None

    persons = []
    for el in root.iter():
        if _local(el.tag) in ("coverPageHeaderReportingPersonDetails", "reportingPersonInfo"):
            name = _child_text(el, "reportingPersonName") or ""
            pct = _num(_child_text(el, "classPercent") or _child_text(el, "percentOfClass"))
            shares = _num(_child_text(el, "reportingPersonBeneficiallyOwnedAggregateNumberOfShares")
                          or _child_text(el, "aggregateAmountOwned"))
            persons.append((name, pct, shares))
    anson = [p for p in persons if p[0].lower().startswith("anson") and p[1] is not None]
    pool = anson or [p for p in persons if p[1] is not None]
    best = max(pool, key=lambda p: p[1] or 0.0) if pool else None
    note = None
    if best is None:
        note = "no percent of class in the filing"
    elif not anson:
        note = "no reporting person named Anson; highest % of all persons used"
    cik = first("issuerCik", "issuerCIK")
    return ScheduleData(
        issuer_name=first("issuerName"), issuer_cik=int(cik) if cik else None,
        cusip=first("issuerCusipNumber", "issuerCUSIP"),
        event_date=_us_date(first("eventDateRequiresFilingThisStatement", "dateOfEvent")),
        stake_pct=best[1] if best else None,
        shares=int(best[2]) if best and best[2] is not None else None, note=note)


_PCT = re.compile(r"percent\s+of\s+class\s+represented\s+by\s+amount\s+in\s+row\s*"
                  r"\(?\s*\d+\s*\)?\s*:?\s*(\d+(?:\.\d+)?)\s*%", re.I)
_SHARES = re.compile(r"aggregate\s+amount\s+beneficially\s+owned\s+by\s+each\s+reporting\s+"
                     r"person\s*:?\s*([\d,]{1,15})\b", re.I)
_CUSIP = re.compile(r"\b([0-9A-Z]{6}[0-9A-Z]{2}[0-9])\s*\(?\s*CUSIP\s+Number", re.I)
_EVENT = re.compile(r"([A-Z][a-z]+\.?\s+\d{1,2},\s*\d{4})\s*\(?\s*Date\s+of\s+Event", re.I)


def parse_schedule_text(text: str) -> ScheduleData:
    """Old free-text SC 13D / SC 13G (before the XML format). Reads the cover-page rows by
    pattern; the stake is the highest % across the cover pages (one per reporting person).
    Anything not found stays None with a note instead of being guessed."""
    pcts = [float(m[1]) for m in _PCT.finditer(text)]
    shares = [int(m[1].replace(",", "")) for m in _SHARES.finditer(text)
              if m[1].replace(",", "").isdigit()]
    cusip = _CUSIP.search(text)
    ev = _EVENT.search(text)
    event_date = None
    if ev:
        try:
            event_date = datetime.strptime(re.sub(r"\.|\s+", " ", ev[1]).replace(" ,", ","),
                                           "%B %d, %Y").date()
        except ValueError:
            event_date = None
    return ScheduleData(
        issuer_name=None, issuer_cik=None, cusip=cusip[1] if cusip else None,
        event_date=event_date, stake_pct=max(pcts) if pcts else None,
        shares=max(shares) if shares else None,
        note=None if pcts else "percent of class not parsed from the text; open the filing")


_SUBJECT = re.compile(r'class="companyName">\s*([^<]+?)\s*\(Subject\)\s*<acronym[^>]*>CIK'
                      r'</acronym>:\s*<a[^>]*CIK=0*(\d+)')


def parse_subject_company(index_html: str) -> tuple[str, int] | None:
    """The issuer ("Subject") on an EDGAR filing index page; old 13D/13G have no structured
    issuer field."""
    m = _SUBJECT.search(index_html)
    return (html.unescape(m[1]).strip(), int(m[2])) if m else None
