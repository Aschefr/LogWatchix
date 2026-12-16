"""Coupe des lignes géantes (traces Nextcloud, dumps JSON) avant analyse.

La marque de coupe compte dans la limite : une ligne coupée à 10 000 caractères plus sa marque en faisait 10 025, et
l'orchestrateur, qui écarte les lignes de plus de 10 000 caractères, la jetait sans l'analyser (vu en prod, 2026-12-16).
"""

MAX_LINE_CHARS = 10_000


def truncate_line(line: str, limit: int = MAX_LINE_CHARS) -> str:
    """La ligne telle quelle si elle tient dans la limite, sinon son début suivi de « …[TRONQUÉ : N chars] »,
    le tout dans la limite."""
    if len(line) <= limit:
        return line
    mark = f" …[TRONQUÉ : {len(line)} chars]"
    return line[:limit - len(mark)] + mark
