/**
 * Voice console.
 *
 * The wake word toggle is the most consequential control in the app — it opens the
 * microphone and leaves it open — so it is stated plainly, defaults to off, and says
 * what it actually does rather than "enable Helios voice".
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { api } from '../lib/api';
import type { EngineInfo, VoiceStatus } from '../lib/types';
import './Modal.css';
import './VoiceConsole.css';

const TIER_LABEL = ['on-device', 'self-hosted', 'cloud'];

export function VoiceConsole({ onClose }: { onClose: () => void }) {
  const [voice, setVoice] = useState<VoiceStatus | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const audio = useRef<HTMLAudioElement | null>(null);

  const load = useCallback(async () => {
    setVoice(await api.voice());
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const update = async (patch: Record<string, unknown>) => {
    setBusy(true);
    setNotice(null);
    try {
      const response = await api.setVoice(patch);
      setVoice(response.voice);
      if (response.warning) setNotice(response.warning);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Could not save.');
    } finally {
      setBusy(false);
    }
  };

  const preview = async () => {
    setBusy(true);
    setNotice(null);
    try {
      const blob = await api.speak(
        'Helios online. Health nominal. I am reading this machine, and nothing has left it.',
      );
      audio.current?.pause();
      const url = URL.createObjectURL(blob);
      audio.current = new Audio(url);
      audio.current.onended = () => URL.revokeObjectURL(url);
      await audio.current.play();
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Could not synthesise speech.');
    } finally {
      setBusy(false);
    }
  };

  const saveKey = async (engineId: string, key: string) => {
    if (!key.trim()) return;
    await api.setVoiceKey(engineId, key.trim());
    await load();
  };

  if (!voice) return null;

  const sttEngines = Object.values(voice.engines.stt);
  const ttsEngines = Object.values(voice.engines.tts);
  const stt = voice.engines.stt[voice.stt.provider];
  const tts = voice.engines.tts[voice.tts.provider];

  return (
    <div className="modal-scrim" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal voice-modal" role="dialog" aria-modal="true" aria-label="Voice">
        <header className="modal-head">
          <h2 className="modal-title">Voice</h2>
          <p className="modal-sub">
            Local engines need no account and send nothing anywhere. Cloud engines are
            faster or more accurate, and send your audio to a third party.
          </p>
          <button className="modal-close" onClick={onClose}>
            Close
          </button>
        </header>

        <div className="modal-body">
          <section className="modal-section">
            <div className="modal-section-head">
              <span className="label">Listening</span>
            </div>

            <label className="voice-switch">
              <input
                type="checkbox"
                checked={voice.wakeWordEnabled}
                disabled={busy}
                onChange={(e) => update({ wake_word_enabled: e.target.checked })}
              />
              <span>
                <strong>Listen for "{voice.wakeWord.replace(/_/g, ' ')}"</strong>
                <span className="voice-switch-note">
                  Keeps the microphone open continuously, on this machine. Audio is held
                  in memory, never written to disk, and never sent anywhere until you
                  finish speaking a command.
                  {voice.engines.wake.ready ? '' : ` Unavailable: ${voice.engines.wake.reason}`}
                </span>
              </span>
            </label>

            {voice.listening ? (
              <p className="voice-live mono">
                <span className="voice-live-dot" /> Microphone open
              </p>
            ) : null}

            <p className="voice-hint">
              Push-to-talk always works without this: hold the space bar, or the mic
              button in the command bar.
            </p>
          </section>

          <section className="modal-section">
            <div className="modal-section-head">
              <span className="label">Speech to text</span>
              <span className="voice-current mono">
                {stt?.name} · {voice.stt.model}
              </span>
            </div>
            <EngineTable
              engines={sttEngines}
              current={voice.stt.provider}
              onSelect={(id) =>
                update({
                  stt_provider: id,
                  stt_model: voice.engines.stt[id]?.defaultModel ?? undefined,
                })
              }
              onKey={saveKey}
              busy={busy}
            />
            {stt?.models?.length ? (
              <label className="field voice-field">
                <span className="label">Model</span>
                <select
                  value={voice.stt.model}
                  disabled={busy}
                  onChange={(e) => update({ stt_model: e.target.value })}
                >
                  {stt.models.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
          </section>

          <section className="modal-section">
            <div className="modal-section-head">
              <span className="label">Text to speech</span>
              <span className="voice-current mono">
                {tts?.name} · {voice.tts.voice}
              </span>
            </div>
            <EngineTable
              engines={ttsEngines}
              current={voice.tts.provider}
              onSelect={(id) =>
                update({
                  tts_provider: id,
                  tts_voice: voice.engines.tts[id]?.defaultVoice ?? undefined,
                })
              }
              onKey={saveKey}
              busy={busy}
            />

            <div className="voice-row">
              {tts?.voices?.length ? (
                <label className="field voice-field">
                  <span className="label">Voice</span>
                  <select
                    value={voice.tts.voice}
                    disabled={busy}
                    onChange={(e) => update({ tts_voice: e.target.value })}
                  >
                    {tts.voices.map((v) => (
                      <option key={v} value={v}>
                        {v}
                      </option>
                    ))}
                  </select>
                </label>
              ) : null}

              <label className="field voice-field">
                <span className="label">Speed · {voice.tts.speed.toFixed(2)}×</span>
                <input
                  type="range"
                  min="0.6"
                  max="1.6"
                  step="0.05"
                  value={voice.tts.speed}
                  disabled={busy}
                  onChange={(e) => update({ tts_speed: Number(e.target.value) })}
                />
              </label>

              <button className="btn btn-primary voice-preview" onClick={preview} disabled={busy}>
                Hear it
              </button>
            </div>
          </section>

          {notice ? <p className="voice-notice mono">{notice}</p> : null}
        </div>
      </div>
    </div>
  );
}

function EngineTable({
  engines,
  current,
  onSelect,
  onKey,
  busy,
}: {
  engines: EngineInfo[];
  current: string;
  onSelect: (id: string) => void;
  onKey: (id: string, key: string) => void;
  busy: boolean;
}) {
  return (
    <ul className="voice-engines">
      {engines.map((engine) => (
        <li key={engine.id} className={`voice-engine ${engine.id === current ? 'is-current' : ''}`}>
          <button
            className="voice-engine-pick"
            onClick={() => onSelect(engine.id)}
            disabled={busy || !engine.ready}
            aria-pressed={engine.id === current}
          >
            <span className="voice-engine-name">{engine.name}</span>
            <span className={`tier tier-${engine.tier}`}>{TIER_LABEL[engine.tier]}</span>
            <span className={`voice-engine-state ${engine.ready ? 'is-ready' : ''}`}>
              {engine.reason}
            </span>
          </button>

          {!engine.ready && engine.reason === 'no API key' ? (
            <form
              className="voice-key"
              onSubmit={(e) => {
                e.preventDefault();
                const input = e.currentTarget.elements.namedItem('key') as HTMLInputElement;
                onKey(engine.id, input.value);
                input.value = '';
              }}
            >
              <input name="key" type="password" placeholder="API key" autoComplete="off" />
              <button className="btn" type="submit">
                Save
              </button>
            </form>
          ) : null}
        </li>
      ))}
    </ul>
  );
}
