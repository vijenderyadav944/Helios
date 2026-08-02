/**
 * The command bar.
 *
 * Hold the mic (or the space bar) to dictate: recording starts on press, stops on
 * release, and the transcript lands in the field for you to check before it is sent.
 * Speech going straight to execution without a look is how voice assistants earn their
 * reputation — the extra half-second is worth it.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { api } from '../lib/api';
import { Recorder } from '../lib/recorder';
import type { Helios } from '../lib/useHelios';
import './CommandBar.css';

type Mic = 'idle' | 'recording' | 'transcribing';

export function CommandBar({ helios }: { helios: Helios }) {
  const [text, setText] = useState('');
  const [mic, setMic] = useState<Mic>('idle');
  const [notice, setNotice] = useState<string | null>(null);
  const [speakReplies, setSpeakReplies] = useState(false);

  const input = useRef<HTMLInputElement>(null);
  const recorder = useRef(new Recorder());
  const { send, speak, thinking, streaming, turns, setVoice } = helios;

  const lastTurn = turns[turns.length - 1];
  const reply = streaming || (lastTurn?.role === 'assistant' ? lastTurn.text : '');

  const startRecording = useCallback(async () => {
    if (mic !== 'idle') return;
    try {
      await recorder.current.start();
      setMic('recording');
      setVoice(0.7); // the star shifts into its listening form while you hold the key
      setNotice(null);
    } catch {
      setNotice('Microphone unavailable. Check the browser permission.');
    }
  }, [mic, setVoice]);

  const stopRecording = useCallback(async () => {
    if (mic !== 'recording') return;
    setMic('transcribing');
    setVoice(0.35);
    try {
      const clip = await recorder.current.stop();
      if (!clip) {
        setMic('idle');
        return;
      }
      const result = await api.transcribe(clip);
      const heard = result.text.trim();
      if (!heard) {
        setNotice('Nothing was heard.');
        return;
      }

      // Speaking to Helios is a conversation, not a way of filling in a text box.
      // The transcript stays visible so you can see what it heard, then it answers
      // aloud. Anything risky still stops at the plan card for approval, so sending
      // straight through costs nothing in safety.
      setText(heard);
      if (result.latency > 5) {
        setNotice(
          `Heard in ${result.latency.toFixed(1)}s on ${result.model} — ` +
            `a smaller model in Voice would be quicker.`,
        );
      }

      const { spoken, reply } = await send(heard);
      setText('');
      // Speak the shortened form, not the written one — the reply on screen may be a
      // list of full file paths, which is fine to read and awful to listen to.
      await speak(spoken || reply);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Transcription failed.');
    } finally {
      setMic('idle');
    }
  }, [mic, send, speak, setVoice]);

  // Space bar as push-to-talk, but only when the field is not focused — otherwise
  // you could not type a space.
  useEffect(() => {
    const isTyping = () =>
      document.activeElement instanceof HTMLInputElement ||
      document.activeElement instanceof HTMLTextAreaElement;

    const down = (event: KeyboardEvent) => {
      if (event.code === 'Space' && !event.repeat && !isTyping()) {
        event.preventDefault();
        void startRecording();
      }
      if (event.key === '/' && !isTyping()) {
        event.preventDefault();
        input.current?.focus();
      }
    };
    const up = (event: KeyboardEvent) => {
      if (event.code === 'Space' && !isTyping()) void stopRecording();
    };

    window.addEventListener('keydown', down);
    window.addEventListener('keyup', up);
    return () => {
      window.removeEventListener('keydown', down);
      window.removeEventListener('keyup', up);
    };
  }, [startRecording, stopRecording]);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const command = text.trim();
    if (!command || thinking) return;
    setText('');
    setNotice(null);
    try {
      const { spoken, reply } = await send(command);
      // Typed commands only speak if you asked them to; spoken ones always do.
      if (speakReplies) await speak(spoken || reply);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Command failed.');
    }
  };

  return (
    <div className="cmd rise rise-4">
      {reply || thinking ? (
        <div className={`cmd-reply ${thinking ? 'is-thinking' : ''}`}>
          {thinking && !reply ? (
            <span className="cmd-thinking">
              <span className="cmd-thinking-dot" />
              Thinking
            </span>
          ) : (
            <p>{reply}</p>
          )}
        </div>
      ) : null}

      {notice ? <p className="cmd-notice mono">{notice}</p> : null}

      <form className="cmd-bar panel" onSubmit={submit}>
        <span className="cmd-sigil" aria-hidden="true">
          ⌁
        </span>

        <input
          ref={input}
          className="cmd-input"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={
            mic === 'recording'
              ? 'Listening…'
              : mic === 'transcribing'
                ? 'Transcribing…'
                : 'Speak or type a command'
          }
          aria-label="Command"
          autoComplete="off"
          spellCheck={false}
        />

        <button
          type="button"
          className={`cmd-mic cmd-mic-${mic}`}
          onPointerDown={startRecording}
          onPointerUp={stopRecording}
          onPointerLeave={() => mic === 'recording' && stopRecording()}
          aria-label="Hold to speak"
          title="Hold to speak — or hold the space bar"
        >
          {mic === 'transcribing' ? '◌' : '◍'}
        </button>

        <button
          type="button"
          className={`cmd-toggle ${speakReplies ? 'is-on' : ''}`}
          onClick={() => setSpeakReplies((v) => !v)}
          aria-pressed={speakReplies}
          title={speakReplies ? 'Replies are spoken aloud' : 'Replies are silent'}
        >
          <span className="label">Speak</span>
        </button>

        <button type="submit" className="cmd-send" disabled={!text.trim() || thinking}>
          <span className="label">Send</span>
        </button>
      </form>

      <p className="cmd-hint label">
        Hold space to dictate · / to focus
      </p>
    </div>
  );
}
