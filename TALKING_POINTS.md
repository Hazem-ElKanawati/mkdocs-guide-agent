# Meeting cheat sheet (read this first)

## 60-second pitch

"I built a LangGraph agent with two tools — a RAG search over the MkDocs user guide and a clock.
The pipeline is load → clean → chunk → embed → store in Chroma → retrieve → generate.
Chunking is heading-based with a breadcrumb, embeddings are `nomic-embed-text-v1.5`,
the vector store is Chroma with **cosine** distance, and retrieval is a *tool*, so the agent decides
when to search. It answers docs questions, knows today's date, and stays silent-tool for greetings.
I also wrote automated checks on the traces: no search for the date question, `get_time` called for
the copyright question."

## The four decisions, and the one-line defence for each

| Decision | What I chose | Why (say this) | Trade-off I accept |
|---|---|---|---|
| Chunking | heading sections + breadcrumb + 1800-char cap, 200 overlap | docs are one-sub-topic-per-heading; a chunk must be readable alone → breadcrumb repeats the heading trail | some `##` sections (e.g. `configuration.md`) are huge and get size-split |
| Cleaning | strip HTML, `!!!` admonitions, image/link URLs, Jinja, macros | those tokens never appear in a user question; they dilute the vector | I keep code and option names verbatim |
| Embeddings | nomic-embed-text-v1.5, 768-d | retrieval-trained, local, 8192-token context, same model the lab uses; needs `search_query:`/`search_document:` prefixes | bigger/better exists (`mxbai-embed-large`, OpenAI 3-small) but not local |
| Vector DB | Chroma, `hnsw:space="cosine"` | cosine is what the model was trained with and ignores vector length, which is meaningless for text; Chroma default is L2, so I set it explicitly | in-memory-ish scale; swap for FAISS/pgvector/Qdrant is one class |
| Agent | LangGraph: `remember → agent ⇄ tools → summarize`, checkpointer | same harness as the lab; retrieval as a tool = agentic RAG, it decides *whether/what* to search | small model sometimes skips the tool → needs evals |

## Numbers to have ready

- 9 pages → **108 chunks** (8 of them from `cli.md`, materialised from the CLI), median 929 chars,
  target ≤1800, observed max 1898 (kept separator)
- 768 dims, cosine, top-k = 4 in the tool
- 2 tools, 4 graph nodes (remember, agent, tools, summarize)
- 6 test questions: 2 docs-only, 1 time-only, 1 both, 1 no-tool, 1 unanswerable
- 5 behavioural assertions, all PASS (one of them demands *both* tools)
- real scores: nav 0.684, deploy 0.807, copyright 0.637, react 0.444 (low = not in docs)

## The story behind question 4 (have this ready)

Across four runs the copyright question produced **four different tool patterns**: 3 searches (right),
then `get_time` only (answered from memory), then `get_time` only even with "you MUST search" in the
prompt, then `get_time` + 5 searches after I added a worked example **and** a strict assertion. Say:
*"my first check only asserted that `get_time` was called, so it passed for a run that never touched
the docs. I made the check require both tools, watched it fail, hardened the prompt, and watched it
pass. That loop — measure, fail, fix — is the point."*

## Likely questions, short answers

**Why not fixed-size chunks?** A 512-token window cuts `site_name:` off its description, and MkDocs
docs are already perfectly segmented by headings — the structure is free metadata.

**Why cosine and not Euclidean?** Both rank the same for the model's normalized vectors, but cosine
is the metric the model was trained on, and vector length for text embeddings is noise.

**Why is retrieval a tool and not an automatic step?** "Hi" or "what's the date" must not pay for a
retrieval, and the agent can rewrite the question into a better query or search twice. Cost, latency
and accuracy.

**What happens if the answer isn't in the docs?** The tool description and the system prompt force
"answer only from the tool output"; the `not_in_docs` trace shows it refusing instead of hallucinating.

**Why a checkpointer and a store?** checkpointer = short-term (per `thread_id`), store = long-term
facts across threads. Different lifetimes, different keys.

**How would you know it works?** Run each question N times and assert tool choice + answer contains
the current year; that's step 1 of an eval harness. Small models are non-deterministic even at
temperature 0.

**What would you change for production?** Real vector DB, a cross-encoder reranker over top-20,
`SqliteSaver` instead of `InMemorySaver`, and an eval set in CI.

## If he asks you to run it live

```bash
ollama serve                                  # terminal 1
pip install -r requirements.txt
python mkdocs_guide_agent.py                  # prints retrieval table, traces, checks
```
Colab: `MK_BACKEND=groq` + `GROQ_API_KEY` secret, run all — same code, no local install.
