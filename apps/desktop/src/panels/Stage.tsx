/**
 * The stage: the star, the score, and the way you talk to it.
 *
 * The score sits at the top-left of the stage rather than over the star — the sun
 * already carries health visually, and putting a number on top of it would say the
 * same thing twice.
 */

import { Corona } from '../corona/Corona';
import { Orrery } from '../orrery/Orrery';
import { CommandBar } from './CommandBar';
import type { Helios } from '../lib/useHelios';
import { bytes, duration } from '../lib/format';
import './Stage.css';

export type StageView = 'corona' | 'orrery';

export function Stage({ helios, view }: { helios: Helios; view: StageView }) {
  const { snapshot, score, cpu, health, spots, flares, pulse, voice, alerts, agents, working } =
    helios;
  const reading = snapshot && 'cpu' in snapshot.health ? snapshot.health : null;

  const scoreTone = score == null ? 'unknown' : score >= 80 ? 'ok' : score >= 55 ? 'warn' : 'critical';
  const focused = working ? agents.find((a) => a.id === working) : null;

  return (
    <main className="stage">
      <div className="stage-canvas">
        {view === 'corona' ? (
          <Corona
            churn={cpu}
            health={health}
            spots={spots}
            flares={flares}
            pulse={pulse}
            voice={voice}
          />
        ) : (
          <Orrery agents={agents} health={health} focus={working} />
        )}
      </div>

      {view === 'orrery' ? (
        <p className="stage-focus mono">
          {focused ? `▸ ${focused.name} — ${focused.summary}` : 'System view · 13 agent worlds'}
        </p>
      ) : null}

      <div className="stage-readout rise rise-1">
        <span className="label">Health</span>
        <div className={`stage-score display stage-score-${scoreTone}`}>
          {score ?? '—'}
          <span className="stage-score-unit mono">/100</span>
        </div>
        <p className="stage-note">
          {view === 'orrery'
            ? 'One world per agent. The camera follows whichever is working.'
            : spots.length === 0
              ? 'Clear surface. No open alerts.'
              : `${spots.length} sunspot${spots.length > 1 ? 's' : ''} — one per open alert`}
        </p>
      </div>

      {reading ? (
        <dl className="stage-vitals rise rise-3">
          <div>
            <dt className="label">CPU</dt>
            <dd className="mono">{reading.cpu.percent.toFixed(0)}%</dd>
          </div>
          <div>
            <dt className="label">Memory</dt>
            <dd className="mono">{reading.memory.percent.toFixed(0)}%</dd>
          </div>
          {reading.gpus[0] ? (
            <div>
              <dt className="label">GPU</dt>
              <dd className="mono">
                {reading.gpus[0].load.toFixed(0)}% · {reading.gpus[0].temp.toFixed(0)}°
              </dd>
            </div>
          ) : null}
          {reading.battery ? (
            <div>
              <dt className="label">Battery</dt>
              <dd className={`mono ${reading.battery.percent <= 20 && !reading.battery.plugged ? 'is-low' : ''}`}>
                {reading.battery.percent.toFixed(0)}%{reading.battery.plugged ? ' ⌁' : ''}
              </dd>
            </div>
          ) : null}
          <div>
            <dt className="label">Network</dt>
            <dd className="mono">{bytes(reading.network.recvRate)}/s</dd>
          </div>
          <div>
            <dt className="label">Uptime</dt>
            <dd className="mono">{duration(reading.uptime)}</dd>
          </div>
        </dl>
      ) : null}

      {alerts.length > 0 ? (
        <p className="stage-alert-hint mono rise rise-3">
          {alerts[0].title} — {alerts[0].detail}
        </p>
      ) : null}

      <CommandBar helios={helios} />
    </main>
  );
}
