"""Execute mkdocs_guide_agent.ipynb in a real Jupyter kernel and save the outputs in place.

    set MK_BACKEND=groq & set GROQ_API_KEY=...  (PowerShell: $env:MK_BACKEND="groq")
    python run_notebook.py

This is what proves the notebook itself runs — a script run cannot catch a stale .ipynb,
cell-order mistakes, or IPython-specific behaviour.
"""
import sys

import nbformat
from nbclient import NotebookClient

NB = "mkdocs_guide_agent.ipynb"

nb = nbformat.read(NB, as_version=4)
client = NotebookClient(nb, timeout=600, kernel_name="python3",
                        resources={"metadata": {"path": "."}},
                        allow_errors=True)          # we inspect errors instead of aborting
client.execute()

errors = 0
for i, cell in enumerate(nb.cells):
    for out in cell.get("outputs", []):
        if out.get("output_type") == "error":
            errors += 1
            print(f"ERROR in cell {i}: {out['ename']}: {out['evalue']}")

nbformat.write(nb, NB)
print(f"executed {len(nb.cells)} cells, {errors} errors ->", NB)

# Exit explicitly: jupyter_client's cleanup during interpreter shutdown can turn a clean run into
# exit code 1, which would make a CI check report a failure for a notebook that ran fine.
import os
sys.stdout.flush()
os._exit(1 if errors else 0)
