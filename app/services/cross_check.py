"""
Croisement ponctuel des sources, lancé par le chat sans confirmation : il ne fait que lire.

Le chat choisit les règles et la période ; les lignes horodatées et les alertes de ces règles sont rassemblées en une
seule chronologie, puis envoyées au modèle du chat dans un appel séparé, avec un contexte neuf. Seule la conclusion
revient dans la conversation, qui ne se remplit donc pas de centaines de lignes. Rien n'est enregistré : ni
méta-analyse, ni planning, ni notification.
"""
import asyncio
import contextlib
from datetime import datetime, timedelta
from typing import Optional

from app import logger
from app.database import SessionLocal
from app.models import Analysis, ChatConversation, Rule
from app.services import log_source
from app.services.alert_analysis import short_summary
from app.services.ollama_service import is_context_overflow
from app.services.llm_tools import CROSS_TOOL as TOOL_NAME, ToolError, _clip, _line, parse_line_ts, truncate_output
from app.utils.log_utils import line_signature

MAX_RULES = 8           # règles choisies par le modèle ; sans choix, toutes les règles actives
NEAR = timedelta(minutes=2)   # autour de l'instant, contains ne filtre pas
MAX_HOURS = 12           # demi-fenêtre : ±12 h autour de l'instant, 24 h au plus entre start et end
READ_BYTES = 20 * 1024 * 1024
CHARS_PER_TOKEN = 1.6    # mesuré : 1,7 sur des journaux de conteneurs (heures, adresses, identifiants), 2,3 à 2,5 ailleurs
DATA_RATIO = 0.7         # part du contexte du modèle réservée aux lignes et aux alertes (le reste : consigne et réponse)
ALERTS_SHARE = 0.25      # part des données que les alertes peuvent prendre, au plus
MAX_TRIES = 3            # refus « trop long » du modèle : on recommence avec deux fois moins de lignes
MAX_LINES_CHARS = 80_000

SYSTEM = {
    "fr": ("Tu croises des journaux de plusieurs sources, présentés en une seule chronologie (heures UTC, source entre "
           "crochets, « ×N » = ligne répétée N fois). Réponds à la question en t'appuyant uniquement sur ces lignes : "
           "liens dans le temps, même adresse, même hôte, même service, cause probable. Cite les heures et les extraits "
           "utiles. Si rien ne relie les sources, dis-le clairement, sans inventer. 15 lignes au plus, en français."),
    "en": ("You cross-check logs from several sources, shown as one timeline (UTC times, source in brackets, \"×N\" = "
           "line repeated N times). Answer the question using only these lines: links in time, same address, same "
           "host, same service, likely cause. Quote the useful times and excerpts. If nothing links the sources, say "
           "so plainly, without inventing. 15 lines at most, in English."),
}


def _parse_time(value, name) -> datetime:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "").strip())
    except (TypeError, ValueError):
        raise ToolError(f"{name} : format attendu 'AAAA-MM-JJ HH:MM' (UTC).")


def _event_time(a: Analysis) -> datetime:
    """Heure de l'événement d'une alerte : celle de sa ligne si elle est lisible, sinon celle de l'analyse."""
    return parse_line_ts(a.triggered_line or "") or a.analyzed_at


def _period(db, conversation_id, analysis_id, time, hours, start, end):
    if start and end:
        lo, hi = _parse_time(start, "start"), _parse_time(end, "end")
        if hi <= lo:
            raise ToolError("end doit être après start.")
        if hi - lo > timedelta(hours=2 * MAX_HOURS):
            lo = hi - timedelta(hours=2 * MAX_HOURS)
        return lo, hi, None
    h = _clip(hours, 1, MAX_HOURS, 1)
    if time:
        center = _parse_time(time, "time")
    else:
        a = None
        if analysis_id not in (None, ""):
            a = db.query(Analysis).filter(Analysis.id == _clip(analysis_id, 0, 10**9, 0)).first()
            if not a:
                raise ToolError(f"Analyse #{analysis_id} introuvable.")
        elif conversation_id is not None:
            conv = db.query(ChatConversation).filter(ChatConversation.id == conversation_id).first()
            if conv and conv.analysis_id:
                a = db.query(Analysis).filter(Analysis.id == conv.analysis_id).first()
        if not a:
            raise ToolError("Fournis analysis_id, time ou start/end : cette conversation ne part pas d'une alerte.")
        center = _event_time(a)
    return center - timedelta(hours=h), center + timedelta(hours=h), center


def _rules(db, rule_ids):
    rules = db.query(Rule).order_by(Rule.id).all()
    if rule_ids:
        ids = rule_ids if isinstance(rule_ids, list) else [rule_ids]
        wanted = {_clip(r, 0, 10**9, 0) for r in ids}
        unknown = sorted(wanted - {r.id for r in rules})
        if unknown:
            raise ToolError(f"Règle(s) inconnue(s) : {', '.join(f'#{u}' for u in unknown)}.")
        rules = [r for r in rules if r.id in wanted]
        if len(rules) > MAX_RULES:
            raise ToolError(f"Trop de règles ({len(rules)}) : choisis-en {MAX_RULES} au plus dans rule_ids.")
        return rules
    return [r for r in rules if r.enabled]


def collect(db, conversation_id: Optional[int], args: dict, budget_chars: int) -> dict:
    """Chronologie des règles choisies sur la période. Les lignes répétées sont regroupées ; au-delà du budget (lignes
    et alertes comprises), on garde les plus proches de l'instant central (ou de la fin de la période)."""
    lo, hi, center = _period(db, conversation_id, args.get("analysis_id"), args.get("time"), args.get("hours"),
                             args.get("start"), args.get("end"))
    rules = _rules(db, args.get("rule_ids"))
    raw = args.get("contains") or []
    raw = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
    words = [str(w).strip().lower() for w in raw if str(w).strip()][:10]

    entries, per_rule, notes = {}, {}, []
    for r in rules:
        lines = log_source.read_tail_lines(log_source.resolve_path(r.log_file_path), READ_BYTES)
        dated = 0
        kept = 0
        for l in lines:
            ts = parse_line_ts(l)
            if not ts:
                continue
            dated += 1
            if not (lo <= ts <= hi):
                continue
            low = l.lower()
            # Vu à l'essai : filtré sur l'adresse du serveur, ses propres lignes disparaissaient (une machine écrit
            # rarement sa propre adresse). Tout près de l'instant, on garde donc tout
            near = center is not None and abs(ts - center) <= NEAR
            if words and not near and not any(w in low for w in words):
                continue
            kept += 1
            key = (r.id, line_signature(l))
            e = entries.get(key)
            if e:
                e["count"] += 1
                e["last"] = ts
            else:
                entries[key] = {"ts": ts, "last": ts, "rule": r, "line": _line(l), "count": 1}
        per_rule[r.id] = kept
        if lines and not dated:
            notes.append(f"#{r.id} {r.name} : lignes sans horodatage lisible, impossibles à placer dans le temps")
        elif not lines:
            notes.append(f"#{r.id} {r.name} : aucune ligne lisible")

    alerts = (db.query(Analysis).filter(Analysis.rule_id.in_([r.id for r in rules]),
                                        Analysis.analyzed_at >= lo, Analysis.analyzed_at <= hi)
              .order_by(Analysis.analyzed_at).limit(30).all())

    def fmt(e):
        rep = f" (×{e['count']}, jusqu'à {e['last'].strftime('%H:%M:%S')})" if e["count"] > 1 else ""
        return f"{e['ts'].strftime('%m-%d %H:%M:%S')} [#{e['rule'].id} {e['rule'].name}] {e['line']}{rep}"

    items = list(entries.values())
    ref = center or hi
    names = {r.id: r.name for r in rules}
    kept_alerts, used = [], 0
    for a in sorted(alerts, key=lambda a: abs((_event_time(a) - ref).total_seconds())):
        text = (f"{_event_time(a).strftime('%m-%d %H:%M:%S')} [#{a.rule_id} {names.get(a.rule_id, '?')}] alerte "
                f"#{a.id} {a.severity} : {short_summary(a, 200)}")
        if used + len(text) + 1 > budget_chars * ALERTS_SHARE:
            break
        kept_alerts.append((_event_time(a), text))
        used += len(text) + 1
    kept_alerts.sort(key=lambda x: x[0])
    chosen = []
    for e in sorted(items, key=lambda e: abs((e["ts"] - ref).total_seconds())):
        text = fmt(e)
        if used + len(text) + 1 > budget_chars:
            break
        chosen.append((e["ts"], text))
        used += len(text) + 1
    chosen.sort(key=lambda x: x[0])
    return {
        "lo": lo, "hi": hi, "center": center, "rules": rules, "words": words, "notes": notes,
        "lines_read": sum(per_rule.values()), "distinct": len(items), "omitted": len(items) - len(chosen),
        "timeline": [t for _, t in chosen],
        "alerts": [t for _, t in kept_alerts], "alerts_omitted": len(alerts) - len(kept_alerts),
    }


def _header(data: dict) -> str:
    srcs = ", ".join(f"#{r.id} {r.name}" for r in data["rules"])
    head = (f"Croisement de {srcs} entre {data['lo'].strftime('%Y-%m-%d %H:%M')} et "
            f"{data['hi'].strftime('%Y-%m-%d %H:%M')} UTC"
            + (f", lignes contenant {' ou '.join(repr(w) for w in data['words'])}" if data["words"] else "")
            + f" : {data['lines_read']} ligne(s), {data['distinct']} distincte(s)"
            + (f", dont {data['omitted']} les plus éloignées de l'instant laissées de côté faute de place" if data["omitted"] else "")
            + f", {len(data['alerts'])} alerte(s)"
            + (f" ({data['alerts_omitted']} autre(s) laissée(s) de côté faute de place)" if data["alerts_omitted"] else "") + ".")
    if data["notes"]:
        head += "\n" + "\n".join(f"- {n}" for n in data["notes"])
    return head


async def run(ollama, semaphore, config: dict, args: dict, conversation_id: Optional[int], lang: str = "fr") -> str:
    """Exécute le croisement ; renvoie un texte pour le chat. Les erreurs sont renvoyées en texte, comme les outils."""
    args = {k: v for k, v in (args or {}).items() if not str(k).startswith("_")}
    ctx = int(config.get("ollama_ctx", 4096) or 4096)
    budget = min(MAX_LINES_CHARS, int(ctx * CHARS_PER_TOKEN * DATA_RATIO))

    def _collect(budget):
        db = SessionLocal()
        try:
            return collect(db, conversation_id, args, budget)
        finally:
            db.close()

    question = str(args.get("question") or "").strip()[:500] or (
        "Ce qui relie ces sources." if lang != "en" else "What links these sources.")
    options = {"temperature": config.get("ollama_temp", 0.1), "num_ctx": ctx}
    for attempt in range(1, MAX_TRIES + 1):
        try:
            data = await asyncio.to_thread(_collect, budget)
        except ToolError as e:
            return f"Erreur : {e}"
        except Exception as e:
            logger.error("CrossCheck", f"Collecte impossible : {e}")
            return "Erreur interne de l'outil cross_sources."

        head = _header(data)
        if not data["timeline"] and not data["alerts"] and not data["omitted"]:
            return head + "\nRien à croiser : aucune ligne horodatée ni alerte sur cette période dans ces sources."

        lines, alerts = "\n".join(data["timeline"]), "\n".join(data["alerts"])
        body = (f"Question : {question}\n\n" + (f"Instant central : {data['center'].strftime('%Y-%m-%d %H:%M:%S')} UTC\n\n" if data["center"] else "")
                + "Alertes LogWatchix :\n" + (alerts or "aucune")
                + "\n\nChronologie :\n" + (lines or "aucune ligne"))
        messages = [{"role": "system", "content": SYSTEM.get(lang, SYSTEM["fr"])}, {"role": "user", "content": body}]
        logger.info("CrossCheck", f"Croisement de {len(data['rules'])} règle(s), {len(data['timeline'])} ligne(s) envoyées")
        lock = semaphore if semaphore is not None else contextlib.nullcontext()
        async with lock:
            res = await ollama.chat(messages, url=config.get("ollama_url"), model=config.get("ollama_model"),
                                    options=options, think=False, fallback=False, shrink=False)
        if not is_context_overflow(res.get("error")) or attempt == MAX_TRIES:
            break
        # La moitié de ce qui vient d'être envoyé, pas du budget : il pouvait ne pas être rempli
        budget = (len(lines) + len(alerts)) // 2
        logger.warning("CrossCheck", "Trop long pour le contexte du modèle : nouvel essai avec deux fois moins de lignes")
    if res.get("error"):
        return head + f"\nErreur : l'analyse du croisement a échoué ({res['error']})."
    answer = (res.get("content") or "").strip() or "(aucune conclusion rendue)"
    return truncate_output(head + "\n\nConclusion du croisement :\n" + answer)
