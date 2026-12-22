"""
Arrêt ou redémarrage demandé peu avant les lignes d'une alerte, lu dans la source, sans IA.

Vu en prod le 2026-12-22 : un serveur Unraid éteint volontairement donnait « md: unRAID driver removed » en critical. La
demande d'arrêt (« shutting down for system halt ») datait de deux minutes, bien avant les quelques lignes de contexte
envoyées à l'IA, qui voyait donc des services tomber sans raison.
"""
import re
from datetime import timedelta
from typing import List, Optional

from app.services import log_source
from app.services.alert_analysis import _LEVELS, _SYSLOG_HEAD
from app.services.llm_tools import parse_line_ts
from app.services.prompts import label

WINDOW = timedelta(minutes=10)

# (programme, message) : le programme est lu dans l'en-tête syslog. Une phrase d'arrêt recopiée dans le journal d'un autre
# programme (nom d'utilisateur, adresse web) ne compte donc pas
_POWER = (
    ("shutdown", re.compile(r"shutting down for system (?:halt|reboot|power)", re.I)),
    ("systemd-logind", re.compile(r"system is (?:powering down|rebooting|halting)|the system will (?:power off|reboot|halt) now", re.I)),
    ("systemd-shutdown", re.compile(r"syncing filesystems|sending sigterm", re.I)),
)
_STORAGE = (("emhttpd", re.compile(r"^stopping services", re.I)),)
# La séquence est finie : la machine a redémarré, ou le stockage est revenu
_OVER = (
    ("kernel", re.compile(r"linux version \d", re.I)),
    ("emhttpd", re.compile(r"^starting services", re.I)),
)


def _head(line: str) -> Optional[tuple]:
    """(machine, programme, message) d'une ligne syslog, ou None."""
    m = _SYSLOG_HEAD.match(line.strip())
    if not m or m.group(1).lower() in _LEVELS:
        return None
    return m.group(1), m.group(2).rsplit("/", 1)[-1].lower(), line.strip()[m.end():].strip()


def _is(patterns, prog: str, msg: str) -> bool:
    return any(prog == p and rx.search(msg) for p, rx in patterns)


def find(source_lines: List[str], alert_lines: List[str]) -> Optional[dict]:
    """{"kind": "power" | "storage", "host", "seconds"} si un arrêt a été demandé sur la même machine dans les minutes qui
    précèdent la première ligne de l'alerte et n'est pas terminé, sinon None."""
    heads = [(_head(l), parse_line_ts(l)) for l in alert_lines]
    if not heads or any(h is None or ts is None for h, ts in heads):
        return None
    hosts = {h[0] for h, _ in heads}
    if len(hosts) != 1:
        return None
    host = hosts.pop()
    first, last = min(ts for _, ts in heads), max(ts for _, ts in heads)
    found = None
    for line in source_lines:
        ts = parse_line_ts(line)
        if ts is None or not (first - WINDOW <= ts <= last):
            continue
        h = _head(line)
        if not h or h[0] != host:
            continue
        if _is(_OVER, h[1], h[2]):
            found = None
        elif ts <= first:
            kind = "power" if _is(_POWER, h[1], h[2]) else "storage" if _is(_STORAGE, h[1], h[2]) else None
            # L'arrêt de la machine passe par celui du stockage : le premier l'emporte
            if kind and (found is None or (kind == "power" and found["kind"] == "storage")):
                found = {"kind": kind, "host": host, "seconds": int((first - ts).total_seconds())}
    return found


def note(log_file_path: str, alert_lines: List[str], lang: str = "fr") -> str:
    """Phrase pour l'IA, vide si aucun arrêt n'était en cours."""
    if not any(_head(l) for l in alert_lines):
        return ""
    found = find(log_source.read_tail_lines(log_source.resolve_path(log_file_path)), alert_lines)
    if not found:
        return ""
    s = found["seconds"]
    ago = f"{round(s / 60)} min" if s >= 90 else f"{s} s"
    return label(lang, f"shutdown_{found['kind']}", host=found["host"], ago=ago) + " " + label(lang, "shutdown_scope")


def _had_note(prompt: str) -> bool:
    starts = [label(l, f"shutdown_{k}", host="|", ago="|").split("|", 1)[0] for l in ("fr", "en") for k in ("power", "storage")]
    return any(s in (prompt or "") for s in starts)


def same_situation(prior, log_file_path: str, alert_lines: List[str]) -> bool:
    """Le verdict de `prior` peut servir à ces lignes : toutes deux pendant un arrêt demandé, ou toutes deux hors arrêt.
    Sans cela, un « info » donné pendant un arrêt voulu excuserait la même ligne survenue sans raison."""
    return _had_note(prior.prompt_json) == bool(note(log_file_path, alert_lines))
