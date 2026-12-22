import asyncio
import html
from contextlib import asynccontextmanager
import logging

class WebhookAccessLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Suppress access logs for the webhook receiver endpoint to avoid spamming docker logs
        if record.args and len(record.args) >= 3:
            path = record.args[2]
            if isinstance(path, str) and "/api/webhook/logs/" in path:
                return False
        msg = record.getMessage()
        if "/api/webhook/logs/" in msg:
            return False
        return True

# Apply the filter to the uvicorn.access logger
logging.getLogger("uvicorn.access").addFilter(WebhookAccessLogFilter())

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from urllib.parse import quote
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import os
import httpx
import re

# ── Update cache (persists across requests / page navigations) ──
_update_cache: dict = {"is_available": False, "is_latest": False, "error": True, "checked": False}
RELEASE_NOTES_MAX = 20000


def _parse_semver(version: str):
    """'1.3.0' / 'v1.3.0' -> (1, 3, 0) ; None si le format n'est pas MAJEUR.MINEUR.CORRECTIF."""
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", (version or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def check_for_updates(current_version):
    """Compare la version locale (SemVer) à la dernière release publiée sur GitHub et met à jour le cache."""
    global _update_cache
    try:
        local = _parse_semver(current_version)
        if not local:
            result = {"is_available": False, "is_latest": False, "error": True, "checked": True}
            _update_cache = result
            return result

        url = "https://api.github.com/repos/Aschefr/LogWatchix/releases/latest"
        headers = {"User-Agent": "LogWatchix-App"}
        # follow_redirects : après un renommage du dépôt, GitHub répond 301 vers la nouvelle adresse
        with httpx.Client(headers=headers, timeout=5.0, follow_redirects=True) as client:
            response = client.get(url)
            if response.status_code == 200:
                release = response.json()
                remote = _parse_semver(release.get("tag_name", ""))
                if remote:
                    result = {
                        "is_available": remote > local,
                        "is_latest": remote <= local,
                        "error": False,
                        "checked": True,
                        "latest_version": ".".join(str(x) for x in remote),
                        "release_url": release.get("html_url"),
                        "release_notes": (release.get("body") or "")[:RELEASE_NOTES_MAX],
                    }
                    _update_cache = result
                    return result
    except Exception as e:
        print(f"[Main] Update check failed: {e}")
    result = {"is_available": False, "is_latest": False, "error": True, "checked": True}
    _update_cache = result
    return result


def get_app_version():
    """Version de l'application (SemVer), lue dans version.txt (mis à jour par scripts/publish_release.ps1)."""
    try:
        with open("version.txt", "r", encoding="utf-8") as f:
            return f.read().strip() or "0.0.0"
    except OSError:
        return "0.0.0"

APP_VERSION = get_app_version()

from app.utils import memory
from app.database import init_db
from app.routers import rules, config, dashboard
from app.routers import files as files_router
from app.routers import monitor as monitor_router
from app.routers import chat as chat_router
from app.routers import i18n as i18n_router
from app.services.log_watcher import LogWatcher
from app.services.orchestrator import Orchestrator
from app.services.task_manager import task_manager
from app.services.meta_service import MetaAnalysisService

# ── Instances globales ──
orchestrator = Orchestrator()
meta_service = MetaAnalysisService(orchestrator=orchestrator)
from app.services.resolution_service import ResolutionService
resolution_service = ResolutionService(orchestrator=orchestrator)
orchestrator.resolution_service = resolution_service
from app.services.keyword_tuning import KeywordTuningService
keyword_tuning = KeywordTuningService(orchestrator=orchestrator)
orchestrator.keyword_tuning = keyword_tuning

log_watcher = LogWatcher(on_new_lines=orchestrator.handle_new_lines)
watcher_task = None


# ── Lifespan ──
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Gère le démarrage et l'arrêt propre du watcher."""
    global watcher_task

    # Startup
    init_db()
    from app.services import auth as auth_service
    auth_service.load()  # avant la première requête : la garde doit connaître l'état dès le départ
    from app.services.app_config import load_config_dict
    load_config_dict()  # charge le principal des analyses et ses secours dans le registre d'OllamaService
    os.makedirs("/logs", exist_ok=True)
    os.makedirs("./data", exist_ok=True)

    # Partager l'orchestrateur avec les routers (pour accès aux buffers et Ollama)
    monitor_router.set_orchestrator(orchestrator)
    monitor_router.set_resolution_service(resolution_service)
    chat_router.set_orchestrator(orchestrator)
    config.set_orchestrator(orchestrator)
    dashboard.set_orchestrator(orchestrator)
    rules.set_orchestrator(orchestrator)
    rules.set_resolution_service(resolution_service)
    rules.set_keyword_tuning(keyword_tuning)
    monitor_router.set_keyword_tuning(keyword_tuning)
    webhook_router.set_orchestrator(orchestrator)

    # Initialiser et démarrer le récepteur Syslog (UDP 514)
    from app.services.syslog_receiver import syslog_receiver, set_orchestrator as set_syslog_orchestrator
    set_syslog_orchestrator(orchestrator)
    asyncio.create_task(syslog_receiver.start())
    print("[Main] SyslogReceiver démarré en background")

    # Restaurer les états d'alerte pour la résolution
    resolution_service.restore_states_from_db()

    # Démarre le watcher en background
    watcher_task = asyncio.create_task(log_watcher.start())
    print("[Main] LogWatcher démarré en background")

    # Sources que LogWatchix lit lui-même : logs Docker, Home Assistant, MQTT
    from app.services.connected_sources import manager as source_manager
    source_manager.on_new_lines = orchestrator.handle_new_lines
    asyncio.create_task(source_manager.start())

    # Reprendre les sessions d'auto-apprentissage interrompues par un redémarrage
    from app.services.keyword_learning_service import resume_stuck_sessions, set_tuning_service
    set_tuning_service(keyword_tuning)
    asyncio.create_task(resume_stuck_sessions())
    # Ajustement automatique des mots-clés : statistiques, angles morts, arbitrage périodique
    asyncio.create_task(keyword_tuning.run_forever())

    # Nettoyage périodique des tâches d'arrière-plan (toutes les 30 min)
    async def _cleanup_tasks():
        while True:
            await asyncio.sleep(1800)
            removed = task_manager.cleanup_old_tasks(max_age_hours=2)
            if removed:
                print(f"[Main] Nettoyage tâches : {removed} entrée(s) supprimée(s)")

    def _slim_repeats():
        from app.database import SessionLocal, engine
        from app.services import analysis_events
        db = SessionLocal()
        try:
            done = analysis_events.slim_old_repeats(db)
        finally:
            db.close()
        # SQLite garde la place libérée pour lui : seul VACUUM rend le fichier plus petit
        if done >= 200:
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                conn.exec_driver_sql("VACUUM")
        return done

    async def _slim_repeats_loop():
        while True:
            await asyncio.sleep(3600)
            try:
                done = await asyncio.to_thread(_slim_repeats)
                if done:
                    print(f"[Main] Maintenance : {done} ancienne(s) répétition(s) d'alerte allégée(s)")
            except Exception as e:
                print(f"[Main] Allègement des répétitions en échec : {e}")
            await asyncio.sleep(86400 - 3600)

    async def _run_meta_analyses_loop():
        while True:
            await asyncio.sleep(600)  # Vérifie toutes les 10 minutes
            await meta_service.run_scheduled_analyses()

    async def _daily_update_check():
        import datetime
        # Check immédiat au démarrage
        print("[Main] Vérification des mises à jour au démarrage...")
        check_for_updates(APP_VERSION)
        print(f"[Main] Résultat mise à jour : {_update_cache}")
        while True:
            now = datetime.datetime.utcnow()
            # Prochaine occurrence de 00:00 UTC
            next_midnight = (now + datetime.timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            wait_seconds = (next_midnight - now).total_seconds()
            await asyncio.sleep(wait_seconds)
            print("[Main] Vérification quotidienne des mises à jour (00:00 UTC)...")
            check_for_updates(APP_VERSION)
            print(f"[Main] Résultat mise à jour : {_update_cache}")

    async def _inactivity_checker():
        from app.services.notification_service import NotificationService
        from datetime import datetime, timedelta
        from app.database import SessionLocal
        from app.models import Rule, GlobalConfig
        while True:
            await asyncio.sleep(300)  # Check every 5 minutes
            db = SessionLocal()
            try:
                from app.services import monitoring
                if monitoring.is_paused(db):
                    continue  # rien à notifier ; une source encore muette à la reprise sera signalée à ce moment-là
                now = datetime.utcnow()
                rules = db.query(Rule).filter(Rule.enabled == True, Rule.inactivity_warning_enabled == True, Rule.inactivity_notified == False).all()
                from app.services import autopilot
                for rule in rules:
                    # Pilote automatique en mise en place : le délai de silence n'est pas encore calculé
                    if rule.last_line_received_at and not autopilot.is_observing(rule):
                        delta = now - rule.last_line_received_at
                        if delta > timedelta(hours=rule.inactivity_period_hours):
                            if rule.inactivity_notify:
                                config = db.query(GlobalConfig).first()
                                if config:
                                    notifier = NotificationService()
                                    from app.utils.notification_i18n import nt
                                    lang = config.site_lang or 'fr'
                                    instance_prefix = f"[{config.instance_name}] " if config.instance_name else ""
                                    subject = instance_prefix + nt('inactivity_subject', lang).format(rule_name=rule.name)
                                    # Gabarit HTML pour l'e-mail ; converti plus bas pour Apprise et Discord
                                    plain_channel = config.notification_method in ("apprise", "discord")
                                    body = nt('inactivity_body', lang).format(rule_name=rule.name if plain_channel else html.escape(rule.name or ''), hours=rule.inactivity_period_hours, last_received=rule.last_line_received_at.strftime('%Y-%m-%d %H:%M:%S'))
                                    if config.notification_method in ("apprise", "discord"):
                                        body = body.replace("<p>", "").replace("</p>", "\n").replace("<b>", "**").replace("</b>", "**").strip()
                                    config_dict = {
                                        "smtp_host": config.smtp_host, "smtp_port": config.smtp_port,
                                        "smtp_user": config.smtp_user, "smtp_password": config.smtp_password,
                                        "smtp_recipient": config.smtp_recipient, "smtp_tls": config.smtp_tls,
                                        "smtp_ssl_mode": config.smtp_ssl_mode, "notification_method": config.notification_method,
                                        "apprise_url": config.apprise_url, "apprise_tags": config.apprise_tags,
                                        "apprise_max_chars": config.apprise_max_chars if config.apprise_max_chars is not None else 1900,
                                        "discord_webhook_url": config.discord_webhook_url if config.discord_webhook_url is not None else "",
                                        "debug_mode": config.debug_mode,
                                    }
                                    try:
                                        notifier.send(subject, body, config_dict)
                                    except Exception:
                                        pass
                            rule.inactivity_notified = True
                db.commit()
            except Exception as e:
                print(f"[Main] Erreur inactivity checker: {e}")
            finally:
                db.close()

    async def _resolution_checker():
        while True:
            await asyncio.sleep(60)  # Check every 60 seconds
            try:
                await resolution_service.check_timeout_resolutions()
            except Exception as e:
                print(f"[Main] Erreur resolution checker: {e}")

    async def _pattern_decay_checker():
        from app.services.resolution_service import PATTERN_DECAY_INTERVAL_HOURS
        interval = PATTERN_DECAY_INTERVAL_HOURS * 3600
        await asyncio.sleep(300)  # Attendre 5 min apres le demarrage avant le premier check
        while True:
            try:
                await resolution_service.decay_stale_patterns()
                await asyncio.to_thread(resolution_service.purge_old_verdicts)
            except Exception as e:
                print(f"[Main] Erreur pattern decay: {e}")
            await asyncio.sleep(interval)

    asyncio.create_task(_cleanup_tasks())
    asyncio.create_task(_run_meta_analyses_loop())
    asyncio.create_task(_slim_repeats_loop())
    asyncio.create_task(memory.run_forever())
    asyncio.create_task(_daily_update_check())
    asyncio.create_task(_inactivity_checker())
    asyncio.create_task(_resolution_checker())
    asyncio.create_task(_pattern_decay_checker())
    # Alertes que l'IA n'a pas pu analyser : reprises dès qu'elle répond, avis si elle reste absente
    from app.services import analysis_retry
    asyncio.create_task(analysis_retry.run_forever(orchestrator))
    # Point de situation du dashboard : réécrit par l'IA quand la situation change
    from app.services import situation
    asyncio.create_task(situation.run_forever(orchestrator))
    from app.utils import loop_watchdog
    loop_watchdog.start()  # signale dans les logs ce qui bloque la boucle principale

    yield

    # Shutdown
    log_watcher.stop()
    source_manager.stop()
    try:
        await keyword_tuning.flush()
    except Exception:
        pass
    from app.services.syslog_receiver import syslog_receiver
    asyncio.create_task(syslog_receiver.stop())
    if watcher_task:
        watcher_task.cancel()
        try:
            await watcher_task
        except asyncio.CancelledError:
            pass
    print("[Main] Arrêt propre terminé")


app = FastAPI(title="LogWatchix", lifespan=lifespan)
# Connexion facultative (Configuration › Accès) : sans effet tant qu'elle n'est pas activée
from app.auth_gate import AuthGate
app.add_middleware(AuthGate)


@app.get("/api/system/update-check")
async def api_update_check():
    """Manual check for updates from the UI. Result is cached server-side."""
    return check_for_updates(APP_VERSION)


@app.get("/api/system/update-status")
async def api_update_status():
    """Returns the last cached update check result without hitting GitHub."""
    return _update_cache


def parse_changelog(text: str) -> list:
    """Sections « ## [version] - date » du CHANGELOG, de la plus récente à la plus ancienne ; une section vide est ignorée."""
    sections = []
    current = None
    for line in text.splitlines():
        m = re.match(r"^## \[([^\]]+)\](?:\s*-\s*(\S+))?", line)
        if m:
            current = {"version": m.group(1), "date": m.group(2), "body": []}
            sections.append(current)
        elif current is not None:
            current["body"].append(line)
    for section in sections:
        section["body"] = "\n".join(section["body"]).strip()
    return [s for s in sections if s["body"]]


@app.get("/api/system/changelog")
async def api_changelog():
    """Le journal livré avec l'application : il reste lisible sans accès à Internet."""
    try:
        with open(os.path.join(BASE_DIR, "CHANGELOG.md"), encoding="utf-8") as f:
            sections = parse_changelog(f.read())
    except OSError:
        sections = []
    return {"current": APP_VERSION, "sections": sections}

# ── Templates & Static ──
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))
templates.env.globals['APP_VERSION'] = APP_VERSION
templates.env.globals['UPDATE_STATUS'] = check_for_updates(APP_VERSION)
static_dir = os.path.join(BASE_DIR, "static")

app.mount("/static", StaticFiles(directory=static_dir), name="static")

# ── Routers ──
from app.routers import chat as chat_router
from app.routers import i18n as i18n_router
from app.routers import meta_analysis as meta_router
from app.routers import keyword_learning as kw_learning_router
from app.routers import webhook as webhook_router
from app.routers import diagnostics as diagnostics_router
from app.routers import triage as triage_router
from app.routers import sources as sources_router
from app.routers import auth as auth_router

app.include_router(rules.router)
app.include_router(config.router)
app.include_router(dashboard.router)
app.include_router(files_router.router)
app.include_router(monitor_router.router)
app.include_router(chat_router.router)
app.include_router(i18n_router.router)
app.include_router(meta_router.router)
app.include_router(kw_learning_router.router)
app.include_router(webhook_router.router)
app.include_router(diagnostics_router.router)
app.include_router(triage_router.router)
app.include_router(sources_router.router)
app.include_router(auth_router.router)


# ── Pages ──
@app.get("/")
def dashboard_page(request: Request):
    return templates.TemplateResponse("dashboard.html", {"request": request})


@app.get("/rules")
def rules_page(request: Request):
    return templates.TemplateResponse("rules.html", {"request": request})


@app.get("/rules/new")
def new_rule_page(request: Request):
    return templates.TemplateResponse("rule.html", {"request": request, "rule_id": None})


@app.get("/rules/{rule_id}")
def rule_page(request: Request, rule_id: int):
    return templates.TemplateResponse("rule.html", {"request": request, "rule_id": rule_id})


@app.get("/login")
def login_page(request: Request, next: str = "/"):
    from app.services import auth as auth_service
    # Seulement un chemin de LogWatchix : un lien de connexion ne doit pas pouvoir renvoyer ailleurs. Les navigateurs
    # retirent tabulations et retours à la ligne d'une adresse : « /<tab>/site » deviendrait « //site ».
    target = next if re.fullmatch(r"/(?![/\\])[^\x00-\x20\x7f\\]*", next) else "/"
    if not auth_service.is_enabled() or getattr(request.state, "auth_session", None):
        return RedirectResponse(target, status_code=303)
    return templates.TemplateResponse("login.html", {"request": request, "next": target})


@app.get("/config")
def config_page(request: Request):
    return templates.TemplateResponse("config.html", {"request": request})


@app.get("/monitor")
def monitor_page(search: str = None, rule: int = None, line: str = None):
    """Ancienne page Monitor : redirige vers la page de la règle (liens des notifications, du chat, etc.)."""
    if search:
        from app.database import SessionLocal
        from app.services import analysis_events
        db = SessionLocal()
        try:
            a = analysis_events.find_by_detection_id(db, search)
            if a:
                return RedirectResponse(f"/rules/{a.rule_id}?analysis={a.id}#analyses")
        finally:
            db.close()
    if rule:
        return RedirectResponse(f"/rules/{rule}" + (f"?line={quote(line)}#log" if line else ""))
    return RedirectResponse("/rules")

@app.get("/meta-analysis")
def meta_analysis_page(request: Request):
    return templates.TemplateResponse("meta.html", {"request": request})
