"""Reads the assistant's answers aloud with a voice that runs on this server. See ADR 0019.

The text is not sent anywhere, stored or logged, and neither is the sound.
"""

import io
import re
import threading
import wave
from array import array
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.ai.errors import VoiceUnavailableError
from app.core.config import get_settings

MAX_LENGTH = 600
_VOICE = 0
_STEPS = 8  # more sounds better and takes longer
_THREADS = 4
_PAUSE_SECONDS = 0.25
# "na" is the voice's own word for any other language.
_LANGUAGES = frozenset(
    [
        "en",
        "ko",
        "ja",
        "ar",
        "bg",
        "cs",
        "da",
        "de",
        "el",
        "es",
        "et",
        "fi",
        "fr",
        "hi",
        "hr",
        "hu",
        "id",
        "it",
        "lt",
        "lv",
        "nl",
        "pl",
        "pt",
        "ro",
        "ru",
        "sk",
        "sl",
        "sv",
        "tr",
        "uk",
        "vi",
    ]
)
_JAPANESE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")


class Voice:
    """The model, loaded the first time that something is read."""

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._engine: Any = None
        # One sentence at a time: each one already uses every core.
        self._lock = threading.Lock()

    def say(self, text: str, language: str) -> tuple[list[float], int]:
        """The samples, from -1 to 1, and how many there are in a second."""
        with self._lock:
            if self._engine is None:
                self._engine = self._load()
            import sherpa_onnx

            how = sherpa_onnx.GenerationConfig()
            how.sid = _VOICE
            how.num_steps = _STEPS
            how.extra = {"lang": language if language in _LANGUAGES else "na"}
            sound = self._engine.generate(text, how)
        return sound.samples, sound.sample_rate

    def _load(self) -> Any:
        names = {
            "duration_predictor": "duration_predictor.int8.onnx",
            "text_encoder": "text_encoder.int8.onnx",
            "vector_estimator": "vector_estimator.int8.onnx",
            "vocoder": "vocoder.int8.onnx",
            "tts_json": "tts.json",
            "unicode_indexer": "unicode_indexer.bin",
            "voice_style": "voice.bin",
        }
        files = {key: self._directory / name for key, name in names.items()}
        if not all(file.is_file() for file in files.values()):
            raise VoiceUnavailableError()
        import sherpa_onnx  # here, so the processes that never speak do not load it

        model = sherpa_onnx.OfflineTtsSupertonicModelConfig(
            **{key: str(file) for key, file in files.items()}
        )
        return sherpa_onnx.OfflineTts(
            sherpa_onnx.OfflineTtsConfig(
                model=sherpa_onnx.OfflineTtsModelConfig(num_threads=_THREADS, supertonic=model)
            )
        )


@lru_cache
def get_voice() -> Voice:
    return Voice(Path(get_settings().speech_model_dir))


def parse_pronunciation(text: str) -> dict[str, str]:
    """One word a line, such as "Masutá = mastaa". Raises `ValueError`."""
    sounds = {}
    for line in filter(None, map(str.strip, text.splitlines())):
        word, _, sound = (part.strip() for part in line.partition("="))
        if not word or not sound:
            raise ValueError("Write one word a line, as in: word = how it sounds")
        sounds[word.casefold()] = sound
    return sounds


def split(text: str, language: str, sounds: dict[str, str]) -> list[tuple[str, str]]:
    """What to say and in which language: what is written in Japanese is said in Japanese."""
    if not sounds:
        return [(text, language)]
    words = "|".join(re.escape(word) for word in sorted(sounds, key=len, reverse=True))
    parts = [("", language)]
    end = 0
    for match in re.finditer(rf"(?<!\w)(?:{words})(?!\w)", text, re.IGNORECASE):
        # A letter can match one that casefold() writes in another way: then it is left as it is.
        sound = sounds.get(match[0].casefold(), match[0])
        parts[-1] = (parts[-1][0] + text[end : match.start()], language)
        end = match.end()
        if _JAPANESE.search(sound):
            parts += [(sound, "ja"), ("", language)]
        else:
            parts[-1] = (parts[-1][0] + sound, language)
    parts[-1] = (parts[-1][0] + text[end:], language)
    # The mark that followed a word said apart is not the start of the next sentence.
    clean = [(part.lstrip(" .,;:!?…"), code) for part, code in parts]
    return [(part, code) for part, code in clean if re.search(r"\w", part)] or [(text, language)]


def read_aloud(voice: Voice, text: str, language: str, sounds: dict[str, str]) -> bytes:
    """A WAV file. Raises `VoiceUnavailableError`."""
    samples = array("h")
    rate = 0
    for part, code in split(text, language, sounds):
        sound, rate = voice.say(part, code)
        if samples:
            samples.extend([0] * int(_PAUSE_SECONDS * rate))
        samples.extend(int(max(-1.0, min(1.0, value)) * 32_767) for value in sound)
    file = io.BytesIO()
    with wave.open(file, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(samples.tobytes())
    return file.getvalue()
