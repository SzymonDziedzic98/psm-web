// Przełącznik języka PL/EN.
// Teksty statyczne strony są po polsku w index.html; słownik I18N_EN (niżej) podaje ich angielskie odpowiedniki.
// Kluczem jest tekst (albo HTML elementu z mieszaną treścią) po zwinięciu białych znaków.
// Teksty ustawiane z JavaScriptu wybiera L(pl, en); po zmianie języka wołane są funkcje z I18N.onChange.
// Elementy z atrybutem data-noi18n są pomijane (ich treść ustawia kod).
"use strict";
const I18N = (() => {
  const INLINE = new Set(["CODE", "B", "I", "EM", "STRONG", "BR", "A", "SUB", "SUP", "KBD", "SPAN"]);
  const ATTRS = ["placeholder", "aria-label", "title"];
  const norm = (s) => s.replace(/\s+/g, " ").trim();
  const entries = [];
  const hooks = [];
  let dict = {};
  let titlePl = "";
  let lang = pick();

  function pick() {
    try {
      const q = new URLSearchParams(location.search).get("lang");
      if (q === "pl" || q === "en") return q;
      const s = localStorage.getItem("lang");
      if (s === "pl" || s === "en") return s;
    } catch (e) { /* brak dostępu do localStorage */ }
    return (navigator.language || "").toLowerCase().startsWith("pl") ? "pl" : "en";
  }

  function scan(el) {
    if (el.tagName === "SCRIPT" || el.tagName === "STYLE" || el.hasAttribute("data-noi18n")) return;
    for (const a of ATTRS) {
      const v = el.getAttribute(a);
      if (v && dict[norm(v)] !== undefined) entries.push({ el, attr: a, pl: v, en: dict[norm(v)] });
    }
    const kids = [...el.childNodes];
    const elKids = kids.filter((n) => n.nodeType === 1);
    const hasText = kids.some((n) => n.nodeType === 3 && norm(n.nodeValue));
    if (hasText && elKids.length && elKids.every((n) => INLINE.has(n.tagName))) {
      const k = norm(el.innerHTML);
      if (dict[k] !== undefined) { entries.push({ el, html: true, pl: el.innerHTML, en: dict[k] }); return; }
    }
    for (const n of kids) {
      if (n.nodeType === 3) {
        const k = norm(n.nodeValue);
        if (k && dict[k] !== undefined) entries.push({ node: n, pl: n.nodeValue, en: dict[k] });
      } else if (n.nodeType === 1) scan(n);
    }
  }

  function apply() {
    const en = lang === "en";
    document.documentElement.lang = lang;
    for (const e of entries) {
      const v = en ? e.en : e.pl;
      if (e.attr) e.el.setAttribute(e.attr, v);
      else if (e.html) e.el.innerHTML = v;
      else e.node.nodeValue = v;
    }
    if (dict.__title) document.title = en ? dict.__title : titlePl;
    document.querySelectorAll("[data-lang]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.lang === lang)));
    for (const f of hooks) f(lang);
  }

  return {
    get lang() { return lang; },
    init(d) {
      dict = d;
      titlePl = document.title;
      scan(document.body);
      document.querySelectorAll("[data-lang]").forEach((b) => b.addEventListener("click", () => I18N.set(b.dataset.lang)));
      apply();
    },
    set(l) {
      if (l === lang) return;
      lang = l;
      try { localStorage.setItem("lang", l); } catch (e) { /* tryb prywatny */ }
      apply();
    },
    onChange(f) { hooks.push(f); },
    // klucze słownika, których nie znaleziono na stronie (do sprawdzania słownika)
    unused() {
      const used = new Set(entries.map((e) => norm(e.pl)));
      return Object.keys(dict).filter((k) => k !== "__title" && !used.has(k));
    },
  };
})();
const L = (pl, en) => (I18N.lang === "en" ? en : pl);

// Rozwijane menu alfabetycznie, wg bieżącego języka. Opcja z pustą wartością („—”) zostaje na górze,
// „inna nazwa…” (wartość __custom) na dole; <select data-nosort> jest pomijany. Wybrana wartość się nie zmienia.
function sortSelects(root = document) {
  const coll = new Intl.Collator(I18N.lang, { numeric: true, sensitivity: "base" });
  root.querySelectorAll("select:not([data-nosort])").forEach((sel) => {
    const v = sel.value;
    const opts = [...sel.options];
    const top = opts.filter((o) => o.value === "");
    const bottom = opts.filter((o) => o.value === "__custom");
    const mid = opts.filter((o) => o.value !== "" && o.value !== "__custom")
      .sort((a, b) => coll.compare(a.text, b.text));
    sel.append(...top, ...mid, ...bottom);
    sel.value = v;
  });
}

// słownik PL → EN dla tekstów statycznych index.html (klucz: tekst po zwinięciu spacji)
const I18N_EN = {
 "Ładowanie Pythona (Pyodide)…": "Loading Python (Pyodide)…",
 "Nie udało się wczytać <code>psm.py</code> (strona otwarta jako plik?). Wskaż ręcznie plik <code>src/psm.py</code> albo uruchom <code>python -m http.server</code> w głównym katalogu repozytorium i otwórz <code>http://localhost:8000/web/</code>.": "Could not load <code>psm.py</code> (opened as a local file?). Pick <code>src/psm.py</code> by hand or run <code>python -m http.server</code> in the repository root and open <code>http://localhost:8000/web/</code>.",
 "PSM – stres proksemiczny i awersja do tras": "PSM – proxemic stress and route aversion",
 "Port modelu <code>PSM.gaml</code> do Pythona, uruchamiany w przeglądarce. Parametry z oznaczeniem ↻ działają po ponownej inicjalizacji.": "Python port of the <code>PSM.gaml</code> model, running in the browser. Parameters marked ↻ take effect after re-initialisation.",
 "Symulacja": "Simulation",
 "Eksperyment batch": "Batch experiments",
 "Testy": "Tests",
 "O modelu": "About the model",
 "Samouczek": "Tutorial",
 "Modele doktoratu": "PhD models",
 "Rozkład wyniku w wariantach": "Distribution of the output across variants",
 "Wynik na wykresie": "Output on the chart",
 "Skróty: <kbd>spacja</kbd> start/pauza, <kbd>→</kbd> krok": "Shortcuts: <kbd>space</kbd> run/pause, <kbd>→</kbd> step",
 "Czym jest model": "What it is",
 "Jak działa": "How it works",
 "Jak używać": "How to use it",
 "Na co zwrócić uwagę": "Things to notice",
 "Co wypróbować": "Things to try",
 "Jak cytować": "How to cite",
 "Kopiuj": "Copy",
 "Kopiuj BibTeX": "Copy BibTeX",
 "PSM (Proxemic Stress Model) symuluje stres osoby idącej przez park. Jeden agent, phantom, idzie alejkami między innymi spacerowiczami (botami) i reaguje na to, jak blisko nich jest. Model pozwala porównać warianty nasadzeń i układu ścieżek, zanim powstaną w terenie.": "PSM (Proxemic Stress Model) simulates the stress of a person walking through a park. One agent, the phantom, walks along the paths among other walkers (bots) and reacts to how close they are. The model lets you compare planting and path layouts before they are built.",
 "Wokół phantoma są cztery strefy Halla: intymna, osobista, społeczna i publiczna. Ich promienie to promienie Halla razy mnożnik stref (domyślnie 4).": "Around the phantom there are Hall's four zones: intimate, personal, social and public. Their radii are Hall's radii times the zone multiplier (4 by default).",
 "W każdym cyklu phantom sprawdza, w której strefie jest każdy widoczny bot. Gdy bot przeskoczy do bliższej strefy, czujność rośnie z kwadratem tego skoku, więc nagłe pojawienie się kogoś tuż obok kosztuje dużo więcej niż powolne zbliżanie się.": "In every cycle the phantom checks which zone each visible bot is in. When a bot jumps to a closer zone, vigilance grows with the square of the jump, so someone appearing suddenly right nearby costs much more than someone approaching slowly.",
 "Przeszkody, np. krzewy, zasłaniają widok. Bot ukryty za krzewem jest niewidoczny, dopóki zza niego nie wyjdzie, często od razu w bliskiej strefie. Dlatego krzewy w narożnikach skrzyżowań podnoszą stres.": "Obstacles such as shrubs block the view. A bot hidden behind a shrub stays invisible until it steps out, often straight into a close zone. This is why shrubs at junction corners raise stress.",
 "Czujność dodaje się do adrenaliny, która powoli wygasa, a adrenalina podnosi kortyzol. Gdy adrenalina przekroczy próg lęku, phantom zostawia znacznik strachu i odkłada strach na odcinku, na którym stoi.": "Vigilance adds to adrenaline, which decays slowly, and adrenaline raises cortisol. When adrenaline crosses the fear threshold, the phantom leaves a fear marker and deposits fear on the path segment it stands on.",
 "Przy awersji do tras phantom wybiera najkrótszą trasę ważoną pamięcią strachu, więc z czasem omija odcinki, na których się bał. Pamięć strachu powoli zanika.": "With route aversion, the phantom takes the shortest route weighted by fear memory, so over time it avoids segments where it was afraid. Fear memory slowly fades.",
 "Wybierz park: generowany, gotowy z biblioteki (OpenStreetMap, Wrocław) albo własne pliki.": "Choose a park: generated, a ready one from the library (OpenStreetMap, Wrocław) or your own files.",
 "Ustaw najważniejsze parametry w panelu po lewej; pozostałe są pod przyciskiem „Pokaż wszystkie parametry”. Najedź na nazwę parametru albo kliknij „?”, żeby zobaczyć opis.": "Set the key parameters in the left panel; the others are under the “Show all parameters” button. Hover over a parameter name or click “?” to see its description.",
 "Kliknij Inicjalizuj, potem Start (spacja) albo Krok (→).": "Click Initialise, then Run (space) or Step (→).",
 "Obserwuj mapę (pamięć strachu, stres albo izowisty na ścieżkach) i wykres adrenaliny, kortyzolu i czujności phantoma.": "Watch the map (fear memory, stress or isovists on the paths) and the chart of the phantom's adrenaline, cortisol and vigilance.",
 "Żeby porównać dwa warianty, kliknij „Zapamiętaj ten przebieg” w panelu porównania, zmień ustawienia, kliknij Inicjalizuj i uruchom ponownie.": "To compare two variants, click “Keep this run” in the comparison panel, change the settings, click Initialise and run again.",
 "Pobierz pliki CSV razem z <code>config.json</code>, który zapisuje ustawienia przebiegu. Wiele przebiegów naraz policzysz w zakładce Eksperyment batch.": "Download the CSV files together with <code>config.json</code>, which records the run's settings. Run many simulations at once in the Batch experiment tab.",
 "Jeden przebieg to jedna losowa historia. Wnioski wyciągaj z kilku powtórzeń z różnymi seedami (zakładka Eksperyment batch).": "One run is one random history. Draw conclusions from several replicates with different seeds (Batch experiment tab).",
 "Liczy się położenie krzewów względem skrzyżowań, a nie tylko ich łączna powierzchnia. Nasadzenia sterowane trzymają stałą powierzchnię, więc warianty różnią się tylko układem.": "What matters is where shrubs stand relative to junctions, not only their total area. Controlled planting keeps the area constant, so variants differ only in layout.",
 "Efekt krzewu zależy od wielkości stref: krzew, który zasłania kogoś daleko poza strefą społeczną, niewiele zmienia.": "A shrub's effect depends on the size of the zones: a shrub that hides someone far outside the social zone changes little.",
 "Przy małej liczbie botów spotkań jest mało i różnice między wariantami giną w szumie. Układ nasadzeń oceniaj przy dużym obłożeniu parku.": "With few bots there are few encounters, and differences between variants are lost in the noise. Assess planting layouts at high park occupancy.",
 "Pole widoczności (izowista) mierzy, ile widać z danego miejsca, a nie to, czy ktoś wyłania się nagle zza przeszkody. Porównaj warstwę izowist z warstwą stresu.": "The visibility field (isovist) measures how much can be seen from a place, not whether someone suddenly emerges from behind an obstacle. Compare the isovist layer with the stress layer.",
 "Każdy przycisk ustawia parametry na parku generowanym, inicjalizuje model z seedem 1 i uruchamia go do 10 000 cykli. Po pierwszym wariancie uruchom drugi: pierwszy zostanie zapamiętany i oba pojawią się na wykresie porównania w zakładce Symulacja.": "Each button sets the parameters on the generated park, initialises the model with seed 1 and runs it to 10,000 cycles. After the first variant, run the second: the first is kept and both appear on the comparison chart in the Simulation tab.",
 "Do czasu publikacji artykułu cytuj oprogramowanie z repozytorium (plik <code>CITATION.cff</code>). Artykuł z wynikami modelu jest w recenzji; odnośnik do niego dodamy po publikacji.": "Until the article is published, cite the software from the repository (the <code>CITATION.cff</code> file). The article with the model's results is under review; a link will be added after publication.",
 "Inicjalizuj": "Initialise",
 "Krok": "Step",
 "Cykli na klatkę": "Cycles per frame",
 "Seed (puste = losowy)": "Seed (empty = random)",
 "losowy": "random",
 "Źródło ścieżek": "Path source",
 "park generowany": "generated park",
 "własne pliki (.shp / .geojson)": "own files (.shp / .geojson)",
 "inna nazwa…": "other name…",
 "Nazwa w OSM": "Name in OSM",
 "np. Park Tołpy": "e.g. Park Tołpy",
 "Pobierz z OSM": "Fetch from OSM",
 "Zapisz GeoJSON": "Save GeoJSON",
 "Link z ustawieniami": "Link with settings",
 "Przywróć domyślne": "Reset to defaults",
 "Krzewy o stałej łącznej powierzchni w nasadzeniach sterowanych; zmienia się odstęp od skrzyżowań i udział w narożnikach. Każda kombinacja jest liczona tyle razy, ile powtórzeń.": "Shrubs of constant total area in controlled planting; the setback from junctions and the share at corners vary. Each combination runs as many times as the repeats.",
 "Wszystkie kombinacje podanych wartości jednego lub dwóch parametrów, każda tyle razy, ile powtórzeń.": "All combinations of the given values of one or two parameters, each as many times as the repeats.",
 "Wczytaj gotowy": "Load ready",
 "Ścieżki (np. Staszica_SHP_sciezki_01.shp)": "Paths (e.g. Staszica_SHP_sciezki_01.shp)",
 "Przeszkody (np. Staszica_SHP_krzaki_09.shp)": "Obstacles (e.g. Staszica_SHP_krzaki_09.shp)",
 "Z shapefile wystarczy plik <code>.shp</code>; współrzędne powinny być w metrach (np. EPSG:2180). GeoJSON w stopniach jest rzutowany automatycznie.": "A shapefile needs only the <code>.shp</code> file; coordinates should be in metres (e.g. EPSG:2180). GeoJSON in degrees is projected automatically.",
 "Park – ścieżki, krzewy, agenci": "Park – paths, shrubs, agents",
 "ścieżki: pamięć strachu": "paths: fear memory",
 "ścieżki: średnia adrenalina phantoma": "paths: mean phantom adrenaline",
 "ścieżki: pole izowisty": "paths: isovist area",
 "Warstwa ścieżek": "Path layer",
 "Policz izowisty": "Compute isovists",
 "phantom (strefy publiczna i społeczna)": "phantom (public and social zones)",
 "boty": "bots",
 "przeszkody": "obstacles",
 "znacznik strachu": "fear marker",
 "Phantom 0 – psychofizjologia": "Phantom 0 – psychophysiology",
 "adrenalina": "adrenaline",
 "kortyzol": "cortisol",
 "czujność": "vigilance",
 "Pliki wynikowe": "Output files",
 "Ile powtórzeń wystarczy": "How many replicates are enough",
 "Model jest losowy, więc jeden przebieg nie wystarcza do oceny układu. Uruchom ten sam wariant z kilkoma seedami i sprawdź kolumnę „pewność” w tabelach porównań i pod wykresem przeglądu wsadowego. Pewność to połowa 95% przedziału ufności średniej wyrażona jako procent średniej. Strona sprawdza też, czy współczynnik zmienności (CV, odchylenie standardowe podzielone przez średnią) przestał się zmieniać przy ostatnich seedach, zgodnie z podejściem Lee i in. (2015). Znak ✓ oznacza przedział węższy niż ±10% i stabilny CV. W przeciwnym razie strona podaje przybliżoną liczbę seedów potrzebną do ±10%: n ≈ (1,96·CV/0,1)². Warianty porównuj przy tych samych seedach.": "The model is stochastic, so a single run is not enough to judge a layout. Run the same variant with several seeds and check the “certainty” column in the comparison tables and under the batch box plot. Certainty is half of the 95% confidence interval of the mean, expressed as a percentage of the mean. The page also checks whether the coefficient of variation (CV, standard deviation divided by the mean) has stopped changing over the last seeds, following Lee et al. (2015). A ✓ means the interval is narrower than ±10% and the CV is stable. Otherwise the page gives the approximate number of seeds needed for ±10%: n ≈ (1.96·CV/0.1)². Compare variants with the same seeds.",
 "Wiele projektów: ranking": "Many designs: ranking",
 "Każdy plik to jeden projekt (wariant parku). Wszystkie projekty liczone są z ustawieniami z zakładki Symulacja i z tymi samymi seedami, bez animacji; tabela szereguje je od najniższej średniej wybranego wyniku. Format plików jak w polu „własne pliki” (jeden GeoJSON ze ścieżkami i przeszkodami albo sam <code>.shp</code> ścieżek).": "Each file is one design (a park variant). All designs run with the settings from the Simulation tab and the same seeds, without animation; the table ranks them from the lowest mean of the chosen result. File format as in the “own files” field (one GeoJSON with paths and obstacles, or a paths-only <code>.shp</code>).",
 "Pliki projektów (.geojson, .json, .shp)": "Design files (.geojson, .json, .shp)",
 "Ranking według": "Rank by",
 "Policz ranking": "Compute ranking",
 "Format pliku i przykład": "File format and sample",
 "Ścieżki to linie (LineString, MultiLineString), przeszkody (krzewy, żywopłoty, mury) to poligony.": "Paths are lines (LineString, MultiLineString); obstacles (shrubs, hedges, walls) are polygons.",
 "Linie muszą kończyć się na skrzyżowaniach: odcinek między dwoma skrzyżowaniami to osobna linia (w QGIS: Wektor → Narzędzia geometrii → Podziel liniami). Linie, które się tylko przecinają, nie tworzą skrzyżowania.": "Lines must end at junctions: each segment between two junctions is a separate line (in QGIS: Vector → Geometry Tools → Split with lines). Lines that only cross each other do not form a junction.",
 "Jeden plik GeoJSON może zawierać obie warstwy: właściwość <code>layer</code> = <code>roads</code>, <code>obstacles</code> albo <code>boundary</code>. Bez niej linie są ścieżkami, a poligony przeszkodami.": "One GeoJSON file may hold both layers: the property <code>layer</code> = <code>roads</code>, <code>obstacles</code> or <code>boundary</code>. Without it, lines are paths and polygons are obstacles.",
 "Współrzędne w metrach (dowolny układ płaski, np. EPSG:2180) albo w stopniach (WGS 84).": "Coordinates in metres (any projected system, e.g. EPSG:2180) or in degrees (WGS 84).",
 "Pobierz przykładowy plik (GeoJSON: ścieżki i 6 krzewów)": "Download a sample file (GeoJSON: paths and 6 shrubs)",
 "Model badawczy, nie ocena projektu ani prognoza wpływu na ludzi. Wynik jest względny: porównuj warianty tego samego parku przy tych samych założeniach. Więcej w zakładce „O modelu”.": "A research model, not an assessment of the design or a forecast of effects on people. The result is relative: compare variants of the same park under the same assumptions. More in the “About” tab.",
 "Zakres stosowania": "Scope of use",
 "PSM jest modelem badawczym. Nie jest certyfikatem, oceną zgodności z przepisami ani prognozą wpływu projektu na zdrowie lub samopoczucie ludzi.": "PSM is a research model. It is not a certificate, a compliance check or a forecast of how a design affects people's health or well-being.",
 "Adrenalina, kortyzol i czujność to zmienne modelu, a nie przewidywane stężenia hormonów u odwiedzających.": "Adrenaline, cortisol and vigilance are model variables, not predicted hormone levels in visitors.",
 "Wynik jest względny: ma sens porównanie wariantów tego samego projektu (np. krzewy przy skrzyżowaniach i odsunięte od nich) przy tych samych założeniach i seedach. Model nie zna progu „akceptowalnego” stresu.": "The result is relative: what makes sense is comparing variants of the same design (e.g. shrubs at junctions and set back from them) under the same assumptions and seeds. The model has no threshold of “acceptable” stress.",
 "Strona sprawdza zgodność tego portu z modelem GAMA (zakładka GAMA). Założenia modelu i ich źródła opisują publikacje o modelu, nie ta strona.": "This page checks that the port agrees with the GAMA model (GAMA tab). The model's assumptions and their sources are described in the publications about the model, not on this page.",
 "Drukuj / PDF": "Print / PDF",
 "<code>summary.csv</code> jak w GAMA (zapis w cyklu <code>end_cycle − 1</code>), szereg czasowy phantoma 0, pamięć strachu na odcinkach oraz mapa stresu i widoczności (<code>edges.csv</code>). <code>config.json</code> zapisuje ustawienia przebiegu, seed, park i wersję modelu.": "<code>summary.csv</code> as in GAMA (written at cycle <code>end_cycle − 1</code>), time series of phantom 0, fear memory per path segment, and the stress and visibility map (<code>edges.csv</code>). <code>config.json</code> records the run's settings, seed, park and model version.",
 "edges.csv (stres i izowisty)": "edges.csv (stress and isovists)",
 "Eksperymenty": "Experiments",
 "Liczone na parku i z parametrami z zakładki Symulacja. Warianty dzielą seedy powtórzeń (wspólne liczby losowe). Pełny przebieg GAMA to 10 000 cykli.": "Run on the park and with the parameters from the Simulation tab. Variants share the seeds of their repetitions (common random numbers). A full GAMA run is 10,000 cycles.",
 "Rodzaj": "Type",
 "eksperyment nasadzeń (stała powierzchnia)": "planting experiment (constant area)",
 "przegląd parametrów": "parameter sweep",
 "wrażliwość lokalna (OAT)": "local sensitivity (OAT)",
 "wrażliwość globalna (LHS)": "global sensitivity (LHS)",
 "Odstęp od skrzyżowań (m)": "Setback from junctions (m)",
 "Udział w narożnikach": "Share at junction corners",
 "Parametr 1": "Parameter 1",
 "wartości": "values",
 "Parametr 2": "Parameter 2",
 "Zmiana ±": "Change ±",
 "Każda stała z listy poniżej ±10% (dla wygaszania: szybkość 1 − c), elastyczność = względna zmiana wyniku / względna zmiana parametru.": "Each constant in the list below is changed by ±10% (for decay: the rate 1 − c); elasticity = relative change of the output / relative change of the parameter.",
 "Próbki": "Samples",
 "Hipersześcian łaciński w zakresach stałych; wynik: korelacja rang Spearmana parametr–wynik.": "Latin hypercube over the ranges of the constants; result: Spearman rank correlation between parameter and output.",
 "Powtórzenia": "Repetitions",
 "Cykle": "Cycles",
 "Pierwszy seed": "First seed",
 "Uruchom": "Run",
 "Zatrzymaj": "Stop",
 "Testy modelu": "Model tests",
 "Uruchom testy": "Run tests",
 "Co odwzorowuje ten port": "What this port reproduces",
 "Plik <code>psm.py</code> zawiera model z <code>models/PSM.gaml</code>: sieć ścieżek jako graf ważony długością × (1 + aversion_strength × fear_memory), boty i phantomy idące najkrótszą ważoną trasą do losowego punktu, strefy Halla (1,8 / 4,8 / 14,4 / 40 m przy mnożniku 4) zasłaniane przez przeszkody, czujność, adrenalinę i kortyzol phantoma, próg lęku 11,5, znaczniki strachu, odkładanie i zanikanie pamięci strachu na odcinkach oraz zapis <code>summary.csv</code>.": "The file <code>psm.py</code> contains the model from <code>models/PSM.gaml</code>: the path network as a graph weighted by length × (1 + aversion_strength × fear_memory), bots and phantoms walking the shortest weighted route to a random point, Hall zones (1.8 / 4.8 / 14.4 / 40 m at multiplier 4) masked by obstacles, the phantom's vigilance, adrenaline and cortisol, the fear threshold of 11.5, fear markers, deposit and decay of fear memory on path segments, and the <code>summary.csv</code> output.",
 "Różnice względem GAMA": "Differences from GAMA",
 "Inny generator liczb losowych: wyniki zgadzają się statystycznie, nie liczba w liczbę. Ten sam seed daje w tej wersji te same wyniki.": "A different random number generator: results agree statistically, not number for number. The same seed gives the same results in this version.",
 "<code>masked_by</code> jest liczone jako linia widoczności phantom → bot (GAMA buduje wielokąt widoczności z promieni).": "<code>masked_by</code> is computed as a line of sight from phantom to bot (GAMA builds a visibility polygon from rays).",
 "Strach trafia na odcinek, na którym phantom stoi (w GAMA <code>road closest_to self</code>, czyli ten sam odcinek).": "Fear is deposited on the segment the phantom stands on (in GAMA <code>road closest_to self</code>, i.e. the same segment).",
 "Przy niespójnej sieci agenci chodzą tylko po największej składowej (w GAMA agent bez trasy stałby w miejscu).": "On a disconnected network agents walk only on the largest component (in GAMA an agent without a route would stand still).",
 "GeoJSON i OSM w stopniach są rzutowane lokalnie na metry (odwzorowanie równoodległościowe).": "GeoJSON and OSM data in degrees are projected locally to metres (equidistant projection).",
 "Rozszerzenia (domyślnie wyłączone, wyniki jak w GAMA)": "Extensions (off by default, results as in GAMA)",
 "<b>Graf botów</b>: <code>plain</code> domyślnie (boty nie znają strachu phantoma, wybierają trasy po długości) albo <code>weighted</code> (w GAMA <code>bots_plain_graph = false</code>; boty też omijają odcinki, na których phantom się bał).": "<b>Bot graph</b>: <code>plain</code> by default (bots do not know the phantom's fear and choose routes by length) or <code>weighted</code> (in GAMA <code>bots_plain_graph = false</code>; bots also avoid segments where the phantom was afraid).",
 "<b>Pamięć strachu</b>: <code>shared</code> albo <code>individual</code> (w GAMA <code>individual_fear</code>) (każdy phantom wybiera trasę według własnej pamięci; przy jednym phantomie wyniki identyczne).": "<b>Fear memory</b>: <code>shared</code> or <code>individual</code> (in GAMA <code>individual_fear</code>) (each phantom chooses its route by its own memory; with one phantom the results are identical).",
 "<b>Nasadzenia sterowane</b>: krzewy o stałej łącznej powierzchni, część w narożnikach skrzyżowań (odstęp od węzła = zmienna projektowa), reszta wzdłuż ścieżek poza strefą skrzyżowania. Działa na każdej sieci, także OSM i SHP.": "<b>Controlled planting</b>: shrubs of constant total area, part at junction corners (setback from the node = design variable), the rest along paths outside the junction zone. Works on any network, including OSM and SHP.",
 "<b>Mapa stresu</b>: średnia adrenalina, suma czujności i epizody lęku phantoma na każdym odcinku.": "<b>Stress map</b>: mean adrenaline, summed vigilance and fear episodes of the phantom on each segment.",
 "<b>Izowisty</b>: pole widoczności (promień = strefa publiczna) co 5 m wzdłuż ścieżek i korelacja rang ze stresem na odcinkach.": "<b>Isovists</b>: visible area (radius = public zone) every 5 m along paths and its rank correlation with stress per segment.",
 "<b>Wrażliwość</b>: OAT (elastyczności przy ±10%) i LHS (korelacje Spearmana) dla stałych modelu.": "<b>Sensitivity</b>: OAT (elasticities at ±10%) and LHS (Spearman correlations) for the model constants.",
 "Park generowany to siatka alejek z łukami i pętlą obwodową, z krzewami w narożnikach skrzyżowań (ślepe narożniki) i wzdłuż alejek. Park z OpenStreetMap pobiera przeglądarka bezpośrednio z Overpass API. Oryginalne pliki <code>Staszica_SHP_*.shp</code> można wczytać jako własne pliki.": "The generated park is a grid of curved alleys with a perimeter loop, with shrubs at junction corners (blind corners) and along alleys. The browser fetches OpenStreetMap parks directly from the Overpass API. The original <code>Staszica_SHP_*.shp</code> files can be loaded as own files.",
 "Uruchamianie poza przeglądarką": "Running outside the browser",
 "__title": "PSM in the browser",
 "cykl": "cycle",
 "park": "park",
 "Park": "Park",
 "Ustawienia": "Settings",
 "Mapa ciepła: dwa zmieniane parametry": "Heat map: two varied parameters",
 "Średnia wybranego wyniku w każdej kombinacji; kolor od najniższej (fioletowy) do najwyższej (żółty) wartości.": "Mean of the chosen output in each combination; colour from the lowest (purple) to the highest (yellow) value.",
 "Wszystkie parki z biblioteki": "All parks in the library",
 "Liczba seedów": "Number of seeds",
 "20 na km ścieżki": "20 per km of path",
 "z ustawień": "from the settings",
 "Porównaj parki": "Compare parks",
 "Wynik w parkach": "Output per park",
 "Liczba botów": "Number of bots",
 "GAMA": "GAMA",
 "Obliczenia w GAMA": "Computing in GAMA",
 "GAMA nie działa w przeglądarce. Strona przygotowuje model GAML z ustawieniami i parkiem z zakładki Symulacja, a wyniki z GAMA pokazuje obok Pythona z tymi samymi ustawieniami i seedami. Sprawdzone z GAMA 2025.6 (wyniki takie same jak w 1.9.3).": "GAMA does not run in the browser. The page prepares a GAML model with the settings and park from the Simulation tab, and shows the GAMA results next to Python with the same settings and seeds. Tested with GAMA 2025.6 (same results as 1.9.3).",
 "Sposób liczenia w GAMA": "How to compute in GAMA",
 "Pakiet: GAMA uruchamiasz sam": "Package: you run GAMA yourself",
 "Połączenie z GAMA na tym komputerze": "Connect to GAMA on this computer",
 "Seedy": "Seeds",
 "Pobierz pakiet: model GAML z bieżącymi ustawieniami, park w plikach SHP i skrypty uruchomienia.": "Download the package: the GAML model with the current settings, the park as SHP files and run scripts.",
 "Rozpakuj go i uruchom <code>bash run_gama.sh /ścieżka/do/GAMA</code> (Windows: <code>run_gama.bat C:\\ścieżka\\do\\GAMA</code>) albo otwórz model w oknie GAMA (opis w README.txt).": "Unzip it and run <code>bash run_gama.sh /path/to/GAMA</code> (Windows: <code>run_gama.bat C:\\path\\to\\GAMA</code>) or open the model in the GAMA window (see README.txt).",
 "Wczytaj tu plik <code>results/summary_….csv</code>.": "Load the <code>results/summary_….csv</code> file here.",
 "Pobierz pakiet (ZIP)": "Download package (ZIP)",
 "Wyniki z GAMA (summary_….csv)": "Results from GAMA (summary_….csv)",
 "Pobierz pakiet i rozpakuj go do jednego folderu (kolejne pakiety do tego samego).": "Download the package and unzip it into one folder (later packages into the same one).",
 "Uruchom GAMA jako serwer: <code>gama-headless.sh -socket 6868</code> w katalogu <code>headless</code> GAMA (Windows: <code>gama-headless.bat -socket 6868</code>).": "Start GAMA as a server: <code>gama-headless.sh -socket 6868</code> in the GAMA <code>headless</code> folder (Windows: <code>gama-headless.bat -socket 6868</code>).",
 "Podaj pełną ścieżkę folderu z pakietem i kliknij „Licz w GAMA”. Przeglądarka może zapytać o zgodę na połączenie z tym komputerem.": "Enter the full path of the package folder and click “Compute in GAMA”. The browser may ask for permission to connect to this computer.",
 "Adres serwera GAMA": "GAMA server address",
 "Folder z pakietem": "Package folder",
 "np. /home/ja/psm_gama": "e.g. /home/me/psm_gama",
 "Licz w GAMA": "Compute in GAMA",
 "GAMA i Python": "GAMA and Python",
 "Ustawienia z zakładki Symulacja na każdym parku z biblioteki, bez animacji, z seedami od 1 do podanej liczby. Domyślnie botów jest 20 na kilometr ścieżki, bo parki mają od 2 do 32 km ścieżek; przy liczbie „z ustawień” gęstość ruchu różni się między parkami.": "The settings from the Simulation tab on every park in the library, without animation, with seeds from 1 to the given number. By default there are 20 bots per kilometre of path, because the parks have 2 to 32 km of paths; with the number “from the settings” the density of walkers differs between parks."
};

// kategorie i etykiety parametrów z psm.GUI_PARAMETERS (po polsku w psm.py)
const I18N_CAT_EN = {
  "Populacja": "Population", "Strefy Halla": "Hall zones", "Psychofizjologia": "Psychophysiology",
  "Awersja do tras": "Route aversion", "Warianty mechaniki": "Mechanism variants", "Nasadzenia": "Planting",
  "Przebieg": "Run", "Park generowany": "Generated park", "Najważniejsze parametry": "Key parameters",
};
const I18N_PARAM_EN = {
  bot_nb: "Number of bots", phantom_nb: "Number of phantoms", phantom_speed_kmh: "Phantom speed (km/h)",
  bot_speed_kmh: "Mean bot speed (km/h)", bot_speed_sd: "SD of bot speed (m/s)",
  hall_multiplier: "Zone multiplier", intimate: "Intimate (m, empty = from multiplier)", personal: "Personal (m)",
  social: "Social (m)", public: "Public (m)",
  adrenaline_threshold: "Fear threshold (adrenaline)", adrenaline_cooldown: "Adrenaline decay",
  cortisol_cooldown: "Cortisol decay", cortisol_gain: "Cortisol gain", initial_level: "Initial level",
  fear_spacing: "Min. spacing of fear markers (m)",
  aversion_strength: "Aversion strength (0 = baseline)", fear_deposit: "Fear deposit", fear_decay: "Fear decay",
  reweight_every: "Re-weight graph every (cycles)",
  bot_graph: "Bot graph (plain = bots do not know the phantom's fear; weighted = as in GAMA)",
  fear_scope: "Fear memory (shared = as in GAMA)",
  fear_target: "Where fear is deposited (edge = segment, junction = whole junction)",
  fear_junction_m: "Junction reach for the deposit (m)",
  fear_deposit_mode: "Fear deposit (cycle = every cycle above threshold, episode = once per episode)",
  planting: "Planting", planting_seed: "Planting seed", bush_area_total: "Total shrub area (m²)",
  bush_form: "Form (clumps / band)", bush_radius: "Clump radius (m)", bush_band_width: "Band width (m)",
  bush_band_length: "Band segment length (m)", bush_junction_share: "Share at junction corners",
  bush_junction_distance: "Setback from junction node (m)", bush_path_offset: "Offset from path axis (m)",
  bush_setback_scope: "Setback from (own = its junction / all = every junction)",
  junction_zone: "Junction zone (m)",
  end_cycle: "End (cycle)", step_min: "Step (min)",
  park_seed: "Park seed", park_width: "Width (m)", park_height: "Height (m)", park_bushes: "Number of shrubs",
};

// opisy parametrów (podpowiedź po najechaniu na etykietę i po kliknięciu „?”): klucz -> [pl, en].
// Wartość domyślną i znak ↻ dopisuje strona. Opisy na podstawie src/psm.py; przy zmianie modelu sprawdź je.
const PARAM_HELP = {
  bot_nb: ["Liczba botów, czyli innych spacerowiczów, których phantom mija na ścieżkach. Więcej botów to więcej bodźców i wyższa adrenalina.",
    "Number of bots, i.e. other walkers the phantom meets on the paths. More bots mean more stimuli and higher adrenaline."],
  phantom_nb: ["Liczba phantomów, czyli agentów, których stres jest mierzony. Każdy ma własną czujność, adrenalinę i kortyzol; wykres pokazuje phantoma 0.",
    "Number of phantoms, i.e. agents whose stress is measured. Each has its own vigilance, adrenaline and cortisol; the chart shows phantom 0."],
  phantom_speed_kmh: ["Prędkość marszu phantoma po sieci ścieżek.", "Walking speed of the phantom on the path network."],
  bot_speed_kmh: ["Średnia prędkość marszu botów.", "Mean walking speed of the bots."],
  bot_speed_sd: ["Rozrzut prędkości botów: odchylenie standardowe (m/s) rozkładu normalnego wokół średniej.",
    "Spread of bot speeds: standard deviation (m/s) of a normal distribution around the mean."],
  hall_multiplier: ["Mnoży bazowe promienie stref Halla (0,45 / 1,2 / 3,6 / 10 m). Przy 4 strefy mają 1,8 / 4,8 / 14,4 / 40 m. Puste pola stref poniżej biorą wartość z mnożnika.",
    "Multiplies Hall's base zone radii (0.45 / 1.2 / 3.6 / 10 m). At 4 the zones are 1.8 / 4.8 / 14.4 / 40 m. Empty zone fields below take their value from the multiplier."],
  intimate: ["Promień strefy intymnej (m). Gdy bot przechodzi do bliższej strefy niż w poprzednim cyklu, czujność phantoma rośnie, tym mocniej, im większy skok. Puste = 0,45 m × mnożnik.",
    "Radius of the intimate zone (m). When a bot moves into a closer zone than in the previous cycle, the phantom's vigilance rises, more so for a bigger jump. Empty = 0.45 m × multiplier."],
  personal: ["Promień strefy osobistej (m). Puste = 1,2 m × mnożnik.", "Radius of the personal zone (m). Empty = 1.2 m × multiplier."],
  social: ["Promień strefy społecznej (m). Puste = 3,6 m × mnożnik.", "Radius of the social zone (m). Empty = 3.6 m × multiplier."],
  public: ["Promień strefy publicznej (m): dalszych botów phantom nie zauważa, podobnie jak botów zasłoniętych przeszkodą. Puste = 10 m × mnożnik.",
    "Radius of the public zone (m): the phantom ignores bots further away and bots hidden behind obstacles. Empty = 10 m × multiplier."],
  adrenaline_threshold: ["Gdy adrenalina phantoma przekroczy ten próg, phantom się boi: zostawia znacznik strachu i odkłada strach na odcinku, na którym stoi.",
    "When the phantom's adrenaline exceeds this threshold it is afraid: it leaves a fear marker and deposits fear on the segment it stands on."],
  adrenaline_cooldown: ["Mnożnik adrenaliny w każdym cyklu, przed dodaniem czujności (0,99 = spadek o 1% na cykl). Bliżej 1 to wolniejsze uspokajanie.",
    "Adrenaline multiplier each cycle, before vigilance is added (0.99 = 1% drop per cycle). Closer to 1 means slower calming down."],
  cortisol_cooldown: ["Mnożnik kortyzolu w każdym cyklu (0,999 = spadek o 0,1% na cykl). Kortyzol reaguje wolniej niż adrenalina.",
    "Cortisol multiplier each cycle (0.999 = 0.1% drop per cycle). Cortisol reacts more slowly than adrenaline."],
  cortisol_gain: ["Jak mocno adrenalina podnosi kortyzol: kortyzol += wzmocnienie × adrenalina / (kortyzol + 1)².",
    "How strongly adrenaline raises cortisol: cortisol += gain × adrenaline / (cortisol + 1)²."],
  initial_level: ["Startowa czujność, adrenalina i kortyzol phantoma.", "Initial vigilance, adrenaline and cortisol of the phantom."],
  fear_spacing: ["Nowy znacznik strachu powstaje tylko wtedy, gdy w tej odległości nie ma innego. Zmienia liczbę znaczników na mapie, nie pamięć strachu na odcinkach.",
    "A new fear marker appears only if there is no other within this distance. It changes the number of markers on the map, not the fear memory on segments."],
  aversion_strength: ["Jak mocno phantom omija odcinki, na których się bał: waga odcinka = długość × (1 + siła × pamięć strachu). 0 = brak awersji (baseline), trasy tylko po długości.",
    "How strongly the phantom avoids segments where it was afraid: segment weight = length × (1 + strength × fear memory). 0 = no aversion (baseline), routes by length only."],
  fear_deposit: ["Ile pamięci strachu dodaje każdy cykl, w którym phantom się boi, na odcinku, na którym stoi.",
    "How much fear memory each fearful cycle adds to the segment the phantom stands on."],
  fear_decay: ["Mnożnik pamięci strachu przy każdym przeliczeniu grafu (0,999 = zanik o 0,1%). Bliżej 1 to dłuższa pamięć.",
    "Fear memory multiplier at each graph update (0.999 = 0.1% decay). Closer to 1 means longer memory."],
  reweight_every: ["Co ile cykli pamięć strachu zanika i wagi grafu są przeliczane. Większa wartość liczy się szybciej, ale trasy reagują później.",
    "How often (in cycles) fear memory decays and graph weights are recomputed. A larger value runs faster, but routes react later."],
  bot_graph: ["plain: boty wybierają trasy tylko po długości i nie znają strachu phantoma. weighted: boty idą po tym samym ważonym grafie co phantom (w GAMA bots_plain_graph = false).",
    "plain: bots choose routes by length only and do not know the phantom's fear. weighted: bots use the same weighted graph as the phantom (GAMA bots_plain_graph = false)."],
  fear_scope: ["shared: pamięć strachu jest wspólna na odcinkach i wszystkie phantomy jej unikają. individual: każdy phantom unika tylko odcinków, na których sam się bał. Przy jednym phantomie wynik jest taki sam.",
    "shared: fear memory is shared on segments and all phantoms avoid it. individual: each phantom avoids only segments where it was afraid itself. With one phantom the result is the same."],
  fear_target: ["edge: strach odkłada się na odcinku, na którym stoi phantom (jak dotąd). junction: także na pozostałych odcinkach najbliższego skrzyżowania, jeśli phantom jest od niego nie dalej niż zasięg poniżej; wtedy phantom omija całe skrzyżowanie, a nie jedno ramię.",
    "edge: fear is deposited on the segment the phantom stands on (as before). junction: also on the other segments of the nearest junction if the phantom is within the reach below; the phantom then avoids the whole junction, not one arm."],
  fear_deposit_mode: ["cycle: depozyt w każdym cyklu z adrenaliną powyżej progu (jak dotąd; kara szybko się nasyca). episode: jeden depozyt na epizod strachu, więc siła awersji β skaluje karę.",
    "cycle: a deposit in every cycle with adrenaline above the threshold (as before; the penalty saturates quickly). episode: one deposit per fear episode, so aversion strength β scales the penalty."],
  planting: ["default: park generowany ma losowe krzewy, a park z pliku lub OSM swoje przeszkody. controlled: krzewy rozmieszczone według parametrów poniżej przy stałej łącznej powierzchni. none: bez przeszkód.",
    "default: the generated park has random shrubs and a file or OSM park keeps its obstacles. controlled: shrubs placed by the parameters below at a constant total area. none: no obstacles."],
  planting_seed: ["Seed losowania nasadzeń sterowanych; ten sam seed daje ten sam układ krzewów.",
    "Seed for controlled planting; the same seed gives the same shrub layout."],
  bush_area_total: ["Łączna powierzchnia krzewów w nasadzeniach sterowanych. Jest stała między wariantami, żeby porównywać tylko rozmieszczenie.",
    "Total shrub area in controlled planting. It is kept constant across variants so that only the layout differs."],
  bush_form: ["clumps: zwarte, okrągłe kępy. band: pasy wzdłuż ścieżek.", "clumps: compact round clumps. band: strips along the paths."],
  bush_radius: ["Promień jednej kępy (forma clumps).", "Radius of one clump (clumps form)."],
  bush_band_width: ["Szerokość pasa krzewów (forma band).", "Width of a shrub strip (band form)."],
  bush_band_length: ["Długość jednego odcinka pasa krzewów (forma band).", "Length of one shrub strip (band form)."],
  bush_junction_share: ["Część powierzchni krzewów w narożnikach skrzyżowań (0 = nic, 1 = całość). Reszta stoi wzdłuż ścieżek poza strefą skrzyżowania.",
    "Share of the shrub area placed at junction corners (0 = none, 1 = all). The rest stands along paths outside the junction zone."],
  bush_junction_distance: ["Odstęp krawędzi krzewu od węzła skrzyżowania. To główna zmienna projektowa: większy odstęp odsłania widok na skrzyżowaniu.",
    "Distance from the shrub edge to the junction node. This is the main design variable: a larger setback opens the view at the junction."],
  bush_path_offset: ["Odstęp krawędzi krzewu od osi ścieżki.", "Distance from the shrub edge to the path centreline."],
  bush_setback_scope: ["own: odstęp liczony od skrzyżowania, przy którym stoi krzew. all: krzew musi być co najmniej tak daleko od każdego skrzyżowania.",
    "own: the setback is measured from the shrub's own junction. all: the shrub must be at least this far from every junction."],
  junction_zone: ["Promień strefy skrzyżowania: krzewy „przy ścieżce” stoją dalej niż tyle od skrzyżowań.",
    "Radius of the junction zone: “along the path” shrubs stand further than this from junctions."],
  end_cycle: ["Cykl, w którym przebieg się kończy i zapisuje summary.csv. 10 000 cykli po 0,3 s to ok. 50 minut spaceru.",
    "Cycle at which the run ends and writes summary.csv. 10,000 cycles of 0.3 s is about 50 minutes of walking."],
  step_min: ["Długość jednego cyklu w minutach (0,005 min = 0,3 s). Od niej zależy droga przebyta w cyklu.",
    "Length of one cycle in minutes (0.005 min = 0.3 s). It sets the distance walked per cycle."],
  park_seed: ["Seed generatora parku; inny seed daje inny układ alejek i krzewów.", "Seed of the park generator; another seed gives another layout of alleys and shrubs."],
  park_width: ["Szerokość parku generowanego.", "Width of the generated park."],
  park_height: ["Wysokość parku generowanego.", "Height of the generated park."],
  park_bushes: ["Liczba krzewów w parku generowanym (przy nasadzeniach default).", "Number of shrubs in the generated park (with default planting)."],
};
