"""Offline check of the cleaning + chunking logic (no models, no network)."""
import importlib.util
import re
import sys
import types
from pathlib import Path

# ---- stub the two third-party imports so we can import the module's pure functions ----
core = types.ModuleType("langchain_core")
core_docs = types.ModuleType("langchain_core.documents")


class Document:
    def __init__(self, page_content, metadata=None):
        self.page_content, self.metadata = page_content, metadata or {}


core_docs.Document = Document
core.documents = core_docs

ts = types.ModuleType("langchain_text_splitters")


class RecursiveCharacterTextSplitter:
    def __init__(self, chunk_size=1800, chunk_overlap=200, separators=None, keep_separator=None):
        self.size, self.overlap = chunk_size, chunk_overlap

    def split_text(self, text):
        paras = [p for p in text.split("\n\n") if p.strip()]
        out, cur = [], ""
        for p in paras:
            if len(cur) + len(p) + 2 <= self.size:
                cur = (cur + "\n\n" + p).strip()
            else:
                if cur:
                    out.append(cur)
                while len(p) > self.size:
                    out.append(p[: self.size])
                    p = p[self.size - self.overlap:]
                cur = p
        if cur:
            out.append(cur)
        return out


ts.RecursiveCharacterTextSplitter = RecursiveCharacterTextSplitter

sys.modules.update({"langchain_core": core, "langchain_core.documents": core_docs,
                    "langchain_text_splitters": ts})

src = Path("mkdocs_guide_agent.py").read_text(encoding="utf-8")
# keep only the clean + chunk section
src = src.split("# %% [markdown]\n# ## 2.")[1].split("# %% [markdown]\n# ## 3.")[0]
src = src.split("\n", 1)[1]                      # drop the leftover heading text
src = src.split("# %%", 1)[1]                     # and the markdown block after it
ns = {"__name__": "test", "MKDOCS_DIR": "mkdocs"}
exec(compile(src, "prefix", "exec"), ns)

chunks = ns["build_chunks"]()
print("chunks:", len(chunks))
sizes = sorted(len(c.page_content) for c in chunks)
print("min/median/max chars:", sizes[0], sizes[len(sizes) // 2], sizes[-1])

bad = [c for c in chunks if "<" in c.page_content and ">" in c.page_content]
print("chunks still containing html-ish tags:", len(bad))
print("admonition markers left:", sum(c.page_content.count("!!!") for c in chunks))
print("link urls left:", sum(bool(re.search(r"\]\(http", c.page_content)) for c in chunks))

print("\n-- sample chunk --")
print(chunks[5].metadata)
print(chunks[5].page_content[:400])

print("\n-- navigation chunk hunt --")
hits = [c for c in chunks if "navigation" in c.page_content.lower()][:3]
for c in hits:
    print(c.metadata, "|", c.page_content.splitlines()[0])
