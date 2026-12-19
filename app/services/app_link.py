"""Lien vers une alerte dans les notifications.

LogWatchix ne peut pas deviner l'adresse que voit le navigateur (proxy, Tailscale, nom de domaine) : l'utilisateur la
règle dans Configuration > Notifications. Vide : les notifications partent sans lien, comme avant."""
from typing import Optional
from urllib.parse import quote


def normalize(url: Optional[str]) -> str:
    """« 192.168.1.10:10911/ » devient « http://192.168.1.10:10911 ». Une adresse inutilisable donne une chaîne vide."""
    url = (url or "").strip().rstrip("/")
    if not url:
        return ""
    if "://" not in url:
        url = "http://" + url
    if not url.lower().startswith(("http://", "https://")) or any(c.isspace() or c in "<>\"'()`" for c in url):
        return ""
    return url


def alert_url(config: dict, detection_id: Optional[str]) -> Optional[str]:
    """L'adresse qui ouvre l'alerte sur la page de sa règle (la page /monitor?search= y renvoie)."""
    base = normalize(config.get("app_url"))
    if not base or not detection_id:
        return None
    return f"{base}/monitor?search={quote(str(detection_id), safe='')}"
