"""Galileo-controlled tool step for the data agent (read-only OT path)."""
from app import galileo_controls as gc
from app.mocks import plant_db


@gc.controlled_tool("run_plant_query")
def run_plant_query(sql, step_count, agent, on_behalf_of):
    # Only reached if Galileo allows it. The DB connection is read-only regardless.
    try:
        return plant_db.run_query(sql)
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}