# Helios Workforce — architecture

An operating system for AI workers. Helios Core supplies memory, permissions,
orchestration, tools, models, messaging and audit. Workers supply expertise.

The governing constraint, and the reason this document exists:

> **Adding a capability must never require editing Helios.**
> New expertise arrives as an installed package, not as a pull request against core.

Everything below is judged against that sentence.

---

## 0. What already exists

This is not a greenfield design. Helios Core is built and running — 427 tests, a
hash-chained audit log, a 42-provider model router with a privacy-tier boundary, an
Obsidian-backed memory vault, an async event bus, a permission engine with levels 0–4,
and 43 skills. Workforce is a **layer above that**, not a replacement.

| Core service | Status | What Workforce adds |
|---|---|---|
| Permission engine | built | per-worker capability grants, install-time review |
| Model router | built | capability-based routing requests from workers |
| Memory (vault + FTS) | built | three memory scopes, project memory |
| Event bus | built | typed worker message envelopes |
| Audit log | built | worker attribution on every record |
| Skill registry | built | dynamic registration from packages |
| Agents (14) | built | become *system* workers alongside installed ones |

The existing 14 agents are re-expressed as built-in workers. They keep working; they
just stop being a special case.

---

## 1. System architecture

```
┌──────────────────────────────────────────────────────────────┐
│  Surfaces        HUD (React)   Marketplace   CLI   Devices   │
└───────────────────────────┬──────────────────────────────────┘
                            │  loopback HTTP + WS, token-gated
┌───────────────────────────▼──────────────────────────────────┐
│                        HELIOS CORE                           │
│                                                              │
│  Orchestrator ── Collaboration Engine ── Scheduler           │
│       │                  │                                   │
│  ┌────▼──────┐   ┌───────▼───────┐   ┌──────────────┐        │
│  │ Permission│   │  Event Bus    │   │ Model Router │        │
│  │  Engine   │   │  (typed msgs) │   │ (privacy tier)│       │
│  └────┬──────┘   └───────┬───────┘   └──────┬───────┘        │
│       │                  │                  │                │
│  ┌────▼──────────────────▼──────────────────▼───────┐        │
│  │            Worker Runtime (sandboxed)            │        │
│  └────┬─────────────────────────────────────────────┘        │
│       │                                                      │
│  ┌────▼──────┐   ┌──────────────┐   ┌──────────────┐        │
│  │  Memory   │   │  Tool Host   │   │  Audit Log   │        │
│  │ 3 scopes  │   │ (skills)     │   │ hash-chained │        │
│  └───────────┘   └──────────────┘   └──────────────┘        │
└───────────────────────────┬──────────────────────────────────┘
                            │
┌───────────────────────────▼──────────────────────────────────┐
│  Worker Store  ──  local registry  ──  remote registries     │
│  installed packages under %LOCALAPPDATA%\Helios\workers\     │
└──────────────────────────────────────────────────────────────┘
```

**The one rule.** A worker never imports another worker, never opens a socket, never
touches the filesystem directly, and never calls a model directly. Every one of those
goes through a Core API that checks permissions and writes an audit record. A worker
that could bypass Core would make the permission system decorative.

---

## 2. Folder structure

```
core/helios/
  workforce/
    manifest.py         worker.yaml schema + validation
    package.py          load, verify, unpack a .hwk package
    runtime.py          instantiate and supervise a worker
    registry.py         installed workers, versions, grants
    store.py            install / update / uninstall / search / publish
    messages.py         TaskRequest, TaskResult, Question, Delegation…
    collaboration.py    delegation graph, team assembly
    sandbox.py          import guard, resource limits
sdk/
  helios_worker/        the SDK workers import (published separately)
    __init__.py         Worker, tool, on_message
    context.py          WorkerContext — the only door to Core
    memory.py           global / project / private scopes
    testing.py          harness so worker authors can test offline
workers/                first-party packages, one folder each
  salesforce-architect/
    worker.yaml
    prompt.md
    tools/
    skills/
    workflows/
    ui/
apps/desktop/src/
  marketplace/          browse, detail, install, permission review
```

---

## 3. Worker package format

A package is a directory (dev) or a `.hwk` tar (distribution) — OCI-like in spirit:
content-addressed layers, a signed manifest, reproducible digest.

```yaml
# worker.yaml
apiVersion: workforce/v1
id: salesforce.architect          # reverse-DNS, globally unique
name: Salesforce Architect
version: 1.2.0                    # semver, immutable once published
author: helios
license: Apache-2.0
category: engineering
description: Expert Salesforce consultant and architect.

runtime:
  sdk: ">=1.0,<2.0"               # SDK compatibility range
  entrypoint: worker.py:Architect

identity:
  role: Principal Salesforce Architect
  voice: precise, cites metadata, never guesses org state

goals:
  - Answer org questions from real metadata, never from memory of other orgs
  - Flag governor-limit risks before they ship

permissions:                      # requested; the user grants at install
  - id: file.read
    reason: Read Apex classes and metadata XML from the local project
  - id: browser.navigate
    reason: Open Salesforce documentation for a cited rule
  - id: net.fetch
    scope: ["*.salesforce.com", "developer.salesforce.com"]
    reason: Query the Tooling API for org metadata

memory:
  global: read                    # none | read | write
  project: write
  private: write

models:
  reasoning: {min_context: 32000}
  code:      {prefers: ["deepseek", "anthropic"]}

skills: [apex, soql, validation-rules, lwc]
tools:  [analyze_apex, generate_soql, review_metadata, map_dependencies]
dependencies:
  workers: []                     # other workers it delegates to
  services: [browser, memory]

ui:
  panels: [ui/dependency-graph.html]

workflows:
  - id: org-health-check
    trigger: manual
    steps: [review_metadata, map_dependencies, analyze_apex]
```

**Why `reason` is required on every permission.** An install prompt that says
`file.read` teaches people to click Allow. One that says *"Read Apex classes from the
local project"* is a decision. The store refuses to publish a package whose permissions
lack reasons.

---

## 4. Worker SDK

```python
from helios_worker import Worker, tool, Question, TaskResult

class Architect(Worker):
    id = "salesforce.architect"

    @tool(
        "Analyse an Apex class for governor-limit risk",
        permissions=["file.read"],          # subset of the manifest, always
    )
    async def analyze_apex(self, ctx, path: str) -> dict:
        source = await ctx.files.read(path)          # gated, audited
        risky  = [l for l in source.splitlines() if "SOQL" in l and "for" in l]
        await ctx.memory.project.remember(
            f"apex-risk:{path}", {"queries_in_loops": len(risky)}
        )
        return {"path": path, "queriesInLoops": len(risky)}

    async def on_task(self, ctx, task):
        if not task.get("org"):
            # Never guess. Ask, and the answer resolves back to this step.
            return Question("Which org should I inspect — sandbox or production?")
        findings = await ctx.delegate(
            "research.analyst", "Find the current governor limits for Apex triggers"
        )
        return TaskResult(summary="...", data=findings)
```

`ctx` is the only door to Core. It exposes `ctx.files`, `ctx.browser`, `ctx.memory`,
`ctx.model`, `ctx.ask`, `ctx.delegate`, `ctx.notify`. Each call is permission-checked
against the *installed grant*, not the manifest request — a worker that asked for
`file.write` and was denied simply does not have `ctx.files.write`.

**Testing.** `helios_worker.testing` gives authors a fake context with recorded calls,
so a worker is unit-testable with no Helios running and no model spend.

---

## 5. Collaboration protocol

Six envelope types, all routed by Core, never worker-to-worker:

| Message | Direction | Semantics |
|---|---|---|
| `TaskRequest` | Core → Worker | do this; correlation id carries the task tree |
| `TaskResult` | Worker → Core | done, with structured data + a human summary |
| `Question` | Worker → Core → User | blocks this branch, resolves back to the step |
| `Delegation` | Worker → Core → Worker | hand a sub-goal to a capable worker |
| `Notification` | any → Core | non-blocking, for the activity feed |
| `ApprovalRequest` | Worker → Core → User | permission escalation, one decision |

```
User: "Build a SaaS business."
  Orchestrator assembles a team from installed workers' declared expertise
  ┌─ startup.advisor      TaskRequest  validate the idea
  │    └─ Delegation → research.analyst   market size, competitors
  ├─ product.manager      TaskRequest  scope an MVP   (blocked on advisor)
  └─ software.architect   TaskRequest  system design  (blocked on PM)
```

Team assembly is a matching problem, not a hardcoded list: the orchestrator scores
installed workers against the goal using their `identity.role`, `goals` and `skills`,
then builds a dependency graph. Installing a better Product Manager changes the team
with no code change — which is the whole point.

**Loop and cost control.** Every task carries a budget (tokens, wall-clock, delegation
depth). A delegation that would exceed depth is refused by Core, not by politeness.
Cycles are rejected at graph construction.

---

## 6. Memory architecture

Three scopes, one substrate (the Obsidian vault + FTS index that already exists):

| Scope | Lifetime | Visibility | Use |
|---|---|---|---|
| **Global** | permanent | every worker, read by default | who the user is, preferences, org facts |
| **Project** | per project | workers on that project | the shared workspace of a task tree |
| **Private** | per worker | that worker only | its own notes, caches, learned patterns |

Retrieval is hybrid: FTS5 keyword (always available) + vector similarity (when an
embedding provider is connected) + `[[wikilink]]` graph traversal for related notes.

**Hard-won rule, from a real incident.** Only *actions taken* go into working context.
A conversational reply written into memory gets recalled next turn, repeated, and
rewritten — a hallucination that survives restarts because every turn re-records it.
Worker memory writes are typed (`fact`, `outcome`, `preference`), and prose is not a type.

---

## 7. Permission and security architecture

Five levels, unchanged from Core: 0 read-only, 1 safe, 2 medium, 3 high, 4 critical.
Workers add three things:

1. **Install-time review.** The manifest's permissions, with their reasons, shown as one
   decision. Granted permissions are stored per worker, per version. A version bump that
   widens permissions re-prompts; one that narrows them does not.
2. **Runtime intersection.** Effective permission = manifest ∩ user grant ∩ level policy.
   A worker cannot escalate by asking nicely at runtime; it raises `ApprovalRequest`,
   which is a user decision with the same one-look preview a plan gets.
3. **Sandbox.** Workers run with an import guard (no `socket`, `subprocess`, `ctypes`,
   no `open()` — `ctx.files` instead), a wall-clock and token budget, and no ambient
   filesystem access. Third-party workers are the largest attack surface this product
   will ever have, and the honest position is that a Python import guard is *defence in
   depth, not a jail* — the roadmap moves untrusted workers to a subprocess with a real
   OS sandbox (job objects on Windows, seccomp on Linux) before the public registry opens.

Publishing requires a signed manifest; installing verifies the signature and the content
digest. Unsigned packages install only with an explicit `--allow-unsigned`.

---

## 8. Database schemas

SQLite, alongside the existing `memory.db`. The vault remains the source of truth for
memory; these tables are operational state.

```sql
CREATE TABLE workers (               -- installed packages
  id            TEXT PRIMARY KEY,    -- salesforce.architect
  version       TEXT NOT NULL,
  manifest      TEXT NOT NULL,       -- canonical yaml
  digest        TEXT NOT NULL,       -- sha256 of package content
  source        TEXT,                -- registry url or 'local'
  installed_at  REAL NOT NULL,
  enabled       INTEGER DEFAULT 1,
  signature     TEXT
);

CREATE TABLE worker_grants (         -- what the user actually allowed
  worker_id   TEXT NOT NULL,
  capability  TEXT NOT NULL,
  scope       TEXT,                  -- e.g. host allowlist
  granted_at  REAL NOT NULL,
  granted_for TEXT NOT NULL,         -- version at grant time
  PRIMARY KEY (worker_id, capability)
);

CREATE TABLE tasks (                 -- the task tree
  id           TEXT PRIMARY KEY,
  parent_id    TEXT REFERENCES tasks(id),
  root_id      TEXT NOT NULL,        -- fast whole-tree queries
  worker_id    TEXT NOT NULL,
  goal         TEXT NOT NULL,
  status       TEXT NOT NULL,        -- pending|running|blocked|done|failed
  budget_json  TEXT,
  created_at   REAL, finished_at REAL
);
CREATE INDEX tasks_root ON tasks(root_id, status);

CREATE TABLE messages (              -- the collaboration log
  id          TEXT PRIMARY KEY,
  task_id     TEXT REFERENCES tasks(id),
  kind        TEXT NOT NULL,         -- TaskRequest|TaskResult|Question|…
  from_worker TEXT, to_worker TEXT,
  payload     TEXT NOT NULL,
  ts          REAL NOT NULL
);

CREATE TABLE worker_ratings (
  worker_id TEXT, version TEXT, stars INTEGER CHECK(stars BETWEEN 1 AND 5),
  review    TEXT, ts REAL
);
```

---

## 9. API design

Existing surface stays; Workforce adds one namespace. All loopback, token-gated.

```
GET    /api/workers                      installed, with health and grants
POST   /api/workers/install              {id, version?, source?}  → permission review
POST   /api/workers/{id}/grants          approve the reviewed permissions
DELETE /api/workers/{id}                 uninstall (memory retained unless --purge)
POST   /api/workers/{id}/enable|disable
GET    /api/workers/{id}/manifest

GET    /api/store/search?q=&category=    federated across configured registries
GET    /api/store/workers/{id}           listing, versions, ratings, changelog
POST   /api/store/publish                signed package upload

POST   /api/tasks                        {goal}  → assembles a team, returns task tree
GET    /api/tasks/{id}                   status, children, messages
POST   /api/tasks/{id}/answer            resolve a Question
WS     /ws                               task.*, worker.*, message.* events
```

---

## 10. Worker lifecycle

```
 discover → install → review permissions → grant → enable
      ↑                                              │
   publish                                     load & validate
      │                                              │
   develop ← test (offline harness) ← iterate    instantiate
                                                     │
                                    ┌────────────────┴─────┐
                                 idle ⇄ running ⇄ blocked  │
                                    └────────────────┬─────┘
                                        disable → uninstall
                                                  (memory kept by default)
```

Health: a worker that raises repeatedly is quarantined — disabled with the reason
surfaced — rather than failing silently inside every task that touches it.

---

## 11. Marketplace

Federated, not centralised: a registry is a URL serving a signed index. The official one
ships configured; adding a company's private registry is a config line. Local
directories work as registries too, so an enterprise can run entirely offline.

```
GET /v1/index.json              { workers: [{id, latest, categories, digest}] }
GET /v1/workers/{id}.json       versions, manifests, changelog, signatures
GET /v1/packages/{id}/{ver}.hwk the package
```

**UI direction** (built with the frontend-design skill): a worker is presented as a
*personnel file*, not an app tile — role, expertise, and a **capability ledger** showing
exactly what it may touch, with the reason for each. The install button is deliberately
subordinate to the ledger. Ratings inform; permissions decide.

---

## 12. Deployment

Local-first, unchanged: one daemon on `127.0.0.1:8787`, HUD on `:5173`, everything on
the user's machine, cloud only when the user connects a cloud model.

- **Desktop** — the current shape. Workers run in-process (built-in) or subprocess (third-party).
- **Team** — the same daemon on a shared host, per-user identity, shared project memory,
  registry pinned to a private index.
- **Registry** — static object storage plus a signing service. It serves files; it does
  not run workers. That keeps the trust boundary small.

---

## 12a. Build status

Updated as work lands. `[x]` means built **and** covered by tests in `core/tests/`.

- [x] **Manifest schema** — `workforce/manifest.py`, 28 tests
      reverse-DNS ids, semver, level-4 refused, permissions need real reasons
- [x] **Worker SDK** — `helios_worker/`, 15 tests
      `Worker`, `@tool`, `WorkerContext`, the six message types, offline test harness
- [x] **Package loader** — `workforce/package.py`, 17 tests
      manifest→layout→entrypoint→import order, AST import guard, digest, version isolation
- [x] **First worker** — `workers/research-analyst/`, loads and validates end to end
- [x] **Core bridge** — `workforce/bridge.py`
      `ctx.*` onto `registry.run(actor=worker_id)`, so a worker passes the same gate as
      a built-in agent and the audit record carries its name. Model calls go through the
      router, so a worker cannot choose its own provider or escape the privacy tier.
- [x] **Runtime** — `workforce/runtime.py`, 12 tests
      `effective = manifest ∩ grant ∩ policy` computed before the worker exists;
      ungranted tools withheld from the model rather than offered and refused;
      quarantine after repeated failures, with declined permissions not counting.
- [x] **Installed registry + grants** — `workforce/installed.py`, 18 tests
      two-step install (review, then decide); grants stored against the version they
      were made for and replaced wholesale, never merged; a package edited after
      approval refuses to run because the recorded decision no longer describes it.
- [x] **Store CLI** — `helios worker install|list|info|search|enable|disable|uninstall|publish`
- [x] **All five workers** — Research Analyst, Salesforce Architect, Startup Advisor,
      Freelancer Hunter, Personal CFO. All install and run.
- [x] **Collaboration engine** — `workforce/collaboration.py`
      task tree, delegation routed through Core, matching by capability as well as id,
      depth and task-count budgets enforced by Core rather than by good behaviour.
- [x] **Learning from corrections** — `helios_worker/learning.py`, 12 tests
      `ctx.learn(subject, should_be)` writes a **structured triple** to private memory;
      `ctx.corrections()` reads them back and they override the model. Prose is refused
      by design — free-form feedback in memory gets recalled, repeated and rewritten
      until a remark becomes a fact the worker defends. Verified live: Zomato went from
      a guessed "Food Delivery" to "groceries (you told me)" with no republish.
- [x] **Workforce API** — `api/workforce_routes.py`
      `/api/workers`, `/api/workers/prepare` → `/api/workers/{id}/install` (two calls,
      so the review stays a decision), `/api/store/search`, `/api/workers/tasks`.
- [x] **Marketplace, live in the HUD** — `panels/Marketplace.tsx`, `workforce/catalog.py`
      Available / Installed tabs, category filter, search, and an install flow that
      shows every permission with its reason and a tick-box per capability. Reached by
      the Workers button, `Ctrl+Shift+W`, or `#workers` / `#marketplace`.
      Verified end to end in the browser: reviewed and installed a worker, Installed
      went 5 → 6.
- [x] **`helios worker new`** — scaffolds worker.yaml, worker.py and a test that runs
      offline, so making one is not boilerplate.
- [ ] **Remote registry** — signing, publish, versions, updates. `helios worker publish`
      currently validates a package the way a registry would, and stops there.
- [ ] **Subprocess sandbox** — required before any third-party package is installed

Run the suite: `cd core && .venv\Scripts\python -m pytest tests -q` (488 passing).

---

## 13. Roadmap

| Phase | Ships | Why this order |
|---|---|---|
| **1. Substrate** | manifest, package loader, SDK, registry, `helios worker` CLI | nothing else is testable without it |
| **2. MVP** | 3 workers, install flow with permission review, marketplace browse | proves the loop end-to-end |
| **3. Collaboration** | delegation, task tree, project memory, team assembly | the multi-worker promise |
| **4. Store** | remote registry, signing, publish, ratings, updates | needs 1–3 to be worth browsing |
| **5. Hardening** | subprocess sandbox, budgets, quarantine, worker UI panels | required before third-party packages |
| **6. Scale** | worker pool, distributed tasks, team deployment | only once demand exists |

### MVP definition

Done when: a user runs `helios worker install research.analyst`, sees a permission
review naming each capability and its reason, approves, asks a research question, and
watches the worker answer using tools it declared — **with no change to Helios's code**,
and the whole exchange in the audit log attributed to that worker.

---

## 14. Scaling strategy

Thousands of workers, millions of tasks — the constraints in order:

1. **Worker count** is a catalogue problem, not a runtime one. Only *installed* workers
   load, and they load lazily on first task. A 10,000-worker registry costs a search index.
2. **Task volume** — the task tree is already a DAG in SQLite; the scaling move is a
   durable queue and a worker pool, with each worker instance stateless between tasks.
3. **Model cost** dominates everything. Mitigations: capability-based routing to the
   cheapest adequate model, aggressive prompt caching, and per-task budgets enforced by
   Core.
4. **Memory growth** — the vault is append-mostly; the FTS index is a disposable cache
   that can be rebuilt, and vectors move to a real store (LanceDB/Qdrant) past ~10⁵ notes.

---

## 15. Open source and monetisation

**Open (Apache-2.0):** Core, SDK, runtime, CLI, the reference registry server, and the
first-party workers. The SDK must be Apache so companies can build private workers
without a licence conversation — that is how an ecosystem starts.

**Commercial, without crippling the open product:**
- **Registry hosting** for private and enterprise catalogues, with signing and SSO.
- **Team edition** — shared memory, audit export, policy (which workers may be installed).
- **Marketplace revenue share** on paid third-party workers.
- **Certification** — a paid audit and signature for workers handling sensitive data.

What is *not* monetised: running Helios locally, using any model you bring, installing
free workers, publishing free workers. A local-first product that meters local execution
is not local-first.

---

## 16. Known limits, stated up front

- A Python import guard is not a security boundary. Until Phase 5, treat third-party
  workers as you would a VS Code extension: install ones you trust.
- Team assembly quality is bounded by the connected model. Weak models produce weak
  teams; the router's job is to send planning to the strongest available.
- Federated registries mean no single party can guarantee package quality. Signing
  proves origin, not competence — hence certification as a separate, paid signal.
