# %% [markdown]
# # Practice: an MkDocs guide agent
#
# A LangGraph agent that helps people use **MkDocs**. Two tools:
#
# * `search_mkdocs_docs(query)` — RAG over `docs/user-guide/*.md` of the MkDocs repo
# * `get_time(timezone)` — the current date and time
#
# Backends: **Ollama** (local, what the lab uses) or **Groq** (hosted, for Colab).
# Embeddings: `nomic-embed-text-v1.5` either way (Ollama or ONNX via fastembed).

# %% [markdown]
# ## 0. Setup

# %%
import os
import sys
import subprocess

# Windows consoles default to cp1252 and crash on characters like ' ' (U+202F) that the
# model happily emits. Force UTF-8 so printing an answer can never kill a run.
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

IN_COLAB = "google.colab" in sys.modules
BACKEND = os.getenv("MK_BACKEND", "groq" if IN_COLAB else "ollama")

if IN_COLAB:
    # API keys live in Colab's Secrets panel (key icon in the left sidebar), never in the notebook.
    try:
        from google.colab import userdata
        os.environ.setdefault("GROQ_API_KEY", userdata.get("GROQ_API_KEY"))
    except Exception as e:
        print("no Colab secret 'GROQ_API_KEY':", e)

PACKAGES = [
    "langgraph", "langchain-core", "langchain-text-splitters",
    "langchain-chroma", "chromadb", "fastembed",
    "langchain-groq", "langchain-ollama",
]
if IN_COLAB and not os.getenv("MK_SKIP_INSTALL"):
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", *PACKAGES], check=True)

print("backend:", BACKEND)

# %%
# The MkDocs repository (docs/user-guide/*.md). Cloned once, ~30 MB.
MKDOCS_DIR = "mkdocs"          # folder containing mkdocs.yml and docs/
if not os.path.isdir(os.path.join(MKDOCS_DIR, "docs", "user-guide")):
    subprocess.run(["git", "clone", "--depth", "1",
                    "https://github.com/mkdocs/mkdocs.git", MKDOCS_DIR], check=True)
print("user-guide pages:", len(os.listdir(os.path.join(MKDOCS_DIR, "docs", "user-guide"))))

# %% [markdown]
# ## 1. The models
#
# `ChatOllama` locally / `ChatGroq` on Colab. Same prompts, same tools: only the model behind the
# interface changes. `temperature=0` because an agent should be boring and repeatable.

# %%
def make_llm():
    if BACKEND == "ollama":
        from langchain_ollama import ChatOllama
        try:                              # `reasoning` only exists on newer langchain-ollama
            return ChatOllama(model=os.getenv("MK_MODEL", "qwen3:4b-instruct"),
                              temperature=0, reasoning=False, num_ctx=8192)
        except TypeError:
            return ChatOllama(model=os.getenv("MK_MODEL", "qwen3:4b-instruct"),
                              temperature=0, num_ctx=8192)
    from langchain_groq import ChatGroq
    return ChatGroq(model=os.getenv("MK_MODEL", "openai/gpt-oss-120b"),
                    temperature=0, max_retries=6, request_timeout=90)


class FastEmbedEmbeddings:
    """Minimal LangChain Embeddings wrapper around fastembed (ONNX, CPU, no torch).

    Same weights as Ollama's `nomic-embed-text`, just exported to ONNX.
    fastembed applies the `search_document:` / `search_query:` prefixes itself.
    """

    def __init__(self, model_name="nomic-ai/nomic-embed-text-v1.5"):
        from fastembed import TextEmbedding
        self.model = TextEmbedding(model_name=model_name)

    def embed_documents(self, texts):
        return [[float(x) for x in v] for v in self.model.embed(list(texts))]

    def embed_query(self, text):
        return [float(x) for x in next(iter(self.model.query_embed(text)))]


def make_embeddings():
    if BACKEND == "ollama":
        from langchain_ollama import OllamaEmbeddings
        return OllamaEmbeddings(model="nomic-embed-text")
    try:
        return FastEmbedEmbeddings()
    except Exception as e:                       # model name retired -> safe fallback
        print("fastembed fallback:", e)
        return FastEmbedEmbeddings("BAAI/bge-small-en-v1.5")


llm = make_llm()
embeddings = make_embeddings()
print("llm:", llm.model, "| embeddings:", type(embeddings).__name__)

# %% [markdown]
# ## 2. Load + clean + chunk
#
# MkDocs user guides are Markdown written for a **website**: HTML wrappers, `!!! note` admonitions,
# images, link URLs, Jinja `{% ... %}` blocks. None of that is language a user would type into a
# search box, so it only dilutes the embedding. We clean first, then chunk on headings.
#
# Chunking is **structure-aware**:
# 1. split on `#`/`##`/`###` headings, but never inside a fenced code block,
# 2. keep the heading trail as a breadcrumb (`[Writing your docs > Adding pages]`),
# 3. split any section still bigger than ~450 tokens with a recursive splitter (15% overlap).
#
# Why: a MkDocs page is one topic with sub-topics. Heading = smallest unit that is still coherent,
# the breadcrumb makes each chunk readable on its own, and the size cap keeps retrieval precise.

# %%
import re
from pathlib import Path

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

DOCS = Path(MKDOCS_DIR) / "docs" / "user-guide"
MAX_CHARS = 1800        # ~450 tokens (rule of thumb: 4 chars ≈ 1 token)
CHUNK_OVERLAP = 200     # ~50 tokens


def clean_md(md: str) -> str:
    """Strip website scaffolding, keep the prose."""
    md = re.sub(r"<!--.*?-->", "", md, flags=re.S)                    # HTML comments
    md = re.sub(r"<[^>]+>", "", md)                                   # HTML tags/wrappers
    md = re.sub(r"^\s*!{3}\s*\w*(\s+\"[^\"]*\")?\s*$", "", md, flags=re.M)   # !!! note
    md = re.sub(r"^\s*\?{3}\+?\s*\w*(\s+\"[^\"]*\")?\s*$", "", md, flags=re.M)  # ??? tip
    md = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", md)                 # img -> alt text
    md = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", md)                  # [text](url) -> text
    md = re.sub(r"\[([^\]]+)\]\[[^\]]*\]", r"\1", md)                 # ref links
    md = re.sub(r"\{[%{].*?[%}]\}", "", md, flags=re.S)               # jinja {% raw %}...
    md = re.sub(r"^\s*\{:[^}]*\}\s*$", "", md, flags=re.M)            # attr lists {: .cls }
    md = re.sub(r"^\s*:::.*(?:\n[ \t]+\S.*)*", "", md, flags=re.M)    # ::: mkdocs-click macros
    md = re.sub(r"^\s*(-{3,}|\*{3,})\s*$", "", md, flags=re.M)        # horizontal rules
    md = re.sub(r"[ \t]+$", "", md, flags=re.M)                       # trailing spaces
    md = re.sub(r"\n{3,}", "\n\n", md)                                # blank-line floods
    return md.strip()


HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")
FENCE = ("```", "~~~")


def split_sections(md: str):
    """Yield (breadcrumb list, body) per heading section, ignoring headings inside code fences."""
    trail, body, in_fence, out = {}, [], False, []
    for line in md.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(FENCE):
            in_fence = not in_fence
        m = HEADING.match(line)
        if m and not in_fence:
            if any(l.strip() for l in body):
                out.append((list(trail.values()), "\n".join(body).strip()))
            level, title = len(m.group(1)), m.group(2).strip()
            for lvl in [k for k in trail if k >= level]:      # close deeper sections
                del trail[lvl]
            trail[level] = title
            body = []
        else:
            body.append(line)
    if any(l.strip() for l in body):
        out.append((list(trail.values()), "\n".join(body).strip()))
    return out


def _cli_help_text() -> str:
    """cli.md is generated by mkdocs-click at build time: the .md file only holds a `::: mkdocs-click`
    macro, so after cleaning it is empty and the whole page would be missing from the index.
    Materialise the same content from the CLI itself (mkdocs must be installed)."""
    out = []
    for args in ([], ["build"], ["serve"], ["gh-deploy"], ["get-deps"], ["new"]):
        try:
            r = subprocess.run([sys.executable, "-m", "mkdocs", *args, "--help"],
                               capture_output=True, text=True, timeout=30)
            if r.returncode == 0 and r.stdout.strip():
                out.append(f"mkdocs {' '.join(args)} --help\n{r.stdout.strip()}")
        except Exception:
            pass
    return "\n\n".join(out)[:8000]


def build_chunks():
    docs, splitter = [], RecursiveCharacterTextSplitter(
        chunk_size=MAX_CHARS, chunk_overlap=CHUNK_OVERLAP,
        separators=["\n\n", "\n", ". ", " "], keep_separator="end")
    for path in sorted(DOCS.glob("*.md")):
        page = path.name
        for trail, body in split_sections(clean_md(path.read_text(encoding="utf-8"))):
            breadcrumb = " > ".join(trail) or page
            header = f"[{page} | {breadcrumb}]\n"
            for piece in splitter.split_text(body):
                if len(piece.strip()) < 80:          # stubs ("See also: ...") are pure noise
                    continue
                docs.append(Document(page_content=header + piece,
                                     metadata={"source": page, "section": breadcrumb}))
    if "cli.md" not in {d.metadata["source"] for d in docs}:
        help_text = _cli_help_text()
        if help_text:
            for piece in splitter.split_text(help_text):
                docs.append(Document(page_content=f"[cli.md | Command Line Interface]\n{piece}",
                                     metadata={"source": "cli.md",
                                               "section": "Command Line Interface"}))
    return docs


chunks = build_chunks()
print(f"{len(chunks)} chunks from {len(list(DOCS.glob('*.md')))} pages")
print("-" * 70)
print(chunks[7].metadata)
print(chunks[7].page_content[:600])

# %% [markdown]
# ## 3. Embed + store (Chroma, cosine)
#
# `nomic-embed-text-v1.5` is trained for retrieval with **cosine** similarity, so the collection is
# created with `hnsw:space = "cosine"`. Chroma persists to disk, so re-runs don't re-embed.

# %%
from langchain_chroma import Chroma

VSTORE_DIR = "chroma_mkdocs"

def get_vectorstore():
    vs = Chroma(collection_name="mkdocs_user_guide",
                embedding_function=embeddings,
                persist_directory=VSTORE_DIR,
                collection_metadata={"hnsw:space": "cosine"})
    if not vs.get(limit=1)["ids"]:
        vs.add_documents(chunks)
    return vs


vectorstore = get_vectorstore()
print("vectors in store:", len(vectorstore.get(limit=10_000)["ids"]))

# %% [markdown]
# ## 4. Retrieve
#
# `similarity_search_with_relevance_scores` returns `1 - cosine_distance`, so higher = closer.
# Used both as a plain RAG function (deliverable 5) and inside the agent tool.

# %%
def retrieve(query: str, k: int = 4):
    return vectorstore.similarity_search_with_relevance_scores(query, k=k)


def format_context(hits) -> str:
    return "\n\n---\n\n".join(
        f"Source: docs/user-guide/{d.metadata['source']} | section: {d.metadata['section']} "
        f"| score: {s:.3f}\n{d.page_content}"
        for d, s in hits)


def show_retrieval(question: str, k: int = 4) -> None:
    print("=" * 78)
    print("Q:", question)
    for d, s in retrieve(question, k):
        print(f"  {s:.3f}  {d.metadata['source']}  ({d.metadata['section']})")
        print("        " + " ".join(d.page_content.split())[:170] + " ...")

# %% [markdown]
# ## 5. The two tools
#
# A tool is a Python function plus a **docstring the model reads**. The model never executes it —
# it emits a tool call, and LangGraph's `ToolNode` runs it.

# %%
from datetime import datetime
from zoneinfo import ZoneInfo

from langchain_core.tools import tool


@tool
def search_mkdocs_docs(query: str) -> str:
    """Search the official MkDocs user guide (version 1.x documentation).

    Use this for ANY question about installing, configuring or using MkDocs: mkdocs.yml,
    navigation, themes, markdown extensions, plugins, deploying, the `mkdocs` CLI, etc.
    Not for questions about the user's own machine, the date, or general chit-chat.

    Args:
        query: what to look for, in natural language or MkDocs keywords.
    """
    hits = retrieve(query, k=4)
    if not hits:
        return "No matching documentation found."
    return format_context(hits)


@tool
def get_time(timezone: str = "local") -> str:
    """Get the current date and time.

    Use this whenever the answer depends on today's date, the day of the week or the current
    hour (e.g. a copyright year, a release date, "what time is it").

    Args:
        timezone: IANA time zone name such as "Europe/Lisbon", "America/New_York",
                  or "local" for the machine's own time zone.
    """
    try:
        now = datetime.now().astimezone() if timezone.lower() in ("local", "", "none") \
            else datetime.now(ZoneInfo(timezone))
    except Exception:
        return (f"Unknown time zone {timezone!r}. Use an IANA name like "
                f"'Europe/Lisbon'. Do not guess the time.")
    return now.strftime("%A %d %B %Y, %H:%M:%S (%Z)")


TOOLS = [search_mkdocs_docs, get_time]

# %% [markdown]
# ## 6. The agent (LangGraph)
#
# The harness from section 10 of the lab, unchanged:
#
# ```
# START -> remember -> agent -+-> tools -> agent        (loop while there are tool calls)
#                             +-> summarize -> END      (history too long)
#                             +-> END
# ```
#
# * **agent** = LLM + system prompt + tool schemas
# * **tools** = `ToolNode`, runs whatever the model asked for and appends `ToolMessage`s
# * **remember** = long-term memory (facts in a Store, keyed by user)
# * **summarize** = context management, compresses old turns once the thread gets long
# * **checkpointer** = short-term memory per `thread_id`

# %%
import uuid

from langchain_core.messages import (
    AIMessage, HumanMessage, RemoveMessage, SystemMessage)
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore

SYSTEM = (
    "You are the MkDocs Guide, a documentation assistant. You are precise, brief (1-3 sentences "
    "unless code is needed) and you never invent facts.\n"
    "Rules:\n"
    "- Before answering ANY question about MkDocs configuration or behaviour you MUST call "
    "search_mkdocs_docs and cite the source. Never answer such a question from memory, even if you "
    "are confident: the user's MkDocs version may differ.\n"
    "- Example: for 'give me the copyright line for my mkdocs.yml with the current year' you must "
    "call search_mkdocs_docs('copyright') AND get_time, then answer with the yaml snippet. Knowing "
    "the answer is not a reason to skip the search.\n"
    "- If the tool returns nothing useful, say you don't know; do not fall back on memory.\n"
    "- For anything about today's date or the time, call get_time.\n"
    "- Only skip the tools for greetings and meta questions ('what can you do?').\n"
    "- When you give YAML, show it in a fenced code block."
)

store = InMemoryStore()


class State(MessagesState):
    summary: str


def remember(state: State, config: RunnableConfig, *, store: BaseStore):
    """Long-term memory: extract a lasting fact about the user, if there is one."""
    namespace = ("memories", config["configurable"].get("user_id", "anon"))
    fact = llm.invoke(
        "Does this message state a lasting fact about the user or their project "
        "(e.g. 'sites use the Material theme', 'deploys to GitHub Pages')? "
        "Questions and requests are not facts. Reply with the fact only, or NONE.\n\n"
        f"Message: {state['messages'][-1].content}"
    ).content.strip()
    if "NONE" not in fact.upper()[:20] and fact:
        store.put(namespace, str(uuid.uuid4()), {"fact": fact})
    return {}


def agent(state: State, config: RunnableConfig, *, store: BaseStore):
    facts = "\n".join(
        f"- {i.value['fact']}"
        for i in store.search(("memories", config["configurable"].get("user_id", "anon"))))
    system = SystemMessage(
        f"{SYSTEM}\n\nWhat you know about the user:\n{facts or '- nothing yet'}\n"
        f"Summary of earlier conversation: {state.get('summary') or 'none'}")
    return {"messages": [llm_with_tools.invoke([system] + state["messages"])]}


def summarize(state: State):
    messages = state["messages"]
    last_turn = max(i for i, m in enumerate(messages) if m.type == "human")
    old = messages[:last_turn]
    instruction = ("Summarize the conversation above in a few sentences. Keep names and the "
                   "concrete configuration details the user mentioned."
                   + (f" Merge it with this earlier summary: {state['summary']}"
                      if state.get("summary") else ""))
    summary = llm.invoke(old + [HumanMessage(instruction)]).content
    return {"summary": summary, "messages": [RemoveMessage(id=m.id) for m in old]}


def route(state: State):
    if getattr(state["messages"][-1], "tool_calls", None):
        return "tools"
    return "summarize" if len(state["messages"]) > 12 else END


def build_agent(tools):
    global llm_with_tools
    llm_with_tools = llm.bind_tools(tools)

    builder = StateGraph(State)
    builder.add_node("remember", remember)
    builder.add_node("agent", agent)
    builder.add_node("tools", ToolNode(tools, handle_tool_errors=True))
    builder.add_node("summarize", summarize)
    builder.add_edge(START, "remember")
    builder.add_edge("remember", "agent")
    builder.add_conditional_edges("agent", route, ["tools", "summarize", END])
    builder.add_edge("tools", "agent")
    builder.add_edge("summarize", END)
    return builder.compile(checkpointer=InMemorySaver(), store=store)


graph = build_agent(TOOLS)
print(graph.get_graph().draw_mermaid())

# %% [markdown]
# ## 7. Ask, with a trace
#
# Every node update is captured with `stream(stream_mode="updates")`, so we can show exactly which
# tool was called, with which arguments, and what it returned — deliverable 7.

# %%
import json


def ask(question: str, thread: str = "q", user: str = "demo", verbose: bool = True) -> dict:
    config = {"configurable": {"thread_id": thread, "user_id": user}}
    trace = {"question": question, "thread": thread, "user": user,
             "tool_calls": [], "answer": None}

    for update in graph.stream({"messages": [HumanMessage(question)]},
                               config, stream_mode="updates"):
        for node, data in update.items():
            if node == "tools":
                for m in data.get("messages", []):
                    if m.type == "tool":
                        trace["tool_calls"][-1]["result"] = \
                            " ".join(str(m.content).split())[:400] + " ..."
            for m in data.get("messages", []) if isinstance(data, dict) else []:
                if isinstance(m, AIMessage):
                    for call in (m.tool_calls or []):
                        trace["tool_calls"].append(
                            {"tool": call["name"], "args": call["args"]})
                    if m.content:
                        trace["answer"] = m.content
                elif m.type == "human":
                    trace["answer"] = m.content

    if verbose:
        try:
            print("=" * 78)
            print("Q:", question)
            for c in trace["tool_calls"]:
                print(f"  -> {c['tool']}({json.dumps(c['args'], ensure_ascii=False)})")
                print(f"     <- {c.get('result', '(no result)')[:300]}")
            if not trace["tool_calls"]:
                print("  -> (no tool call)")
            print("A:", trace["answer"])
        except Exception as e:               # printing must never lose the trace
            print("(could not print trace:", e, ")")
    return trace

# %% [markdown]
# ## 8. Deliverable 5: sample questions + what the vector DB returned

# %%
SAMPLE_QUESTIONS = {
    "docs_only":    "How do I add a page to the navigation?",
    "docs_only_2":  "How do I deploy my site to GitHub Pages?",
    "time_only":    "What's today's date?",
    "both_tools":   "Give me the copyright line for my mkdocs.yml with the current year.",
    "no_tool":      "Hi, what can you help me with?",
    "not_in_docs":  "Does MkDocs support React components out of the box?",
}

for q in ["How do I add a page to the navigation?",
          "How do I deploy my site to GitHub Pages?",
          "Give me the copyright line for my mkdocs.yml with the current year."]:
    show_retrieval(q)

# %% [markdown]
# ## 9. Deliverable 6 + 7: run the agent, save the traces

# %%
traces = {}
for name, q in SAMPLE_QUESTIONS.items():
    try:
        traces[name] = ask(q, thread=name)
    except Exception as e:                    # one bad question must not kill the run
        print(f"FAILED {name}: {e}")
        traces[name] = {"question": q, "tool_calls": [], "answer": f"ERROR: {e}"}

# %%
os.makedirs("results", exist_ok=True)
with open("results/traces.json", "w", encoding="utf-8") as f:
    json.dump(traces, f, indent=2, ensure_ascii=False)

lines = ["# Agent traces\n"]
for name, t in traces.items():
    lines.append(f"## {name}: {t['question']}\n")
    if t["tool_calls"]:
        for c in t["tool_calls"]:
            lines.append(f"- **tool**: `{c['tool']}`  \n  **args**: `{json.dumps(c['args'])}`  \n"
                         f"  **result**: {c.get('result', '')}\n")
    else:
        lines.append("- *(no tool call)*\n")
    lines.append(f"**answer**: {t['answer']}\n")
open("results/traces.md", "w", encoding="utf-8").write("\n".join(lines))

print("\n".join(lines))

# %% [markdown]
# ## 10. Deliverable 6: the graph picture

# %%
try:
    png = graph.get_graph().draw_mermaid_png()
    open("results/graph.png", "wb").write(png)
    print("saved results/graph.png")
except Exception as e:                     # offline: keep the mermaid source
    print("png unavailable:", e)
    open("results/graph.mmd", "w", encoding="utf-8").write(graph.get_graph().draw_mermaid())

# %% [markdown]
# ## 11. Sanity checks
#
# * the agent must **not** call `search_mkdocs_docs` for "what's today's date";
# * it **must** call `get_time` for the copyright line, and the year must match;
# * it must say "I don't know" for something absent from the docs.

# %%
checks = {}
checks["time_only_no_search"] = not any(
    c["tool"] == "search_mkdocs_docs" for c in traces["time_only"]["tool_calls"])
# strict: the "both tools" question must actually use BOTH tools, not just the clock
checks["both_tools_calls_both"] = {c["tool"] for c in traces["both_tools"]["tool_calls"]} == \
    {"get_time", "search_mkdocs_docs"}
checks["docs_only_used_search"] = any(
    c["tool"] == "search_mkdocs_docs" for c in traces["docs_only"]["tool_calls"])
year = str(datetime.now().year)
checks["both_tools_has_current_year"] = year in (traces["both_tools"]["answer"] or "")
checks["no_tool_no_calls"] = not traces["no_tool"]["tool_calls"]
for k, v in checks.items():
    print(("PASS " if v else "FAIL ") + k)
