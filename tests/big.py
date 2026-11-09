"""Speed check with a full-size chapter (150 recruiters)."""
import json, sys, os, time, random
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "engine"))
import api
rng = random.Random(1)
years = ["Sophomore", "Junior", "Senior"]
recs = [{"username": f"u{i}", "name": f"Person {i}", "year": years[i % 3]} for i in range(150)]
state = {"settings": json.loads(api.default_settings())["settings"], "recruiters": recs,
         "preferences": {f"u{i}": [f"u{i+1}"] for i in range(0, 150, 7)},
         "separations": [[f"u{i}", f"u{i+3}"] for i in range(0, 150, 11)], "rounds": []}
for name, g, counts in [("Open House", 2, [60]*10), ("Philanthropy", 2, [55,52,50,48,45,42]), ("Sisterhood", 3, [40,38,36,34,30])]:
    av = {r["username"]: [0 if rng.random() < .15 else 1 for _ in counts] for r in recs}
    state["rounds"].append({"name": name, "group_size": g, "floaters": 2, "pnm_counts": counts, "availability": av})
for i, rnd in enumerate(state["rounds"]):
    t = time.time(); r = json.loads(api.generate(json.dumps(state), i, 0)); assert r["ok"], r
    rnd["result"] = r["result"]; rnd["status"] = "final"
    flags = [p["flag"] for p in r["summary"]["people"]]
    print(rnd["name"], f"{time.time()-t:.2f}s", "warnings", len(r["result"]["warnings"]), r["result"]["warnings"][:3], "over", flags.count("over"), "under", flags.count("under"))
t=time.time(); api.export_xlsx(json.dumps(state)); print("export", f"{time.time()-t:.2f}s")
