"""Requirement-by-requirement audit. No LLM calls: replays load -> clean -> chunk -> embed -> store
and inspects the real objects. Prints numbers, not opinions."""
import importlib.util
import json
import re
import statistics
import subprocess
import sys
from pathlib import Path

src = Path("mkdocs_guide_agent.py").read_text(encoding="utf-8")
part = src.split("# %% [markdown]\n# ## 2.")[1].split("# %% [markdown]\n# ## 6.")[0]
part = part.split("\n", 1)[1]          # drop heading line
part = part.split("# %%", 1)[1]        # drop first markdown block
ns = {"__name__": "audit", "MKDOCS_DIR": "mkdocs", "subprocess": subprocess, "sys": sys}
# the embedding class lives in section 1; run just that class so the audit uses the real one
cls = "class FastEmbedEmbeddings" + src.split("class FastEmbedEmbeddings")[1].split("def make_embeddings")[0]
exec(compile(cls, "embedding-class", "exec"), ns)
ns["embeddings"] = ns["FastEmbedEmbeddings"]()
exec(compile(part, "audit-slice", "exec"), ns)

DOCS, clean_md, split_sections = ns["DOCS"], ns["clean_md"], ns["split_sections"]
chunks, vectorstore, retrieve = ns["build_chunks"](), ns["vectorstore"], ns["retrieve"]
TOOLS = ns["TOOLS"]
ok = lambda c: "PASS" if c else "**FAIL**"
problems = []

print("=" * 70)
print("DELIVERABLE 1 - chunking")
files = sorted(p.name for p in DOCS.glob("*.md"))
per_page = {}
for c in chunks:
    per_page[c.metadata["source"]] = per_page.get(c.metadata["source"], 0) + 1
print(f"  source pages: {len(files)} -> {files}")
print(f"  chunks: {len(chunks)}; per page: {per_page}")
missing = [f for f in files if f not in per_page]
print(f"  pages with zero chunks: {missing or 'none'} {ok(not missing)}")
sizes = sorted(len(c.page_content) for c in chunks)
print(f"  min/median/max chars: {sizes[0]}/{statistics.median(sizes)}/{sizes[-1]}")
# chunk cap is a target: keep_separator="end" can carry one extra separator past MAX_CHARS
over = [c for c in chunks if len(c.page_content) > ns["MAX_CHARS"] + 200]
print(f"  materially over cap (>{ns['MAX_CHARS']}+200): {len(over)} {ok(not over)}")
slightly = [c for c in chunks if ns["MAX_CHARS"] < len(c.page_content) <= ns["MAX_CHARS"] + 200]
print(f"  up to +200 over target (separator kept): {len(slightly)}")
no_bread = [c for c in chunks if not re.match(r"^\[[^|\]]+\| [^\]]+\]", c.page_content)]
print(f"  chunks missing breadcrumb: {len(no_bread)} {ok(not no_bread)}")
tiny = [c for c in chunks if len(c.page_content.strip()) < 80]
print(f"  chunks under 80 chars: {len(tiny)} {ok(not tiny)}")
# a chunk split inside a code block has an odd number of fences
odd = [c for c in chunks if c.page_content.count("```") % 2]
print(f"  chunks cut inside a code fence: {len(odd)} (known limitation if > 0)")
if odd:
    print(f"    e.g. {odd[0].metadata['source']} :: {odd[0].metadata['section'][:60]}")

print("=" * 70)
print("DELIVERABLE 2 - cleaning")
raw = "\n".join(p.read_text(encoding="utf-8") for p in DOCS.glob("*.md"))
cleaned = clean_md(raw)
for label, pattern in [("html tags", r"</?[a-zA-Z][^>]*>"),
                       ("html comments", r"<!--"),
                       ("admonition markers", r"^!!!|\n!!!"),
                       ("image urls", r"!\[[^\]]*\]\("),
                       ("link urls", r"\]\(https?://"),
                       ("jinja", r"\{%|\{\{"),
                       ("::: macros", r"^:::")]:
    before = len(re.findall(pattern, raw, flags=re.M | re.S))
    after = len(re.findall(pattern, cleaned, flags=re.M | re.S))
    print(f"  {label:<20} before {before:>5}  after {after:>3} {ok(after == 0)}")
for keep in ["site_name", "mkdocs.yml", "theme", "nav:"]:
    print(f"  kept {keep!r}: {'yes' if keep in cleaned else 'NO'}")

print("=" * 70)
print("DELIVERABLE 3 - embeddings")
emb = ns["embeddings"]
v = emb.embed_query("How do I add a page to the navigation?")
print(f"  class {type(emb).__name__}; dims {len(v)} {ok(len(v) == 768)}")
print(f"  two identical texts are identical vectors: "
      f"{ok(emb.embed_query('nav') == emb.embed_query('nav'))}")

print("=" * 70)
print("DELIVERABLE 4 - vector DB")
col = vectorstore._collection
print(f"  backend: Chroma, collection {col.name!r}, count {col.count()} {ok(col.count() == len(chunks))}")
print(f"  collection metadata / distance: {col.metadata} {ok((col.metadata or {}).get('hnsw:space') == 'cosine')}")
print(f"  persisted at: {ns['VSTORE_DIR']} (exists: {Path(ns['VSTORE_DIR']).exists()})")

print("=" * 70)
print("DELIVERABLE 5 - retrieval per sample question")
exec(compile("SAMPLE_QUESTIONS = {" + src.split("SAMPLE_QUESTIONS = {")[1].split("\n}")[0] + "\n}",
             "questions", "exec"), ns)          # the script's own dict, not a copy
QUESTIONS = ns["SAMPLE_QUESTIONS"]
for name, q in QUESTIONS.items():
    hits = retrieve(q, 3)
    print(f"  [{name}] {q}")
    for d, s in hits:
        print(f"      {s:.3f}  {d.metadata['source']:<26} {d.metadata['section'][:44]}")
    if hits and hits[0][1] < 0.40 and name != "not_in_docs":
        problems.append(f"low top-1 for {name}: {hits[0][1]:.3f}")

print("=" * 70)
print("TOOLS - exact names, args, docstrings")
for t in TOOLS:
    print(f"  {t.name}({', '.join(t.args)})  desc {len(t.description)} chars, "
          f"first line: {t.description.splitlines()[0][:70]!r}")
print(f"  tools are callable: {ok(all(hasattr(t, 'invoke') for t in TOOLS))}")

print("=" * 70)
print("TIME TOOL sanity")
gt = [t for t in TOOLS if t.name == "get_time"][0]
for tz in ["local", "Asia/Tokyo", "Europe/Lisbon", "Nowhere/Bad"]:
    print(f"  get_time({tz!r}) -> {gt.invoke({'timezone': tz})[:70]}")

print("=" * 70)
print("SEARCH TOOL sanity (empty result + relevance)")
st = [t for t in TOOLS if t.name == "search_mkdocs_docs"][0]
out = st.invoke({"query": "quantum chromodynamics lattice gauge"})
print(f"  irrelevant query -> {out[:90]!r}")
print(f"  includes score+source header: {ok('score:' in out and 'Source:' in out)}")
out2 = st.invoke({"query": "mkdocs gh-deploy branch"})
print(f"  relevant query top source: {out2.splitlines()[0][:100]}")
print(f"  returns k=4 chunks: {ok(out2.count('Source:') == 4)}")

print("=" * 70)
print("SUBMISSION - repo hygiene")
tracked = Path(".git").exists()
print(f"  git repo: {tracked}")
need = ["README.md", "mkdocs_guide_agent.py", "mkdocs_guide_agent.ipynb",
        "results/traces.md", "results/traces.json", "results/graph.png", "requirements.txt"]
for f in need:
    print(f"  {f:<34} {'present' if Path(f).exists() else '**MISSING**'}")

print("=" * 70)
print("PROBLEMS:", problems or "none")
