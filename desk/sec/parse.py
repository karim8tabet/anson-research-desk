"""Parsers for EDGAR documents. Pure functions: bytes/dicts in, plain data out."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date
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
