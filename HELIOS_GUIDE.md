# Helios: the complete architecture, data flow, and memory guide

****

This guide explains the code and stored data inspected on 21 September 2026 in your three folders. It starts with the big picture, then follows a request and a memory through the system, and finishes with a presentation script, demo plan, questions, and source references.

**Evidence labels:** “Implemented” means there is a code path for it, not that every integration was run successfully during this review. “Observed” means it was verified in the supplied files or local stored state. “Intended” describes the design where the implementation has important limits. No live end-to-end demonstration was performed, and no application settings or memories were changed to prepare this guide.

## Start here: what to understand first

If you have only 20 minutes, read sections 1–5, 8, 12, and the presentation script in section 18. Read the remaining sections to prepare for technical questions.

Quick navigation: [Folder connections](#2-how-the-three-folders-relate) · [Request flow](#4-complete-flow-of-a-typed-request) · [Memory layers](#5-the-memory-system-several-different-things-called-memory) · [Memory in model input](#7-exactly-how-helios-uses-memory-in-an-answer) · [Obsidian](#8-exactly-what-obsidian-contributes) · [Second Brain](#9-how-the-second-brain-application-works) · [Presentation script](#18-a-presentation-you-can-deliver-in-1012-minutes) · [Demo plan](#19-rehearsal-and-demonstration-plan) · [Q&A](#20-likely-questions-and-answers).

The six facts to remember are:

1. **Helios is the execution system:** it receives requests, gathers context, asks a model what to do, runs permitted tools, and reports results.
2. **The Obsidian vault is the durable memory:** ordinary Markdown files that both humans and applications can read and edit.
3. **Helios Second Brain is a separate visual application:** it presents memories as stars, projects as worlds, and relationships as lines. It can read and write the same vault.
4. **The connection between the two applications is primarily the shared files.** The Second Brain app currently does not call the Helios daemon for its Recall answers.
5. **Memory influences the model by being retrieved and inserted into its input.** Saving a note does not train the model or alter its weights.
6. **The rich Second Brain demo is not proof of a populated live memory.** Your actual inspected backend index contains 8 notes and 0 embeddings. The dashboard has no saved vault connection in the inspected Windows profile.

## 1. What is Helios?

You can introduce it like this:

> “Helios is a local-first assistant runtime for a computer. It combines language-model reasoning with tools that can observe and act on the machine. It keeps durable memory in readable Markdown files, exposes actions through permission checks, and provides visual interfaces for both activity and memory.”

The repository calls it an “AI Operating System.” Technically, it is an application layer running on Windows, with some cross-platform components. It does not replace Windows, provide a kernel, or independently implement hardware drivers.

“Local-first” means that orchestration, files, state, and many tools run locally. It does **not** mean every model call is offline. A configured cloud model can receive the prompt and context selected for that call. Voice providers have their own local/cloud choices as well.

### A useful analogy

| Part | Analogy | Actual job |
|---|---|---|
| Orchestrator | Coordinator | Receives a request and assembles the context |
| Planner | Task planner | Chooses tools and the next steps |
| Language model | Reasoning service | Interprets requests and proposes or explains actions |
| Skills | Hands and instruments | Read files, inspect processes, open apps, save memories, etc. |
| Permission engine | Action gate | Decides whether an operation may execute |
| Event bus | Internal announcement system | Publishes updates that other components and the HUD consume |
| Markdown vault | Notebook | Holds durable, editable knowledge |
| SQLite memory index | Notebook search index | Makes finding relevant notes faster |
| Obsidian | Notebook editor and graph viewer | Lets you inspect, edit, and connect the actual notes |
| Second Brain | Visual memory explorer | Turns note data into a navigable visual space |

An “agent” here is a software component with a responsibility. All 14 agents are not independent LLMs constantly thinking. Several are periodic monitors or event handlers.

## 2. How the three folders relate

### The actual paths on your machine

| Folder | What it contains | Its role |
|---|---|---|
| `C:\Users\vijen\Desktop\Helios` | Python core, React HUD, workers, tests, docs | Runs the assistant and its operational interface |
| `C:\Users\vijen\Desktop\Helios Second brain` | Next.js/React visual application | Browses memory and can write compatible notes |
| `C:\Users\vijen\Desktop\helios Obsidian` | A vault directory named `Helios` | Contains your human-readable durable memory |

**The nested folder names matter.** In your current setup:

```text
C:\Users\vijen\Desktop\helios Obsidian\
└── Helios\                         ← Obsidian VAULT ROOT
    ├── .obsidian\                  ← Obsidian's application configuration
    ├── Welcome.md                  ← outside the Helios-managed memory folder
    ├── Conversations.md            ← outside the Helios-managed memory folder
    └── Helios\                     ← HELIOS-MANAGED MEMORY FOLDER
        ├── Helios.md               ← index / explanation note
        ├── Conversations\
        ├── Projects\
        ├── People\
        ├── Devices\
        ├── Preferences\
        └── Facts\
```

The Python `Vault` class takes a **vault root**, then appends a child folder named `Helios`. Therefore:

```text
Vault root to configure:
C:\Users\vijen\Desktop\helios Obsidian\Helios

Actual memory notes directory:
C:\Users\vijen\Desktop\helios Obsidian\Helios\Helios
```

Do not accidentally select the inner memory directory as the vault root: another `Helios` child would be used.

### The important fourth location

There is also runtime state outside those three desktop folders:

```text
C:\Users\vijen\AppData\Local\Helios\
```

This holds the backend settings, API token, SQLite search index, audit log, and installed-worker records. The source repositories alone are not a complete backup of the running system.

The Second Brain app has a separate configuration location:

```text
C:\Users\vijen\AppData\Roaming\helios-memory\config.json
```

That file did not exist when inspected. A detected vault is a suggestion; it is not the same as a saved dashboard connection.

### Architecture diagram

```mermaid
flowchart TD
    User[You] --> HUD[Helios HUD - port 5173]
    User --> Voice[Voice or hotkey]
    HUD --> Proxy[Vite proxy adds local API token]
    Proxy --> Core[Python FastAPI daemon - port 8787]
    Voice --> Core
    Core --> Orch[Orchestrator and planner]
    Orch --> Router[Model router]
    Router --> Model[Configured local or cloud model]
    Orch --> Gate[Permission engine]
    Gate --> Skills[Skills and machine operations]
    Orch --> Memory[Memory agent]
    Memory <--> Vault[Shared Markdown files]
    Memory --> Index[SQLite memory.db]
    Index --> Memory
    Vault <--> Obsidian[Obsidian editor]
    User --> Brain[Second Brain browser UI - normally port 3000]
    Brain --> Next[Next.js local vault API]
    Next <--> Vault
    Core --> Events[Event bus and WebSocket]
    Events --> HUD
```

There is no implemented arrow from the Second Brain Recall UI to the daemon's model router in this snapshot. The two interfaces have different jobs and different data paths.

## 3. What is inside the Helios application folder?

| Component | Responsibility |
|---|---|
| `core/helios/api/server.py` | FastAPI endpoints, authentication, WebSocket stream |
| `core/helios/orchestrator.py` | Agent startup, conversation history, memory context, command handling |
| `core/helios/agents/planner.py` | Model-assisted tool selection, validation, approval, execution loop |
| `core/helios/agents/` | Health, security, productivity, automation, and other agent responsibilities |
| `core/helios/skills/` | Concrete callable operations |
| `core/helios/memory/` | Markdown storage, indexing, recall, prompt context |
| `core/helios/providers/` | Provider catalog, adapters, and task-based model routing |
| `core/helios/permissions/` | Risk levels, permission decisions, audit trail, undo callbacks |
| `core/helios/voice/` | Audio capture, wake detection, speech recognition, speech synthesis |
| `core/helios/mesh/` | Paired devices, grants, and queued phone jobs |
| `core/helios/workforce/` | Installable worker packages, grants, execution, collaboration |
| `core/helios_worker/` | SDK used by worker authors |
| `apps/desktop/` | React/Vite HUD with Corona and Orrery views |
| `workers/` | Shipped example specialist packages |
| `agents-remote/` | Companion scripts for paired devices |
| `core/tests/` | Tests for permissions, planning, voice, worker behavior, and regressions |

The HUD's visuals represent runtime state. CPU activity affects the sun's animation; alerts and agent activity affect visual indicators. The Second Brain's universe represents a memory corpus. These are two distinct visualizations.

## 4. Complete flow of a typed request

Example request:

> “Remember that I prefer short answers.”

### Step 1: the interface sends the command

The HUD sends `POST /api/command` with text and related options. In the implemented development setup, the Vite server proxies the request to the Python daemon and injects `X-Helios-Token` from the local token file.

The daemon normally listens on `127.0.0.1:8787`. Most API routes require the token. `/api/health` is a small unauthenticated liveness endpoint.

### Step 2: the orchestrator starts the turn

`Orchestrator.handle_command()`:

1. Gives the request a correlation ID so related events can be connected.
2. Adds the user message to its in-process history.
3. Trims that history to the most recent 40 messages at the start of the turn.
4. Publishes `conversation.turn` for the user message.

The Memory Agent subscribes to that event and immediately appends the text to the day's conversation note. The event bus also makes the turn visible to the HUD.

“Immediately” means during event handling rather than waiting for application exit. It is not a claim of transactional database durability for every disk write.

### Step 3: it assembles context

The orchestrator combines:

- The user's recent conversation in RAM.
- Current machine information and useful local paths.
- Recent action-oriented entries from today's session note.
- Relevant note snippets selected from the memory index.

It does **not** read the entire vault into every prompt.

### Step 4: the planner sees the request first

The planner receives the goal, recent history, assembled context, and available tool descriptions. It uses the model router's `reasoning` task route.

Its history helper takes the last eight usable user/assistant messages, rather than passing all 40 messages retained by the orchestrator. It also adds up to ten completed-step summaries from the three most recent in-memory plans.

If the selected provider supports native tool calls, the model can propose calls such as `remember(...)`. Otherwise, the planner asks for a structured JSON plan.

A model can also return a plain-language answer with no tools. Thus, some ordinary questions are answered directly by the planner's model call. The orchestrator's separate conversation call is a fallback path, not a guaranteed second call for every question.

### Step 5: the plan is validated and approved where necessary

The planner checks that proposed skills and required arguments make sense. Skills are associated with registered capabilities and risk levels. Unknown operations cannot simply invent permission to run.

Levels 0 and 1 are allowed by default. Higher-risk work enters the approval flow. An approved plan can cover its lower-than-critical steps; level 4 actions require their own confirmation.

### Step 6: actual code executes

The skill registry runs the selected function through the permission engine. For this example:

```text
remember skill
    → MemoryAgent.remember()
    → Vault.upsert()
    → Markdown file under Preferences/ or Facts/
    → MemoryIndex.sync()
    → memory.stored event
```

The selected note type depends on the tool arguments proposed by the model. A preference belongs in `Preferences`, but the function defaults to `fact` if a type is not supplied.

### Step 7: results guide subsequent steps

For multi-step tasks, results are fed back into the planner. It can inspect, act, inspect the results, then choose another action.

The code bounds this loop to 6 rounds, 12 proposed steps per batch, and 24 total planned steps. It suppresses repeated identical calls and stops on failed execution rather than pretending dependent steps succeeded.

These are bounds on execution, not a guarantee that every task will finish successfully.

### Step 8: the answer and memory are updated

The orchestrator cleans up the final reply, records qualifying action-oriented working context, adds the assistant reply to RAM history, and publishes another `conversation.turn`. The Memory Agent appends that assistant turn to the same daily transcript.

The user sees the reply through the HTTP response and event-driven interface updates. Optional speech synthesis produces an audible version.

```mermaid
sequenceDiagram
    participant U as User / HUD
    participant O as Orchestrator
    participant M as Memory Agent
    participant P as Planner / Model
    participant S as Permission Gate / Skill
    participant V as Markdown Vault
    U->>O: Command
    O->>M: User conversation.turn
    M->>V: Append daily transcript
    O->>M: Working context + relevant notes
    M-->>O: Selected context
    O->>P: Goal + context + available tools
    P-->>O: Proposed tools or answer
    P->>S: Validated / permitted tool call
    S->>V: Save a note if remember was called
    S-->>P: Actual result
    P-->>O: Final answer
    O->>M: Working-state update + assistant turn
    M->>V: Append appropriate records
    O-->>U: Reply and runtime events
```

## 5. The memory system: several different things called “memory”

| Memory/state layer | Storage | What it is used for | Survives a restart? |
|---|---|---|---|
| Conversation history | `Orchestrator.history` in RAM | Recent dialogue, follow-ups, references | No |
| Current plan and its results | Planner objects in RAM | Continue a task using actual tool outcomes | No |
| Recent completed plan steps | Planner's in-memory plan history | Extra action context for follow-ups | No |
| Daily transcript | `Conversations/YYYY-MM-DD.md` | Durable record of what user and assistant said | Yes |
| Daily working context | `Conversations/YYYY-MM-DD session.md` | Recent action-oriented outcomes, such as which app was opened | Yes |
| Explicit durable knowledge | Facts, Preferences, Projects, People, Devices | Facts and preferences worth remembering | Yes |
| Worker memory | Namespaced/tagged notes in the same vault | Worker-specific corrections and project outputs | Yes, with implementation limits |
| Search index and embeddings | `memory.db` | Efficient retrieval of notes | Yes; derived from files |
| Dashboard corpus and layout | Browser state, plus disk notes when saved | Visual exploration | Only saved note data is durable |
| Audit trail | `audit.jsonl` | Accountability for gated actions | Yes |

The audit log and reminders are operational state, not automatically part of the knowledge-memory prompt.

### 5.1 Daily transcript: “What did we say?”

The Memory Agent subscribes to `conversation.turn`. Each nonempty user or assistant turn becomes an entry in a day-specific note:

```markdown
**14:05 · You**

Remember that I prefer short answers.

**14:05 · Helios**

Saved your preference for short answers.
```

The transcript is evidence of a conversation, not independent verification of every sentence in it. An assistant claim can still be incorrect.

The full transcript is not automatically loaded into RAM history after restart. It can be retrieved from the index, while the working-context note is separately read for continuity.

### 5.2 Working context: “What did we just do?”

Suppose you say “Open Brave,” then “Open YouTube in it.” The second request needs to resolve “it.”

Helios can use three overlapping sources:

1. Recent dialogue in RAM.
2. Recent completed tool-step summaries held by the planner.
3. The persisted daily session note read by `working_context()`.

The session writer appends the goal and up to 600 characters of the outcome. The reader takes the last six blocks from **today's** session note. It can help after a same-day restart; it does not automatically load yesterday's session as today's working context.

To reduce pollution, `_describes_work()` uses text patterns to reject ordinary greetings and conversational replies and accept phrases describing actions. This is a heuristic. It does not independently prove that every action described in a reply occurred.

### 5.3 Explicit knowledge: “What should remain useful later?”

The `remember` skill creates or updates a note with a title, body, type, optional private flag, and potentially wikilinks.

Saving a fact and recording a transcript are separate operations. Saying something in a conversation does not guarantee the system extracts a clean preference or project note automatically. A deliberate `remember` call is the concrete path for that.

`upsert` means “update an existing title/type destination, or create it.” By default, an existing note's body is replaced; append mode must be requested by the caller. Daily transcripts and session notes use append mode.

### 5.4 A real note format

This is a **synthetic teaching example**, not a quotation from your personal notes:

```markdown
---
helios-id: example-preference-id
helios-type: preference
created: 2026-09-21T18:00:00
updated: 2026-09-21T18:00:00
privacy: normal
tags: [helios, communication]
---

# Answer style

Prefer short answers unless detailed explanation is requested.
Related project: [[Presentation Demo]].
```

| Field | Meaning |
|---|---|
| `helios-id` | Identifier used to connect the file and derived index record |
| `helios-type` | Semantic category such as fact or preference |
| `created`, `updated` | Note timestamps |
| `privacy` | `normal` or `private`, used by parts of the memory routing logic |
| `tags` | Labels for organization and worker metadata |
| `# Answer style` | Human-readable title |
| Body | The actual knowledge |
| `[[Presentation Demo]]` | A named relationship to another note |

The Python parser supports a tolerant subset of YAML frontmatter, rather than every YAML feature. Ordinary notes without frontmatter can still be read: title/type/timestamps are inferred where possible.

## 6. How Markdown becomes searchable

### The source of truth and the index

**The Markdown files are authoritative. `memory.db` is a derived search cache.**

The index contains:

| Table | Contents |
|---|---|
| `notes` | Note IDs, titles, types, paths, privacy, timestamps, tags |
| `notes_fts` | Full-text-searchable titles and bodies using SQLite FTS5 |
| `links` | Source note IDs and target names extracted from wikilinks |
| `vectors` | Optional numeric embeddings, dimensions, and embedding model identifiers |

At Memory Agent startup, `sync()` scans managed Markdown files. The agent runs another scan about every 20 seconds while active. Explicit `remember()` and `forget()` operations also trigger synchronization.

For each scan:

1. Read notes under the managed `Helios/` subtree.
2. Compare file modification times with the index.
3. Insert new notes or refresh modified ones.
4. Rebuild that note's outgoing wikilinks.
5. Delete the note's old embedding when it changes.
6. Remove index records whose files no longer exist.

This is periodic reconciliation, not a continuous filesystem watcher. A manual Obsidian edit can take roughly a scan interval, plus processing time, to affect indexed recall.

### Keyword search

Keyword search uses FTS5 with Porter stemming and Unicode tokenization. Query terms are quoted and combined with OR. The database retrieves matching note snippets using a BM25 ranking function.

Think of it as: “Find notes containing relevant words and word forms.” It does not require an embedding service.

The implementation transforms the database rank into a score and re-sorts in `hybrid()`. This is a simple ranking implementation, not a calibrated probability of truth or relevance. In particular, its score conversion can reverse the relative preference among negative BM25 ranks; do not describe the scores as sophisticated confidence estimates.

### Semantic search

An embedding is a list of numbers representing text for similarity comparison. It is not a stored answer and it does not modify a model's weights.

The background embedding path:

```text
Notes without vectors
    → batches of up to 16
    → title + first 2,000 characters of body
    → embedding provider selected by router
    → numeric vector saved in SQLite
```

This is one vector per note using truncated text, not a full document chunking pipeline. Large daily transcripts may contain later details that are searchable as keywords but were not included in their vector representation.

Explicit recall can embed the query, compare it with stored note vectors using cosine similarity, and merge those results with keyword hits. A hit found by both methods gets a score bonus of 0.15. There is no separate vector database or approximate-nearest-neighbor service; the implementation compares stored vectors in Python.

### Your observed index

Read-only inspection of the existing SQLite database showed:

| Item | Count |
|---|---:|
| Indexed notes | 8 |
| Conversation notes | 6 |
| Fact notes | 1 |
| Index notes | 1 |
| Stored link rows | 6 |
| Stored embeddings | 0 |

These counts describe the stored snapshot, not a claim that the daemon is currently running. The six stored links should not be presented as six meaningful relationships among populated project/person notes: links can name targets that are not actual notes.

## 7. Exactly how Helios uses memory in an answer

There are **two different retrieval paths**.

### Path A: automatic prompt context

Every normal orchestrated turn calls `MemoryAgent.context_for(text)` and `working_context()`.

`context_for()` calls:

```python
self.index.hybrid(text, None, limit, allow_private)
```

The query vector is `None`. Therefore **automatic context retrieval is keyword-only in this implementation**, even though the helper is named `hybrid`.

It normally selects up to four hits and formats them as a block resembling:

```text
Relevant memory (from the user's vault):
- [preference] Answer style: Prefer short answers ...
```

This block joins the planner/conversation input. The model can then use it while responding or selecting tools.

The preference affects an answer only if it is included in the prompt, available in other context, or explicitly recalled. The code does not load every preference as an unconditional rule on every turn.

### Path B: explicit recall

The planner can call `recall(query, limit)`, and the backend exposes `/api/memory/search`.

These reach `MemoryAgent.recall()`:

1. Apply the `memory.read` permission/audit path.
2. Attempt to embed the query if embedding is considered available.
3. Run keyword search and, if a query vector exists, semantic search.
4. Merge and return note snippets with source metadata.

A planner receives recall results as tool output and may use them in the next reasoning step or final report.

### What the model actually sees

Conceptually:

```text
Model input = role instructions
            + current machine context
            + selected relevant memory snippets
            + recent action context
            + recent conversation
            + current request
            + available tool descriptions / results as appropriate
```

The model does not independently browse your vault. Helios code selects the information and sends it to the chosen provider. The resulting behavior resembles retrieval-augmented generation, or RAG: retrieve external information, then use it during generation.

**Saving a note is external memory, not fine-tuning.** Deleting the relevant note changes future retrieval; it does not “untrain” the model because no training happened in the first place.

## 8. Exactly what Obsidian contributes

Obsidian is useful because the storage format is designed for people as well as software.

### What it does

- Opens the actual Markdown files Helios uses.
- Makes saved facts, preferences, and transcripts readable.
- Lets you correct or remove stored knowledge directly.
- Navigates `[[wikilinks]]` and shows backlinks/graph relationships.
- Provides a familiar place to add project and person notes.
- Leaves the notes usable even if you stop using Helios.

### What it does not do in this architecture

- It does not run the Helios planner.
- It does not supply the model's intelligence.
- It does not compute the backend embeddings.
- It does not automatically send every note in every vault to Helios.
- It does not need to stay open for Helios to read the files.
- No custom Obsidian plugin or Obsidian cloud service is required for the basic file connection.

### How vault selection works

The backend tries these in order:

1. `memory.vault_path` in Helios settings, if explicitly set.
2. An existing directory in Obsidian's vault registry, preferring the most recent timestamp.
3. A default `Helios Vault` folder under the user's Documents directory, or home directory if Documents is absent.

In your inspected settings, `memory.vault_path` is null. The Obsidian registry points to `C:\Users\vijen\Desktop\helios Obsidian\Helios`, and the existing index contains files under its child `Helios` folder. These independent pieces of evidence agree on the actual backend memory location.

### What happens when you edit a note?

```text
You edit a managed note in Obsidian
    → Markdown file changes on disk
    → backend's next memory scan notices changed modification time
    → full-text index and links are updated
    → old embedding is removed
    → later embedding pass can recompute it, if configured
    → later recall can use the new text
```

Edits are not pushed into a model call already in progress. Nor do they clear older dialogue already in RAM. Updated memory influences subsequent retrieval.

### What happens when you delete a note?

The next scan removes its search-index record and vector. Copies of the same information may still exist in transcripts, session notes, other notes, or current RAM history. Deleting one file is not a guaranteed system-wide erasure of every mention.

### Does the graph make Helios reason over relationships?

The backend extracts wikilinks and supports incoming/outgoing-neighbor lookup. This is an explicit relationship graph.

However, the inspected automatic prompt path retrieves matching snippets; it does not walk graph neighbors and synthesize a multi-hop reasoning chain. Say “the notes contain a navigable relationship graph,” not “the graph automatically reasons about all my knowledge.”

## 9. How the Second Brain application works

Second Brain is a separate Next.js application using React, TypeScript, Zustand for browser state, and Three.js/React Three Fiber for 3D rendering. It normally runs on port 3000. It does not require the Python daemon just to read Markdown files or display its demo.

Its main data structure is a corpus containing:

```text
spaces + people + memories + links
```

The universe, graph, timeline, project views, inspector, and Recall interface operate on that in-memory corpus.

### 9.1 Reading real memory from disk

```text
Dashboard opens, or you click Vault → Reload
    → browser GET /api/vault/corpus
    → Next.js server reads dashboard configuration
    → server scans vaultRoot/Helios/**/*.md
    → Markdown parser builds note objects
    → mapper turns notes into visual corpus objects
    → browser adopts corpus in connected primary mode
    → 3D views rebuild from that corpus
```

The browser does not access arbitrary disk files directly. Next.js runs locally and supplies that filesystem access through its own server routes.

There is no background filesystem watcher or periodic dashboard polling in the inspected code. After editing a note in Obsidian, click **Reload** to update this interface. The Python backend has its own independent 20-second scan.

### 9.2 How notes turn into the visual universe

| File data | Visual representation |
|---|---|
| Project note | Space / project world |
| Person note | Person record with project associations |
| Conversation, fact, preference, device, and other non-index note | Memory star |
| Index note | Excluded from memory-star mapping |
| `helios-space` or a matching project wikilink | Assigns memory to a space |
| Wikilink to a person | Adds a person association |
| Wikilink between memories | Reference edge |
| Nearby creation times within a space | Additional temporal edge |

Some displayed connections are derived from time proximity: neighboring memories in the same space can be linked if created less than five days apart. Consequently, the visual graph is not solely a rendering of explicit wikilinks.

Position, size, warmth, and project status are visualization heuristics:

- Node positions come from layout algorithms, not embedding coordinates.
- Importance uses signals such as body length, number of links, and tags.
- Warmth uses recency, not factual confidence.
- A cold memory has not been deleted or forgotten.
- Opening a memory does not itself persist a new access timestamp.
- Old projects can be labeled dormant or archived by age, without an explicit user decision to archive them.

The inspector normally displays a flattened excerpt of up to **260 characters**, not the entire original note. The complete knowledge remains in the Markdown file and backend full-text index.

### 9.3 Primary mode versus mirror mode

| Mode | Source of the displayed sky | What disk writes mean |
|---|---|---|
| Primary | Connected vault corpus | Imports write notes and refresh the corpus |
| Mirror | The sky currently held in browser state | “Write everything” exports that corpus to notes on demand |

Mirror mode is not continuous two-way synchronization. Switching from primary to mirror retains the current field; mirror does not always mean the demo corpus.

Disconnecting restores the demo in the browser and clears the configured connection. It does not delete the vault files.

### 9.4 Import flow

For a dropped text or Markdown file:

```text
Browser reads File.text()
    → determines title, kind, tags, body
    → POST /api/vault/remember when connected
    → Next.js service upserts a Markdown note
    → corpus returned to browser
    → primary-mode sky refreshed
    → Python backend later indexes the same saved note
```

At most five dropped files are processed per drop. Conversation kinds go to Conversations; other import kinds generally become Facts, with extra `helios-kind` metadata to distinguish code, note, and other visual types.

For PDFs, images, audio, video, and other binary formats, the current implementation creates a metadata/reference note. It does not upload or copy the binary into the vault, extract its contents, or preserve a usable original filesystem path. The generated placeholder note promises later daemon extraction, but there is no implemented import-job handoff in this path.

When disconnected, imports live only in browser memory and are lost on refresh. A progress animation saying “linking entities” does not demonstrate a model-based extraction pipeline.

### 9.5 The two different things named “Recall”

This distinction is crucial for your presentation:

| Surface | What actually happens |
|---|---|
| Helios backend `recall` skill / memory search API | Searches SQLite; can combine keywords with embeddings if available |
| Second Brain Recall overlay | Runs browser-side keyword matching over the visual corpus and returns prototype text |

`src/lib/recall.ts` explicitly identifies itself as **mock recall**. It searches titles, excerpts, tags, sources, spaces, and people. It keeps up to nine results. Several question categories have hardcoded prose answers; other questions get generic prose referring to matched nodes.

It does not call the Python daemon, an LLM, or an embedding provider. The interface introduces a short artificial wait for the animation. Connecting a real vault does not replace this mock answer generator.

Therefore, describe that overlay as a **retrieval interaction prototype**, not as proven factual answers generated from your actual vault.

### 9.6 Why the current demo looks richer than your real vault

The default sample corpus contains:

- 597 sample memories: 45 curated entries plus generated filler.
- 8 sample spaces.
- 5 sample people.

These are authored sample data. The fixed demo time is in August 2026. Project descriptions, personal details, and technical results in the demo are not evidence that Helios discovered those things from your machine.

Your current real vault would map to **7 memory stars, no project worlds, and no people**: six conversation notes plus one fact; the index note is excluded. The six conversation files are three daily transcripts and their three corresponding session notes.

**Empty-vault edge case:** primary refresh adopts the disk corpus only if it contains at least one memory. An empty vault, or one containing only project/person notes, can leave demo or stale nodes visible. A connected status alone does not prove every node displayed came from disk.

## 10. The three most useful end-to-end memory examples

### Example A: save a preference, then use it later

1. You ask Helios to remember a preference.
2. The user turn is saved in the daily transcript.
3. The planner selects the `remember` skill.
4. The Memory Agent writes a separate preference/fact note and synchronizes the index.
5. The assistant's reply is also appended to the transcript.
6. Later, a relevant request causes the preference to be retrieved automatically by matching words, or explicitly through `recall`.
7. Its snippet is included in model input.
8. The model can tailor its answer using that snippet.
9. Obsidian can show the actual note; connected Second Brain can display it after Reload.

This shows why “stored” and “used on every turn” are different. Retrieval selection is the step between them.

### Example B: correct a fact in Obsidian

1. A project note contains an outdated deadline.
2. You edit the actual note body in Obsidian.
3. The backend's scan updates the full-text index and invalidates the old embedding.
4. A subsequent matching question can retrieve the corrected text.
5. The dashboard reflects the correction after Reload, although it may show only an excerpt.

If an old transcript still mentions the prior deadline, both statements can be searchable. This implementation does not provide universal contradiction resolution or automatically supersede every old mention.

### Example C: drop a Markdown note into Second Brain

1. Connect the actual vault in primary mode.
2. Drop a small Markdown note.
3. The browser sends its text to the local Next.js vault endpoint.
4. The endpoint creates a compatible note under the managed folder.
5. Obsidian can immediately read the file from disk.
6. The backend indexes it on the next scan.
7. Helios can now retrieve it by suitable keywords.

This is the clearest illustration that shared files connect the applications. There is no need for a direct dashboard-to-daemon message in this flow.

## 11. Workers and “learning” memory

The 14 built-in agents and installable Workforce packages are different layers.

Built-in agents are core system responsibilities. Workforce packages are specialist extensions described by a `worker.yaml` manifest and Python code. Shipped examples include Research Analyst, Salesforce Architect, Startup Advisor, Freelancer Hunter, and Personal CFO, plus a demo scribe package.

In the inspected installed-worker database, **only `freelance.hunter` version 1.0.0 was installed and enabled**. A folder existing in the repository does not mean that worker is installed in the running user's configuration.

### Worker execution flow

```text
Worker installation
    → validate package and manifest
    → show declared permissions
    → record user's granted subset in workers.db
    → copy/install package into runtime worker storage

Worker task
    → choose exact worker or match description words
    → create WorkerContext
    → worker uses ctx.files / ctx.memory / ctx.think / ctx.delegate
    → bridge checks and routes operations through Core
    → return results and task-tree events
```

The normal planner exposes the built-in skill registry. Workforce has a separate `/api/workers/tasks` endpoint and collaboration runtime. No automatic injection of installed worker tools into the main planner registry was found in the inspected source. Do not assume installing a worker automatically makes every ordinary chat request select it.

### The intended memory scopes

| Scope | Intended purpose | Implemented storage |
|---|---|---|
| Global | Shared knowledge | Fact notes tagged global |
| Project | Project-specific outputs | Project notes tagged project |
| Private | Notes/corrections belonging to one worker | Fact notes whose titles are prefixed with the worker ID, plus private tags |

The worker SDK checks manifest read/write access for each scope. The bridge translates a structured value into text, normally JSON, and saves it using the Memory Agent.

**Worker-private scope and `privacy: private` are different concepts.** The bridge labels/namespaces private-scope notes but does not pass the vault's private privacy flag. In the inspected implementation, those notes default to `privacy: normal`. Do not equate worker-private with “cannot leave the device.”

### Correction-based learning

Personal CFO demonstrates the intended flow:

```text
User correction: merchant X belongs in category Y
    → ctx.learn(subject, should_be, was)
    → structured correction saved under worker-private key
    → later ctx.corrections(subject)
    → apply correction before asking a model to guess
```

The correction stores fields such as subject, previous value, corrected value, note, and time. The correction helper prefers the latest correction for a subject.

This is rule/context learning from stored feedback, not neural-network training. It is also worker-specific: ordinary GUI edits to an unrelated application do not automatically become structured corrections.

### Important limits of the current worker memory path

Code inspection found issues that make “workers reliably learn forever” too strong a claim:

- Recall computes a desired scope tag but does not actually filter by it. Global/project separation and exclusion of other workers' private notes are incomplete.
- Backend `Hit` objects carry snippets, not full note bodies. The bridge tries to parse a body or snippet as JSON, so a longer structured correction may not round-trip correctly through real indexed retrieval.
- Saving the same correction key uses an upsert, so older corrections can be overwritten. The helper's multi-observation confidence logic is not equivalent to a durable correction-history store.
- The existing learning tests include fake memory bridges; their presence does not prove this entire disk/index/worker path works end to end.

The architecture and correction helpers are implemented. Treat reliable integration behavior as something to validate with a dedicated demo before presenting it as guaranteed.

## 12. Privacy, permissions, and what can leave the machine

### Permission levels

| Level | Typical meaning | Examples | Default policy |
|---:|---|---|---|
| 0 | Observation | Telemetry, memory read, security posture | Allow |
| 1 | Safe operations | Read files, launch apps, memory write, model inference | Allow |
| 2 | Medium risk | Write/move files, capture screen, create automation | Prompt |
| 3 | High risk | Delete files, run shell commands, change system settings | Prompt |
| 4 | Critical | Critical system operations and remote execution capabilities | Prompt, with separate confirmation |

Capability names in the permission registry describe the policy surface; not every listed capability has an implemented skill. For example, the presence of a disk-format capability is not proof Helios ships a disk-format tool.

The intended action flow is:

```text
Skill request → capability lookup → policy/approval → execution → audit/result events
```

The audit log is append-oriented JSONL with a SHA-256 chain linking records. This can detect inconsistent edits using verification; it is not an immutable external ledger. Undo callbacks are held in an in-memory stack of up to 100 operations. Not every operation has an undo, and the stack does not survive a daemon restart.

Direct edits through Obsidian or the Second Brain filesystem API do not pass through the Python daemon's skill permission engine. They therefore do not acquire the same daemon audit record automatically.

### Model routing

The model router separates task classes: conversation, reasoning, code, vision, embedding, and fast work. It selects an enabled provider with the necessary capability, honoring route preferences and the configured privacy-tier ceiling.

For calls explicitly marked private, the router restricts selection to tier 0 providers. For normal calls, `prefer_local` is a preference; it is not a ban on cloud inference. The inspected saved settings have `max_privacy_tier: 2` and `prefer_local: true`, with an OpenRouter provider entry. Credentials, connection health, environment overrides, and a working model call were not verified.

API keys are designed to live in the OS credential store or supported environment configuration. They are distinct from the daemon's local API authentication token. Do not expose either during a presentation.

### Where private-note protection is implemented

- Background embedding separates private and normal notes. Private note bodies are embedded only through a tier-0 route.
- Automatic context excludes private hits unless the resolved **conversation** route is tier 0.
- If no suitable local embedding provider exists, private notes can remain keyword-searchable locally.

### Where the privacy guarantee is incomplete

The code contains protection mechanisms, but **“a private note can never reach a cloud model” is not a verified end-to-end guarantee**:

1. Automatic context checks the conversation route, but the planner receives that same context on its reasoning route. Mixed local-conversation/cloud-reasoning configuration can cross the intended boundary.
2. Explicit recall defaults to including private notes. Tool results can be included in a later planner/report prompt without automatically making that model call private.
3. Working-context reads are not filtered using the note's privacy field.
4. Worker-private scope does not set the private frontmatter field, and worker `think()` does not infer a private route from recalled data.
5. The recall query-embedding call uses `private=not include_private`. This does not reliably represent whether the query itself contains sensitive information.
6. Existing in-memory history and transcripts can contain information copied from a note; changing that one note's privacy does not retroactively sanitize all copies.

These are concrete implementation limitations, not claims that information was actually leaked. A privacy-focused demonstration should use neutral sample data and verified local model routes. Also remember that speech providers are configured separately from the chat/embedding router.

## 13. Other data flows you should be able to explain

### Voice

```text
Microphone / push-to-talk / global hotkey / optional wake word
    → capture audio
    → speech-to-text
    → command text
    → same orchestrator, planner, tools, and memory flow
    → reply text
    → speakable formatting
    → text-to-speech and playback
```

The default configuration uses local Faster Whisper for speech recognition and Windows SAPI for speech output. Wake-word listening is opt-in. Installed optional dependencies, downloaded models, device availability, and configured provider choices determine what actually works.

Wake/hotkey commands enter through command events. The HUD can record audio, request transcription, and submit the resulting text. The vault stores conversation text through the ordinary turn flow; it is not an audio archive in this implementation.

### Health, security, and the HUD

```text
OS readings / process information / security checks
    → periodic agent updates
    → event bus
    → authenticated WebSocket
    → React state updates
    → indicators, alerts, Corona / Orrery visuals
```

Health readings update about every two seconds. Other monitors have their own intervals. The event bus holds a bounded 500-event in-memory replay buffer; it is not a durable event broker. WebSocket clients receive a starting snapshot and live events, with a bounded outgoing queue.

A CPU reading affects the HUD, but is not automatically a permanent fact note. Persistent user memory and transient monitoring state are different data streams.

### Screen understanding and action

Helios has window inspection, Windows accessibility-tree element lookup, visible-text reading, click/type/scroll tools, and on-demand screenshots. `describe_screen` uses window information and accessible text; it does not inherently require an image model for every call.

This is not a continuous video memory of everything you do. Browser launching and web search are real operations, but opening a search page is not the same as implementing a general webpage-reading crawler.

### Reminders and automations

Reminders are persisted in `reminders.json`; rules are persisted in `automations.json`. An automation subscribes to bus events, matches its trigger and conditions, applies cooldown rules, and runs a registered skill. Its allowed skill ceiling is level 2, and skill execution still uses the permission engine.

Example: a Downloads watcher publishes `file.downloaded`; a matching rule can trigger a notification. This is event-driven automation, not necessarily an LLM thinking continuously in the background.

### Paired phone / device mesh

```text
Pairing code → device identity/token/grants
Phone offers supported actions
    → phone long-polls the daemon for jobs
    → daemon queues a permitted action
    → phone runs its supported action
    → phone posts result back
```

The phone connects outward because it may not expose a reachable server port. Jobs are held in memory, with timeouts. Pairing/grant records live in `devices.json`. Actions depend on both grants and what the device offers. The companion uses Termux/Termux:API for supported Android operations.

This mesh is remote action transport. It is not synchronization of every device's vault into a distributed memory database.

## 14. What survives shutdown, and what needs backing up?

| Location/state | Durable? | Relevance |
|---|---|---|
| Shared Markdown notes | Yes | Primary durable knowledge and transcripts |
| `.obsidian` folder | Yes | Obsidian view/configuration state, not AI reasoning |
| Backend `settings.json` | Yes | Routes, preferences, vault configuration |
| Backend `memory.db` | Yes, but derived | Search index and optional vectors; can be rebuilt from managed files |
| `audit.jsonl` | Yes | Separate action history; not regenerated from memory notes |
| `workers.db` and installed workers directory | Yes | Installed packages and grants |
| `reminders.json`, `automations.json`, `devices.json` | Yes when created | Operational state outside the vault |
| Provider keys | Separate secret storage | Not supplied by copying Markdown |
| Second Brain connection config | Yes when saved | Where its server reads/writes notes |
| Orchestrator history, active plans, event buffer | No | Current session state |
| Pending device jobs and approval futures | No | Current work in progress |
| Undo callbacks | No | Session-local undo behavior |
| Unsaved Second Brain imports | No | Browser-only data |

For a durable-memory backup, copy the actual vault, not just the Helios source folder. For full application recovery, also account for runtime state and separately managed credentials. SQLite WAL/SHM files may be present; copying an actively changing database as a lone `.db` file is not equivalent to a consistent database backup. The Markdown remains the primary recoverable memory source.

## 15. What is implemented, and what should you qualify?

### Defensible presentation claims

| Claim | Evidence / qualification |
|---|---|
| A Python daemon orchestrates local tools | Implemented API, orchestrator, registry, planner |
| Fourteen core agents have implementations | All are instantiated at startup; some can degrade if dependencies fail |
| There are 48 decorated built-in skills in this source snapshot | Static source count; README's older “40” count is stale |
| Durable memory is readable Markdown | Verified files and vault implementation |
| SQLite FTS5 supports memory retrieval | Implemented; existing populated index observed |
| Optional semantic retrieval exists | Implemented, but current stored vectors count is zero |
| Human edits can affect future memory retrieval | File scan and index update path implemented |
| The Second Brain can read/write compatible vault files | Implemented Next.js filesystem routes |
| The dashboard provides rich visual navigation | Implemented browser layouts; default corpus is sample data |
| Workers can store structured feedback | SDK/bridge/helpers implemented, with integration gaps described above |

### Important gaps and pitfalls found in this review

**1. Transcript recording toggle is incomplete.** `remember_conversations` is checked by the session-note writer, but not by `MemoryAgent.handle()` before daily transcript appends. Turning it off does not currently disable the whole transcript path. `default_privacy` is also declared in settings but not applied across these write paths.

**2. Dashboard Recall is a prototype.** The overlay can return canned text even for a real connected vault. Use backend recall to demonstrate actual indexed retrieval.

**3. “Write everything to vault” can be lossy.** The dashboard maps visual excerpts back into notes, and its upsert replaces existing bodies. Exporting a real corpus can truncate longer notes to excerpts and normalize privacy. Comments that imply preservation do not match this code path. Do not use this button as a safe backup of your real vault.

**4. Deletion and undo are limited.** Backend `forget()` directly deletes the matching Markdown file and syncs the index; its path does not add the same dedicated permission/undo wrapper as `remember()`. Undo for a memory upsert deletes the resulting note rather than restoring a prior note body. The dashboard has internal deletion helpers but no wired delete route/UI in this snapshot.

**5. Synchronization has no conflict-resolution engine.** Backend scans and dashboard reloads are independent. Both can write whole files; simultaneous edits can overwrite each other. There is no shared transaction or merge protocol across the apps.

**6. Embedding status is not proof of semantic readiness.** The agent starts with an availability flag and can turn it off after provider failures. A comment mentions resetting via `routing.changed`, but the inspected Memory Agent only subscribes to conversation turns and has no such reset handler. Vector count and successful retrieval matter more than a status label.

**7. Vector compatibility is simplistic.** Model identifiers are stored, but semantic comparisons do not filter by embedding model; dimension mismatch yields zero similarity. Changing embedding models is not a complete automatic migration/re-embedding workflow.

**8. Switching vaults warrants care.** The SQLite index uses a single default database. Its removal pass deletes records when old paths no longer exist, rather than explicitly deleting every record outside the newly selected vault. Old-vault records can remain if their files still exist. Do not assume a vault switch alone guarantees a perfectly isolated rebuilt index.

**9. Worker isolation is not a proven operating-system sandbox.** Third-party packages run in a subprocess with filtered environment secrets and parent-mediated SDK calls. This separates control paths, but the shown subprocess creation does not install an OS-level filesystem/network sandbox. Do not claim arbitrary hostile Python code has no ambient operating-system access.

**10. Declared features can be broader than current integration.** Full autonomous research ingestion, comprehensive code editing/review, email/calendar account integration, robust graph reasoning, and seamless automatic worker selection should not be inferred from agent names or roadmap language.

These limitations do not erase the implemented design. They explain which demonstrations are justified and where future engineering should focus.

## 16. API and data-ownership reference

### Two servers, two sets of APIs

| Surface | Selected endpoints | Main data owner |
|---|---|---|
| Python daemon, normally port 8787 | `/api/command`, `/api/state`, `/api/health`, `/ws` | Orchestration and runtime state |
| Python memory API | `/api/memory`, `/api/memory/search`, `/api/memory/graph`, `/api/memory/vault` | Memory Agent, Markdown vault, SQLite index |
| Python permission/model APIs | `/api/permissions`, `/api/audit`, `/api/providers`, `/api/routing` | Policy, audit, model configuration |
| Python Workforce API | `/api/workers`, `/api/workers/tasks`, `/api/store/available` | Installed worker records and runtime |
| Second Brain Next.js server, normally port 3000 | `/api/vault`, `/api/vault/corpus`, `/api/vault/remember`, `/api/vault/mirror` | Dashboard configuration and direct Markdown access |

Identical-looking `/api/...` paths in browser code belong to the server serving that application. The HUD's `/api` is proxied to Python; Second Brain's `/api/vault` is implemented inside Next.js.

### Questions about ownership

| Question | Answer |
|---|---|
| Who decides the next tool? | The planner/model combination, constrained by validated skills and permissions |
| Who actually opens an app? | A Python skill invoking the relevant OS operation |
| Who stores knowledge? | The vault writer, via the Memory Agent or dashboard server |
| Who decides what a model sees? | The calling code assembling prompts/results and the model router selecting a destination |
| Who searches all indexed note bodies? | The backend SQLite full-text index |
| Who produces the dashboard sky? | The browser's corpus mapper/layout/rendering pipeline |
| Who makes Obsidian edits available to Helios? | The backend's periodic filesystem scan |
| Who makes Obsidian edits visible in Second Brain? | Its server scan triggered by startup/Reload |
| Does an opened file automatically become memory? | No; it needs an explicit persistence path or a stored conversation/outcome mentioning it |
| Do all emitted events become notes? | No; the Memory Agent specifically records conversation turns, with separate explicit write paths |

## 17. Agent and skill reference

### The 14 built-in agents

| Agent | What to say it does |
|---|---|
| Orchestrator | Coordinates requests and agent lifecycle |
| Planner | Chooses and executes bounded sequences of tools |
| Health | Reads CPU, memory, disk, battery, network, and available hardware health data |
| Memory | Maintains the vault/index and serves recall/context |
| Voice | Speech input/output and related interaction state |
| Vision | Window/screen observation, with concrete accessibility and input skills |
| File | File operations and Downloads-change observation |
| Coding | Repository discovery and status inspection |
| Browser | Browser presence, opening URLs, and launching searches |
| Communication | Local notification behavior |
| Productivity | Persistent reminders |
| Automation | Event-triggered rules invoking skills |
| Device | Machine identity and device-related operations |
| Security | Security posture checks such as Defender, firewall, ports, startup, updates |

Security posture checks are not a malware-scanning engine. Coding-agent presence is not proof of a full autonomous software-engineering agent. These distinctions make your explanation more credible.

### The 48 built-in skills found in source

| Group | Skill names |
|---|---|
| Desktop/browser: 6 | `list_windows`, `capture_screen`, `open_url`, `web_search`, `open_in_app`, `notify` |
| Repository inspection: 3 | `git_status`, `project_info`, `find_repositories` |
| Files: 6 | `read_file`, `search_files`, `list_directory`, `write_file`, `move_file`, `delete_file` |
| Input/media: 7 | `click`, `type_text`, `press_keys`, `scroll`, `control_media`, `cursor_position`, `screen_size` |
| User interaction: 1 | `ask_user` |
| Memory: 2 | `recall`, `remember` |
| Phone: 2 | `phone_action`, `phone_capabilities` |
| Reminders/automation: 6 | `set_reminder`, `list_reminders`, `cancel_reminder`, `create_automation`, `list_automations`, `delete_automation` |
| Shortcuts: 2 | `do_shortcut`, `list_shortcuts` |
| Screen accessibility: 5 | `focus_window`, `find_elements`, `click_element`, `describe_screen`, `read_screen_text` |
| Security: 4 | `security_posture`, `listening_ports`, `startup_items`, `check_updates` |
| System: 4 | `launch_app`, `run_command`, `list_processes`, `read_telemetry` |

This count is from decorated definitions in the checked-out source, not 48 independent tools exercised during this review. Runtime availability depends on operating system, dependencies, permissions, and connected devices.

## 18. A presentation you can deliver in 10–12 minutes

### Opening — about 45 seconds

> “The problem I am addressing is that an assistant needs more than a chat window. It needs to know what I mean, act on the computer, remember useful context, and let me inspect what it has remembered. Helios separates these responsibilities into an execution runtime, a readable memory store, and visual interfaces.”

### Part 1: explain the three folders — about 90 seconds

Show the architecture diagram in section 2.

> “The Helios folder contains the running assistant: the Python daemon, planner, tools, and operational HUD. The Obsidian folder contains the durable notes. The Second Brain folder contains a separate application for exploring those notes visually. The shared Markdown vault is the integration contract.”

Point out that the operational HUD and the memory universe are different applications.

### Part 2: follow one request — about two minutes

Use “Remember that I prefer short answers” or a neutral demo project fact.

> “The interface sends the text to the daemon. The orchestrator records the turn and gathers machine state and relevant memory. The planner selects a registered skill. The permission engine checks the operation. The skill writes the note and returns a result. The system reports back and saves the conversation.”

Then explain a two-step action:

> “If an action needs observation first, the planner uses the result to decide its next step. The model proposes actions; the Python tools perform them.”

### Part 3: explain memory — about two minutes

> “There are several memory layers. Recent dialogue is held in RAM. Daily conversation notes preserve what was said. Session notes preserve recent action-oriented context. Explicit facts and preferences are separate durable notes. SQLite indexes these files, and optional embeddings can support similarity search.”

> “The model uses memory because Helios retrieves selected text and adds it to the input. This is retrieval, not retraining the model.”

Use the “Open Brave” → “Open YouTube in it” example for working context.

### Part 4: show why Obsidian matters — about 90 seconds

Show a neutral Markdown note and its frontmatter.

> “This file is the memory. Obsidian gives me a readable editor and a graph of the links. If I correct the file, the backend picks up the change on its next scan. If Helios is not running, I still own and can read the knowledge.”

Explain that a vault is a directory, and Obsidian itself is optional for the runtime.

### Part 5: show Second Brain — about 90 seconds

> “The visual app maps memory notes to stars and project notes to worlds. It reads the same directory through its own local server. The visual positions are layout choices; they are not embedding coordinates.”

If showing the rich default view:

> “This view uses the sample corpus to demonstrate navigation and layout. The actual connected vault has fewer notes. The Recall overlay here is currently a keyword-based interaction prototype; the Python backend has a separate real memory search path.”

### Part 6: state boundaries and next steps — about one minute

> “The implemented foundation is local orchestration, tools, permissions, editable Markdown memory, indexing, and visual exploration. The next engineering work is stronger privacy propagation, reliable worker-memory round trips, safer synchronization, and replacing the dashboard's mock Recall with backend retrieval and source-grounded answers.”

### Closing — about 20 seconds

> “Helios's central idea is that the assistant's knowledge should remain inspectable. The runtime acts, the vault remembers, Obsidian lets the user curate, and Second Brain makes the knowledge easier to navigate.”

## 19. Rehearsal and demonstration plan

### Preparation tonight

1. Read the opening explanation and practice drawing the section-2 diagram from memory.
2. Know which interface you are showing: HUD on 5173 or Second Brain normally on 3000.
3. Check the backend's reported vault location and dashboard connection separately.
4. Use a neutral demonstration note instead of showing personal transcripts.
5. Rehearse the exact remember/recall request with the configured model. A source implementation is not a substitute for testing the chosen model and local environment.
6. Have the Markdown guide available if a service or provider is unavailable.

### Starting the applications

The expected local virtual environment and frontend dependency folders existed when inspected. That does not verify that all optional voice/device dependencies are ready.

For Helios, from PowerShell:

```powershell
Set-Location 'C:\Users\vijen\Desktop\Helios\core'
.\.venv\Scripts\helios.exe up
```

This starts/checks the daemon and the HUD, then opens the HUD. The `Helios.bat` launcher is another entry point. The inspected launcher does **not** start the separate Second Brain app.

For Second Brain, in another terminal:

```powershell
Set-Location 'C:\Users\vijen\Desktop\Helios Second brain'
npm run dev
```

Use the URL printed by Next.js; it normally starts on port 3000 but can select a different available port. Run both apps as the same normal Windows user whose vault and runtime state you intend to demonstrate.

### A focused five-minute demo

| Step | Action | What it proves |
|---|---|---|
| 1 | Show the HUD's live connection and a harmless machine-state query | Request → planner/skill → real result |
| 2 | Ask: “Remember this as a fact titled Presentation Demo: the demo project's codename is Amber Finch.” | Explicit durable memory write |
| 3 | Open the resulting managed Facts note in Obsidian | Memory is a real readable file |
| 4 | Ask Helios to search memory for “Presentation Demo Amber Finch” | Real backend indexed recall with distinctive keywords |
| 5 | Edit the codename in the note to “Silver Heron”; wait for the memory scan | Human-curated memory can change |
| 6 | Ask Helios to explicitly recall the “Presentation Demo” note and inspect the current note snippet | Updated indexed content; old transcripts may still mention the prior value |
| 7 | Connect Second Brain in primary mode to the correct vault root, then Reload | Same Markdown becomes a visual memory node |

The phrases and codenames above are demonstration examples. This review did not create them or alter your vault.

Avoid treating a generic answer about the codename as sufficient proof of the edit: current RAM history and old transcripts can still contain the first codename. Inspect the specific updated note hit to show exactly what changed.

**Do not click “Write everything to vault” on the real vault during this demo.** That path can overwrite longer note bodies with visual excerpts. This caution comes from the actual write implementation, not a hypothetical objection to writing notes.

### If something does not work

| Symptom | Likely explanation / check |
|---|---|
| HUD cannot connect | Daemon or Vite server is not ready; verify expected ports and local runtime user |
| Model answer fails | Provider/key/model configuration or connectivity may be missing; live system monitoring and reading files can still be shown separately |
| Vault appears in the wrong place | Check vault root versus managed `Helios` child |
| Dashboard shows many rich projects unexpectedly | It may still be using demo data or stale data; check connection, primary mode, and actual corpus |
| Obsidian edit is not in dashboard | Click Vault → Reload |
| Obsidian edit is not in backend search | Wait for scan and use distinctive keywords; check that the file is inside managed memory |
| Semantic search is unavailable | Existing index has no vectors; keyword recall is the demonstrated path |
| Dashboard gives a suspiciously polished answer | Recall uses prototype/canned responses; do not present it as an LLM result |
| No project planets appear | Current real vault has no project notes |

## 20. Likely questions and answers

**“Why not just put everything in a database?”**

Because the durable knowledge is meant to be readable and editable outside the application. SQLite still helps search, but the notes remain portable and inspectable.

**“Is Obsidian the database?”**

The Markdown vault is the primary knowledge store. Obsidian is an editor/viewer for those files. SQLite is the derived backend search index.

**“Can Helios run without Obsidian installed or open?”**

Yes, its vault code can use a plain directory and create an Obsidian-compatible structure. Obsidian adds human editing and navigation.

**“Does Second Brain contain another copy of all the memories?”**

It holds a mapped corpus in browser memory. In primary mode, the durable data comes from shared Markdown. Its display excerpts are not a second authoritative full-text database.

**“Are the star positions the actual embedding vectors?”**

No. They are visual layouts. The backend has separate optional vectors in SQLite; the current stored index has none.

**“Does memory train the AI?”**

No. Selected remembered text is included in the prompt. Worker corrections can also be applied as stored rules. The model weights are unchanged.

**“Does it remember everything I do?”**

No. It records assistant conversation turns and explicit knowledge/action-context paths. System monitoring events, opened files, and everything on screen are not automatically turned into a complete lifetime record.

**“Will it remember after restarting?”**

The files survive. Fresh turns can retrieve saved knowledge, and today's session note can restore recent action context. RAM conversation history and active plans are not restored as a full previous session.

**“Is it all offline?”**

No. Local storage and orchestration are implemented, but model, embedding, and speech choices can involve cloud services. Offline operation depends on suitable installed local providers and dependencies.

**“Can the model execute arbitrary code by itself?”**

The planner proposes registered skills. Core validates and runs them through permission checks. Some powerful skills, such as shell execution, exist and require higher-risk handling. A worker package is also executable Python, so package trust and stronger isolation remain important engineering considerations.

**“Does every memory search use AI?”**

No. SQLite keyword retrieval requires no AI call. Automatic context is currently keyword-based. Optional semantic query embedding uses a model; the dashboard's mock Recall does not.

**“What if memory contains a mistake?”**

You can correct the note, and subsequent retrieval can see the edit. Duplicate statements in transcripts and current history may remain. The system does not comprehensively reconcile all contradictions.

**“Does deleting a note guarantee forgetting?”**

It removes that source and eventually its index/vector. It does not automatically remove every duplicate mention or current in-memory copy.

**“Are private notes completely protected from cloud inference?”**

Some embedding/context protections exist, but the inspected code has gaps between retrieval, planner routing, and worker scope. It should not be presented as a verified end-to-end privacy guarantee.

**“What is special about the shared folder design?”**

The applications interoperate through inspectable files rather than a hidden proprietary memory service. The same fact can be written by Helios, edited by a person in Obsidian, and visualized by Second Brain.

**“What is the most important next improvement?”**

Connect the dashboard to reliable backend retrieval and source-grounded answering, while fixing privacy propagation and safe writes. Those changes would align the visual experience with the actual memory runtime.

## 21. Glossary in plain language

| Term | Meaning here |
|---|---|
| Daemon | Background server process that keeps Helios running |
| Orchestration | Coordinating context, models, tools, and results |
| Agent | Component responsible for a category of work |
| Skill/tool | Concrete function the planner can ask Core to run |
| Capability | Named permission category associated with an operation |
| Event bus | In-process mechanism for publishing and receiving updates |
| Correlation ID | Label tying events and actions to the same request |
| Vault | Directory of Markdown notes |
| Frontmatter | Metadata block at the top of a Markdown file |
| Wikilink | `[[Name]]` relationship to another note |
| Index | Derived structure for finding stored data efficiently |
| FTS5 | SQLite's full-text search feature |
| Embedding | Numeric representation of text used for similarity comparisons |
| Cosine similarity | Comparison of the directions of two vectors |
| RAG | Retrieving stored information and including it in generation input |
| Context | Information currently supplied to a model |
| Upsert | Update an existing record/file or insert a new one |
| Corpus | Collection of data being searched or visualized |
| WebSocket | Persistent connection for live server-to-browser events |
| Model router | Code selecting the provider/model for a task |
| Worker | Installable specialist package using the Helios SDK |
| Audit trail | Stored record of decisions/actions for later inspection |

## 22. Source map and verification notes

These are the main files behind this guide. Links point to your local source, so you can open the implementation when preparing an answer. The source and stored-state observations were preferred over broad README claims.

### Execution and interfaces

- [Orchestrator: lifecycle, history, context, request and reply flow](C:/Users/vijen/Desktop/Helios/core/helios/orchestrator.py)
- [Planner: tool schemas, reasoning route, bounded execution, reporting](C:/Users/vijen/Desktop/Helios/core/helios/agents/planner.py)
- [Skill registry: validation and permission-gated execution](C:/Users/vijen/Desktop/Helios/core/helios/skills/registry.py)
- [API server: commands, memory, permissions, WebSocket](C:/Users/vijen/Desktop/Helios/core/helios/api/server.py)
- [Event bus and replay buffer](C:/Users/vijen/Desktop/Helios/core/helios/bus.py)
- [HUD proxy and token injection](C:/Users/vijen/Desktop/Helios/apps/desktop/vite.config.ts)
- [HUD event consumption and visual state](C:/Users/vijen/Desktop/Helios/apps/desktop/src/lib/useHelios.ts)
- [Application launcher](C:/Users/vijen/Desktop/Helios/core/helios/launcher.py)

### Backend memory and privacy

- [Memory Agent: recording, recall, working context, automatic context, embedding](C:/Users/vijen/Desktop/Helios/core/helios/memory/agent.py)
- [Vault: folder layout, note parsing/writing, Obsidian detection](C:/Users/vijen/Desktop/Helios/core/helios/memory/vault.py)
- [Index: schema, synchronization, keyword/vector search, graph](C:/Users/vijen/Desktop/Helios/core/helios/memory/index.py)
- [Remember and recall skills](C:/Users/vijen/Desktop/Helios/core/helios/skills/memory.py)
- [Configuration and secret-storage design](C:/Users/vijen/Desktop/Helios/core/helios/config.py)
- [Model router and privacy-tier selection](C:/Users/vijen/Desktop/Helios/core/helios/providers/router.py)
- [Permission levels](C:/Users/vijen/Desktop/Helios/core/helios/permissions/levels.py)
- [Permission engine and undo stack](C:/Users/vijen/Desktop/Helios/core/helios/permissions/engine.py)
- [Hash-chained audit log](C:/Users/vijen/Desktop/Helios/core/helios/permissions/audit.py)

### Second Brain

- [Dashboard connection, reload, primary/mirror flow](<C:/Users/vijen/Desktop/Helios Second brain/src/lib/vaultStore.ts>)
- [Dashboard server service and write/export behavior](<C:/Users/vijen/Desktop/Helios Second brain/src/server/vault/service.ts>)
- [Dashboard filesystem vault and upsert behavior](<C:/Users/vijen/Desktop/Helios Second brain/src/server/vault/vault.ts>)
- [Dashboard config and Obsidian registry detection](<C:/Users/vijen/Desktop/Helios Second brain/src/server/vault/paths.ts>)
- [Note-to-corpus mapping and corpus-to-note export](<C:/Users/vijen/Desktop/Helios Second brain/src/server/vault/mapper.ts>)
- [Compatible Markdown/frontmatter parser](<C:/Users/vijen/Desktop/Helios Second brain/src/server/vault/markdown.ts>)
- [Mock Recall implementation and canned responses](<C:/Users/vijen/Desktop/Helios Second brain/src/lib/recall.ts>)
- [Sample corpus](<C:/Users/vijen/Desktop/Helios Second brain/src/lib/corpus.ts>)
- [Layout algorithms](<C:/Users/vijen/Desktop/Helios Second brain/src/lib/field.ts>)
- [Import parsing and binary metadata behavior](<C:/Users/vijen/Desktop/Helios Second brain/src/features/import/ingest.ts>)
- [Browser interaction, Recall, and import sequencing](<C:/Users/vijen/Desktop/Helios Second brain/src/lib/store.ts>)
- [Vault connection and export UI](<C:/Users/vijen/Desktop/Helios Second brain/src/features/vault/VaultPanel.tsx>)

### Workers and other data flows

- [Worker SDK context, memory scopes, and learning calls](C:/Users/vijen/Desktop/Helios/core/helios_worker/context.py)
- [Structured correction helpers](C:/Users/vijen/Desktop/Helios/core/helios_worker/learning.py)
- [Worker bridge to real memory and model calls](C:/Users/vijen/Desktop/Helios/core/helios/workforce/bridge.py)
- [Worker installation records and runner selection](C:/Users/vijen/Desktop/Helios/core/helios/workforce/installed.py)
- [Worker subprocess execution](C:/Users/vijen/Desktop/Helios/core/helios/workforce/sandbox.py)
- [Worker matching and delegation](C:/Users/vijen/Desktop/Helios/core/helios/workforce/collaboration.py)
- [Workforce HTTP endpoints](C:/Users/vijen/Desktop/Helios/core/helios/api/workforce_routes.py)
- [Personal CFO correction example](C:/Users/vijen/Desktop/Helios/workers/personal-cfo/worker.py)
- [Voice pipeline](C:/Users/vijen/Desktop/Helios/core/helios/voice/pipeline.py)
- [Agent roster](C:/Users/vijen/Desktop/Helios/core/helios/agents/base.py)
- [Automation event handling](C:/Users/vijen/Desktop/Helios/core/helios/agents/automation.py)
- [Device job queue](C:/Users/vijen/Desktop/Helios/core/helios/mesh/jobs.py)

### What was verified, and what was not

Verified by reading source, checking selected configuration fields, inspecting directory structure, and opening the existing SQLite databases in read-only mode:

- Actual Obsidian registered vault and indexed note directories.
- Managed-note counts, note-type counts, index-link count, and zero stored vectors.
- Missing saved Second Brain connection config in the inspected user profile.
- Installed-worker record and existing local dependency/virtual-environment folders.
- Concrete flow differences between backend recall and dashboard mock Recall.
- Source-defined skill count and the main read/write paths.

Not verified by this documentation review: a live model response, successful voice capture/playback, phone connectivity, full worker correction round trip, GUI rendering, or a complete presentation rehearsal. No credentials or personal transcript bodies are reproduced here.

**The one sentence to remember:** Helios performs the work, the shared Markdown vault holds durable memory, Obsidian lets you inspect and curate it, and Second Brain turns that memory into a visual interface—with the current prototype and integration limits made explicit above.
