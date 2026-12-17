"""
Sens réel d'un flux bloqué, lu dans les ports d'une ligne CEF (UniFi et autres pare-feu ou IPS), sans IA.

Vu en prod le 2026-12-17 : « intrusion attempt from <serveur interne> to <adresse externe> », sens « outgoing »,
spt=32400 dpt=14166, signature « GPL WEB_SERVER 403 Forbidden ». C'était Plex qui refusait (403) une requête venue
d'internet, et l'IPS bloquait cette réponse ; l'analyse puis le chat y ont vu un serveur infecté qui attaque dehors.
src, « from » et « outgoing » décrivent le paquet bloqué, pas qui a ouvert la connexion : les ports le disent.
"""
from app.services.attack_summary import field
from app.services.prompts import label

# Ports de services courants au-delà de 1023 (en dessous, tout port est celui d'un service)
SERVICE_PORTS = {
    1433, 1521, 1883, 2049, 2375, 2376, 3000, 3306, 3389, 3478, 5000, 5001, 5060, 5222, 5349, 5432, 5672, 5900, 6379,
    6443, 6881, 8000, 8008, 8080, 8081, 8088, 8096, 8123, 8200, 8384, 8443, 8448, 8880, 8920, 8989, 9000, 9090, 9091,
    9443, 9696, 10000, 11434, 25565, 27015, 27017, 32400, 51413,
}
MAX_LINES = 200


def is_service_port(port: int) -> bool:
    return 0 < port < 1024 or port in SERVICE_PORTS


def replies(text: str) -> list:
    """(source, port de service, destination, port client) des lignes où la source répond à une connexion ouverte par la
    destination : port source de service, port de destination de client (1024 et plus, pas un port de service)."""
    found = []
    for line in (text or "").splitlines()[:MAX_LINES]:
        if "CEF:" not in line:
            continue
        try:
            spt, dpt = int(field(line, "spt")), int(field(line, "dpt"))
        except ValueError:
            continue
        if is_service_port(spt) and dpt >= 1024 and not is_service_port(dpt):
            key = (field(line, "src") or "?", spt, field(line, "dst") or "?")
            if all(f[:3] != key for f in found):
                found.append((*key, dpt))
    return found


def note(text: str, lang: str = "fr") -> str:
    """Phrase pour l'IA, vide si aucune ligne n'est une réponse."""
    found = replies(text)
    if not found:
        return ""
    src, spt, dst, dpt = found[0]
    out = label(lang, "flow_reply", src=src, spt=spt, dst=dst, dpt=dpt)
    if len(found) > 1:
        out += " " + label(lang, "flow_reply_more", n=len(found) - 1)
    return out
