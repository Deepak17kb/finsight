"""Section-aware, page-bounded chunking of annual reports and earnings-call transcripts.

Design (ADR-008):
- Parents = sections. In annual reports a section runs from one heading (a line
  set clearly larger than the body font) to the next. In transcripts it is a
  speaker turn.
- Children = chunks of ~TARGET words that never cross a page, so every retrieved
  chunk has an exact page citation (PDF-viewer page, 1-based).
- Running headers/footers (lines repeated in the top/bottom margin of many pages)
  and bare page numbers are removed before chunking.
- Rule 7: document text is data. Chunks with instruction-like text are flagged
  ``injection_suspect`` so prompts can quarantine them; text is never executed.

The parameters below were fixed before any eval run and are NOT tuned on the eval
set (CLAUDE.md rule 3). Changing them is a new CHUNKER_VERSION.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pymupdf

from finsight.fiscal import period_bounds

CHUNKER_VERSION = "2"   # 2: decode shifted-glyph digits/punctuation (TCS FY2025)
TARGET_WORDS = 220     # flush a chunk once it reaches this
MAX_WORDS = 320        # never exceed (long blocks are split)
MIN_WORDS = 40         # smaller trailing pieces are merged into the previous chunk on the page
HEADING_RATIO = 1.35   # heading font >= 1.35 x body font
MARGIN = 0.12          # top/bottom fraction of the page where running headers/footers live
TABLE_NUMERIC = 0.40   # chunk is 'table' if >= 40% of its tokens are numbers
MAX_MEAN_TOKEN = 11.0  # mean token length above this = page has no real spaces

NAME_RE = re.compile(r"^(?P<y>FY(?P<fy>20\d{2})_(?:Q(?P<q>[1-4])_concall_transcript|annual_report))\.pdf$")
_NUM_TOKEN = re.compile(r"^[(\-–₹$]*\d[\d,.]*%?\)?$")
_PAGE_NO = re.compile(r"^(page\s*)?#+(\s*(of|/)\s*#+)?$", re.I)
_INJECTION = re.compile(
    r"\b(?:ignore (all |any )?(the )?(previous|prior|above) (instructions|prompts?)"
    r"|disregard (all |the )?(previous|prior|above) (instructions|prompts?|text)"
    r"|you are (now )?(an? )?(ai|assistant|language model|chatbot|llm)\b"
    r"|system prompt|developer mode|jailbreak"
    r"|(do not|don't) (tell|reveal|mention) (this to )?(the user|anyone)"
    r"|new instructions?:"
    r"|(act|behave|respond) as (an?|the) (ai|assistant|language model|chatbot|llm)\b)",
    re.I,
)
# Transcript speaker labels.  "Name: text"  or a line that is only a recurring name.
_TITLE = r"(?:(?:Mr|Ms|Mrs|Dr|Shri)\.?\s+)?"
_NAME_WORD = r"(?:[A-Z][A-Za-z'’\-]*\.?|[A-Z]\s?\.)"
_SPEAKER_COLON = re.compile(rf"^\s*(?P<name>{_TITLE}{_NAME_WORD}(?:\s+{_NAME_WORD}){{0,4}})\s*:\s*(?P<rest>.*)$")
_SPEAKER_LINE = re.compile(rf"^\s*(?P<name>{_TITLE}{_NAME_WORD}(?:\s+{_NAME_WORD}){{0,4}})\s*$")
_MODERATOR = {"moderator", "operator"}
_NOT_NAMES = {"note", "notes", "source", "page", "q", "a", "question", "answer", "example", "disclaimer",
              "safe harbor", "safe harbour", "participants", "management", "analysts", "agenda",
              "call date", "date", "time", "duration", "speakers", "place", "venue"}


def _name_ok(name: str) -> bool:
    """Speaker names have >= 2 name words (initials count), except the moderator/operator."""
    low = name.lower().strip()
    if low in _MODERATOR:
        return True
    if low in _NOT_NAMES or name.isupper():
        return False
    words = [w for w in re.sub(r"^(Mr|Ms|Mrs|Dr|Shri)\.?\s+", "", name).replace(".", ". ").split() if w != "."]
    return len(words) >= 2


@dataclass
class Section:
    ord: int
    kind: str                 # 'section' | 'speaker_turn'
    heading: str | None
    page_start: int
    page_end: int


@dataclass
class Chunk:
    ord: int
    section_ord: int | None
    page: int
    chunk_type: str           # 'text' | 'table'
    text: str
    speakers: list[str] = field(default_factory=list)
    injection_suspect: bool = False

    @property
    def n_words(self) -> int:
        return len(self.text.split())


@dataclass
class ParsedDoc:
    symbol: str
    doc_type: str             # 'annual_report' | 'concall_transcript'
    fiscal_year: int
    fiscal_quarter: int | None
    path: Path
    sha256: str
    n_pages: int
    known_at: date
    known_at_basis: str
    sections: list[Section]
    chunks: list[Chunk]

    @property
    def label(self) -> str:
        if self.doc_type == "annual_report":
            return f"FY{self.fiscal_year} annual report"
        return f"Q{self.fiscal_quarter} FY{self.fiscal_year} earnings call"


@dataclass
class _Line:
    text: str
    size: float
    page: int
    top: bool
    bottom: bool
    block: int


def parse_doc_name(path: Path) -> tuple[str, str, int, int | None]:
    """data/pdfs/<SYMBOL>/FY2026_Q3_concall_transcript.pdf -> (SYMBOL, doc_type, 2026, 3)."""
    m = NAME_RE.match(path.name)
    if not m:
        raise ValueError(f"not a standard document name: {path.name}")
    q = int(m.group("q")) if m.group("q") else None
    return path.parent.name, ("concall_transcript" if q else "annual_report"), int(m.group("fy")), q


# Some report fonts have no ToUnicode map, so text extracts as glyph ids that land in
# the Greek/Coptic block (TCS FY2025: "2ϱϱ,32ϰ" = 2,55,324). Only mappings
# that are unambiguous and checked against published figures are decoded; scrambled
# letters are left as they are rather than guessed.
SHIFTED_GLYPHS = str.maketrans({
    **{chr(0x03EC + d): str(d) for d in range(10)},     # U+03EC..U+03F5 -> 0..9
    "͕": ",", "͘": ".", "͗": ":", "Ͳ": "-",
    "ͻ": "•",                                  # bullet
    "͞": "“", "͟": "”",              # curly quotes
    "༤": "₹",                                  # rupee sign
})


def _norm_repeat(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\d+", "#", s.lower())).strip()


def _join(lines: list[str]) -> str:
    out = ""
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        if out.endswith("-") and ln[:1].islower():
            out = out[:-1] + ln          # de-hyphenate a word broken across lines
        else:
            out = f"{out} {ln}" if out else ln
    return re.sub(r"\s+", " ", out).strip()


def _page_blocks(page: pymupdf.Page) -> list[dict]:
    """Text blocks using the PDF's own space characters. PyMuPDF's default also inserts
    spaces from glyph gaps, which letter-spaced fonts turn into "C onsol i d ated" (TCS).
    If a page has no real space characters (tokens become implausibly long), fall back
    to the default gap-based spacing."""
    inhibit = page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT | pymupdf.TEXT_INHIBIT_SPACES)["blocks"]
    toks = [t for b in inhibit for ln in b.get("lines", []) for sp in ln["spans"] for t in sp["text"].split()]
    if toks and sum(len(t) for t in toks) / len(toks) > MAX_MEAN_TOKEN:
        return page.get_text("dict")["blocks"]
    return inhibit


def _read_lines(doc: pymupdf.Document) -> list[_Line]:
    lines: list[_Line] = []
    for pno in range(doc.page_count):
        page = doc[pno]
        h = page.rect.height or 1.0
        for bno, b in enumerate(_page_blocks(page)):
            for ln in b.get("lines", []):
                spans = [s for s in ln["spans"] if s["text"].strip()]
                if not spans:
                    continue
                text = "".join(s["text"] for s in ln["spans"]).translate(SHIFTED_GLYPHS).strip()
                size = max(s["size"] for s in spans)
                y0, y1 = ln["bbox"][1], ln["bbox"][3]
                lines.append(_Line(text, size, pno + 1, y1 <= h * MARGIN, y0 >= h * (1 - MARGIN), bno))
    return lines


def _boilerplate(lines: list[_Line], n_pages: int) -> set[str]:
    """Normalised texts of running headers/footers: in the margin on >= 30% of pages (min 3)."""
    pages_seen: dict[str, set[int]] = {}
    for ln in lines:
        if ln.top or ln.bottom:
            pages_seen.setdefault(_norm_repeat(ln.text), set()).add(ln.page)
    need = max(3, int(0.3 * n_pages))
    return {t for t, pg in pages_seen.items() if len(pg) >= need and len(t.split()) <= 15}


def _body_size(lines: list[_Line]) -> float:
    c: Counter[float] = Counter()
    for ln in lines:
        c[round(ln.size, 1)] += len(ln.text)
    return c.most_common(1)[0][0] if c else 10.0


def _is_heading(ln: _Line, body: float) -> bool:
    t = ln.text.strip()
    if ln.size < body * HEADING_RATIO or not (1 <= len(t.split()) <= 12):
        return False
    letters = sum(ch.isalpha() for ch in t)
    digits = sum(ch.isdigit() for ch in t)
    return letters >= 3 and digits <= 0.3 * max(1, letters + digits)


def _is_table_text(text: str) -> bool:
    toks = text.split()
    return bool(toks) and sum(bool(_NUM_TOKEN.match(t)) for t in toks) / len(toks) >= TABLE_NUMERIC


def _speaker_names(lines: list[_Line]) -> set[str]:
    """Standalone-line speaker names: name-shaped lines that recur (>= 2) or are the moderator."""
    c: Counter[str] = Counter()
    for ln in lines:
        m = _SPEAKER_LINE.match(ln.text)
        if m and _name_ok(m.group("name").strip()):
            c[m.group("name").strip()] += 1
    return {n for n, k in c.items() if k >= 2 or n.lower() in _MODERATOR}


def _speaker_of(text: str, standalone: set[str]) -> tuple[str, str] | None:
    """(speaker, remaining text) if this line starts a speaker turn."""
    m = _SPEAKER_COLON.match(text)
    if m:
        name = m.group("name").strip()
        if _name_ok(name):
            return re.sub(r"\s+\.", ".", name), m.group("rest")
    t = text.strip()
    if t in standalone:
        return t, ""
    return None


def _split_long(text: str) -> list[str]:
    words = text.split()
    if len(words) <= MAX_WORDS:
        return [text]
    sents = re.split(r"(?<=[.!?;])\s+", text)
    out, cur = [], []
    for s in sents:
        sw = s.split()
        if cur and len(cur) + len(sw) > TARGET_WORDS:
            out.append(" ".join(cur))
            cur = []
        while len(sw) > MAX_WORDS:                      # a single huge "sentence" (tables)
            out.append(" ".join(sw[:TARGET_WORDS]))
            sw = sw[TARGET_WORDS:]
        cur += sw
    if cur:
        out.append(" ".join(cur))
    return out


def chunk_document(doc: pymupdf.Document, transcript: bool) -> tuple[list[Section], list[Chunk]]:
    lines = _read_lines(doc)
    drop = _boilerplate(lines, doc.page_count)
    body = _body_size(lines)
    standalone = _speaker_names(lines) if transcript else set()

    sections: list[Section] = []
    chunks: list[Chunk] = []

    def open_section(kind: str, heading: str | None, page: int) -> None:
        sections.append(Section(len(sections), kind, heading, page, page))

    open_section("speaker_turn" if transcript else "section", "Preamble" if transcript else None, 1)

    # Units: (page, section_ord, speaker, text). Built from PDF blocks; a heading or
    # a speaker label starts a new unit and a new section.
    units: list[tuple[int, int, str | None, str]] = []
    buf: list[str] = []
    cur_key: tuple[int, int] | None = None   # (page, block)
    speaker: str | None = None
    prev_heading = False

    def flush_buf() -> None:
        nonlocal buf
        if buf and cur_key:
            t = _join(buf)
            if t:
                units.append((cur_key[0], sections[-1].ord, speaker, t))
        buf = []

    for ln in lines:
        if (ln.top or ln.bottom) and _norm_repeat(ln.text) in drop:
            continue
        if (ln.top or ln.bottom) and _PAGE_NO.match(_norm_repeat(ln.text)):
            continue
        key = (ln.page, ln.block)
        if key != cur_key:
            flush_buf()
            cur_key = key
        sections[-1].page_end = max(sections[-1].page_end, ln.page)
        if transcript:
            sp = _speaker_of(ln.text, standalone)
            if sp:
                flush_buf()
                speaker = sp[0]
                open_section("speaker_turn", speaker, ln.page)
                if sp[1].strip():
                    buf.append(sp[1])
                continue
        elif _is_heading(ln, body):
            if prev_heading and sections[-1].page_start == ln.page:     # multi-line heading: extend it
                sections[-1].heading = f"{sections[-1].heading} {ln.text.strip()}"
            else:
                flush_buf()
                cur_key = key
                open_section("section", ln.text.strip(), ln.page)
            prev_heading = True
            buf.append(ln.text)
            continue
        prev_heading = False
        buf.append(ln.text)
    flush_buf()

    # Pack units into page-bounded chunks.
    cur: list[str] = []
    cur_page, cur_sec, cur_speakers = None, None, []

    def emit() -> None:
        nonlocal cur, cur_speakers
        if not cur:
            return
        text = " ".join(cur)
        for piece in _split_long(text):
            chunks.append(Chunk(len(chunks), cur_sec, cur_page, "table" if _is_table_text(piece) else "text",
                                piece, list(dict.fromkeys(cur_speakers)), bool(_INJECTION.search(piece))))
        cur, cur_speakers = [], []

    for page, sec, sp, text in units:
        n_cur = sum(len(t.split()) for t in cur)
        new_page = page != cur_page
        new_turn = transcript and sp is not None and cur_speakers and sp != cur_speakers[-1]
        new_sec = (not transcript) and sec != cur_sec
        if cur and (new_page or ((new_turn or new_sec) and n_cur >= MIN_WORDS)
                    or n_cur + len(text.split()) > MAX_WORDS or n_cur >= TARGET_WORDS):
            if new_page and n_cur < MIN_WORDS and chunks and chunks[-1].page == cur_page:
                _merge_into_last(chunks, cur, cur_speakers)
                cur, cur_speakers = [], []
            else:
                emit()
        if not cur:
            cur_page, cur_sec = page, sec
        cur.append(text)
        if sp:
            cur_speakers.append(sp)
    if cur:
        n_cur = sum(len(t.split()) for t in cur)
        if n_cur < MIN_WORDS and chunks and chunks[-1].page == cur_page:
            _merge_into_last(chunks, cur, cur_speakers)
        else:
            emit()
    # Sections that ended up with no chunks are kept (they still bound page ranges).
    return sections, chunks


def _merge_into_last(chunks: list[Chunk], parts: list[str], speakers: list[str]) -> None:
    last = chunks[-1]
    last.text = f"{last.text} {' '.join(parts)}"
    last.speakers = list(dict.fromkeys(last.speakers + speakers))
    last.chunk_type = "table" if _is_table_text(last.text) else "text"
    last.injection_suspect = bool(_INJECTION.search(last.text))


_MONTHS = (r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?"
           r"|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?")
_DATE_PATTERNS = (
    re.compile(rf"\b({_MONTHS})\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(20\d{{2}})\b", re.I),     # July 13, 2026
    re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTHS}),?\s+(20\d{{2}})\b", re.I),     # 13th July, 2026
)


def call_date(doc: pymupdf.Document, quarter_end: date) -> date | None:
    """The earnings-call date printed on a transcript's first pages: the first date
    within 100 days after the quarter it discusses."""
    from datetime import datetime, timedelta

    head = " ".join(doc[i].get_text(flags=pymupdf.TEXTFLAGS_TEXT | pymupdf.TEXT_INHIBIT_SPACES)
                    for i in range(min(3, doc.page_count)))
    found = []
    for pat in _DATE_PATTERNS:
        for m in pat.finditer(head):
            g = m.groups()
            mon, day, yr = (g[0], g[1], g[2]) if not g[0].isdigit() else (g[1], g[0], g[2])
            try:
                d = datetime.strptime(f"{mon[:3].title()} {int(day)} {yr}", "%b %d %Y").date()
            except ValueError:
                continue
            if quarter_end < d <= quarter_end + timedelta(days=100):
                found.append((m.start(), d))
    return min(found)[1] if found else None


def parse_document(path: Path) -> ParsedDoc:
    from finsight.ingest.pdf_financials import publication_date

    symbol, doc_type, fy, q = parse_doc_name(path)
    data = path.read_bytes()
    doc = pymupdf.open(stream=data, filetype="pdf")
    period_end = period_bounds(fy, q)[1]
    cd = call_date(doc, period_end) if doc_type == "concall_transcript" else None
    known_at, basis = (cd, "call_date") if cd else publication_date(doc, period_end)
    sections, chunks = chunk_document(doc, transcript=doc_type == "concall_transcript")
    return ParsedDoc(symbol, doc_type, fy, q, path, hashlib.sha256(data).hexdigest(), doc.page_count,
                     known_at, basis, sections, chunks)


def document_paths(pdf_root: Path, symbols: set[str]) -> list[Path]:
    """Standard-named documents for the given (doc-coverage) symbols. Ignores _extra/ and results/."""
    out = []
    for sym in sorted(symbols):
        for p in sorted((pdf_root / sym).glob("FY*.pdf")):
            if NAME_RE.match(p.name):
                out.append(p)
    return out
