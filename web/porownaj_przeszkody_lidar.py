"""Porównanie PSM: przeszkody z OSM (web/parki/park_<park>.geojson) vs OSM + LiDAR (KATALOG_LIDAR/park_<park>.geojson).
Stałe seedy 1..N, domyślne parametry modelu, CYCLES cykli. Wynik: CSV (wiersz = przebieg) i MD (średnie na park).
Użycie: python porownaj_przeszkody_lidar.py KATALOG_LIDAR KATALOG_WYJ [N_SEEDOW] [CYKLE]"""
import csv
import os
import statistics as st
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import psm  # noqa: E402

PARKS = ["staszica", "poludniowy", "grabiszynski", "zachodni", "szczytnicki"]
KEYS = ["n_bushes", "bush_area", "phantom_km", "adrenaline_per_km", "fear_events_per_km", "total_cortisol",
        "feared_edges"]


def run(inputs, seed, cycles):
    """Jak psm.py --run --roads PLIK: domyślne parametry, run() + step()."""
    m = psm.make_model({}, seed, cycles, inputs=inputs)
    m.run()
    m.step()
    return m.metrics()


def main(a):
    lid, out = a[0], a[1]
    n = int(a[2]) if len(a) > 2 else 10
    cycles = int(a[3]) if len(a) > 3 else 10000
    os.makedirs(out, exist_ok=True)
    rows = []
    for p in PARKS:
        for var, path in (("osm", os.path.join(HERE, "parki", "park_%s.geojson" % p)),
                          ("osm_lidar", os.path.join(lid, "park_%s.geojson" % p))):
            inputs = psm.load_files(path, None, None)
            for seed in range(1, n + 1):
                r = run(inputs, seed, cycles)
                rows.append(dict(park=p, wariant=var, seed=seed, cycles=cycles, **{k: r[k] for k in KEYS}))
                print(p, var, seed, round(r["adrenaline_per_km"], 1), flush=True)
    with open(os.path.join(out, "porownanie_przebiegi.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    lines = ["| park | przeszkody OSM / +LiDAR | pow. przeszkód m² OSM / +LiDAR | adrenalina/km OSM | adrenalina/km +LiDAR | iloraz |",
             "|---|---|---|---|---|---|"]
    for p in PARKS:
        o = [r for r in rows if r["park"] == p and r["wariant"] == "osm"]
        l_ = [r for r in rows if r["park"] == p and r["wariant"] == "osm_lidar"]
        ao, al = st.mean(r["adrenaline_per_km"] for r in o), st.mean(r["adrenaline_per_km"] for r in l_)
        so, sl = st.stdev(r["adrenaline_per_km"] for r in o), st.stdev(r["adrenaline_per_km"] for r in l_)
        lines.append("| %s | %d / %d | %.0f / %.0f | %.1f ± %.1f | %.1f ± %.1f | %.2f |" % (
            p, o[0]["n_bushes"], l_[0]["n_bushes"], o[0]["bush_area"], l_[0]["bush_area"], ao, so, al, sl,
            al / ao if ao else float("nan")))
    open(os.path.join(out, "porownanie.md"), "w").write(
        "# PSM: przeszkody OSM vs OSM + LiDAR (%d seedów, %d cykli, parametry domyślne)\n\n" % (n, cycles)
        + "\n".join(lines) + "\n\nśrednia ± SD między seedami\n")


if __name__ == "__main__":
    main(sys.argv[1:])
