/**
 * Live connection to the daemon.
 *
 * Holds the state snapshot and folds the event stream into the shapes the HUD renders:
 * alerts become sunspots, agent work becomes prominences, and everything worth
 * remembering lands on the day's arc.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { api } from './api';
import type {
  AgentSnapshot,
  Alert,
  BusEvent,
  EclipticEvent,
  Flare,
  PendingQuestion,
  PermissionPrompt,
  Plan,
  PlanStep,
  Spot,
  StateSnapshot,
  TurnEntry,
} from './types';

const RECONNECT_MS = 1500;
const MAX_FLARES = 14;
const MAX_TURNS = 60;
const MAX_ARC_EVENTS = 120;

type Connection = 'connecting' | 'live' | 'lost';

let counter = 0;
const uid = () => `${Date.now().toString(36)}-${(counter++).toString(36)}`;

export function useHelios() {
  const [connection, setConnection] = useState<Connection>('connecting');
  const [snapshot, setSnapshot] = useState<StateSnapshot | null>(null);
  const [flares, setFlares] = useState<Flare[]>([]);
  const [turns, setTurns] = useState<TurnEntry[]>([]);
  const [streaming, setStreaming] = useState('');
  const [arc, setArc] = useState<EclipticEvent[]>([]);
  const [prompts, setPrompts] = useState<PermissionPrompt[]>([]);
  const [questions, setQuestions] = useState<PendingQuestion[]>([]);
  const [plan, setPlan] = useState<Plan | null>(null);
  const [pulse, setPulse] = useState(0);
  const [voice, setVoice] = useState(0);
  const [working, setWorking] = useState<string | null>(null);
  const [thinking, setThinking] = useState(false);

  const socket = useRef<WebSocket | null>(null);
  const retry = useRef<number | null>(null);
  const streamBuffer = useRef('');
  const focusTimer = useRef<number | null>(null);
  const speaker = useRef<HTMLAudioElement | null>(null);

  const sectorOf = useCallback(
    (agentId: string) => snapshot?.agents.find((a) => a.id === agentId)?.sector ?? 0,
    [snapshot],
  );

  const addFlare = useCallback(
    (sector: number, tone: Flare['tone'] = 'normal') => {
      const flare: Flare = { id: uid(), sector, duration: 2.4, tone };
      setFlares((prev) => [...prev, flare].slice(-MAX_FLARES));
      window.setTimeout(
        () => setFlares((prev) => prev.filter((f) => f.id !== flare.id)),
        flare.duration * 1000 + 200,
      );
    },
    [],
  );

  const markArc = useCallback((label: string, tone: EclipticEvent['tone']) => {
    setArc((prev) => [...prev, { id: uid(), ts: Date.now() / 1000, tone, label }].slice(-MAX_ARC_EVENTS));
  }, []);

  const flash = useCallback(() => {
    setPulse(1);
    window.setTimeout(() => setPulse(0), 220);
  }, []);

  // ---- event folding ----------------------------------------------------

  const handle = useCallback(
    (event: BusEvent) => {
      const p = event.payload as Record<string, never> & Record<string, unknown>;

      switch (event.topic) {
        case 'hello': {
          const state = p as unknown as StateSnapshot;
          setSnapshot(state);
          setPrompts(state.permissions?.pending ?? []);
          setQuestions(state.questions ?? []);
          break;
        }

        case 'agent.health.reading':
          // Deliberately does not touch `alerts`. This event carries the Health
          // Agent's own alerts only, and it arrives every couple of seconds — using it
          // as the alert list would wipe every other agent's findings on each tick.
          setSnapshot((prev) =>
            prev
              ? { ...prev, health: p as never, score: (p.score as number) ?? prev.score }
              : prev,
          );
          break;

        case 'agent.state':
          setSnapshot((prev) =>
            prev
              ? {
                  ...prev,
                  agents: prev.agents.map((a) =>
                    a.id === p.agent
                      ? { ...a, state: p.state as AgentSnapshot['state'], error: (p.error as string) ?? null }
                      : a,
                  ),
                }
              : prev,
          );
          break;

        case 'agent.working': {
          addFlare((p.sector as number) ?? sectorOf(p.agent as string));
          // Whoever last said they were working is what the orrery flies to. Held
          // briefly after the work ends so the camera does not snap away mid-arrival.
          const agent = p.agent as string;
          setWorking(agent);
          if (focusTimer.current) window.clearTimeout(focusTimer.current);
          focusTimer.current = window.setTimeout(
            () => setWorking((current) => (current === agent ? null : current)),
            6000,
          );
          break;
        }

        case 'action.started':
          addFlare(sectorOf(p.actor as string), (p.level as number) >= 3 ? 'danger' : 'normal');
          break;

        case 'action.completed':
          flash();
          markArc(p.summary as string, (p.level as number) >= 3 ? 'danger' : 'normal');
          break;

        case 'action.failed':
          markArc(`Failed: ${p.capability as string}`, 'danger');
          break;

        case 'alert.raised': {
          // Alerts are event-sourced from here, whichever agent raised them.
          const alert = p as unknown as Alert;
          setSnapshot((prev) =>
            prev && !prev.alerts.some((a) => a.id === alert.id)
              ? { ...prev, alerts: [...prev.alerts, alert] }
              : prev,
          );
          markArc(alert.title, alert.severity === 'critical' ? 'danger' : 'normal');
          break;
        }

        case 'alert.cleared':
          setSnapshot((prev) =>
            prev ? { ...prev, alerts: prev.alerts.filter((a) => a.id !== p.id) } : prev,
          );
          break;

        case 'permission.prompt':
          setPrompts((prev) => [...prev, p as unknown as PermissionPrompt]);
          break;

        case 'question.asked':
          setQuestions((prev) => [...prev, p as unknown as PendingQuestion]);
          break;

        case 'question.answered':
        case 'question.expired':
          setQuestions((prev) => prev.filter((q) => q.id !== p.id));
          break;

        case 'plan.proposed':
        case 'plan.approval':
        case 'plan.started':
          setPlan(p as unknown as Plan);
          setThinking(false);
          break;

        case 'plan.step': {
          // Only the step changed; patch it in rather than replacing the plan, so
          // the approval state and the rest of the list stay put.
          const step = p.step as unknown as PlanStep;
          setPlan((prev) =>
            prev && prev.id === p.planId
              ? { ...prev, steps: prev.steps.map((s) => (s.id === step.id ? step : s)) }
              : prev,
          );
          if (step.status === 'running') markArc(step.summary, step.level >= 3 ? 'danger' : 'normal');
          break;
        }

        case 'plan.finished':
          setPlan(p as unknown as Plan);
          markArc(`Plan ${(p as unknown as Plan).status}`, 'normal');
          // Leave the finished plan up briefly so the outcome is readable.
          window.setTimeout(() => setPlan((prev) => (prev?.id === p.id ? null : prev)), 9000);
          break;

        case 'plan.expired':
          setPlan(null);
          break;

        case 'permission.expired':
        case 'permission.denied':
          setPrompts((prev) => prev.filter((x) => x.requestId !== p.requestId));
          break;

        case 'model.routed':
          setThinking(true);
          addFlare(sectorOf('orchestrator'), 'think');
          break;

        case 'conversation.turn': {
          const role = p.role as 'user' | 'assistant';
          if (role === 'assistant') {
            streamBuffer.current = '';
            setStreaming('');
            setThinking(false);
          }
          setTurns((prev) =>
            [
              ...prev,
              {
                id: event.id,
                role,
                text: p.text as string,
                error: Boolean(p.error),
                ts: event.ts,
              },
            ].slice(-MAX_TURNS),
          );
          markArc(role === 'user' ? 'You spoke' : 'Helios answered', 'think');
          break;
        }

        case 'conversation.delta':
          streamBuffer.current += p.text as string;
          setStreaming(streamBuffer.current);
          break;

        case 'conversation.error':
          setThinking(false);
          break;

        case 'voice.transcript':
          markArc('Voice transcript', 'think');
          break;

        // The star shifts into its speaking form while Helios talks or listens: it
        // brightens, steadies and takes on a trace of the thinking colour, so it is
        // obvious across the room whether the microphone is open.
        case 'voice.speaking': {
          setVoice(1);
          const words = String((p.text as string) ?? '').split(/\s+/).length;
          window.setTimeout(() => setVoice(0), Math.max(1800, words * 340));
          break;
        }

        case 'voice.listening':
          setVoice(p.active ? 0.55 : 0);
          break;

        case 'voice.wake':
          setVoice(0.85);
          break;

        case 'voice.empty':
          setVoice(0);
          break;

        case 'provider.connected':
        case 'provider.disconnected':
        case 'routing.changed':
          api.state().then(setSnapshot).catch(() => undefined);
          break;

        default:
          break;
      }
    },
    [addFlare, flash, markArc, sectorOf],
  );

  const handler = useRef(handle);
  handler.current = handle;

  // ---- socket -----------------------------------------------------------

  useEffect(() => {
    let disposed = false;

    const connect = () => {
      if (disposed) return;
      const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
      const ws = new WebSocket(`${proto}://${window.location.host}/ws`);
      socket.current = ws;

      ws.onopen = () => setConnection('live');
      ws.onmessage = (message) => {
        try {
          handler.current(JSON.parse(message.data) as BusEvent);
        } catch {
          /* a malformed frame must not take the HUD down */
        }
      };
      ws.onclose = () => {
        setConnection('lost');
        if (!disposed) retry.current = window.setTimeout(connect, RECONNECT_MS);
      };
      ws.onerror = () => ws.close();
    };

    api.state().then(setSnapshot).catch(() => undefined);
    connect();

    return () => {
      disposed = true;
      if (retry.current) window.clearTimeout(retry.current);
      socket.current?.close();
    };
  }, []);

  // ---- derived ----------------------------------------------------------

  const spots = useMemo<Spot[]>(() => {
    if (!snapshot) return [];
    return snapshot.alerts.map((alert) => ({
      id: alert.id,
      sector: snapshot.agents.find((a) => a.id === alert.agent)?.sector ?? 0.5,
      severity: alert.severity,
    }));
  }, [snapshot]);

  const health = snapshot?.score != null ? snapshot.score / 100 : 1;
  const cpu =
    snapshot && 'cpu' in snapshot.health ? snapshot.health.cpu.percent / 100 : 0;

  const send = useCallback(
    async (text: string): Promise<{ reply: string; spoken: string }> => {
      setThinking(true);
      try {
        return await api.command(text);
      } finally {
        setThinking(false);
      }
    },
    [],
  );

  /**
   * Speak a reply aloud, here in the browser.
   *
   * Playback has to happen on the client. The daemon can synthesise audio but it has
   * no speakers of its own to send it to — and once devices are paired, "which machine
   * should this come out of?" is a question only the client can answer.
   */
  const speak = useCallback(async (text: string) => {
    if (!text.trim()) return;
    try {
      const blob = await api.speak(text);
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      speaker.current?.pause();
      speaker.current = audio;

      setVoice(1);
      audio.onended = () => {
        URL.revokeObjectURL(url);
        setVoice(0);
      };
      audio.onerror = () => {
        URL.revokeObjectURL(url);
        setVoice(0);
      };
      await audio.play();
    } catch {
      setVoice(0);
    }
  }, []);

  const resolvePrompt = useCallback(async (requestId: string, approved: boolean) => {
    setPrompts((prev) => prev.filter((p) => p.requestId !== requestId));
    await api.resolvePermission(requestId, approved);
  }, []);

  const answerQuestion = useCallback(async (questionId: string, answer: string) => {
    setQuestions((prev) => prev.filter((q) => q.id !== questionId));
    await api.answerQuestion(questionId, answer);
  }, []);

  const decidePlan = useCallback(async (planId: string, approved: boolean) => {
    setPlan((prev) =>
      prev && prev.id === planId ? { ...prev, approved, status: approved ? 'running' : 'declined' } : prev,
    );
    await api.decidePlan(planId, approved);
  }, []);

  const refresh = useCallback(async () => {
    setSnapshot(await api.state());
  }, []);

  return {
    connection,
    snapshot,
    agents: snapshot?.agents ?? [],
    alerts: snapshot?.alerts ?? [],
    health,
    cpu,
    score: snapshot?.score ?? null,
    spots,
    flares,
    pulse,
    voice,
    setVoice,
    working,
    turns,
    streaming,
    thinking,
    arc,
    prompts,
    questions,
    plan,
    send,
    speak,
    answerQuestion,
    resolvePrompt,
    decidePlan,
    refresh,
  };
}

export type Helios = ReturnType<typeof useHelios>;
