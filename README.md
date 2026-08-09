# HELIOS

**An open-source, local-first AI Operating System.**

Helios is not a chatbot and not an LLM wrapper. It is a modular agent runtime that
understands intent, plans work, executes across your devices, monitors system health
and security, and reports back — always under your control, always with an audit trail.

> Named for the Greek sun god, who *sees all and hears all* and reports what he saw.

![The Corona — a WebGL star whose surface is live system state, with all fourteen agents on the orbit rail](docs/screenshots/hud-01-corona.png)

*Everything in that frame is live: the health score, the fibril churn tracking CPU, one
sunspot per open alert, and the security findings on the right are real ones from the
machine it is running on.*

---

## Start it

Double-click **`Helios.bat`**, or:

```bash
cd core
.venv\Scripts\helios up        # daemon + HUD + browser
.venv\Scripts\helios up --lan  # …reachable by a paired phone
.venv\Scripts\helios down      # stop all three
```

`up` waits until each service genuinely answers before opening the browser, and is safe
to run twice — it starts only what is not already running, and tells you whether the
daemon is on loopback or on the network.

Loopback is the default. Binding to every interface exposes Helios to your network, and
that should be a decision you make rather than one a double-click makes for you.

---

## Your phone

Helios can act on a paired phone — notify, battery, speak, vibrate, clipboard, torch,
volume, open a link — and the phone can ask Helios to act on the PC.

**On the computer:**

```bash
.venv\Scripts\helios up --lan
.venv\Scripts\helios devices pair      # prints a 6-digit code, valid 2 minutes
```

**On the phone** — install **Termux** *and* **Termux:API** from F-Droid (both; the
second is easy to miss), then in Termux:

```
pkg install python termux-api
curl -O http://<your-pc-ip>:8787/companion.py
python companion.py pair <your-pc-ip> <code>
python companion.py serve
```

`serve` holds the line: a phone has no reachable port, so it connects out and asks for
work. That inverts who dials without inverting who decides.

Manage it with `helios devices list` and `helios devices revoke`. Revoking rotates the
token immediately and keeps the record, so the audit trail can still name the device.

**Two limits, deliberately.** Nothing types a password, PIN or unlock — a credential
Helios can replay is one anyone reaching Helios can replay. And the phone gets the last
word: an action it does not offer is refused on the device in your hand, not on the PC.

---

## Helios Workforce — installable AI workers

Expertise arrives as a **package**, not as a change to this codebase. That is the whole
point: a new capability is a folder someone installs, not a pull request.

```bash
.venv\Scripts\helios worker new my.worker      # scaffold worker.yaml + worker.py + a test
.venv\Scripts\helios worker publish workers\my-worker   # validate as a registry would
.venv\Scripts\helios worker install workers\my-worker   # review permissions, then install
.venv\Scripts\helios worker list
```

Or browse and install from the HUD: the **Workers** button, `Ctrl+Shift+W`, or
`localhost:5173/#workers`. Available and Installed tabs, search, categories, and an
install dialog that shows every capability with the author's own reason and a tick-box
each — a partial grant is a first-class option.

A worker is a manifest, a prompt, tools, and declared permissions:

```yaml
id: research.analyst
runtime: { entrypoint: worker.py:ResearchAnalyst }
permissions:
  - id: browser.navigate
    reason: Open and read the pages it cites in its findings   # shown at install time
memory: { global: read, project: write, private: write }
```

Five ship with Helios: Research Analyst, Salesforce Architect, Startup Advisor,
Freelancer Hunter, Personal CFO.

**Workers get better without being republished.** Correct one — "Zomato is groceries,
not dining" — and the correction is stored as a structured triple in that worker's
private memory and applied from then on. Prose is deliberately refused: free-form
feedback written into memory gets recalled, repeated and rewritten until a passing
remark becomes a fact the worker defends.

**Anything Helios did not ship runs in a subprocess.** The child process holds no
permissions and makes no decisions — every `ctx` call is a message to the parent, which
checks the grant and runs it. A worker that subverts the child entirely can still only
*ask*. It also gets an environment with every API key stripped, because it never calls
a model itself. See [docs/WORKFORCE.md](docs/WORKFORCE.md).

---

## Status

**All 14 agents run.** Helios does real work on your machine — it is not a chat window.

- Orchestrator daemon with an async event bus
- **Planner** that turns a goal into steps, using native tool calling, and executes them
  — with the conversation so far, so "open YouTube in it" knows which browser you meant
- **40 skills** — read and search files, write, move, recoverable delete, run commands,
  launch apps, open pages in a *named* browser, **see and click what is on screen**,
  type, press keys, scroll, capture the screen, check security posture, read git
  status, set reminders, create automations, and stop mid-plan to ask you a question
- Permission engine (levels 0–4), hash-chained audit log, undo journal
- Model router across **42 providers** — cloud and local, user-selectable
- Memory in an **Obsidian vault** you own
- Voice — wake word, speech-to-text, text-to-speech, all with a local default
- The HUD: a live WebGL sun whose surface *is* your system state

```
You: Which three processes are using the most memory right now?
Helios: brave.exe 549.7 MB, claude.exe 481.2 MB, MsMpEng.exe 458.4 MB.

You: Is my antivirus and firewall turned on?
Helios: Yes — Defender is enabled with real-time protection and tamper protection,
        signatures updated 1 day ago, and the firewall is on for all three profiles.
```

Each agent has a real but narrow first version. What each one does *not* yet do is
stated in the HUD and in [`docs/ROADMAP.md`](docs/ROADMAP.md) — nothing is a stub
pretending to be finished.

| Agent | Today |
|---|---|
| Orchestrator | Routes turns, supervises agents |
| Planner | Decomposes goals, validates and runs plans |
| Health | CPU, memory, disk, GPU, thermals, battery, network |
| Memory | Obsidian vault, wikilink graph, search |
| Voice | Wake word, STT, TTS |
| Vision | Window titles, on-demand screen capture |
| File | Search, read, write, move, recoverable delete, Downloads watch |
| Coding | Repository discovery, git status, uncommitted work |
| Browser | Opens pages and searches |
| Communication | Desktop notifications |
| Productivity | Persistent reminders |
| Automation | Rules that run a skill when an event fires (level 2 ceiling) |
| Device | This device's identity and network |
| Security | Defender, firewall, exposed ports, startup items, updates |

---

## Quick start

```bash
# 1. Core daemon
cd core
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -e ".[dev]"
helios serve

# 2. HUD (separate terminal)
cd apps/desktop
npm install
npm run dev
```

Open http://localhost:5173.

Helios runs entirely on `127.0.0.1`. Nothing leaves your machine unless you connect
a cloud provider yourself.

---

## The HUD

Two views, `Ctrl+O` between them.

**The Corona** — a WebGL star modelled on H-alpha solar photography: hair-like fibrils
following magnetic field lines, penumbral fans radiating out of sunspots, a white-hot
limb, and loop prominences arcing off the edge. None of it is decoration:

| What you see | What it means |
|---|---|
| Fibrils churning faster | CPU load |
| Surface temperature and brightness | Health score |
| Sunspots | One per open alert, in its agent's sector |
| Prominences erupting | An agent doing work |
| The star brightening and steadying | Helios is speaking or listening |

**The Orrery** — the same star seen from outside, with thirteen worlds orbiting it, one
per agent, ordered outward to match the orbit rail. When an agent starts working the
camera flies to its planet; when things go quiet it pulls back to the whole system. The
navigation *is* the status display. The Device and Memory agents get networked globes —
glowing graticules with data points that light up as those agents work.

![The Orrery — thirteen agent worlds orbiting the star, ordered outward to match the rail](docs/screenshots/hud-02-orrery.png)

`Ctrl+K` opens the command palette. Every skill is listed with what it does and the
permission level it runs at, so what Helios can do is never a mystery.

![The command palette, listing skills with their permission levels](docs/screenshots/hud-03-palette.png)

`Ctrl+M` opens the memory browser, which reads the same Obsidian vault you can open
yourself.

### Capturing these

With `helios serve` and the HUD both running:

```bash
node scripts/shoot-hud.mjs
```

---

## AI providers

Helios talks to whatever you connect it to. Nothing is enabled by default.

**Local / self-hosted** — Ollama, LM Studio, llama.cpp, vLLM, LocalAI, Jan, KoboldCpp,
GPT4All, text-generation-webui, Text Embeddings Inference

**Cloud** — OpenAI, Anthropic, OpenRouter, Google Gemini, Groq, Mistral, DeepSeek,
xAI, Cohere, Together, Fireworks, Perplexity, Cerebras, SambaNova, Nebius, Hyperbolic,
Novita, DeepInfra, Moonshot, Z.AI, Qwen/DashScope, Baseten, Replicate, Azure OpenAI,
AWS Bedrock, Google Vertex AI, GitHub Models, Ollama Cloud

Add one in **Settings → Connections**, or:

```bash
helios providers list
helios providers connect openrouter --key sk-or-...
helios providers test openrouter
```

Or put it in a `.env` — copy [`.env.example`](.env.example) to `.env` in the repo root:

```bash
HELIOS_ENABLE=ollama,openrouter
OPENROUTER_API_KEY=sk-or-...
HELIOS_OPENROUTER_MODEL=anthropic/claude-sonnet-4.5
HELIOS_ROUTE_CODE=ollama:qwen2.5-coder
```

Standard names (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, …) are picked up as-is, so an
existing `.env` usually needs no changes. Keys set there take precedence over the OS
credential store and are never written back to it — deleting a line actually removes
that key. Real environment variables beat the file, so containers and CI work the way
you would expect.

Most providers speak the OpenAI wire format, so they are declarative catalog entries
(`core/helios/providers/catalog.py`) rather than hand-written code. Adding a new one is
usually a ~10-line entry. Anthropic, Gemini, Cohere and Bedrock get native adapters
because their APIs genuinely differ.

### Privacy tiers

Every provider carries a tier, and the router enforces it:

| Tier | Meaning |
|---|---|
| 0 | On-device. Never leaves the machine. |
| 1 | Self-hosted remote — your own server on your own network. |
| 2 | Third-party cloud. |

Memory and context marked `private` are **structurally incapable** of reaching a tier-2
provider. That is enforced in the router, not by convention.

---

## Seeing and clicking

Helios reads the screen through **UI Automation** — the accessibility tree — rather
than by guessing coordinates from a screenshot. That gives it every button, link, field
and list item by name, with real positions, and it keeps working when the window moves.
Browsers expose their page content the same way, so "the first search result" is
findable without a separate browser driver.

```
describe_screen    what the user is actually doing, across every window
find_elements      what is on screen right now, named and positioned
click_element      click one of them by name
type_text          type into whatever has focus
press_keys         'enter', 'ctrl+t', 'alt+tab'
scroll             reach what is below the fold
read_screen_text   the visible text, no vision model needed
capture_screen     an actual screenshot, when the tree is not enough
```

Input goes through Win32 `SendInput`, so the events are indistinguishable from real
ones and applications that ignore synthetic messages still respond. It is DPI-aware,
and a coordinate outside the desktop is refused rather than clicked.

**"What am I watching?" does not read the focused window.** When you ask Helios
something, the focused window is usually Helios — so the thing you mean is a *different*
one. `describe_screen` looks across every open window, drops shell furniture like
Program Manager and the NVIDIA overlay, ranks what is left for whether it looks like
content, and reads the winner. Ask it what you are watching and it answers with the
video title, not a guess from the conversation.

**Clicking always asks first.** `input.control` is marked irreversible — there is no
undo for a click, and one at the wrong place can hit "Delete" in a dialog nobody saw.
No policy setting can wave it through, and the confirmation names the target
("Click 'Minimize' on screen"), not just a coordinate pair.

Reading the screen is a separate, lower-level capability (`screen.inspect`, level 1)
from photographing it (`screen.capture`, level 2) — knowing which button exists is far
less invasive than an image of everything you have open.

---

## Memory

Long-term memory is a folder of markdown notes in an **Obsidian vault** — by default
`~/Documents/Helios Vault/Helios/`.

```
Helios/
  Conversations/2026-08-01.md    one note per day, like a journal
  Projects/ALPR Edge.md
  People/Vijender.md
  Devices/RTX 3050.md
  Preferences/
  Facts/
```

That choice does real work:

- **You can read and edit what Helios remembers**, in Obsidian or any text editor,
  without Helios running. Change a note and Helios agrees with you on the next scan.
  Delete one and it forgets.
- **`[[wikilinks]]` are the knowledge graph.** There is no separate graph database to
  drift out of sync with what you can see.
- **If you stop using Helios, your memory is still a folder of markdown.** Nothing is
  trapped in a proprietary store.

Obsidian itself is optional — a vault is just a directory. Helios adopts the vault you
opened most recently if Obsidian is installed, and creates a plain folder if not.

```bash
helios memory status
helios memory search "alpr edge"
helios memory vault "D:\Notes\My Vault"
```

Search is SQLite FTS5, plus semantic search when an embedding provider is connected.
Set `privacy: private` in a note's frontmatter and its contents are only ever embedded
on-device, and are withheld from any prompt routed to a cloud model.

### Helios Memory — the same vault, as a sky

**Helios Memory** is the second half of this: the same markdown vault rendered as a
navigable universe, where every note is a star coloured by how recently you touched it.
It reads and writes the identical frontmatter format, so a memory the agent mesh writes
here shows up there, and one imported there is available to the agents on their next
scan.

![Helios Memory — the vault as a navigable sky, projects as worlds](docs/screenshots/memory-01-cosmos.png)

There is no search bar. You ask a question and the sky rearranges: everything irrelevant
dims, the memories that answer you glide forward into a constellation, and the written
answer names its sources.

![Recall — the sky dimmed, matching memories drawn into a constellation with the answer beside it](docs/screenshots/memory-02-recall.png)

---

## Voice

Fully offline by default.

- **Wake word** — openWakeWord, "Hey Helios", detected on-device. Off by default.
- **Speech-to-text** — faster-whisper local; optional Groq / OpenAI / Deepgram / ElevenLabs
- **Text-to-speech** — Windows Speech out of the box, since it needs no download;
  Piper and Kokoro locally for much better quality; optional edge-tts, OpenAI,
  ElevenLabs, Deepgram, Azure

### From anywhere: `Ctrl+Shift+Space`

Press it with anything on screen — a game, a full-screen video, nothing at all. A small
orb appears in the corner while the microphone is open; speak, stop, and Helios acts and
answers out loud. No window to find first, no key to hold.

`RegisterHotKey` claims the combination at the OS level, so it fires whatever has focus.
It stops recording when you stop talking rather than on a key release, which is how an
assistant should behave when you are looking at something else. The mic is open for
exactly one utterance and closed straight after, so Windows' recording indicator is
honest about when Helios is listening.

```bash
helios voice hotkey                    # show the current one
helios voice hotkey ctrl+alt+h         # change it
helios voice hotkey --disable
helios voice overlay --demo            # see the orb without saying anything
```

If another application already owns the combination, registration fails loudly and the
Voice agent reports it — a hotkey that silently does nothing is the worst outcome.

The orb runs as its own process. Tkinter insists on owning the main thread, and a
status light that could wedge the orchestrator would be a bad trade — so it is just
another client of the daemon's WebSocket, watching the same events the HUD does. If it
crashes, Helios does not notice.

### In the HUD

Hold space (or the mic button), speak, release. The transcript appears, gets sent, and
Helios answers aloud — speaking to it is a conversation, not a way of filling in a text
box. Typed commands stay silent unless you turn **Speak** on. Anything risky still stops
at the plan card for approval either way, so a spoken command is no less safe.

The speech model is loaded at startup rather than on your first key press. A first-run
download takes minutes, and paying for it mid-sentence is indistinguishable from a hang.

```bash
pip install -e ".[voice]"   # faster-whisper, openWakeWord, Piper
helios voice status         # shows which engines are ready, and which device
```

**GPU transcription on Windows.** Having an NVIDIA card is not the same as having the
CUDA runtime — CUDA initialises lazily, so a model loads happily and then fails at the
first matrix multiply with `cublas64_12.dll is not found`. Helios proves the GPU works
on 200 ms of silence at startup and falls back to CPU when it doesn't, so it always
works. For the ~10× speedup, install the runtime wheels:

```bash
pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
```

On CPU, prefer a smaller model — `base.en` transcribes a short clip in well under a
second, where `medium.en` takes several. Settings → Voice shows which device is in use.

---

## Safety model

Every action any agent takes passes through one policy engine:

```
action -> capability -> level 0-4 -> allow | prompt | deny -> audit -> undo journal
```

| Level | Examples |
|---|---|
| 0 | Read-only |
| 1 | Open apps, search, read files |
| 2 | Browser automation, install software, move files |
| 3 | Delete files, terminal commands, registry, firewall |
| 4 | Disk format, credentials, boot config, remote execution |

Levels 3 and 4 always require explicit confirmation. The audit log is append-only and
hash-chained. Helios never performs a destructive operation silently, and never stores
or types your passwords — credential work is delegated to your OS credential store or
password manager, approved in *their* interface.

**Plans are approved once, not per step.** The plan preview lists every step with the
exact summary its individual confirmation would have shown — the real path, the real
command — so one approval is informed consent for the sequence. Level 4 is exempt and
always asks again at the moment it runs.

Three guards worth knowing about:

- **Protected roots.** Writing to or deleting inside Windows, Program Files or the
  Helios data folder is refused outright, whatever level you have allowed. A
  confirmation is not informed consent if the user cannot tell that "tidy up my
  downloads" resolved to `C:\Windows\System32`.
- **Delete is recoverable.** `delete_file` moves to a Helios trash folder and registers
  an undo. Nothing removes bytes permanently.
- **Automations are capped at level 2.** A rule that fires while you are asleep cannot
  ask you first, so it is not allowed to do anything that would need to.

---

## Licence

Apache 2.0. See [`LICENSE`](LICENSE).
