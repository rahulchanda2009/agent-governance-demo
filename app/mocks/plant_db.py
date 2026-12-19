"""
Mock plant / warranty database (OT data, fictional). Created on first use.
The data agent only ever gets a READ-ONLY connection.
"""
import random
import sqlite3
from datetime import date, timedelta

from app.config import ROOT

DB_PATH = ROOT / "data" / "plant_ot.db"

PLANTS = [("PL-NSK", "Nashik Plant", "Nashik"), ("PL-CKN", "Chakan Plant", "Pune"),
          ("PL-ZBD", "Zaheerabad Plant", "Zaheerabad"), ("PL-HDW", "Haridwar Plant", "Haridwar")]
MODELS = ["SUV Z-7", "Pickup P-2", "Tractor TX-45"]
COMPONENTS = {
    "gearbox": ["synchro wear", "oil leak", "shift hesitation"],
    "clutch": ["judder", "slip"],
    "infotainment": ["screen freeze", "bluetooth drop"],
    "brakes": ["noise", "pad wear"],
}

SCHEMA_TEXT = """plants(plant_id TEXT, name TEXT, city TEXT)
  plant_id values: PL-NSK (Nashik), PL-CKN (Chakan, Pune), PL-ZBD (Zaheerabad), PL-HDW (Haridwar)
production(plant_id TEXT, model TEXT, month TEXT as YYYY-MM, units INTEGER)
warranty_claims(claim_id TEXT, plant_id TEXT, model TEXT, component TEXT, failure_mode TEXT,
                claim_date TEXT as YYYY-MM-DD, cost_inr INTEGER, status TEXT)
  model values: 'SUV Z-7', 'Pickup P-2', 'Tractor TX-45'
  component values: gearbox, clutch, infotainment, brakes
  status values: open, in_review, resolved
  claim_date range: 2026-04-01 to 2026-10-31"""


def ensure_db() -> None:
    if DB_PATH.exists():
        return
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(42)
    con = sqlite3.connect(DB_PATH)
    try:
        con.executescript("""
            CREATE TABLE plants(plant_id TEXT PRIMARY KEY, name TEXT, city TEXT);
            CREATE TABLE production(plant_id TEXT, model TEXT, month TEXT, units INTEGER);
            CREATE TABLE warranty_claims(claim_id TEXT PRIMARY KEY, plant_id TEXT, model TEXT,
                component TEXT, failure_mode TEXT, claim_date TEXT, cost_inr INTEGER, status TEXT);
        """)
        con.executemany("INSERT INTO plants VALUES (?,?,?)", PLANTS)
        plant_ids = [p[0] for p in PLANTS]
        production = [(p, m, f"2026-{mm:02d}", rng.randint(800, 3000))
                      for p in plant_ids for m in MODELS for mm in range(4, 11)]
        con.executemany("INSERT INTO production VALUES (?,?,?,?)", production)

        claims, start = [], date(2026, 4, 1)
        for n in range(1, 421):
            plant = rng.choices(plant_ids, weights=[3, 4, 2, 2])[0]
            model = rng.choice(MODELS)
            hot = plant == "PL-CKN" and model == "SUV Z-7"   # planted pattern for the demo
            comp = rng.choices(list(COMPONENTS), weights=[7 if hot else 2, 2, 2, 2])[0]
            cost = rng.randint(8, 60) * 1000 if comp == "gearbox" else rng.randint(2, 25) * 1000
            claims.append((f"WC-{n:05d}", plant, model, comp, rng.choice(COMPONENTS[comp]),
                           (start + timedelta(days=rng.randint(0, 213))).isoformat(), cost,
                           rng.choices(["open", "in_review", "resolved"], weights=[3, 2, 5])[0]))
        con.executemany("INSERT INTO warranty_claims VALUES (?,?,?,?,?,?,?,?)", claims)
        con.commit()
    finally:
        con.close()


def connect_readonly() -> sqlite3.Connection:
    ensure_db()
    return sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)


def run_query(sql: str, limit: int = 50) -> dict:
    """Runs SQL on the read-only connection. Writes fail with 'attempt to write a readonly database'."""
    con = connect_readonly()
    try:
        cur = con.execute(sql)
        if cur.description is None:
            return {"columns": [], "rows": [], "row_count": 0}
        columns = [d[0] for d in cur.description]
        rows = [list(r) for r in cur.fetchmany(limit)]
        return {"columns": columns, "rows": rows, "row_count": len(rows)}
    finally:
        con.close()