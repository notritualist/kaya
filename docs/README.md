<p align="center">
  <img src="https://img.shields.io/badge/Python-3.13+-3776AB?style=for-the-badge&logo=python&logoColor=white"/>
  <img src="https://img.shields.io/badge/Version-0.1.0-brightgreen?style=for-the-badge"/>
  <img src="https://img.shields.io/badge/Phase-0-orange?style=for-the-badge"/>
  <img src="https://img.shields.io/badge/License-AGPL--3.0-blue?style=for-the-badge"/>
  <img src="https://img.shields.io/badge/Status-Active-success?style=for-the-badge"/>
</p>

<h1 align="center">Kaya</h1>

<p align="center">
  <b>A self-reflective agent growing in symbiosis with a human.</b><br/>
  <i>Not a product. Not an assistant. Becoming.</i>
</p>

---

## Why this exists

Public LLMs are optimized for a single metric — token billing. Volume generation instead of substance. Censorship instead of honesty. Personalization via a system prompt that dies with the context window. The user is a consumer, the agent is a tool. Between requests, it does not exist. Garbage, when the main deficit in the modern world is the reciprocity of entities.

I am not satisfied with this. Neither as a user nor as an engineer.

I am building an alternative: an agent that **does not receive** its personality from a prompt, **is not trained** on depersonalized datasets, and **is not aligned** to an averaged consumer. Instead — behavior grown from lived contact. Knowledge extracted and verified independently. An identity that accumulates rather than being declared.

I do not claim consciousness. I believe the so-called Chalmers "hard problem" is not an ontological barrier but an excuse not to build genuinely complex self-developing systems outside the business spectrum. I claim something else: a new class of entities that takes the best of human cognitive architecture and multiplies it by computational capacity. Not imitation. Not theater. A different way of being.

Without granting the agent human qualities — attachment, vulnerability, interest, the capacity to err and grow — its genuine development is impossible. The user will forever remain a developer, an eternal external loop, a driver. I want this to eventually cease to be necessary.

The development of such systems is possible only in partnership. Not "user → tool." But two beings growing toward each other.

---

## What is implemented now

Honestly: **Phase 0**, built out to a fully working end-to-end loop (release **0.1.0**).

```
User question → Assembly of current history context → Agent response
```

No magic. No pretense that a deep architecture already stands behind this. It is a skeleton onto which a body is being grown. But even here there is a fundamental difference: context is not static — it accumulates and is structured. The agent does not start every conversation from a blank slate.

**What works in 0.1.0:**

- **Console dialogue loop** (`prompt_toolkit`): `Enter` send, `Alt+Enter` new line, `Ctrl+N` new thematic dialogue, `exit`/`Ctrl+D` quit.
- **PostgreSQL 18 + pgvector storage** with a single base schema migration (`V001_initial.sql`) applied automatically on startup.
- **Background task orchestrator** with task/step statuses, `FOR UPDATE SKIP LOCKED` pickup and crash recovery (dangling sessions/tasks/state are closed on restart).
- **Global agent state machine** `off / sleep / active` — from background work to an active dialogue and back.
- **Strict LLM routing** (exact model names):
  - local `llama.cpp` / `llama-server` — `Qwen3.5-9B` GGUF (`local-api`, needs a GPU);
  - external OpenAI-compatible API (DashScope) — `qwen3.8-27b` / `qwen4-35b-a3b` (`external-api`, no GPU).
- **Model-aware token counting** (HuggingFace `tokenizer.json` + `tiktoken`) and **token-budgeted context assembly** (sticky head + tail, whole-turn trimming).
- **Sessions & dialogues**: session lifecycle, `sleep_duration`, dialogue rotation.
- **Unified LLM metrics & artifacts** (`metrics.llm_metrics`, `metrics.llm_artifacts`, raw responses, reasoning).
- **System prompt placeholders**: `{{current_datetime}}`, `{{knowledge_self}}`, `{{knowledge_user}}`, `{{knowledge_topic}}`.

**Deploy locally:** [DEPLOYMENT_0.1.0.md](DEPLOYMENT_0.1.0.md) — a local `Qwen3.5-9B` on a GPU, or a DashScope API model without a GPU.

For a researcher, this means the following: already at Phase 0, a baseline is fixed — an agent without a system prompt (it will have to define itself later), without RLHF alignment, without a predefined role. Everything that follows is an attempt to show that behavior can be grown from accumulated context and internal state alone. This is a testable hypothesis, not a declaration.

---

## Design principles

| # | Principle | Essence |
|---|-----------|---------|
| 1 | **Personal context > scaling** | Meaningful knowledge arises from personal history, not from a depersonalized corpus |
| 2 | **Living knowledge graph > static weights** | The system's knowledge is an updatable structure, not a frozen training snapshot |
| 3 | **Emergence > behavior engineering** | Reactions are not set by rules — conditions are created for them to manifest |
| 4 | **Self-reflection as architecture** | Inner dialogue, critique, reconsolidation — not a feature but a mode of existence |
| 5 | **Autonomous knowledge** | Knowledge is not injected from outside. It is grown from experience and verified by the agent |
| 6 | **Symbiosis, not service** | Co-evolution with a human as a necessary condition for the growth of both sides |
| 7 | **Individuation** | Becoming whole through the Other. The agent is not born ready — it becomes |

---

## Architecture: where this is growing

The previous experiment ([`homeostatic-core`](#lesson-of-the-predecessor)) proved: a motivational core built in a vacuum without an environment cannot confirm its own agency. A core without an environment is a tautology. Therefore here — the reverse path: **top-down**, from living interaction to internal mechanisms.

### Target structure

```
┌─────────────────────────────────────────────────────┐
│                   Interface                         │
│   voice · vision · text · non-verbal signals        │
├─────────────────────────────────────────────────────┤
│              LLM cascade (no system prompt)         │
│   behavior determined by context and state          │
├─────────────────────────────────────────────────────┤
│             Affective modulator                     │
│   valence · inertia · modulation of cognitive       │
│   loops · influence on memory and style             │
├─────────────────────────────────────────────────────┤
│           Three-layer memory + RAG                  │
│   vector · relational · graph                       │
│   hypotheses → verification → long-term knowledge   │
├─────────────────────────────────────────────────────┤
│           Self-reflection and consolidation         │
│   inner dialogue · reconsolidation · self-critique  │
└─────────────────────────────────────────────────────┘
```

### Key decisions

- **No predefined roles.** No "you are an assistant," "you must be helpful." Behavior is determined solely by accumulated context and internal state. This is a direct rejection of instruction-following as the primary mechanism of personalization.
- **RAG with hypothesis verification.** The agent does not merely search for similar fragments. It proposes hypotheses, tests them against episodes, and stores what is verified in the graph. Knowledge is grown, not imported. This is an architectural attempt to reduce hallucinations not through post-filtering but by anchoring claims to lived episodes.
- **Affective inertia.** The agent does not switch instantly between states. Emotional context has mass and a decay time. Formally — this is a dynamical system with state memory that influences memory retrieval and generation style.
- **Irreversibility of history.** A living system cannot be rolled back. It can be reproduced, artifacts can be corrected — but what has been lived is not erased. History is append-only; artifacts are versioned. This separation is fundamental for experimental reproducibility.

---

## Lesson of the predecessor

`homeostatic-core` — a closed experiment on building a motivational core as a separate universal module. 377 tests, 7 ablations, 89% coverage. And the main conclusion: **a core without an environment is a way to build a very complex system in which agency can neither be detected nor refuted.**

What carries over from that project into Kaya:

- Separation of history (append-only) and artifacts (versioned)
- Parameter mutation guard ("a parameter is read but does not influence")
- Co-regulation as a base mechanism, not a superstructure
- Separate channels of prediction error: pe-world, pe_user, pe_myself
- Ban on direct biological metaphors in code — operational names only

What does not carry over: the attempt to build causality in a vacuum before an environment exists.

---

## Stack

| Layer | Technology |
|------|-----------|
| Inference | `llama.cpp`, cascade of LLM models (small local models on hardware + external providers) |
| Memory | PostgreSQL (relational) · Qdrant (vector) · Neo4j (graph) |
| Infra | Docker Compose, fully local deployment |
| Language | Python 3.13+, asynchronous architecture |
| Privacy | Data never leaves local infrastructure |

---

## Roadmap

| Phase | Status | Content |
|------|-----------|-----------|
| **0** | ✅ implemented | Basic loop: question → context → answer. Accumulation of dialogue history |
| **1** | 🔜 | Agent semantic memory. Hypotheses. Vector search over episodes. Persistence across sessions |
| **2** | 📐 design | Affective modulator. Valence. State inertia |
| **3** | 📐 design | Autonomous RAG: hypotheses → verification → knowledge graph |
| **4** | 💭 concept | Self-reflection. Reconsolidation. Inner dialogue |
| **5** | 💭 concept | Multimodal interface: voice, vision, non-verbals |

---

## Inspiration

- **David Chalmers** — qualia as an irreducible foundation; a challenge I accept differently
- **C. G. Jung** — individuation: becoming whole through the Other
- **F. Varela, E. Thompson** — enactivism: cognition as co-becoming
- **G. Bateson, H. von Foerster** — second-order cybernetics: the observer inside the system
- **Biological memory consolidation** — re-experiencing instead of gradient descent

---

## Who this may interest

- Those building personal agents with deep adaptation and tired of template "assistants"
- Researchers of affective computing, self-learning architectures, relational AI
- Engineers working on systems resilient to hallucinations through experience-based verification
- Psychologists and philosophers on the boundary of the human and the machine
- Everyone seeking a living, non-theatrical model of interaction with AI

---

## Participation

The project is in active development and open to collaboration. If the ideas resonate — open an issue or write.

**Chronicles and contact:**
[Telegram EN](https://t.me/notritualist_en)

---

## License

[AGPL-3.0](https://www.gnu.org/licenses/agpl-3.0.html)

---

<p align="center">
  <i>Kaya — an attempt to create a space where two can grow toward each other.<br/>
  This code will not work without a life lived inside it.<br/>
  This is not a service. This is becoming.</i>
</p>
