import json
import sqlite3

con = sqlite3.connect("file:/opt/beszel_data/data.db?mode=ro", uri=True)
cur = con.cursor()

print("-- system_stats types")
for t, n in cur.execute("select type, count(*) from system_stats group by type"):
    print(f"  {t}: {n}")

print("\n-- latest stats payload per system")
rows = cur.execute("""
  select s.name, st.type, st.stats
  from system_stats st join systems s on s.id = st.system
  where st.id in (select id from system_stats group by system having max(created))
  order by s.name
""").fetchall()
for name, typ, stats in rows:
    d = json.loads(stats)
    print(name, typ, "keys:", sorted(d.keys()))
    print("  cpu", d.get("cpu"), "mem", d.get("mp"), "dp", d.get("dp"),
          "net", (d.get("b") or {}) if isinstance(d.get("b"), dict) else d.get("b"),
          "uptime", d.get("u"))

print("\n-- systems.info keys")
for name, info in cur.execute("select name, info from systems"):
    d = json.loads(info or "{}")
    print(name, sorted(d.keys())[:14])
print("\n-- system_details sample")
cols = [c[1] for c in cur.execute("pragma table_info(system_details)")]
print(cols)
for row in cur.execute("select * from system_details limit 2"):
    print(json.dumps(dict(zip(cols, row)), default=str)[:400])
con.close()
