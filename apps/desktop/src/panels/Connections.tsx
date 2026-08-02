/**
 * Connections — every provider Helios can talk to, and which one handles what.
 *
 * Nothing is connected by default. On-device providers come first, and the privacy
 * tier is stated on every row rather than buried in a help page, because "this key
 * sends my screen to a company" is the single most consequential thing on this screen.
 */

import { useCallback, useEffect, useState } from 'react';

import { api } from '../lib/api';
import type { ProviderInfo } from '../lib/types';
import './Connections.css';
import './Modal.css';

const TIER_NAME = ['On-device', 'Self-hosted', 'Cloud'];
const TIER_NOTE = [
  'Runs on this machine. Nothing leaves it.',
  'Your own server, reachable over your network.',
  'A third party processes what you send.',
];

const TASKS = [
  ['conversation', 'Conversation', 'Everyday back and forth'],
  ['reasoning', 'Reasoning', 'Hard problems worth a slower model'],
  ['code', 'Code', 'Writing, debugging, reviewing'],
  ['vision', 'Vision', 'Screens, documents, images'],
  ['embedding', 'Embedding', 'Indexing memory for search'],
  ['fast', 'Fast', 'Short answers where latency matters'],
] as const;

type Resolved = Record<
  string,
  { provider?: string; model?: string; tier?: number; reason?: string; error?: string }
>;

export function Connections({ onClose }: { onClose: () => void }) {
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [resolved, setResolved] = useState<Resolved>({});
  const [routing, setRouting] = useState<Record<string, unknown>>({});
  const [expanded, setExpanded] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [result, setResult] = useState<Record<string, { ok: boolean; detail: string }>>({});
  const [models, setModels] = useState<Record<string, string[]>>({});

  const load = useCallback(async () => {
    const [p, r] = await Promise.all([api.providers(), api.routing()]);
    setProviders(p.providers);
    setResolved(r.resolved);
    setRouting(r.config);
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const connect = async (provider: ProviderInfo, form: HTMLFormElement) => {
    const data = new FormData(form);
    setBusy(provider.id);
    try {
      const extra: Record<string, string> = {};
      for (const key of provider.requires) {
        const value = data.get(key);
        if (typeof value === 'string' && value) extra[key] = value;
      }
      const response = await api.connect(provider.id, {
        api_key: (data.get('api_key') as string) || undefined,
        base_url: (data.get('base_url') as string) || undefined,
        default_model: (data.get('default_model') as string) || undefined,
        extra,
        enabled: true,
      });
      setResult((prev) => ({ ...prev, [provider.id]: response }));
      await load();
      if (response.ok) await loadModels(provider.id);
    } catch (error) {
      setResult((prev) => ({
        ...prev,
        [provider.id]: { ok: false, detail: error instanceof Error ? error.message : 'Failed' },
      }));
    } finally {
      setBusy(null);
    }
  };

  const loadModels = async (id: string) => {
    try {
      const response = await api.models(id, true);
      setModels((prev) => ({ ...prev, [id]: response.models.map((m) => m.id) }));
    } catch {
      setModels((prev) => ({ ...prev, [id]: [] }));
    }
  };

  const disconnect = async (id: string) => {
    setBusy(id);
    try {
      await api.disconnect(id);
      setResult((prev) => {
        const next = { ...prev };
        delete next[id];
        return next;
      });
      await load();
    } finally {
      setBusy(null);
    }
  };

  const test = async (id: string) => {
    setBusy(id);
    try {
      const response = await api.testProvider(id);
      setResult((prev) => ({ ...prev, [id]: response }));
    } finally {
      setBusy(null);
    }
  };

  const updateRouting = async (patch: Record<string, unknown>) => {
    setRouting((prev) => ({ ...prev, ...patch }));
    await api.setRouting(patch);
    const r = await api.routing();
    setResolved(r.resolved);
    setRouting(r.config);
  };

  const connected = providers.filter((p) => p.enabled && p.configured);
  const groups: [number, ProviderInfo[]][] = [
    [0, providers.filter((p) => p.tier === 0)],
    [1, providers.filter((p) => p.tier === 1)],
    [2, providers.filter((p) => p.tier === 2)],
  ];

  return (
    <div className="modal-scrim" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-label="Connections">
        <header className="modal-head">
          <h2 className="modal-title">Connections</h2>
          <p className="modal-sub">
            {connected.length === 0
              ? 'Nothing is connected. Helios reads this machine either way, but it needs a provider to reason.'
              : `${connected.length} connected of ${providers.length} available.`}
          </p>
          <button className="modal-close" onClick={onClose}>
            Close
          </button>
        </header>

        <div className="modal-body">
          <section className="modal-section">
            <div className="modal-section-head">
              <span className="label">Routing</span>
              <span className="conn-hint">Which connection handles which kind of work</span>
            </div>

            <div className="conn-routing">
              {TASKS.map(([task, name, note]) => {
                const current = resolved[task];
                const pinned = (routing[task] as string) ?? '';
                return (
                  <div key={task} className="conn-route">
                    <div>
                      <p className="conn-route-name">{name}</p>
                      <p className="conn-route-note">{note}</p>
                    </div>
                    <select
                      value={pinned}
                      onChange={(e) => updateRouting({ [task]: e.target.value || null })}
                      aria-label={`Provider for ${name}`}
                    >
                      <option value="">Best available</option>
                      {connected.map((p) => (
                        <option key={p.id} value={`${p.id}:${p.defaultModel ?? ''}`}>
                          {p.name}
                          {p.defaultModel ? ` · ${p.defaultModel}` : ''}
                        </option>
                      ))}
                    </select>
                    <span className={`conn-resolved mono ${current?.error ? 'is-error' : ''}`}>
                      {current?.error ? 'unavailable' : `${current?.provider} · ${current?.model}`}
                    </span>
                  </div>
                );
              })}
            </div>

            <label className="conn-privacy">
              <input
                type="checkbox"
                checked={routing.max_privacy_tier === 0}
                onChange={(e) => updateRouting({ max_privacy_tier: e.target.checked ? 0 : 2 })}
              />
              <span>
                <strong>On-device only.</strong> Blocks every cloud provider, whatever is
                pinned above. Requests marked private are held to this regardless.
              </span>
            </label>
          </section>

          {groups.map(([tier, list]) =>
            list.length === 0 ? null : (
              <section key={tier} className="modal-section">
                <div className="modal-section-head">
                  <span className="label">{TIER_NAME[tier]}</span>
                  <span className="conn-hint">{TIER_NOTE[tier]}</span>
                </div>

                <ul className="conn-list">
                  {list.map((provider) => {
                    const isOpen = expanded === provider.id;
                    const status = result[provider.id];
                    return (
                      <li
                        key={provider.id}
                        className={`conn-item ${provider.enabled && provider.configured ? 'is-connected' : ''}`}
                      >
                        <button
                          className="conn-row"
                          onClick={() => {
                            setExpanded(isOpen ? null : provider.id);
                            if (!isOpen && provider.enabled) void loadModels(provider.id);
                          }}
                          aria-expanded={isOpen}
                        >
                          <span className="conn-name">{provider.name}</span>
                          <span className="conn-caps mono">
                            {provider.capabilities.join(' · ')}
                          </span>
                          <span className="conn-state">
                            {provider.enabled && provider.configured ? (
                              <span className="conn-badge is-on">connected</span>
                            ) : provider.needsKey ? (
                              <span className="conn-badge">needs key</span>
                            ) : (
                              <span className="conn-badge">available</span>
                            )}
                          </span>
                        </button>

                        {isOpen ? (
                          <div className="conn-panel">
                            {provider.note ? <p className="conn-note">{provider.note}</p> : null}

                            <form
                              className="conn-form"
                              onSubmit={(e) => {
                                e.preventDefault();
                                void connect(provider, e.currentTarget);
                              }}
                            >
                              {provider.needsKey ? (
                                <label className="field">
                                  <span className="label">API key</span>
                                  <input
                                    name="api_key"
                                    type="password"
                                    autoComplete="off"
                                    placeholder={provider.keyPreview ?? 'Paste your key'}
                                  />
                                </label>
                              ) : null}

                              {provider.editableUrl ? (
                                <label className="field">
                                  <span className="label">Endpoint</span>
                                  <input name="base_url" defaultValue={provider.baseUrl} />
                                </label>
                              ) : null}

                              {provider.requires.map((key) => (
                                <label className="field" key={key}>
                                  <span className="label">{key.replace(/_/g, ' ')}</span>
                                  <input name={key} autoComplete="off" />
                                </label>
                              ))}

                              <label className="field">
                                <span className="label">Default model</span>
                                {models[provider.id]?.length ? (
                                  <select
                                    name="default_model"
                                    defaultValue={provider.defaultModel ?? ''}
                                  >
                                    <option value="">Choose a model</option>
                                    {models[provider.id].map((m) => (
                                      <option key={m} value={m}>
                                        {m}
                                      </option>
                                    ))}
                                  </select>
                                ) : (
                                  <input
                                    name="default_model"
                                    defaultValue={provider.defaultModel ?? ''}
                                    placeholder="Model id"
                                  />
                                )}
                              </label>

                              <div className="conn-actions">
                                <button
                                  className="btn btn-primary"
                                  type="submit"
                                  disabled={busy === provider.id}
                                >
                                  {busy === provider.id
                                    ? 'Checking…'
                                    : provider.enabled
                                      ? 'Save'
                                      : 'Connect'}
                                </button>
                                {provider.enabled ? (
                                  <>
                                    <button
                                      className="btn"
                                      type="button"
                                      onClick={() => test(provider.id)}
                                      disabled={busy === provider.id}
                                    >
                                      Test
                                    </button>
                                    <button
                                      className="btn btn-danger"
                                      type="button"
                                      onClick={() => disconnect(provider.id)}
                                      disabled={busy === provider.id}
                                    >
                                      Disconnect
                                    </button>
                                  </>
                                ) : null}
                                {provider.docs ? (
                                  <a
                                    className="conn-docs label"
                                    href={provider.docs}
                                    target="_blank"
                                    rel="noreferrer"
                                  >
                                    Docs
                                  </a>
                                ) : null}
                              </div>

                              {status ? (
                                <p className={`conn-result mono ${status.ok ? 'is-ok' : 'is-error'}`}>
                                  {status.ok ? '✓ ' : '✕ '}
                                  {status.detail}
                                </p>
                              ) : null}
                            </form>
                          </div>
                        ) : null}
                      </li>
                    );
                  })}
                </ul>
              </section>
            ),
          )}
        </div>
      </div>
    </div>
  );
}
