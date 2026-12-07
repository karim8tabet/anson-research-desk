"""M11: Anson's own 13D/13G reports. New filings (XML) are read exactly; older free-text
ones by pattern, leaving the stake blank when the pattern isn't there."""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from desk.config import Settings
from desk.db import Ownership
from desk.sec.client import SecClient, SecError
from desk.sec.parse import (
    FilingRef,
    archive_dir,
    html_to_text,
    parse_schedule_text,
    parse_schedule_xml,
    parse_subject_company,
    recent_filings,
)

log = logging.getLogger(__name__)

# Old free-text forms (until 2024) and the structured XML forms that replaced them.
OLD_FORMS = {"SC 13D", "SC 13D/A", "SC 13G", "SC 13G/A"}
XML_FORMS = {"SCHEDULE 13D", "SCHEDULE 13D/A", "SCHEDULE 13G", "SCHEDULE 13G/A"}


@dataclass
class OwnershipResult:
    saved: int = 0
    already_had: int = 0
    xml: int = 0
    text: int = 0
    text_parsed: int = 0  # old filings whose stake % was found
    failures: list[str] = field(default_factory=list)


def fetch_one(sec: SecClient, cik: int, f: FilingRef) -> Ownership:
    base = archive_dir(cik, f.accession)
    url = base + f.primary_document  # the readable (XSL-rendered) version for people
    if f.form in XML_FORMS:
        s = parse_schedule_xml(sec.get_bytes(base + "primary_doc.xml"))  # raw XML
        name, issuer_cik, source = s.issuer_name, s.issuer_cik, "xml"
    else:
        s = parse_schedule_text(html_to_text(sec.get_text(url)))
        subject = parse_subject_company(sec.get_text(base + f"{f.accession}-index.html"))
        name, issuer_cik = subject if subject else (None, None)
        source = "text"
    note = s.note
    if name is None:
        note = "; ".join(x for x in (note, "issuer name not found") if x)
    return Ownership(accession=f.accession, form=f.form, filed_at=f.filed,
                     event_date=s.event_date, issuer_name=name, issuer_cik=issuer_cik,
                     cusip=s.cusip, stake_pct=s.stake_pct, shares=s.shares, source=source,
                     parse_note=note, url=url)


def run_ownership(settings: Settings, sec: SecClient, engine: Engine) -> OwnershipResult:
    res = OwnershipResult()
    refs = recent_filings(sec.submissions(settings.anson_cik), OLD_FORMS | XML_FORMS)
    with Session(engine) as db:
        known = set(db.scalars(select(Ownership.accession)))
        for f in refs:
            if f.accession in known:
                res.already_had += 1
                continue
            try:
                row = fetch_one(sec, settings.anson_cik, f)
            except (SecError, ValueError, ET.ParseError) as e:  # bad download or bad XML
                msg = f"{f.accession} {f.form} {f.filed}: {e}"
                log.warning("ownership: %s", msg)
                res.failures.append(msg)
                continue
            db.add(row)
            db.commit()
            res.saved += 1
            if row.source == "xml":
                res.xml += 1
            else:
                res.text += 1
                res.text_parsed += row.stake_pct is not None
    log.info("ownership: %d saved (%d xml, %d text, %d/%d text %% parsed), %d known, "
             "%d failures", res.saved, res.xml, res.text, res.text_parsed, res.text,
             res.already_had, len(res.failures))
    return res
