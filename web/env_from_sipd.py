"""Moduł 9 PSM: przeniesienie noise_db i att_stop_n z sieci SIPD (web/parki/srodowisko/park_<park>.geojson, gałąź
SIPD feature/srodowisko, env_prep.py) na linie parków PSM (web/parki/park_<park>.geojson). Deterministyczne.

Użycie: python3 web/env_from_sipd.py KATALOG_SRODOWISKO_SIPD [KATALOG_WYJSCIA] [--wzor WZOR]
  domyślne wyjście: web/parki/srodowisko/ (park_<park>.geojson + przeniesienie.csv).
  T5: --wzor park_%s_sciezki_cien.geojson (SIPD web/parki/termika/, shade_prep.py) przenosi też shade, shade_leafless.
Reguła: każda linia PSM bierze wartości linii SIPD najbliższej jej środkowi (odległość punkt–łamana, metry w lokalnym
rzucie równoodległościowym), jeśli ta odległość < 3 m (jak BIKE_MATCH_M w psm.py); inaczej pola zostają puste
(model przyjmie noise_default_db = 50 dB i 0 atraktorów)."""
import csv, json, math, os, sys

PARKS = ["staszica", "poludniowy", "grabiszynski", "szczytnicki", "zachodni"]
MATCH_M = 3.0
KEYS = ("noise_db", "att_stop_n", "shade", "shade_leafless")   # pola przenoszone, jeśli są w sieci SIPD
HERE = os.path.dirname(os.path.abspath(__file__))


def proj(lat0):
    k = math.cos(math.radians(lat0))
    return lambda q: (q[0] * 111320.0 * k, q[1] * 110540.0)


def lines(geom):
    return [geom["coordinates"]] if geom["type"] == "LineString" else list(geom["coordinates"])


def seg_dist(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def midpoint(pts):
    seg = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:])]
    half, acc = sum(seg) / 2.0, 0.0
    for (a, b), s in zip(zip(pts, pts[1:]), seg):
        if acc + s >= half and s > 0:
            t = (half - acc) / s
            return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
        acc += s
    return pts[0]


def main():
    args = list(sys.argv[1:])
    wzor = "park_%s.geojson"
    if "--wzor" in args:
        i = args.index("--wzor")
        wzor = args[i + 1]
        del args[i:i + 2]
    src = os.path.abspath(args[0])
    out = os.path.abspath(args[1]) if len(args) > 1 else os.path.join(HERE, "parki", "srodowisko")
    os.makedirs(out, exist_ok=True)
    rep = []
    for park in PARKS:
        sipd = json.load(open(os.path.join(src, wzor % park), encoding="utf-8"))
        psm = json.load(open(os.path.join(HERE, "parki", "park_%s.geojson" % park), encoding="utf-8"))
        roads_s = [f for f in sipd["features"] if f["properties"].get("layer") == "roads" and "Line" in f["geometry"]["type"]]
        lat0 = roads_s[0]["geometry"]["coordinates"][0][1] if roads_s[0]["geometry"]["type"] == "LineString" \
            else roads_s[0]["geometry"]["coordinates"][0][0][1]
        P = proj(lat0)
        segs = []   # (a, b, {pole: wartość}) dla pól KEYS
        for f in roads_s:
            pr = f["properties"]
            for ln in lines(f["geometry"]):
                q = [P(c) for c in ln]
                for a, b in zip(q, q[1:]):
                    segs.append((a, b, {k: pr.get(k) for k in KEYS}))
        n = hit = 0
        dmax = 0.0
        for f in psm["features"]:
            if f["properties"].get("layer") != "roads" or "Line" not in f["geometry"]["type"]:
                continue
            n += 1
            q = [P(c) for c in lines(f["geometry"])[0]]
            m = midpoint(q)
            d, best = min(((seg_dist(m, a, b), v) for a, b, v in segs), key=lambda x: x[0])
            for key in KEYS:
                f["properties"].pop(key, None)
            if d < MATCH_M:
                hit += 1
                dmax = max(dmax, d)
                for key in KEYS:
                    if best[key] is not None:
                        f["properties"][key] = best[key]
        with open(os.path.join(out, "park_%s.geojson" % park), "w", encoding="utf-8") as fh:
            json.dump(psm, fh, ensure_ascii=False, separators=(",", ":"))
        Ls = [f["properties"]["noise_db"] for f in psm["features"] if "noise_db" in f["properties"]]
        At = sum(int(f["properties"].get("att_stop_n", 0)) for f in psm["features"])
        rep.append([park, n, hit, round(dmax, 2), round(min(Ls), 1) if Ls else "", round(max(Ls), 1) if Ls else "", At])
        print(rep[-1])
    with open(os.path.join(out, "przeniesienie.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["park", "linie_psm", "dopasowane_lt_3m", "max_odleglosc_m", "noise_db_min", "noise_db_max",
                    "atraktory_suma"])
        w.writerows(rep)


if __name__ == "__main__":
    main()
