"""Parsers for EDGAR documents. Pure functions: bytes/dicts in, plain data out."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date
from typing import Any


@dataclass(frozen=True)
class FilingRef:
    accession: str
    form: str
    filed: date
    report_date: date | None
    primary_document: str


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
