import sqlite3
import sys

sys.stdout.reconfigure(encoding='utf-8')
conn = sqlite3.connect(r'e:\frontend-konstruct\BE-ProjectMicroService\projectservice\db.sqlite3')
cur = conn.cursor()
cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
tables = [r[0] for r in cur.fetchall()]
for t in tables:
    cur.execute(f'PRAGMA table_info("{t}")')
    cols = [c[1] for c in cur.fetchall()]
    for col in cols:
        try:
            cur.execute(f'SELECT count(*) FROM "{t}" WHERE CAST("{col}" AS TEXT) = \'165\'')
            cnt = cur.fetchone()[0]
            if cnt > 0:
                print(f"Found 165 in {t}.{col}: {cnt} rows")
        except Exception:
            pass
conn.close()
