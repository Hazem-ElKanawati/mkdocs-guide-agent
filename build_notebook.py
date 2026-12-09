"""Turn mkdocs_guide_agent.py into a Colab/Jupyter notebook.

    python build_notebook.py        ->  mkdocs_guide_agent.ipynb

The .py is the source of truth; `# %%` starts a cell and `# %% [markdown]` a markdown cell
(each line of a markdown cell is a `# ` comment so the .py stays valid Python).
"""
import json
import re

SRC = "mkdocs_guide_agent.py"
OUT = "mkdocs_guide_agent.ipynb"


def parse(path):
    cells, kind, buf = [], None, []

    def flush():
        if kind is None:
            return
        text = "\n".join(buf).strip("\n")
        if not text.strip():
            return
        if kind == "markdown":
            body = "\n".join(re.sub(r"^# ?", "", l) for l in text.splitlines())
            cells.append({"cell_type": "markdown", "metadata": {}, "id": f"c{len(cells)}",
                          "source": body})
        else:
            cells.append({"cell_type": "code", "metadata": {}, "execution_count": None,
                          "id": f"c{len(cells)}", "outputs": [], "source": text})

    for line in open(path, encoding="utf-8").read().splitlines():
        if line.startswith("# %%"):
            flush()
            kind = "markdown" if "markdown" in line else "code"
            buf = []
        else:
            buf.append(line)
    flush()
    return cells


cells = parse(SRC)
for c in cells:
    c["source"] = c["source"].splitlines(keepends=True)

nb = {"cells": cells,
      "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python",
                                  "name": "python3"},
                   "language_info": {"name": "python"},
                   "colab": {"provenance": []}},
      "nbformat": 4, "nbformat_minor": 5}

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(nb, f, indent=1, ensure_ascii=False)
print(f"{len(cells)} cells -> {OUT}")
