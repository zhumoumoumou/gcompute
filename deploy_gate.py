"""Local deployment lock. Never exposed over MCP."""

from engine import tx, now, ACTIVE
import sys

with tx() as s:
    if sys.argv[1] == "lock":
        if any(j["state"] in ACTIVE for j in s["jobs"].values()) or any(
            r["state"] != "released" for r in s["resources"].values()
        ):
            raise SystemExit(75)
        s["updating"] = now() + 240
    else:
        s["updating"] = 0
