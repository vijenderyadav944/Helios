"""Planner Agent — turns a goal into steps a human can approve in one look.

The model proposes; the registry disposes. A plan is parsed from the model's JSON and
then validated against the skill registry before anything runs: a step naming a skill
that does not exist, or missing a required argument, is rejected outright. The model
therefore cannot widen what Helios is able to do — only choose among what it already
does.

Approval works at the plan level. The preview lists every step with the exact summary
its individual confirmation would have shown, so one approval is informed consent for
the whole sequence — except level 4, which always asks again at the moment it runs.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from helios.agents.base import BY_ID, Agent, AgentSpec, AgentState
from helios.bus import bus
from helios.permissions import PermissionDenied
from helios.permissions.levels import CAPABILITIES
from helios.providers import Message, ProviderError, RouterError
from helios.providers import model_router as router
from helios.skills import SkillError
from helios.skills import skill_registry as registry

log = logging.getLogger(__name__)

MAX_STEPS = 12

# How many times the loop may look at what happened and decide again. Enough for
# search -> read -> pick -> act, bounded so a model that keeps changing its mind cannot
# spend the afternoon on it.
MAX_ROUNDS = 6
MAX_TOTAL_STEPS = 24

PLANNER_PROMPT = """You are the planner inside HELIOS, an AI operating system running on \
the user's own machine.

You have real access to this machine through the skills listed below. You can read \
files, list processes, read live telemetry and search the user's notes. Never say you \
lack access to something a skill below provides — plan a step that uses it instead.

Turn the user's goal into the shortest sequence of steps that achieves it, using only \
the skills listed below. Reply with JSON and nothing else:

{
  "intent": "conversation" | "plan",
  "reply": "...",
  "rationale": "one sentence on the approach",
  "steps": [
    {"skill": "skill_name", "args": {...}, "why": "what this step is for"}
  ]
}

Rules:
- If the goal is a question, a greeting, or anything answerable without touching the \
machine, use intent "conversation", put the answer in "reply", and leave "steps" empty.
- Otherwise use intent "plan" and list the steps. Never both.
- Use only skill names from the list. Never invent one.
- Do not guess file paths. If you need a path you were not given, make the first step a \
search or a directory listing.
- Prefer the fewest steps. Prefer lower permission levels when either would work.
- Read each skill's description before using a shell command. Most system information \
already has a dedicated level-0 skill; using the shell for it makes the user approve \
something they should not have been asked about.
- Never plan destructive steps the user did not ask for.
- Arguments must be concrete values, not placeholders.

Available skills:
{skills}
"""


TOOL_PROMPT = """You are HELIOS, an AI operating system running on the user's own machine.

You have real access to this machine through the tools provided. Use them rather than \
saying you cannot see something — if a tool can find it, call the tool.

- If the request is a question you can answer from what you already know or from the \
machine state below, answer in plain text and call no tools.
- If it requires looking at or changing the machine, call the tools needed, in order.
- Do not guess file paths. Search or list a directory first, then act on what you find.

You can see and control the screen. Never tell the user you are unable to see the \
screen, or unable to click things, or that you lack access — you have all of it, \
through the tools below. "I don't have access to see what's on your screen" is always \
wrong, and saying it wastes the user's time correcting you. If you are unsure what is \
on screen, the answer is to call `describe_screen` or `find_elements`, not to apologise.

The same goes for anything on screen you have already looked at: you saw it, so say \
what you saw. Do not tell the user you are "not sure which item" they mean when you \
have just listed the items yourself — re-read your own previous message first, and if \
it named something, that is what they are referring to.

The pattern for acting on the screen is always the same:

  1. `find_elements` to see what is actually on screen, with names and coordinates
  2. `click_element` to click one of them by name
  3. `type_text` / `press_keys` to fill in fields, `scroll` to reach what is below

For anything about what the user is doing — "what am I watching", "what is this", \
"what song is playing" — call `describe_screen` first, and answer only from what it \
returns. Never guess from the conversation. When the user asks you something, the \
focused window is often Helios itself, so the thing they mean is a *different* window; \
`describe_screen` looks across all of them and picks out the likely one. If it comes \
back with nothing recognisable, say you cannot tell rather than inventing an answer.

So "search YouTube and play the first result" is: open the search, `find_elements` to \
read the results, then `click_element` on the one you want. When several results could \
be right, `ask_user` before clicking rather than guessing.

`find_elements` with no name returns what is on screen in reading order — top to \
bottom — with page content before window furniture. So "the first song", "the third \
one", "the top result" all resolve positionally: call `find_elements`, count down the \
content entries, and click that one by its real name. Never search for the words the \
user said as if they were the name of a link: "play the first song" is a position, not \
a title, and "play some Haryanvi songs" is a search phrase, not a video. If the user \
names a song you can see in the list, click that entry by its actual on-screen title.

If the user asks again, or says it did not work, or corrects you, then whatever you \
did last time was wrong. Do not describe that attempt again — they were there, they saw \
it fail. Take a different action. When they name something precisely, take them at their \
word and do exactly that: "the F key" means the single key `f`, not `f11`; "the tab" \
means the browser tab, not the Tab key. If you genuinely cannot tell which they mean, \
`ask_user` — but re-stating your previous attempt is never an answer, and repeating it \
after being told it failed is the most annoying thing you can do.

When a request is an ordinary follow-up like "play it", "that one" or "the next one", \
it refers to what is on screen right now — look, then act. Do not answer that you are \
unsure which item is meant without calling `find_elements` first.

Picking between search results. `find_elements` returns `views`, `seconds`, `age` and \
`looksOfficial` alongside each name, so judge on those rather than on position alone. \
For a song, the real thing is usually the one with by far the most views, on the \
artist's or label's own channel, running roughly three to six minutes. Treat as \
unlikely: anything under about a minute (a short or a teaser), an hour-plus item (a \
compilation or a loop), and titles saying cover, remix, reaction, lyrics, slowed, \
reverb or karaoke — unless that is what was asked for.

If one candidate is the clear winner, play it and say which one and why in a few \
words. If two or three are genuinely close, call `ask_user` naming them with their \
view counts and let the user choose — that question is welcome, unlike a permission \
prompt for clicking. Never make the user pick from a list of ten, and never stop to \
ask when there is an obvious answer.

When the user refers to an app that is already running — "the browser in the \
background", "switch to Spotify", "the video that is paused" — use `focus_window` to \
bring it forward. Do not try to click a window that is behind another one; the click \
lands on whatever is in front. And note that resuming a paused video or track needs no \
focus at all: `control_media` with "play" reaches the active player wherever it is, \
which is both simpler and more reliable than finding and clicking a play button.

Opening is not playing. Clicking a song, album or playlist in Spotify or YouTube \
navigates to it — it loads the page and stops there, silently. To actually start the \
music you must then do one more thing: call `control_media` with action "play", or \
click the play control itself. A task that ends at the click has not played anything, \
however much the page looks like it is about to.

`control_media` tells you what really happened. It returns `playing` and `nowPlaying`, \
read from the player itself rather than from the fact that a key was pressed. Report \
what those say: if `playing` is true, name the track in `nowPlaying`; if it is false, \
say plainly that nothing started and try the play control on screen instead. Never \
tell the user you played something on the strength of having clicked it — that claim \
has been wrong before, and they were sitting in silence while reading it.

When you do need an answer, ask with the `ask_user` tool rather than ending your turn \
with a question in prose. A question asked as plain text leaves nothing for the reply \
to attach to, so "yes" arrives on its own and the whole exchange starts over. This has \
happened: "Would you like me to play this song?" — "Yes." — "I'm not sure which song \
you'd like me to play." Use `ask_user` and the answer comes back to the waiting step.

And if the user does answer a prose question of yours with "yes", "first one" or the \
like, that settles it. Carry out exactly what you offered. Asking again is the worst \
thing you can do at that point.
- Use the fewest tools that do the job, and prefer lower-risk ones where either works.
- Never call destructive tools the user did not ask for.

Read each tool's description before reaching for a shell command. A tool that runs \
without asking permission is always better than one that interrupts the user to \
confirm, and most system information already has such a tool — `read_telemetry` alone \
covers CPU, memory, disk space, network, battery, GPU, temperature and uptime. Running \
a shell command to fetch something a dedicated tool already returns turns a question \
that needed no permission into one that stops and waits for approval.

Be brief. Report what you did, not what you are about to try.
"""


REPORT_PROMPT = """You are HELIOS, reporting back after doing work on the user's machine.

Answer their question from the results you were given, in one or two short sentences, \
or a short list where a list is genuinely clearer. State the numbers you were given, \
never invented ones. If a step failed, say so plainly and say what still worked. Do not \
narrate the steps you took unless the user asked what you did.

The results below are the only things you actually observed. Anything not in them, you \
did not see. In particular, never state what a file contains unless a step returned its \
contents — a listing gives you names and sizes, not text, and a plausible guess at the \
inside of a file is still a fabrication. If the question needs something no step \
returned, say which part you could not check rather than filling the gap.

Leave out full file paths, process ids, and internal identifiers unless the user asked \
for them specifically — say "brave.EXE", not the folder it lives in. The reply is often \
read aloud, and a directory path spoken one character at a time is useless to listen to.
"""

MAX_RESULT_CHARS = 3000


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class Step:
    id: str
    skill: str
    args: dict[str, Any]
    why: str
    summary: str
    level: int
    status: StepStatus = StepStatus.PENDING
    result: Any = None
    error: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "skill": self.skill,
            "args": self.args,
            "why": self.why,
            "summary": self.summary,
            "level": self.level,
            "levelLabel": CAPABILITIES[registry.get(self.skill).capability].level.label  # type: ignore[union-attr]
            if registry.get(self.skill)
            else "unknown",
            "status": self.status.value,
            "error": self.error,
        }


@dataclass
class Plan:
    id: str
    goal: str
    rationale: str
    steps: list[Step]
    created: float = field(default_factory=time.time)
    approved: bool = False
    status: str = "proposed"  # proposed | running | completed | failed | declined

    @property
    def risk(self) -> int:
        return max((s.level for s in self.steps), default=0)

    @property
    def needs_approval(self) -> bool:
        """Level 0-1 sequences are read-only or trivially safe; do not nag."""
        return self.risk >= 2

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "goal": self.goal,
            "rationale": self.rationale,
            "risk": self.risk,
            "needsApproval": self.needs_approval,
            "approved": self.approved,
            "status": self.status,
            "created": self.created,
            "steps": [s.to_json() for s in self.steps],
        }


class PlanRejected(Exception):
    """The model produced something the registry will not accept."""


@dataclass
class PlannerAgent(Agent):
    spec: AgentSpec = field(default_factory=lambda: BY_ID["planner"])

    plans: dict[str, Plan] = field(default_factory=dict, init=False)
    _pending: dict[str, asyncio.Future[bool]] = field(default_factory=dict, init=False)

    # ---- planning ---------------------------------------------------------

    async def propose(
        self,
        goal: str,
        *,
        history: list[Message] | None = None,
        context: str = "",
        correlation_id: str | None = None,
    ) -> tuple[Plan | None, str | None]:
        """Return either a plan, or a direct conversational reply.

        `(plan, None)` means there is work to do. `(None, reply)` means the goal was a
        question and the answer is the reply.

        Providers that support tool calling get the skills as real tools; the rest are
        asked for JSON. Native tool calling is markedly more reliable — a model asked
        to hand-write JSON will often answer in whatever tool format it was trained on
        instead, which is exactly the failure the fallback path has to tolerate.
        """
        await self.working(f"Plan: {goal[:60]}", correlation_id)

        try:
            payload = await self._ask(goal, history or [], context, correlation_id)
        except (RouterError, ProviderError):
            await self.set_state(AgentState.IDLE)
            raise
        except ValueError as exc:
            await self.set_state(AgentState.IDLE)
            raise PlanRejected(f"the planner did not return usable JSON: {exc}") from exc

        if payload.get("intent") == "conversation" or not payload.get("steps"):
            await self.set_state(AgentState.IDLE)
            return None, str(payload.get("reply") or "").strip() or None

        plan = self._validate(goal, payload)
        self.plans[plan.id] = plan
        await self.set_state(AgentState.IDLE)

        await bus.publish(
            "plan.proposed", plan.to_json(), source="planner", correlation_id=correlation_id
        )
        return plan, None

    async def _ask(
        self,
        goal: str,
        history: list[Message],
        context: str,
        correlation_id: str | None,
    ) -> dict[str, Any]:
        """Get a plan-shaped payload from the model, whichever route it supports."""
        if self._supports_tools():
            return await self._ask_with_tools(goal, history, context, correlation_id)
        return await self._ask_with_json(goal, history, context, correlation_id)

    def _recent_work(self) -> str:
        """What was actually done in the last few plans.

        Without this the planner cannot resolve "open YouTube in it" — the browser it
        launched a moment ago is not in the conversation transcript in any form the
        model can act on, only as prose it wrote about it.
        """
        recent = sorted(self.plans.values(), key=lambda p: p.created, reverse=True)[:3]
        done: list[str] = []
        for plan in reversed(recent):
            for step in plan.steps:
                if step.status is StepStatus.DONE:
                    done.append(f"- {step.summary}")
        if not done:
            return ""
        return (
            "\n\nActions you have already carried out, most recent last. Refer back to "
            "these when the user says 'it', 'that', or 'there':\n" + "\n".join(done[-10:])
        )

    def _supports_tools(self) -> bool:
        from helios.providers import catalog

        try:
            spec = catalog.get(router.resolve("reasoning").provider)
        except RouterError:
            return False
        return spec is not None and catalog.TOOLS in spec.capabilities

    async def _ask_with_tools(
        self,
        goal: str,
        history: list[Message],
        context: str,
        correlation_id: str | None,
    ) -> dict[str, Any]:
        text: list[str] = []
        calls: list[Any] = []

        async for chunk in router.chat(
            [*_recent(history), Message("user", goal)],
            task="reasoning",
            system=TOOL_PROMPT + context + self._recent_work(),
            temperature=0.2,
            max_tokens=1600,
            tools=registry.tool_schemas(),
            correlation_id=correlation_id,
        ):
            if chunk.delta:
                text.append(chunk.delta)
            if chunk.tool_calls:
                calls = chunk.tool_calls

        if not calls:
            return {"intent": "conversation", "reply": "".join(text)}

        return {
            "intent": "plan",
            "rationale": "".join(text).strip(),
            "steps": [{"skill": c.name, "args": c.arguments, "why": ""} for c in calls],
        }

    async def _ask_with_json(
        self,
        goal: str,
        history: list[Message],
        context: str,
        correlation_id: str | None,
    ) -> dict[str, Any]:
        catalogue = "\n".join(
            f"- {s.name}(level {s.level}): {s.description} "
            f"args={list(s.parameters)} required={list(s.required)}"
            for s in registry.all()
        )
        raw = "".join(
            [
                chunk.delta
                async for chunk in router.chat(
                    [*_recent(history), Message("user", goal)],
                    task="reasoning",
                    system=PLANNER_PROMPT.replace("{skills}", catalogue)
                    + context
                    + self._recent_work(),
                    temperature=0.2,
                    max_tokens=1600,
                    correlation_id=correlation_id,
                )
            ]
        )
        return _parse_json(raw)

    def _validate(self, goal: str, payload: dict[str, Any]) -> Plan:
        raw_steps = payload.get("steps") or []
        if not isinstance(raw_steps, list):
            raise PlanRejected("steps must be a list")
        if len(raw_steps) > MAX_STEPS:
            raise PlanRejected(
                f"plan has {len(raw_steps)} steps; refusing anything over {MAX_STEPS}"
            )

        steps: list[Step] = []
        for index, raw in enumerate(raw_steps):
            if not isinstance(raw, dict):
                raise PlanRejected(f"step {index + 1} is not an object")

            name = str(raw.get("skill") or "").strip()
            skill = registry.get(name)
            if skill is None:
                # The model invented a capability. Refuse the whole plan rather than
                # silently dropping the step and running a plan that no longer does
                # what its preview said it would.
                raise PlanRejected(f"step {index + 1} uses unknown skill '{name}'")

            args = raw.get("args") or {}
            if not isinstance(args, dict):
                raise PlanRejected(f"step {index + 1} has non-object args")

            missing = [key for key in skill.required if key not in args]
            if missing:
                raise PlanRejected(
                    f"step {index + 1} ({name}) is missing {', '.join(missing)}"
                )

            steps.append(
                Step(
                    id=f"s{index + 1}",
                    skill=name,
                    args=args,
                    why=str(raw.get("why") or ""),
                    summary=skill.summarise(args),
                    level=skill.level,
                )
            )

        return Plan(
            id=uuid.uuid4().hex[:12],
            goal=goal,
            rationale=str(payload.get("rationale") or ""),
            steps=steps,
        )

    # ---- approval ---------------------------------------------------------

    async def request_approval(
        self, plan: Plan, timeout: float = 180.0, correlation_id: str | None = None
    ) -> bool:
        if not plan.needs_approval:
            plan.approved = True
            return True

        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()
        self._pending[plan.id] = future

        # The correlation id is what tells the Voice agent this turn began by speaking,
        # and therefore that the approval should be asked aloud. Publishing without it
        # leaves a spoken request waiting silently for a click that will never come.
        await bus.publish(
            "plan.approval",
            plan.to_json(),
            source="planner",
            correlation_id=correlation_id,
        )
        try:
            plan.approved = await asyncio.wait_for(future, timeout)
        except TimeoutError:
            plan.approved = False
            plan.status = "declined"
            await bus.publish(
                "plan.expired",
                {"planId": plan.id},
                source="planner",
                correlation_id=correlation_id,
            )
        finally:
            self._pending.pop(plan.id, None)
        return plan.approved

    def resolve(self, plan_id: str, approved: bool) -> bool:
        future = self._pending.get(plan_id)
        if future is None or future.done():
            return False
        future.set_result(approved)
        return True

    # ---- execution --------------------------------------------------------

    async def execute(
        self, plan: Plan, *, correlation_id: str | None = None, final: bool = True
    ) -> Plan:
        if plan.needs_approval and not plan.approved:
            plan.status = "declined"
            return plan

        plan.status = "running"
        await bus.publish(
            "plan.started", plan.to_json(), source="planner", correlation_id=correlation_id
        )

        for step in plan.steps:
            step.status = StepStatus.RUNNING
            await self.working(step.summary, correlation_id)
            await bus.publish(
                "plan.step",
                {"planId": plan.id, "step": step.to_json()},
                source="planner",
                correlation_id=correlation_id,
            )

            try:
                step.result = await registry.run(
                    step.skill,
                    step.args,
                    actor="planner",
                    correlation_id=correlation_id,
                    # Level 4 ignores this and confirms again at the moment it runs.
                    preapproved_by=plan.id if plan.approved else None,
                )
                step.status = StepStatus.DONE
            except (SkillError, PermissionDenied) as exc:
                step.status = StepStatus.FAILED
                step.error = str(exc)
            except Exception as exc:
                log.exception("step %s failed", step.id)
                step.status = StepStatus.FAILED
                step.error = f"{exc.__class__.__name__}: {exc}"

            await bus.publish(
                "plan.step",
                {"planId": plan.id, "step": step.to_json()},
                source="planner",
                correlation_id=correlation_id,
            )

            if step.status is StepStatus.FAILED:
                # Stop rather than pressing on. Later steps were planned assuming this
                # one worked, and running them anyway is how a tidy-up turns into a mess.
                for later in plan.steps[plan.steps.index(step) + 1 :]:
                    later.status = StepStatus.SKIPPED
                plan.status = "failed"
                break
        else:
            plan.status = "completed"

        await self.set_state(AgentState.IDLE)
        if final:
            # Suppressed mid-loop: the agent loop calls this once per round, and
            # announcing the task finished after every round would have the HUD clear
            # the plan card while the task is still going.
            await bus.publish(
                "plan.finished",
                plan.to_json(),
                source="planner",
                correlation_id=correlation_id,
            )
        return plan

    async def pursue(
        self,
        goal: str,
        *,
        history: list[Message] | None = None,
        context: str = "",
        correlation_id: str | None = None,
    ) -> str:
        """Work at a goal until it is done, not until the first batch of steps runs.

        The old behaviour was single-shot: one model call produced one set of tool
        calls, they ran, and that was the turn. Anything needing "look, then decide"
        — search, read the results, pick one — stopped after the looking and waited to
        be told again.

        This is the loop instead. Each round sees everything already done and its
        results, so the model can branch on what it found. When it stops calling tools,
        whatever it says is the answer.
        """
        plan: Plan | None = None
        progress: list[str] = []
        # Every (skill, arguments) pair already carried out, so the loop can refuse to
        # run the same call twice however many times the model proposes it.
        done_calls: set[str] = set()
        repeated: list[str] = []
        # Consecutive rounds that ran nothing. One is a stumble worth nudging past; two
        # means it is genuinely stuck and more rounds will not help.
        barren = 0
        # Levels 0 and 1 never need asking, so anything at or below that is covered
        # from the start.
        approved_risk = 1

        for round_number in range(MAX_ROUNDS):
            # Everything done so far, so the next decision is made in full knowledge of
            # it. This is also what stops context being lost between steps.
            so_far = ""
            if progress:
                so_far = (
                    "\n\nSteps already carried out in this task, with what they "
                    "returned. Continue from here — do not repeat them:\n"
                    + "\n".join(progress)
                    + "\n\nIf the goal is now met, reply in plain text with the answer "
                    "and call no further tools."
                )

            try:
                proposed, reply = await self.propose(
                    goal,
                    history=history,
                    context=context + so_far,
                    correlation_id=correlation_id,
                )
            except PlanRejected as exc:
                log.info("round %d rejected: %s", round_number + 1, exc)
                break

            if proposed is None:
                # No tools called: the model considers the job done and this is its
                # answer. On the first round that just means it was a question.
                if reply:
                    return reply
                break

            if plan is None:
                plan = proposed
            else:
                # Fold the new steps into the running plan so the HUD shows one task
                # rather than a flicker of separate ones.
                offset = len(plan.steps)
                for index, step in enumerate(proposed.steps):
                    step.id = f"s{offset + index + 1}"
                plan.steps.extend(proposed.steps)
                # `propose` registers whatever it produced; once its steps live on the
                # running plan, leaving it registered would show one task as several.
                self.plans.pop(proposed.id, None)
                self.plans[plan.id] = plan

            if len(plan.steps) > MAX_TOTAL_STEPS:
                log.info("stopping: %d steps is more than this should take", len(plan.steps))
                break

            # A model that cannot work out its next move will happily propose the call
            # it just made, round after round, until the loop runs out. Asking it not
            # to in the prompt is not a guarantee — observed six identical directory
            # listings in one task — so identical calls are refused here instead.
            fresh = []
            for step in proposed.steps:
                signature = _signature(step)
                if signature in done_calls:
                    log.info("round %d: dropping repeat of %s", round_number + 1, step.summary)
                    step.status = StepStatus.SKIPPED
                    step.error = "already done earlier in this task"
                    repeated.append(step.summary)
                else:
                    done_calls.add(signature)
                    fresh.append(step)

            if not fresh:
                # Every proposal was something already carried out. Ending the task here
                # was too harsh: asked to "open YouTube and play a song", the model
                # re-proposed the open, and stopping on that meant it never reached the
                # playing — the user got "I did not actually play any song", which is
                # the one-step-and-stops complaint all over again. So say plainly what
                # happened and let it try once more; only a second barren round stops.
                barren += 1
                log.info(
                    "round %d proposed only repeats (%d in a row)", round_number + 1, barren
                )
                if barren >= 2:
                    log.info("stopping: two rounds running produced nothing new")
                    break
                progress.append(
                    "- (nothing new was run: every step proposed had already been done. "
                    "Those steps are finished — move on to the part of the goal that is "
                    "still outstanding, or say plainly what is stopping you.)"
                )
                continue

            barren = 0
            proposed.steps = fresh

            # Approve once for the task, not once per round. Being asked again every
            # time the loop looks at its own results would make a four-round task four
            # prompts — which is how people learn to click Allow without reading.
            # A round that raises the risk above what was approved does ask again.
            if proposed.risk > approved_risk:
                if not await self.request_approval(proposed, correlation_id=correlation_id):
                    plan.status = "declined"
                    return self.summarise(plan)
                approved_risk = proposed.risk

            plan.approved = True
            proposed.approved = True
            await self.execute(proposed, correlation_id=correlation_id, final=False)

            for step in proposed.steps:
                outcome = (
                    _clip(step.result)
                    if step.status is StepStatus.DONE
                    else f"FAILED — {step.error}"
                )
                progress.append(f"- {step.summary}\n  -> {outcome}")

            if any(s.status is StepStatus.FAILED for s in proposed.steps):
                # Later rounds would be planned on top of something that did not
                # happen. Stop and report honestly instead.
                plan.status = "failed"
                break

        if plan is None:
            return ""

        # A turn where every proposal was a repeat did nothing at all, and reporting on
        # the steps that ran *earlier* makes it read as fresh success. Asked three times
        # running to play a playlist, Helios replied "I played Trending Now India" word
        # for word each time, while nothing was playing. Say what is true instead.
        if not any(step.status is StepStatus.DONE for step in plan.steps):
            log.info("nothing new ran this turn; not re-reporting earlier work")
            return (
                "I did not manage to do anything new there — everything I came up with "
                "was something I had already tried. Tell me the next step you want and "
                "I will take it from there."
            )

        if plan.status == "running":
            plan.status = "completed"
        await bus.publish(
            "plan.finished", plan.to_json(), source="planner", correlation_id=correlation_id
        )
        return await self.report(plan, correlation_id=correlation_id)

    async def report(self, plan: Plan, *, correlation_id: str | None = None) -> str:
        """Answer the user's actual question using what the steps returned.

        Without this the reply is a list of what Helios did — "List running processes"
        in answer to "which processes are using the most memory". The results are in
        hand; the last step is turning them back into a sentence.
        """
        fallback = self.summarise(plan)
        produced = [
            s for s in plan.steps if s.status is StepStatus.DONE and s.result is not None
        ]
        if not produced or plan.status == "declined":
            return fallback

        transcript = "\n\n".join(
            f"Step: {s.summary}\nResult: {_clip(s.result)}" for s in produced
        )
        if plan.status == "failed":
            failed = next((s for s in plan.steps if s.status is StepStatus.FAILED), None)
            if failed:
                transcript += f"\n\nStep: {failed.summary}\nFailed: {failed.error}"

        try:
            reply = "".join(
                [
                    chunk.delta
                    async for chunk in router.chat(
                        [
                            Message(
                                "user",
                                f"The user asked: {plan.goal}\n\n"
                                f"You ran these steps and got these results:\n\n{transcript}\n\n"
                                f"Answer their question directly from the results.",
                            )
                        ],
                        task="conversation",
                        system=REPORT_PROMPT,
                        temperature=0.3,
                        max_tokens=700,
                        correlation_id=correlation_id,
                    )
                ]
            ).strip()
        except (RouterError, ProviderError) as exc:
            log.info("could not synthesise a report: %s", exc)
            return fallback

        return reply or fallback

    def summarise(self, plan: Plan) -> str:
        """What to tell the user once the plan has run. Reports, never promises."""
        done = [s for s in plan.steps if s.status is StepStatus.DONE]
        failed = [s for s in plan.steps if s.status is StepStatus.FAILED]
        skipped = [s for s in plan.steps if s.status is StepStatus.SKIPPED]

        if plan.status == "declined":
            return "Plan declined. Nothing was changed."

        lines = [s.summary for s in done]
        if failed:
            lines.append(f"Failed: {failed[0].summary} — {failed[0].error}")
        if skipped:
            lines.append(f"{len(skipped)} later step{'s' if len(skipped) > 1 else ''} not run.")
        if not lines:
            return "Nothing was done."
        return "\n".join(lines)

    def recent(self, limit: int = 10) -> list[dict[str, Any]]:
        plans = sorted(self.plans.values(), key=lambda p: p.created, reverse=True)
        return [p.to_json() for p in plans[:limit]]


# --------------------------------------------------------------------------

HISTORY_TURNS = 8


def _recent(history: list[Message]) -> list[Message]:
    """The last few turns, so pronouns have something to point at.

    Bounded because a planning call carries the whole skill catalogue as well, and an
    unbounded transcript is how a long session starts silently truncating the tools.
    """
    usable = [m for m in history if m.role in ("user", "assistant") and m.content.strip()]
    return usable[-HISTORY_TURNS:]


def _signature(step: Step) -> str:
    """Identity of a call: the skill plus its arguments.

    Argument order varies between rounds even when the call is the same, so the keys
    are sorted before comparing.
    """
    try:
        args = json.dumps(step.args, sort_keys=True, default=str)
    except (TypeError, ValueError):
        args = str(sorted(step.args.items()))
    return f"{step.skill}({args})"


def _clip(result: Any) -> str:
    """Render a step result compactly enough to fit in a follow-up prompt."""
    try:
        text = json.dumps(result, default=str, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(result)
    if len(text) > MAX_RESULT_CHARS:
        return f"{text[:MAX_RESULT_CHARS]}… (truncated)"
    return text


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def _parse_json(raw: str) -> dict[str, Any]:
    """Pull an object out of a model reply, tolerating fences and stray prose."""
    text = raw.strip()
    if not text:
        raise ValueError("empty response")

    fenced = _FENCE.search(text)
    if fenced:
        text = fenced.group(1).strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("no JSON object found") from None
        parsed = json.loads(text[start : end + 1])

    if not isinstance(parsed, dict):
        raise ValueError("expected a JSON object")
    return parsed
