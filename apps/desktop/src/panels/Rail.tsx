import { useEffect, useState } from 'react';

import type { Helios } from '../lib/useHelios';
import './Rail.css';

interface Props {
  helios: Helios;
  view: 'corona' | 'orrery';
  onToggleView: () => void;
  onOpenConnections: () => void;
  onOpenVoice: () => void;
  onOpenMemory: () => void;
  onOpenWorkers: () => void;
}

export function Rail({
  helios,
  view,
  onToggleView,
  onOpenConnections,
  onOpenVoice,
  onOpenMemory,
  onOpenWorkers,
}: Props) {
  const [theme, setTheme] = useState<'dark' | 'light'>('dark');
  const { snapshot, agents, connection } = helios;

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);

  const live = agents.filter((a) => a.state !== 'planned' && a.state !== 'offline').length;
  const degraded = agents.filter((a) => a.state === 'degraded').length;
  const providers = snapshot?.providers ?? [];

  const status =
    connection !== 'live'
      ? { tone: 'lost', text: connection === 'connecting' ? 'Connecting' : 'Core unreachable' }
      : degraded
        ? { tone: 'warn', text: `${degraded} agent${degraded > 1 ? 's' : ''} degraded` }
        : { tone: 'ok', text: `${live} of ${agents.length} agents live` };

  return (
    <header className="rail">
      <div className="rail-mark">
        <span className="rail-glyph" aria-hidden="true">
          ☉
        </span>
        <span className="rail-word display">HELIOS</span>
        <span className="rail-version mono">{snapshot?.version ?? '—'}</span>
      </div>

      <div className={`rail-status rail-status-${status.tone}`}>
        <span className="rail-dot" aria-hidden="true" />
        <span className="mono">{status.text}</span>
      </div>

      <div className="rail-actions">
        <button
          className={`rail-btn rail-view ${view === 'orrery' ? 'is-on' : ''}`}
          onClick={onToggleView}
          title="Switch between the star and the agent system (Ctrl+O)"
        >
          <span className="label">{view === 'corona' ? 'Star' : 'System'}</span>
        </button>

        <button className="rail-btn" onClick={onOpenConnections}>
          <span className="label">Connections</span>
          <span className={`rail-count mono ${providers.length ? '' : 'rail-count-empty'}`}>
            {providers.length}
          </span>
        </button>

        <button
          className="rail-btn"
          onClick={onOpenWorkers}
          title="Installed workers and what they may touch (Ctrl+Shift+W)"
        >
          <span className="label">Workers</span>
        </button>

        <button className="rail-btn" onClick={onOpenMemory} title="Memory (Ctrl+M)">
          <span className="label">Memory</span>
        </button>

        <button className="rail-btn" onClick={onOpenVoice}>
          <span className="label">Voice</span>
          {snapshot?.voice.listening ? (
            <span className="rail-listening mono" title="Microphone is open">
              LIVE
            </span>
          ) : null}
        </button>

        <button
          className="rail-btn rail-btn-icon"
          onClick={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
          aria-label={theme === 'dark' ? 'Switch to daylight' : 'Switch to night'}
          title={theme === 'dark' ? 'Daylight' : 'Night'}
        >
          {theme === 'dark' ? '◐' : '◑'}
        </button>
      </div>
    </header>
  );
}
