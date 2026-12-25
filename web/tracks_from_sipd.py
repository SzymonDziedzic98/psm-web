"""Wspólny ruch ludzi SIPD i PSM: zapis położeń osób z przebiegu SIPD do pliku, który PSM czyta przy track_on
(src/psm.py i models/PSM.gaml, ten sam plik). Kodu SIPD ani PSM nie zmienia; PSM liczy na tych osobach tylko stres.

Użycie (SIPD_WEB = katalog web repozytorium SIPD):
  SIPD_WEB=../SIPD/web python3 web/tracks_from_sipd.py PARK.geojson WYJSCIE.txt --seed 1 --cykle 2000 --rozbieg 3000 [--param K=V ...]
PARK.geojson: ta sama sieć, na której potem liczy PSM (właściwość psm_processed). Domyślnie: 20 osób na km ścieżek, zwykła
rotacja odwiedzających (25% puli w parku), cele rozproszone dla połowy osób, 25% przechodzących; --param nadpisuje parametry SIPD.
Jeden cykl SIPD = krok zapisu (--krok, domyślnie 1,5 s przy player_speed 2 m). Numery osób są przetasowane (ziarnem --seed),
żeby wybór phantomów po numerze był losową próbą. Z Pythona: write_tracks(model_sipd, ...) dla modelu o własnych ustawieniach."""
import argparse
import json
import math
import os
import random
import sys

JUMP_M = 10.0     # m na krok zapisu; SIPD potrafi wpuścić tę samą osobę innym wejściem zaraz po wyjściu: to nowa osoba, nie bieg
OFF_NET_M = 3.0   # m; osoba dalej od ścieżek jest poza parkiem: bodziec dla phantomów, ale nie phantom
HERE = os.path.dirname(os.path.abspath(__file__))


def load_psm():
    """psm.py z tego repozytorium. SIPD ma w web/ własną, starszą kopię o tej samej nazwie, więc ładowany z pliku."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("psm_ruch", os.path.join(HERE, "..", "src", "psm.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["psm_ruch"] = mod
    spec.loader.exec_module(mod)
    return mod


def write_tracks(m, park_path, out, cycles, seed, frame_s=1.5):
    """Zapisuje cycles + 1 kolejnych klatek modelu SIPD m (po jego rozbiegu) w metrach układu parku. Zwraca opis."""
    psm = load_psm()
    with open(park_path, "rb") as f:
        raw = f.read()
    lon0, lat0 = json.loads(raw)["psm_processed"]["origin"]
    inputs = psm.load_inputs(raw, None, os.path.basename(park_path))
    net = psm.Network([list(r) for r in inputs[0]])
    pts = [q for e in net.active for q in e.pts]
    bbox = (min(q[0] for q in pts), min(q[1] for q in pts), max(q[0] for q in pts), max(q[1] for q in pts))
    k = math.pi / 180.0 * 6371008.8
    kx = k * math.cos(math.radians(lat0))

    def to_park(q):
        lon, lat = m.network.to_geo(q[0], q[1])
        return (lon - lon0) * kx, (lat - lat0) * k
    idx = psm.SegIndex([e.pts for e in net.active])
    far = max(idx.nearest(to_park(v)) for v in m.network.vertices)
    if far > 1.0:
        raise ValueError("sieć SIPD i sieć PSM się nie pokrywają: wierzchołek SIPD %.1f m od ścieżki PSM" % far)
    key, last, n_ids, people = {}, {}, 0, 0      # osoba SIPD -> bieżący numer; ostatnie położenie
    lines = []
    for _ in range(cycles + 1):
        m.step()
        rec, now = [], {}
        for i, a in enumerate(m.players):
            if a.in_park:
                x, y = to_park(a.location)
                off = idx.nearest((x, y), OFF_NET_M) >= OFF_NET_M      # obejście parku ulicą (bypass w SIPD)
                if i not in key or (i in last and math.hypot(x - last[i][0], y - last[i][1]) > JUMP_M):
                    key[i] = n_ids
                    n_ids += 1
                now[i] = (x, y)
                rec.append((key[i], x, y, 2 if off else 0 if a.resting or getattr(a, "dwell_left", 0) > 0 else 1))
        last = now
        lines.append(rec)
        people += len(rec)
    ids = list(range(n_ids))
    random.Random(seed ^ 0x7ACC).shuffle(ids)
    if not ids:
        raise ValueError("w zapisywanym czasie nikogo nie było w parku: sprawdź parametry SIPD i rozbieg")
    with open(out, "w", encoding="utf-8") as f:
        f.write("psm-ruch;1;%s;%d;%d;%s\n" % (frame_s, n_ids, len(lines), ";".join("%.3f" % v for v in bbox)))
        for rec in lines:
            f.write((";".join("%d %.3f %.3f %d" % r for r in sorted((ids[i], x, y, w) for i, x, y, w in rec)) or "-") + "\n")
    return {"osoby": n_ids, "srednio_w_parku": round(people / len(lines), 1), "klatki": len(lines), "krok_s": frame_s,
            "najdalszy_wierzcholek_m": round(far, 3)}


def sipd_model(sipd, park_path, seed, end_cycle, per_km=20.0, extra=None):
    """SIPD na sieci parku z domyślnym scenariuszem opisanym na górze pliku; (model, parametry)."""
    with open(park_path, encoding="utf-8") as f:
        d = json.load(f)
    d["features"] = [q for q in d["features"] if (q.get("properties") or {}).get("layer") == "roads"]   # bez krzewów i granicy
    net = sipd.PathNetwork.from_geojson(d, drop_loops=True)
    p = dict(sipd.BATCH_EXPERIMENTS["PM4_heatmap"]["params"], evolution_on=False, rest_on=True, network_variant="baseline",
             entrance_file=park_path, entrance_dist=20.0, movement_mode="destinations", dest_share=0.5, dest_placement="dispersed",
             player_speed=2.0, bypass_on=True, through_share=0.25, bank_on=True, bank_present_share=0.25, bank_mean_stay=2400,
             network_cleanup=True)
    p.pop("compat_N", None)                # liczba osób z --na-km, chyba że podana w --param
    p.update(extra or {}, end_cycle=end_cycle)
    if "compat_N" not in p:
        km = sum(sipd._polyline_length(pl) for a in net.adj for b, pl in net.adj[a].items() if a < b) / 1000.0
        p["compat_N"] = max(1, round(per_km * km / p["bank_present_share"]))
    return sipd.Model(sipd.Params(**p), seed=seed, network=net), p


def _value(v):
    try:
        return json.loads(v)
    except ValueError:
        return v


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("park")
    ap.add_argument("wyjscie")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--cykle", type=int, default=2000, help="cykle SIPD w zapisie (2000 = 50 min = 10 000 cykli PSM)")
    ap.add_argument("--rozbieg", type=int, default=3000, help="cykle SIPD przed zapisem")
    ap.add_argument("--na-km", type=float, default=20.0, help="osób w parku na km ścieżek")
    ap.add_argument("--krok", type=float, default=1.5, help="s na cykl SIPD")
    ap.add_argument("--param", action="append", default=[], metavar="K=V", help="parametr SIPD (wartość jako JSON albo tekst)")
    a = ap.parse_args()
    if "SIPD_WEB" not in os.environ:
        ap.error("ustaw SIPD_WEB na katalog web repozytorium SIPD")
    sys.path.insert(0, os.environ["SIPD_WEB"])
    import sipd
    extra = {k: _value(v) for k, v in (q.split("=", 1) for q in a.param)}
    m, p = sipd_model(sipd, os.path.abspath(a.park), a.seed, a.rozbieg + a.cykle + 10, a.na_km, extra)
    while m.cycle < a.rozbieg:
        m.step()
    info = write_tracks(m, a.park, a.wyjscie, a.cykle, a.seed, a.krok)
    print(json.dumps(dict(info, seed=a.seed, sipd=p), ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
