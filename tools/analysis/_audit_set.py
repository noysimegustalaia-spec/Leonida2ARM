import re, sys
sys.path.insert(0, r'tools\recomp')
import recomp
src = open(r'tools\recomp\recomp.py', encoding='utf-8').read()
handled = set()
for m in re.finditer(r'mn == "([a-z0-9_]+)"', src):
    handled.add(m.group(1))
for m in re.finditer(r'mn in \(([^)]*)\)', src):
    for q in re.findall(r'"([a-z0-9_]+)"', m.group(1)):
        handled.add(q)
missing = sorted(x for x in handled if x not in recomp.SUPPORTED)
print('handled', len(handled), 'outside SUPPORTED', len(missing))
print(' '.join(missing))
