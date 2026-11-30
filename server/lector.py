"""Lektor czytający pytania na telewizorze.

Najlepiej brzmi głos neuronowy „Marek” z czytnika Microsoft Edge (biblioteka edge-tts, potrzebny
internet). Serwer zamienia tekst na MP3, zanim telewizor o niego poprosi, i trzyma nagrania
w data/cache/tts, więc to samo pytanie syntezuje tylko raz. Bez tej biblioteki albo bez
internetu telewizor czyta pytanie polskim głosem wbudowanym w przeglądarkę.

Serwer syntezuje wyłącznie teksty, które sam podał telewizorowi (pytania i kategorie, nigdy
imiona graczy), więc adres nagrania nie przyjmuje dowolnego tekstu z zewnątrz.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from collections import OrderedDict
from pathlib import Path
from typing import Awaitable, Callable, Optional

log = logging.getLogger("teleturniej.lector")

try:
    import edge_tts
except ImportError:  # gra działa dalej, a czyta głos przeglądarki
    edge_tts = None

VOICE = "pl-PL-MarekNeural"
RATE = "+5%"
MAX_TEXT = 600
MAX_TEXTS = 400
SYNTH_TIMEOUT = 12.0
# Po nieudanej syntezie (np. brak internetu) serwer przez chwilę nie próbuje ponownie,
# a telewizor od razu czyta głosem przeglądarki.
FAIL_PAUSE = 120.0
KEY = re.compile(r"^[0-9a-f]{20}$")

Synthesizer = Callable[[str, str], Awaitable[bytes]]


async def edge_synthesize(text: str, voice: str) -> bytes:
    communicate = edge_tts.Communicate(text, voice, rate=RATE)
    chunks = []
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio" and chunk.get("data"):
            chunks.append(chunk["data"])
    return b"".join(chunks)


class Lector:
    def __init__(self, cache_dir: Optional[Path] = None, synthesize: Optional[Synthesizer] = None,
                 voice: str = VOICE):
        self.cache_dir = cache_dir
        self.voice = voice
        if synthesize is None and edge_tts is not None and cache_dir is not None:
            synthesize = edge_synthesize
        self._synthesize = synthesize if cache_dir is not None else None
        self._texts: OrderedDict[str, str] = OrderedDict()
        self._jobs: dict[str, asyncio.Task] = {}
        self._failed_at: Optional[float] = None

    @property
    def available(self) -> bool:
        if self._synthesize is None:
            return False
        return self._failed_at is None or time.monotonic() - self._failed_at > FAIL_PAUSE

    def key(self, text: str) -> str:
        return hashlib.sha1(f"{self.voice}|{text}".encode("utf-8")).hexdigest()[:20]

    def _file(self, key: str) -> Path:
        return self.cache_dir / f"{key}.mp3"

    def _cached(self, key: str) -> bool:
        return self.cache_dir is not None and self._file(key).exists()

    def item(self, text: str) -> dict:
        """Opis czytania dla telewizora: id (ten sam tekst = to samo id), tekst i adres nagrania."""
        text = " ".join(text.split())[:MAX_TEXT]
        key = self.key(text)
        src = None
        if self._cached(key) or self.available:
            self._texts[key] = text
            self._texts.move_to_end(key)
            while len(self._texts) > MAX_TEXTS:
                self._texts.popitem(last=False)
            src = f"/media/tts/{key}"
            self._prefetch(key)
        return {"id": key, "text": text, "src": src}

    def _prefetch(self, key: str) -> None:
        # Synteza trwa około sekundy, więc rusza, gdy tylko pytanie trafia na ekran.
        if key in self._jobs or self._cached(key) or not self.available:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._jobs[key] = loop.create_task(self._make(key))

    async def path(self, key: str) -> Optional[Path]:
        """Plik MP3 z nagraniem albo None, gdy telewizor ma czytać głosem przeglądarki."""
        if self.cache_dir is None or not KEY.match(key):
            return None
        if self._cached(key):
            return self._file(key)
        if key not in self._texts or not self.available:
            return None
        job = self._jobs.get(key)
        if job is None:
            job = self._jobs[key] = asyncio.ensure_future(self._make(key))
        try:
            await asyncio.shield(job)
        except Exception:
            return None
        return self._file(key) if self._cached(key) else None

    async def _make(self, key: str) -> None:
        text = self._texts.get(key)
        try:
            if not text:
                return
            data = await asyncio.wait_for(self._synthesize(text, self.voice), SYNTH_TIMEOUT)
            if not data:
                raise ValueError("pusta odpowiedź syntezatora")
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            target = self._file(key)
            partial = target.with_suffix(".part")
            partial.write_bytes(data)
            partial.replace(target)
            self._failed_at = None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Lektor niedostępny, telewizor przeczyta głosem przeglądarki: %s", exc)
            self._failed_at = time.monotonic()
        finally:
            self._jobs.pop(key, None)
