/**
 * The signal column.
 *
 * One thing at a time, in order of what actually needs the user: a permission request
 * beats an alert, an alert beats status. Proactive help is only help if it is relevant
 * — so nothing appears here that has no action attached to it.
 */

import { useCallback, useEffect, useState } from 'react';

import { api } from '../lib/api';
import type { MemoryStatus } from '../lib/types';
import type { Helios } from '../lib/useHelios';
import { AgentDetail } from './AgentDetail';
import { PlanCard } from './PlanCard';
import { QuestionCard } from './QuestionCard';
import './SignalColumn.css';

const TIER_NAME = ['on-device', 'self-hosted', 'cloud'];

export function SignalColumn({
  helios,
  onOpenConnections,
  selectedAgent,
  onClearAgent,
}: {
  helios: Helios;
  onOpenConnections: () => void;
  selectedAgent: string | null;
  onClearAgent: () => void;
}) {
  const { prompts, alerts, snapshot, resolvePrompt } = helios;
  const [undone, setUndone] = useState<string | null>(null);
  const [memory, setMemory] = useState<MemoryStatus | null>(null);

  const providers = snapshot?.providers ?? [];
  const undoable = snapshot?.permissions.undoable ?? [];

  const agent = selectedAgent
    ? helios.agents.find((a) => a.id === selectedAgent)
    : undefined;
  const agentDetail = agent ? (
    <AgentDetail agent={agent} helios={helios} onClose={onClearAgent} />
  ) : null;

  const loadMemory = useCallback(() => {
    api.memory().then(setMemory).catch(() => setMemory(null));
  }, []);

  useEffect(() => {
    loadMemory();
    const id = window.setInterval(loadMemory, 20_000);
    return () => window.clearInterval(id);
  }, [loadMemory]);

  const undo = async () => {
    const result = await api.undo();
    setUndone(result.undone ?? result.detail ?? null);
    await helios.refresh();
    window.setTimeout(() => setUndone(null), 4000);
  };

  return (
    <aside className="signal rise rise-2" aria-label="Signals">
      {/* A selected agent is a deliberate act, so it takes the top of the column
          until dismissed. */}
      {agentDetail}

      {/* Then, by what is actually blocked on you: a paused plan waiting on an
          answer, then a running action waiting on approval, then the plan itself. */}
      <QuestionCard helios={helios} />

      {prompts.map((prompt) => (
        <section key={prompt.requestId} className="signal-card signal-permission panel">
          <header>
            <span className="label">Permission · level {prompt.level}</span>
            <span className="signal-level mono">{prompt.levelLabel}</span>
          </header>
          <p className="signal-summary">{prompt.summary}</p>
          <p className="signal-detail mono">
            {prompt.actor} · {prompt.capability}
            {prompt.reversible ? '' : ' · cannot be undone'}
          </p>
          <div className="signal-actions">
            <button className="btn btn-primary" onClick={() => resolvePrompt(prompt.requestId, true)}>
              Allow once
            </button>
            <button className="btn" onClick={() => resolvePrompt(prompt.requestId, false)}>
              Decline
            </button>
          </div>
        </section>
      ))}

      <PlanCard helios={helios} />

      {alerts.length > 0 ? (
        <section className="signal-card panel">
          <header>
            <span className="label">Open alerts</span>
            <span className="mono signal-count">{alerts.length}</span>
          </header>
          <ul className="signal-alerts">
            {alerts.map((alert) => (
              <li key={alert.id} className={`signal-alert is-${alert.severity}`}>
                <span className="signal-alert-mark" aria-hidden="true" />
                <div>
                  <p className="signal-alert-title">{alert.title}</p>
                  <p className="signal-alert-detail">{alert.detail}</p>
                </div>
              </li>
            ))}
          </ul>
        </section>
      ) : (
        <section className="signal-card panel signal-clear">
          <span className="label">Surface</span>
          <p className="signal-summary">Clear. Nothing needs you right now.</p>
        </section>
      )}

      <section className="signal-card panel">
        <header>
          <span className="label">Connections</span>
          <button className="signal-link label" onClick={onOpenConnections}>
            Manage
          </button>
        </header>
        {providers.length === 0 ? (
          <>
            <p className="signal-summary">No AI provider connected.</p>
            <p className="signal-detail">
              Helios can read this machine, but it cannot reason or hold a conversation
              until you connect one.
            </p>
            <div className="signal-actions">
              <button className="btn btn-primary" onClick={onOpenConnections}>
                Connect a provider
              </button>
            </div>
          </>
        ) : (
          <ul className="signal-providers">
            {providers.map((provider) => (
              <li key={provider.id}>
                <span className="signal-provider-name">{provider.name}</span>
                <span className={`tier tier-${provider.tier}`}>{TIER_NAME[provider.tier]}</span>
                <span className="signal-provider-model mono">{provider.model ?? '—'}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      {memory ? (
        <section className="signal-card panel">
          <header>
            <span className="label">Memory</span>
            <span className="mono signal-count signal-memory-count">
              {memory.vault.notes}
            </span>
          </header>

          <p className="signal-summary">
            {memory.vault.notes === 0
              ? 'Nothing remembered yet.'
              : `${memory.vault.notes} notes · ${memory.vault.links} links${
                  memory.vault.private ? ` · ${memory.vault.private} private` : ''
                }`}
          </p>

          <p className="signal-detail signal-vault mono" title={memory.vault.folder}>
            {memory.vault.folder}
          </p>

          <p className="signal-detail">
            Markdown in an Obsidian vault. Edit a note there and Helios agrees with you;
            delete one and it forgets.
            {memory.semanticSearch ? '' : ' Semantic search needs an embedding provider.'}
          </p>
        </section>
      ) : null}

      {undoable.length > 0 || undone ? (
        <section className="signal-card panel">
          <header>
            <span className="label">Undo</span>
          </header>
          {undone ? (
            <p className="signal-summary">{undone}</p>
          ) : (
            <>
              <p className="signal-detail">{undoable[0].summary}</p>
              <div className="signal-actions">
                <button className="btn" onClick={undo}>
                  Undo last action
                </button>
              </div>
            </>
          )}
        </section>
      ) : null}

      {snapshot && !snapshot.audit.intact ? (
        <section className="signal-card panel signal-broken">
          <span className="label">Audit log</span>
          <p className="signal-summary">
            The hash chain is broken at record {snapshot.audit.brokenAt}.
          </p>
          <p className="signal-detail">
            A record was changed or removed after it was written. The log can no longer
            be trusted before that point.
          </p>
        </section>
      ) : null}
    </aside>
  );
}
