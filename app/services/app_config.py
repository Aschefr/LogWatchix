from typing import Optional

from app.database import SessionLocal
from app.models import GlobalConfig
from app.services import ai_instances

# Mesurés sur de vraies alertes : voir docs/en/features/recommended-models.md
ANALYSIS_TEMPERATURE = 0.2
DEFAULT_CTX = 32768
MIN_CTX = 8192   # le plus gros échange mesuré : 5 900 tokens de prompt et 990 de réponse
MAX_CTX = 131072
# Lignes d'une alerte envoyées à l'IA : un quart du contexte (3 caractères par token), le reste va au contexte et à l'historique.
# Plafond : au-delà, un paquet de lignes répétitives ralentit l'analyse sans rien lui apprendre.
MIN_LOG_CHARS = 2000
MAX_LOG_CHARS = 30000


def clamp_ctx(value: int) -> int:
    return max(MIN_CTX, min(MAX_CTX, int(value)))


def log_chars_for(ctx: int) -> int:
    return max(MIN_LOG_CHARS, min(MAX_LOG_CHARS, ctx * 3 // 4))


def config_to_dict(config: Optional[GlobalConfig]) -> dict:
    """Source unique de la configuration (LLM + notifications) sous forme de dict, avec valeurs par défaut.
    Tient aussi à jour le registre des secours lu par OllamaService."""
    instances = ai_instances.instances_from(config)
    fallbacks = ai_instances.fallbacks_from(config, instances)
    out = {
        "smtp_host": config.smtp_host if config else "",
        "smtp_port": config.smtp_port if config else 587,
        "smtp_user": config.smtp_user if config else "",
        "smtp_password": config.smtp_password if config else "",
        "smtp_recipient": config.smtp_recipient if config else "",
        "smtp_tls": config.smtp_tls if config else True,
        "smtp_ssl_mode": config.smtp_ssl_mode if config else "starttls",
        "ollama_url": config.ollama_url if config and config.ollama_url else "http://ollama:11434",
        "ollama_model": config.ollama_model if config and config.ollama_model else "gemma4:e4b",
        "ollama_temp": ANALYSIS_TEMPERATURE,
        "ollama_ctx": config.ollama_ctx if config and config.ollama_ctx else DEFAULT_CTX,
        "ollama_think": config.ollama_think if config and config.ollama_think is not None else False,
        "ollama_think_tools": config.ollama_think_tools if config and config.ollama_think_tools is not None else True,
        "notification_method": config.notification_method if config else "smtp",
        "apprise_url": config.apprise_url if config else "",
        "apprise_tags": config.apprise_tags if config else "",
        "apprise_max_chars": config.apprise_max_chars if config else 1900,
        "max_log_chars": log_chars_for(config.ollama_ctx if config and config.ollama_ctx else DEFAULT_CTX),
        "monitor_log_lines": config.monitor_log_lines if config else 60,
        "debug_mode": config.debug_mode if config else False,
        "ollama_prompt_lang": (config.ollama_prompt_lang or 'fr') if config else 'fr',
        "site_lang": (config.site_lang or 'fr') if config else 'fr',
        "instance_name": (config.instance_name or '') if config else '',
        "app_url": (config.app_url or '') if config else '',
        "discord_webhook_url": (config.discord_webhook_url or '') if config else '',
        "auto_delete_analyses": config.auto_delete_analyses if config else False,
        "auto_delete_retention_days": config.auto_delete_retention_days if config else 30,
        "syslog_enabled": config.syslog_enabled if config else False,
        "syslog_forward_addr": (config.syslog_forward_addr or '') if config else '',
        "second_look_enabled": bool(config and config.second_look_enabled),
        "second_look_include_info": bool(config and config.second_look_include_info),
        "second_look_may_lower": bool(config and config.second_look_may_lower),
        "chat_ollama_url": ((config.chat_ollama_url or "") if config else "").strip(),
        "chat_ollama_model": ((config.chat_ollama_model or "") if config else "").strip(),
        "ai_instances": instances,
        "ollama_fallbacks": fallbacks,
    }
    ai_instances.set_route(out["ollama_url"], out["ollama_model"], fallbacks, instances)
    return out


def _same_server(a: str, b: str) -> bool:
    return (a or "").strip().rstrip("/").lower() == (b or "").strip().rstrip("/").lower()


def chat_llm_config(config: dict) -> dict:
    """La configuration vue par le Log chat : son serveur et son modèle s'ils sont choisis, sinon ceux des analyses.
    chat_own_server : il parle à un autre serveur Ollama, sans attendre la file des analyses."""
    out = dict(config)
    url, model = config.get("chat_ollama_url") or "", config.get("chat_ollama_model") or ""
    out["analysis_ollama_url"], out["analysis_ollama_model"] = config.get("ollama_url"), config.get("ollama_model")
    if url:
        out["ollama_url"] = url
    if model:
        out["ollama_model"] = model
    out["chat_own_server"] = bool(url) and not _same_server(url, config.get("ollama_url"))
    return out


def load_config_dict() -> dict:
    db = SessionLocal()
    try:
        return config_to_dict(db.query(GlobalConfig).first())
    finally:
        db.close()


def llm_options(config: dict, **overrides) -> dict:
    """Options Ollama standard. Garder le même num_ctx partout évite qu'Ollama recharge le modèle."""
    opts = {"temperature": ANALYSIS_TEMPERATURE, "num_ctx": config.get("ollama_ctx", DEFAULT_CTX)}
    opts.update(overrides)
    return opts
