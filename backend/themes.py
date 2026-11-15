"""Tag compared articles with a theme in MariaDB (xl_theme), from the article sets in prewarm.py: the demo set is
'finland', the themed batch keeps its theme. Articles are found by (edition, title) in xl_page, so run this after the
articles were compared.

  python themes.py [--dry-run]
"""
import sys

import pymysql

from xl import db
import prewarm

SCHEMA = """CREATE TABLE IF NOT EXISTS xl_theme (qid VARCHAR(16) PRIMARY KEY, theme VARCHAR(32) NOT NULL,
            added TIMESTAMP DEFAULT CURRENT_TIMESTAMP, KEY (theme)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"""


# prewarm titles that Wikipedia redirects; xl_page stores the title the redirect leads to
ALIASES = {"Åland Islands": "Åland", "Battle of Tali-Ihantala": "Battle of Tali–Ihantala"}


def main():
    want = [(l, t, "finland") for l, t in prewarm.ARTICLES]
    want += [("en", t, th) for th, ts in prewarm.THEMES.items() for t in ts]
    conn = pymysql.connect(**db._params()); c = conn.cursor()
    c.execute(SCHEMA)
    rows, missing = [], []
    for lang, title, theme in want:
        c.execute("SELECT qid FROM xl_page WHERE lang = %s AND title = %s", (lang, ALIASES.get(title, title)))
        r = c.fetchone()
        (rows.append((r[0], theme)) if r else missing.append(f"{lang}:{title}"))
    rows = list(dict(rows).items())  # one theme per article (the same article can be listed in two editions)
    print(f"{len(rows)} articles tagged" + (f"; not in the database yet: {', '.join(missing)}" if missing else ""))
    if "--dry-run" in sys.argv: return
    c.executemany("INSERT INTO xl_theme (qid, theme) VALUES (%s, %s) ON DUPLICATE KEY UPDATE theme = VALUES(theme)", rows)
    conn.commit()
    c.execute("SELECT theme, COUNT(*) FROM xl_theme GROUP BY theme ORDER BY theme"); print(c.fetchall())


if __name__ == "__main__":
    main()
