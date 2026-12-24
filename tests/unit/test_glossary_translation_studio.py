import json
import random
import time
from pathlib import Path
from typing import Any

import pytest

from foundation.domain.errors import InvalidInput
from products.glossary_translation_studio.domain.drafting import Drafts, build_prompt, verify
from products.glossary_translation_studio.domain.matching import FuzzyIndex, adapt_numbers, similarity, tokenize
from products.glossary_translation_studio.domain.metrics import measure
from products.glossary_translation_studio.domain.quality import Term, check, parse_glossary, term_ok, terms_in
from products.glossary_translation_studio.domain.segmenter import MAX_SEGMENT, join, split
from products.glossary_translation_studio.domain.tmx import read_tmx, write_tmx

TERMS = parse_glossary(
    "source,target,forbidden\ninvoice,factura,recibo;cuenta\ncredit card,tarjeta de crédito,\ncard,tarjeta,\nPay,Pay,\n"
)
CASES = json.loads((Path(__file__).parents[1] / "translation_studio_cases.json").read_text(encoding="utf-8"))


def rules(source: str, target: str, terms: list[Term] = TERMS, lang: str = "es") -> list[str]:
    return [i.rule for i in check(source, target, terms, lang)]


def best(text: str, memory: list[str], minimum: int = 70, limit: int = 5) -> list[tuple[int, int]]:
    exact = memory.index(text) if text in memory else None
    index = FuzzyIndex((i, tokenize(m)) for i, m in enumerate(memory))
    return [tuple(found) for found in index.best(tokenize(text), minimum, limit, exact)]


def tmx(text: str, source: str = "en", target: str = "es") -> dict[str, Any]:
    return read_tmx({"text": text, "source_lang": source, "target_lang": target})


# Splitting


@pytest.mark.parametrize("text", [
    "One. Two!  Three?\n\n  Four \n", "Dr. Smith paid $3.50. He left.", "No end", "\n\nLead\n",
    'He said "Go." Then left.', "a\r\nb", "word " * 1000, "x" * 5000, "\t" * 3000 + "a", "a" + "\t" * 3000 + "b\n",
])
def test_segments_rebuild_the_document_exactly(text: str) -> None:
    pieces, tail = split(text)
    assert join(pieces, tail) == text
    assert all(p.text == p.text.strip() and 0 < len(p.text) <= MAX_SEGMENT for p in pieces)


@pytest.mark.parametrize("text,count", [
    ("Привет, мир. Как дела? Хорошо.", 3), ("А. С. Пушкин жил здесь. Да.", 2), ("你好。今天好吗？「很好！」他说。", 4),
    ("Hola. ¿Qué tal? Élodie vino.", 3), ("Das kostet 3 Euro. „Ja“, sagte er. Über uns.", 3),
    ("नमस्ते। आप कैसे हैं?", 2), ("مرحبا. كيف حالك؟ جيد.", 3), ("One etc. and so on. but not this", 1), ("真的吗？！是。", 2),
])
def test_sentences_in_other_languages(text: str, count: int) -> None:
    pieces, tail = split(text)
    assert len(pieces) == count, pieces
    assert join(pieces, tail) == text


def test_segment_boundaries() -> None:
    pieces, _ = split("Dr. Smith paid $3.50. He left.\nNew line")
    assert [p.text for p in pieces] == ["Dr. Smith paid $3.50.", "He left.", "New line"]
    assert split("  \n ") == ([], "  \n ")


# Matching


def test_similarity_scale() -> None:
    assert similarity("Save it.", "Save it.") == 100 and similarity("save it.", "Save it.") == 99
    assert 80 <= similarity("Your invoice is ready.", "Your invoice is now ready.") < 99
    assert similarity("Your invoice is ready.", "Bananas grow in warm places.") < 40 and similarity("", "x") == 0


def test_numbers_are_changed_only_when_safe() -> None:
    assert adapt_numbers("Wait 10 days", "Wait 5 days", "Espere 5 días") == "Espere 10 días"
    assert adapt_numbers("Pay 2 of 5", "Pay 5 of 2", "Pague 5 de 2") == "Pague 2 de 5"
    for case in (
        ("Wait 10 days", "Wait 5 days", "Espere cinco días"), ("Pay 1,500", "Pay 1,200", "Pague 1.200"),
        ("Wait 10 hours", "Wait 5 days", "Espere 5 días"), ("Pay 5 or 6", "Pay 5 or 5", "Pague 5 o 5"),
    ):
        assert adapt_numbers(*case) is None


def test_the_index_finds_what_comparing_every_pair_finds() -> None:
    pick = random.Random(7)
    words = "invoice invoices refund refunds payment paid card is are ready read 5 10 2,5 {name} <b> . ! don't".split()
    memory = list(dict.fromkeys(" ".join(pick.choices(words, k=pick.randint(1, 12))) for _ in range(400)))
    for _ in range(60):
        text = pick.choice(memory) if pick.random() < 0.2 else " ".join(pick.choices(words, k=pick.randint(1, 12)))
        scores = sorted(((-similarity(text, m), i) for i, m in enumerate(memory)))
        expected = [(i, -score) for score, i in scores if -score >= 60][:5]
        assert best(text, memory, 60) == expected


def test_a_large_memory_is_searched_while_a_person_types() -> None:
    pick = random.Random(1)
    letters = "abcdefghijklmnopqrstuvwxyz"
    words = ["".join(pick.choices(letters, k=pick.randint(3, 11))) for _ in range(8000)]
    entries = [(i, pick.choices(words, k=pick.randint(4, 22))) for i in range(20_000)]
    started = time.process_time()
    [first, *_] = FuzzyIndex(entries).best([*entries[77][1], "new"], 60, 5)
    assert first.id == 77 and time.process_time() - started < 1  # About 0.05 on an idle machine.


def test_very_long_texts_match_only_themselves() -> None:
    long = "word " * 500
    assert best(long, [long + "x", long]) == [(1, 100)]


@pytest.mark.parametrize("minimum,right,shown", [(60, 11, 14), (70, 9, 12), (75, 9, 12), (85, 4, 5)])
def test_matching_quality_on_labelled_cases(minimum: int, right: int, shown: int) -> None:
    answers = [(best(c["query"], CASES["memory"], minimum, 1), c["expect"]) for c in CASES["matches"]]
    assert sum(bool(found) for found, _ in answers) == shown
    assert sum(bool(found) and found[0][0] == expect for found, expect in answers) == right


# Rules


def test_glossary_rules() -> None:
    assert rules("Your invoices", "Sus facturas") == [] and rules("Discard it", "Descártelo") == []
    assert rules("Your invoice", "Su recibo") == ["forbidden-term"]
    assert rules("Your invoice", "Su documento") == ["missing-term"]


def test_a_longer_term_hides_shorter_ones() -> None:
    assert [t.source for t in terms_in("Add a credit card", TERMS)] == ["credit card"]
    assert rules("Bank account", "Cuenta bancaria", [Term("bank account", "cuenta bancaria", ("cuenta",))]) == []


def test_german_compounds() -> None:
    term = Term("invoice", "Rechnung", ("Konto",))
    assert term_ok(term, "Ihre Kundenrechnungen", "de") and not term_ok(term, "Kundenrechnungen", "es")
    assert rules("Invoice", "Kontorechnung", [term], "de") == ["forbidden-term"]
    assert term_ok(Term("on account", "auf Rechnung"), "aufaufs Rechnung", "de")


def test_technical_checks() -> None:
    assert rules("Hi {name}, 5 <b>new</b>", "Hola {nombre}, 6 <b>nuevos</b>") == ["placeholder", "numbers"]
    assert rules("Costs 1,500", "Cuesta 1.500") == [] and rules("x", "  ") == ["empty"]
    assert rules("Hello there", "Hello there") == ["untranslated"] and rules("Pay", "Pay") == []
    assert rules("Wait 14 days", "انتظر ١٤ يومًا", lang="ar") == []


def test_glossary_quality_on_labelled_cases() -> None:
    terms = parse_glossary(CASES["glossary"])
    flagged = [any(r.endswith("-term") for r in rules(c["source"], c["target"], terms)) for c in CASES["terms"]]
    wrong = [f for f, c in zip(flagged, CASES["terms"], strict=True) if f and c["ok"]]
    missed = [f for f, c in zip(flagged, CASES["terms"], strict=True) if not f and not c["ok"]]
    assert not wrong and len(missed) <= 1


@pytest.mark.parametrize("bad", [
    "a,b\n1,2", "source,target\n,\n", "", "source,target\n" + "x" * 201 + ",y\n", "source,target\n" + "a,b\n" * 1001,
    "source,target,note\na,b," + "x" * 200_000,
])
def test_bad_glossary(bad: str) -> None:
    with pytest.raises(InvalidInput):
        parse_glossary(bad)


# TMX


def test_tmx_round_trip() -> None:
    pairs = [("A & <b>", "É & <b>"), ("Two\x01\x0b", "Dos\ud7ff\ufffe")]
    text = write_tmx(pairs, "en-US", "es")
    assert tmx(text, "en", "es-MX")["pairs"] == [("A & <b>", "É & <b>"), ("Two", "Dos\ud7ff")]
    with pytest.raises(InvalidInput, match="no en to es"):
        tmx(write_tmx(pairs, "en", "fr"))


def test_tmx_prefers_the_exact_variant_of_a_language() -> None:
    texts = {"en": "A", "zh-CN": "简", "zh-TW": "繁"}
    variants = "".join(f'<tuv xml:lang="{code}"><seg>{text}</seg></tuv>' for code, text in texts.items())
    text = f'<!DOCTYPE tmx SYSTEM "tmx14.dtd"><tmx><body><tu>{variants}</tu></body></tmx>'
    assert tmx(text, "en", "zh-TW")["pairs"] == [("A", "繁")] and tmx(text, "en", "zh")["pairs"] == [("A", "简")]


def test_tmx_inline_codes_and_long_entries() -> None:
    unit = '<tu><tuv lang="en"><seg>{}</seg></tuv><tuv lang="es"><seg>b</seg></tuv></tu>'
    text = f"<tmx>{unit.format('Press <ph>x</ph> now')}{unit.format('x' * 2001)}</tmx>"
    assert tmx(text) == {"pairs": [("Press x now", "b")], "skipped": 1}


LAUGHS = '<!DOCTYPE t [<!ENTITY a "ha">' + "".join(
    f'<!ENTITY {b} "{f"&{a};" * 10}">' for a, b in zip("abcdefgh", "bcdefghi", strict=True)
) + "]><tmx><tu>&i;</tu></tmx>"


@pytest.mark.parametrize("bad", [
    LAUGHS, '<!DOCTYPE x [<!ENTITY a "b">]><tmx/>', '<!DOCTYPE x [<!ENTITY % a "b">]><tmx/>',
    '<!DOCTYPE x [<!ENTITY a SYSTEM "file:///etc/passwd">]><tmx>&a;</tmx>', '<!DOCTYPE x SYSTEM "x.dtd"><tmx>&a;</tmx>',
    "<tmx>&a;</tmx>", "<tmx", "", "<a>" * 100_000, "<tmx>&#0;</tmx>",
])
def test_hostile_xml_is_refused(bad: str) -> None:
    started = time.process_time()
    with pytest.raises(InvalidInput):
        tmx(bad)
    assert time.process_time() - started < 1


# Drafts and figures


def test_drafts_are_checked() -> None:
    sources = {1: "Billing help", 2: "Your invoice", 3: "Hello {name}", 4: "Later", 5: "Long"}
    answers = {1: " Ayuda ", 2: "Su recibo", 3: "Hola {nombre}", 5: "x" * 7000, 99: "?"}
    drafts = Drafts.model_validate({"translations": [{"id": i, "target": t} for i, t in answers.items()]})
    checked = {c.position: (c.target, " ".join(c.problems)) for c in verify(drafts, sources, TERMS, "es")}
    assert checked[1] == ("Ayuda", "") and "recibo" in checked[2][1] and "{nombre}" in checked[3][1]
    assert "no translation" in checked[4][1] and "too long" in checked[5][1] and 99 not in checked
    prompt = json.loads(build_prompt(sources, {2: [("a", "b")]}, TERMS, "en", "es"))
    assert prompt["segments"][1]["glossary"][0]["forbidden"] == ["recibo", "cuenta"]
    assert prompt["segments"][1]["similar"] == [{"source": "a", "target": "b"}]


def test_figures_without_data_are_none() -> None:
    def segment(source: str, target: str, **more: str) -> dict[str, str]:
        return {"source": source, "target": target, "status": "draft", "origin": "human", "suggestion": ""} | more

    terms = [vars(t) for t in TERMS]
    empty = measure({"segments": [], "terms": terms, "lang": "es"})
    assert empty["term_accuracy_percent"] is None and empty["memory_reuse_percent"] is None
    approved = {"status": "approved", "origin": "memory-exact", "suggestion": "Su factura"}
    segments = [
        segment("Your invoice", "Su factura", **approved), segment("Your invoice", "Su recibo"), segment("Later", "")
    ]
    figures = measure({"segments": segments, "terms": terms, "lang": "es"})
    assert figures["term_accuracy_percent"] == 50.0 and figures["memory_reuse_percent"] == 50.0
    assert figures["translated"] == 2 and figures["inconsistent"][0]["targets"] == ["Su factura", "Su recibo"]
    assert figures["suggestion_kept_percent"] == {"memory-exact": 100.0}


# Hostile text

HOSTILE = [
    "。", "。」", "? \"", "؟ «", " ", "\t", ". ", "No. ", '."',
    "{", "{{", "<a", "%(", "a", "rechn", "auf", "auf ", "1,", "a'", "{a", "\n \n",
]


@pytest.mark.parametrize("piece", HOSTILE)
def test_hostile_text_is_read_in_linear_time(piece: str) -> None:
    document = "A" + piece * (1_000_000 // len(piece)) + "b"
    started = time.process_time()
    pieces, tail = split(document)
    assert join(pieces, tail) == document
    text = document[: MAX_SEGMENT * 3]
    terms = [Term(f"aufa{i}", f"rechnungen auf{i}", ("auf a conto", f"rechn{i} x")) for i in range(100)]
    for _ in range(20):
        check(text, text + "b", [*terms, Term("a", "aufs Rechnung")], "de")
    FuzzyIndex([(i, tokenize(text[: 1000 + i])) for i in range(300)]).best(tokenize(text[:MAX_SEGMENT]), 60, 5)
    assert time.process_time() - started < 6
