"""Redraw the atlas map from scratch on Modal: UMAP over every paragraph vector in MariaDB Cloud, written to
xl_para_map (same layout as viz/export.py, but in the cloud). Use it after a large batch, whose paragraphs the gateway
cannot place one by one because their nearest neighbours are not on the map yet either.

  modal run layout_app.py   # ephemeral: stops when done
"""
import modal

app = modal.App("xlang-layout")
image = (modal.Image.debian_slim(python_version="3.12")
         .pip_install("umap-learn", "pymysql", "numpy", "certifi")
         .add_local_python_source("xl"))


@app.function(image=image, secrets=[modal.Secret.from_name("xlang-mariadb")], cpu=8, memory=16384, timeout=3600)
def layout(k: int = 4) -> dict:
    import json, time

    import numpy as np
    import pymysql
    import umap

    from xl import db

    t0 = time.time()
    say = lambda m: print(f"[{time.time() - t0:5.0f} s] {m}", flush=True)
    say("reading every paragraph vector from MariaDB Cloud")
    conn = pymysql.connect(**{**db._params(), "read_timeout": 900, "write_timeout": 900})
    c = conn.cursor()
    c.execute("SELECT hash, lang, emb FROM xl_para")
    rows = c.fetchall()
    hashes, langs = [r[0] for r in rows], np.array([r[1] for r in rows])
    V = np.stack([np.frombuffer(r[2], dtype=np.float32) for r in rows])
    V /= np.linalg.norm(V, axis=1, keepdims=True)
    t_read = time.time() - t0
    say(f"read {len(V)} vectors; running UMAP (a few minutes)")
    xy = umap.UMAP(n_neighbors=20, min_dist=0.08, metric="cosine", random_state=7).fit_transform(V)
    xy = (xy - xy.min(0)) / (xy.max(0) - xy.min(0))
    t_umap = time.time() - t0 - t_read
    say("UMAP done; nearest paragraphs in other languages")
    out = []
    for i in range(0, len(V), 1000):  # exact cosine, other languages only (same ranking as VEC_DISTANCE_COSINE)
        S = V[i:i + 1000] @ V.T
        S[langs[i:i + 1000, None] == langs[None, :]] = -1
        top = np.argpartition(-S, k, axis=1)[:, :k]
        for r, row in enumerate(top):
            row = row[np.argsort(-S[r, row])]
            j = i + r
            out.append((hashes[j], float(xy[j, 0]), float(xy[j, 1]),
                        json.dumps([[hashes[q], round(float(S[r, q]), 3)] for q in row])))
    # REPLACE, not DELETE + INSERT: the map never goes empty, and rows a gateway placed meanwhile are overwritten.
    # Every VALUES item must be %s, or pymysql sends one statement per row instead of one per batch.
    for i in range(0, len(out), 1000):
        c.executemany("REPLACE INTO xl_para_map(hash, x, y, nn, how) VALUES (%s,%s,%s,%s,%s)", [r + ("umap",) for r in out[i:i + 1000]])
        say(f"written {min(i + 1000, len(out))}/{len(out)}")
    c.execute("DELETE m FROM xl_para_map m LEFT JOIN xl_para p ON p.hash = m.hash WHERE p.hash IS NULL")
    conn.close()
    say("done")
    return {"paragraphs": len(out), "read_s": round(t_read), "umap_s": round(t_umap), "total_s": round(time.time() - t0)}


@app.local_entrypoint()
def main():
    print(layout.remote())
