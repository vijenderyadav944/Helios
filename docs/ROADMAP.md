# Roadmap

All 14 agents run. Each has a real but narrow first version — what is not yet built is
listed per agent below, and the same text appears in the HUD, so the app never claims
more than it does.

---

## Built

**Phase 0 — Foundation**

- Event bus, orchestrator, agent supervisor
- Permission engine (levels 0–4), hash-chained audit log, undo journal
- Model router across 42 providers, privacy tiers enforced in one place
- Voice: wake word, STT, TTS
- The Corona HUD

**Phase 1 — Mind**

- Planner Agent: goals → validated steps → execution, with native tool calling
- Plan approval in one look; level 4 still confirms individually
- Result synthesis — it reports what it found, not what it did
- Memory in an Obsidian vault, wikilink graph, hybrid search
- Memory Browser, command palette, live plan card

**Phase 3 — Hands (partial)**

- 30 skills across files, system, desktop, dev, security, planning
- Protected roots, recoverable delete, undo for writes and moves

---

## Per agent: what is still to come

| Agent | Built | Next |
|---|---|---|
| **Orchestrator** | Turn routing, agent supervision, failure isolation | Multi-turn plan revision, agent-to-agent delegation |
| **Planner** | Decomposition, validation, execution, reporting | Re-planning after a failed step; parallel steps |
| **Health** | CPU, memory, disk, GPU, thermals, battery, network | SMART status, driver and update checks, bottleneck analysis |
| **Memory** | Vault, wikilinks, FTS + semantic search | Timeline view, memory editing UI, automatic consolidation |
| **Voice** | Wake word, STT, TTS, push-to-talk | Trained "Hey Helios" model, barge-in, streaming TTS, speaker ID |
| **Vision** | UI Automation tree, window titles, screen capture, mouse and keyboard control | OCR for pixels the tree cannot reach, document and video understanding |
| **File** | Search, read, write, move, recoverable delete, Downloads watch | Organisation, duplicate detection, compression, encryption, cloud sync |
| **Coding** | Repository discovery, git status, project detection | Writing and reviewing code, running tests, Docker, CI/CD, pull requests |
| **Browser** | Opening pages and searches | Form filling, extraction, tab control, login via password manager |
| **Communication** | Desktop notifications | Email, WhatsApp, Telegram, Slack, Discord, SMS, calls, meetings |
| **Productivity** | Persistent reminders | Calendar, tasks, notes, focus mode, time tracking, daily summaries |
| **Automation** | Event-triggered rules, level 2 ceiling | Schedules, multi-step workflows, visual builder, scripting |
| **Device** | This device's identity and network | **Pairing — not built.** See below. |
| **Security** | Defender, firewall, exposed ports, startup items, updates | Sysmon/ETW event surfacing, USB events, breach checks, browser extension audit |

---

## Remaining phases

**Phase 2 — Voice, finished.** Trained wake word, barge-in, streaming TTS, speaker ID.

**Phase 4 — Eyes.** OCR, UI Automation tree, local VLM. Vision stays opt-in and
on-demand; the HUD shows an unmissable indicator whenever a frame is captured.

**Phase 5 — Plugins.** SDK with manifest-declared permissions, out-of-process
execution, JSON-RPC over stdio. Three reference plugins.

**Phase 6 — Mesh.** Device pairing, sync, Android agent via Tauri mobile.

There is currently **no way to link a second device** — the Device Agent reports on this
machine only. Doing it properly needs four things that do not exist yet:

1. **A pairing handshake.** mDNS to find each other on the LAN, then a QR code carrying
   a one-time key so the two ends can pin each other's certificates. Trust-on-first-use
   over a code you physically read is the only model that does not need an account.
2. **An agent binary for the other device.** `agents-remote/` is scaffolded but empty.
   Tauri 2 covers Android and iOS from the same codebase as the desktop shell.
3. **Remote capability routing.** The skill registry is local-only today. Running
   `read_file` on your phone means a capability namespace (`phone:file.read`) and a
   permission level for reaching across the boundary at all — `device.remote_execute`
   already exists at level 4 for exactly this.
4. **An encrypted transport.** mTLS over the LAN, with one-click revoke and an emergency
   disconnect that drops every peer at once.

Until then, running the daemon on a second machine gives you a second independent
Helios, not a linked one.

### Phone unlocking — not planned, at any phase

Helios will not store a device passcode or type one on your behalf. This is the same
line the Browser and Communication agents hold, and it is architectural rather than a
setting: a credential Helios can replay is a credential anyone who reaches Helios can
replay, and the audit log would then contain the moments it was used but not the
authority to have used it.

What a paired phone can do without ever holding a secret:

- unlock itself, with your face or fingerprint, in response to a prompt Helios sends
- act on what is already unlocked — notifications, clipboard, media, files, an app link
- run anything the companion app is granted, under Android's own permission model

That is the same trade every phone-adjacent assistant makes, and it is the reason they
are worth trusting with anything at all.

**Phase 7 — Ecosystem.** Browser extension, plugin marketplace, docs site, iOS.

**Also outstanding:** the Tauri shell. The HUD currently runs as a Vite web app; the
native wrapper (tray, global hotkeys, overlay, ~10 MB binary) needs Rust installed.

Worth being precise about what packaging does and does not buy, because it is easy to
assume otherwise: **an .exe grants no additional access.** The daemon already runs as a
native process with the user's full privileges — it reads the accessibility tree, drives
the mouse and keyboard, and captures the screen today. Packaging is about *ergonomics*:
one installer instead of two terminals, a tray icon, autostart, global hotkeys that work
when the browser is not focused, and a window with no address bar. Those are real, but
they are not capabilities.

Anything Helios "cannot" do is a skill nobody has written yet, not a permission wall.

---

## Deliberate scope decisions

**The Security Agent is not an EDR.** Behavioural ransomware and credential-theft
detection is a specialist multi-year domain with a brutal false-positive problem.
Shipping a heuristic labelled "malware detection" would be worse than shipping nothing.
What exists is posture and exposure monitoring — read only, no quarantine, no deletion —
and it says so in the agent's own description.

**Helios never stores or types your passwords.** When Browser and Communication agents
grow login support, credentials will be delegated to the OS credential store or your
password manager, approved in *their* interface. This is architectural, not a setting.

**Automations are capped at level 2.** A rule that fires while you are away cannot ask
you first, so it is not permitted to do anything that would require asking. Rules that
would run a level 3+ skill are refused at creation, not at firing time.

**Vision is opt-in and on-demand.** Screen capture is the largest privacy surface in the
product. It is never continuous, never leaves the machine unless you enable a cloud
provider, and reading window *titles* is a separate, lower-level capability so the
common case does not require photographing your screen.
