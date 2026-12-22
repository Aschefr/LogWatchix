"""
Rend au système la mémoire libérée. Sous Linux, la bibliothèque C garde pour elle celle des gros chargements (pages,
lecture d'un journal), une réserve par fil d'exécution : vu en prod le 2026-12-22, 460 Mo occupés pour 140 utiles.
"""
import asyncio
import ctypes
import sys

from app import logger

INTERVAL = 300


def trimmer():
    """malloc_trim de la glibc, ou None ailleurs (Windows, macOS, Alpine)."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        return ctypes.CDLL(None).malloc_trim
    except (OSError, AttributeError):
        return None


async def run_forever(interval: float = INTERVAL):
    trim = trimmer()
    if trim is None:
        return
    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(trim, 0)
        except Exception as e:
            logger.error("Memory", f"Mémoire non rendue au système : {e}")
