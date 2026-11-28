"""Speech for any supported language: Sarvam when a key is set, local eSpeak NG otherwise.
Each eSpeak conversion runs in its own process (eSpeak has global state)."""

import ctypes as C
import io
import subprocess
import sys
import wave
from pathlib import Path

from . import language, sarvam

ASSETS = Path(__file__).parent / "static"
LANGUAGES = {code: f"{code}-IN" for code in language.SUPPORTED}
ESPEAK_VOICE = {"od": "or"}  # eSpeak calls Odia "or"


def guess_language(text: str) -> str:
    """Full language code by script, defaulting to Hindi when there are no letters."""
    return LANGUAGES[language.guess_language(text) or "hi"]


def language_code(text: str, lang: str | None = None) -> str:
    return LANGUAGES.get(language.short(lang)) or guess_language(text)


def audio_for(text: str, lang: str | None = None) -> bytes:
    """Sarvam when a key is set; local eSpeak NG when it is not, or when Sarvam fails."""
    code = language_code(text, lang)
    if sarvam.enabled():
        try:
            return sarvam.synthesize(text, code)
        except sarvam.SarvamError:
            pass
    return local_audio(text, code)


def local_audio(text: str, code: str = "hi-IN") -> bytes:
    result = subprocess.run(
        [sys.executable, "-m", "app.voice", ESPEAK_VOICE.get(code[:2], code[:2])],
        input=text.encode(),
        capture_output=True,
        timeout=20,
        check=True,
    )
    return result.stdout


def synthesize(text, voice="hi"):
    import espeakng_loader as loader

    lib = C.CDLL(loader.get_library_path())
    rate = lib.espeak_Initialize(
        2, 0, str(Path(loader.get_data_path()).parent).encode(), 0
    )
    if rate <= 0 or lib.espeak_SetVoiceByName(voice.encode()) != 0:
        raise RuntimeError("Hindi voice unavailable")
    blocks = []
    callback_type = C.CFUNCTYPE(C.c_int, C.POINTER(C.c_short), C.c_int, C.c_void_p)

    @callback_type
    def collect(samples, count, events):
        if samples and count:
            blocks.append(C.string_at(samples, count * 2))
        return 0

    lib.espeak_SetSynthCallback(collect)
    lib.espeak_SetParameter(1, 145, 0)
    payload = text.encode("utf-8") + b"\x00"
    if (
        lib.espeak_Synth(payload, len(payload), 0, 1, 0, 1, None, None) != 0
        or not blocks
    ):
        raise RuntimeError("Unable to render speech")
    result = io.BytesIO()
    with wave.open(result, "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", ""))
        out.writeframes(b"".join(blocks))
    return result.getvalue()


if __name__ == "__main__":
    sys.stdout.buffer.write(
        synthesize(sys.stdin.buffer.read().decode(), sys.argv[1] if len(sys.argv) > 1 else "hi")
    )
