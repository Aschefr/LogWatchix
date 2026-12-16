from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.utils.protected_paths import PROTECTED_DETAIL, is_protected

router = APIRouter(prefix="/api/files", tags=["files"])


def _default_roots() -> List[Path]:
    # Roots that make sense in this app + docker-compose defaults.
    return [Path("/logs"), Path("/app/data"), Path("./data")]


def _get_roots() -> List[Path]:
    """
    Comma-separated list of allowed browse roots.
    Example: SENTINEL_BROWSE_ROOTS=/logs,/var/log/myapp
    """
    raw = os.environ.get("SENTINEL_BROWSE_ROOTS", "").strip()
    roots = _default_roots() if not raw else [Path(p.strip()) for p in raw.split(",") if p.strip()]

    resolved: List[Path] = []
    for r in roots:
        # On utilise absolute() au lieu de resolve() pour eviter que Python 
        # ne supprime la racine si le montage Docker est capricieux ou 
        # s'il s'agit d'un chemin qui n'existe pas encore.
        resolved.append(r.expanduser().absolute())

    # Deduplicate while preserving order
    uniq: List[Path] = []
    seen = set()
    for r in resolved:
        key = str(r)
        if key in seen:
            continue
        seen.add(key)
        uniq.append(r)
    return uniq


def _is_under_root(target: Path, root: Path) -> bool:
    root_s = str(root)
    target_s = str(target)
    if target_s == root_s:
        return True
    return target_s.startswith(root_s + os.sep)


def _resolve_under_roots(user_path: str) -> Path:
    if not user_path:
        raise HTTPException(status_code=400, detail="path requis")

    try:
        target = Path(user_path).expanduser().resolve()
    except Exception:
        raise HTTPException(status_code=400, detail="path invalide")

    if is_protected(target):
        raise HTTPException(status_code=403, detail=PROTECTED_DETAIL)
    for root in _get_roots():
        if _is_under_root(target, root):
            return target

    raise HTTPException(status_code=403, detail="path en dehors des volumes autorisés")


class BrowseEntry(BaseModel):
    name: str
    path: str
    is_dir: bool
    size: int
    modified: Optional[float] = None
    readable: bool


class BrowseResponse(BaseModel):
    path: str
    parent: Optional[str] = None
    entries: List[BrowseEntry]


@router.get("/roots")
def get_roots():
    """Liste les racines autorisées pour la navigation (volumes)."""
    return {"roots": [str(p) for p in _get_roots()]}


@router.get("/browse", response_model=BrowseResponse)
def browse(
    path: str = Query(..., description="Dossier à lister (doit être dans une racine autorisée)"),
    show_hidden: bool = Query(False, description="Afficher les fichiers/dossiers cachés (débutant par .)"),
):
    target = _resolve_under_roots(path)

    if not target.exists():
        raise HTTPException(status_code=404, detail="Chemin introuvable")
    if not target.is_dir():
        raise HTTPException(status_code=400, detail="Le chemin doit être un dossier")

    entries: List[BrowseEntry] = []
    try:
        for child in target.iterdir():
            name = child.name
            if not show_hidden and name.startswith("."):
                continue
            if is_protected(child):
                continue  # clé SSH et bases de LogWatchix : ni listées ni lisibles

            try:
                is_dir = child.is_dir()
            except Exception:
                is_dir = False

            try:
                stat = child.stat()
                size = int(stat.st_size)
                modified = float(stat.st_mtime)
            except Exception:
                size = 0
                modified = None

            readable = os.access(str(child), os.R_OK)

            entries.append(
                BrowseEntry(
                    name=name,
                    path=str(child),
                    is_dir=is_dir,
                    size=size,
                    modified=modified,
                    readable=readable,
                )
            )
    except PermissionError:
        raise HTTPException(status_code=403, detail="Accès refusé à ce dossier")

    # Sort: directories first, then files; alphabetic.
    entries.sort(key=lambda e: (not e.is_dir, e.name.lower()))

    parent: Optional[str] = None
    try:
        if target.parent and str(target.parent) != str(target):
            # Only provide parent if it stays within allowed roots.
            p = target.parent.resolve()
            for root in _get_roots():
                if _is_under_root(p, root):
                    parent = str(p)
                    break
    except Exception:
        parent = None

    return BrowseResponse(path=str(target), parent=parent, entries=entries)

@router.get("/tail")
def tail_file(
    path: str = Query(..., description="Chemin du fichier"),
    lines: int = Query(10, description="Nombre de lignes à retourner"),
    keywords: Optional[str] = Query(None, description="Mots-clés séparés par des virgules pour la colorisation")
):
    target = _resolve_under_roots(path)
    
    if not target.exists():
        raise HTTPException(status_code=404, detail="Fichier introuvable")
    if not target.is_file():
        raise HTTPException(status_code=400, detail="Le chemin doit être un fichier")
    if not os.access(str(target), os.R_OK):
        raise HTTPException(status_code=403, detail="Fichier illisible")

    kw_list = [kw.strip().lower() for kw in keywords.split(",") if kw.strip()] if keywords else []

    # Protects browser rendering from oversized lines (e.g. Nextcloud JSON dumps on restart)
    MAX_DISPLAY_LINE_LENGTH = 10_000

    try:
        import collections
        with open(target, 'r', encoding='utf-8', errors='ignore') as f:
            tail_lines = list(collections.deque(f, lines))
        
        result = []
        for line in tail_lines:
            raw = line.rstrip('\n')
            # Tronquer les lignes surdimensionnées avant envoi au frontend (BUG-01)
            if len(raw) > MAX_DISPLAY_LINE_LENGTH:
                raw = raw[:MAX_DISPLAY_LINE_LENGTH] + f" …[TRONQUÉ : {len(raw)} chars]"
            matched_kws = []
            if kw_list:
                matched_kws = [kw for kw in kw_list if kw in raw.lower()]
            result.append({
                "text": raw,
                "matched": len(matched_kws) > 0,
                "matched_keywords": matched_kws
            })
        return {"lines": result}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))



