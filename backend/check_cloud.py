"""Smoke-test the MariaDB Cloud database from backend/.env.local, apply schema.sql, and (with --secret) copy the
connection settings into the Modal Secret `xlang-mariadb`. Never prints the password.

  python check_cloud.py [--apply] [--secret]
"""
import os, subprocess, sys, time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xl import db  # noqa: E402
from xl.config import setting  # noqa: E402

KEYS = ["MDB_HOST", "MDB_PORT", "MDB_USER", "MDB_PASSWORD", "MDB_DATABASE"]


def main():
    if not setting("MDB_HOST"): sys.exit("MDB_HOST is empty: fill in backend/.env.local first")
    p = db._params()
    print(f"connecting to {p['host']}:{p['port']} as {p['user']} (TLS: {'yes' if 'ssl' in p else 'NO'})")
    import pymysql
    t = time.time()
    conn = pymysql.connect(**{**p, "database": None})
    print(f"connected in {(time.time() - t) * 1000:.0f} ms")
    c = conn.cursor()
    c.execute("SELECT VERSION()"); print("version:", c.fetchone()[0])
    ts = []
    for _ in range(5):
        t = time.time(); c.execute("SELECT 1"); c.fetchone(); ts.append((time.time() - t) * 1000)
    print(f"round trip: median {sorted(ts)[2]:.0f} ms")
    c.execute(f"CREATE DATABASE IF NOT EXISTS `{p['database']}` CHARACTER SET utf8mb4")
    c.execute(f"USE `{p['database']}`")
    c.execute("CREATE TABLE IF NOT EXISTS xl_smoke (id INT PRIMARY KEY, v VECTOR(4) NOT NULL, VECTOR INDEX (v) DISTANCE=cosine) WITH SYSTEM VERSIONING")
    c.execute("REPLACE INTO xl_smoke VALUES (1, %s)", (np.array([1, 0, 0, 0], np.float32).tobytes(),))
    c.execute("SELECT id, VEC_DISTANCE_COSINE(v, %s) FROM xl_smoke ORDER BY 2 LIMIT 1", (np.array([1, 0.1, 0, 0], np.float32).tobytes(),))
    print("vector search:", c.fetchone())
    c.execute("SELECT COUNT(*) FROM xl_smoke FOR SYSTEM_TIME ALL"); print("system versioning rows:", c.fetchone()[0])
    c.execute("DROP TABLE xl_smoke")
    conn.commit()
    if "--apply" in sys.argv:
        sql = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")).read()
        sql = "\n".join(l for l in sql.splitlines() if not l.strip().startswith("--"))
        for stmt in (s.strip() for s in sql.split(";")):
            if stmt: c.execute(stmt)
        c.execute("SHOW TABLES"); print("tables:", [r[0] for r in c.fetchall()])
    if "--secret" in sys.argv:
        args = [f"{k}={setting(k)}" for k in KEYS if setting(k)]
        ca = setting("MDB_CA_FILE")
        if ca and os.path.exists(ca): args.append("MDB_CA_PEM=" + open(ca).read())
        elif setting("MDB_SSL"): args.append("MDB_SSL=1")
        r = subprocess.run([os.path.join(os.path.dirname(sys.executable), "modal"), "secret", "create", "--force",
                            "xlang-mariadb", *args], capture_output=True, text=True)
        print("modal secret xlang-mariadb:", "created" if r.returncode == 0 else "FAILED " + r.stderr[-300:].replace(setting("MDB_PASSWORD") or "\0", "***"))
    print("OK")


if __name__ == "__main__":
    main()
