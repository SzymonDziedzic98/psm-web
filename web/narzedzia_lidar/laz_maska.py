"""Pobiera arkusze LAZ (nalot 13.08.2025, kampania 84169) z listy UFUG, sprawdza SHA-256 i zapisuje
maskę przeszkód widoku na wysokości oczu siedzącego: komórki 1 m z odbiciami roślinności (klasy 3–5)
na wysokości 0,5–2,5 m nad gruntem (veg) i 1,2–2,5 m (veg_hi) albo z budynkiem (klasa 6). LAZ usuwany po przetworzeniu.
Użycie: python laz_maska.py LISTA.csv KATALOG_LAZ KATALOG_NPZ [park ...]"""
import csv, hashlib, os, subprocess, sys
import numpy as np
import laspy

lista, dlaz, dnpz = sys.argv[1:4]
parks = set(sys.argv[4:])
rows = [r for r in csv.DictReader(open(lista)) if r["url"].split("/")[-2] == "84169"
        and (not parks or r["park"] in parks)]
for r in rows:
    out = os.path.join(dnpz, r["arkusz"].replace(".laz", ".npz"))
    if os.path.exists(out):
        continue
    f = os.path.join(dlaz, r["arkusz"])
    for _ in range(3):
        subprocess.run(["curl", "-s", "-o", f, r["url"]])
        h = hashlib.sha256(open(f, "rb").read()).hexdigest()
        if h == r["sha256"]:
            break
    else:
        print("SHA-256 nie zgadza się:", r["arkusz"], flush=True)
        continue
    las = laspy.read(f)
    x, y, z = np.asarray(las.x), np.asarray(las.y), np.asarray(las.z)
    cls = np.asarray(las.classification)
    x0, y0 = np.floor(x.min()), np.floor(y.min())
    ix = (x - x0).astype(np.int32); iy = (y - y0).astype(np.int32)
    nx, ny = ix.max() + 1, iy.max() + 1
    g = cls == 2
    s = np.zeros((ny, nx)); n = np.zeros((ny, nx))
    np.add.at(s, (iy[g], ix[g]), z[g]); np.add.at(n, (iy[g], ix[g]), 1)
    dtm = np.where(n > 0, s / np.maximum(n, 1), np.nan)
    from scipy.ndimage import distance_transform_edt
    idx = distance_transform_edt(np.isnan(dtm), return_distances=False, return_indices=True)
    dtm = dtm[idx[0], idx[1]]
    hgt = z - dtm[iy, ix]
    band = (hgt >= 0.5) & (hgt <= 2.5)
    vc = (cls >= 3) & (cls <= 5)
    veg = np.zeros((ny, nx), np.uint16); np.add.at(veg, (iy[band & vc], ix[band & vc]), 1)
    hi = vc & (hgt >= 1.2) & (hgt <= 2.5)                  # pas od 1,2 m (reguła z Oslo, decyzja C-b b)
    veg_hi = np.zeros((ny, nx), np.uint16); np.add.at(veg_hi, (iy[hi], ix[hi]), 1)
    bud = np.zeros((ny, nx), bool); bud[iy[(cls == 6) & (hgt > 1.0)], ix[(cls == 6) & (hgt > 1.0)]] = True
    # słup roślinności od ziemi do 1,2 m (decyzja S 14.12): liczby odbić w przedziałach 0,2–0,6, 0,6–0,9, 0,9–1,5 m
    col = []
    for lo, up in ((0.2, 0.6), (0.6, 0.9), (0.9, 1.5)):
        sel = vc & (hgt >= lo) & (hgt < up)
        a_ = np.zeros((ny, nx), np.uint16); np.add.at(a_, (iy[sel], ix[sel]), 1)
        col.append(a_)
    np.savez_compressed(out, x0=x0, y0=y0, veg=veg, veg_hi=veg_hi, col=np.stack(col), bud=bud, crs=str(las.header.parse_crs()))
    os.remove(f)
    print(r["park"], r["arkusz"], nx, ny, flush=True)
print("KONIEC", flush=True)
