# HELIOS — project context

A handover document, not a changelog. It records the things that are **not** recoverable
by reading the code: why decisions were made, what was tried and rejected, which
constraints are deliberate, and where the traps are.

Last updated: 2026-08-04. Written for whoever picks this up next, including me.

---

## 1. What this is

An open-source, local-first AI Operating System. Not a chatbot and not an LLM wrapper:
a modular agent runtime that understands intent, plans work, executes across the
machine, monitors health and security, and reports back — always under the user's
control, always with an audit trail.

Owner: Vijender. Repo: `C:\Users\vijen\Desktop\Helios`. Licence Apache 2.0.

| | |
|---|---|
| Core | Python 3.12, FastAPI + asyncio, loopback only (`127.0.0.1:8787`) |
| HUD | Vite + React + TypeScript + react-three-fiber (`localhost:5173`) |
| Runtime data | `%LOCALAPPDATA%\Helios` — settings.json, token, audit.jsonl, memory.db |
| Memory vault | `~\Documents\Helios Vault\Helios\` (markdown, Obsidian-compatible) |
| Tests | 569 passing, `cd core && .venv\Scripts\python -m pytest tests -q` |
| Start | `Helios.bat`, or `cd core && .venv\Scripts\helios up [--lan]` / `helios down` |
| Workers | `workers/` (source), `helios worker new\|install\|list`, HUD `#workers` |
| Phone | `helios up --lan`, `helios devices pair`, `agents-remote/phone.py` under Termux |

Start it:

```bash
cd core && .venv\Scripts\helios serve      # daemon (auto-starts the overlay)
cd apps/desktop && npm run dev             # HUD
```

---

## 2. Non-negotiable design decisions

These were argued through and should not be quietly reversed.

**No cyan, anywhere.** Helios is the Greek sun god. Every JARVIS clone is cyan, so
refusing it is the point. The palette is real solar spectroscopy — umbra, photosphere,
chromosphere, corona. `--plasma` violet is reserved *exclusively* for Helios thinking;
if it appears on telemetry or decoration, that is a bug.

**The Corona is functional, not decorative.** Granulation churn = CPU, sunspots = open
alerts (one per, in its agent's sector), corona brightness = health score, prominences =
agent activity. The shader uses line-integral-convolution along a flow field to get
H-alpha fibril structure — isotropic FBM gives clouds, smeared-along-a-field gives hair.
Limb *brightening*, not darkening; the dark disc with a blazing edge is what makes it
read as the reference photography.

**Never fabricate telemetry.** Report `None` for readings that are unavailable (CPU
temperature on Windows without admin, for instance). A dashboard that invents plausible
numbers is worse than one that admits a gap.

**Every agent action routes through the permission engine.** Levels 0–4, hash-chained
append-only audit log, undo journal. Levels 3 and 4 always confirm; the API rejects
downgrading them. Irreversible capabilities always confirm regardless of level.

**Privacy tier is enforced in exactly one place** (the router). Tier 0 = on-device,
2 = cloud. Anything marked private is structurally incapable of reaching tier 2. That
guarantee is only worth something if it lives in one function, so it does.

**"Connected" means "verified working".** A provider whose health check fails is not
left enabled — otherwise the router presents an unreachable endpoint as the live route
and the user finds out mid-request.

**Plans are approved once, not per step, and once per task, not per round.** The preview
lists every step with the exact summary its individual confirmation would have shown.
Level 4 is exempt and always re-asks. A four-round task producing four prompts is how
people learn to click Allow without reading.

**Confirmation is a budget, and clicking spends it badly.** Clicking a video, scrolling,
the media keys and opening a URL were all level 2, and `input.control` was additionally
flagged irreversible — so they confirmed twice over. A prompt for every video is how
people learn to approve without reading, which is precisely what makes the level 3 and 4
prompts worth anything. The risk in a click was never the clicking; it is what sits
underneath. So `input.navigate` and `browser.navigate` are level 1, and the judgement
moved to the target's own label: `_RISKY_TARGET` in `skills/screen.py` escalates a
click to a confirmation when the thing being pressed reads as irreversible (delete,
buy, confirm, send, uninstall, sign out). Raw `input.control` — blind coordinate clicks
and arbitrary typing — keeps its level 2 prompt, because it is not navigation.

**Ask the useful question instead.** The prompt worth interrupting for is not "may I
click?" but "which of these did you mean?". `find_elements` annotates each result with
`views`, `seconds`, `age` and `looksOfficial` pulled out of its accessibility name, so
the model can pick the real song rather than the lyrics re-upload. Two caveats learned
live: statistics arrive as *separate* nodes from the title, so `_attach_loose_facts`
folds them in — and proximity alone is not ownership. Attaching by nearest neighbour
gave a button ("Live chat replay") the video's 272M views, then gave them to a sidebar
recommendation. It now requires a clickable target in the same column. Reliable on a
row-based results page; approximate on a watch page, where the layout is not rows.

**Automations are capped at level 2.** A rule that fires while the user is away cannot
ask first, so it is not permitted to do anything that would require asking. Refused at
creation, not at firing time.

---

## 3. Lines held — do not cross these

The user has asked for some of these directly. The answer was no, with the reason given
and the nearest workable alternative offered. Re-litigating them without the user
explicitly overriding would be wrong.

**Helios never stores or types a password, passcode or device unlock.** Requested
explicitly for phone unlocking (2026-08-04) and declined. A credential Helios can replay
is one anyone reaching Helios can replay, and the audit log would record the moments it
was used without recording the authority to use it. Credential work is delegated to the
OS credential store or the user's password manager, approved in *their* interface.

**The Security Agent is not an EDR and must not be described as one.** Behavioural
ransomware and credential-theft detection is a specialist multi-year domain with a
brutal false-positive problem. What ships is posture and exposure monitoring — read
only, no quarantine, no deletion — and it says so in its own description.

**Vision is opt-in and on-demand.** Screen capture is the largest privacy surface in the
product. Never continuous, never leaves the machine unless a cloud provider is enabled.
Reading window *titles* (`screen.inspect`, level 1) is deliberately separate from
photographing the screen (`screen.capture`, level 2).

**Protected roots.** Writing to or deleting inside Windows, Program Files or the Helios
data folder is refused outright whatever the level allows. A confirmation is not
informed consent if the user cannot tell that "tidy my downloads" resolved to System32.

**Delete is recoverable.** `delete_file` moves to a Helios trash folder and registers an
undo. Nothing removes bytes permanently.

---

## 4. Traps that have bitten more than once

**Package `__init__` shadowing — bit five times, now tested.** Never re-export a
singleton under the same name as a submodule. `helios.providers.router` resolving to the
`ModelRouter` *instance* instead of the module produces baffling `AttributeError`s far
from the definition. Established names: `model_router`, `audit_log`, `skill_registry`,
`voice_pipeline`, `device_registry`, `pairing_session`, `permission_engine`. The
`speakable` module was renamed to `helios/voice/speech.py` for the same reason.

Writing the convention down did not stop it recurring — it reappeared in `helios.mesh`
within an hour of being documented. `tests/test_no_module_shadowing.py` now walks every
package and fails on any collision; it found two more the moment it was written.

**PowerShell corrupts UTF-8 source files.** `Get-Content -Raw` + `Set-Content -Encoding
utf8` in PS 5.1 double-encodes (em-dashes become `â€"`), because it reads as cp1252.
Use the Edit tool for source changes, never a PowerShell regex rewrite.

**COM needs initialising per thread.** UI Automation calls inside `asyncio.to_thread`
must be wrapped in `uiautomation.UIAutomationInitializerInThread`, or the whole tree
reads as empty with a misleading "CoInitialize has not been called".

**Tkinter is not DPI-aware.** The overlay must call `SetProcessDpiAwareness`, or on a
125%-scaled display it believes 1920×1080 is 1536×864 and places the orb well inside the
desktop instead of in the corner.

**CUDA initialises lazily.** `WhisperModel(device="cuda")` *succeeds* on a machine with
no cuBLAS and only fails at the first matrix multiply, mid-transcription — after which
the context is wedged and every later call hangs. Hence `_prove_device`: run one real
inference on 200 ms of silence at load time, while failing is still cheap.

**The audit log has multiple writers.** The daemon and any CLI command that performs an
action both append. An in-process `threading.Lock` guards nothing across processes —
two writers trusting their own cached tip fork the chain into parallel histories, which
`verify` then reports as tampering. Fixed with an OS-level file lock and re-reading the
tip from disk under it. `helios audit repair` archives a forked log and starts fresh; a
hash chain cannot be mended after the fact, which is the point.

**"On screen" does not mean "in the focused window".** When the user asks Helios
something, the focused window *is* Helios. Both `describe_screen` and the element search
widen across all top-level windows for this reason. Cost two separate bug reports before
it was generalised.

**Elements below the fold report document coordinates.** A YouTube result comes back at
y=8196 on a 1080-pixel screen. `click` correctly refuses off-desktop coordinates, so
this presented as "I can't click things". `click_element` keeps the UIA element (not
just a coordinate) so it can `ScrollIntoView()` first.

**A pin is not a capability.** `resolve()` checked a pinned provider's tier and
usability but never whether it could do the task, so `embedding` pinned to a chat-only
provider returned a route that failed on every call — surfacing only as "semantic search
is off". The fallback path had always checked; the pin path had not.

**PowerShell writes a BOM.** `Out-File -Encoding utf8` and Notepad both prepend one.
`Settings.load` read strict `utf-8`, so a BOM sent it to the *defaults* — which presents
as every provider having disconnected itself. Reads are `utf-8-sig` now.

**The model invents paths it was never given.** Asked to look in Documents it wrote
`C:\Users\YourUsername\Documents`, which failed as "does not exist" and took the task
with it. Two defences: `_places()` states the real folders in the prompt, and `_resolve`
recognises a placeholder and answers with the actual home directory.

**A stuck model repeats itself rather than stopping.** Observed six identical directory
listings in one task, after which the user got the step summary instead of an answer.
"Do not repeat them" in the prompt is guidance, not a guarantee — `pursue` now keys every
executed call by skill plus arguments and refuses a duplicate, ending the loop when a
round proposes nothing new.

**A listing is not a read.** The model reported a file's first line having only listed
the directory; the line was plausible and wrong. `REPORT_PROMPT` now states that the
results are the only things observed and that a guess at a file's insides is a
fabrication. It correctly says "I did not read its contents" once told.

**The `.en` Whisper models are the wrong family for this user.** `base.en` is
English-only and largely American speech; "play the fourth one" came back as "play the
fourth winner's on" and song titles were unrecognisable. Measured on this machine,
multilingual `base` is both *faster* (1.05s vs 1.49s per clip on CPU) and more accurate
— `base.en` heard "fortuner song" as "4. fortunate song". `small` is right again but
3.3s on CPU. Default is now `base`, and `COMMAND_VOCABULARY` primes decoding toward
ordinals, app names and the words people actually say at Helios.

**The model download used to run inside the transcription timeout.** Switching model
meant the first utterance failed with "did not respond within 300s" — identical to the
hang that timeout exists to catch. Weights are fetched before the clock starts.

**UIA returns window furniture first, and lots of it.** A YouTube results page came back
as sixty tabs and Close buttons with not one video title: chrome sits near the root of
the tree and is always `onScreen`, so it both filled the traversal budget and won the
only sort key there was. Helios then said it could not find the song while looking
straight at it. `_rank` now separates chrome, page furniture and real content, collapses
the three-or-four duplicate nodes each result produces, and returns content in reading
order so "the first one" and "the fourth one" mean what a person would count.

**Never emit the prompt, never emit nothing.** One reply carried the answer *and* the
vault excerpts, the step transcript and 4 KB of raw element JSON — a weak model copying
its instructions back out. Two other turns ("fortuner song", "play the first song")
produced no reply at all, which reads as a crash. `_presentable` in the orchestrator
cuts at the first scaffolding marker and substitutes an honest sentence for silence.

**A passing suite does not mean every line has run.** `skills/desktop.py` called
`os.startfile` and `os.path.expandvars` without importing `os`. The module imported
fine, registered its skills fine, and 292 tests passed — because a NameError in a
function body only fires when that line executes, and every skill is a branch reached
only when someone asks for that exact thing. A user found it: "Search spotify for
'bairan'" returned `NameError: name 'os' is not defined`.
`tests/test_no_undefined_names.py` runs pyflakes over the package and fails on
undefined names, which holds across every branch at once. It carries a canary test,
because a static check that silently inspects nothing passes forever.

**Pip-installed CUDA is present but unreachable.** `nvidia-cublas-cu12` and
`nvidia-cudnn-cu12` put their DLLs in `site-packages/nvidia/*/bin`, which is on no
search path. PyTorch registers those directories itself; CTranslate2, which
faster-whisper runs on, does not — so installing the wheels changed nothing and the
loader went on saying "cublas64_12.dll is not found", advising the user to install what
they had just installed. `_enable_bundled_cuda()` calls `os.add_dll_directory` for each
and prepends them to PATH (CTranslate2 needs both). Error text that recommends a fix
must first check whether that fix is already applied.

**A page mid-render is not an empty page.** UI Automation exposes a Chromium window's
tab strip long before its document, so reading the screen the instant a search is
submitted truthfully returns furniture and nothing else. Helios reported that as fact —
"the results page didn't load any video thumbnails or titles" — when the results were a
second away and correct when checked by hand. `_settled()` retries while a reading is
empty or chrome-only (6 × 0.6s), and stops the moment real content appears, so a page
that is already loaded pays nothing. `click_element` needed the same treatment: asked
to click a result the instant the search was sent, the target genuinely is not there.
The tell is a first reading of `{"count": 0, "elements": []}` followed by a second
returning sixty.

**The repeat guard reintroduced the bug it was near.** Stopping the whole loop on the
first all-repeat round meant "open YouTube and play a song" ended at the open — the
model re-proposed the open, the loop quit, and the user was told "I did not actually
play any song". Now a barren round drops the repeats, tells the model plainly that
those steps are finished and to move to what is outstanding, and only a *second*
consecutive barren round stops the task.

**A client going away is not an error.** Starlette raises a bare `RuntimeError`, not
`WebSocketDisconnect`, when the socket closes between `queue.get()` and the send — so
every HUD refresh logged an ERROR traceback, which is how the genuinely broken things
get buried.

**"Yes." is not a goal.** Helios asked "the first song appears to be 'Bairan' — would
you like me to play it?", the user said "Yes.", and the next turn answered "I'm not
sure which specific song you'd like me to play" — then asked the identical question
again. The transcript was in the prompt the whole time; the model just did not join the
answer to its own question, and instructing it to is not a guarantee.
`_resolve_followup` in the orchestrator detects a bare agreement ("yes", "go ahead",
"haan") or a bare choice ("first one", "the top result") and restates the question
inside the goal, so there is nothing left to join. The user's own words are still what
gets recorded and displayed; only the planner's goal is expanded. A question asked
through `ask_user` never had this problem — the prompt now says so, because a question
in prose leaves the reply nothing to attach to.

**It will deny having abilities it has.** "I don't currently have access to see what's
on your screen" — said while holding `describe_screen`, `find_elements` and a click
tool, and immediately after having used them. Denials like this cost the user a whole
turn correcting it. The prompt now names the specific sentence as always wrong and says
the remedy is to call the tool, not to apologise.

**Opening is not playing, and a keypress is not an outcome.** Clicking a playlist in
Spotify navigates to it and stops there, silently. `control_media` compounded this by
reporting success purely from having sent a key, so Helios said "I played Trending Now
India" three times running while the user sat in silence. It now reads the player's own
window title before and after and returns `playing` and `nowPlaying` — Spotify sits at
"Spotify Premium" until something starts, then becomes "Paresh Pahuja - Dooron Dooron",
which is the cheapest honest answer to "did that work?" and needs no extra permission.
Detection is `now_playing()` in `skills/input.py`, ctypes rather than pywin32 because
user32 is already a dependency and this is not worth a new package.

**A turn that ran nothing must not report old work.** With the repeat guard dropping
every proposal, `report()` still summarised the steps from *earlier* rounds, so three
successive attempts produced the same "I played Trending Now India" word for word.
`pursue` now checks whether anything actually completed this turn and says so plainly
instead.

**There is no "Hey Helios" model, and three surfaces hid it.** Reported as "the hey
helios call does not wake up helios even when it is set to on". All of this was true at
once: the openWakeWord model files were never downloaded, so `Model(...)` raised
NO_SUCHFILE and the listener died on start; `available()` returned
`{"ready": True, "reason": "installed"}` because the *packages* imported; and the status
reported the wake word as `hey_helios` when openWakeWord ships only alexa, hey_jarvis,
hey_mycroft and hey_rhasspy — so the listener was matching **"Hey Jarvis"**, mentioned
only in a log line nobody reads. The user was saying the wrong phrase at a listener
that was not running, and every surface said it was fine.

`ensure_models()` fetches the weights on first use, `available()` verifies a model can
actually load rather than that an import worked, and the status now carries
`wakePhrase` — the words that genuinely trigger it. Saying "Hey Helios" needs a trained
model dropped at `%LOCALAPPDATA%\Helios\wake\hey_helios.onnx`; openWakeWord's training
notebook produces one, and nothing at runtime can substitute for it.

**Workforce: expertise ships as packages, not as commits.** `core/helios/workforce/` and
the `helios_worker` SDK. A worker declares its permissions with a *reason each*, and the
loader refuses a package whose tools need more than the manifest admits — the user
approves the manifest, so anything beyond it is access never agreed to. Full design in
[WORKFORCE.md](WORKFORCE.md).

Three properties hold the whole thing up, and none of them are advisory:
1. `effective = manifest ∩ user grant ∩ policy`, computed before the worker exists.
   Ungranted tools are withheld from the model rather than offered and refused — a model
   handed a tool it cannot use keeps reaching for it.
2. **Trust is provenance, not inspection.** Packages under the repo's own `workers/`
   run in-process; everything else runs in a subprocess. `InstalledWorkers.runner()` is
   what callers should use, so the safe path is the default rather than an opt-in.
3. The sandboxed child holds **no permissions and makes no decisions**. Every `ctx` call
   is a message to the parent. A compromised child can ask for anything and get nothing
   it was not granted, and its environment has every key stripped.

**A "learning" system built on prose learns nothing, then defends it.** `ctx.learn()`
takes a structured triple — subject, was, should_be — and refuses free-form feedback.
This is the Jarvis incident generalised: a conversational reply written into memory got
recalled, repeated and rewritten, and survived a daemon restart, an index rebuild and a
vault scrub because every turn re-recorded it. Corrections beat the model, keep the
wrong answer so the worker can explain itself, and live in private scope so one worker
cannot rewrite another's behaviour.

**Batch files need CRLF.** Written with LF, `Helios.bat` printed `'M' is not recognized`
— cmd was misparsing `REM`. It worked anyway, which is worse than failing.

**The same answer twice is proof the first one failed.** Asked to press the `f` key,
Helios heard `f11`, and then replied "I already pressed `f11` to toggle full screen"
**five times running** while the user corrected it four different ways and grew
progressively angrier. Each repetition was the model reading its own earlier work out
of `_recent_work()` and reporting it again instead of acting.

`Orchestrator._not_again` compares each reply against the previous assistant turn on
word overlap — bytes rarely repeat exactly when a model regenerates a thought — and
replaces a repeat with an admission that it is looping. The user is asking again
*because* the last answer failed, so repeating it cannot ever be right. Short
confirmations ("Done.") are exempt; it is long non-answers that signal the loop.

Worth noting what was *not* wrong: `press_keys` has had `f` (70) and `f11` (122) since
it was written. The capability was there; the model never reached for it and then
defended its mistake. Prompt now says a repeated or corrected request means the last
action was wrong, take a different one, and take the user literally — "the F key" is
`f`, not `f11`.

**A phone has no reachable port, so it dials out.** `mesh/jobs.py` — the device
long-polls `/api/device/next`, does the work, posts to `/api/device/result`. That
inverts who dials without inverting who decides: Helios still says what happens. What a
device can do is what it *advertised* at connect time, and the advertised list is built
from the implemented actions in `agents-remote/phone.py`, so it cannot drift from what
is real. An unoffered action is refused before it is queued — queueing work a device
cannot do just leaves it pending until it times out. Empty offers means "paired but not
currently connected", which is a different thing from "can do nothing".

Two lines held here, both load-bearing: the companion never types a password, PIN or
unlock, and an action it does not implement is refused **on the phone**, not on the PC.
The device the user is holding gets the last word.

**`helios down` could not stop a daemon started with flags.** The matcher required
`serve` to be the last argument, so `helios serve --host 0.0.0.0` — the form needed for
a phone — survived every `down`. The next `up` then correctly reported "already
running" for a daemon the user was certain they had stopped. Matched on position now,
and `up` says whether the daemon is on loopback or on the network, because that is the
difference between a phone reaching it or not.

**`helios down` once killed the terminal that ran it.** It matched substrings anywhere
in a command line, and the repo path contains both "helios" and "desktop". It now
matches on argument *shape*, only touches python/node/helios processes, and protects
itself and its parents. A stop command that takes your shell is worse than one that
misses something.

**In the DOM is not on screen.** The Workers panel used a `.sheet` class that does not
exist in the HUD's stylesheet, so it rendered `position: static` at the bottom of the
document — present, correct, invisible. Querying for the element found it and told me it
was fine. `getBoundingClientRect()` against the viewport is what answers "can the user
see this".

**Correlation ids are load-bearing.** `plan.approval` published without one meant the
Voice agent could not tell the turn began by speaking, so it stayed silent and the plan
timed out after 180 s. Any event that *ends* something a user is waiting on must carry
the correlation id.

---

## 5. Architecture, briefly

```
apps/desktop/     HUD — Corona view, Orrery view, panels
core/helios/
  orchestrator.py   turn handling; single exit point is _finish()
  bus.py            async pub/sub, `domain.subject.verb` topics
  permissions/      levels, policy engine, hash-chained audit, undo
  providers/        catalog (42), adapters, privacy-tier router
  skills/           43 skills, each bound to a gated capability
  agents/           14 agents
  memory/           Obsidian vault + SQLite FTS index
  voice/            wake word, STT, TTS, speakable, consent
  hotkey.py         Win32 RegisterHotKey, own message-loop thread
  overlay.py        floating dial, separate process, WS client
  interaction.py    ask_user — pause a plan and wait for an answer
```

**The turn flow.** `handle_command` → build context (working context + recalled notes +
machine state) → `planner.pursue()` → agent loop → `_finish()` (records working state,
speaks if the turn began by voice).

**The agent loop** (`PlannerAgent.pursue`) is the important recent change. It was
single-shot: one model call, one batch of tool calls, turn over — which is why anything
needing "look, then decide" stopped after the looking. Now each round sees every step
already taken and its result; when the model stops calling tools, its text is the
answer. Bounded at 6 rounds / 24 steps. A failed step stops the loop rather than
planning on top of something that did not happen.

**Skills are the only way Helios touches anything.** A skill whose capability is not in
`CAPABILITIES` fails to register — the set of things Helios can do is always a subset of
what the permission engine can gate. Skills are never invoked directly; `registry.run`
wraps every call in `engine.execute`.

---

## 6. State as of this writing

**Built and working:** all 14 agents; 43 skills; agent loop; Obsidian memory with
working-context session notes; voice (wake word, STT, TTS, global hotkey, spoken
approval, speakable output); screen reading and control via UI Automation; the Corona
and Orrery views; `.env` configuration; 42-provider router.

**Device mesh — desktop half done (2026-08-04).** Pairing by six-digit code (two-minute
window, three attempts, burned on use), per-device tokens, per-capability grants
defaulting to read-only, immediate revoke, emergency disconnect. `/api/device/*` for
paired devices, `/api/mesh/*` for the user. `agents-remote/companion.py` is a reference
client using only the standard library — it proves the protocol and is what a mobile
app should be written against. Remote devices are hard-capped below level 3.

Two honest limits: this is **LAN trust with a paired bearer token, not zero-trust**
(mTLS with pinned certs is the right end state), and the daemon binds to loopback by
default so another device cannot reach it until started with `--host 0.0.0.0`. The
`/api/mesh` response reports `reachable: false` in that state rather than letting
pairing mysteriously time out.

**Phone, both directions (2026-08-06).** Phone → PC was built with the mesh; PC → phone
is `mesh/jobs.py` plus `skills/phone.py` (`phone_action`, `phone_capabilities`) and
`agents-remote/phone.py`, a Termux companion that offers notify, battery, speak,
vibrate, clipboard, torch, volume and open_url. `GET /companion.py` serves the script
unauthenticated so a phone with no token yet can fetch it with one curl — it is our own
open-source file with no secrets, and the pairing code is still what grants anything.

**Not built:** a packaged Android app (Termux is the current answer), SMS and calls
(possible, but sending on someone's behalf needs its own consent design, not a line in
a dict), mTLS for the mesh, the Tauri shell
(needs Rust; the HUD runs as a web app), plugin SDK (Phase 5), OCR, browser DOM control
via CDP, email/chat in the Communication agent.

**Known weak point:** the connected model is `poolside/laguna-s-2.1:free` via OpenRouter
— a coding-oriented free model that is the weakest link in planning and tool use. Much
of the "it said it couldn't do that" behaviour traces to model quality, not missing
capability. Pinning `HELIOS_ROUTE_REASONING` to something stronger in `.env` is the
single highest-leverage improvement available.

**Environment notes:** RTX 3050 (4 GB) — CUDA present but cuBLAS/cuDNN are not, so
Whisper runs on CPU; `pip install nvidia-cublas-cu12 nvidia-cudnn-cu12` would give
roughly a 10× speedup. Security agent legitimately reports MySQL (3306), PostgreSQL
(5432) and SMB (445) listening beyond loopback on this machine.

---

## 7. How the user works

- Wants the plan before implementation, and approves before building.
- Values honesty about what is not built over optimistic framing. Say "not built" plainly.
- Reports problems from real use; each one so far has traced to a genuine bug worth
  fixing rather than a misunderstanding. Diagnose with real data before theorising —
  every time a cause was guessed at in this project, the guess was wrong.
- Asks for ambitious visual work and supplies references; follow the reference's *form*
  while keeping the established palette.
