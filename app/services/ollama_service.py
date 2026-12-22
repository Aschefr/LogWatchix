import contextlib
import json
import re
import time
from typing import Optional, AsyncGenerator, List, Union
import httpx

from app import logger
from app.services import ai_instances

# (url, modèle) -> set de capacités (/api/show)
_capabilities_cache: dict = {}


def strip_think(text: str) -> str:
    """Retire les blocs <think>…</think> (y compris un bloc non fermé en fin de texte)."""
    result = text
    while "<think>" in result:
        start = result.find("<think>")
        end = result.find("</think>")
        if end != -1:
            result = result[:start] + result[end+8:]
        else:
            result = result[:start]
            break
    return result.strip()


CONTEXT_OVERFLOW = "texte trop long pour le contexte du modèle"


def is_context_overflow(error) -> bool:
    """Le modèle a refusé la demande parce qu'elle dépasse son contexte (et non pour une panne)."""
    return CONTEXT_OVERFLOW in str(error or "")


_OVERFLOW_RE = re.compile(r"context length|available context|context size", re.IGNORECASE)
_FENCE_RE = re.compile(r"</?LOG-[0-9a-f]{6}>")   # balises de log_guard.fence
SHRINK_TRIES = 8         # raccourcissements au plus, chacun ramène la demande à SHRINK_TO de sa taille
SHRINK_TO = 0.6
SHRINK_MIN = 600         # un message n'est jamais ramené sous cette taille
SHRINK_HEAD = 0.7        # part gardée au début : la règle et les lignes en alerte viennent en premier


def _cut_middle(text: str, size: int) -> str:
    """Le début et la fin de `text`, le milieu remplacé par une mention. Les balises qui encadrent les lignes de log sont
    gardées : sans elles, des lignes de journal passeraient pour des consignes."""
    head = int(size * SHRINK_HEAD)
    tail = size - head
    middle = text[head:len(text) - tail]
    # Une balise à cheval sur la coupe resterait incomplète : on coupe en fin de ligne quand c'est possible
    nl = text.rfind("\n", head // 2, head)
    if nl > 0:
        middle, head = text[nl:len(text) - tail], nl
    nl = text.find("\n", len(text) - tail, len(text) - tail // 2)
    if nl > 0:
        middle, tail = text[head:nl], len(text) - nl
    tags = _FENCE_RE.findall(middle)
    note = f"[… {len(middle)} caractères retirés ici : texte trop long pour le modèle …]"
    return "\n".join([text[:head], *[t for t in tags if t.startswith("</")], note, *[t for t in tags if not t.startswith("</")]]) \
        + "\n" + text[len(text) - tail:].lstrip("\n")


def shrink_messages(messages: List[dict], ratio: float = SHRINK_TO) -> Optional[List[dict]]:
    """Copie de `messages` ramenée à `ratio` de sa taille, en raccourcissant d'abord les plus longs. Les consignes
    (rôle system) ne sont jamais touchées. None s'il n'y a plus rien à raccourcir."""
    out = [dict(m) for m in messages]
    sizes = {i: len(m.get("content") or "") for i, m in enumerate(out) if m.get("role") != "system"}
    excess = int(sum(len(m.get("content") or "") for m in out) * (1 - ratio))
    done = False
    for i in sorted(sizes, key=sizes.get, reverse=True):
        cut = min(excess, sizes[i] - SHRINK_MIN)
        if cut <= 0:
            break
        out[i]["content"] = _cut_middle(out[i]["content"], sizes[i] - cut)
        excess -= cut
        done = True
        if excess <= 0:
            break
    return out if done else None


class OllamaService:
    """
    Service de communication avec Ollama pour l'analyse des logs.
    """

    async def analyze_async(
        self,
        prompt: str,
        url: str = "http://ollama:11434",
        model: str = "gemma4:e4b",
        options: Optional[dict] = None,
        think: bool = True,
        fallback: bool = True,
    ) -> str:
        """
        Version asynchrone d'analyse blindée contre les timeouts et les balises coupées.
        fallback : le principal des analyses peut passer à ses secours (False pour le Log chat).
        """
        combined_text = ""
        last_log_time = time.time()
        
        async for chunk in self.generate_stream(prompt, url, model, options, think, fallback=fallback):
            if "error" in chunk:
                return f"[Erreur Ollama] {chunk['error']}"
            
            # Compatibilité /api/chat (message.content) et /api/generate (response)
            text = chunk.get("message", {}).get("content", "") or chunk.get("response", "")
            thinking = chunk.get("message", {}).get("thinking", "") or chunk.get("thinking", "")
            
            if text:
                combined_text += text
            
            # Log de progression toutes les 5 secondes pour rassurer l'utilisateur
            if time.time() - last_log_time > 5.0:
                if thinking and not text:
                    logger.debug("OllamaService", f"Réflexion en cours... (modèle en cours de raisonnement)")
                else:
                    logger.debug("OllamaService", f"Réception en cours... ({len(combined_text)} car. reçus)")
                last_log_time = time.time()
            
            if chunk.get("done"):
                logger.debug("OllamaService", "Fin du stream (done: true)")
                break

        full_text = strip_think(combined_text)
        logger.debug("OllamaService", f"Analyse terminée. Taille finale: {len(full_text)} car.")

        return full_text.strip() if full_text else "Aucune réponse d'Ollama"

    async def chat(
        self,
        messages: List[dict],
        url: str = "http://ollama:11434",
        model: str = "gemma4:e4b",
        options: Optional[dict] = None,
        think: bool = True,
        format: Optional[Union[str, dict]] = None,
        tools: Optional[List[dict]] = None,
        fallback: bool = True,
        shrink: bool = True,
    ) -> dict:
        """
        Appel /api/chat avec de vrais rôles (system/user/assistant/tool).
        Retourne {"content", "thinking", "tool_calls", "error", "answered_by"} ; content est nettoyé des balises <think>.
        answered_by : « modèle · instance » quand un secours a répondu à la place du principal, sinon None.
        """
        content, thinking, tool_calls, answered_by = "", "", [], None
        # aclosing : referme le flux HTTP dès la sortie de boucle (sinon il reste ouvert jusqu'au ramasse-miettes)
        async with contextlib.aclosing(self.generate_stream(None, url, model, options, think, messages=messages,
                                                            format=format, tools=tools, fallback=fallback,
                                                            shrink=shrink)) as stream:
            async for chunk in stream:
                if "answered_by" in chunk:
                    answered_by = chunk["answered_by"]
                    continue
                if "error" in chunk:
                    return {"content": strip_think(content), "thinking": thinking, "tool_calls": tool_calls,
                            "error": str(chunk["error"]), "answered_by": answered_by}
                msg = chunk.get("message", {})
                content += msg.get("content", "") or ""
                thinking += msg.get("thinking", "") or ""
                tool_calls.extend(msg.get("tool_calls") or [])
                if chunk.get("done"):
                    break
        return {"content": strip_think(content), "thinking": thinking, "tool_calls": tool_calls, "error": None,
                "answered_by": answered_by}

    async def get_capabilities(self, url: str, model: str) -> set:
        """Capacités annoncées par le modèle via /api/show (ex: 'tools', 'thinking'). Mises en cache par (url, modèle)."""
        key = ((url or "").rstrip("/"), model)
        if key in _capabilities_cache:
            return _capabilities_cache[key]
        caps = set()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0)) as client:
                r = await client.post(f"{key[0]}/api/show", json={"model": model})
                if r.status_code == 200:
                    caps = set(r.json().get("capabilities") or [])
                    _capabilities_cache[key] = caps
        except Exception as e:
            logger.warning("OllamaService", f"Impossible de lire les capacités de {model} : {e}")
        return caps

    async def generate_stream(
        self,
        prompt: Optional[str],
        url: str = "http://ollama:11434",
        model: str = "gemma4:e4b",
        options: Optional[dict] = None,
        think: bool = True,
        messages: Optional[List[dict]] = None,
        format: Optional[Union[str, dict]] = None,
        tools: Optional[List[dict]] = None,
        fallback: bool = True,
        shrink: bool = True,
    ) -> AsyncGenerator[dict, None]:
        """
        Comme _stream_one, avec le secours des analyses : si le principal est injoignable ou répond une erreur
        avant le moindre texte, le secours suivant est essayé. Jamais pour une lenteur, ni une fois la réponse commencée.
        Quand un secours répond, un premier morceau {"answered_by": "modèle · instance"} le signale.
        """
        targets = ai_instances.targets_for(url, model) if fallback else [(url, model)]
        errors = []
        for index, (t_url, t_model) in enumerate(targets):
            last = index == len(targets) - 1
            started = False
            async with contextlib.aclosing(self._stream_fitting(prompt, t_url, t_model, options, think, messages=messages,
                                                                format=format, tools=tools, shrink=shrink)) as stream:
                async for chunk in stream:
                    if not started and "error" in chunk:
                        errors.append((f"{ai_instances.route_name(t_url)} ({t_model})", str(chunk["error"])))
                        if not last:
                            logger.warning("OllamaService", f"{errors[-1][0]} : {errors[-1][1]} — essai du secours suivant")
                        break
                    if not started and index > 0:
                        who = f"{t_model} · {ai_instances.route_name(t_url)}"
                        logger.warning("OllamaService", f"Principal indisponible : réponse confiée au secours {who}")
                        yield {"answered_by": who}
                    started = True
                    yield chunk
            if started:
                return
        yield {"error": errors[0][1] if len(errors) == 1 else " ; ".join(f"{who} : {err}" for who, err in errors)}

    async def _stream_fitting(self, prompt, url, model, options, think, messages=None, format=None, tools=None,
                              shrink: bool = True) -> AsyncGenerator[dict, None]:
        """_stream_one, relancé avec un texte plus court quand le modèle le refuse comme trop long : une alerte analysée
        sur l'essentiel de ses lignes vaut mieux qu'une alerte sans analyse. shrink=False : l'appelant s'en charge."""
        current = messages if messages is not None else [{"role": "user", "content": prompt}]
        for attempt in range(SHRINK_TRIES + 1):
            shorter = None
            async with contextlib.aclosing(self._stream_one(None, url, model, options, think, messages=current,
                                                            format=format, tools=tools)) as stream:
                async for chunk in stream:
                    if shrink and attempt < SHRINK_TRIES and is_context_overflow(chunk.get("error")):
                        shorter = shrink_messages(current)
                        if shorter:
                            break
                    yield chunk
            if not shorter:
                return
            size = [sum(len(m.get("content") or "") for m in ms) for ms in (current, shorter)]
            logger.warning("OllamaService", f"Texte trop long pour le contexte de {model} : raccourci de {size[0]} à "
                                            f"{size[1]} caractères, nouvel essai")
            current = shorter

    async def _stream_one(
        self,
        prompt: Optional[str],
        url: str = "http://ollama:11434",
        model: str = "gemma4:e4b",
        options: Optional[dict] = None,
        think: bool = True,
        messages: Optional[List[dict]] = None,
        format: Optional[Union[str, dict]] = None,
        tools: Optional[List[dict]] = None,
    ) -> AsyncGenerator[dict, None]:
        """
        Génère une réponse en streaming via Ollama (Asynchrone).
        `messages` (rôles explicites) est prioritaire sur `prompt` (envoyé comme unique message utilisateur).
        """
        base = (url or "http://ollama:11434").strip().rstrip("/")
        api_url = f"{base}/api/chat"
        payload = {
            "model": model,
            "messages": messages if messages is not None else [
                {"role": "user", "content": prompt}
            ],
            "stream": True,
            # Sans ceci, un texte trop long est amputé de son début, consignes comprises, sans le dire (Ollama jusqu'à
            # 0.40.16, et les modèles sans vision ensuite). Avec, Ollama le refuse, et _stream_fitting le raccourcit
            "shift": False,
        }
        if format is not None:
            payload["format"] = format
        if tools:
            payload["tools"] = tools
        # Copie : ne pas muter le dict d'options de l'appelant
        options = dict(options) if options else {}

        # On n'envoie 'think': False que si l'utilisateur veut explicitement désactiver 
        # le raisonnement. Selon la version d'Ollama, c'est à la racine ou dans options.
        if think is False:
            payload["think"] = False
            options["think"] = False
            
        if options:
            payload["options"] = options

        preview = prompt if prompt is not None else (payload["messages"][-1].get("content") or "")
        logger.debug("OllamaService", f"Streaming à {api_url} | modèle={model} | prompt={preview[:300]}...")
        try:
            # Timeout de connexion de 5s pour détecter un Ollama figé immédiatement
            timeout = httpx.Timeout(None, connect=5.0)
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream("POST", api_url, json=payload) as response:
                    if response.status_code != 200:
                        err_body = await response.aread()
                        err_text = err_body.decode(errors="replace")
                        logger.error("OllamaService", f"Erreur streaming Ollama ({response.status_code}): {err_text}")
                        yield {"error": CONTEXT_OVERFLOW if _OVERFLOW_RE.search(err_text)
                               else f"Ollama HTTP {response.status_code}"}
                        return

                    logger.debug("OllamaService", "Flux streaming ouvert, réception des données...")
                    async for line in response.aiter_lines():
                        if line:
                            chunk = json.loads(line)
                            if "error" in chunk:
                                logger.error("OllamaService", f"Erreur dans le chunk: {chunk['error']}")
                            
                            yield chunk
        except Exception as e:
            logger.error("OllamaService", f"Exception pendant le stream : {str(e)}")
            yield {"error": str(e)}
