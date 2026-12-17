from datetime import UTC, datetime

from opsbrain.ingest.chunker import chunk_sections
from opsbrain.models import ParsedDocument, ParsedSection, SourceFileRef, SourceType
from opsbrain.util.hashing import sha256_text
from opsbrain.util.tokens import count_tokens

REF = SourceFileRef(
    source=SourceType.GDOC,
    source_id="d1",
    title="Freight Claims",
    url="https://docs.example/d1",
    modified_at=datetime(2026, 1, 1, tzinfo=UTC),
)


def doc(*sections):
    return ParsedDocument(ref=REF, sections=list(sections), content_hash="h")


def test_empty_doc_and_blank_sections():
    assert chunk_sections(doc()) == []
    assert chunk_sections(doc(ParsedSection(heading_path=["A"], text="  \n \n"))) == []


def test_context_line_and_metadata():
    s = ParsedSection(
        heading_path=["Freight Claims", "Filing"],
        text="Step one.\nStep two.",
        anchor_url="https://docs.example/d1#heading=h.1",
    )
    [c] = chunk_sections(doc(s))
    assert c.text == "Freight Claims > Freight Claims > Filing\nStep one.\nStep two."
    assert c.section_header == "Filing"
    assert c.deep_url.endswith("#heading=h.1")
    assert c.ordinal == 0 and c.token_count == count_tokens(c.text)


def test_header_fallbacks():
    [a] = chunk_sections(
        doc(ParsedSection(heading_path=[], text="x", locator="Page 3"))
    )
    assert a.section_header == "Page 3" and a.deep_url == REF.url
    [b] = chunk_sections(doc(ParsedSection(heading_path=[], text="x")))
    assert b.section_header == "Freight Claims"
    assert b.text.startswith("Freight Claims\n")


def test_sheet_prefix_repeated_never_mid_row_and_limit():
    prefix = "Sheet: PTO | Tab: US | Columns: name, days"
    rows = "\n".join(
        f"name: Person{i}; days: {i} {'x ' * 5}".strip() for i in range(40)
    )
    s = ParsedSection(heading_path=[], text=rows, prefix=prefix, locator="Tab: US")
    cs = chunk_sections(doc(s), max_tokens=120, overlap_tokens=50)
    assert len(cs) > 2
    seen = []
    for c in cs:
        lines = c.text.split("\n")
        assert lines[1] == prefix
        assert c.token_count <= 120
        seen += lines[2:]
    assert seen == rows.split("\n")  # every row once, whole, in order


def test_oversized_row_is_own_chunk():
    prefix = "Sheet: S | Tab: T | Columns: a"
    big = "a: " + "word " * 300
    s = ParsedSection(heading_path=[], text=f"a: one\n{big}\na: two", prefix=prefix)
    cs = chunk_sections(doc(s), max_tokens=100)
    assert len(cs) == 3
    assert cs[1].token_count > 100 and big.strip() in cs[1].text
    assert cs[0].token_count <= 100 and cs[2].token_count <= 100


def test_prose_limit_overlap_and_long_line():
    lines = [f"Paragraph {i} " + "lorem ipsum " * 8 for i in range(30)]
    s = ParsedSection(heading_path=["H"], text="\n".join(lines))
    cs = chunk_sections(doc(s), max_tokens=150, overlap_tokens=40)
    assert len(cs) > 2
    assert all(c.token_count <= 150 for c in cs)
    for prev, nxt in zip(cs, cs[1:], strict=False):
        assert prev.text.split("\n")[-1] in nxt.text  # last line carried over
    long = ParsedSection(heading_path=["L"], text="word " * 1000)
    lc = chunk_sections(doc(long), max_tokens=100, overlap_tokens=0)
    assert len(lc) > 5 and all(c.token_count <= 100 for c in lc)


def test_no_overlap_when_zero():
    s = ParsedSection(
        heading_path=["H"], text="\n".join(f"line {i} " + "ab " * 20 for i in range(20))
    )
    cs = chunk_sections(doc(s), max_tokens=100, overlap_tokens=0)
    body = [ln for c in cs for ln in c.text.split("\n")[1:]]
    assert len(body) == len(set(body))


def test_deterministic_ordinals_across_sections():
    secs = [
        ParsedSection(
            heading_path=[f"S{i}"],
            text="\n".join(f"l{j} " + "z " * 30 for j in range(10)),
        )
        for i in range(3)
    ]
    a = chunk_sections(doc(*secs), max_tokens=80)
    b = chunk_sections(doc(*secs), max_tokens=80)
    assert a == b
    assert [c.ordinal for c in a] == list(range(len(a)))


def test_hash_and_tokens():
    assert (
        sha256_text("")
        == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    )
    assert count_tokens("") == 0 and count_tokens("hello world") == 2
