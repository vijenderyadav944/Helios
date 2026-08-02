/**
 * The plan card.
 *
 * This is a safety surface, not a progress bar. Approving here is consent for every
 * step listed, so each one shows the exact summary its individual confirmation would
 * have shown — the real path, the real command — and the riskiest level in the plan is
 * stated up front. Critical steps say plainly that they will ask again anyway.
 */

import type { Plan, PlanStep } from '../lib/types';
import type { Helios } from '../lib/useHelios';
import './PlanCard.css';

const STATUS_MARK: Record<PlanStep['status'], string> = {
  pending: '○',
  running: '◐',
  done: '●',
  failed: '✕',
  skipped: '–',
};

const RISK_WORD = ['Read only', 'Safe', 'Medium risk', 'High risk', 'Critical'];

export function PlanCard({ helios }: { helios: Helios }) {
  const { plan, decidePlan } = helios;
  if (!plan) return null;

  const awaiting = plan.needsApproval && !plan.approved && plan.status === 'proposed';
  const critical = plan.steps.filter((s) => s.level >= 4);

  return (
    <section className={`plan panel plan-${plan.status} ${awaiting ? 'is-awaiting' : ''}`}>
      <header>
        <span className="label">{awaiting ? 'Approve plan' : 'Plan'}</span>
        <span className={`plan-risk mono plan-risk-${plan.risk}`}>{RISK_WORD[plan.risk]}</span>
      </header>

      <p className="plan-goal">{plan.goal}</p>
      {plan.rationale ? <p className="plan-rationale">{plan.rationale}</p> : null}

      <ol className="plan-steps">
        {plan.steps.map((step) => (
          <li key={step.id} className={`plan-step is-${step.status}`}>
            <span className="plan-mark" aria-hidden="true">
              {STATUS_MARK[step.status]}
            </span>
            <div className="plan-step-body">
              <p className="plan-step-summary">{step.summary}</p>
              {step.error ? (
                <p className="plan-step-error">{step.error}</p>
              ) : step.why ? (
                <p className="plan-step-why">{step.why}</p>
              ) : null}
            </div>
            <span className={`plan-level mono plan-level-${step.level}`} title={step.levelLabel}>
              L{step.level}
            </span>
          </li>
        ))}
      </ol>

      {awaiting ? (
        <>
          {critical.length > 0 ? (
            <p className="plan-critical">
              {critical.length === 1 ? 'One step is' : `${critical.length} steps are`} critical
              and will ask again before running.
            </p>
          ) : null}
          <div className="plan-actions">
            <button className="btn btn-primary" onClick={() => decidePlan(plan.id, true)}>
              Run {plan.steps.length} step{plan.steps.length > 1 ? 's' : ''}
            </button>
            <button className="btn" onClick={() => decidePlan(plan.id, false)}>
              Decline
            </button>
          </div>
        </>
      ) : (
        <p className="plan-status mono">{describe(plan)}</p>
      )}
    </section>
  );
}

function describe(plan: Plan): string {
  const done = plan.steps.filter((s) => s.status === 'done').length;
  switch (plan.status) {
    case 'running':
      return `Running — ${done} of ${plan.steps.length} done`;
    case 'completed':
      return `Done — ${done} step${done === 1 ? '' : 's'} completed`;
    case 'failed':
      return 'Stopped after a step failed. Later steps were not run.';
    case 'declined':
      return 'Declined. Nothing was changed.';
    default:
      return 'Proposed';
  }
}
