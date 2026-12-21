<div align="center">

# Cangshan · 藏山 (`jarvis-write`)

**Zero Plot-Holes Past Chapter 100 · Paragraph-Level De-AI · 50–75% Lower Input Cost · One-Click Novel to Comic-Drama & CapCut Draft**

[![Latest Release](https://img.shields.io/github/v/release/ynnyh/jarvis-write?style=flat-square&color=33454e&label=Release)](https://github.com/ynnyh/jarvis-write/releases/latest)
[![License](https://img.shields.io/badge/License-Apache--2.0-b08d4f?style=flat-square)](LICENSE)
[![Tests](https://img.shields.io/badge/Tests-2200%2B%20Passed-3d7050?style=flat-square)](#testing--quality-gates)
[![Website](https://img.shields.io/badge/Docs-Website%20%26%20Live%20Demo-33454e?style=flat-square)](https://ynnyh.github.io/jarvis-write/)

**English** · [简体中文](README.md) · [🌐 Website & Docs](https://ynnyh.github.io/jarvis-write/) · [🖥️ Download Windows Desktop](https://github.com/ynnyh/jarvis-write/releases/latest) · [🧩 De-AI Skill](skills/cangshan-deai/SKILL.md) · [🫂 Community](#community)

</div>

---

> ⚡ **30-Second Zero-Key Demo**: Download the Windows desktop app, open Home, and click **"Try Demo Book (No API Key)"** to immediately explore 3 finalized chapters, the temporal story bible, foreshadowing ledger, and comic-drama punch-up diagnostics.
>
> 📖 **Read-Only Online Sample**: [Browse the hosted sample novel](http://111.228.10.230:8080/app/) (`demo` / `demo123456`, read-only). Want to try hosted generation? Join the [QQ group](#community) for an invite code — the desktop app works offline with no login or invite code.
>
> 🛍️ **Author's Shop · AI Memberships & Official-Relay APIs**: [yuehun.aileaderme.top/products](https://yuehun.aileaderme.top/products) — ChatGPT / Claude / Gemini memberships and relay API keys ready to plug straight into Cangshan's Model Settings.

The real bottleneck in AI long-form fiction isn't generating prose — it's keeping a several-hundred-thousand-word story coherent: characters drifting out of voice, foreshadowing dropped, outlines impossible to revise, and prose screaming *"written by AI."*

**Cangshan (`jarvis-write`) is not another chat wrapper.** Text generation is delegated to LLMs; Cangshan builds the **local-first control layer** around them: a temporal story bible for facts, a four-state foreshadowing scheduler, a cascading outline engine, and a quantitative de-AI gate — **the model writes sentences; you keep the craft.**

<p align="center">
  <img src="docs/assets/screenshots/demo-tour.gif" alt="Cangshan live walkthrough: zero-key demo book, story bible, comic-drama punch-up" width="840">
</p>
<p align="center"><i>Live walkthrough: 30 seconds from Zero-Key Demo Book → Prose-as-Interface Workbench → Temporal Story Bible → Comic-Drama Punch-Up Diagnostics (HD MP4 on <a href="https://ynnyh.github.io/jarvis-write/#demo-video">ynnyh.github.io/jarvis-write</a>)</i></p>

<details>
<summary>📸 More Screenshots (Workbench / Understanding Card / Comic-Drama / Story Workshop / Mobile)</summary>

| Prose-as-Interface Workbench | Home · My Novels |
|---|---|
| <img src="docs/assets/screenshots/01-workbench.png" width="420"> | <img src="docs/assets/screenshots/02-home.png" width="420"> |

| Understanding Card (Align Before Writing) | Comic-Drama Workshop (Scene Script & Payoff Map) |
|---|---|
| <img src="docs/assets/screenshots/05-intent-card.png" width="420"> | <img src="docs/assets/screenshots/06-drama-workshop.png" width="420"> |

| Local App Lock | Story Workshop (Vertical Short Films) |
|---|---|
| <img src="docs/assets/screenshots/03-applock.png" width="420"> | <img src="docs/assets/screenshots/04-story-workshop.png" width="420"> |

Responsive mobile UI with zero horizontal overflow:

<p>
  <img src="docs/assets/screenshots/mobile-01.jpg" width="170">
  <img src="docs/assets/screenshots/mobile-02.jpg" width="170">
  <img src="docs/assets/screenshots/mobile-03.jpg" width="170">
  <img src="docs/assets/screenshots/mobile-04.jpg" width="170">
</p>

</details>

---

## 🧭 Start Creating in Three Steps

| 01 · Add One API Key (or Try Demo First) | 02 · One-Line Premise → Read 3 Sample Chapters | 03 · Serialize or Turn Into Comic-Drama |
|---|---|---|
| Works with DeepSeek, Claude, Gemini, and any OpenAI-compatible relay — with automatic **Prompt Caching** cutting input costs by 50%–75%. Or try the built-in zero-key demo book first. | Enter an idea or import an existing TXT/DOCX manuscript. Confirm the editable **Understanding Card** so your genre is never silently altered, then read Chapters 1–3 in minutes before expanding the whole book. | Hybrid retrieval + 3-layer memory + POV anti-spoiler keep 100+ chapters coherent; turn approved chapters into high-hook comic-drama scripts, batch-rendered clips, and **CapCut draft ZIPs**. |

---

## ⚡ Why Cangshan vs. Typical AI Writers

| Dimension | Generic AI Chat / Wrapper | Cangshan (`jarvis-write`) |
|---|---|---|
| **Long-Form Memory** | Context collapses after ~20 chapters; dropped names & broken clues | **Hybrid Retrieval** (FTS5 + 2-char CJK fallback + 1-hop entity graph + foreshadow origin readback) + **3-Layer Adaptive Memory** + **POV Anti-Spoiler Guard** |
| **De-AI Prose** | Full rewrites erase plot details while clichés sneak right back in | **Paragraph-Level Surgical Rewrite (≤30%)** + **Zero-LLM Mechanical Fidelity Guard** (locks names & numbers) + 9 cliché classes + structural fingerprints + **6D Style Distillation** |
| **Outline Revisions** | Changing Chapter 5 forces manual fixes across dozens of chapters | **Cascading Outline Engine**: change grading → downstream impact analysis → selective cascade regeneration + stale-prose flags & version rollback |
| **Token Cost** | Re-sends full worldbuilding every call at full input rate | Automatic stable system-prefix splitting with **Prompt Caching** (Anthropic / OpenAI / DeepSeek) — **50%–75% lower input cost** |
| **Novel → Comic-Drama** | Slow novel pacing, drifting faces across shots, manual subtitling | **Zero-LLM Punch-Up Diagnosis + 1-Click Boost** (dehydration / 3s cold open / cliffhangers) + face-locking anchors + prompt-only or multi-provider in-app rendering + **CapCut Draft ZIP** |
| **Data & Ergonomics** | Vendor lock-in; tiny fixed text boxes clip long prompts | **Local-first SQLite + automatic hot backups**; diff-by-diff review + **global auto-growing textareas** + mobile-ready UI |

---

## ✨ Six Core Engines (`v0.61`–`v0.69`)

### 1. Coherence Past 100+ Chapters: Hybrid Retrieval + 3-Layer Memory + POV Anti-Spoiler
- **Full-Pipeline Hybrid Retrieval**: Both chapter and scene generation modes share FTS5 full-text search, 2-character CJK name/prop fallback, 1-hop character-graph expansion, and original planting-chapter readback for open foreshadowing.
- **3-Layer Adaptive Rolling Memory**: After Chapter 16, automatically shifts to *long-range book overview + detailed 10-chapter sliding trail* instead of lossy 800-char summaries. Every story-bible fact binds to an active chapter range with a visual character timeline.
- **POV Anti-Spoiler Guard**: Separates omniscient/reader knowledge from what the active POV character actually knows, preventing accidental mind-reading.
- **Four-State Foreshadowing & Scene-Level Execution**: Tracks *planted / reinforced / paid off / abandoned* with due alerts; scene cards carry goals, tension tiers, and resource ledgers so only failed scenes get rewritten.

### 2. De-AI Self-Healing Loop: Surgical Rewrites + Mechanical Fidelity + 6D Style Distillation
- **Dual Anchoring**: Positive anchors via preset pastiche references (labeled as style references, never copyrighted excerpts), user-supplied samples, or approved chapters; negative anchors via paired `✗ AI-cliché → ✓ human` counter-examples.
- **Quantitative Gate + Narrative Fingerprints**: Detects 9 cliché families, sentence burstiness, repetitive body-language tics across synonyms, and structural AI fingerprints (preachy endings, template transitions, unintroduced events). Over-threshold drafts auto-heal and revert if not improved.
- **Paragraph-Level De-AI & Zero-LLM Fidelity Guard**: Surgically rewrites only high-AI paragraphs (≤30%) while a deterministic guard verifies zero lost character names or numbers.
- **6D Style Distillation**: Paste any prose sample to distill a reusable 6-dimension style card (POV, syntax, dialogue, imagery, tone, hooks).

### 3. Controlled Book Opening & Cascading Outlines
- **Two-Confirmation Opening Flow**: Choose short story / serial / open-ended serial → write a premise or roll a local zero-cost seed (with optional creative reference breakdown) → **Understanding Card ①** (line-by-line editable, never silently rewritten) → **3-Chapter Sample ②** before running the full pipeline.
- **High-Concept Card & Chapter Orders**: Pre-write battle maps, post-write reconciliation ledgers, lockable chapter outlines (🔒), and stale-payoff alerts.
- **Cascading Outline Updates**: Edit any chapter outline at any time — minor edits short-circuit at zero LLM cost; major changes analyze downstream impact and cascade-regenerate selected chapters with full version rollback.
- **Import, Renovate & Sequels**: Whole-book TXT/DOCX import (GBK-safe), legacy chapter beat backfill & renovation, and one-click sequel creation inheriting recaps and 6D style profiles.

### 4. Live Evolution Memory & Prompt Caching
- **Evolution Memory**: One-click retrospective over approved chapters and your manual edits extracts sourced style/lesson memories — injected both when opening new books and live during ongoing chapter drafting (3-mode autonomy switch, off by default, fully deletable).
- **Universal Prompt Caching**: Splits stable system context from per-chapter directives across Anthropic, OpenAI, and DeepSeek — cutting long-form input costs by 50%–75%.
- **Rate Limits & Auto-Failover**: Role-based model routing (drafting / reviewing / fast tiers), per-channel concurrency & RPM throttling, automatic backup-channel failover with retry ledgers, and live streaming of reasoning tokens.

### 5. Novel-to-Comic-Drama: Punch-Up Dehydration + Multi-Provider Render + CapCut Drafts
- **Punch-Up Diagnosis & 1-Click Boost**: Built-in dehydration rules (strip slow monologue, enforce 3-second cold opens, tighten lines to ≤18 CJK chars). A zero-LLM diagnostic panel scores hook density, narration ratio, average line length, and payoff-map completeness; click **⚡ Boost** to intensify pacing while archiving the prior version.
- **Prompt-Only OR Built-In Rendering**:
  - *Prompt-only*: One-click copy formats tailored for single-box sites (GPT-image / Doubao), dual-box sites (Jimeng / Kling / ComfyUI), and Midjourney (`--ar 9:16 --no`), plus Seedance 2.0 / Wan 2.5 motion dialects and character reference-sheet face-locking.
  - *Built-in rendering*: Pluggable `MediaProvider` registry (Volcengine Jimeng, local ComfyUI, AutoDL ComfyUI, OpenAI media gateways), in-app T2I, **whole-episode batch preflight & one-click queue**, pro FFmpeg synthesis (Ken Burns pan/zoom, `-16 LUFS` loudnorm, BGM vocal ducking, burned-in subtitles), and **CapCut draft ZIP export with bundled real assets**.

### 6. Prose-as-Interface & Frictionless UX (`v0.69`)
- Paragraph-level click-to-edit, margin annotations, streaming AI side-dock, item-by-item diff acceptance, CodeMirror 6 **Free-Write** & **Dual-Track** modes, `Ctrl+K` command palette, `Ctrl+Shift+F` FTS5 full-book search, customizable full-book reader, and read-only public share links.
- **Global Auto-Growing Textareas (`v0.69`)**: All 40+ textareas smoothly expand as you type or paste (with zero clipping), paired with refined spacing, clear card/list borders, and zero-overflow mobile layouts.

---

## 🎬 Eight Built-In Production & Script Studios

Beyond long-form fiction, Cangshan ships 8 specialized workshops sharing the same anchor consistency, three-track prompt, chunking, SRT, and rendering stack:

| Studio | Best For | Highlights |
|---|---|---|
| **🎬 Novel → Comic-Drama** | Adapting approved chapters | Punch-up diagnostics + 1-click boost · ref-sheet face lock · batch render · CapCut asset ZIP |
| **🎞️ Original Drama / Anime Series** | Locked-cast episodic series (≥20s, uncapped) | Lockable cast sheets · chat-before-shoot confirm · one-shot-one-card + last-frame relay |
| **🎭 Script Studio** | Standalone / novel-adapted screenplays | Fountain-style scene blocks · episode outline generator · continuity-aware episode drafting |
| **📣 Promo Studio** | Cities / scenic spots / brand films | Multi-round streaming director chat → lockable creative brief · strict material fact-checking |
| **⚡ Mood & Ad Clips** | 15/30s emotional & book-promo clips | 3 distinct takes per run; novel ad-clips run **quote-grounding checks** against your prose |
| **💡 Inspiration Studio** | 12 stylized viral short formats | Claymation, pixel retro, hand-drawn healing, animal anthropomorphism with strong style anchors |
| **✨ Story Studio** | Turning one spontaneous scene into a short | Faithful adaptation + 2 camera-language variants + character lock cards |
| **🎂 Birthday & 🐈 Series Shorts** | Personalized greetings / 5–15s daily shorts | Memory-grounding verification + 6 kid animation worlds (photo I2V); single-lead daily shorts |

---

## 🧩 Standalone De-AI Skill for Claude Code / Cursor / Codex

Already writing or polishing stories inside an AI coding agent? Grab Cangshan's de-AI methodology standalone with zero dependencies:
- [skills/cangshan-deai/SKILL.md](skills/cangshan-deai/SKILL.md) — includes the 9 cliché categories, structural AI fingerprint checklist, surgical paragraph-level rewrite discipline, and mechanical fidelity guard.

---

## 🚀 Quick Start

### Option 1: Windows Desktop Installer (Easiest · Out of the Box)
Download `jarvis-write_<version>_x64-setup.exe` from [GitHub Releases](https://github.com/ynnyh/jarvis-write/releases/latest) and install. Runs locally with no login (`%APPDATA%\jarvis-write`). Click **"免 Key 看示范书"** on the home screen to explore immediately, or configure an API key under **Settings → Model Settings**.

### Option 2: Docker (Multi-User Self-Hosting · `amd64` / `arm64`)

```bash
docker run -d --name jarvis-write -p 8000:8000 \
  -e APP_MODE=server -e APP_ENV=prod \
  -e INVITE_CODE=your-invite-code -e JWT_SECRET=long-random-secret \
  -e ADMIN_USERNAME=admin -e ADMIN_PASSWORD=strong-password \
  -v jarvis_write_data:/srv/data \
  ghcr.io/ynnyh/jarvis-write:latest
```

Or build from source: `git clone https://github.com/ynnyh/jarvis-write.git && cd jarvis-write && docker compose up --build` → open `http://localhost:8000`.

### Option 3: Android App / PWA
Download `jarvis-write-android-debug.apk` from [Releases](https://github.com/ynnyh/jarvis-write/releases/latest) (Capacitor client connecting to your instance), or open your self-hosted URL in a mobile browser and choose **Add to Home Screen**.

### Option 4: Local Development

```bash
# Backend (first time: create venv, pip install -r requirements.txt, cp .env.example .env)
cd backend && python -m app                 # http://127.0.0.1:8000

# Frontend (separate terminal; /api proxies to 8000)
cd frontend && npm install && npm run dev   # http://localhost:5173
```

Full environment options live in [backend/.env.example](backend/.env.example).

---

## 📚 Tech Stack & Documentation

- **Backend**: Python 3.12 + FastAPI (REST + SSE) + SQLAlchemy 2.x + SQLite (FTS5 trigram) + Pydantic v2; custom multi-provider LLM layer (no LangChain) with native Prompt Caching & failover.
- **Frontend**: React 18 + TypeScript + Vite + CodeMirror 6 + TanStack Query.
- **Packaging**: Tauri 2 + PyInstaller (Windows NSIS), Capacitor (Android), multi-arch Docker.
- **Online Docs** (Chinese): [ynnyh.github.io/jarvis-write](https://ynnyh.github.io/jarvis-write/) — [Overview](docs/00-overview.md) · [Architecture](docs/01-architecture.md) · [Data Model](docs/02-data-model.md) · [Engines](docs/03-engines.md) · [Tag System](docs/04-tag-system.md) · [Roadmap](docs/05-roadmap.md) · [Backend Guide](backend/README.md).

> **Honest Limitations**:
> 1. AI chat and blueprint generation stream live; per-chapter prose drafting runs as an async job with real-time stage progress because it chains de-AI, consistency, and word-count guards.
> 2. Full-book search relies on SQLite FTS5 trigram (`MATCH` / `bm25()` / `json_each`), so SQLite is required today (dropping in Postgres via `DATABASE_URL` is not yet supported).

---

<a id="testing--quality-gates"></a>

## 🧪 Testing & Quality Gates

```bash
# Backend: API + engine + mocked-LLM pipeline tests (isolated temp DB)
cd backend && python -m pytest

# Frontend: 58 test suites (including CSS zero-ghost-token & UI convention gates) + build
cd frontend && npm test -- --run && npm run build

# Deterministic prompt regression gate
cd backend && python -m app.evals run --fixture po_feng_ji --label after
python -m app.evals gate <after.json>
```

---

<a id="community"></a>

## 🫂 Community

Questions, a **hosted trial invite code**, or workflow ideas — join the QQ group:

<p align="center">
  <img src="docs/assets/qq-group-qr.jpg" alt="jarvis-write QQ group 1006352530" width="220">
</p>

<p align="center"><b>QQ Group: 1006352530</b> · Scan to join & get a hosted trial invite code (Windows desktop requires no invite code)</p>

> 🛍️ **Author's Shop**: [yuehun.aileaderme.top/products](https://yuehun.aileaderme.top/products) — ChatGPT / Claude / Gemini memberships and official-relay API keys with instant guest checkout.

## 🙏 Acknowledgments

Grateful to the open-source projects whose ideas inspired parts of this control layer (full comparison in [docs/00-overview.md](docs/00-overview.md)):

- **Snowflake-Method prompt system** ← [AI_NovelGenerator](https://github.com/YILING0013/AI_NovelGenerator)
- **Four-state foreshadowing tracking** ← [NovelClaw](https://github.com/iLearn-Lab/NovelClaw)
- **Temporal truth store (facts bound to chapter ranges)** ← [knowrite](https://github.com/knoai/knowrite)
- **Reader-known vs. character-known separation · reveal scheduling · repeated-phrase detection** ← [KazKozDev/NovelGenerator](https://github.com/KazKozDev/NovelGenerator)
- **Knowledge-graph-style story bible** ← [graphify-novel](https://github.com/Anshler/graphify-novel)
- **End-to-end web engineering & layering** ← [AI-Novel-Writing-Assistant](https://github.com/ExplosiveCoderflome/AI-Novel-Writing-Assistant)

## 📄 License

Open-sourced under the [Apache License 2.0](LICENSE). Copyright 2026 ynnyh.
