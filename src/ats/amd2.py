"""Independent, bounded analysis of the customer (RX) and operator (TX) PCM.

No telephony, database or network access. Outputs contain no audio or transcript.
"""

import json
import math
import sys
from array import array
from dataclasses import dataclass
from itertools import groupby

RATE = 8000
FRAME_MS = 40
FRAME = RATE * FRAME_MS // 1000
WINDOW_SECONDS = 20
VERSION = "2.0-r1"
# Narrowband ringback/busy tones. A single pitched vowel isn't a cadence.
_COEFFICIENTS = tuple(2 * math.cos(2 * math.pi * hz / RATE) for hz in (425, 440, 480))


def _tone(block, energy):
    # Goertzel power normalized to total AC energy.
    for coefficient in _COEFFICIENTS:
        a = b = 0.0
        for sample in block:
            a, b = sample + coefficient * a - b, a
        if 2 * (a * a + b * b - coefficient * a * b) > 0.72 * len(block) * energy:
            return True
    return False


@dataclass(frozen=True)
class Track:
    active: list[bool]
    tones: list[tuple[int, int]]
    signal: bool


def _runs(mask, minimum):
    start = 0
    for value, frames in groupby(mask):
        end = start + sum(1 for _ in frames)
        if value and end - start >= minimum:
            yield start, end
        start = end


def _track(pcm):
    samples = array("h", pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    frames = []
    for i in range(0, len(samples) - FRAME + 1, FRAME):
        block = samples[i : i + FRAME]
        total = sum(block)
        energy = max(0, sum(x * x for x in block) - total * total / FRAME)
        rms = math.sqrt(energy / FRAME)
        if rms < 100:
            frames.append((rms, False, False))
            continue
        crossings = sum((x < 0) != (y < 0) for x, y in zip(block, block[1:], strict=False))
        frames.append((rms, _tone(block, energy), 5 <= crossings <= 132))
    if not frames:
        return Track([], [], False)
    floor = sorted(f[0] for f in frames)[len(frames) // 10]
    gate = max(100, min(600, floor * 2.5))
    active = [rms >= gate and not tone and band for rms, tone, band in frames]
    # Remove sub-120 ms clicks, then bridge brief pauses within a word.
    voice = [False] * len(frames)
    last = -10
    for begin, end in _runs(active, 3):
        start = last if begin - last <= 4 else begin
        voice[start:end] = [True] * (end - start)
        last = end
    return Track(
        voice, list(_runs([f[1] for f in frames], 5)), sum(rms >= 100 for rms, _, _ in frames) >= 3
    )


def _tone_kind(tones):
    for (a, b), (c, d) in zip(tones, tones[1:], strict=False):
        if 15 <= b - a <= 40 and 65 <= c - b <= 130 and d - c >= 10:
            return "ringback"
        if 5 <= b - a <= 15 and 4 <= c - b <= 15 and 5 <= d - c <= 15:
            return "busy_tone"
    return "tone" if tones else ""


def _dialogue(customer, operator, after=0):
    # Require two distinct RX turns separated by an exclusive TX turn in
    # a short interval. Never count simultaneous activity as a reply.
    turns = [a - b for a, b in zip(customer[after:], operator[after:], strict=False)]
    position, previous, count = 0, -1000, 0
    for role, frames in groupby(turns):
        length = sum(1 for _ in frames)
        if role and length >= 5:
            if position - previous > 75:
                count = 0
            if role == (1, -1, 1)[count]:
                count += 1
                if count == 3:
                    return True
            previous = position + length
        position += length
    return False


# Phrase end time lets later dialogue override an initial IVR/assistant.
_PHRASES = {
    "voicemail": (
        "оставьте сообщение",
        "после звукового сигнала",
        "голосовая почта",
        "оставьте голосовое сообщение",
        "запишите ваше сообщение",
    ),
    "assistant": (
        "голосовой помощник",
        "виртуальный помощник",
        "помощник абонента",
        "я секретарь",
        "я передам ваше сообщение",
    ),
    "ivr": ("нажмите один", "нажмите два", "для соединения с оператором", "ваш звонок очень важен"),
    "announcement": (
        "абонент временно недоступен",
        "абонент не отвечает",
        "вызываемый абонент",
        "абонент сейчас не может",
    ),
}


def phrase_match(words):
    """Match contiguous, timed local ASR words, without persisting the text."""
    best = None
    for kind, phrases in _PHRASES.items():
        for phrase in phrases:
            tokens = phrase.split()
            for i in range(len(words) - len(tokens) + 1):
                part = words[i : i + len(tokens)]
                if (
                    [w["word"].lower().replace("ё", "е") for w in part] == tokens
                    and min(w["conf"] for w in part) >= 0.8
                    and part[-1]["end"] - part[0]["start"] <= len(tokens) * 1.2
                ):
                    end = math.ceil(part[-1]["end"] * 1000 / FRAME_MS)
                    if best is None or end > best[1]:
                        best = kind, end
    return best


def _upsample(pcm):
    """16 kHz PCM for wideband recognizers, interpolated from the 8 kHz call."""
    source = array("h", pcm)
    if sys.byteorder != "little":
        source.byteswap()
    out = array("h")
    for i, sample in enumerate(source):
        following = source[i + 1] if i + 1 < len(source) else sample
        out.extend((sample, (sample + following) // 2))
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def local_recognizer(path):
    """Optional Vosk model. Only the standalone worker imports the native runtime."""
    from vosk import KaldiRecognizer, Model, SetLogLevel

    SetLogLevel(-1)
    model = Model(path)

    def recognize(pcm):
        pcm = _upsample(pcm)
        recognizer = KaldiRecognizer(model, RATE * 2)
        recognizer.SetWords(True)
        words = []
        for i in range(0, len(pcm), 4000):
            if recognizer.AcceptWaveform(pcm[i : i + 4000]):
                words.extend(json.loads(recognizer.Result()).get("result", []))
        words.extend(json.loads(recognizer.FinalResult()).get("result", []))
        return phrase_match(words)

    return recognize


def analyze(rx, tx, recognize=None):
    """Classify a bounded prefix. Unknown is a first-class decision."""
    size = RATE * WINDOW_SECONDS * 2
    rx, tx = rx[:size], tx[:size]
    customer, operator = _track(rx), _track(tx)
    a, b = customer.active, operator.active
    duration = min(len(a), len(b))
    result = dict(
        version=VERSION,
        window_ms=duration * FRAME_MS,
        customer_ms=sum(a) * FRAME_MS,
        operator_ms=sum(b) * FRAME_MS,
        tone=_tone_kind(customer.tones),
        asr="off" if recognize is None else "enabled",
    )

    def decide(reason, label="unknown"):
        return {**result, "label": label, "reason": reason}

    if duration < 10 or abs(len(a) - len(b)) > 12:
        return decide("insufficient_audio")
    if result["tone"] and sum(a) < 5:
        return decide(result["tone"])
    if not customer.signal and not operator.signal:
        return decide("silence")
    if not customer.signal:
        return decide("operator_only" if sum(b) >= 5 else "no_customer_signal")
    if sum(a) < 5:
        return decide("unclear_signal")
    if recognize:
        try:
            match = recognize(rx)
        except Exception:
            result["asr"] = "error"
        else:
            if match:
                kind, end = match
                if _dialogue(a, b, after=end):
                    return decide("human_after_automation", "human")
                return decide(kind, "robot")
    if _dialogue(a, b):
        return decide("dialogue", "human")
    # Acoustic-only weak evidence is kept separate from phrase matches.
    # Require sustained speech across an attempted interruption.
    overlap = sum(x and y for x, y in zip(a, b, strict=False))
    if (
        sum(a) >= 125
        and 10 <= overlap <= sum(a) * 0.5
        and any(end - start >= 100 for start, end in _runs(a, 1))
    ):
        return decide("long_uninterrupted_speech", "robot")
    if not operator.signal:
        return decide("customer_only")
    if overlap >= min(sum(a), sum(b)) * 0.8 and overlap >= 5:
        return decide("overlap")
    return decide("insufficient_dialogue")
