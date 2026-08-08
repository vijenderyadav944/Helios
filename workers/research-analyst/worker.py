"""Research Analyst — a first-party worker.

Written against the SDK only. It imports nothing from Helios, touches no file directly,
and would run unchanged against a different Helios version — which is the property the
whole Workforce layer exists to provide.
"""

from __future__ import annotations

from helios_worker import Question, TaskResult, Worker, tool


class ResearchAnalyst(Worker):
    id = "research.analyst"

    async def on_start(self, ctx) -> None:
        await ctx.notify("Research Analyst ready")

    @tool(
        "Research a topic on the web and return findings with the pages they came from",
        permissions=["browser.navigate", "memory.write"],
    )
    async def research_topic(self, ctx, topic: str, depth: int = 3) -> dict:
        results = await ctx.browser.search(topic)
        pages = (results or {}).get("results", [])[: max(1, min(depth, 8))]

        # Recording what was actually read, separately from what is concluded from it.
        # A finding whose source cannot be named is a guess, and should be visible as one.
        sources = [p.get("url", "") for p in pages if p.get("url")]
        await ctx.memory.remember(
            f"research:{topic}", {"sources": sources}, scope="project"
        )
        return {"topic": topic, "sources": sources, "pagesRead": len(sources)}

    @tool(
        "Check whether a claim is supported by a specific source",
        permissions=["browser.navigate"],
    )
    async def check_source(self, ctx, url: str, claim: str) -> dict:
        page = await ctx.browser.open(url)
        verdict = await ctx.think(
            f"Does this page support the claim?\n\nClaim: {claim}\n\n"
            f"Page: {str(page)[:4000]}\n\n"
            f"Answer 'supported', 'contradicted' or 'not addressed', then one sentence.",
            task="reasoning",
        )
        return {"url": url, "claim": claim, "verdict": verdict.strip()}

    async def on_task(self, ctx, task):
        topic = task.get("topic") or task.goal
        if not topic or len(topic.strip()) < 3:
            return Question("What should I research?")

        found = await self.research_topic(ctx, topic)
        if not found["sources"]:
            # Nothing was read, so there is nothing to report. Saying so is the whole
            # job here — a summary written from no sources is exactly the failure this
            # worker exists to avoid.
            return TaskResult(
                summary=f"I could not open any sources for '{topic}', so I have nothing "
                        f"to report. The search returned no usable pages.",
                data=found,
                confident=False,
            )

        write_up = await ctx.think(
            f"Write a short brief on '{topic}' using only these sources: "
            f"{found['sources']}. Attribute each claim. Say where they disagree.",
            task="reasoning",
        )
        return TaskResult(summary=write_up, data=found, sources=found["sources"])
