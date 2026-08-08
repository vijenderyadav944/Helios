"""Freelancer Hunter.

Drafts, never sends. Sending is an irreversible outward-facing act on the user's
reputation, and no ranking score is good enough to make that decision for them.
"""

from __future__ import annotations

from helios_worker import Question, TaskResult, Worker, tool


class FreelancerHunter(Worker):
    id = "freelance.hunter"

    @tool(
        "Search a job board for work matching a set of skills, ranked by fit",
        permissions=["browser.navigate", "memory.read"],
    )
    async def find_work(self, ctx, query: str, limit: int = 10) -> dict:
        known = await ctx.memory.recall("skills rate availability", scope="global")
        results = await ctx.browser.search(query)
        listings = (results or {}).get("results", [])[: max(1, min(limit, 25))]

        if not listings:
            return {"query": query, "listings": [], "note": "the search returned nothing"}

        ranked = await ctx.think(
            f"Rank these listings for a freelancer whose background is: {known or 'unstated'}.\n"
            f"Listings: {listings}\n\n"
            f"For each, give a fit score 1-10 and one line on why. Score honestly — a "
            f"list where everything scores 8 is useless. Put poor fits last and say so.",
            task="reasoning",
        )
        return {"query": query, "found": len(listings), "ranked": ranked,
                "listings": listings}

    @tool(
        "Draft a proposal for one listing and save it for review",
        permissions=["file.write", "memory.read"],
    )
    async def draft_proposal(self, ctx, listing: str, path: str) -> dict:
        background = await ctx.memory.recall("skills experience rate", scope="global")
        draft = await ctx.think(
            f"Write a short proposal for this listing:\n{listing}\n\n"
            f"The freelancer's background: {background or 'unstated'}\n\n"
            f"Specific, no flattery, no filler. Say what you would do first and what "
            f"you would need from them. If the background does not fit the listing, say "
            f"that instead of writing a proposal.",
            task="reasoning",
        )
        await ctx.files.write(path, draft)
        # Stated on every draft: the worker has file.write, not the ability to send.
        return {"path": path, "draft": draft, "sent": False,
                "note": "saved for your review — nothing has been sent"}

    async def on_task(self, ctx, task):
        query = task.get("query") or task.goal
        if not query or len(query.strip()) < 4:
            return Question("What kind of work should I look for?")

        found = await self.find_work(ctx, query)
        if not found.get("listings"):
            return TaskResult(
                summary=f"No listings came back for '{query}'. Either the board returned "
                        f"nothing or the search terms are too narrow.",
                data=found, confident=False,
            )
        return TaskResult(summary=found["ranked"], data=found)
