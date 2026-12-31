"""Speech sources. Every source is an async iterator of ASREvent: the cumulative text of the
current utterance, plus a `final` flag when the utterance ends (a pause)."""
from __future__ import annotations

import asyncio
import math
import queue
import re
import threading
import time
import wave
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, Iterator

import numpy as np

SR = 16000
CHUNK_S = 0.16


@dataclass
class ASREvent:
    text: str
    final: bool = False
    pause_before: tuple[int, ...] = ()  # indices in text.split(), not recognizer tokens


# ---------------------------------------------------------------- text replay (no audio)
class ReplaySource:
    """Plays a text file as if it were being recognized live: words appear at `wpm`, in bursts
    every `update_ms` (the 560 ms Nemotron chunk). Blank lines are pauses."""

    def __init__(self, text: str, wpm: float = 150, update_ms: int = 560, speed: float = 1.0,
                 pause_s: float = 1.3):
        self.paragraphs = [p.split() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
        self.wpm, self.update_s, self.speed, self.pause_s = wpm, update_ms / 1000, speed, pause_s

    async def events(self) -> AsyncIterator[ASREvent]:
        per_update = self.wpm / 60 * self.update_s
        for words in self.paragraphs:
            shown, acc = 0, 0.0
            while shown < len(words):
                await asyncio.sleep(self.update_s / self.speed)
                acc += per_update
                n = int(acc)
                acc -= n
                if n:
                    shown = min(len(words), shown + n)
                    yield ASREvent(" ".join(words[:shown]))
            await asyncio.sleep(self.pause_s / self.speed)
            yield ASREvent(" ".join(words), final=True)


# ---------------------------------------------------------------- recognizer
def _pick(d: Path, stem: str) -> str:
    c = sorted(d.glob(f"{stem}*.onnx"), key=lambda p: ("int8" not in p.name, p.name))
    if not c:
        raise FileNotFoundError(f"no {stem}*.onnx in {d}")
    return str(c[0])


class _Energy:
    """One activity flag per 20 ms, on the recognizer clock. Never retain PCM."""
    frame = SR // 50

    def __init__(self, priming_samples: int):
        self.active: deque[bool | None] = deque(maxlen=60 * 50)
        self.frames = priming_samples // self.frame
        self.count = 0
        self.power = 0.0

    def add(self, pcm: np.ndarray) -> None:
        # Carry only the sum of squares across arbitrary input chunk boundaries.
        while len(pcm):
            part = pcm[:self.frame - self.count]
            self.power += float(np.dot(part, part))
            self.count += len(part)
            pcm = pcm[len(part):]
            if self.count == self.frame:
                valid = math.isfinite(self.power)
                self.active.append(self.power > self.frame * 0.005 ** 2 if valid else None)
                self.frames += 1
                self.count = 0
                self.power = 0.0

    def gaps(self):
        # Require activity on both sides of >= 400 ms of uninterrupted quiet.
        last = None
        for i, active in enumerate(self.active, self.frames - len(self.active)):
            if active is None:
                last = None
            elif active:
                if last is not None and i - last > 20:
                    yield (last + 1) / 50, i / 50
                last = i


class SherpaEngine:
    """Nemotron Speech Streaming (cache-aware FastConformer RNN-T) exported to ONNX, run with
    sherpa-onnx. CPU by default; works on macOS (Intel/Apple Silicon), Windows and Linux."""

    def __init__(self, model_dir: str | Path, threads: int = 2, provider: str = "cpu"):
        import sherpa_onnx

        d = Path(model_dir)
        if not d.exists():
            raise FileNotFoundError(
                f"ASR model not found at {d}. Run: python -m cue.tools get-model")
        self.rec = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(d / "tokens.txt"), encoder=_pick(d, "encoder"), decoder=_pick(d, "decoder"),
            joiner=_pick(d, "joiner"), num_threads=threads, sample_rate=SR, feature_dim=128,
            decoding_method="greedy_search", provider=provider,
        )
        self.reset()

    def _text(self) -> str:
        r = self.rec.get_result(self.stream)
        return (r if isinstance(r, str) else getattr(r, "text", "")).strip()

    def accept(self, pcm: np.ndarray) -> str:
        self.energy.add(pcm)
        self.stream.accept_waveform(SR, pcm)
        while self.rec.is_ready(self.stream):
            self.rec.decode_stream(self.stream)
        return self._text()

    def flush(self) -> str:
        self.stream.accept_waveform(SR, np.zeros(int(0.8 * SR), dtype=np.float32))
        self.stream.input_finished()
        while self.rec.is_ready(self.stream):
            self.rec.decode_stream(self.stream)
        return self._text()

    def reset(self) -> None:
        """Start again, with a little silence: without it the first word is often lost."""
        self.stream = self.rec.create_stream()
        prime = np.zeros(int(0.6 * SR), dtype=np.float32)
        self.energy = _Energy(len(prime))
        self.stream.accept_waveform(SR, prime)

    def pauses(self, full: str, first: int, stop: int) -> tuple[int, ...]:
        """Match SentencePiece word starts to real speech resumptions, never flush padding."""
        try:
            gaps = iter(self.energy.gaps())
            gap = next(gaps, None)
            if gap is None:
                return ()
            pieces = self.rec.tokens(self.stream)
            times = self.rec.timestamps(self.stream)
            if len(pieces) != len(times) or not all(pieces):
                return ()
            previous = 0.0
            for timestamp in times:
                if not previous <= timestamp <= (self.energy.frames + 1) / 50:
                    return ()
                previous = timestamp
            if list(pieces) == full.split():
                pieces = [" " + piece for piece in pieces]
            offsets = []
            pos = 0
            for piece in pieces:
                offsets.append(pos)
                pos += len(piece)
            decoded = "".join(pieces).replace("▁", " ")
            words = list(re.finditer(r"\S+", decoded))
            if [w.group() for w in words] != full.split():
                return ()
            found = []
            for index in range(max(1, first), min(stop, len(words))):
                prev = times[bisect_right(offsets, words[index - 1].end() - 1) - 1]
                onset = times[bisect_right(offsets, words[index].start()) - 1]
                while gap and (gap[0] < prev or onset - gap[1] > 0.20):
                    gap = next(gaps, None)
                if gap is None:
                    break
                if abs(onset - gap[1]) <= 0.20:
                    found.append(index - first)
            return tuple(found)
        except Exception:  # Optional recognizer metadata must never interrupt speech or leak text.
            return ()


# ---------------------------------------------------------------- audio inputs
def read_wav(path: str | Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        sr, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw != 2:
        raise ValueError("wav must be 16-bit PCM")
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if sr != SR:
        n = int(len(x) * SR / sr)
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)
    return x


def wav_chunks(path: str | Path, pace: bool) -> Iterator[np.ndarray]:
    x = read_wav(path)
    step = int(CHUNK_S * SR)
    t0 = time.monotonic()
    for i in range(0, len(x), step):
        if pace:
            delay = t0 + i / SR - time.monotonic()
            if delay > 0:
                time.sleep(delay)
        yield x[i:i + step]


def find_device(spec: str):
    if spec == "":
        return None
    if spec.isdigit():
        return int(spec)
    import sounddevice as sd
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and spec.lower() in d["name"].lower():
            return i
    raise ValueError(f"no input device matching {spec!r}; run: python -m cue.tools devices")


def mic_chunks(device: str, stop: threading.Event) -> Iterator[np.ndarray]:
    import sounddevice as sd

    q: queue.Queue[np.ndarray] = queue.Queue(maxsize=200)

    def cb(indata, frames, t, status):  # runs on the audio thread
        if status:
            print(f"[mic] {status}")
        try:
            q.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    with sd.InputStream(samplerate=SR, channels=1, dtype="float32",
                        blocksize=int(CHUNK_S * SR), device=find_device(device), callback=cb):
        while not stop.is_set():
            try:
                yield q.get(timeout=0.5)
            except queue.Empty:
                continue


# ---------------------------------------------------------------- audio from the desktop shell
class PcmFeed:
    """Frames of 16 kHz mono float32 audio pushed by the desktop shell (WebSocket /audio) and read
    by the recognizer thread. Bounded: when the recognizer falls behind, the oldest audio goes."""

    def __init__(self, maxlen: int = 600):
        self._q: deque[np.ndarray] = deque(maxlen=maxlen)
        self._cv = threading.Condition()

    def put(self, frame: np.ndarray) -> None:
        with self._cv:
            self._q.append(frame)
            self._cv.notify()

    def get(self, timeout: float) -> np.ndarray | None:
        with self._cv:
            if not self._q:
                self._cv.wait(timeout)
            return self._q.popleft() if self._q else None

    def clear(self) -> None:
        with self._cv:
            self._q.clear()


def pcm_chunks(feed: PcmFeed, stop: threading.Event) -> Iterator[np.ndarray]:
    while not stop.is_set():
        frame = feed.get(timeout=0.2)
        if frame is not None and not stop.is_set():
            yield frame


# ---------------------------------------------------------------- audio -> events
class AudioASRSource:
    """Runs the recognizer on a worker thread and hands events to the event loop. Utterances end
    after `endpoint_ms` of audio without new words, or after `max_utterance_s`. They are cut out of one
    running recognition: a restart in the middle of speech loses the words the recognizer has heard but not
    yet reported, so it happens only in a pause, once in `restart_s`, to keep the text short."""

    def __init__(self, engine: SherpaEngine, chunks_factory, endpoint_ms: int = 1200,
                 max_utterance_s: float = 30, restart_s: float = 600):
        self.engine = engine
        self.chunks_factory = chunks_factory      # callable(stop_event) -> iterator of chunks
        self.endpoint_s = endpoint_ms / 1000
        self.max_utt_s, self.restart_s = max_utterance_s, restart_s
        self.stop = threading.Event()
        self.rtf: float | None = None

    def _worker(self, loop: asyncio.AbstractEventLoop, q: asyncio.Queue) -> None:
        put = lambda ev: loop.call_soon_threadsafe(q.put_nowait, ev)
        audio_t = 0.0          # seconds of audio consumed (clock that is valid for files too)
        last_change = utt_start = started = 0.0
        full = ""              # everything since the recognizer started
        used = 0               # how much of it belongs to utterances that ended
        last_text = ""
        busy = 0.0

        def emit(text, final=False):
            timing = getattr(self.engine, "pauses", None)
            pauses = ()
            if timing and (not used or used < len(full) and full[used].isspace()):
                first = len(full[:used].split())
                stop = first + len(text.split())
                pauses = timing(full, first, stop)
            put(ASREvent(text, final, pauses))

        try:
            for chunk in self.chunks_factory(self.stop):
                if self.stop.is_set():
                    break
                t = time.perf_counter()
                full = self.engine.accept(chunk)
                text = full[used:].strip()
                busy += time.perf_counter() - t
                audio_t += len(chunk) / SR
                if text != last_text:
                    if not last_text:
                        utt_start = audio_t
                    last_text, last_change = text, audio_t
                    emit(text)
                quiet = audio_t - last_change
                if last_text and quiet >= self.endpoint_s:
                    emit(last_text, final=True)
                    last_text, used = "", len(full)
                    if audio_t - started >= self.restart_s:
                        self.engine.reset()
                        full, used, started = "", 0, audio_t
                elif " " in last_text and audio_t - utt_start >= self.max_utt_s:
                    end = full.rindex(" ")          # the last word may still be growing: it starts the next one
                    emit(full[used:end].strip(), final=True)
                    used, utt_start, last_text = end, audio_t, full[end:].strip()
                    emit(last_text)
                if audio_t > 0:
                    self.rtf = busy / audio_t
            if last_text or not self.stop.is_set():
                full = self.engine.flush()
                final = full[used:].strip()
                if final:
                    emit(final, final=True)
                self.engine.reset()
        except Exception as e:  # surface errors instead of dying silently
            print(f"[asr] worker error: {e!r}")
        finally:
            put(None)

    async def events(self) -> AsyncIterator[ASREvent]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue()
        th = threading.Thread(target=self._worker, args=(loop, q), daemon=True)
        th.start()
        try:
            while True:
                ev = await q.get()
                if ev is None:
                    break
                yield ev
        finally:
            self.stop.set()
