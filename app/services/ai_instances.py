"""Instances IA (serveurs Ollama) : la liste nommée, le secours des analyses et le registre lu par OllamaService.

Le modèle principal des analyses reste dans global_config.ollama_url / ollama_model, celui du chat dans
chat_ollama_url / chat_ollama_model. La liste nomme les serveurs ; les secours sont des paires (serveur, modèle)
essayées dans l'ordre quand le principal est injoignable ou répond une erreur, jamais pour une simple lenteur.
Le Log chat ne passe jamais au secours : il doit savoir à quel modèle il parle.
"""
import json
from typing import Optional
from urllib.parse import urlparse

MAX_INSTANCES = 10
MAX_FALLBACKS = 5


def base_url(url: Optional[str]) -> str:
    """Adresse d'un serveur sans / final ni /api ou /api/generate (comme on la saisit parfois)."""
    base = (url or "").strip().rstrip("/")
    for suffix in ("/api/generate", "/api/chat", "/api"):
        if base.lower().endswith(suffix):
            base = base[: -len(suffix)]
    return base


def same_server(a: Optional[str], b: Optional[str]) -> bool:
    return base_url(a).lower() == base_url(b).lower()


def default_name(url: str) -> str:
    """Nom proposé pour un serveur sans nom : son hôte (l'adresse IP ou le nom de la machine)."""
    try:
        host = urlparse(base_url(url)).hostname
    except ValueError:
        host = None
    return host or base_url(url) or "Ollama"


def _load_json(text: Optional[str]) -> list:
    try:
        value = json.loads(text or "[]")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def clean_instances(items) -> list:
    """Liste valide : adresses http(s) uniques, noms coupés à 60 caractères, 10 instances au plus."""
    out, seen = [], set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        url = base_url(str(item.get("url") or ""))[:300]
        if not url or not url.lower().startswith(("http://", "https://")) or url.lower() in seen:
            continue
        seen.add(url.lower())
        name = " ".join(str(item.get("name") or "").split())[:60] or default_name(url)
        out.append({"name": name, "url": url})
    return out[:MAX_INSTANCES]


def clean_fallbacks(items, instances: list, primary_url: str, primary_model: str) -> list:
    """Secours valides : sur une instance de la liste, un modèle nommé, sans doublon ni le principal lui-même."""
    known = {i["url"].lower(): i["url"] for i in instances}
    out, seen = [], {(base_url(primary_url).lower(), (primary_model or "").strip())}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        url = known.get(base_url(str(item.get("url") or "")).lower())
        model = str(item.get("model") or "").strip()[:200]
        if not url or not model or (url.lower(), model) in seen:
            continue
        seen.add((url.lower(), model))
        out.append({"url": url, "model": model})
    return out[:MAX_FALLBACKS]


def instances_from(config) -> list:
    """La liste enregistrée, complétée des serveurs déjà utilisés (analyses, chat, secours) : rien ne se perd
    à la mise à jour, et un serveur saisi ailleurs apparaît dans la liste."""
    if config is None:
        return [{"name": default_name("http://ollama:11434"), "url": "http://ollama:11434"}]
    items = clean_instances(_load_json(getattr(config, "ai_instances_json", None)))
    used = [config.ollama_url or "http://ollama:11434", getattr(config, "chat_ollama_url", None) or ""]
    used += [f.get("url") for f in _load_json(getattr(config, "ollama_fallbacks_json", None)) if isinstance(f, dict)]
    for url in used:
        if url and base_url(url) and not any(same_server(url, i["url"]) for i in items):
            items.append({"name": default_name(url), "url": base_url(url)})
    return clean_instances(items)


def fallbacks_from(config, instances: Optional[list] = None) -> list:
    if config is None:
        return []
    instances = instances if instances is not None else instances_from(config)
    return clean_fallbacks(_load_json(getattr(config, "ollama_fallbacks_json", None)), instances,
                           config.ollama_url or "", config.ollama_model or "")


def name_of(url: Optional[str], instances: list) -> str:
    for i in instances:
        if same_server(url, i["url"]):
            return i["name"]
    return default_name(url or "")


# ── Registre lu par OllamaService ─────────────────────────────────────────────
# Mis à jour au démarrage et à chaque lecture de la configuration (config_to_dict).
_route = {"url": "", "model": "", "fallbacks": [], "instances": []}


def set_route(url: str, model: str, fallbacks: list, instances: list):
    _route.update(url=base_url(url), model=(model or "").strip(), fallbacks=list(fallbacks or []),
                  instances=list(instances or []))


def targets_for(url: Optional[str], model: Optional[str]) -> list:
    """Les essais pour un appel : le principal des analyses suivi de ses secours ; tout autre appel, tel quel."""
    first = [(url, model)]
    if not _route["fallbacks"] or not same_server(url, _route["url"]) or (model or "").strip() != _route["model"]:
        return first
    return first + [(f["url"], f["model"]) for f in _route["fallbacks"]]


def route_name(url: Optional[str]) -> str:
    return name_of(url, _route["instances"])
