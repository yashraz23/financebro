"""The IRS library (SPEC §7.6; DECISIONS D-024).

Official IRS pages, cut into sections. Each section keeps its exact link (the page plus the
section's own anchor), its title and its tax year, so every answer can link the claim it makes and
say which year it's about. US government works are public domain; the text lives in
data/irs_library.jsonl.gz and is rebuilt with:

    uv run python -m pipelines.tax.library --build

Search is BM25 over words, in memory (a few thousand sections). No model, no embeddings: an exact
phrase like "self-employment tax" or "nonresident alien" matters more here than paraphrase, and
the result is the same on every run.
"""

import argparse
import gzip
import html
import json
import math
import re
from collections import Counter
from dataclasses import asdict, dataclass
from functools import lru_cache
from html.parser import HTMLParser
from typing import ClassVar

from core.config import API_DIR

LIBRARY = API_DIR / "data" / "irs_library.jsonl.gz"
MAX_CHUNK = 1500

# (url, tax year when the page title doesn't say). The spec's starting set, plus the pages that
# hold the newer facts (the 2026 standard deduction, the 2025-2028 senior deduction) and free help.
SOURCES: list[tuple[str, int | None]] = [
    ("https://www.irs.gov/publications/p17", None),
    ("https://www.irs.gov/publications/p334", None),
    ("https://www.irs.gov/publications/p505", None),
    ("https://www.irs.gov/publications/p519", None),
    ("https://www.irs.gov/publications/p554", None),
    ("https://www.irs.gov/publications/p970", None),
    ("https://www.irs.gov/instructions/i1040gi", None),
    ("https://www.irs.gov/newsroom/working-families-tax-cuts-individuals-and-workers", 2026),
    (
        "https://www.irs.gov/newsroom/one-big-beautiful-bill-act-tax-deductions-for-working-americans-and-seniors",
        2025,
    ),
    ("https://www.irs.gov/businesses/small-businesses-self-employed/estimated-taxes", 2026),
    ("https://www.irs.gov/individuals/free-tax-return-preparation-for-qualifying-taxpayers", 2026),
]


@dataclass(frozen=True)
class Chunk:
    url: str  # with the section anchor
    title: str  # "Publication 554 (2025): Standard Deduction"
    tax_year: int | None
    text: str


class _Sections(HTMLParser):
    """Headings and the text under them, inside the page's main content."""

    HEADINGS: ClassVar[frozenset[str]] = frozenset({"h1", "h2", "h3", "h4"})
    SKIP: ClassVar[frozenset[str]] = frozenset(
        {"script", "style", "nav", "header", "footer", "noscript", "svg", "form"}
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_main = False
        self.skip = 0
        self.heading: str | None = None
        self.heading_text: list[str] = []
        self.anchor = ""
        self.pending_anchor = ""
        self.sections: list[tuple[str, str, list[str]]] = []  # (anchor, heading, paragraphs)
        self.buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "main" or (a.get("id") == "main-content"):
            self.in_main = True
        if not self.in_main:
            return
        if tag in self.SKIP:
            self.skip += 1
        name = a.get("name") or (a.get("id") if tag in self.HEADINGS or tag == "a" else None)
        if name and (name.startswith("en_US_") or tag in self.HEADINGS):
            self.pending_anchor = name
        if tag in self.HEADINGS and not self.skip:
            self._flush()
            self.heading = tag
            self.heading_text = []
        if tag in ("p", "li", "tr", "br", "div") and not self.heading:
            self._flush_para()

    def handle_endtag(self, tag: str) -> None:
        if not self.in_main:
            return
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == self.heading:
            title = " ".join("".join(self.heading_text).split())
            self.sections.append((self.pending_anchor, title, []))
            self.pending_anchor = ""
            self.heading = None
        elif tag in ("p", "li", "tr", "td", "th"):
            self._flush_para()
        if tag == "main":
            self._flush()
            self.in_main = False

    def handle_data(self, data: str) -> None:
        if not self.in_main or self.skip:
            return
        if self.heading:
            self.heading_text.append(data)
        else:
            self.buf.append(data)

    def _flush_para(self) -> None:
        text = " ".join("".join(self.buf).split())
        self.buf = []
        if text and self.sections:
            self.sections[-1][2].append(text)

    def _flush(self) -> None:
        self._flush_para()


def _year(page_title: str, fallback: int | None) -> int | None:
    m = re.search(r"\((20\d\d)\)", page_title) or re.search(r"\b(20\d\d)\b", page_title)
    return int(m.group(1)) if m else fallback


def parse(url: str, page: str, fallback_year: int | None) -> list[Chunk]:
    title_m = re.search(r"<title>(.*?)</title>", page, re.S)
    page_title = html.unescape(title_m.group(1)).split("|")[0].strip() if title_m else url
    year = _year(page_title, fallback_year)
    parser = _Sections()
    parser.feed(page)
    chunks: list[Chunk] = []
    for anchor, heading, paras in parser.sections:
        if not paras or not heading:
            continue
        link = f"{url}#{anchor}" if anchor else url
        piece: list[str] = []
        size = 0
        for p in paras:
            if size + len(p) > MAX_CHUNK and piece:
                chunks.append(Chunk(link, f"{page_title}: {heading}", year, " ".join(piece)))
                piece, size = [], 0
            piece.append(p[:MAX_CHUNK])
            size += len(p)
        if piece:
            chunks.append(Chunk(link, f"{page_title}: {heading}", year, " ".join(piece)))
    return chunks


def build() -> int:
    import httpx

    client = httpx.Client(
        headers={"User-Agent": "Mozilla/5.0 (compatible; irs-library-builder)"},
        follow_redirects=True,
        timeout=60,
    )
    everything: list[Chunk] = []
    for url, year in SOURCES:
        response = client.get(url)
        response.raise_for_status()
        found = parse(url, response.text, year)
        print(f"{url}: {len(found)} sections")
        everything += found
    LIBRARY.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(LIBRARY, "wt", encoding="utf-8") as out:
        for c in everything:
            out.write(json.dumps(asdict(c), ensure_ascii=False) + "\n")
    return len(everything)


# ---- Search -------------------------------------------------------------------------------------

_WORD = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_STOP = set(
    "a an and are as at be by can do does for from has have how i if in is it its me my of on or "
    "our so that the their them they this to us was we what when where which who will with you "
    "your".split()
)


def _tokens(text: str) -> list[str]:
    """Words, with each hyphenated compound also split into its parts ("self-employment" is also
    "self" and "employment"; "1099-NEC" is also "1099" and "nec")."""
    out: list[str] = []
    for w in _WORD.findall(text.lower()):
        if w in _STOP:
            continue
        out.append(w)
        if "-" in w:
            out.extend(p for p in w.split("-") if p and p not in _STOP)
    return out


@dataclass
class _Index:
    chunks: list[Chunk]
    docs: list[Counter[str]]
    lengths: list[int]
    df: Counter[str]
    avg: float


@lru_cache
def _index() -> _Index:
    chunks: list[Chunk] = []
    if LIBRARY.exists():
        with gzip.open(LIBRARY, "rt", encoding="utf-8") as f:
            chunks = [Chunk(**json.loads(line)) for line in f if line.strip()]
    docs = [Counter(_tokens(f"{c.title} {c.title} {c.text}")) for c in chunks]
    df: Counter[str] = Counter()
    for d in docs:
        df.update(d.keys())
    lengths = [sum(d.values()) for d in docs]
    return _Index(chunks, docs, lengths, df, (sum(lengths) / len(lengths)) if lengths else 1.0)


def search(query: str, k: int = 5) -> list[Chunk]:
    """The k best sections for a question (BM25, k1=1.5, b=0.75)."""
    idx = _index()
    terms = set(_tokens(query))
    n = len(idx.chunks)
    scored: list[tuple[float, int]] = []
    for i, doc in enumerate(idx.docs):
        score = 0.0
        for t in terms:
            f = doc.get(t)
            if not f:
                continue
            idf = math.log(1 + (n - idx.df[t] + 0.5) / (idx.df[t] + 0.5))
            score += idf * f * 2.5 / (f + 1.5 * (0.25 + 0.75 * idx.lengths[i] / idx.avg))
        if score > 0:
            scored.append((score, i))
    scored.sort(reverse=True)
    return [idx.chunks[i] for _, i in scored[:k]]


def main() -> int:
    parser = argparse.ArgumentParser(description="Build or query the IRS library.")
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--search")
    args = parser.parse_args()
    if args.build:
        print(f"{build()} sections written to {LIBRARY}")
    if args.search:
        for c in search(args.search):
            print(f"[{c.tax_year}] {c.title}\n  {c.url}\n  {c.text[:200]}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
