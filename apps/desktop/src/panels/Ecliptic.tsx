/**
 * The Ecliptic — the day, drawn as the sun's own path.
 *
 * Not a generic timeline strip. This is a sun-path diagram: time runs left to right
 * across the horizon, and height is the sun's altitude, peaking at solar noon. Events
 * plot where they happened on the arc, so the shape of the band encodes something
 * true — how far through the day you are, and where the weight of the work fell.
 */

import { useEffect, useState } from 'react';

import { DAY_END_HOUR, DAY_START_HOUR, clockTime, dayFraction } from '../lib/format';
import type { Helios } from '../lib/useHelios';
import './Ecliptic.css';

const W = 1000;
const H = 96;
const BASE = 78;
const PEAK = 16;

const altitude = (t: number) => BASE - (BASE - PEAK) * Math.sin(Math.PI * t);
const HOURS = [6, 9, 12, 15, 18, 21];

function arcPath(): string {
  const points: string[] = [];
  for (let i = 0; i <= 100; i++) {
    const t = i / 100;
    points.push(`${i === 0 ? 'M' : 'L'} ${(t * W).toFixed(1)} ${altitude(t).toFixed(1)}`);
  }
  return points.join(' ');
}

export function Ecliptic({ helios }: { helios: Helios }) {
  const [now, setNow] = useState(() => Date.now() / 1000);

  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now() / 1000), 30_000);
    return () => window.clearInterval(id);
  }, []);

  const t = dayFraction(now);
  const x = t * W;
  const y = altitude(t);
  const path = arcPath();

  // Collapse events onto the curve, keeping the most recent when several share a
  // position — otherwise a busy minute becomes an unreadable smear.
  const seen = new Set<number>();
  const marks = [...helios.arc]
    .reverse()
    .filter((event) => {
      const slot = Math.round(dayFraction(event.ts) * 200);
      if (seen.has(slot)) return false;
      seen.add(slot);
      return true;
    })
    .reverse();

  return (
    <footer className="ecliptic rise rise-3">
      <div className="ecliptic-head">
        <span className="label">Ecliptic</span>
        <span className="label">{clockTime(now)}</span>
      </div>

      <svg
        className="ecliptic-svg"
        viewBox={`0 0 ${W} ${H}`}
        preserveAspectRatio="none"
        role="img"
        aria-label={`Today's activity, ${marks.length} events plotted on the sun's path`}
      >
        <line className="ecliptic-horizon" x1="0" y1={BASE} x2={W} y2={BASE} />

        {HOURS.map((hour) => {
          const hx = ((hour - DAY_START_HOUR) / (DAY_END_HOUR - DAY_START_HOUR)) * W;
          return (
            <g key={hour}>
              <line className="ecliptic-tick" x1={hx} y1={BASE} x2={hx} y2={BASE + 6} />
              <text className="ecliptic-hour" x={hx} y={BASE + 18} textAnchor="middle">
                {String(hour).padStart(2, '0')}
              </text>
            </g>
          );
        })}

        {/* The path already travelled today, then the path still to come. */}
        <path className="ecliptic-arc-future" d={path} />
        <path
          className="ecliptic-arc-past"
          d={path}
          style={{ strokeDasharray: W * 1.3, strokeDashoffset: W * 1.3 * (1 - t) }}
        />

        {marks.map((event) => {
          const ex = dayFraction(event.ts) * W;
          return (
            <circle
              key={event.id}
              className={`ecliptic-mark is-${event.tone}`}
              cx={ex}
              cy={altitude(dayFraction(event.ts))}
              r={2.4}
            >
              <title>{`${clockTime(event.ts)} — ${event.label}`}</title>
            </circle>
          );
        })}

        <line className="ecliptic-now-line" x1={x} y1={y} x2={x} y2={BASE} />
        <circle className="ecliptic-now" cx={x} cy={y} r="5" />
      </svg>

      <p className="ecliptic-foot label">
        {marks.length === 0
          ? 'Nothing recorded yet today'
          : `${marks.length} event${marks.length > 1 ? 's' : ''} today`}
      </p>
    </footer>
  );
}
