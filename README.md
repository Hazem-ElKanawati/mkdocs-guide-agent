# mkdocs-guide-agent

An agent that answers questions about [MkDocs](https://www.mkdocs.org/) by searching the official
user guide, and tells you the date. Two tools, a LangGraph graph, Chroma under the hood.

```
mkdocs_guide_agent.py      the agent, start to finish
mkdocs_guide_agent.ipynb   same thing as a notebook, already ran
audit.py                   checks the index without calling any model
results/                   traces and the graph picture
```

## Running it

With Ollama, like the lab:

```
ollama serve
ollama pull qwen3:4b-instruct
ollama pull nomic-embed-text
pip install -r requirements.txt
python mkdocs_guide_agent.py
```

Without Ollama, set `MK_BACKEND=groq` and `GROQ_API_KEY` and it uses `gpt-oss-120b` through Groq
instead. That's how I ran it here, because pulling 2.5 GB of models wasn't happening before the
deadline. Same graph, same prompt, same tools, only the model behind the interface changes.

It clones the MkDocs repo on first run, builds the index, asks six questions and prints the traces.
`python audit.py` re-checks the index by itself. `python run_notebook.py` runs the notebook in a
kernel and saves the outputs back into it.

## Chunking

I split each page on its headings, never inside a code block, and put the heading trail at the top of
every chunk:

```
[writing-your-docs.md | Writing your docs > File layout > Configure Pages and Navigation]
```

Sections over 1800 characters get split further with 200 characters of overlap, and anything under
80 characters is dropped because it's a stub like "See also: ...".

The heading split is because the guide is already written that way: one sub-topic per heading. A
fixed-size window cuts `site_name` away from the paragraph explaining it. And the model only ever
sees the chunk, not the page, so the breadcrumb line has to carry the context.

That gives 108 chunks from 9 pages, median 929 characters. (Max is 1898, slightly over the 1800
target because the splitter keeps the separator it cut on. Close enough.)

One page came out empty: `cli.md` is nothing but a `::: mkdocs-click` macro, the real page is built
at render time. I only found it because the audit said "cli.md: 0 chunks" — a whole page silently
unsearchable. Now if that page produces nothing, the loader runs `mkdocs --help` and each subcommand
and indexes the output. Eight chunks, and CLI questions actually work.

## Cleaning

The pages are written for a website, so before embedding I strip what's only there for the browser:
HTML tags and comments, `!!! note` style admonition markers, image and link URLs (the text stays),
`{% raw %}` blocks, `::: mkdocs-click` macros and `{: .class }` attributes, plus stray horizontal
rules and trailing spaces.

I left code blocks, option names and default values alone. That's the text people actually search
for, and lowercasing or stripping punctuation would break exact matches on things like `--strict`.

Measured on the real docs: 31 HTML tags, 3 comments, 4 images, 5 links, 8 jinja blocks and 1 macro
before, zero of each after. `site_name` and `nav:` are still in there.

## Embeddings

`nomic-embed-text-v1.5`, 768 dimensions. It's trained for retrieval rather than chat, it runs on CPU,
and it's the model the lab already pulls — so Ollama locally and fastembed here produce the same
vectors. It expects `search_query:` / `search_document:` prefixes; both runtimes add them for you,
which is easy to get wrong if you swap it out.

## Vector store

Chroma, persisted to `chroma_mkdocs/`, collection created with `hnsw:space = "cosine"`.

Chroma's default is L2, which is the wrong metric for this. Cosine is what the model was trained
with, and the length of a text vector doesn't mean anything. With normalised vectors cosine, dot
product and Euclidean rank the same, so there's no reason not to use the one the model expects.

## Questions and what got retrieved

| Question | Top hit | Score |
|---|---|---|
| How do I add a page to the navigation? | `writing-your-docs.md` → File layout > Configure Pages and Navigation | 0.684 |
| How do I deploy my site to GitHub Pages? | `deploying-your-docs.md` → GitHub Pages | 0.807 |
| Copyright line with the current year | `configuration.md` → Project information > copyright | 0.637 |
| What's today's date? | nothing useful, and it doesn't search — it uses the clock | — |
| Hi, what can you help me with? | nothing, no tool call | — |
| Does MkDocs support React components? | `choosing-your-theme.md`, `customizing-your-theme.md` | 0.44–0.63 |

The last row is what an unanswerable question looks like: the top scores are in the same range as
the noise, and the agent ends up saying it can't find anything in the docs. I tried a score
threshold to make that automatic and gave up — answerable questions score 0.63–0.81 and nonsense
scores 0.44–0.55, so there's no cutoff that separates them cleanly.

## The agent

`results/graph.png`, or the mermaid in the console:

```
START -> remember -> agent -+-> tools -> agent     (loop while there are tool calls)
                            +-> summarize -> END   (thread got long)
                            +-> END
```

`remember` pulls a lasting fact out of the user's message and puts it in a store, `agent` is the
model plus the tool schemas, `tools` is LangGraph's ToolNode, `summarize` compresses old turns. A
checkpointer keeps the conversation per thread. All of that is the harness from section 10 of the
lab; the new part is one tool.

`search_mkdocs_docs` returns the chunk with its source and score, so the model can cite the page and
can tell when the results are junk. `get_time` handles IANA zones and returns a message instead of
crashing if you give it a bad one, so the model can retry with a real zone.

## Traces

In `results/traces.md`, one block per question: tool, arguments, result, answer.

Short version:

- navigation question → one search, answers with a `nav:` snippet and cites the page
- deploy question → one search, `mkdocs gh-deploy`
- date question → `get_time("local")` only
- copyright question → `get_time` plus several searches, because the first one ranked `README.md`
  above the right chunk and it kept rephrasing. The year in the answer came from the tool.
- greeting → no tool at all
- React question → a few searches, then "I couldn't find this in the docs"

## What doesn't work

The copyright question is the one that keeps moving. Across four runs the model searched three
times, then not at all (it wrote the yaml from memory), then not at all again even with "you must
search" in the prompt, then five times after I added a worked example to the prompt. The first
version of my check only asserted that `get_time` was called, so it passed a run that never looked
at the docs. Now it requires both tools and fails if the model skips the search. That's the honest
state of it: the harness is deterministic, the model isn't.

Other things:

- `qwen3:4b-instruct` skips the search more often than `gpt-oss-120b`. Small models just are
  unreliable at this.
- Splitting on headings can separate a table from its caption. A proper markdown parser would fix
  that.
- No reranker. A cross-encoder over the top 20 would help the vague questions, and it would give a
  score worth thresholding on.
- `temperature=0` doesn't mean the same answer twice. I got "I don't know" and "No, but..." for the
  React question on two runs.
- I didn't do the bonus (CLIP over `docs/img`, or a Streamlit app).
