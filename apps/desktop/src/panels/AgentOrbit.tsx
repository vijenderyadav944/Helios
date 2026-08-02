/**
 * The agent orbit.
 *
 * Ordered by sector — the same order they sit in around the star — so a prominence
 * erupting from the upper-right of the sun corresponds to an agent near the top of
 * this list. Agents not yet built say so plainly rather than being hidden; the shape
 * of the finished system should be visible from the first run.
 */

import type { AgentSnapshot } from '../lib/types';
import type { Helios } from '../lib/useHelios';
import './AgentOrbit.css';

const STATE_LABEL: Record<AgentSnapshot['state'], string> = {
  idle: 'Idle',
  working: 'Working',
  degraded: 'Degraded',
  offline: 'Offline',
  planned: 'Planned',
};

export function AgentOrbit({
  helios,
  selected,
  onSelect,
}: {
  helios: Helios;
  selected: string | null;
  onSelect: (id: string | null) => void;
}) {
  const { agents, alerts } = helios;
  const alertsByAgent = alerts.reduce<Record<string, number>>((acc, alert) => {
    acc[alert.agent] = (acc[alert.agent] ?? 0) + 1;
    return acc;
  }, {});

  return (
    <nav className="orbit rise rise-2" aria-label="Agents">
      <div className="orbit-head">
        <span className="label">Orbit</span>
        <span className="label">{agents.length}</span>
      </div>

      <ul className="orbit-list">
        {agents.map((agent) => (
          <li key={agent.id}>
            <button
              className={`orbit-row orbit-${agent.state} ${
                selected === agent.id ? 'is-selected' : ''
              }`}
              title={agent.error ?? agent.summary}
              onClick={() => onSelect(selected === agent.id ? null : agent.id)}
              aria-pressed={selected === agent.id}
            >
              <span className="orbit-glyph" aria-hidden="true">
                {agent.glyph}
              </span>
              <span className="orbit-body">
                <span className="orbit-name">{agent.name}</span>
                <span className="orbit-summary">{agent.error ?? agent.summary}</span>
              </span>
              <span className="orbit-meta">
                {alertsByAgent[agent.id] ? (
                  <span className="orbit-alerts mono" title="Open alerts">
                    {alertsByAgent[agent.id]}
                  </span>
                ) : null}
                <span className="orbit-state" aria-label={STATE_LABEL[agent.state]} />
              </span>
            </button>
          </li>
        ))}
      </ul>

      <p className="orbit-foot label">
        Select one to see what it can do
      </p>
    </nav>
  );
}
