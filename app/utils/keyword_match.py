"""Correspondance des mots-clés et motifs d'exclusion d'une règle avec une ligne de log.

Recherche insensible à la casse, par sous-chaîne. Exception : un motif numérique ou très court
(3 caractères au plus) doit correspondre à un mot entier, sinon « 502 » se déclencherait sur
un port « :50231 » ou une interface « vethb68c502 », et « oom » sur « zoom ».

Un compteur à zéro (« errors: 0 », « failed=0 », « 0 errors ») annonce que tout va bien : un mot-clé n'y réagit pas.
"""
import re
from functools import lru_cache
from typing import Iterable, List, Optional, Tuple

SHORT_PATTERN_MAX = 3


def _needs_boundary(pattern: str) -> bool:
    return pattern.isdigit() or len(pattern) <= SHORT_PATTERN_MAX


@lru_cache(maxsize=4096)
def _boundary_regex(pattern: str) -> re.Pattern:
    return re.compile(r"(?<![0-9a-z])" + re.escape(pattern) + r"(?![0-9a-z])")


def contains(pattern: str, low_text: str) -> bool:
    """Le motif apparaît-il dans un texte déjà mis en minuscules ?"""
    p = (pattern or "").strip().lower()
    if not p:
        return False
    if _needs_boundary(p):
        return _boundary_regex(p).search(low_text) is not None
    return p in low_text


# Pluriel ou « failed » seulement : « error: 0 bytes written » est une vraie erreur. Après le zéro, rien, une ponctuation ou
# un autre compteur : « failures: 0x80 », « failed: 0 bytes » ne sont pas des compteurs à zéro
_ZERO_COUNT = re.compile(
    r"(?<![a-z0-9])(?:errors|failures|warnings|faults|failed)\s*[:=]\s*0(?=\s*(?:$|[,;|)\]}\"'])|\.(?:\s|$)|\s+[\w-]+[:=]\s*\d)"
    r"|(?<![\w.,:/-])0\s+(?:errors|failures|warnings|faults|failed)(?![a-z0-9])")


def _without_zero_counts(low_text: str) -> str:
    return _ZERO_COUNT.sub(" ", low_text)


def _keyword_hits(keywords: Iterable[str], low: str) -> List[str]:
    """Mots-clés présents, hors compteurs à zéro. Un mot-clé qui vise lui-même un tel compteur est cherché tel quel."""
    text = _without_zero_counts(low)
    if text == low:
        return [k for k in keywords if contains(k, low)]
    return [k for k in keywords if contains(k, low if _ZERO_COUNT.search((k or "").strip().lower()) else text)]


def matching(patterns: Iterable[str], text: str) -> List[str]:
    """Mots-clés (tels que saisis) présents dans le texte."""
    return _keyword_hits(patterns, text.lower())


def classify(line: str, keywords: List[str], excluded: List[str]) -> Tuple[Optional[str], List[str]]:
    """('excluded', motifs) si une exclusion s'applique, ('matched', mots-clés) si la ligne déclenche
    la règle, (None, []) sinon. Les exclusions sont prioritaires, comme dans l'orchestrateur."""
    low = line.lower()
    hit = [p for p in excluded if contains(p, low)]
    if hit:
        return "excluded", hit
    hit = _keyword_hits(keywords, low)
    return ("matched", hit) if hit else (None, [])


def neutralized(keywords: List[str], excluded: List[str]) -> dict:
    """Mots-clés qui ne peuvent jamais se déclencher : toute ligne qui les contient contient aussi
    une exclusion. Retourne {mot-clé: exclusion}."""
    out = {}
    for kw in keywords:
        low = kw.strip().lower()
        for exc in excluded:
            if low and contains(exc, low):
                out[kw] = exc
                break
    return out
