#!/usr/bin/env python3
"""Baut aus der Hollerbrunn-Welt eine schlanke Demowelt (worlds/demo).
Nur aktive Dateien, Texturen in GLBs auf max. 2048 px (JPEG wo ohne Alpha)."""
import os, sys, json, shutil, sqlite3, struct, io
from PIL import Image
SRC, DB, DST, UNREF = sys.argv[1:5]
MAXPX = 2048
unref = {r for _, r in json.load(open(UNREF))}
SKIP_TOP = {'task_queue.db','task_queue.db-shm','task_queue.db-wal','world.db','world.db-shm','world.db-wal',
            'tmp','hub_ops','instagram','.cache','.last_consolidation','secrets.json'}
def skip(rel):
    p = rel.split(os.sep)
    if p[0] in SKIP_TOP: return True
    if '.cache' in p: return True
    if p[0]=='characters' and len(p)>3 and p[2]=='model3d' and p[3] in ('raw','unrigged'): return True
    if p[0]=='props' and len(p)>2 and p[2]=='raw': return True
    if p[0]=='props' and rel in unref and rel.endswith('.glb'): return True
    return False

def shrink_glb(path):
    b = open(path,'rb').read()
    if b[:4] != b'glTF': return 0
    jl = struct.unpack('<I', b[12:16])[0]; j = json.loads(b[20:20+jl])
    off = 20+jl; bl = struct.unpack('<I', b[off:off+4])[0]; binb = b[off+8:off+8+bl]
    imgs = {im['bufferView']: k for k, im in enumerate(j.get('images', [])) if 'bufferView' in im}
    if not imgs: return 0
    out = bytearray(); views = []
    changed = False
    for i, bv in enumerate(j['bufferViews']):
        data = binb[bv.get('byteOffset',0): bv.get('byteOffset',0)+bv['byteLength']]
        if i in imgs and len(data) > 300_000:
            im = Image.open(io.BytesIO(data)); im.load()
            if max(im.size) > MAXPX:
                s = MAXPX/max(im.size); im = im.resize((max(1,int(im.width*s)), max(1,int(im.height*s))), Image.LANCZOS)
            has_alpha = im.mode in ('RGBA','LA') and im.getchannel('A').getextrema()[0] < 250
            buf = io.BytesIO()
            if has_alpha:
                im.save(buf, 'PNG', optimize=True); mime='image/png'
            else:
                im.convert('RGB').save(buf, 'JPEG', quality=88, optimize=True); mime='image/jpeg'
            nd = buf.getvalue()
            if len(nd) < len(data):
                data = nd; j['images'][imgs[i]]['mimeType'] = mime; changed = True
        while len(out) % 4: out += b'\0'
        nbv = dict(bv); nbv['byteOffset'] = len(out); nbv['byteLength'] = len(data); views.append(nbv)
        out += data
    if not changed: return 0
    while len(out) % 4: out += b'\0'
    j['bufferViews'] = views; j['buffers'][0]['byteLength'] = len(out)
    js = json.dumps(j, separators=(',',':')).encode()
    while len(js) % 4: js += b' '
    total = 12 + 8 + len(js) + 8 + len(out)
    nb = b'glTF' + struct.pack('<II', 2, total) + struct.pack('<I', len(js)) + b'JSON' + js + struct.pack('<I', len(out)) + b'BIN\0' + bytes(out)
    open(path,'wb').write(nb); return len(b) - len(nb)

if os.path.exists(DST): shutil.rmtree(DST)
saved = 0; n = 0
for root, ds, fs in os.walk(SRC):
    for f in fs:
        sp = os.path.join(root, f); rel = os.path.relpath(sp, SRC)
        if skip(rel): continue
        dp = os.path.join(DST, rel); os.makedirs(os.path.dirname(dp), exist_ok=True)
        shutil.copy2(sp, dp); n += 1
        if f.endswith('.glb') and not rel.startswith('characters'): saved += shrink_glb(dp)  # Figuren-GLBs sind per sha256 verkettet
# Datenbank: Kopie, Laufzeit-/Konto-Daten raus
shutil.copy2(DB, os.path.join(DST, 'world.db'))
c = sqlite3.connect(os.path.join(DST, 'world.db'))
for t in ('users','user_sessions','llm_call_stats','explored_cells','session_kv','prompt_compose_cache','hub_ops'):
    try: c.execute(f'DELETE FROM "{t}"')
    except Exception as e: print('skip', t, e)
c.commit(); c.execute('VACUUM'); c.close()
print('files', n, 'saved MB', round(saved/1e6))
