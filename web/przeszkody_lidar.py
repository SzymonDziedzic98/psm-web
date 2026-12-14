"""Przeszkody widoku z LiDAR GUGiK dla parków PSM (wariant danych; decyzja S 14.12.2026: C-b b).

Dla każdego parku z web/parki/park_<park>.geojson:
- maska 1 m: komórka, w której roślinność (klasy 3–5) zasłania cały słup od ziemi do 1,2 m, tzn. ma >= COL_MIN
  odbić w każdym z przedziałów 0,2–0,6, 0,6–0,9 i 0,9–1,5 m nad gruntem (decyzja S 14.12: przeszkoda musi
  zasłaniać od 0 do 1,2 m; korony drzew bez podszytu się nie liczą; próg 1,2 m: Evensen i in. 2021),
  albo z budynkiem (klasa 6, > 1 m); maski npz z laz_maska.py (pole col), nalot 13.08.2025,
- komórki w odległości < CLEAR_M od osi ścieżek usunięte (ścieżka pozostaje przejezdna i widoczna),
- komórki poza granicą parku (+ BUF_M) usunięte,
- wektoryzacja: sklejone komórki -> wielokąty, uproszczenie SIMPLIFY_M, odrzucone mniejsze niż MIN_AREA_M2,\n  wielokąty z otworami pocięte na części bez otworów (PSM czyta tylko pierścień zewnętrzny).
Wynik: KATALOG_WYJ/park_<park>.geojson = plik parku z warstwą obstacles = przeszkody OSM + przeszkody LiDAR
(właściwość source: osm / lidar) i podsumowanie przeszkody_lidar_podsumowanie.json.

W PSM: --roads park_<park>.geojson (jeden plik z warstwami; nie podawać go też jako --obstacles).\nUżycie: python przeszkody_lidar.py KATALOG_NPZ KATALOG_WYJ [park ...]
"""
import glob
import json
import os
import sys

import numpy as np
from pyproj import Transformer
from shapely.geometry import box, mapping, shape
from shapely.ops import transform, unary_union

PARKS = ["staszica", "poludniowy", "grabiszynski", "zachodni", "szczytnicki"]
HERE = os.path.dirname(os.path.abspath(__file__))
COL_MIN = 1           # odbić w każdym przedziale słupa 0–1,2 m [założenie]
CLEAR_M = 1.0         # m od osi ścieżki bez przeszkód
BUF_M = 2.0           # m poza granicą parku
SIMPLIFY_M = 0.5
MIN_AREA_M2 = 2.0
FWD = Transformer.from_crs(4326, 2177, always_xy=True).transform
BWD = Transformer.from_crs(2177, 4326, always_xy=True).transform


def load_mask(npz_dir, x0, y0, x1, y1):
    nx, ny = int(x1 - x0), int(y1 - y0)
    veg = np.zeros((ny, nx), bool)
    bud = np.zeros((ny, nx), bool)
    for f in sorted(glob.glob(os.path.join(npz_dir, "*.npz"))):
        d = np.load(f)
        tx0, ty0 = float(d["x0"]), float(d["y0"])
        v, b = (d["col"] >= COL_MIN).all(axis=0), d["bud"]
        h, w = v.shape
        ax0, ay0, ax1, ay1 = max(x0, tx0), max(y0, ty0), min(x1, tx0 + w), min(y1, ty0 + h)
        if ax0 >= ax1 or ay0 >= ay1:
            continue
        sx, sy = slice(int(ax0 - x0), int(ax1 - x0)), slice(int(ay0 - y0), int(ay1 - y0))
        tx, ty = slice(int(ax0 - tx0), int(ax1 - tx0)), slice(int(ay0 - ty0), int(ay1 - ty0))
        veg[sy, sx] |= v[ty, tx]
        bud[sy, sx] |= b[ty, tx]
    return veg | bud


def no_holes(g, tile=16.0):
    """PSM czyta tylko pierścień zewnętrzny wielokąta (otwór = przeszkoda), więc wielokąty z otworami
    tnie na kafle (16, 8, 4, 2, 1 m) aż do części bez otworów; cięcia leżą wewnątrz roślinności."""
    if not g.interiors:
        return [g]
    x0, y0, x1, y1 = g.bounds
    out = []
    for i in np.arange(np.floor(x0 / tile) * tile, x1, tile):
        for j in np.arange(np.floor(y0 / tile) * tile, y1, tile):
            part = g.intersection(box(i, j, i + tile, j + tile))
            for q in getattr(part, "geoms", [part]):
                if q.geom_type == "Polygon" and q.area > 1e-6:
                    out += no_holes(q, tile / 2) if q.interiors and tile > 1 else [q]
    return out


def run_park(p, npz_dir, out_dir):
    path = os.path.join(HERE, "parki", "park_%s.geojson" % p)
    gj = json.load(open(path, encoding="utf-8"))
    feats = gj["features"]
    bnd = unary_union([transform(FWD, shape(f["geometry"])).buffer(0) for f in feats
                       if f["properties"].get("layer") == "boundary"])
    roads = unary_union([transform(FWD, shape(f["geometry"])) for f in feats
                         if f["properties"].get("layer") == "roads"])
    area = bnd.buffer(BUF_M)
    x0, y0, x1, y1 = [int(np.floor(v)) for v in area.bounds[:2]] + [int(np.ceil(v)) for v in area.bounds[2:]]
    m = load_mask(npz_dir, x0, y0, x1, y1)
    boxes = []
    for j in range(m.shape[0]):                     # ciągi komórek w wierszu -> prostokąty
        row = m[j]
        i = 0
        while i < row.size:
            if row[i]:
                k = i
                while k < row.size and row[k]:
                    k += 1
                boxes.append(box(x0 + i, y0 + j, x0 + k, y0 + j + 1))
                i = k
            else:
                i += 1
    geom = unary_union(boxes).intersection(area).difference(roads.buffer(CLEAR_M))
    polys = [g for g in getattr(geom, "geoms", [geom]) if g.geom_type == "Polygon"]
    polys = [g.simplify(SIMPLIFY_M).buffer(0) for g in polys]
    polys = [g for g in polys if g.area >= MIN_AREA_M2]
    polys = [q for g in polys for q in no_holes(g)]
    keep = [f for f in feats if f["properties"].get("layer") != "obstacles"]
    osm = [dict(f, properties=dict(f["properties"], source="osm")) for f in feats
           if f["properties"].get("layer") == "obstacles"]
    lid = [{"type": "Feature", "properties": {"layer": "obstacles", "source": "lidar"},
            "geometry": mapping(transform(BWD, g))} for g in polys]
    out = dict(gj, features=keep + osm + lid)
    json.dump(out, open(os.path.join(out_dir, "park_%s.geojson" % p), "w", encoding="utf-8"), ensure_ascii=False)
    tot = sum(g.area for g in polys)
    return dict(przeszkody_osm=len(osm), przeszkody_lidar=len(polys), pow_lidar_m2=round(tot),
                udzial_parku=round(tot / bnd.area, 4), pow_parku_m2=round(bnd.area))


def main(a):
    npz_dir, out_dir = a[:2]
    os.makedirs(out_dir, exist_ok=True)
    summ = {}
    for p in a[2:] or PARKS:
        summ[p] = run_park(p, npz_dir, out_dir)
        print(p, summ[p], flush=True)
    summ["parametry"] = dict(slup_m=[[0.2, 0.6], [0.6, 0.9], [0.9, 1.5]], COL_MIN=COL_MIN, CLEAR_M=CLEAR_M, BUF_M=BUF_M,
                             SIMPLIFY_M=SIMPLIFY_M, MIN_AREA_M2=MIN_AREA_M2)
    json.dump(summ, open(os.path.join(out_dir, "przeszkody_lidar_podsumowanie.json"), "w"), indent=1,
              ensure_ascii=False)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    main(sys.argv[1:])
