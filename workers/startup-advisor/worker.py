"""Startup Advisor.

Delegates market evidence to whoever can actually read the web, rather than inventing
it. An advisor that produces market sizes from a language model is producing fiction
with a decimal point in it.
"""

from __future__ import annotations

from helios_worker import Question, TaskResult, Worker, tool


class StartupAdvisor(Worker):
    id = "startup.advisor"

    @tool(
        "Name the assumption that would sink the idea if it turned out to be false",
        permissions=["memory.write"],
    )
    async def find_riskiest_assumption(self, ctx, idea: str) -> dict:
        answer = await ctx.think(
            f"Idea: {idea}\n\n"
            f"List the three assumptions this idea depends on. For each, say what would "
            f"be true if it were false. Then name the single riskiest one — riskiest "
            f"meaning cheapest to be wrong about *late*. Be blunt.",
            task="reasoning",
        )
        await ctx.memory.remember(f"assumptions:{idea[:40]}", answer, scope="project")
        return {"idea": idea, "analysis": answer}

    @tool("Cut an idea down to the smallest thing worth building", permissions=[])
    async def scope_mvp(self, ctx, idea: str, riskiest: str = "") -> dict:
        answer = await ctx.think(
            f"Idea: {idea}\nRiskiest assumption: {riskiest or 'not yet identified'}\n\n"
            f"Describe the smallest thing that would test that assumption, and what "
            f"result would kill the idea. No feature lists, no roadmap — one build, "
            f"one question answered.",
            task="reasoning",
        )
        return {"idea": idea, "mvp": answer}

    async def on_task(self, ctx, task):
        idea = task.get("idea") or task.goal
        if not idea or len(idea.strip()) < 8:
            return Question("What is the idea? A sentence is enough to start.")

        assumptions = await self.find_riskiest_assumption(ctx, idea)

        # Evidence is somebody else's job. Delegating by capability rather than by id
        # means a better researcher, once installed, gets this work without changing
        # a line here.
        evidence: dict | None = None
        try:
            evidence = await ctx.delegate(
                "research.analyst",
                f"Who already sells something like this, and what do they charge? {idea}",
            )
        except Exception as exc:
            # Losing the evidence step weakens the advice; pretending it happened would
            # be worse. Say which half is missing.
            await ctx.notify(f"no researcher available: {exc}", level="warn")

        mvp = await self.scope_mvp(ctx, idea, assumptions["analysis"][:400])
        return TaskResult(
            summary=mvp["mvp"],
            data={"assumptions": assumptions, "mvp": mvp, "evidence": evidence},
            confident=evidence is not None,
        )
