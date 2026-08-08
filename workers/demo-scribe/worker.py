"""Demo Scribe — a Helios worker."""

from __future__ import annotations

from helios_worker import Question, TaskResult, Worker, tool


class DemoScribe(Worker):
    id = "demo.scribe"

    @tool(
        "Say what this does, written for a model choosing between tools",
        permissions=["memory.read"],
    )
    async def do_something(self, ctx, subject: str) -> dict:
        # Everything reaches the machine through ctx: ctx.files, ctx.browser,
        # ctx.memory, ctx.think. Importing os or requests here would be refused.
        known = await ctx.memory.recall(subject)
        return {"subject": subject, "recalled": len(known)}

    async def on_task(self, ctx, task):
        subject = task.get("subject") or task.goal
        if not subject:
            # Ask rather than guess. The answer comes back to this step.
            return Question("What should I work on?")
        found = await self.do_something(ctx, subject)
        return TaskResult(summary=f"Looked at {subject}.", data=found)
