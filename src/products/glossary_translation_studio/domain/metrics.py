"""Quality figures from the stored segments of a project. A figure without data is None, never zero."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping
from typing import Any

from .matching import MAX_TOKENS, similarity, tokenize
from .projects import Status
from .quality import Term, check, term_ok, terms_in

MAX_LISTED, MAX_TARGETS = 100, 10


def _percent(part: float, whole: float) -> float | None:
    return round(100 * part / whole, 1) if whole else None


def measure(request: Mapping[str, Any]) -> dict[str, Any]:
    """Runs in a child process. `segments` and `terms` hold the fields of their classes."""
    terms = [Term(t["source"], t["target"], tuple(t["forbidden"]), t["note"]) for t in request["terms"]]
    segments, lang = request["segments"], request["lang"]
    status: Counter[str] = Counter()
    by_origin: Counter[str] = Counter()
    issues: Counter[str] = Counter()
    expected: Counter[str] = Counter()
    correct: Counter[str] = Counter()
    translations: dict[str, set[str]] = defaultdict(set)
    kept: dict[str, list[int]] = defaultdict(list)
    translated = 0
    for s in segments:
        status[s["status"]] += 1
        source, target = s["source"], s["target"]
        if not target.strip():
            continue
        translated += 1
        by_origin[s["origin"] or "human"] += sum(t[0].isalnum() for t in tokenize(source))
        translations[source].add(target)
        issues.update(i.rule for i in check(source, target, terms, lang))
        for term in terms_in(source, terms):
            expected[term.source] += 1
            correct[term.source] += term_ok(term, target, lang)
        if s["status"] == Status.APPROVED and s["suggestion"] and len(tokenize(target)) <= MAX_TOKENS:
            kept[s["origin"]].append(similarity(s["suggestion"], target))
    words = by_origin.total()
    weak = [{"term": t, "correct": correct[t], "expected": n} for t, n in expected.most_common() if correct[t] < n]
    different = [{"source": s, "targets": sorted(t)[:MAX_TARGETS]} for s, t in translations.items() if len(t) > 1]
    return {
        "segments": len(segments),
        "translated": translated,
        "status": {name.value: status[name] for name in Status},
        "approved_percent": _percent(status[Status.APPROVED], len(segments)),
        "term_accuracy_percent": _percent(correct.total(), expected.total()),
        "weak_terms": weak[:MAX_LISTED],
        "words_by_origin": dict(by_origin),
        "memory_reuse_percent": _percent(sum(n for o, n in by_origin.items() if o.startswith("memory")), words),
        "issues": dict(issues.most_common()),
        "suggestion_kept_percent": {o: round(sum(v) / len(v), 1) for o, v in kept.items()},
        "inconsistent": different[:MAX_LISTED],
        "inconsistent_total": len(different),
    }
