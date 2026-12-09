import nbformat
nb = nbformat.read('mkdocs_guide_agent.ipynb', as_version=4)
code = [c for c in nb.cells if c.cell_type == 'code']
errs = [(i, o['ename']) for i, c in enumerate(nb.cells) for o in c.get('outputs', []) if o.get('output_type') == 'error']
with_out = sum(1 for c in code if c.get('outputs'))
text = '\n'.join(''.join(o.get('text', '')) for c in code for o in c.get('outputs', []) if o.get('output_type') == 'stream')
print(f'code cells: {len(code)}, with outputs: {with_out}, error outputs: {len(errs)}')
print('outputs bytes:', len(text))
for line in text.splitlines():
    if line.startswith(('PASS', 'FAIL', 'chunks', 'vectors', 'llm:', 'backend:', 'executed')) or 'A: ' in line:
        print('  |', line[:150])
