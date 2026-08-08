"""Salesforce Architect.

The governor-limit checks are static analysis, not model opinion. "Is this SOQL inside
a loop" has a right answer that can be computed, and computing it means the finding is
the same every time it is asked.
"""

from __future__ import annotations

import re

from helios_worker import Question, TaskResult, Worker, tool

SOQL = re.compile(r"\[\s*SELECT\b", re.I)
DML = re.compile(r"\b(?:insert|update|delete|upsert|undelete)\s+\w", re.I)
LOOP = re.compile(r"\b(?:for|while)\s*\(")
# Anything without this is a trigger that will fail the moment two records arrive
# together, which is the single most common Salesforce defect.
BULK_SAFE = re.compile(r"\bTrigger\.new\b|\bList<|\bMap<", re.I)


class SalesforceArchitect(Worker):
    id = "salesforce.architect"

    @tool(
        "Review an Apex class or trigger for governor-limit and bulkification problems",
        permissions=["file.read"],
    )
    async def review_apex(self, ctx, path: str) -> dict:
        source = await ctx.files.read(path)
        lines = source.splitlines()

        findings: list[dict] = []
        depth = 0
        for number, line in enumerate(lines, 1):
            stripped = line.strip()
            if LOOP.search(stripped):
                depth += 1
            if depth > 0 and SOQL.search(stripped):
                findings.append({
                    "line": number, "severity": "high", "rule": "soql-in-loop",
                    "detail": "A query inside a loop hits the 100-query limit at 100 records.",
                })
            if depth > 0 and DML.search(stripped):
                findings.append({
                    "line": number, "severity": "high", "rule": "dml-in-loop",
                    "detail": "DML inside a loop hits the 150-statement limit.",
                })
            if stripped.startswith("}") and depth > 0:
                depth -= 1

        is_trigger = "trigger" in path.lower() or source.lstrip().lower().startswith("trigger")
        if is_trigger and not BULK_SAFE.search(source):
            findings.append({
                "line": 1, "severity": "medium", "rule": "not-bulkified",
                "detail": "No sign of collection handling — this will break on a bulk load.",
            })

        return {
            "path": path,
            "lines": len(lines),
            "findings": findings,
            "clean": not findings,
        }

    @tool(
        "Find which files reference a given object or class",
        permissions=["file.search", "file.read"],
    )
    async def map_dependencies(self, ctx, root: str, symbol: str) -> dict:
        listing = await ctx.files.list(root)
        entries = (listing or {}).get("entries", [])
        referencing: list[str] = []
        for entry in entries:
            name = entry if isinstance(entry, str) else entry.get("name", "")
            if not name.endswith((".cls", ".trigger", ".xml", ".js")):
                continue
            try:
                body = await ctx.files.read(f"{root}/{name}")
            except Exception:
                continue
            if symbol.lower() in body.lower():
                referencing.append(name)
        return {"symbol": symbol, "referencedBy": referencing, "scanned": len(entries)}

    async def on_task(self, ctx, task):
        path = task.get("path")
        if not path:
            return Question("Which Apex file should I review? Give me its path.")

        review = await self.review_apex(ctx, path)
        if review["clean"]:
            return TaskResult(
                summary=f"{path} has no governor-limit or bulkification problems that "
                        f"static analysis can see. That is not the same as correct — it "
                        f"means nothing matched the rules I check.",
                data=review, sources=[path],
            )
        worst = [f for f in review["findings"] if f["severity"] == "high"]
        return TaskResult(
            summary=f"{len(review['findings'])} issue(s) in {path}, "
                    f"{len(worst)} of them serious. First: line "
                    f"{review['findings'][0]['line']} — {review['findings'][0]['detail']}",
            data=review, sources=[path],
        )
