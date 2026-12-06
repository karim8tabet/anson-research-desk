"""M10: Ask (RAG = retrieve, then answer). Filing text is cut into 180-word chunks, turned
into embeddings (lists of numbers where similar meaning = nearby numbers) by a small local
model, and stored in ChromaDB under data/chroma/. A question retrieves the closest chunks;
the LLM may answer only from those, citing accession + exact quote; code then checks every
quote against the retrieved text, like the M4 field check.

ChromaDB is used embedded (PersistentClient, a local folder). Never run it as a server: its
HTTP API has open advisories (see DECISIONS.md, M10)."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import chromadb
from chromadb.config import Settings as ChromaSettings
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from desk.config import Settings
from desk.db import Company, Filing
from desk.llm import LLMClient
from desk.pipeline.verify import check_field, normalize

log = logging.getLogger(__name__)

NOT_FOUND = "Not found in the filings."
PROMPT_VERSION = "ask-v1"
Embedder = Callable[[list[str]], list[list[float]]]


def chunk_text(text: str, words: int = 180, overlap: int = 30) -> list[str]:
    """180-word pieces: the embedding model reads only ~256 tokens (~190 words), so longer
    chunks would be cut off and their ends never found. Each starts 30 words before the
    previous one ended, so a sentence on a boundary appears whole in at least one chunk."""
    w = text.split()
    step = words - overlap
    return [" ".join(w[i:i + words]) for i in range(0, max(len(w) - overlap, 1), step)
            if w[i:i + words]]


def default_embedder() -> Embedder:
    """Chroma's bundled all-MiniLM-L6-v2 (ONNX, runs on CPU; ~80 MB download on first use)."""
    from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

    ef = DefaultEmbeddingFunction()

    def embed(texts: list[str]) -> list[list[float]]:
        return [[float(x) for x in v] for v in ef(texts)]

    return embed


@dataclass
class Chunk:
    id: str
    text: str
    accession: str
    cik: int
    company: str
    ticker: str | None
    form: str
    filed_at: str
    source: str  # "press release" or "filing"
    url: str
    distance: float  # cosine distance: 0 = same direction, larger = less related


class FilingIndex:
    """The Chroma collection plus the embedder used for both documents and questions."""

    def __init__(self, path: Path, embed: Embedder | None = None) -> None:
        client = chromadb.PersistentClient(
            path=str(path), settings=ChromaSettings(anonymized_telemetry=False))
        self._col = client.get_or_create_collection(
            "filings", embedding_function=None, configuration={"hnsw": {"space": "cosine"}})
        self._embed = embed

    def _embedder(self) -> Embedder:
        if self._embed is None:  # loaded only when something needs embedding
            self._embed = default_embedder()
        return self._embed

    def count(self) -> int:
        return self._col.count()

    def indexed_accessions(self) -> set[str]:
        metas = self._col.get(include=["metadatas"])["metadatas"] or []
        return {str(m["accession"]) for m in metas}

    def add(self, ids: list[str], texts: list[str], metas: list[dict[str, Any]]) -> None:
        self._col.add(ids=ids, documents=texts, metadatas=cast(Any, metas),
                      embeddings=cast(Any, self._embedder()(texts)))

    def query(self, question: str, k: int = 8, cik: int | None = None) -> list[Chunk]:
        if self.count() == 0:
            return []
        r = self._col.query(query_embeddings=self._embedder()([question]),  # type: ignore[arg-type]
                            n_results=k, where={"cik": cik} if cik is not None else None,
                            include=["documents", "metadatas", "distances"])
        ids, docs = r["ids"][0], (r["documents"] or [[]])[0]
        metas, dists = (r["metadatas"] or [[]])[0], (r["distances"] or [[]])[0]
        return [Chunk(id=i, text=d, accession=str(m["accession"]), cik=int(m["cik"]),  # type: ignore[arg-type]
                      company=str(m["company"]), ticker=str(m["ticker"]) or None,
                      form=str(m["form"]), filed_at=str(m["filed_at"]),
                      source=str(m["source"]), url=str(m["url"]), distance=round(dist, 3))
                for i, d, m, dist in zip(ids, docs, metas, dists, strict=True)]


@dataclass
class IndexResult:
    filings: int = 0
    chunks: int = 0
    already_indexed: int = 0


def index_filings(settings: Settings, engine: Engine, index: FilingIndex) -> IndexResult:
    """Add every saved filing not yet in the index (press release and filing body)."""
    res = IndexResult()
    done = index.indexed_accessions()
    with Session(engine) as db:
        companies: dict[int, Company] = {}
        for c in db.scalars(select(Company)):
            if c.cik is not None:
                companies.setdefault(c.cik, c)
        filings = list(db.scalars(select(Filing).order_by(Filing.filed_at)))
        for f in filings:
            if f.accession in done:
                res.already_indexed += 1
                continue
            co = companies.get(f.cik)
            base = {"accession": f.accession, "cik": f.cik, "form": f.form,
                    "filed_at": str(f.filed_at), "url": f.url,
                    "company": co.name if co else str(f.cik),
                    "ticker": (co.ticker or "") if co else ""}
            ids: list[str] = []
            texts: list[str] = []
            metas: list[dict[str, Any]] = []
            for tag, source, path in (("pr", "press release", f.ex99_text_path),
                                      ("body", "filing", f.text_path)):
                if not path:
                    continue
                for n, chunk in enumerate(chunk_text(Path(path).read_text(encoding="utf-8"))):
                    ids.append(f"{f.accession}-{tag}-{n}")
                    texts.append(chunk)
                    metas.append({**base, "source": source})
            if ids:
                index.add(ids, texts, metas)
                res.filings += 1
                res.chunks += len(ids)
    log.info("index: %d new filing(s), %d chunk(s), %d already indexed", res.filings,
             res.chunks, res.already_indexed)
    return res


# --- answering ------------------------------------------------------------------------------

class LLMCitation(BaseModel):
    accession: str
    quote: str = Field(description="exact sentence copied from that excerpt, no '...'")


class AskAnswer(BaseModel):
    found: bool = Field(description="false if the excerpts do not answer the question")
    answer: str
    citations: list[LLMCitation]


SYSTEM = """You answer questions about SEC filings for an investment analyst.
Use ONLY the numbered excerpts in the user message. Do not use outside knowledge.
- If the excerpts answer the question: found=true, a short direct answer (1-3 sentences),
  and for every fact a citation with the excerpt's accession number and a quote copied
  word for word from that excerpt. One continuous passage per quote; never use "...".
- If they do not contain the answer, or only partly: found=false, answer "Not found in the
  filings.", citations empty. Never guess, estimate or fill gaps.
Reply with JSON only."""


class AskCitation(BaseModel):
    accession: str
    company: str
    ticker: str | None
    quote: str
    verified: bool
    score: float
    url: str | None


class AskSource(BaseModel):
    accession: str
    company: str
    ticker: str | None
    form: str
    filed_at: str
    source: str
    distance: float
    text: str
    url: str


class AskOut(BaseModel):
    question: str
    found: bool
    answer: str
    citations: list[AskCitation]
    sources: list[AskSource]
    warning: str | None
    tokens_in: int
    tokens_out: int


def build_prompt(question: str, hits: list[Chunk]) -> str:
    parts = [f"Question: {question}", "", "Excerpts:"]
    for n, h in enumerate(hits, 1):
        parts += [f"[{n}] accession {h.accession} | {h.company} ({h.ticker or h.cik}) | "
                  f"{h.form} filed {h.filed_at} | {h.source}", h.text, ""]
    return "\n".join(parts)


def answer_question(settings: Settings, llm: LLMClient, index: FilingIndex, question: str,
                    cik: int | None = None, k: int = 8) -> AskOut:
    hits = index.query(question, k=k, cik=cik)
    sources = [AskSource(accession=h.accession, company=h.company, ticker=h.ticker,
                         form=h.form, filed_at=h.filed_at, source=h.source,
                         distance=h.distance, text=h.text, url=h.url) for h in hits]
    if not hits:
        return AskOut(question=question, found=False, answer=NOT_FOUND, citations=[],
                      sources=[], warning=None, tokens_in=0, tokens_out=0)

    key = hashlib.sha256(f"{question}|{cik}|{[h.id for h in hits]}".encode()).hexdigest()
    r = llm.complete_json(system=SYSTEM, user=build_prompt(question, hits), schema=AskAnswer,
                          cache_key=f"{PROMPT_VERSION}-{key[:16]}")
    a: AskAnswer = r.data
    if not a.found:
        return AskOut(question=question, found=False, answer=NOT_FOUND, citations=[],
                      sources=sources, warning=None, tokens_in=r.tokens_in,
                      tokens_out=r.tokens_out)

    by_acc: dict[str, list[Chunk]] = {}
    for h in hits:
        by_acc.setdefault(h.accession, []).append(h)
    citations = []
    for c in a.citations:
        chunks = by_acc.get(c.accession, [])
        # A quote counts only if it is in an excerpt the model was shown for that accession.
        check = check_field("", c.quote, normalize(" ".join(h.text for h in chunks)),
                            settings.quote_min_score) if chunks else None
        first = chunks[0] if chunks else None
        citations.append(AskCitation(
            accession=c.accession, company=first.company if first else "unknown",
            ticker=first.ticker if first else None, quote=c.quote,
            verified=bool(check and check.verified), score=check.quote_score if check else 0.0,
            url=first.url if first else None))

    bad = sum(not c.verified for c in citations)
    warning = None
    if not citations or bad == len(citations):
        warning = ("No citation could be matched to the filing text: treat this answer as "
                   "unverified.")
    elif bad:
        warning = f"{bad} of {len(citations)} citation(s) unverified: check them before use."
    return AskOut(question=question, found=True, answer=a.answer, citations=citations,
                  sources=sources, warning=warning, tokens_in=r.tokens_in,
                  tokens_out=r.tokens_out)
