"""Test zgodności reguł GAML i Pythona: te same losowania -> ten sam wynik, liczba w liczbę.

Python liczy przebieg i zapisuje jego losowania (odcinek, położenie i prędkość każdego agenta oraz kolejne cele).
GAMA dostaje je w replay_file i liczy ten sam przebieg z port_rules = true. Bez losowania oba programy są
deterministyczne, więc sumy adrenaliny, kortyzolu i czujności każdego phantoma muszą się zgadzać do błędu
zaokrągleń. Zakres: ruch, trasy, awersja, widoczność, strefy, psychofizjologia (bez path_space i postojów, które losują w trakcie).

Użycie: python3 web/zgodnosc_gama.py GAMA_HOME KATALOG [nazwa przypadku ...]
"""
import csv
import math
import os
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.normpath(os.path.join(HERE, "..", "src"))]
import gama_export as ge  # noqa: E402
import psm  # noqa: E402

GAML = os.path.normpath(os.path.join(HERE, "..", "models", "PSM.gaml"))
CONE = dict(fov_deg=120.0, rear_factor=0.6, rear_zones=2, turn_rate_dps=90.0, memory_s=10.0)
KEPY = dict(planting="controlled", bush_form="clumps", bush_junction_share=1.0, bush_junction_distance=0.0)
CASES = {
    "domyslny": {},
    "kontrola": dict(planting="none", bot_nb=50),
    "bez_awersji": dict(aversion_strength=0.0, bot_nb=50),
    "kepy_0": dict(KEPY, bot_nb=50, phantom_nb=3, fear_scope="individual"),
    "kepy_15": dict(KEPY, bot_nb=50, phantom_nb=3, fear_scope="individual", bush_junction_distance=15.0),
    "boty_wazone": dict(bot_graph="weighted", bot_nb=50),
    "hall_1": dict(KEPY, hall_multiplier=1.0, bot_nb=50, phantom_nb=3),
    "stozek": dict(KEPY, **CONE, bot_nb=50, phantom_nb=3, fear_scope="individual"),
    "stozek_180_rozgl": dict(KEPY, **dict(CONE, fov_deg=180.0, scan_amp_deg=30.0), bot_nb=50, phantom_nb=3, fear_scope="individual"),
    "stozek_bez_maski": dict(KEPY, **CONE, bot_nb=50, rear_masked=False),
    "wariant_B": dict(KEPY, bot_nb=50, phantom_nb=3, fear_scope="individual", fear_target="junction", fear_deposit_mode="episode",
                      adrenaline_threshold=8.0),
    "obecnosc": dict(company_on=True, bot_nb=50),
    "krok_0_1": dict(KEPY, step_min=0.1 / 60, bot_nb=50),
}

# park rzeczywisty (web/parki): nazwa "park:<plik bez .geojson>:<odsunięcie | none>", ustawienia jak w badaniu 3
PARKI = os.path.join(HERE, "parki")


# dwie zamknięte pętle o przeciwnych kierunkach obiegu, każda z jednym węzłem (jak pętla w Parku Szczytnickim)
PETLE = ([[(0.0, 0.0), (60.0, 0.0)], [(60.0, 0.0), (120.0, 0.0)], [(60.0, 0.0), (60.0, 60.0)],
          [(0.0, 0.0), (-20.0, 15.0), (-45.0, 0.0), (-20.0, -10.0), (0.0, 0.0)],
          [(120.0, 0.0), (140.0, 20.0), (170.0, 5.0), (140.0, -15.0), (120.0, 0.0)]],
         [[[(-30.0, -2.0), (-26.0, -2.0), (-26.0, 2.0), (-30.0, 2.0), (-30.0, -2.0)]]], None)


def case(name):
    """-> (parametry, wejście)"""
    if name == "petle":
        return dict(planting="none", bot_nb=20, phantom_nb=3, fear_scope="individual"), PETLE
    if not name.startswith("park:"):
        return dict(CASES[name]), None
    import udi_experiments as ue
    import udi_parks as up
    _x, park, pl = name.split(":")
    path = os.path.join(os.environ.get("PARKI", PARKI), park + ".geojson")
    nj, length = up.park_stats(path)
    o = ue.cell(None if pl == "none" else float(pl), "clumps", max(1, round(up.REF_BOTS_PER_M * length)), {
        "planting_seed": 7, "bush_area_total": up.REF_DENSITY * nj, "phantom_nb": 10, "fear_scope": "individual",
        "bush_setback_scope": "all"})
    p = dict(ue.BASE, **o)
    p.pop("park_seed", None)
    return p, up.load(path)


def run_gama(gama, out, sims, jvms=int(os.environ.get("JVMS", 4)), limit=int(os.environ.get("LIMIT_S", 500))):
    """sims: [(plik modelu, liczba cykli, plik wyników)]. Kilka JVM, w każdej symulacje po kolei (-hpc 1).
    Nie puszczać kilku symulacji naraz w jednej JVM: GAMA 2025.6.4 gubi wtedy czasem argumenty akcji
    („target agent is nil”), symulacja staje, a cały proces się zawiesza (24.12.2026: 2 z 6 zestawów po 12-13)."""
    procs = []
    for j in range(min(jvms, len(sims))):
        d = os.path.join(out, "jvm%d" % j)
        os.makedirs(d, exist_ok=True)
        plan = os.path.join(d, "plan.xml")
        with open(plan, "w") as f:
            f.write("<Experiment_plan>\n")
            for i, (model, cycles, _r) in enumerate(sims[j::jvms]):
                f.write('<Simulation id="%d" sourcePath="%s" finalStep="%d" experiment="Hall" seed="1"><Parameters/><Outputs/></Simulation>\n'
                        % (i + 1, model, cycles))
            f.write("</Experiment_plan>\n")
        log = open(os.path.join(d, "gama.log"), "w")
        procs.append(subprocess.Popen(["bash", os.path.join(gama, "headless", "gama-headless.sh"), "-hpc", "1", plan, os.path.join(d, "out")],
                                      cwd=d, stdout=log, stderr=log, start_new_session=True))
    t = time.time()
    while any(q.poll() is None for q in procs) and time.time() - t < limit:
        time.sleep(0.5)
    for q in procs:
        if q.poll() is None:
            os.killpg(q.pid, signal.SIGTERM)
            q.wait()


def record(params, seed, cycles, inputs=None):
    """Przebieg Pythona z zapisem losowań -> (model, linie pliku replay)."""
    m = psm.make_model(dict(params), seed, cycles, None, inputs)
    pos = {e.id: i for i, e in enumerate(m.net.active)}
    agents = m.bots + m.phantoms
    phase = ["" if a in m.bots else ";%r" % math.degrees(a.scan_phase) for a in agents]
    head = ["%s;%r;%d;%r" % ("b" if i < len(m.bots) else "p", a.speed, pos[a.edge.id], a.s) for i, a in enumerate(agents)]
    goals = {id(a): [] for a in agents}
    orig = psm.Mover.normal_move

    def move(self, model):
        old = self.target
        orig(self, model)
        if self.target is not old:
            goals[id(self)].append("%d:%r" % (pos[self.target[0].id], self.target[1]))
    psm.Mover.normal_move = move
    try:
        m.run(cycles)
    finally:
        psm.Mover.normal_move = orig
    # zapas celów: gdyby GAMA się rozeszła, przebieg ma dojść do końca i pokazać różnicę
    return m, [h + ";" + ",".join(goals[id(a)] + ["0:0.0"] * 50) + ph for h, a, ph in zip(head, agents, phase)]


def edge_diff(m, path):
    """Sumy na odcinek (edge_stats) z GAMA i z portu -> największa różnica względna (inf = brak pliku lub odcinków)."""
    if not os.path.exists(path):
        return float("inf")
    with open(path, encoding="utf-8") as f:
        g = {int(float(r["edge"])): r for r in csv.DictReader(f)}
    if len(g) != len(m.net.active):
        return float("inf")
    worst = 0.0
    for i, e in enumerate(m.net.active):
        for q, a in zip(("phantom_cycles", "sum_adrenaline", "sum_vigilance", "fear_cycles"), m.edge_stats[e.id]):
            worst = max(worst, abs(a - float(g[i][q])) / max(1.0, abs(a)))
    return worst


def main(gama, out, names, cycles=int(os.environ.get("CYCLES", 10000)), seed=7):
    out = os.path.abspath(out)
    os.makedirs(os.path.join(out, "results"), exist_ok=True)
    src = open(GAML, encoding="utf-8").read()
    runs, sims = [], []
    for name in names:
        t = time.time()
        params, inputs = case(name)
        m, lines = record(params, seed, cycles, inputs)
        p = dict(m.p, end_cycle=cycles)
        files, _rep, info = ge.build(m, p, src)
        rf = "replay_%s.txt" % info["hash"]
        model = files[info["model_file"]].replace('string replay_file <- "";', 'string replay_file <- "%s";' % rf)
        ef = os.path.join("results", "edges_%s.csv" % info["hash"])
        model = model.replace('string edge_stats_file <- "";', 'string edge_stats_file <- "%s";' % ef)
        if rf not in model or ef not in model:
            raise ValueError("GAML: brak replay_file albo edge_stats_file")
        files[info["model_file"]] = model
        files[rf] = "\n".join(lines) + "\n"
        for fn, data in files.items():
            with open(os.path.join(out, fn), "wb") as f:
                f.write(data.encode() if isinstance(data, str) else data)
        res = os.path.join(out, info["results"])
        for fn in (res, os.path.join(out, ef)):
            if os.path.exists(fn):
                os.remove(fn)
        sims.append((os.path.join(out, info["model_file"]), cycles, res))
        runs.append((name, m, res, os.path.join(out, ef), time.time() - t))
    t = time.time()
    run_gama(gama, out, sims)
    print("GAMA: %.0f s, Python: %.0f s" % (time.time() - t, sum(r[4] for r in runs)))
    bad = 0
    rows = [["przypadek", "phantom", "wielkosc", "Python", "GAMA", "roznica_wzgledna"]]
    for name, m, res, ef, _t in runs:
        g = ge.read_summary(open(res).read()) if os.path.exists(res) else []
        worst = None
        # summary.csv: w obu programach zapis w cyklu end_cycle - 1, przed krokiem agentów
        for k, (py, r) in enumerate(zip(m.summary_rows, g)):
            for q, a in zip(("total_adrenaline", "total_cortisol", "total_vigilance"), py[2:]):
                b = r[q]
                d = abs(a - b) / max(1e-12, abs(a))
                rows.append([name, k, q, repr(a), repr(b), "%.2e" % d])
                worst = d if worst is None else max(worst, d)
        edges = edge_diff(m, ef)
        ok = edges < 1e-6 and worst is not None and len(g) == len(m.phantoms) and worst < 1e-6
        bad += not ok
        print("%-18s %s  największa różnica względna: %s" % (name, "ZGODNE" if ok else "RÓŻNE ", "brak wyniku" if worst is None else "%.1e, na odcinkach: %.1e" % (worst, edges)))
    with open(os.path.join(out, "zgodnosc.csv"), "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)
    return bad


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    sys.exit(1 if main(sys.argv[1], sys.argv[2], sys.argv[3:] or list(CASES) + ["petle"]) else 0)
