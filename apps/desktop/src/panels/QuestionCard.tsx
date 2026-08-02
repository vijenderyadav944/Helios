/**
 * A question asked part-way through a plan.
 *
 * The plan is paused on this, so it comes first in the column. The free-text box
 * matters as much as the suggested answers: "no, the acoustic version" has to be a
 * valid reply, otherwise the user can only steer the plan where it already expected
 * to go.
 */

import { useEffect, useRef, useState } from 'react';

import type { Helios } from '../lib/useHelios';
import './QuestionCard.css';

export function QuestionCard({ helios }: { helios: Helios }) {
  const { questions, answerQuestion } = helios;
  const question = questions[0];
  const [text, setText] = useState('');
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setText('');
    input.current?.focus();
  }, [question?.id]);

  if (!question) return null;

  const answer = async (value: string) => {
    if (!value.trim()) return;
    await answerQuestion(question.id, value.trim());
    setText('');
  };

  return (
    <section className="question panel">
      <header>
        <span className="label">Helios is asking</span>
        <span className="question-source mono">{question.askedBy}</span>
      </header>

      <p className="question-text">{question.text}</p>

      {question.options.length > 0 ? (
        <div className="question-options">
          {question.options.map((option) => (
            <button key={option} className="btn" onClick={() => answer(option)}>
              {option}
            </button>
          ))}
        </div>
      ) : null}

      <form
        className="question-form"
        onSubmit={(event) => {
          event.preventDefault();
          void answer(text);
        }}
      >
        <input
          ref={input}
          value={text}
          onChange={(event) => setText(event.target.value)}
          placeholder="Or tell it what to do instead"
          aria-label="Your answer"
          autoComplete="off"
        />
        <button className="btn btn-primary" type="submit" disabled={!text.trim()}>
          Reply
        </button>
      </form>
    </section>
  );
}
