"""
Probe: checks ServiceNow instance reachability and credentials.
"""
import os
import sys

import requests
from dotenv import load_dotenv

load_dotenv(".env", override=True)

INSTANCE = os.getenv("SERVICENOW_INSTANCE", "").rstrip("/")
USER = os.getenv("SERVICENOW_USER")
PASSWORD = os.getenv("SERVICENOW_PASSWORD")


def main() -> int:
    if not all([INSTANCE, USER, PASSWORD]):
        print("ERROR: SERVICENOW_INSTANCE / USER / PASSWORD missing in .env")
        return 1

    resp = requests.get(
        f"{INSTANCE}/api/now/table/incident",
        params={"sysparm_limit": 1},
        auth=(USER, PASSWORD),
        headers={"Accept": "application/json"},
        timeout=30,
        allow_redirects=False,
    )
    ctype = resp.headers.get("Content-Type", "")
    print(f"HTTP {resp.status_code}  ({ctype})")

    if resp.status_code == 200 and "json" in ctype:
        print("OK: ServiceNow reachable and credentials valid")
        return 0
    if resp.status_code == 401:
        print("FAIL: credentials rejected (check user/password or reset it)")
    elif "html" in ctype or resp.status_code in (301, 302, 307):
        print("FAIL: instance is likely hibernating, so wake it from the Developer portal")
    else:
        print(f"FAIL: unexpected response: {resp.text[:300]}")
    return 1


if __name__ == "__main__":
    sys.exit(main())