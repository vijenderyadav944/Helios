"""Voice: wake word, speech to text, text to speech."""

from helios.voice.pipeline import VoicePipeline, VoiceResult
from helios.voice.pipeline import pipeline as voice_pipeline
from helios.voice.speakable import speakable

# Exported as `voice_pipeline`, not `pipeline`: re-exporting the singleton under the
# same name as the `helios.voice.pipeline` module makes the module unreachable.
# Same convention as `model_router`, `audit_log` and `skill_registry`.
from helios.voice.stt import STT_ENGINES, Transcript, STTUnavailable, transcribe
from helios.voice.tts import TTS_ENGINES, Speech, TTSUnavailable, synthesize
from helios.voice.wake import WakeWordListener, WakeWordUnavailable

__all__ = [
    "STT_ENGINES",
    "STTUnavailable",
    "TTS_ENGINES",
    "TTSUnavailable",
    "Speech",
    "Transcript",
    "VoicePipeline",
    "VoiceResult",
    "WakeWordListener",
    "WakeWordUnavailable",
    "speakable",
    "synthesize",
    "transcribe",
    "voice_pipeline",
]
