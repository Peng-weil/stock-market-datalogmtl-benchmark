"""Export numeric experimental summaries without manuscript templates."""
import csv
import json

def records(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))

def render(number, assets, output):
    data = assets / "data"
    sources = {5: "query-summary.csv", 6: "materialisation.csv",
               7: "compilation.csv", 8: "window-summary.csv", 12: "materialisation.csv"}
    if number == 9:
        check = json.loads((data / "generator-example-check.json").read_text())
        transfer = json.loads((data / "generator-transfer-check.json").read_text())
        plan = json.loads((data / "generator-transfer-plan.json").read_text())
        if check["status"] != "passed" or not transfer["passed"]:
            raise ValueError("Instance verification did not pass")
        base = transfer["runs"]["base"]
        rows = [
            {"stocks": 32, "sectors": 4, "steps": 18,
             "derived_intervals": sum(g["derived_intervals"] for w in check["artifacts"].values() for g in w.values()),
             "queries": check["queries_compared"], "status": "matched"},
            {"stocks": base["stocks"], "sectors": base["sectors"],
             "steps": len(plan["assessment_dates"]), "derived_intervals": base["derived_intervals"],
             "queries": base["queries_compared"], "status": "matched"}]
    else:
        rows = records(data / sources[number])
        if number in (6, 12):
            rows = [r for r in rows if ("_28_" in r["case"]) == (number == 6)]
    folder = output / "tables"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"table-{number:02d}.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return path
