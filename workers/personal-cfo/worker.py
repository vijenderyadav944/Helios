"""Personal CFO — reads statements, reports where the money went.

Arithmetic is done in Python, never asked of a model. A model that adds up a column of
figures will occasionally be confidently wrong, and a budget that is wrong is worse
than no budget.
"""

from __future__ import annotations

import csv
import io
import statistics
from collections import defaultdict

from helios_worker import Question, TaskResult, Worker, tool

# Below this many months of history, a forecast is extrapolating from noise. Saying so
# is more useful than producing a number with false authority.
MIN_MONTHS_TO_FORECAST = 3


class PersonalCFO(Worker):
    id = "personal.cfo"

    @tool(
        "Read a statement export (CSV) and break spending down by category and month",
        permissions=["file.read", "memory.write"],
    )
    async def analyse_spending(self, ctx, path: str) -> dict:
        raw = await ctx.files.read(path)
        rows = _parse(raw)
        if not rows:
            return {"path": path, "error": "no rows with a date and an amount were found"}

        by_month: dict[str, float] = defaultdict(float)
        by_payee: dict[str, float] = defaultdict(float)
        income = 0.0
        for row in rows:
            if row["amount"] < 0:
                by_month[row["month"]] += -row["amount"]
                by_payee[row["payee"]] += -row["amount"]
            else:
                income += row["amount"]

        top = sorted(by_payee.items(), key=lambda kv: -kv[1])[:8]
        await ctx.memory.remember(
            f"spending:{path}",
            {"months": dict(by_month), "topPayees": dict(top)},
            scope="project",
        )
        return {
            "path": path,
            "transactions": len(rows),
            "months": {m: round(v, 2) for m, v in sorted(by_month.items())},
            "spent": round(sum(by_month.values()), 2),
            "received": round(income, 2),
            "topPayees": [{"payee": p, "spent": round(v, 2)} for p, v in top],
        }

    @tool(
        "Categorise a merchant, applying any correction the user has made before",
        permissions=["memory.write"],
    )
    async def categorise(self, ctx, payee: str) -> dict:
        """Corrections win over the model, always.

        A user who has already said "Zomato is groceries" should never be asked again,
        and should never see it classified as dining again. Re-deciding something the
        user has settled is how an assistant feels like it is not listening.
        """
        learned = await ctx.corrections(payee)
        settled = learned.for_subject(payee)
        if settled is not None:
            return {
                "payee": payee,
                "category": settled.should_be,
                "source": "you told me",
                "settled": learned.settled(payee),
            }

        guess = await ctx.think(
            f"{learned.as_prompt()}\n\n"
            f"One or two words: what category of spending is '{payee}'?",
            task="fast",
        )
        return {"payee": payee, "category": guess.strip().split("\n")[0][:40],
                "source": "guessed"}

    @tool(
        "Record that a merchant was categorised wrongly, so it is not repeated",
        permissions=["memory.write"],
    )
    async def correct_category(self, ctx, payee: str, should_be: str, was: str = "") -> dict:
        await ctx.learn(payee, should_be, was=was, note="merchant category")
        return {"payee": payee, "category": should_be, "learned": True,
                "note": f"{payee} will be counted as {should_be} from now on"}

    @tool(
        "Project the next few months from the spending already analysed",
        permissions=["file.read"],
    )
    async def forecast_months(self, ctx, path: str, ahead: int = 3) -> dict:
        history = await self.analyse_spending(ctx, path)
        months = history.get("months") or {}
        if len(months) < MIN_MONTHS_TO_FORECAST:
            return {
                "forecast": None,
                "why": (
                    f"only {len(months)} month(s) of history — at least "
                    f"{MIN_MONTHS_TO_FORECAST} are needed before a projection means "
                    f"anything. Anything sooner would be one month repeated."
                ),
            }

        values = list(months.values())
        typical = statistics.median(values)          # median, so one holiday does not set the budget
        spread = statistics.pstdev(values)
        return {
            "monthsOfHistory": len(values),
            "typicalMonth": round(typical, 2),
            "variability": round(spread, 2),
            "forecast": [round(typical, 2) for _ in range(max(1, min(ahead, 12)))],
            "range": [round(typical - spread, 2), round(typical + spread, 2)],
        }

    async def on_task(self, ctx, task):
        path = task.get("path")
        if not path:
            return Question(
                "Which statement export should I read? Give me the path to a CSV."
            )
        summary = await self.analyse_spending(ctx, path)
        if summary.get("error"):
            return TaskResult(summary=f"I could not use {path}: {summary['error']}",
                              data=summary, confident=False)
        note = await ctx.think(
            f"Summarise this spending for its owner in three sentences. Use only these "
            f"figures, invent nothing: {summary}"
        )
        return TaskResult(summary=note, data=summary, sources=[path])


def _parse(raw: str) -> list[dict]:
    """Tolerant CSV reading — real exports differ in column names and sign conventions."""
    rows: list[dict] = []
    reader = csv.DictReader(io.StringIO(raw))
    for record in reader:
        lower = { (k or "").strip().lower(): (v or "").strip() for k, v in record.items() }
        date = _first(lower, ("date", "transaction date", "posted", "value date"))
        payee = _first(lower, ("description", "payee", "details", "narrative", "merchant"))
        amount = _amount(lower)
        if not date or amount is None:
            continue
        rows.append({"month": date[:7], "payee": payee or "unknown", "amount": amount})
    return rows


def _first(row: dict, names: tuple[str, ...]) -> str:
    for name in names:
        if row.get(name):
            return row[name]
    return ""


def _amount(row: dict) -> float | None:
    # Some exports use one signed column, others separate debit and credit.
    for name in ("amount", "value", "transaction amount"):
        if row.get(name):
            try:
                return float(row[name].replace(",", "").replace("£", "").replace("$", ""))
            except ValueError:
                return None
    debit, credit = row.get("debit", ""), row.get("credit", "")
    try:
        if debit:
            return -abs(float(debit.replace(",", "")))
        if credit:
            return abs(float(credit.replace(",", "")))
    except ValueError:
        return None
    return None
