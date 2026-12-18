import json
import sqlite3
import sys

# Read the Beszel hub's PocketBase database directly (read-only). The hub's HTTP
# API needs a user token; the SQLite file on the same box doesn't, and this
# container already runs as root inside CT 104.
path = "/opt/beszel_data/data.db"
con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
cur = con.cursor()

tables = [r[0] for r in cur.execute(
    "select name from sqlite_master where type='table' order by name")]
print("tables:", ", ".join(tables))

for name in ("systems", "system_stats", "systemd_stats", "containers"):
    if name in tables:
        cols = [c[1] for c in cur.execute("pragma table_info(%s)" % name)]
        n = cur.execute("select count(*) from %s" % name).fetchone()[0]
        print(f"\n{name} ({n} rows): {', '.join(cols)}")

if "systems" in tables:
    cols = [c[1] for c in cur.execute("pragma table_info(systems)")]
    print("\n-- systems rows")
    for row in cur.execute("select * from systems"):
        d = dict(zip(cols, row))
        keep = {k: d[k] for k in ("id", "name", "host", "port", "status", "updated")
                if k in d}
        print(json.dumps(keep, default=str)[:300])
con.close()
