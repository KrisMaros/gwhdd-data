"""Prognoza rozszerzona ECMWF EC46 (do 46 dni) przeliczona na GWHDD.

Używa tych samych punktów i wag (data/weights.csv) oraz tych samych norm ERA5 1996–2025
(data/normals_v2.json) co główny odczyt gwhdd.py, więc wartości są porównywalne.
Źródło: Open-Meteo Seasonal API, model ecmwf_ec46_ensemble_mean (średnia z ensemble),
dzienne temperatury maks./min. w °F, doba wg czasu nowojorskiego.

Wynik: data/ec46.csv (run, date, gwhdd, normal) – ostatnie 14 przebiegów,
       data/ec46_status.json (run, at, days, errors).
EC46 jest liczony raz na dobę z 00Z i pojawia się w Open-Meteo zwykle ok. 21–22 UTC.
"""
import csv
import json
import os
import sys
import time
from datetime import datetime, timezone

import requests

D = "data"
TZ = "America/New_York"
MODEL = "ecmwf_ec46_ensemble_mean"
KEEP_RUNS = 14
CHUNK = 16  # punktów na jedno zapytanie
S = requests.Session()


def get(url, tries=6, wait=60):
    for a in range(tries):
        try:
            r = S.get(url, timeout=180)
            if r.status_code == 200:
                return r
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(wait)
                continue
            r.raise_for_status()
        except requests.RequestException:
            if a == tries - 1:
                raise
            time.sleep(wait)
    raise RuntimeError("limit zapytań: " + url[:80])


def hdd(mx, mn):
    return None if mx is None or mn is None else max(0.0, 65 - (mx + mn) / 2)


def main():
    status = {"errors": [], "started": datetime.now(timezone.utc).isoformat()}
    sp = os.path.join(D, "ec46_status.json")
    prev = json.load(open(sp)) if os.path.exists(sp) else {}

    meta = get("https://seasonal-api.open-meteo.com/data/ecmwf_ec46/static/meta.json", tries=3, wait=10).json()
    run = datetime.fromtimestamp(meta["last_run_initialisation_time"], timezone.utc).strftime("%Y-%m-%d %HZ")
    if prev.get("run") == run and "--force" not in sys.argv:
        print(f"EC46 {run} już zapisany – pomijam")
        return

    with open(os.path.join(D, "weights.csv"), newline="", encoding="utf-8") as f:
        pts = [(r["lat"], r["lon"], float(r["weight_pct"]) / 100) for r in csv.DictReader(f)]
    tot = sum(p[2] for p in pts)
    pts = [(a, b, w / tot) for a, b, w in pts]
    N = json.load(open(os.path.join(D, "normals_v2.json")))
    missing = [f"{a},{b}" for a, b, _ in pts if f"{a},{b}" not in N]
    if missing:
        raise RuntimeError(f"brak norm dla {len(missing)} punktów")

    series = []  # na punkt: lista HDD per dzień
    dates = None
    for i in range(0, len(pts), CHUNK):
        part = pts[i:i + CHUNK]
        lat = ",".join(p[0] for p in part)
        lon = ",".join(p[1] for p in part)
        j = get(f"https://seasonal-api.open-meteo.com/v1/seasonal?latitude={lat}&longitude={lon}"
                f"&daily=temperature_2m_max,temperature_2m_min&models={MODEL}&forecast_days=46"
                f"&temperature_unit=fahrenheit&timezone={TZ}").json()
        if isinstance(j, dict):
            j = [j]
        for loc in j:
            d = loc["daily"]
            dates = dates or d["time"]
            series.append([hdd(mx, mn) for mx, mn in zip(d["temperature_2m_max"], d["temperature_2m_min"])])
        time.sleep(2)
    if len(series) != len(pts):
        raise RuntimeError(f"Open-Meteo zwrócił {len(series)} z {len(pts)} punktów")

    new = []
    for k, day in enumerate(dates):
        v = [s[k] for s in series]
        if any(x is None for x in v):
            continue  # ostatni dzień bywa niepełny
        g = sum(p[2] * x for p, x in zip(pts, v))
        n = sum(p[2] * N[f"{p[0]},{p[1]}"].get(day[5:], N[f"{p[0]},{p[1]}"].get("02-28", 0)) for p in pts)
        new.append([run, day, f"{g:.2f}", f"{n:.2f}"])
    if len(new) < 30:
        raise RuntimeError(f"za mało dni prognozy ({len(new)})")

    p = os.path.join(D, "ec46.csv")
    old = []
    if os.path.exists(p):
        with open(p, newline="", encoding="utf-8") as f:
            old = [[r["run"], r["date"], r["gwhdd"], r["normal"]] for r in csv.DictReader(f) if r["run"] != run]
    keep = sorted({r[0] for r in old})[-(KEEP_RUNS - 1):]
    rows = [r for r in old if r[0] in keep] + new
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["run", "date", "gwhdd", "normal"])
        w.writerows(rows)

    status.update({"run": run, "days": len(new), "first": new[0][1], "last": new[-1][1],
                   "at": datetime.now(timezone.utc).isoformat()})
    json.dump(status, open(sp, "w"), ensure_ascii=False, indent=1)
    print(json.dumps(status, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"EC46: {e}")
        sys.exit(1)
