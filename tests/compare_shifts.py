"""Compare the "make shifts worth getting ready for" settings side by side.
Usage: python tests/compare_shifts.py [data folder]"""
import json, os, random, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "docs", "engine"))
import api


def sample_state(data):
    read = lambda f: open(os.path.join(data, f), encoding="utf-8").read()
    st = {"settings": {}, "recruiters": [], "rounds": []}
    parse = lambda k, t, e=None: json.loads(api.parse_file(k, t, json.dumps(st), json.dumps(e)))["data"]
    st["recruiters"] = parse("recruiters", read("recruiters.csv"))
    st["preferences"] = parse("preferences", read("preferences.csv"))
    st["separations"] = parse("separations", read("separations.csv"))
    st["rounds"] = [
        {"name": "Philanthropy", "group_size": 2, "floaters": 1, "pnm_counts": [14, 13, 12, 11, 10, 9],
         "party_days": [1, 1, 1, 2, 2, 2], "availability": parse("availability", read("avail_phil.csv"), {"num_parties": 6})},
        {"name": "Sisterhood", "group_size": 3, "floaters": 1, "pnm_counts": [10, 9, 9, 8, 7],
         "party_days": [1, 1, 1, 2, 2], "availability": parse("availability", read("avail_sis.csv"), {"num_parties": 5})},
    ]
    return st


def big_state():
    rng = random.Random(1)
    years = ["Sophomore", "Junior", "Senior"]
    recs = [{"username": f"u{i}", "name": f"Person {i}", "year": years[i % 3]} for i in range(150)]
    st = {"settings": {}, "recruiters": recs, "preferences": {}, "separations": [], "rounds": []}
    for name, g, counts, days in [("Open House", 2, [60] * 10, [1] * 5 + [2] * 5),
                                  ("Philanthropy", 2, [55, 52, 50, 48, 45, 42], [1, 1, 1, 2, 2, 2]),
                                  ("Sisterhood", 3, [40, 38, 36, 34, 30], [1, 1, 1, 2, 2])]:
        av = {r["username"]: [0 if rng.random() < .15 else 1 for _ in counts] for r in recs}
        st["rounds"].append({"name": name, "group_size": g, "floaters": 2, "pnm_counts": counts,
                             "party_days": days, "availability": av})
    return st


def run(state, quality):
    st = json.loads(json.dumps(state))
    st["settings"]["shift_quality"] = quality
    totals = {"short shifts": 0, "days with 2+ shifts": 0, "off target": 0, "staffing warnings": 0, "seconds": 0.0}
    for i, rnd in enumerate(st["rounds"]):
        t = time.time()
        r = json.loads(api.generate(json.dumps(st), i, 0))
        assert r["ok"], r.get("error")
        totals["seconds"] += time.time() - t
        rnd["result"], rnd["status"] = r["result"], "final"
        for p in r["summary"]["people"]:
            totals["short shifts"] += p["short_shifts"]
            totals["days with 2+ shifts"] += p["shifts"] - p["shift_days"]
            totals["off target"] += 1 if p["flag"] else 0
        totals["staffing warnings"] += sum(1 for w in r["result"]["warnings"] if "short" in w or "floater" in w)
    totals["seconds"] = round(totals["seconds"], 2)
    return totals


if __name__ == "__main__":
    data = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "data")
    for label, state in (("Sample data (24 people)", sample_state(data)), ("Big chapter (150 people)", big_state())):
        print(label)
        for q in ("off", "gentle", "strong"):
            print(f"  {q:7}", run(state, q))
