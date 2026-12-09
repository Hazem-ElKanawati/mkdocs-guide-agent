import statistics
src = open('mkdocs_guide_agent.py', encoding='utf-8').read()
src = src.split('# %% [markdown]' + chr(10) + '# ## 2.')[1].split('# %% [markdown]' + chr(10) + '# ## 3.')[0]
src = src.split(chr(10), 1)[1].split('# %%', 1)[1]
ns = {'MKDOCS_DIR': 'mkdocs'}
exec(compile(src, 's', 'exec'), ns)
ch = ns['build_chunks']()
s = sorted(len(c.page_content) for c in ch)
print('chunks', len(ch), 'min', s[0], 'median', statistics.median(s), 'max', s[-1])
print('pages', len({c.metadata['source'] for c in ch}))
print('sample:', ch[10].metadata)
