/**
 * REST client for the local daemon.
 *
 * Requests go through the Vite dev proxy (or the Tauri shell in production), which
 * injects the auth token. Nothing here handles the token — the browser must never
 * hold it, or any page you visit could drive your machine through 127.0.0.1.
 */

import type {
  MemoryHit,
  MemoryStatus,
  PermissionPrompt,
  Plan,
  ProviderInfo,
  SkillInfo,
  StateSnapshot,
  VoiceStatus,
} from './types';

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: {
      ...(init?.body && !(init.body instanceof Blob) ? { 'Content-Type': 'application/json' } : {}),
      ...init?.headers,
    },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail ?? detail;
    } catch {
      /* response had no JSON body */
    }
    throw new ApiError(detail, res.status);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

const json = (body: unknown) => JSON.stringify(body);

export const api = {
  state: () => request<StateSnapshot>('/api/state'),

  command: (text: string, speak = false) =>
    request<{ reply: string; spoken: string }>('/api/command', {
      method: 'POST',
      body: json({ text, speak }),
    }),

  // ---- providers ----
  providers: () => request<{ providers: ProviderInfo[] }>('/api/providers'),

  connect: (
    id: string,
    body: {
      api_key?: string;
      base_url?: string;
      default_model?: string;
      extra?: Record<string, string>;
      enabled?: boolean;
    },
  ) =>
    request<{ ok: boolean; detail: string }>(`/api/providers/${id}`, {
      method: 'POST',
      body: json(body),
    }),

  disconnect: (id: string) =>
    request<{ ok: boolean }>(`/api/providers/${id}`, { method: 'DELETE' }),

  testProvider: (id: string) =>
    request<{ ok: boolean; detail: string }>(`/api/providers/${id}/test`, { method: 'POST' }),

  models: (id: string, refresh = false) =>
    request<{ models: { id: string; name: string | null; context: number | null }[] }>(
      `/api/providers/${id}/models${refresh ? '?refresh=true' : ''}`,
    ),

  routing: () =>
    request<{
      config: Record<string, unknown>;
      resolved: Record<string, { provider?: string; model?: string; tier?: number; reason?: string; error?: string }>;
    }>('/api/routing'),

  setRouting: (body: Record<string, unknown>) =>
    request<{ ok: boolean }>('/api/routing', { method: 'PUT', body: json(body) }),

  // ---- voice ----
  voice: () => request<VoiceStatus>('/api/voice'),

  setVoice: (body: Record<string, unknown>) =>
    request<{ ok: boolean; warning?: string; voice: VoiceStatus }>('/api/voice', {
      method: 'PUT',
      body: json(body),
    }),

  setVoiceKey: (engine_id: string, api_key: string) =>
    request<{ ok: boolean }>('/api/voice/key', {
      method: 'POST',
      body: json({ engine_id, api_key }),
    }),

  transcribe: async (audio: Blob) => {
    // A local model on CPU can legitimately take a while, but the UI must never be
    // left sitting on "transcribing" forever if the backend wedges — so the request
    // gets its own deadline, slightly longer than the daemon's own.
    const abort = new AbortController();
    const deadline = window.setTimeout(() => abort.abort(), 140_000);

    let res: Response;
    try {
      res = await fetch('/api/voice/transcribe', {
        method: 'POST',
        headers: { 'Content-Type': 'application/octet-stream' },
        body: audio,
        signal: abort.signal,
      });
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        throw new ApiError('Transcription timed out. Try a smaller model in Voice.', 504);
      }
      throw new ApiError('Could not reach the Helios core.', 0);
    } finally {
      window.clearTimeout(deadline);
    }

    if (!res.ok) {
      const body = await res.json().catch(() => ({ detail: res.statusText }));
      throw new ApiError(body.detail ?? res.statusText, res.status);
    }
    return res.json() as Promise<{
      text: string;
      engine: string;
      model: string;
      latency: number;
    }>;
  },

  speak: async (text: string) => {
    const res = await fetch('/api/voice/speak', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: json({ text }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({ detail: res.statusText }));
      throw new ApiError(body.detail ?? res.statusText, res.status);
    }
    return res.blob();
  },

  // ---- plans ----
  skills: () => request<{ skills: SkillInfo[] }>('/api/skills'),

  plans: (limit = 10) => request<{ plans: Plan[] }>(`/api/plans?limit=${limit}`),

  decidePlan: (planId: string, approved: boolean) =>
    request<{ ok: boolean }>(`/api/plans/${planId}`, {
      method: 'POST',
      body: json({ approved }),
    }),

  // ---- memory ----
  memory: () => request<MemoryStatus>('/api/memory'),

  searchMemory: (query: string, limit = 8) =>
    request<{ hits: MemoryHit[] }>(
      `/api/memory/search?q=${encodeURIComponent(query)}&limit=${limit}`,
    ),

  remember: (body: {
    title: string;
    body: string;
    type?: string;
    privacy?: string;
    tags?: string[];
    append?: boolean;
  }) => request<{ ok: boolean }>('/api/memory', { method: 'POST', body: json(body) }),

  setVault: (vault_path: string) =>
    request<{ ok: boolean }>('/api/memory/vault', {
      method: 'PUT',
      body: json({ vault_path }),
    }),

  // ---- permissions ----
  permissions: () =>
    request<{
      policy: Record<string, string>;
      alwaysConfirm: number[];
      pending: PermissionPrompt[];
      levels: {
        level: number;
        label: string;
        capabilities: { id: string; summary: string; reversible: boolean }[];
      }[];
    }>('/api/permissions'),

  answerQuestion: (questionId: string, answer: string) =>
    request<{ ok: boolean }>(`/api/questions/${questionId}`, {
      method: 'POST',
      body: json({ answer }),
    }),

  resolvePermission: (requestId: string, approved: boolean) =>
    request<{ ok: boolean }>(`/api/permissions/${requestId}`, {
      method: 'POST',
      body: json({ approved }),
    }),

  undo: () => request<{ ok: boolean; undone?: string; detail?: string }>('/api/undo', { method: 'POST' }),

  // ---- audit ----
  audit: (limit = 200) =>
    request<{
      records: {
        id: string;
        ts: number;
        actor: string;
        capability: string;
        level: number;
        outcome: string;
        summary: string;
      }[];
      intact: boolean;
      brokenAt: string | null;
    }>(`/api/audit?limit=${limit}`),
};
