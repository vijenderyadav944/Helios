"""Runtime configuration and secret storage.

Config lives in a plain TOML-ish JSON file the user can read and edit. Secrets never
go in it — API keys are handed to the OS credential store (Windows Credential Manager
via DPAPI, macOS Keychain, Secret Service on Linux) through `keyring`.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from platformdirs import user_data_dir
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

APP_NAME = "Helios"
KEYRING_SERVICE = "helios.providers"


def data_dir() -> Path:
    """Root of all Helios runtime state. Created on first access."""
    d = Path(user_data_dir(APP_NAME, appauthor=False))
    d.mkdir(parents=True, exist_ok=True)
    return d


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"  # loopback only; changing this exposes the daemon
    port: int = 8787
    token: str | None = None  # generated on first run, required on every request


class ProviderConfig(BaseModel):
    """A user-connected provider. `enabled` is the master switch per provider."""

    enabled: bool = False
    base_url: str | None = None  # overrides the catalog default (self-hosted endpoints)
    default_model: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)  # region, deployment, org id...


class RoutingConfig(BaseModel):
    """Which provider/model handles which class of work.

    Values are `"provider_id:model_id"`. Unset falls back to the first enabled provider
    that advertises the required capability, preferring the lowest privacy tier.
    """

    conversation: str | None = None
    reasoning: str | None = None
    code: str | None = None
    vision: str | None = None
    embedding: str | None = None
    fast: str | None = None

    max_privacy_tier: int = 2  # lower this to 0 to hard-disable all cloud traffic
    prefer_local: bool = True


class VoiceConfig(BaseModel):
    enabled: bool = True
    wake_word_enabled: bool = False  # opt-in: always-on mic is a real privacy decision
    wake_word: str = "hey_helios"
    # Measured against real speech on a real microphone: a clear "Hey Jarvis" scored
    # 0.18, 0.39 and 0.63 on three consecutive tries. At 0.6 that is one hit in three,
    # which reads as "the wake word does not work". The model peaks at 0.998 on clean
    # audio, so the gap is accent and room, not the phrase being wrong.
    wake_threshold: float = 0.35

    stt_provider: str = "faster_whisper"
    stt_model: str = "base.en"
    stt_device: str = "auto"  # auto | cpu | cuda
    # Whisper auto-detects language from the clip, and a two-second command gives it
    # almost nothing to go on — an English "Hey Jarvis" came back detected as Italian
    # at 0.18 confidence, and the transcript with it. Pinning the language removes a
    # guess that was never going to be reliable. Set to null to auto-detect again.
    stt_language: str | None = "en"

    # Windows Speech is the default because it is the one engine guaranteed to exist
    # on a fresh install — Helios can talk before you have downloaded anything. Piper
    # and Kokoro sound considerably better; switch in Settings -> Voice once installed.
    tts_provider: str = "sapi"
    tts_voice: str = "default"
    tts_speed: float = 1.0

    push_to_talk: bool = True

    # A system-wide hotkey, so Helios is reachable without finding its window first.
    # Press once and speak; it stops listening when you do.
    hotkey_enabled: bool = True
    hotkey: str = "ctrl+shift+space"
    overlay: bool = True  # the floating indicator that shows when the mic is open


class MemoryConfig(BaseModel):
    """Long-term memory lives in an Obsidian vault — a folder of markdown you own.

    Leave `vault_path` unset and Helios adopts the Obsidian vault you opened most
    recently, or creates its own folder if you do not use Obsidian.
    """

    vault_path: str | None = None
    remember_conversations: bool = True
    # Notes tagged private are only ever embedded by an on-device provider, and are
    # withheld from prompts routed to a cloud model.
    default_privacy: str = "normal"


class PermissionConfig(BaseModel):
    """Policy per level. `prompt` asks the user; `deny` blocks outright."""

    policy: dict[str, str] = Field(
        default_factory=lambda: {
            "0": "allow",
            "1": "allow",
            "2": "prompt",
            "3": "prompt",
            "4": "prompt",
        }
    )
    # Levels that can never be auto-allowed, whatever the policy map says.
    always_confirm: list[int] = Field(default_factory=lambda: [3, 4])


class Settings(BaseModel):
    server: ServerConfig = Field(default_factory=ServerConfig)
    providers: dict[str, ProviderConfig] = Field(default_factory=dict)
    routing: RoutingConfig = Field(default_factory=RoutingConfig)
    voice: VoiceConfig = Field(default_factory=VoiceConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    permissions: PermissionConfig = Field(default_factory=PermissionConfig)
    telemetry: bool = False  # stays false; there is no endpoint to send it to

    # ---- persistence -------------------------------------------------------

    @property
    def _path(self) -> Path:
        return data_dir() / "settings.json"

    @classmethod
    def load(cls) -> Settings:
        # Environment first, so a .env is in effect before anything reads a key.
        from helios import env

        if not env.loaded_files():
            env.load()

        path = data_dir() / "settings.json"
        if not path.exists():
            s = cls()
            s.save()
            return s
        try:
            # utf-8-sig, not utf-8: Notepad and PowerShell's `Out-File -Encoding utf8`
            # both prepend a BOM, and a BOM here used to send us to the defaults below —
            # which reads to the user as "all my providers disconnected themselves".
            return cls.model_validate_json(path.read_text(encoding="utf-8-sig"))
        except Exception:
            log.exception(
                "settings.json at %s is unreadable — starting from defaults. "
                "The file has not been overwritten; fix or delete it to keep your "
                "connections.",
                path,
            )
            return cls()

    def save(self) -> None:
        self._path.write_text(
            json.dumps(self.model_dump(mode="json"), indent=2), encoding="utf-8"
        )


# ---- secrets ---------------------------------------------------------------
#
# Kept apart from Settings on purpose. A key should never be serialised into
# settings.json, never logged, and never returned over the API.


def set_secret(provider_id: str, key: str) -> None:
    import keyring

    keyring.set_password(KEYRING_SERVICE, provider_id, key)


def get_secret(provider_id: str) -> str | None:
    """A key for this provider: environment first, then the OS credential store.

    Environment wins so that deleting a key from `.env` actually removes it, rather
    than falling through to a copy Helios saved into the keyring earlier.
    """
    from helios import env

    from_env = env.api_key(provider_id)
    if from_env:
        return from_env

    import keyring

    try:
        return keyring.get_password(KEYRING_SERVICE, provider_id)
    except Exception:
        log.exception("credential store unavailable for %s", provider_id)
        return None


def secret_source(provider_id: str) -> str | None:
    """Where the key came from — shown in the UI so it is clear what to edit."""
    from helios import env

    if env.api_key(provider_id):
        return "environment"
    import keyring

    try:
        if keyring.get_password(KEYRING_SERVICE, provider_id):
            return "credential store"
    except Exception:
        return None
    return None


def delete_secret(provider_id: str) -> None:
    import keyring

    try:
        keyring.delete_password(KEYRING_SERVICE, provider_id)
    except Exception:
        pass


def has_secret(provider_id: str) -> bool:
    return bool(get_secret(provider_id))


def mask(key: str | None) -> str | None:
    """Safe-to-display form. Never return a raw key over the API."""
    if not key:
        return None
    if len(key) <= 10:
        return "•" * len(key)
    return f"{key[:5]}{'•' * 8}{key[-4:]}"
