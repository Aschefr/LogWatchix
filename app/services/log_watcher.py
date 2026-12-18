import asyncio
import os
import time
from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple

from app.database import SessionLocal
from app.models import Rule
from app import logger
from app.utils.long_lines import MAX_LINE_CHARS, truncate_line
from app.utils.protected_paths import is_protected

# Protects UI rendering + LLM context from oversized lines (e.g. Nextcloud JSON dumps on restart)
MAX_LINE_LENGTH = MAX_LINE_CHARS
READ_CHUNK_BYTES = 1024 * 1024
POLL_SECONDS = 1.0
# Un programme écrit souvent sa ligne en plusieurs fois : on attend la fin de la ligne, sans bloquer sur une dernière
# ligne qui ne se termine jamais.
PARTIAL_LINE_WAIT_SECONDS = 5.0


def _clean_line(raw: bytes, filepath: str) -> str:
    line = raw.decode("utf-8", errors="ignore").strip()
    if len(line) > MAX_LINE_LENGTH:
        logger.warning("LogWatcher", f"Ligne surdimensionnée ({len(line)} chars) dans {filepath}, tronquée")
        return truncate_line(line, MAX_LINE_LENGTH)
    return line


TAIL_CHECK_BYTES = 4096
# Lignes déjà lues retenues par fichier : un fichier réécrit en plus court (vu en prod : nextcloud.log, que Nextcloud
# compacte chaque nuit en gardant une partie de ses vieilles lignes) ne doit pas les faire réanalyser.
SEEN_MAX_LINES = 50_000
SEEN_MAX_BYTES = 4 * 1024 * 1024  # au démarrage, on relit au plus cette fin du fichier pour les retrouver


def _quiet_text(raw: bytes) -> str:
    """Le texte de la ligne tel que read_lines le rend, sans avertir des lignes géantes (relecture silencieuse)."""
    line = raw.decode("utf-8", errors="ignore").strip()
    return truncate_line(line, MAX_LINE_LENGTH) if len(line) > MAX_LINE_LENGTH else line


class SeenLines:
    """Empreintes des dernières lignes lues d'un fichier ; au-delà de SEEN_MAX_LINES, les plus anciennes sont oubliées."""

    def __init__(self):
        self._keys: Dict[int, None] = {}

    def add(self, lines: List[str]):
        for line in lines:
            key = hash(line)
            self._keys.pop(key, None)
            self._keys[key] = None
        while len(self._keys) > SEEN_MAX_LINES:
            del self._keys[next(iter(self._keys))]

    def copy(self) -> "SeenLines":
        twin = SeenLines()
        twin._keys = dict(self._keys)
        return twin

    def __contains__(self, line: str) -> bool:
        return hash(line) in self._keys

    def __len__(self) -> int:
        return len(self._keys)


def seen_before(filepath: str, position: int) -> SeenLines:
    """Les lignes déjà lues (avant position), pour les reconnaître après un redémarrage si le fichier est réécrit."""
    seen = SeenLines()
    if position <= 0 or is_protected(filepath):
        return seen
    try:
        with open(filepath, "rb") as f:
            start = max(0, position - SEEN_MAX_BYTES)
            f.seek(start)
            data = f.read(position - start)
    except OSError:
        return seen
    if start:
        data = data[data.find(b"\n") + 1:]  # la première ligne est peut-être coupée
    seen.add([text for text in (_quiet_text(raw) for raw in data.split(b"\n")[-SEEN_MAX_LINES - 1:]) if text])
    return seen


def tail_before(filepath: str, position: int) -> Optional[bytes]:
    """Les derniers octets lus (jusqu'à TAIL_CHECK_BYTES avant position), ou None si le fichier est plus court."""
    if position <= 0:
        return None
    try:
        with open(filepath, "rb") as f:
            start = max(0, position - TAIL_CHECK_BYTES)
            f.seek(start)
            data = f.read(position - start)
    except OSError:
        return None
    return data if len(data) == position - start else None


def read_lines(filepath: str, position: int, flush_partial: bool = False, skipping: bool = False) -> Tuple[List[str], int, bool, bool]:
    """Lit depuis position. Retourne (lignes complètes, nouvelle position, reste une ligne incomplète, ligne géante en cours).

    Les positions sont des octets : une ligne n'est jamais coupée, même au milieu d'un caractère. Une ligne plus longue
    que le morceau lu ne bloque pas la lecture : son début est gardé, son reste ignoré."""
    if is_protected(filepath):
        return [], position, False, skipping  # clé secrète ou base de LogWatchix : jamais surveillée
    with open(filepath, "rb") as f:
        f.seek(position)
        chunk = f.read(READ_CHUNK_BYTES)
    if not chunk:
        return [], position, False, skipping
    end = chunk.rfind(b"\n") + 1
    if skipping:
        first = chunk.find(b"\n") + 1
        if not first:
            return [], position + len(chunk), False, True
        lines, new_position, partial, giant = read_lines(filepath, position + first, flush_partial)
        return lines, new_position, partial, giant
    giant = False
    if not end:
        giant = len(chunk) == READ_CHUNK_BYTES
        if not giant and not flush_partial:
            return [], position, True, False
        end = len(chunk)
    lines = [_clean_line(raw, filepath) for raw in chunk[:end].split(b"\n")]
    return [line for line in lines if line], position + end, end < len(chunk), giant


class LogWatcher:
    """
    Watcher asynchrone qui surveille les fichiers de log définis dans les règles.
    Détecte les nouvelles lignes et les envoie au callback.
    """

    def __init__(self, on_new_lines: Optional[Callable] = None):
        self.on_new_lines = on_new_lines
        self._running = False
        self._tasks: List[asyncio.Task] = []
        self._file_inodes: Dict[int, int] = {}  # rule_id -> last known inode
        self._tails: Dict[int, Tuple[int, bytes]] = {}  # rule_id -> (position, derniers octets lus)
        self._paths: Dict[int, str] = {}  # rule_id -> fichier surveillé
        self._seen: Dict[int, SeenLines] = {}  # rule_id -> lignes déjà lues du fichier

    async def start(self):
        """Démarre la surveillance de tous les fichiers de log."""
        self._running = True
        await self._safe_reload()
        if not self._tasks:
            logger.info("LogWatcher", "Aucune règle active. Attente...")

        # Task principale qui garde le watcher vivant
        while self._running:
            await asyncio.sleep(5)
            # Recharger les règles périodiquement
            await self._safe_reload()

    async def _safe_reload(self):
        # Une base occupée un instant ne doit pas arrêter la surveillance pour de bon
        try:
            await self._reload_rules()
        except Exception as e:
            logger.error("LogWatcher", f"Rechargement des règles : {e}")

    async def _reload_rules(self):
        """Recharge les règles et ajuste les tâches de surveillance."""
        db = SessionLocal()
        try:
            rules = db.query(Rule).filter(Rule.enabled == True).all()
            paths = {r.id: r.log_file_path for r in rules}

            # Arrêter les watchers des règles supprimées, désactivées ou dont le fichier a changé, oublier ceux qui sont morts
            tasks_to_keep = []
            for t in self._tasks:
                rule_id = int(t.get_name().split("_")[1])
                if t.done():
                    logger.warning("LogWatcher", f"Watcher de la règle {rule_id} arrêté, relance")
                elif paths.get(rule_id) == self._paths.get(rule_id):
                    tasks_to_keep.append(t)
                else:
                    logger.info("LogWatcher", f"Arrêt du watcher pour la règle ID: {rule_id}")
                    t.cancel()
            self._tasks = tasks_to_keep

            # Démarrer de nouveaux watchers si besoin
            watched_rule_ids = {int(t.get_name().split("_")[1]) for t in self._tasks}
            for rule in rules:
                if rule.id not in watched_rule_ids:
                    self._paths[rule.id] = rule.log_file_path
                    self._tasks.append(asyncio.create_task(self._watch_file(rule), name=f"rule_{rule.id}"))
                    logger.info("LogWatcher", f"Surveillance de {rule.log_file_path} (règle: {rule.name})")
        finally:
            db.close()

    def _get_file_inode(self, filepath: str) -> int:
        """Retourne l'inode du fichier (0 si indisponible)."""
        try:
            return os.stat(filepath).st_ino
        except OSError:
            return 0

    def _remember_tail(self, rule_id: int, filepath: str, position: int):
        tail = tail_before(filepath, position)
        if tail is None:
            self._tails.pop(rule_id, None)
        else:
            self._tails[rule_id] = (position, tail)

    def _same_start(self, rule_id: int, filepath: str, position: int) -> bool:
        """Le nouveau fichier contient-il, juste avant position, les mêmes octets que ceux déjà lus ?"""
        known = self._tails.get(rule_id)
        if not known or known[0] != position:
            return False
        return tail_before(filepath, position) == known[1]

    async def _send(self, rule: Rule, lines: List[str]):
        result = self.on_new_lines(rule, lines)
        if asyncio.iscoroutine(result):
            await result

    def _forget_nothing(self, rule_id: int, known_lines: Optional[SeenLines], known_skipped: int, file_size: int):
        """Fichier réécrit : ne pas relire tout ce qui a déjà été lu, y compris avant une réécriture précédente (vu en
        prod le 2026-12-18 : deux réécritures à 12 s d'écart, la version intermédiaire n'avait qu'une partie des vieilles
        lignes). Retourne (lignes connues, taille à rattraper, lignes déjà ignorées) ; la mémoire reste bornée."""
        known = self._seen[rule_id]
        self._seen[rule_id] = known.copy()
        return known, file_size, known_skipped if known_lines is not None else 0

    async def _watch_file(self, rule: Rule):
        """Surveille un fichier de log spécifique."""
        filepath = rule.log_file_path
        rule_id = rule.id

        # Récupérer la dernière position
        db = SessionLocal()
        try:
            db_rule = db.query(Rule).filter(Rule.id == rule_id).first()
            position = int(db_rule.last_position or 0) if db_rule else 0
        finally:
            db.close()

        # Stocker l'inode initial (si le fichier existe déjà)
        self._file_inodes.pop(rule_id, None)
        self._tails.pop(rule_id, None)
        self._seen[rule_id] = SeenLines()
        if os.path.exists(filepath):
            self._file_inodes[rule_id] = self._get_file_inode(filepath)
            self._remember_tail(rule_id, filepath, position)
            self._seen[rule_id] = await asyncio.to_thread(seen_before, filepath, position)

        # Après une réécriture : lignes de l'ancien fichier à ne pas renvoyer, jusqu'à avoir rattrapé la fin du nouveau
        # (au moins sa taille au moment de la réécriture, s'il est encore en cours d'écriture)
        known_lines: Optional[SeenLines] = None
        known_until = 0
        known_skipped = 0

        partial_since = None
        skipping = False
        last_error = None
        while self._running:
            try:
                if not os.path.exists(filepath):
                    await asyncio.sleep(POLL_SECONDS * 2)
                    continue

                file_size = os.path.getsize(filepath)
                current_inode = self._get_file_inode(filepath)
                known_inode = self._file_inodes.get(rule_id, 0)

                # Détecter recréation du fichier (inode changé = nouveau fichier)
                if known_inode != 0 and current_inode != 0 and current_inode != known_inode:
                    if self._same_start(rule_id, filepath, position):
                        # Recopié à l'identique (vu en prod : nextcloud.log remplacé chaque nuit par une copie) :
                        # repartir de zéro réalertait toutes les vieilles erreurs
                        logger.info("LogWatcher", f"Fichier {filepath} remplacé par une copie (inode {known_inode} → {current_inode}), même contenu : lecture reprise à la même position.")
                    else:
                        logger.info("LogWatcher", f"Fichier {filepath} recréé (inode {known_inode} → {current_inode}), relu depuis le début sans les lignes déjà lues.")
                        position, partial_since, skipping = 0, None, False
                        known_lines, known_until, known_skipped = self._forget_nothing(rule_id, known_lines, known_skipped, file_size)
                # Fallback : vérifier si le fichier a été tronqué
                elif file_size < position:
                    logger.info("LogWatcher", f"Fichier {filepath} tronqué, relu depuis le début sans les lignes déjà lues.")
                    position, partial_since, skipping = 0, None, False
                    known_lines, known_until, known_skipped = self._forget_nothing(rule_id, known_lines, known_skipped, file_size)

                # Mettre à jour l'inode connu
                self._file_inodes[rule_id] = current_inode

                waited = partial_since is not None and time.monotonic() - partial_since >= PARTIAL_LINE_WAIT_SECONDS
                new_lines, new_position, partial, skipping = read_lines(filepath, position, waited, skipping)
                partial_since = (partial_since if partial_since is not None and not new_lines and not waited else time.monotonic()) if partial else None
                self._seen[rule_id].add(new_lines)
                if known_lines is not None:
                    kept = [line for line in new_lines if line not in known_lines]
                    known_skipped += len(new_lines) - len(kept)
                    new_lines = kept
                    # Fin du rattrapage : tout le fichier lu, au moins jusqu'à sa taille au moment de la réécriture
                    if new_position == position and position >= known_until:
                        if known_skipped:
                            logger.info("LogWatcher", f"{filepath} : {known_skipped} ligne(s) déjà lue(s) avant la réécriture, ignorée(s).")
                        known_lines = None

                if new_position != position:
                    if new_lines:
                        logger.debug("LogWatcher", f"{filepath} — {len(new_lines)} nouvelle(s) ligne(s) détectée(s)")
                    # Mettre à jour la position
                    db = SessionLocal()
                    try:
                        db_rule = db.query(Rule).filter(Rule.id == rule_id).first()
                        if db_rule:
                            db_rule.last_position = new_position
                            if new_lines:
                                db_rule.last_line_received_at = datetime.utcnow()
                                db_rule.inactivity_notified = False
                            db.commit()
                    finally:
                        db.close()

                    # Ces lignes sont consommées : une erreur de traitement ne doit ni les renvoyer en boucle, ni bloquer la suite
                    position = new_position
                    self._remember_tail(rule_id, filepath, position)
                    if new_lines and self.on_new_lines:
                        try:
                            await self._send(rule, new_lines)
                        except Exception as e:
                            logger.error("LogWatcher", f"Traitement de {len(new_lines)} ligne(s) de {filepath} : {e}")
                last_error = None

            except Exception as e:
                # Fichier illisible : prévenir une fois, pas chaque seconde
                if str(e) != last_error:
                    logger.error("LogWatcher", f"Erreur sur {filepath}: {e}")
                    last_error = str(e)

            await asyncio.sleep(POLL_SECONDS)

    def stop(self):
        """Arrête la surveillance."""
        self._running = False
        for task in self._tasks:
            task.cancel()
