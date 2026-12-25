"""
PSM – Proxemic Stress Model z awersją do tras (port models/Hall_AC_aversion.gaml).

Czysty Python (tylko biblioteka standardowa), uruchamialny lokalnie (CPython)
i w przeglądarce (Pyodide, zob. web/index.html).

Odwzorowane z GAML:
- sieć ścieżek (graf krawędziowy, as_edge_graph) z wagami długość * (1 + aversion_strength * fear_memory),
  przeliczana co reweight_every cykli razem z zanikaniem pamięci strachu (fear_decay);
- boty i phantomy poruszające się goto po ważonym grafie do losowego punktu na losowej ścieżce;
- strefy proksemiczne Halla (intimate/personal/social/public * hall_multiplier) maskowane przeszkodami;
- czujność (vigilance), adrenalina i kortyzol phantoma, próg lęku 11.5, agenci fear,
  odkładanie strachu na odcinku, na którym stoi phantom;
- zapis summary.csv w cyklu end_cycle - 1 i zatrzymanie w end_cycle.

Kolejność kroku jak w GAMA: reflexy globalne (stop, update_aversion, save_results)
-> bot -> phantom (aktualizacja stref, psychofizjologia, ruch).

Różnice względem GAMA (nie da się ich usunąć albo są świadomym uproszczeniem):
- inny generator liczb losowych: wyniki zgadzają się statystycznie, nie liczba w liczbę;
- masked_by liczone jako linia widoczności phantom -> bot (GAMA: wielokąt widoczności z promieni);
- "road closest_to self" to odcinek, na którym phantom właśnie stoi (phantom zawsze jest na sieci);
- odcinek częściowy przy wyznaczaniu trasy ma wagę proporcjonalną do przebytej części krawędzi;
- przy niespójnej sieci agenci są osadzani tylko na największej składowej
  (GAMA zostawiłaby agenta bez trasy w miejscu); parametr largest_component = False wyłącza to;
- GeoJSON/OSM w stopniach jest rzutowany lokalnie na metry (odwzorowanie równoodległościowe).

Uruchomienie:
    python psm.py --test
    python psm.py --run --cycles 10000 --roads Staszica_SHP_sciezki_01.shp --obstacles Staszica_SHP_krzaki_09.shp
    python psm.py --batch --aversion 0,2.5,5 --repeat 5 --cycles 3000
    python psm.py --fetch-osm "Park Staszica" --out ../includes/park_staszica.geojson
"""

import bisect
import csv
import heapq
import io
import json
import math
import os
import random
import struct
import sys
import time

# ---------------------------------------------------------------------------
# Parametry (wartości domyślne = global w Hall_AC_aversion.gaml)
# ---------------------------------------------------------------------------

DEFAULTS = {
    "step_min": 0.005,             # step <- 0.005 #mn (0.3 s)
    "hall_multiplier": 4.0,
    # promienie stref; None = bazowy promień Halla * hall_multiplier
    "intimate": None, "personal": None, "social": None, "public": None,
    "aversion_strength": 5.0,
    "fear_deposit": 1.0,
    "fear_decay": 0.999,
    "reweight_every": 20,
    "end_cycle": 10000,
    "phantom_nb": 1,
    "bot_nb": 80,
    # stałe z ciała modelu, wyciągnięte jako parametry
    "phantom_speed_kmh": 4.0,
    "bot_speed_kmh": 4.0,
    "bot_speed_sd": 0.3,           # gauss(0, 0.3) w m/s
    "adrenaline_threshold": 11.5,
    "fear_spacing": 8.0,           # fear at_distance 8
    "adrenaline_cooldown": 0.99,
    "cortisol_cooldown": 0.999,
    "initial_level": 0.5,          # startowe vigilance / adrenaline / cortisol
    "cortisol_gain": 0.2,          # cortisol + 0.2 * adrenaline / (cortisol + 1)^2
    # tylko port Pythona
    "largest_component": True,
    "park": "generated",           # "generated" albo "file" (sieć podana z zewnątrz)
    "park_seed": 1,
    "park_width": 320.0,
    "park_height": 240.0,
    "park_bushes": 70,
    # --- rozszerzenia (wartości domyślne = zachowanie jak w GAMA) ---
    # graf botów: "weighted" = ten sam ważony graf co phantom (GAML: bots_plain_graph = false), "plain" = same długości
    # (GAML: bots_plain_graph = true, domyślnie)
    "bot_graph": "plain",
    # pamięć strachu: "shared" = na odcinku, wspólna, "individual" = osobna dla każdego phantoma (GAML: individual_fear)
    "fear_scope": "shared",
    # wariant B awersji (decyzja S 20.12.2026; domyślnie jak dotąd). Diagnoza: doktorat/metodyka/morris_psm/
    # MOD-RAP_2026-12-20_r01_awersja-diagnoza.md (stres powstaje na skrzyżowaniu, a kara trafiała w odcinek; depozyt
    # w każdym cyklu nad progiem nasycał karę, więc β > 0 nie miało znaczenia)
    "fear_target": "edge",         # "edge" = depozyt na bieżącym odcinku; "junction" = też na pozostałych odcinkach
                                   # najbliższego skrzyżowania (węzeł stopnia >= 3), gdy phantom jest od niego <= fear_junction_m
    "fear_junction_m": 15.0,       # m [założenie; depozyty leżą w medianie 1,4–3,9 m od skrzyżowania]
    "fear_deposit_mode": "cycle",  # "cycle" = depozyt w każdym cyklu z adrenaliną > progu; "episode" = raz na epizod
                                   # (przy przekroczeniu progu w górę; nowy epizod po spadku poniżej progu)
    # nasadzenia: "default" = park generowany -> losowe krzewy, plik -> przeszkody z pliku;
    # "controlled" = sterowane nasadzenia przy stałej powierzchni; "none" = bez przeszkód
    "planting": "default",
    "planting_seed": 1,
    "bush_area_total": 2500.0,     # m², łączna powierzchnia krzewów (stała między wariantami)
    "bush_form": "clumps",         # "clumps" = zwarte kępy (koła), "band" = pasy wzdłuż ścieżki
    "bush_radius": 4.0,            # m (kępy)
    "bush_band_width": 2.0,        # m (pasy)
    "bush_band_length": 12.0,      # m (pasy, długość jednego odcinka)
    "bush_junction_share": 0.5,    # udział powierzchni w narożnikach skrzyżowań
    "bush_junction_distance": 2.0, # m, odstęp krawędzi krzewu od węzła skrzyżowania
    "bush_path_offset": 1.0,       # m, odstęp krawędzi krzewu od osi ścieżki
    "bush_setback_scope": "own",   # "own": odsunięcie od własnego skrzyżowania; "all": od każdego skrzyżowania
    "junction_zone": 15.0,         # m, krzewy "przy ścieżce" leżą dalej niż tyle od skrzyżowań
    # izowisty (analiza widoczności)
    "isovist_spacing": 5.0,        # m, co ile próbkować ścieżki
    "isovist_rays": 72,
    "isovist_radius": None,        # None = strefa publiczna
    # --- profile wieku, percepcja, ciemność, sezon (gałąź feature/profile-wieku) ---
    # Wszystkie wartości domyślne dają wynik identyczny z wersją v1.0-ufug (bee3774).
    # Z3b/Z12: typy botów. Udziały liczone od wszystkich botów (suma <= 1); reszta to piesi jak dotąd.
    # Losowanie typów osobnym generatorem (seed ^ 0x5EED), więc self.rng i położenia botów się nie zmieniają.
    "bot_older_share": 0.0,        # starsi piesi
    "bot_older_speed_factor": 0.85,  # mnożnik prędkości starszego pieszego (0,8–0,9 × dorosły; notatka 3.1)
    "bot_run_share": 0.0,          # biegacze
    "bot_run_speed_kmh": 10.0,
    "bot_run_speed_sd": 0.5,       # m/s
    "bot_bike_share": 0.0,         # rowerzyści
    "bot_bike_speed_kmh": 16.0,
    "bot_bike_speed_sd": 1.0,      # m/s
    "bike_paths_only": False,      # rowerzyści tylko na ścieżkach z bicycle = yes/designated (albo highway = cycleway)
    # Grupy botów i dzieci (gałąź feature/grupy-dzieci; domyślnie wyłączone = wynik jak dotąd).
    # Piesi (walk, older) dzieleni na jednostki 1–5 osób; lider idzie jak dotąd, reszta w jego miejscu (bez szyku,
    # przy path_space poza siłą społeczną); dzieci-boty dodawane ponad bot_nb. Każdy bot grupy to osobny bodziec
    # (decyzja G-g a). Źródła: doktorat/profile_agentow/grupy_i_dzieci_propozycja_2026-12-02.md
    "bot_group_on": False,
    # udział jednostek 1..5 osób (źródła 12.12, sekcja C3): ok. 24% osób samych (Pérez-Tejera i in. 2018, Barcelona: 21%),
    # dwójki dominują wśród grup (Whyte 1980: 60–71%), jednostki jak Moussaïd i in. 2010 (46/37/10/4/3%);
    # poprzedni wektor "0.34,0.30,0.18,0.12,0.06" jako wariant wrażliwości (grupy domyślnie wyłączone)
    "bot_group_shares": "0.45,0.35,0.10,0.06,0.04",
    "bot_group_speed_penalty": 0.03,   # prędkość grupy = najwolniejszy × (1 - kara × (n - 1)) (Moussaïd 2010)
    "bot_child_share": 0.4,        # udział grup 2+ z dzieckiem (1 dziecko w parze, 1–2 w grupie 3+) [założenie]
    "bot_child_speed_factor": 0.8,  # mnożnik prędkości dziecka (6 lat 1,13 m/s, Rygelová 2023)
    "child_zone_factor": 1.0,      # strefy Halla wobec dziecka × czynnik (przed phantomem); 0,5 = wrażliwość (Fry, Willis 1971)
    # Płeć (gałąź feature/plec; domyślnie wyłączona = wynik jak dotąd). Decyzje P-a..P-g = a (2.12.2026);
    # źródła: doktorat/profile_agentow/plec_propozycja_2026-12-02.md
    "sex_on": False,
    "bot_female_share": 0.5,       # udział kobiet wśród dorosłych botów pieszych [założenie]
    "male_zone_factor": 1.2,       # odległość do bota-mężczyzny / czynnik (od mężczyzny dystans ×1,18–1,26: Ruggiero 2021, Iachini 2014)
    "phantom_sex": "F",            # płeć phantoma: F / M
    "phantom_female_zone_factor": 1.03,  # phantom-kobieta: strefy × czynnik (Sorokowska 2017; czułość 1,6: Iachini 2014)
    "phantom_female_cortisol_gain": 1.0,  # phantom-kobieta: cortisol_gain × (czułość 1,2; kierunek z Grillon 2008)
    "dark_female_factor": 1.0,     # phantom-kobieta, bot w ciemności (poza lampą): strefy × (czułość 1,3) [założenie]
    "speed_factor_female": 0.95,   # prędkość kobiet × (Bohannon, Andrews 2011), phantom i boty walk
    "speed_factor_female_older": 0.90,  # boty older-kobiety ×
    # Z4/Z4b: stożek widzenia phantoma i strefy "za plecami"
    "fov_deg": 360.0,              # kąt stożka widzenia; 360 = jak dotąd (okręgi)
    "rear_factor": 1.0,            # mnożnik promieni stref poza stożkiem (Yu i in. 2020: tył ≈ 0,6 przodu)
    "rear_zones": 4,               # ile stref (od intymnej) istnieje poza stożkiem: 4 = wszystkie, 2 = intymna i osobista, 0 = nic
    "rear_masked": True,           # poza stożkiem też maskowanie przeszkodami (False: słuch przez krzewy)
    # Z4c: kierunek patrzenia (tylko przy fov_deg < 360). Bez tego phantom patrzy zawsze w kierunku ruchu
    # i przy zawróceniu o 180° widzi naraz wszystkich, których miał za plecami.
    "turn_rate_dps": 0.0,          # °/s, maks. szybkość obrotu spojrzenia ku kierunkowi ruchu; 0 = natychmiast (jak ruch)
    "scan_amp_deg": 0.0,           # °, amplituda rozglądania się wokół kierunku spojrzenia; 0 = bez rozglądania
    "scan_period_s": 4.0,          # s, okres rozglądania się (sinusoida, losowa faza dla każdego phantoma)
    # Z4d: pamięć widzianych osób. Bot niewidoczny (poza stożkiem, za przeszkodą, w ciemności) przez memory_s sekund
    # od ostatniego zobaczenia zachowuje ostatnią strefę, więc stres daje tylko wzrost ponad nią. 0 = bez pamięci (jak dotąd).
    "memory_s": 0.0,
    # Z14: przestrzenna ścieżka i siła społeczna 2D (wariant B). Odwzorowanie skilla pedestrian z GAMA 2025.6.4,
    # model "advanced" (Helbing i Molnár 1995 z anizotropią), z tymi samymi wzorami i parametrami, plus twardy rdzeń:
    # ruch, który zbliża ciało do innego na mniej niż szerokość barków, jest odrzucany (brak przenikania).
    # False = ruch po osi ścieżki jak dotąd.
    "path_space": False,
    "path_width_m": 2.5,           # m, szerokość ścieżki bez właściwości width (wolna przestrzeń = bufor osi)
    "shoulder_length": 0.45,       # m, szerokość barków (GAMA shoulder_length)
    "minimal_distance": 0.25,      # m, GAMA minimal_distance
    "sfm_A_ped": 0.16,             # GAMA A_pedestrians_SFM (przykład "advanced")
    "sfm_B_ped": 0.1,              # GAMA B_pedestrians_SFM
    "sfm_relax": 0.5,              # s, GAMA relaxion_SFM
    "sfm_gamma": 0.35,             # GAMA gama_SFM (siła styczna przy ruchu naprzeciw)
    "sfm_lambda": 0.1,             # GAMA lambda_SFM (anizotropia)
    "sfm_k": 200.0,                # GAMA k_SFM (siła ciała)
    "sfm_kappa": 400.0,            # GAMA kappa_SFM (tarcie)
    "ped_consideration_m": 3.0,    # m, GAMA pedestrian_consideration_distance
    "proba_detour": 0.5,           # GAMA proba_detour: szansa przyjęcia ruchu, który oddala od punktu trasy
    "waypoint_tolerance": 1.0,     # m, GAMA tolerance_waypoint
    "hard_core": True,             # brak przenikania (dodatek wobec GAMA, ten sam w GAML)
    # Z5: ciemność z lamp
    # T-g (UF7): cel ruchu = punkt na odcinku z p ∝ długości (wariant wrażliwości); False = każdy odcinek równie
    # prawdopodobny, jak any_location_in(one_of(road)) w GAMA (dotąd)
    "target_by_length": False,
    "dark_on": False,              # True: bot poza kręgiem lampy niewidoczny dalej niż dark_detect_m
    "lamp_radius": 10.0,           # m, promień kręgu światła lampy
    "dark_detect_m": 9.0,          # m, odległość wykrycia osoby w ciemności: mediana fiksacji na pieszych po zmroku 8,9 m
                                   # (Fotios, Yang i Uttley 2015, s. 557, tab. 2); wrażliwość 5–10 m (przed 12.12: 5 m)
    # Z6: sezon
    "season": "summer",            # "winter": krzewy liściaste nie zasłaniają
    "bush_evergreen_share": 1.0,   # zimą: udział zasłaniających przeszkód bez właściwości leaf_cycle
    # Z15: uspokajająca obecność innych ("szczepienie", S 12.12.2026). Spokojni widoczni ludzie w dalszych strefach
    # (publicznej i społecznej, którzy się nie zbliżają) zmniejszają przyrost czujności od zbliżeń.
    # Kształt domyślny "saturation" (nasycenie, S 12.12.2026, LIT-NOT r01 sekcja C pkt 4): efekt rośnie z liczbą osób
    # i się wypłaszcza; przy tłoku nie maleje (tłok i tak podnosi stres zbliżeniami). Źródła kierunku i kształtu:
    # Lis & Zalewska 2024 (więcej ludzi w parku = większe poczucie bezpieczeństwa), Nasar & Jones 1997 (lęk przy braku
    # innych osób), Mak & Jim 2018 (zwykli inni użytkownicy obniżają lęk; tłok go nie podnosi), Jorgensen i in. 2013
    # (ludzie na scenie obniżają lęk). "inverted_u" (odwrócone U, maksimum przy company_opt; Arnberger i in. 2017,
    # Whyte 1980) zostaje tylko jako wariant wrażliwości. Wartości liczbowe to założenie [Z] do kalibracji (Z9, Z2 2027).
    "company_on": False,           # False = jak dotąd
    "company_strength": 0.3,       # maks. względne zmniejszenie czujności (0–1)
    "company_opt": 5.0,            # [Z] saturation: liczba osób, przy której efekt osiąga ok. 2/3 maksimum;
                                   #     inverted_u: liczba osób z maksimum efektu
    "company_shape": "saturation", # "saturation" | "inverted_u" (wrażliwość)
    # Moduł 5c, decyzja W-k a (S, 4.12.2026): PSM nie ma rotacji odwiedzających; liczba botów w scenariuszu =
    # pula × oczekiwany udział w parku z tego samego wzoru co SIPD (5b/5c) dla danej godziny, miesiąca, dnia i pogody:
    # s_g = min(1, share × S(m) × H_g(h) × G_g(dzień, h) × W_g(Ta) × W_stay,g(Ta) × D_g(h)), g = zwykli / starsi.
    # "fixed" = bot_nb jak dotąd. Źródła wartości: jak w SIPD (doktorat/profile_agentow/szurlej_decyzja_o_wyjsciu_2026-12-02.md).
    "bot_count_mode": "fixed",     # "fixed" | "visit" | "population"
    # "population" (uwaga S 4.12: pula = mieszkańcy w izochronie 15 min, część przejmują inne parki): obecni o godzinie h
    # = Σ_g mieszkańcy_g × visit_catchment_share × p_dnia,g × S(m)/średnia S × F_g(h) / Σ_okna 6–22 F_g × pobyt [h],
    # F = H × G × D (D z normalizacją), pobyt skracany upałem (W_stay); boty 1:1 (stres zależy od rzeczywistej gęstości)
    "visit_population": 0,         # mieszkańcy < 65 lat w izochronie sieciowej 1200 m (0 = z visit_park)
    "visit_population_older": 0,   # mieszkańcy 65+ w izochronie 900 m (spis 2021; 0 = z visit_park)
    "visit_catchment_share": -1.0,  # udział mieszkańców chodzących do TEGO parku (model Huffa); −1 = wg visit_park
                                    # (osobno < 65 i 65+, VISIT_CATCHMENT_PARK), a bez parku 1 (bez konkurencji)
    "visit_rate_day_regular": 0.135,  # GUS BCL 2023: na spacerze danego dnia 20–59 lat (12–14%)
    "visit_rate_day_older": 0.254,    # 65+
    "visit_stay_min": 60.0,        # średni pobyt w parku (min): Ma, Brindley i Lange 2024; wrażliwość 30–90 (przed 12.12: 25)
    "visit_pool": 400,             # pula potencjalnych odwiedzających (osoby) [założenie]
    "visit_present_share": 0.25,   # udział puli w parku przy wszystkich mnożnikach = 1 (SIPD bank_present_share)
    "visit_hour": 10.0,            # godzina scenariusza (czas lokalny)
    "visit_month": 7,
    "visit_weekday": 2,            # 0 = poniedziałek; 5, 6 = dzień wolny
    "visit_older_pool_share": 0.2,  # udział starszych w puli (gdy visit_park pusty)
    "visit_park": "",              # W-r: udział starszych wg parku (staszica / poludniowy / grabiszynski / szczytnicki / zachodni)
    "visit_month_factors": [0.4, 0.45, 0.7, 0.95, 1.05, 1.0, 1.0, 1.0, 0.9, 0.75, 0.5, 0.4],
    "visit_hour_factors": [0.0, 0.0, 0.0, 0.0, 0.0, 0.05, 0.2, 0.4, 0.6, 0.8, 1.0, 0.9,
                           0.7, 0.7, 0.8, 0.9, 1.0, 1.0, 0.9, 0.7, 0.5, 0.3, 0.1, 0.0],
    "visit_hour_factors_older": [0.0, 0.0, 0.0, 0.0, 0.0, 0.05, 0.3, 0.6, 0.9, 1.0, 1.0, 0.9,
                                 0.6, 0.5, 0.6, 0.7, 0.7, 0.6, 0.5, 0.3, 0.15, 0.05, 0.0, 0.0],
    "visit_avail_on": True,        # W-f: dorośli w dni robocze 8–16 h × 0,4 (GUS BCL 2023, tabl. 2: ≈ 0,42; jak SIPD)
    "visit_avail_adult_workday": [1.0] * 8 + [0.4] * 8 + [1.0] * 8,
    # pogoda (gdy podane obie temperatury): f(Ta) / f(Ta dnia typowego), f = (1 − cold·max(0, 20 − Ta)) ×
    # (1 − heat·max(0, Ta − 25)); cold 0,016/°C (Klimek i in. 2022), heat 0,03 / starsi 0,06 [założenie]
    "visit_t_air": None,
    "visit_t_typ": None,
    "visit_cold_slope": 0.016,
    "visit_heat_t": 25.0,
    "visit_heat_slope": 0.03,
    "visit_heat_slope_older": 0.06,
    "visit_stay_heat_on": True,    # W-i (S): upał skraca cały pobyt, więc i obecność (W_stay, dolna granica 0,3)
    "visit_stay_heat_slope": 0.03,
    "visit_stay_heat_slope_older": 0.06,
    "visit_dark_on": False,        # W-m, W-n: ciemność d = 0,62 w zmierzchu, normalizacja w obrębie dnia 6–22
    "visit_dark_d": 0.62,
    # Moduł 9 (decyzje H, P, R wg rekomendacji, S 4.12.2026; jak SIPD feature/srodowisko): hałas, powietrze, atraktory.
    # Dane: właściwości linii ścieżek noise_db (LDWN mapy 2022, suma źródeł) i att_stop_n (atraktory ≤ 10 m od odcinka)
    # z SIPD web/env_prep.py.
    "noise_on": False,
    "noise_default_db": 50.0,      # odcinek bez wartości (poniżej progu mapy 55 dB)
    "noise_l0": 55.0,              # N1: próg „cichego obszaru” (dB)
    "noise_beta_path": 0.05,       # N1: waga odcinka (trasa phantoma i botów) × exp(β·max(0, L − L0)), jak logit SIPD
    "noise_bots_avoid": True,      # N1 dla botów (S 6.12: domyślnie tak; false = tylko phantom, wrażliwość)
    "noise_recovery_on": True,     # N2: zanik adrenaliny i kortyzolu × r(L) (Alvarsson i in. 2010)
    "noise_r_lo": 50.0,            # r = 1 do noise_r_lo dB, liniowo do noise_r_min przy noise_r_hi dB, dalej stałe
    "noise_r_hi": 80.0,
    "noise_r_min": 0.63,
    "att_stop_on": False,          # R3 (R-d a, tylko wrażliwość): krótki postój botów i phantoma przy atraktorze
    "att_stop_p": 0.1,             # p postoju na atraktor przy wejściu na odcinek: 1 − (1 − p)^n
    "att_stop_min_s": 30.0,
    "att_stop_max_s": 60.0,
    "visit_air_on": False,         # A1 (P-a c, tylko wrażliwość): liczba botów (visit / population) × mnożnik powietrza
    "visit_air_file": "",          # air_hourly.csv (month, hour, air_mult) z SIPD env_prep.py (GIOŚ, P-b a)
    "visit_air_mode": "table",     # "table" = typowy dzień miesiąca; "class" = cały dzień w klasie visit_air_class
    "visit_air_class": 4,          # PIJP 0 bardzo dobry … 5 bardzo zły
    "visit_air_mullan": [1.0, 1.0, 0.94, 0.90, 0.78, 0.62],   # mnożnik wg klasy (Mullan; przypisanie S)
    # T5 (R1 przeglądu ABM 7.12; jak SIPD Moduł 4b): koszt trasy w słońcu (Melnikov i in. 2022, Sci Rep 12:2441).
    # Waga odcinka × (1 + (β − 1) · s), s = 1 − (1 − ρ) · cień odcinka (pole shade linii ścieżek; season = winter:
    # shade_leafless). β = 1 -> bez zmian. Scenariusz PSM to jedna godzina dnia: słońce przyjęte jako obecne.
    "route_sun_on": False,
    "route_sun_beta": 1.0,         # β słońca (Singapur 1,16); PR-b a: do kalibracji z Z8
    "route_sun_tree_rho": 0.5,     # ρ: odcinek w cieniu drzewa liczy się jak (1 − ρ) słońca (Melnikov i in. 2022, E[ρ] = 0,5)
    "route_sun_bots": True,        # boty też (jak noise_bots_avoid); false = tylko phantom
    "path_shade_default": 0.0,     # cień odcinka bez danych
    # R5 (S 7.12.2026; Picascia i Mitchell 2022): tolerancja składu odwiedzających, równowaga długookresowa reguły SIPD.
    # W SIPD osoba wrażliwa po wizycie z udziałem „innych” > t_i obniża skłonność ×(1 − a) aż do m_min, a po wizycie
    # w tolerancji wraca do 1. Po wielu dniach osoby z t_i < s mają m = m_min, pozostałe m = 1, więc liczba obecnych
    # z grupy g × M_g = 1 − Φ((s_g − mu) / sd)·(1 − m_min), gdzie s_g = udział innych grup wśród obecnych; punkt stały
    # liczony iteracyjnie (s zależy od M). Tylko tryby visit / population; grupy: regular (< 65) i older (65+).
    "visit_social_on": False,
    "visit_social_groups": ["older"],
    "visit_social_tol_mu": 0.5,
    "visit_social_tol_sd": 0.05,
    "visit_social_m_min": 0.05,
    # Ruch z pliku (decyzja S 24.12.2026: wspólny ruch ludzi SIPD i PSM). Położenia osób w parku pochodzą z zapisu innego
    # modelu (web/tracks_from_sipd.py), PSM liczy na nich tylko stres; żadna reguła stresu się nie zmienia.
    "track_on": False,             # False = boty z reguł PSM, jak dotąd
    "track_file": "",              # zapis położeń (format: class Tracks)
    "track_observers": "file",     # "file": phantomy to osoby z zapisu; "model": phantomy chodzą po swojemu wśród osób z zapisu
}
# Moduł 5c (W-r): udział starszych wśród spacerowiczów wg parku (spis 2021 + GUS BCL 2023;
# skrypt doktorat/profile_agentow/wejscia_5c_wdrozenie/tabele_wejsciowe_5c.py), te same liczby co w SIPD
VISIT_POP_PARK = {"staszica": (27415, 3716), "poludniowy": (23056, 4483), "grabiszynski": (14836, 2899),
                  "szczytnicki": (22063, 4827), "zachodni": (24459, 6813)}   # (< 65 w 1200 m, 65+ w 900 m), tamże
# W-t a (S, 4.12.2026): udział spacerowiczów z izochrony, którzy wybierają TEN park (model Huffa, 164 parki publiczne
# ≥ 0,5 ha, α 1, β 2, d ≥ 100 m; doktorat/profile_agentow/pula_odwiedzajacych/huff_udzialy.py): (< 65 w 1200 m, 65+ w 900 m)
VISIT_CATCHMENT_PARK = {"staszica": (0.326, 0.507), "poludniowy": (0.488, 0.706), "grabiszynski": (0.660, 0.740),
                        "szczytnicki": (0.730, 0.801), "zachodni": (0.657, 0.705)}
VISIT_OLDER_SHARE_PARK = {"staszica": 0.290, "poludniowy": 0.362, "grabiszynski": 0.365, "szczytnicki": 0.378,
                          "zachodni": 0.413}
# Wrocław, 15. dzień miesiąca, czas lokalny (NOAA): świt cywilny, wschód, zachód, zmierzch cywilny
VISIT_SUN_15 = [(7.188, 7.825, 16.192, 16.829), (6.54, 7.112, 17.092, 17.665), (5.589, 6.138, 17.912, 18.461),
                (5.397, 5.98, 19.757, 20.34), (4.366, 5.044, 20.554, 21.232), (3.823, 4.6, 21.13, 21.907),
                (4.148, 4.884, 21.038, 21.774), (4.999, 5.621, 20.271, 20.892), (5.865, 6.421, 19.153, 19.71),
                (6.666, 7.222, 18.028, 18.583), (6.517, 7.125, 16.1, 16.707), (7.151, 7.812, 15.753, 16.414)]


def _visit_dark(t, d, month):
    dw, sr, ss, dk = VISIT_SUN_15[(int(month) - 1) % 12]
    if sr <= t <= ss:
        return 1.0
    if ss < t < dk:
        return 1.0 - (1.0 - d) * (t - ss) / (dk - ss)
    if dw < t < sr:
        return d + (1.0 - d) * (t - dw) / (sr - dw)
    return d


def _phi(x):
    """Dystrybuanta N(0, 1) przez erf Abramowitza i Steguna 7.1.26 (błąd < 1,5e-7; ten sam wzór w GAML)."""
    z = abs(x) / math.sqrt(2.0)
    t = 1.0 / (1.0 + 0.3275911 * z)
    erf = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t \
        * math.exp(-z * z)
    return 0.5 * (1.0 + (erf if x >= 0 else -erf))


def _visit_social(p, e_reg, e_old):
    """R5: mnożniki (M_regular, M_older) obecnych w równowadze reguły tolerancji (1, 1 przy wyłączonym)."""
    if not p["visit_social_on"]:
        return 1.0, 1.0
    groups = list(p["visit_social_groups"])
    if not groups or any(g not in ("regular", "older") for g in groups):
        raise ValueError("visit_social_groups: regular / older")
    mu, sd, mmin = float(p["visit_social_tol_mu"]), float(p["visit_social_tol_sd"]), float(p["visit_social_m_min"])
    if sd < 0 or not 0.0 < mmin <= 1.0:
        raise ValueError("R5: visit_social_tol_sd >= 0, visit_social_m_min w (0, 1]")

    def over(sh):                                # udział osób z t_i < sh
        if sd == 0:
            return 1.0 if sh > mu else 0.0
        return _phi((sh - mu) / sd)
    mr = mo = 1.0
    for _ in range(500):
        tot = e_reg * mr + e_old * mo
        if tot <= 0:
            break
        nr = 1.0 - over(e_old * mo / tot) * (1.0 - mmin) if "regular" in groups else 1.0
        no = 1.0 - over(e_reg * mr / tot) * (1.0 - mmin) if "older" in groups else 1.0
        if abs(nr - mr) < 1e-12 and abs(no - mo) < 1e-12:
            break
        mr, mo = nr, no
    return mr, mo


def _visit_air(p, month, h):
    """Moduł 9, A1: mnożnik liczby botów od jakości powietrza (tylko wrażliwość; 1 przy visit_air_on = false)."""
    if not p["visit_air_on"]:
        return 1.0
    if p["visit_air_mode"] == "class":
        k = int(p["visit_air_class"])
        if not 0 <= k < len(p["visit_air_mullan"]):
            raise ValueError("visit_air_class: 0–%d" % (len(p["visit_air_mullan"]) - 1))
        return float(p["visit_air_mullan"][k])
    if p["visit_air_mode"] != "table":
        raise ValueError("visit_air_mode: table / class, nie %s" % p["visit_air_mode"])
    if not p["visit_air_file"]:
        raise ValueError("visit_air_mode = table wymaga visit_air_file (air_hourly.csv)")
    with open(p["visit_air_file"], encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if int(r["month"]) == int(month) and int(r["hour"]) == int(h):
                return float(r["air_mult"])
    raise ValueError("%s: brak miesiąca %s, godziny %s" % (p["visit_air_file"], month, h))


def visit_counts(p):
    """W-k: liczba botów (zwykli + starsi) z puli i oczekiwanego udziału w parku o godzinie visit_hour.
    Zwraca słownik: n, n_regular, n_older, share_regular, share_older, older_pool_share."""
    if p["bot_count_mode"] not in ("fixed", "visit", "population"):
        raise ValueError("bot_count_mode: fixed / visit / population, nie %s" % p["bot_count_mode"])
    for k in ("visit_rate_day_regular", "visit_rate_day_older"):
        if not 0.0 <= float(p[k]) <= 1.0:
            raise ValueError("%s w [0, 1]" % k)
    if not (float(p["visit_catchment_share"]) == -1.0 or 0.0 <= float(p["visit_catchment_share"]) <= 1.0):
        raise ValueError("visit_catchment_share: −1 albo [0, 1]")
    if float(p["visit_stay_min"]) <= 0 or int(p["visit_population"]) < 0 or int(p["visit_population_older"]) < 0:
        raise ValueError("visit_stay_min > 0, visit_population(_older) >= 0")
    for k, n in (("visit_month_factors", 12), ("visit_hour_factors", 24), ("visit_hour_factors_older", 24),
                 ("visit_avail_adult_workday", 24)):
        if len(p[k]) != n or any(x < 0 for x in p[k]):
            raise ValueError("%s: %d nieujemnych wartości" % (k, n))
    if not (0.0 < float(p["visit_present_share"]) <= 1.0) or int(p["visit_pool"]) < 0:
        raise ValueError("visit_present_share w (0, 1], visit_pool >= 0")
    if not (0.0 < float(p["visit_dark_d"]) <= 1.0):
        raise ValueError("visit_dark_d w (0, 1]")
    park = str(p["visit_park"] or "").lower()
    if park and park not in VISIT_OLDER_SHARE_PARK:
        raise ValueError("visit_park: %s, nie %s" % (" / ".join(VISIT_OLDER_SHARE_PARK), park))
    old_sh = VISIT_OLDER_SHARE_PARK[park] if park else float(p["visit_older_pool_share"])
    if not 0.0 <= old_sh <= 1.0:
        raise ValueError("visit_older_pool_share w [0, 1]")
    t = float(p["visit_hour"]) % 24.0
    h = int(t)
    month = int(p["visit_month"])
    workday = int(p["visit_weekday"]) % 7 < 5
    ta, tt = p["visit_t_air"], p["visit_t_typ"]
    ta, tt = (None if ta in (None, "") else ta), (None if tt in (None, "") else tt)

    def avail(older, hh):
        return p["visit_avail_adult_workday"][hh] if (p["visit_avail_on"] and workday and not older) else 1.0

    air = _visit_air(p, month, h)

    def share(older, population=False):
        hours = p["visit_hour_factors_older"] if older else p["visit_hour_factors"]
        mf = p["visit_month_factors"]
        f = mf[(month - 1) % 12] * hours[h] * avail(older, h)
        if population:                           # wejścia dnia rozłożone na godziny okna 6–22, sezon względem średniej
            f = mf[(month - 1) % 12] / (sum(mf) / 12.0) * hours[h] * avail(older, h)
            den = sum(hours[int(6.0 + (j + 0.5) / 4.0)] * avail(older, int(6.0 + (j + 0.5) / 4.0)) for j in range(64)) / 4.0
            f = f / den if den > 0 else 0.0
        if ta is not None and tt is not None:
            heat = float(p["visit_heat_slope_older"] if older else p["visit_heat_slope"])
            w = lambda x: (max(0.05, 1.0 - float(p["visit_cold_slope"]) * max(0.0, 20.0 - x))
                           * max(0.05, 1.0 - heat * max(0.0, x - float(p["visit_heat_t"]))))
            f *= w(float(ta)) / w(float(tt))
            if p["visit_stay_heat_on"]:
                ks = float(p["visit_stay_heat_slope_older"] if older else p["visit_stay_heat_slope"])
                ws = lambda x: max(0.3, 1.0 - ks * max(0.0, x - float(p["visit_heat_t"])))
                f *= ws(float(ta)) / ws(float(tt))
        if p["visit_dark_on"]:                   # D(t) × normalizacja w obrębie okna 6–22 (kwadranse)
            d = float(p["visit_dark_d"])
            qs = [6.0 + (j + 0.5) / 4.0 for j in range(64)]
            a = sum(hours[int(x)] * avail(older, int(x)) for x in qs)
            b = sum(hours[int(x)] * avail(older, int(x)) * _visit_dark(x, d, month) for x in qs)
            f *= _visit_dark(t, d, month) * (a / b if b > 0 else 1.0)
        f *= air                                 # Moduł 9, A1: powietrze (1 przy visit_air_on = false)
        if population:                           # obecni = wejścia na godzinę × pobyt (h)
            return f * float(p["visit_stay_min"]) / 60.0
        return min(1.0, float(p["visit_present_share"]) * f)

    if p["bot_count_mode"] == "population":
        pop, pop_old = int(p["visit_population"]), int(p["visit_population_older"])
        if park and pop == 0 and pop_old == 0:
            pop, pop_old = VISIT_POP_PARK[park]
        c = c_old = float(p["visit_catchment_share"])
        if c < 0:                                # W-t a: udział Huffa wg parku (osobno < 65 i 65+)
            c, c_old = VISIT_CATCHMENT_PARK[park] if park else (1.0, 1.0)
        e_reg = pop * c * float(p["visit_rate_day_regular"]) * share(False, True)
        e_old = pop_old * c_old * float(p["visit_rate_day_older"]) * share(True, True)
        if p["visit_social_on"]:                 # R5: równowaga tolerancji składu
            mr, mo = _visit_social(p, e_reg, e_old)
            e_reg, e_old = e_reg * mr, e_old * mo
        n_reg, n_old = int(math.floor(e_reg + 0.5)), int(math.floor(e_old + 0.5))
        return {"n": n_reg + n_old, "n_regular": n_reg, "n_older": n_old, "share_regular": e_reg / max(1, pop),
                "share_older": e_old / max(1, pop_old), "older_pool_share": pop_old / max(1, pop + pop_old)}
    pool = int(p["visit_pool"])
    s_reg, s_old = share(False), share(True)
    if p["visit_social_on"]:                     # R5: równowaga tolerancji składu
        mr, mo = _visit_social(p, pool * (1.0 - old_sh) * s_reg, pool * old_sh * s_old)
        s_reg, s_old = s_reg * mr, s_old * mo
    n_old = int(math.floor(pool * old_sh * s_old + 0.5))         # zaokrąglenie połówek w górę (jak round w GAML)
    n_reg = int(math.floor(pool * (1.0 - old_sh) * s_reg + 0.5))
    return {"n": n_reg + n_old, "n_regular": n_reg, "n_older": n_old, "share_regular": s_reg,
            "share_older": s_old, "older_pool_share": old_sh}

CHOICES = {
    "track_observers": ["file", "model"],
    "bot_graph": ["weighted", "plain"],
    "fear_scope": ["shared", "individual"],
    "fear_target": ["edge", "junction"],
    "fear_deposit_mode": ["cycle", "episode"],
    "planting": ["default", "controlled", "none"],
    "bush_form": ["clumps", "band"],
    "bush_setback_scope": ["own", "all"],
    "season": ["summer", "winter"],
    "company_shape": ["saturation", "inverted_u"],
    "bot_count_mode": ["fixed", "visit", "population"],
    "visit_air_mode": ["table", "class"],
}

HALL_BASE = {"intimate": 0.45, "personal": 1.2, "social": 3.6, "public": 10.0}

GUI_PARAMETERS = [
    ("Populacja", [
        ("bot_nb", "Liczba botów"),
        ("phantom_nb", "Liczba phantomów"),
        ("phantom_speed_kmh", "Prędkość phantoma (km/h)"),
        ("bot_speed_kmh", "Średnia prędkość botów (km/h)"),
        ("bot_speed_sd", "Odch. std. prędkości botów (m/s)"),
    ]),
    ("Strefy Halla", [
        ("hall_multiplier", "Mnożnik stref"),
        ("intimate", "Intymna (m, puste = z mnożnika)"),
        ("personal", "Osobista (m)"),
        ("social", "Społeczna (m)"),
        ("public", "Publiczna (m)"),
    ]),
    ("Psychofizjologia", [
        ("adrenaline_threshold", "Próg lęku (adrenalina)"),
        ("adrenaline_cooldown", "Wygaszanie adrenaliny"),
        ("cortisol_cooldown", "Wygaszanie kortyzolu"),
        ("cortisol_gain", "Wzmocnienie kortyzolu"),
        ("initial_level", "Poziom startowy"),
        ("fear_spacing", "Min. odstęp znaczników strachu (m)"),
    ]),
    ("Awersja do tras", [
        ("aversion_strength", "Siła awersji (0 = baseline)"),
        ("fear_deposit", "Depozyt strachu"),
        ("fear_decay", "Zanikanie strachu"),
        ("reweight_every", "Przeliczanie grafu co (cykli)"),
    ]),
    ("Warianty mechaniki", [
        ("bot_graph", "Graf botów (plain = boty nie znają strachu phantoma; weighted = boty na grafie phantoma)"),
        ("fear_scope", "Pamięć strachu (shared = wspólna, individual = osobna)"),
        ("fear_target", "Gdzie odkładać strach (edge = odcinek, junction = całe skrzyżowanie)"),
        ("fear_junction_m", "Zasięg skrzyżowania dla depozytu (m)"),
        ("fear_deposit_mode", "Depozyt strachu (cycle = co cykl nad progiem, episode = raz na epizod)"),
    ]),
    ("Nasadzenia", [
        ("planting", "Nasadzenia"),
        ("planting_seed", "Seed nasadzeń"),
        ("bush_area_total", "Łączna powierzchnia krzewów (m²)"),
        ("bush_form", "Forma (kępy / pas)"),
        ("bush_radius", "Promień kępy (m)"),
        ("bush_band_width", "Szerokość pasa (m)"),
        ("bush_band_length", "Długość odcinka pasa (m)"),
        ("bush_junction_share", "Udział w narożnikach skrzyżowań"),
        ("bush_junction_distance", "Odstęp od węzła skrzyżowania (m)"),
        ("bush_path_offset", "Odstęp od osi ścieżki (m)"),
        ("bush_setback_scope", "Odsunięcie od (own = swojego / all = każdego skrzyżowania)"),
        ("junction_zone", "Strefa skrzyżowania (m)"),
    ]),
    ("Typy botów (profile)", [
        ("bot_older_share", "Udział starszych pieszych"),
        ("bot_older_speed_factor", "Mnożnik prędkości starszych"),
        ("bot_run_share", "Udział biegaczy"),
        ("bot_run_speed_kmh", "Prędkość biegaczy (km/h)"),
        ("bot_run_speed_sd", "Odch. std. prędkości biegaczy (m/s)"),
        ("bot_bike_share", "Udział rowerzystów"),
        ("bot_bike_speed_kmh", "Prędkość rowerzystów (km/h)"),
        ("bot_bike_speed_sd", "Odch. std. prędkości rowerzystów (m/s)"),
        ("bike_paths_only", "Rowerzyści tylko na drogach rowerowych"),
    ]),
    ("Grupy i dzieci", [
        ("bot_group_on", "Grupy botów i dzieci"),
        ("bot_group_shares", "Udział jednostek 1–5 osób"),
        ("bot_group_speed_penalty", "Spadek prędkości na osobę w grupie"),
        ("bot_child_share", "Udział grup z dzieckiem (wśród 2+)"),
        ("bot_child_speed_factor", "Mnożnik prędkości dziecka"),
        ("child_zone_factor", "Strefy wobec dziecka × czynnik"),
    ]),
    ("Płeć", [
        ("sex_on", "Płeć botów i phantoma"),
        ("bot_female_share", "Udział kobiet wśród botów"),
        ("male_zone_factor", "Strefy wobec mężczyzny × czynnik"),
        ("phantom_sex", "Płeć phantoma (F / M)"),
        ("phantom_female_zone_factor", "Phantom-kobieta: strefy × czynnik"),
        ("phantom_female_cortisol_gain", "Phantom-kobieta: kortyzol × czynnik"),
        ("dark_female_factor", "Phantom-kobieta: strefy w ciemności × czynnik"),
        ("speed_factor_female", "Mnożnik prędkości – kobiety"),
        ("speed_factor_female_older", "Mnożnik prędkości – starsze kobiety"),
    ]),
    ("Percepcja phantoma", [
        ("fov_deg", "Kąt stożka widzenia (°; 360 = okręgi)"),
        ("rear_factor", "Mnożnik stref za plecami"),
        ("rear_zones", "Strefy za plecami (od intymnej; 4 = wszystkie)"),
        ("rear_masked", "Za plecami maskowanie przeszkodami"),
        ("turn_rate_dps", "Szybkość obrotu spojrzenia (°/s; 0 = natychmiast)"),
        ("scan_amp_deg", "Rozglądanie się: amplituda (°; 0 = brak)"),
        ("scan_period_s", "Rozglądanie się: okres (s)"),
        ("memory_s", "Pamięć widzianych osób (s; 0 = brak)"),
    ]),
    ("Obecność innych (Z15)", [
        ("company_on", "Uspokajająca obecność innych"),
        ("company_strength", "Maks. zmniejszenie czujności (0–1)"),
        ("company_opt", "Liczba osób z ok. 2/3 efektu (U: z maksimum)"),
        ("company_shape", "Kształt efektu obecności innych"),
    ]),
    ("Przestrzeń ścieżki (siła społeczna)", [
        ("path_space", "Ruch 2D w obrysie ścieżek (siła społeczna)"),
        ("path_width_m", "Szerokość ścieżki (m, bez width)"),
        ("shoulder_length", "Szerokość barków (m)"),
        ("minimal_distance", "Minimalny odstęp (m)"),
        ("sfm_A_ped", "SFM: A (piesi)"),
        ("sfm_B_ped", "SFM: B (piesi, m)"),
        ("sfm_relax", "SFM: czas relaksacji (s)"),
        ("sfm_gamma", "SFM: gamma (styczna)"),
        ("sfm_lambda", "SFM: lambda (anizotropia)"),
        ("ped_consideration_m", "Zasięg uwzględniania innych (m)"),
        ("proba_detour", "Szansa objazdu"),
        ("waypoint_tolerance", "Tolerancja punktu trasy (m)"),
        ("hard_core", "Brak przenikania (twardy rdzeń)"),
    ]),
    ("Liczba botów z wzoru odwiedzin (5c, W-k)", [
        ("bot_count_mode", "Liczba botów: fixed / visit"),
        ("visit_pool", "Pula odwiedzających (visit)"),
        ("visit_population", "Mieszkańcy < 65 w 1200 m (population)"),
        ("visit_population_older", "Mieszkańcy 65+ w 900 m (population)"),
        ("visit_catchment_share", "Udział mieszkańców chodzących do tego parku (−1 = Huff wg parku)"),
        ("visit_rate_day_regular", "Spacer na dzień – < 65"),
        ("visit_rate_day_older", "Spacer na dzień – 65+"),
        ("visit_stay_min", "Średni pobyt w parku (min)"),
        ("visit_present_share", "Udział puli w parku (mnożniki = 1)"),
        ("visit_hour", "Godzina scenariusza"),
        ("visit_month", "Miesiąc"),
        ("visit_weekday", "Dzień tygodnia (0 = pon.)"),
        ("visit_park", "Park (udział starszych)"),
        ("visit_older_pool_share", "Udział starszych w puli (bez parku)"),
        ("visit_t_air", "Ta scenariusza (°C, puste = bez pogody)"),
        ("visit_t_typ", "Ta dnia typowego (°C)"),
        ("visit_avail_on", "Dostępność w dni robocze"),
        ("visit_stay_heat_on", "Upał skraca pobyt"),
        ("visit_dark_on", "Ciemność"),
        ("visit_social_on", "R5: tolerancja składu odwiedzających"),
        ("visit_social_tol_mu", "R5: średnia tolerancja t"),
        ("visit_air_on", "Powietrze (wrażliwość)"),
        ("visit_air_file", "Plik powietrza (air_hourly.csv)"),
        ("visit_air_mode", "Powietrze: table / class"),
        ("visit_air_class", "Klasa PIJP dnia (class)"),
    ]),
    ("Hałas i atraktory (Moduł 9)", [
        ("noise_on", "Hałas (mapa akustyczna 2022)"),
        ("noise_l0", "Próg hałasu L0 (dB)"),
        ("noise_beta_path", "β hałasu – trasa"),
        ("noise_bots_avoid", "Boty też omijają hałas"),
        ("noise_recovery_on", "Hałas spowalnia zanik stresu r(L)"),
        ("noise_r_min", "r przy 80 dB"),
        ("att_stop_on", "Krótki postój przy atraktorze"),
        ("att_stop_p", "p postoju na atraktor"),
        ("route_sun_on", "T5: koszt trasy w słońcu"),
        ("route_sun_beta", "T5: β słońca"),
        ("route_sun_tree_rho", "T5: ρ cienia drzewa"),
        ("route_sun_bots", "T5: boty też omijają słońce"),
        ("path_shade_default", "T5: cień odcinka bez danych"),
    ]),
    ("Ciemność i sezon", [
        ("dark_on", "Ciemność (widać tylko w kręgu lamp)"),
        ("lamp_radius", "Promień kręgu lampy (m)"),
        ("dark_detect_m", "Wykrycie w ciemności (m)"),
        ("target_by_length", "T-g: cel ważony długością odcinka"),
        ("season", "Sezon (winter = krzewy liściaste nie zasłaniają)"),
        ("bush_evergreen_share", "Zimą udział zasłaniających (bez leaf_cycle)"),
    ]),
    ("Przebieg", [
        ("end_cycle", "Koniec (cykl)"),
        ("step_min", "Krok (min)"),
    ]),
    ("Park generowany", [
        ("park_seed", "Seed parku"),
        ("park_width", "Szerokość (m)"),
        ("park_height", "Wysokość (m)"),
        ("park_bushes", "Liczba krzewów"),
    ]),
]

# parametry, których zmiana wymaga ponownej inicjalizacji
RESTART_KEYS = {"bot_nb", "phantom_nb", "bot_speed_kmh", "bot_speed_sd", "phantom_speed_kmh",
                "park_seed", "park_width", "park_height", "park_bushes", "step_min", "largest_component",
                "bot_graph", "fear_scope", "planting", "planting_seed", "bush_area_total", "bush_radius",
                "bush_junction_share", "bush_junction_distance", "bush_path_offset", "junction_zone", "bush_setback_scope",
                "bush_form", "bush_band_width", "bush_band_length",
                "bot_older_share", "bot_older_speed_factor", "bot_run_share", "bot_run_speed_kmh", "bot_run_speed_sd",
                "bot_bike_share", "bot_bike_speed_kmh", "bot_bike_speed_sd", "bike_paths_only",
                "bot_group_on", "bot_group_shares", "bot_group_speed_penalty", "bot_child_share", "bot_child_speed_factor",
                "sex_on", "bot_female_share", "male_zone_factor", "phantom_sex", "phantom_female_zone_factor",
                "speed_factor_female", "speed_factor_female_older",
                "fov_deg", "rear_factor", "rear_zones", "scan_amp_deg", "dark_on", "path_space", "path_width_m", "lamp_radius", "season", "bush_evergreen_share",
                "bot_count_mode", "visit_pool", "visit_present_share", "visit_hour", "visit_month", "visit_weekday",
                "visit_older_pool_share", "visit_park", "visit_t_air", "visit_t_typ", "visit_avail_on",
                "visit_stay_heat_on", "visit_dark_on", "visit_population", "visit_population_older",
                "visit_catchment_share", "visit_rate_day_regular", "visit_rate_day_older", "visit_stay_min",
                "visit_social_on", "visit_social_tol_mu", "visit_social_tol_sd", "visit_social_m_min",
                "visit_air_on", "visit_air_file", "visit_air_mode", "visit_air_class", "noise_on", "noise_default_db",
                "noise_l0", "noise_beta_path", "noise_bots_avoid", "att_stop_on", "att_stop_p", "att_stop_min_s", "att_stop_max_s",
                "route_sun_on", "route_sun_beta", "route_sun_tree_rho", "route_sun_bots", "path_shade_default",
                "track_on", "track_file", "track_observers"}


def resolved_params(params=None):
    p = dict(DEFAULTS)
    if params:
        for k, v in params.items():
            if k not in DEFAULTS:
                raise KeyError("nieznany parametr: " + k)
            p[k] = v
    for k, base in HALL_BASE.items():
        if p[k] in (None, ""):
            p[k] = base * float(p["hall_multiplier"])
    if p["isovist_radius"] in (None, ""):
        p["isovist_radius"] = p["public"]
    for k, opts in CHOICES.items():
        if p[k] not in opts:
            raise ValueError("%s musi być jednym z %s" % (k, opts))
    shares = float(p["bot_older_share"]) + float(p["bot_run_share"]) + float(p["bot_bike_share"])
    if shares > 1.0 + 1e-9:
        raise ValueError("bot_older_share + bot_run_share + bot_bike_share nie może przekraczać 1")
    if not 0 <= int(p["rear_zones"]) <= 4:
        raise ValueError("rear_zones musi być w zakresie 0–4")
    if p["track_on"]:
        _check_track_params(p)
    return p


def _check_track_params(p):
    """Ruch z pliku: ustawienia, które nie miałyby wtedy żadnego działania, są błędem, a nie cichym pominięciem."""
    if not p["track_file"]:
        raise ValueError("track_on wymaga track_file (zapis z web/tracks_from_sipd.py)")
    bad = [k for k in ("bot_older_share", "bot_run_share", "bot_bike_share", "bike_paths_only", "bot_group_on", "sex_on",
                       "path_space", "att_stop_on") if p[k]]
    if p["bot_count_mode"] != "fixed":
        bad.append("bot_count_mode")
    if p["track_observers"] == "file":       # trasa phantoma jest zapisana, więc wagi tras nie mają na co wpływać
        bad += [k for k in ("aversion_strength", "route_sun_on") if p[k]]
    if bad:
        raise ValueError("track_on: ruch pochodzi z pliku, wyłącz (0 / False / fixed): " + ", ".join(bad))


# ---------------------------------------------------------------------------
# Geometria
# ---------------------------------------------------------------------------

def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _orient(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def segments_intersect(p1, p2, q1, q2):
    d1 = _orient(q1, q2, p1)
    d2 = _orient(q1, q2, p2)
    d3 = _orient(p1, p2, q1)
    d4 = _orient(p1, p2, q2)
    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)):
        return True
    return False


def point_in_ring(pt, ring):
    x, y = pt
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def polyline_length(pts):
    return sum(dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


# ---------------------------------------------------------------------------
# Wczytywanie danych: shapefile, GeoJSON, OSM (Overpass)
# ---------------------------------------------------------------------------

def read_shp(data):
    """Minimalny czytnik .shp: zwraca listę (typ, części), typ ∈ {"line", "polygon", "point"}."""
    if len(data) < 100:
        raise ValueError("plik .shp jest za krótki")
    if struct.unpack(">i", data[0:4])[0] != 9994:
        raise ValueError("to nie jest plik .shp (zły nagłówek)")
    pos = 100
    out = []
    while pos + 8 <= len(data):
        _num, clen = struct.unpack(">ii", data[pos:pos + 8])
        rec = data[pos + 8:pos + 8 + clen * 2]
        pos += 8 + clen * 2
        if len(rec) < 4:
            continue
        stype = struct.unpack("<i", rec[0:4])[0]
        if stype == 0:
            continue
        if stype in (1, 11, 21):
            x, y = struct.unpack("<dd", rec[4:20])
            out.append(("point", [[(x, y)]]))
            continue
        if stype not in (3, 5, 13, 15, 23, 25):
            continue
        nparts, npts = struct.unpack("<ii", rec[36:44])
        parts = list(struct.unpack("<%di" % nparts, rec[44:44 + 4 * nparts]))
        base = 44 + 4 * nparts
        coords = [struct.unpack("<dd", rec[base + 16 * i:base + 16 * i + 16]) for i in range(npts)]
        parts.append(npts)
        rings = [coords[parts[i]:parts[i + 1]] for i in range(nparts)]
        out.append(("line" if stype in (3, 13, 23) else "polygon", rings))
    return out


def write_shp(shapes, kind):
    """Zapis prostego .shp (tylko do testów): shapes = lista list części."""
    stype = 3 if kind == "line" else 5
    recs = []
    for i, parts in enumerate(shapes):
        pts = [p for part in parts for p in part]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        body = struct.pack("<i4d2i", stype, min(xs), min(ys), max(xs), max(ys), len(parts), len(pts))
        off = 0
        for part in parts:
            body += struct.pack("<i", off)
            off += len(part)
        for p in pts:
            body += struct.pack("<2d", *p)
        recs.append(struct.pack(">2i", i + 1, len(body) // 2) + body)
    total = 100 + sum(len(r) for r in recs)
    header = struct.pack(">7i", 9994, 0, 0, 0, 0, 0, total // 2) + struct.pack("<2i", 1000, stype)
    header += struct.pack("<8d", 0, 0, 0, 0, 0, 0, 0, 0)
    return header + b"".join(recs)


def looks_geographic(points):
    """Stopnie: wszystkie współrzędne w zakresie lon/lat i rozpiętość < 2° (park w metrach jest większy)."""
    if not points:
        return False
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs) >= -180.0 and max(xs) <= 180.0 and min(ys) >= -90.0 and max(ys) <= 90.0
            and max(xs) - min(xs) < 2.0 and max(ys) - min(ys) < 2.0)


def lonlat_origin(features):
    """Środek rzutu: średnia wszystkich punktów (stopnie)."""
    pts = [p for _k, parts in features for part in parts for p in part]
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)) if pts else None


def project_lonlat(features, origin=None):
    """Rzut lokalny równoodległościowy: stopnie -> metry (y na północ)."""
    origin = origin or lonlat_origin(features)
    if not origin:
        return features
    lon0, lat0 = origin
    kx = 6371008.8 * math.pi / 180.0 * math.cos(math.radians(lat0))
    ky = 6371008.8 * math.pi / 180.0
    return [(k, [[((x - lon0) * kx, (y - lat0) * ky) for x, y in part] for part in parts]) for k, parts in features]


LAMP_LAYERS = ("lamps", "lamp", "street_lamp")
BIKE_MATCH_M = 3.0   # m; odcinek sieci jest drogą rowerową, gdy jego środek leży tak blisko linii z bicycle = yes


def geojson_features(obj, props=None):
    """GeoJSON -> lista (rodzaj, części); rodzaj z properties.layer albo z typu geometrii.

    props: lista, do której trafiają właściwości (properties) każdego zwróconego obiektu, równolegle do wyniku.
    Punkty są zwracane tylko z warstwy lamp (LAMP_LAYERS); pozostałe punkty (np. wejścia) pomija się jak dotąd."""
    feats = obj.get("features", []) if obj.get("type") == "FeatureCollection" else [obj]
    out = []
    for f in feats:
        geom = f.get("geometry") if f.get("type") == "Feature" else f
        if not geom:
            continue
        pr = (f.get("properties") or {}) if f.get("type") == "Feature" else {}
        layer = pr.get("layer")
        t = geom.get("type")
        c = geom.get("coordinates")
        n0 = len(out)
        if t == "LineString":
            out.append((layer or "line", [[tuple(p[:2]) for p in c]]))
        elif t == "MultiLineString":
            out.append((layer or "line", [[tuple(p[:2]) for p in part] for part in c]))
        elif t == "Polygon":
            out.append((layer or "polygon", [[tuple(p[:2]) for p in ring] for ring in c]))
        elif t == "MultiPolygon":
            for poly in c:
                out.append((layer or "polygon", [[tuple(p[:2]) for p in ring] for ring in poly]))
        elif t in ("Point", "MultiPoint") and (layer in LAMP_LAYERS or pr.get("highway") == "street_lamp"):
            pts = [c] if t == "Point" else c
            for q in pts:
                out.append(("lamps", [[tuple(q[:2])]]))
        if props is not None:
            props.extend([pr] * (len(out) - n0))
    return out


def split_layers(features, props=None, extras=None):
    """props (równolegle do features) i extras (słownik) są opcjonalne: przy nich do extras trafiają lampy,
    leaf_cycle każdej przeszkody (Z6) i ścieżki rowerowe (Z12). Bez nich wynik jak dotąd."""
    roads, obstacles, boundary = [], [], []
    for i, (kind, parts) in enumerate(features):
        pr = props[i] if props is not None else {}
        if kind in ("roads", "line"):
            roads.extend(parts)
            if extras is not None and (str(pr.get("bicycle", "")).lower() in ("yes", "designated")
                                       or pr.get("highway") == "cycleway"):
                extras.setdefault("bike_lines", []).extend(parts)
            if extras is not None and (pr.get("noise_db") not in (None, "") or pr.get("att_stop_n") not in (None, "")):
                try:                             # Moduł 9: hałas i atraktory odcinka
                    L = float(pr["noise_db"]) if pr.get("noise_db") not in (None, "") else None
                    n = int(float(pr["att_stop_n"])) if pr.get("att_stop_n") not in (None, "") else 0
                    extras.setdefault("env_lines", []).append((parts, L, n))
                except ValueError:
                    pass
            if extras is not None and pr.get("shade") not in (None, ""):
                try:                             # T5: cień odcinka (lato, bez liści)
                    sh = float(pr["shade"])
                    sl = float(pr["shade_leafless"]) if pr.get("shade_leafless") not in (None, "") else sh
                    extras.setdefault("shade_lines", []).append((parts, sh, sl))
                except ValueError:
                    pass
            if extras is not None and pr.get("width") not in (None, ""):
                try:
                    w = float(str(pr["width"]).replace(",", ".").replace("m", "").strip())
                    extras.setdefault("width_lines", []).append((parts, w))
                except ValueError:
                    pass
        elif kind in ("obstacles", "polygon"):
            obstacles.append(parts)
            if extras is not None:
                leaf = pr.get("leaf_cycle")
                extras.setdefault("obstacle_leaf", []).append(str(leaf).lower() if leaf else None)
        elif kind == "boundary":
            boundary.extend(parts)
        elif kind == "lamps" and extras is not None:
            extras.setdefault("lamps", []).extend(part[0] for part in parts)
    return roads, obstacles, boundary


class Inputs(tuple):
    """(roads, obstacles, boundary) z dodatkowym atrybutem extras: lampy, leaf_cycle przeszkód, ścieżki rowerowe.
    Rozpakowanie na trzy elementy działa jak dla zwykłej krotki."""

    def __new__(cls, roads, obstacles, boundary, extras=None):
        t = tuple.__new__(cls, (roads, obstacles, boundary))
        t.extras = extras or {}
        return t

    def __reduce__(self):
        return (Inputs, (self[0], self[1], self[2], self.extras))


OSM_PATH_TAGS = "footway|path|pedestrian|cycleway|track|steps|living_street|service|bridleway"


# przeszkody zasłaniające widok: zarośla, zadrzewienia, żywopłoty, mury, szpalery drzew, budynki
OSM_OBSTACLE_AREAS = ['["natural"~"^(scrub|wood)$"]', '["landuse"="forest"]', '["building"]']
OSM_OBSTACLE_LINES = ['["barrier"~"^(hedge|wall)$"]', '["natural"="tree_row"]']


def overpass_query(park_name, city="Wrocław"):
    """Zapytanie Overpass: park o nazwie zawierającej park_name w mieście city."""
    name = park_name.replace('"', "")
    obs = "".join("way%s(area.p);relation%s(area.p);" % (f, f) for f in OSM_OBSTACLE_AREAS)
    obs += "".join("way%s(area.p);" % f for f in OSM_OBSTACLE_LINES)
    return (
        '[out:json][timeout:60];\n'
        'area["name"="%s"]["boundary"="administrative"]->.city;\n'
        '(way["leisure"="park"]["name"~"%s",i](area.city);'
        'relation["leisure"="park"]["name"~"%s",i](area.city);)->.parks;\n'
        '.parks map_to_area->.p;\n'
        '(way["highway"~"^(%s)$"](area.p);)->.roads;\n'
        '(%s)->.obs;\n'
        '(.parks;.roads;.obs;);\nout geom;' % (city, name, name, OSM_PATH_TAGS, obs)
    )


def assemble_rings(lines, tol=1e-7):
    """Składa fragmenty (np. człony 'outer' relacji) w zamknięte pierścienie."""
    lines = [list(l) for l in lines if len(l) >= 2]
    rings = []
    same = lambda a, b: abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol
    while lines:
        cur = lines.pop()
        grown = True
        while not same(cur[0], cur[-1]) and grown:
            grown = False
            for i, l in enumerate(lines):
                if same(cur[-1], l[0]):
                    cur += l[1:]
                elif same(cur[-1], l[-1]):
                    cur += l[::-1][1:]
                elif same(cur[0], l[-1]):
                    cur = l + cur[1:]
                elif same(cur[0], l[0]):
                    cur = l[::-1] + cur[1:]
                else:
                    continue
                lines.pop(i)
                grown = True
                break
        if len(cur) >= 4 and same(cur[0], cur[-1]):
            rings.append(cur)
    return rings


def osm_to_features(osm):
    """Odpowiedź Overpass (out geom) -> cechy w stopniach, drogi podzielone na skrzyżowaniach."""
    ways = [e for e in osm.get("elements", []) if e.get("type") == "way" and e.get("geometry")]
    roads, obs, boundary = [], [], []
    for w in ways:
        tags = w.get("tags", {})
        if "highway" in tags:
            roads.append(w)
        elif tags.get("leisure") == "park":
            boundary.append(w)
        else:
            obs.append(w)
    rel_obs = []
    for rel in (e for e in osm.get("elements", []) if e.get("type") == "relation"):
        outer = [[(g["lon"], g["lat"]) for g in m["geometry"]] for m in rel.get("members", [])
                 if m.get("role") == "outer" and m.get("geometry")]
        if rel.get("tags", {}).get("leisure") == "park":
            for part in outer:
                boundary.append({"geometry": [{"lon": x, "lat": y} for x, y in part], "nodes": [], "tags": {}})
        else:
            rel_obs.extend(assemble_rings(outer))
    use = {}
    for w in roads:
        for i, n in enumerate(w["nodes"]):
            use[n] = use.get(n, 0) + (2 if i in (0, len(w["nodes"]) - 1) else 1)
    feats = []
    for w in roads:
        coords = [(g["lon"], g["lat"]) for g in w["geometry"]]
        cur = [coords[0]]
        for i in range(1, len(coords)):
            cur.append(coords[i])
            if i < len(coords) - 1 and use.get(w["nodes"][i], 0) >= 2:
                feats.append(("roads", [cur]))
                cur = [coords[i]]
        if len(cur) >= 2:
            feats.append(("roads", [cur]))
    for w in obs:
        coords = [(g["lon"], g["lat"]) for g in w["geometry"]]
        closed = len(coords) >= 4 and w["nodes"][0] == w["nodes"][-1]
        if closed:
            feats.append(("obstacles", [coords]))
        else:
            # żywopłot / szpaler jako cienki wielokąt (linia blokuje widoczność tak samo)
            feats.append(("obstacles", [coords + coords[::-1][1:]]))
    for ring in rel_obs:
        feats.append(("obstacles", [ring]))
    for w in boundary:
        feats.append(("boundary", [[(g["lon"], g["lat"]) for g in w["geometry"]]]))
    return feats


def features_to_geojson(features):
    out = []
    for kind, parts in features:
        if kind == "roads":
            for part in parts:
                out.append({"type": "Feature", "properties": {"layer": "roads"},
                            "geometry": {"type": "LineString", "coordinates": [list(p) for p in part]}})
        else:
            out.append({"type": "Feature", "properties": {"layer": kind},
                        "geometry": {"type": "Polygon", "coordinates": [[list(p) for p in r] for r in parts]}})
    return {"type": "FeatureCollection", "features": out}


PROCESSED_MARK = "psm_processed"   # znacznik GeoJSON z siecią już po poprawkach (bez ponownej obróbki)


def unproject_lonlat(origin):
    """Odwrotność project_lonlat: metry -> [lon, lat] (7 miejsc, ok. 1 cm)."""
    lon0, lat0 = origin
    kx = 6371008.8 * math.pi / 180.0 * math.cos(math.radians(lat0))
    ky = 6371008.8 * math.pi / 180.0
    return lambda q: (round(lon0 + q[0] / kx, 7), round(lat0 + q[1] / ky, 7))


def processed_geojson(roads, obstacles, boundary, origin, info=None):
    """Sieć po poprawkach (metry) -> GeoJSON w WGS84 z warstwami roads/obstacles/boundary.

    Znacznik PROCESSED_MARK (z punktem rzutu) sprawia, że load_inputs nie poprawia sieci drugi raz,
    a inne programy (np. SIPD) wiedzą, że łączenie kawałków, upraszczanie i ślepe końce są już zrobione."""
    ll = unproject_lonlat(origin)
    feats = [("roads", [[ll(q) for q in r]]) for r in roads]
    feats += [("obstacles", [[ll(q) for q in ring] for ring in parts]) for parts in obstacles]
    feats += [("boundary", [[ll(q) for q in ring]]) for ring in boundary]
    fc = features_to_geojson(feats)
    mark = {"version": 1, "origin": [round(origin[0], 9), round(origin[1], 9)], "bridge_gap_m": OSM_BRIDGE_GAP,
            "parallel_m": 3.0, "junction_m": 6.0, "dead_end_gap_m": 25.0,
            "dead_end_prune_m": OSM_PRUNE_DEAD_END}
    mark.update({k: v for k, v in (info or {}).items() if k not in ("origin", "processed") and isinstance(v, (int, float))})
    fc[PROCESSED_MARK] = mark
    return fc


def fetch_osm(park_name, city="Wrocław"):
    """Pobiera park z Overpass API (wymaga internetu; w przeglądarce robi to index.html)."""
    import urllib.parse
    import urllib.request
    data = urllib.parse.urlencode({"data": overpass_query(park_name, city)}).encode()
    req = urllib.request.Request("https://overpass-api.de/api/interpreter", data=data,
                                 headers={"User-Agent": "psm-port/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8"))


def generate_park(seed=1, width=320.0, height=240.0, bushes=70):
    """Losowy park: pętla obwodowa + wewnętrzna siatka alejek z łukami, krzewy przy alejkach."""
    rng = random.Random(seed)
    cols, rows = 6, 5
    nodes = {}
    for i in range(cols):
        for j in range(rows):
            edge_i = i in (0, cols - 1)
            edge_j = j in (0, rows - 1)
            jx = 0.0 if edge_i else rng.uniform(-0.18, 0.18) * width / (cols - 1)
            jy = 0.0 if edge_j else rng.uniform(-0.18, 0.18) * height / (rows - 1)
            nodes[(i, j)] = (i * width / (cols - 1) + jx, j * height / (rows - 1) + jy)
    cand = []
    for i in range(cols):
        for j in range(rows):
            if i + 1 < cols:
                cand.append(((i, j), (i + 1, j)))
            if j + 1 < rows:
                cand.append(((i, j), (i, j + 1)))
    perimeter = [e for e in cand if (e[0][1] == e[1][1] and e[0][1] in (0, rows - 1))
                 or (e[0][0] == e[1][0] and e[0][0] in (0, cols - 1))]
    inner = [e for e in cand if e not in perimeter]
    rng.shuffle(inner)
    # drzewo rozpinające (spójność) + część pozostałych krawędzi
    parent = {k: k for k in nodes}

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    chosen = []
    for e in perimeter + inner:
        ra, rb = find(e[0]), find(e[1])
        if ra != rb:
            parent[ra] = rb
            chosen.append(e)
        elif e in perimeter or rng.random() < 0.45:
            chosen.append(e)
    # przekątne w komórkach bez skrzyżowań
    for i in range(cols - 1):
        for j in range(rows - 1):
            if rng.random() < 0.18:
                chosen.append(((i, j), (i + 1, j + 1)) if rng.random() < 0.5 else ((i + 1, j), (i, j + 1)))
    roads = []
    for a, b in chosen:
        pa, pb = nodes[a], nodes[b]
        is_perim = (a, b) in perimeter
        bend = 0.0 if is_perim else rng.uniform(-0.12, 0.12)
        mx, my = (pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2
        dx, dy = pb[0] - pa[0], pb[1] - pa[1]
        cx, cy = mx - dy * bend, my + dx * bend
        pts = []
        for k in range(9):
            t = k / 8.0
            pts.append(((1 - t) ** 2 * pa[0] + 2 * (1 - t) * t * cx + t * t * pb[0],
                        (1 - t) ** 2 * pa[1] + 2 * (1 - t) * t * cy + t * t * pb[1]))
        pts[0], pts[-1] = pa, pb
        roads.append(pts)
    segs = [(r[k], r[k + 1]) for r in roads for k in range(len(r) - 1)]

    def dist_to_paths(p):
        best = 1e18
        for a, b in segs:
            best = min(best, _point_seg_dist(p, a, b))
        return best

    obstacles = []

    def try_bush(c, r):
        if not (r <= c[0] <= width - r and r <= c[1] <= height - r):
            return False
        if dist_to_paths(c) < r + 0.6:
            return False
        if any(dist(c, o[1]) < r + o[2] + 0.5 for o in obstacles):
            return False
        n = rng.randint(7, 11)
        ring = []
        for k in range(n):
            ang = 2 * math.pi * k / n
            rr = r * rng.uniform(0.75, 1.0)
            ring.append((c[0] + rr * math.cos(ang), c[1] + rr * math.sin(ang)))
        ring.append(ring[0])
        obstacles.append(([ring], c, r))
        return True

    # ślepe narożniki: krzew w klinie między ramionami skrzyżowania (zasłania nadchodzących)
    arms = {}
    for r_ in roads:
        for end, nxt in ((r_[0], r_[1]), (r_[-1], r_[-2])):
            key = (round(end[0], 6), round(end[1], 6))
            arms.setdefault(key, (end, []))[1].append(math.atan2(nxt[1] - end[1], nxt[0] - end[0]))
    for _key, (node, angs) in sorted(arms.items()):
        angs.sort()
        for k in range(len(angs)):
            a0 = angs[k]
            a1 = angs[(k + 1) % len(angs)] + (2 * math.pi if k == len(angs) - 1 else 0.0)
            gap = a1 - a0
            if len(angs) == 1 or gap < math.radians(50) or gap > math.radians(200):
                continue
            if rng.random() > 0.75 * bushes / 70.0:
                continue
            r = rng.uniform(2.5, 5.0)
            d = (r + 1.2) / math.sin(min(gap, math.pi) / 2)
            mid = a0 + gap / 2
            try_bush((node[0] + d * math.cos(mid), node[1] + d * math.sin(mid)), r)
    # pozostałe krzewy blisko alejek (0.6–4 m od krawędzi)
    tries = 0
    target = len(obstacles) + bushes
    while len(obstacles) < target and tries < bushes * 80:
        tries += 1
        seg = segs[rng.randrange(len(segs))]
        t = rng.random()
        px, py = seg[0][0] + (seg[1][0] - seg[0][0]) * t, seg[0][1] + (seg[1][1] - seg[0][1]) * t
        dx, dy = seg[1][0] - seg[0][0], seg[1][1] - seg[0][1]
        L = math.hypot(dx, dy) or 1.0
        side = 1 if rng.random() < 0.5 else -1
        r = rng.uniform(2.0, 7.0)
        off = r + rng.uniform(0.6, 4.0)
        try_bush((px - side * dy / L * off, py + side * dx / L * off), r)
    boundary = [[(0.0, 0.0), (width, 0.0), (width, height), (0.0, height), (0.0, 0.0)]]
    return roads, [o[0] for o in obstacles], boundary


def _point_seg_dist(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dy * dy
    if L2 == 0:
        return dist(p, a)
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _road_components(roads, snap=1e-3):
    """Numer składowej spójnej dla każdej polilinii (węzły = końce polilinii)."""
    parent = {}

    def find(k):
        while parent.setdefault(k, k) != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    key = lambda p: (round(p[0] / snap), round(p[1] / snap))
    for pts in roads:
        a, b = find(key(pts[0])), find(key(pts[-1]))
        if a != b:
            parent[a] = b
    return [find(key(pts[0])) for pts in roads]


def link_dead_ends(roads, boundary=(), gap=25.0, margin=8.0):
    """Łączy ślepe końce ścieżek, które kończą się blisko siebie wewnątrz parku.

    W OSM place i okrągłe polany (np. przy placach zabaw) często nie są narysowane jako ścieżki, choć da się
    przez nie przejść, więc alejki kończą się na ich brzegu. Ślepe końce oddalone od siebie o nie więcej niż
    `gap` m (łańcuchowo) i leżące dalej niż `margin` m od granicy parku (czyli nie wyjścia z parku)
    łączymy odcinkami ze wspólnym punktem w środku skupiska. Zwraca (polilinie, liczba połączonych końców)."""
    roads = [list(r) for r in roads]
    key = lambda q: (round(q[0], 3), round(q[1], 3))
    deg = {}
    for r in roads:
        for q in (r[0], r[-1]):
            deg[key(q)] = deg.get(key(q), 0) + 1
    segs = [(a, b) for ring in boundary for a, b in zip(ring, ring[1:])]

    def to_boundary(q):
        best = float("inf")
        for a, b in segs:
            dx, dy = b[0] - a[0], b[1] - a[1]
            L2 = dx * dx + dy * dy
            t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / L2))
            best = min(best, dist(q, (a[0] + t * dx, a[1] + t * dy)))
        return best

    ends = []
    for r in roads:
        for q in (r[0], r[-1]):
            if deg[key(q)] == 1 and (not segs or to_boundary(q) > margin):
                ends.append(q)
    parent = list(range(len(ends)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(ends)):
        for j in range(i + 1, len(ends)):
            if dist(ends[i], ends[j]) <= gap:
                parent[find(i)] = find(j)
    groups = {}
    for i in range(len(ends)):
        groups.setdefault(find(i), []).append(ends[i])
    linked = 0
    for g in groups.values():
        if len(g) < 2:
            continue
        c = (sum(q[0] for q in g) / len(g), sum(q[1] for q in g) / len(g))
        for q in g:
            roads.append([q, c])
        linked += len(g)
    return roads, linked


def prune_dead_ends(roads, max_len=15.0, boundary=(), margin=8.0, snap=1e-3):
    """Odcina ślepe odnogi dłuższe niż `max_len` m.

    Odnoga to łańcuch polilinii od ślepego końca (węzeł stopnia 1) przez węzły stopnia 2 do pierwszego skrzyżowania
    (stopień >= 3). Odnogi dłuższe niż `max_len` znikają w całości, krótsze zostają. Powtarza do skutku: po odcięciu
    liści drzewko ślepych ścieżek może stać się jedną dłuższą odnogą. Osobne składowe bez skrzyżowania zostają.
    Końce nie dalej niż `margin` m od obrysu parku (od linii dowolnego pierścienia `boundary`, w środku albo na zewnątrz)
    to wyjścia z parku, a nie ślepe uliczki: odnoga zakończona wyjściem zostaje, ale jeśli jest dłuższa niż `max_len`,
    wyjście przesuwa się w stronę skrzyżowania tak, by odnoga miała `max_len` m. Końce daleko poza obrysem są odcinane.
    Zwraca (polilinie, liczba odciętych odnóg, ich łączna długość w m); liczba przyciętych wyjść jest w
    prune_dead_ends.trimmed."""
    roads = [list(r) for r in roads]
    key = lambda q: (round(q[0] / snap), round(q[1] / snap))
    n_cut, len_cut = 0, 0.0
    segs = [(a, b) for ring in boundary for a, b in zip(ring, ring[1:])]
    is_exit = lambda q: any(_point_seg_dist(q, a, b) <= margin for a, b in segs)
    exits = {key(q) for r in roads for q in (r[0], r[-1]) if segs and is_exit(q)}
    while True:
        ends = {}
        for i, r in enumerate(roads):
            for q in (r[0], r[-1]):
                ends.setdefault(key(q), []).append(i)
        drop = set()
        for k, idx in ends.items():
            if len(idx) != 1 or idx[0] in drop or k in exits:
                continue
            chain, node, length = [], k, 0.0
            i = idx[0]
            while True:
                chain.append(i)
                length += polyline_length(roads[i])
                r = roads[i]
                node = key(r[-1]) if key(r[0]) == node else key(r[0])
                nxt = [j for j in ends[node] if j != i]
                if len(ends[node]) != 2 or not nxt or nxt[0] in chain:
                    break
                i = nxt[0]
            if len(ends[node]) >= 3 and length > max_len:
                drop.update(chain)
                n_cut += 1
                len_cut += length
        if not drop:
            break
        roads = [r for i, r in enumerate(roads) if i not in drop]
    # wyjścia: odnoga dłuższa niż max_len zostaje przycięta od strony wyjścia do max_len
    trimmed = 0
    for k, idx in list(ends.items()):
        if len(idx) != 1 or k not in exits:
            continue
        chain, node, length, i = [], k, 0.0, idx[0]
        while True:
            r = roads[i]
            fwd = key(r[0]) == node                 # polilinia idzie od strony wyjścia
            chain.append((i, fwd))
            length += polyline_length(r)
            node = key(r[-1]) if fwd else key(r[0])
            nxt = [j for j in ends[node] if j != i]
            if len(ends[node]) != 2 or not nxt or nxt[0] in [c[0] for c in chain]:
                break
            i = nxt[0]
        if len(ends[node]) < 3 or length <= max_len:
            continue
        cut = length - max_len                       # tyle m od strony wyjścia znika
        for i, fwd in chain:
            pts = roads[i] if fwd else roads[i][::-1]
            L = polyline_length(pts)
            if cut >= L - 1e-9:
                roads[i] = None
                cut -= L
                continue
            acc, out = 0.0, None
            for a, b in zip(pts, pts[1:]):
                d = dist(a, b)
                if out is None and acc + d >= cut:
                    t = (cut - acc) / d if d > 0 else 0.0
                    out = [(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t), b]
                elif out is not None:
                    out.append(b)
                acc += d
            roads[i] = out if fwd else out[::-1]
            break
        trimmed += 1
    prune_dead_ends.trimmed = trimmed
    return [r for r in roads if r], n_cut, round(len_cut, 1)


def simplify_roads(roads, parallel=3.0, junction=6.0, step=1.0, min_spur=3.0):
    """Upraszcza sieć ścieżek z OSM tak, jak widzi ją pieszy.

    1. Ścieżki biegnące równolegle bliżej niż `parallel` m (np. dwa chodniki, alejka narysowana podwójnie)
       łączy w jedną oś: punkty co `step` m kolejnych linii (od najdłuższej) są przyciągane do najbliższego
       punktu już przetworzonych linii, jeśli leży bliżej niż `parallel`.
    2. Skupiska skrzyżowań (węzłów stopnia >= 3) bliższe niż `junction` m łączy w jeden węzeł w ich środku;
       krótkie odcinki między nimi znikają.
    3. Usuwa krótkie ślepe końcówki (< `min_spur` m), które powstają przy łączeniu.
    Zwraca (polilinie, info)."""
    roads = [[tuple(p) for p in r] for r in roads if len(r) >= 2 and polyline_length(r) > 0]
    order = sorted(range(len(roads)), key=lambda i: -polyline_length(roads[i]))
    pos, members, owner = [], [], []          # punkty-zalążki: pozycja, suma członków, (linia, indeks)
    grid = {}
    cell = max(parallel, step)
    key = lambda q: (int(math.floor(q[0] / cell)), int(math.floor(q[1] / cell)))
    line_seeds = {}
    seqs = []
    for li in order:
        pts = roads[li]
        dense = [pts[0]]
        for a, b in zip(pts, pts[1:]):
            n = max(1, int(math.ceil(dist(a, b) / step)))
            dense += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(1, n + 1)]
        own = []
        seq = []
        for q in dense:
            best, bd = None, parallel
            ci, cj = key(q)
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    for sid in grid.get((ci + di, cj + dj), ()):
                        if owner[sid][0] == li:
                            continue
                        d = dist(q, pos[sid])
                        if d < bd:
                            best, bd = sid, d
            if best is None:
                best = len(pos)
                pos.append(q)
                members.append([q[0], q[1], 1])
                owner.append((li, len(own)))
                own.append(best)
                grid.setdefault(key(q), []).append(best)
            else:
                m = members[best]
                m[0] += q[0]
                m[1] += q[1]
                m[2] += 1
            # ciągłość: przeskok między zalążkami tej samej innej linii uzupełniamy punktami pośrednimi
            if seq and seq[-1] != best:
                la, ia = owner[seq[-1]]
                lb, ib = owner[best]
                if la == lb and la != li and abs(ib - ia) > 1:
                    stepi = 1 if ib > ia else -1
                    seq.extend(line_seeds[la][ia + stepi:ib:stepi])
            if not seq or seq[-1] != best:
                seq.append(best)
        line_seeds[li] = own
        seqs.append(seq)
    xy = [(m[0] / m[2], m[1] / m[2]) for m in members]
    adj = {}
    for seq in seqs:
        for a, b in zip(seq, seq[1:]):
            if a != b:
                adj.setdefault(a, set()).add(b)
                adj.setdefault(b, set()).add(a)
    n_before = len(junctions(roads))

    def chains(adj):
        """Łańcuchy między węzłami stopnia != 2 (i pętle z samych węzłów stopnia 2)."""
        seen = set()
        out = []
        ends = [v for v in adj if len(adj[v]) != 2]
        for a in ends:
            for b in adj[a]:
                if (a, b) in seen:
                    continue
                ch = [a, b]
                seen.add((a, b))
                seen.add((b, a))
                while len(adj[ch[-1]]) == 2:
                    nxt = [x for x in adj[ch[-1]] if x != ch[-2]]
                    if not nxt or (ch[-1], nxt[0]) in seen:
                        break
                    seen.add((ch[-1], nxt[0]))
                    seen.add((nxt[0], ch[-1]))
                    ch.append(nxt[0])
                out.append(ch)
        for a in adj:
            for b in adj[a]:
                if (a, b) not in seen:      # pętla bez węzłów końcowych
                    ch = [a, b]
                    seen.add((a, b))
                    seen.add((b, a))
                    while ch[-1] != a:
                        nxt = [x for x in adj[ch[-1]] if x != ch[-2] and (ch[-1], x) not in seen]
                        if not nxt:
                            break
                        seen.add((ch[-1], nxt[0]))
                        seen.add((nxt[0], ch[-1]))
                        ch.append(nxt[0])
                    out.append(ch)
        return out

    # skupiska skrzyżowań: najpierw węzły o najwyższym stopniu zbierają sąsiednie w promieniu `junction`
    jn = sorted((v for v in adj if len(adj[v]) >= 3), key=lambda v: -len(adj[v]))
    centre = {}
    for v in jn:
        if v in centre:
            continue
        group = [u for u in jn if u not in centre and dist(xy[u], xy[v]) <= junction]
        c = (sum(xy[u][0] for u in group) / len(group), sum(xy[u][1] for u in group) / len(group))
        for u in group:
            centre[u] = (v, c)
    lines = []
    ends_of = {}
    for ch in chains(adj):
        a, b = ch[0], ch[-1]
        ea = centre.get(a, (a, xy[a]))
        eb = centre.get(b, (b, xy[b]))
        # węzły pośrednie łańcucha leżące wewnątrz skupiska też znikają
        inner = [xy[v] for v in ch[1:-1]]
        pts = [ea[1]] + [q for q in inner if dist(q, ea[1]) > junction * 0.5 and dist(q, eb[1]) > junction * 0.5] + [eb[1]]
        if ea[0] == eb[0] and polyline_length(pts) < 2 * junction:
            continue                        # krótki odcinek wewnątrz skupiska
        pts = [q for i, q in enumerate(pts) if i == 0 or dist(q, pts[i - 1]) > 1e-6]
        if len(pts) < 2:
            continue
        pair = tuple(sorted((ea[0], eb[0])))
        L = polyline_length(pts)
        dup = False
        for k in ends_of.get(pair, ()):
            other = lines[k]
            if other is not None and abs(polyline_length(other) - L) < max(junction, 0.2 * L):
                probe = [ph for ph in pts[1:-1]] or [((pts[0][0] + pts[-1][0]) / 2, (pts[0][1] + pts[-1][1]) / 2)]
                if max(min(dist(q, o) for o in other) for q in probe) < 2 * parallel + step:
                    dup = True
                    break
        if dup:
            continue
        ends_of.setdefault(pair, []).append(len(lines))
        lines.append(pts)
    lines = [l for l in lines if l is not None]
    # krótkie ślepe końcówki
    while True:
        deg = {}
        k = lambda q: (round(q[0], 3), round(q[1], 3))
        for l in lines:
            for q in (l[0], l[-1]):
                deg[k(q)] = deg.get(k(q), 0) + 1
        keep = [l for l in lines if not (polyline_length(l) < min_spur and (deg[k(l[0])] == 1 or deg[k(l[-1])] == 1))]
        if len(keep) == len(lines):
            break
        lines = keep
    n_after = len(junctions(lines)) if lines else 0
    return lines, {"junctions_before": n_before, "junctions_after": n_after,
                   "length_before": round(sum(polyline_length(r) for r in roads)),
                   "length_after": round(sum(polyline_length(l) for l in lines))}


def bridge_gaps(roads, gap=25.0, snap_end=1.0):
    """Łączy rozłączne części sieci ścieżek krótkimi łącznikami (<= gap m).

    W OSM chodniki i alejki często kończą się tuż przy innej ścieżce albo po drugiej stronie ulicy,
    bez wspólnego węzła; bez łączników agenci chodziliby tylko po największym kawałku.
    Zwraca (nowe polilinie, liczba dodanych łączników)."""
    roads = [[tuple(p) for p in r] for r in roads if len(r) >= 2]
    added = 0
    while True:
        comp = _road_components(roads)
        if len(set(comp)) <= 1:
            break
        grid = {}
        for ri, pts in enumerate(roads):
            for k in range(len(pts) - 1):
                a, b = pts[k], pts[k + 1]
                for i in range(int(math.floor(min(a[0], b[0]) / gap)), int(math.floor(max(a[0], b[0]) / gap)) + 1):
                    for j in range(int(math.floor(min(a[1], b[1]) / gap)), int(math.floor(max(a[1], b[1]) / gap)) + 1):
                        grid.setdefault((i, j), []).append((ri, k))
        best = None
        for ri, pts in enumerate(roads):
            for p in (pts[0], pts[-1]):
                ci, cj = int(math.floor(p[0] / gap)), int(math.floor(p[1] / gap))
                for di in (-1, 0, 1):
                    for dj in (-1, 0, 1):
                        for rj, k in grid.get((ci + di, cj + dj), ()):
                            if comp[rj] == comp[ri]:
                                continue
                            a, b = roads[rj][k], roads[rj][k + 1]
                            dx, dy = b[0] - a[0], b[1] - a[1]
                            L2 = dx * dx + dy * dy
                            t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
                            q = (a[0] + t * dx, a[1] + t * dy)
                            d = dist(p, q)
                            if d <= gap and (best is None or d < best[0]):
                                best = (d, p, rj, k, q)
        if best is None:
            break
        d, p, rj, k, q = best
        pts = roads[rj]
        if dist(q, pts[0]) <= snap_end:
            q = pts[0]
        elif dist(q, pts[-1]) <= snap_end:
            q = pts[-1]
        else:
            first = pts[:k + 1] + [q]
            second = [q] + pts[k + 1:]
            roads[rj] = [x for i, x in enumerate(first) if i == 0 or dist(x, first[i - 1]) > 1e-9]
            roads.append([x for i, x in enumerate(second) if i == 0 or dist(x, second[i - 1]) > 1e-9])
        if dist(p, q) > 1e-9:
            roads.append([p, q])   # przy zerowej odległości wspólny węzeł powstaje z samego podziału
        added += 1
    return roads, added


class SegIndex:
    """Siatka przestrzenna odcinków: szybka odległość punktu od najbliższej ścieżki."""

    def __init__(self, polylines, cell=20.0):
        self.cell = cell
        self.grid = {}
        for pts in polylines:
            for k in range(len(pts) - 1):
                a, b = pts[k], pts[k + 1]
                for i in range(int(math.floor(min(a[0], b[0]) / cell)), int(math.floor(max(a[0], b[0]) / cell)) + 1):
                    for j in range(int(math.floor(min(a[1], b[1]) / cell)), int(math.floor(max(a[1], b[1]) / cell)) + 1):
                        self.grid.setdefault((i, j), []).append((a, b))

    def nearest(self, p, limit=60.0):
        """Odległość do najbliższego odcinka (albo limit, gdy dalej)."""
        c = self.cell
        k = int(math.ceil(limit / c))
        ci, cj = int(math.floor(p[0] / c)), int(math.floor(p[1] / c))
        best = limit
        for i in range(ci - k, ci + k + 1):
            for j in range(cj - k, cj + k + 1):
                for a, b in self.grid.get((i, j), ()):
                    d = _point_seg_dist(p, a, b)
                    if d < best:
                        best = d
        return best


def circle_ring(c, r, n=16):
    ring = [(c[0] + r * math.cos(2 * math.pi * k / n), c[1] + r * math.sin(2 * math.pi * k / n)) for k in range(n)]
    ring.append(ring[0])
    return ring


def ring_area(ring):
    return abs(sum(ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1] for i in range(len(ring) - 1))) / 2.0


def junctions(roads, probe=5.0):
    """Węzły stopnia >= 3 z kierunkami ramion (kąt do punktu ok. probe m wzdłuż ścieżki)."""
    net = Network(roads, largest_component=False)
    out = []
    for n, edges in enumerate(net.adj):
        if len(edges) < 3:
            continue
        angs = []
        for e in edges:
            if e.a == n:
                q = e.point_at(min(probe, e.length))[0]
                angs.append(math.atan2(q[1] - net.nodes[n][1], q[0] - net.nodes[n][0]))
            if e.b == n:
                q = e.point_at(max(0.0, e.length - probe))[0]
                angs.append(math.atan2(q[1] - net.nodes[n][1], q[0] - net.nodes[n][0]))
        out.append((net.nodes[n], sorted(angs)))
    return out


def plant_bushes(roads, p):
    """Sterowane nasadzenia przy stałej łącznej powierzchni.

    Forma "clumps": krzewy-koła (16-kąt) o promieniu bush_radius. W narożnikach skrzyżowań stoją na dwusiecznej
    kąta między ramionami, z krawędzią bush_junction_distance od węzła i co najmniej bush_path_offset od osi ścieżek.
    Forma "band": pasy (prostokąty bush_band_width × bush_band_length) równoległe do ścieżki, z krawędzią
    bush_path_offset od osi; w narożnikach zaczynają się bush_junction_distance od węzła wzdłuż ramienia.
    Część bush_junction_share powierzchni trafia do narożników, reszta wzdłuż ścieżek, cała dalej niż
    junction_zone od skrzyżowań. Gdy narożników brakuje, reszta idzie wzdłuż ścieżek (zob. info["junction_share"]).
    """
    rng = random.Random(int(p["planting_seed"]))
    form = p["bush_form"]
    r = float(p["bush_radius"])
    w = float(p["bush_band_width"])
    L = float(p["bush_band_length"])
    off = float(p["bush_path_offset"])
    jd = float(p["bush_junction_distance"])
    zone = float(p["junction_zone"])
    one = ring_area(circle_ring((0.0, 0.0), r)) if form == "clumps" else w * L
    n_total = int(round(float(p["bush_area_total"]) / one))
    n_junc = int(round(n_total * float(p["bush_junction_share"])))
    idx = SegIndex(roads)
    juncs = junctions(roads)
    placed = []          # wielokąty
    disks = {}           # siatka próbek (punkt, promień) do sprawdzania nakładania
    gc = 6.0
    band_rad = math.sqrt((w / 2) ** 2 + 0.25)

    def shape_clump(c):
        return circle_ring(c, r), [(c, r)], [c], r

    def shape_band(start, ang, side):
        dx, dy = math.cos(ang), math.sin(ang)
        nx, ny = -dy * side, dx * side
        c0 = (start[0] + nx * (off + w / 2), start[1] + ny * (off + w / 2))
        n = max(1, int(math.ceil(L)))
        cl = [(c0[0] + dx * L * k / n, c0[1] + dy * L * k / n) for k in range(n + 1)]
        h = w / 2
        e = (c0[0] + dx * L, c0[1] + dy * L)
        ring = [(c0[0] - nx * h, c0[1] - ny * h), (e[0] - nx * h, e[1] - ny * h),
                (e[0] + nx * h, e[1] + ny * h), (c0[0] + nx * h, c0[1] + ny * h)]
        ring.append(ring[0])
        # próbki obwodu do kontroli odstępu od ścieżek
        edge_pts = []
        for i in range(4):
            q0, q1 = ring[i], ring[i + 1]
            m = max(1, int(dist(q0, q1) / 0.5))
            edge_pts += [(q0[0] + (q1[0] - q0[0]) * t / m, q0[1] + (q1[1] - q0[1]) * t / m) for t in range(m)]
        return ring, [(q, band_rad) for q in cl], edge_pts, 0.0

    def free(shape):
        ring, samples, clear_pts, rad = shape
        # odstęp od osi ścieżek: dla koła środek >= r + off, dla pasa każdy punkt obwodu >= off
        for q in clear_pts:
            if idx.nearest(q, rad + off + 1.0) < rad + off - 1e-6:
                return False
        for q, rq in samples:
            gi, gj = int(math.floor(q[0] / gc)), int(math.floor(q[1] / gc))
            k = int(math.ceil((rq + max(r, band_rad) + 0.3) / gc))
            for i in range(gi - k, gi + k + 1):
                for j in range(gj - k, gj + k + 1):
                    for q2, r2 in disks.get((i, j), ()):
                        if dist(q, q2) < rq + r2 + 0.3:
                            return False
        return True

    def put(shape):
        placed.append(shape[0])
        for q, rq in shape[1]:
            disks.setdefault((int(math.floor(q[0] / gc)), int(math.floor(q[1] / gc))), []).append((q, rq))

    cands = []
    for node, angs in juncs:
        if form == "clumps":
            for k in range(len(angs)):
                a0 = angs[k]
                a1 = angs[(k + 1) % len(angs)] + (2 * math.pi if k == len(angs) - 1 else 0.0)
                gap = a1 - a0
                if gap < math.radians(30):
                    continue
                half = min(gap / 2, math.pi / 2)
                d = max(jd + r, (r + off) / math.sin(half))
                mid = a0 + gap / 2
                cands.append(("c", (node[0] + d * math.cos(mid), node[1] + d * math.sin(mid)), node, 0))
        else:
            # pas zaczyna się jd od węzła (nie bliżej niż off + w, bo wszedłby na sąsiednie ramię),
            # do dwóch odcinków pasa w ciągu wzdłuż każdego ramienia i strony
            d0 = max(jd, off + w)
            for ang in angs:
                for side in (1.0, -1.0):
                    for piece in range(2):
                        d = d0 + piece * (L + 0.5)
                        cands.append(("b", ((node[0] + d * math.cos(ang), node[1] + d * math.sin(ang)), ang, side),
                                      node, piece))
    near_all = p.get("bush_setback_scope", "own") == "all" and jd > 0
    jg = {}
    for q, _a in juncs:
        jg.setdefault((int(math.floor(q[0] / 25.0)), int(math.floor(q[1] / 25.0))), []).append(q)

    def far_from_other_junctions(sh, node):
        """Przy bush_setback_scope = "all": krawędź krzewu co najmniej jd od każdego skrzyżowania."""
        ring, _samples, _clear, rad = sh
        pts = ring[:-1]
        cx = sum(q[0] for q in pts) / len(pts)
        cy = sum(q[1] for q in pts) / len(pts)
        gi, gj = int(math.floor(cx / 25.0)), int(math.floor(cy / 25.0))
        k = int(math.ceil((jd + L + r) / 25.0)) + 1
        for i in range(gi - k, gi + k + 1):
            for j in range(gj - k, gj + k + 1):
                for q in jg.get((i, j), ()):
                    if q is node:
                        continue
                    if min(dist(q, z) for z in pts) < jd - 1e-6:
                        return False
        return True

    rng.shuffle(cands)
    # najpierw odcinki najbliżej węzła, potem drugie w ciągu (kolejność losowa w obrębie grupy)
    cands.sort(key=lambda c: c[3])
    n_j = 0
    setbacks = []
    for kind, arg, node, _piece in cands:
        if n_j >= n_junc:
            break
        sh = shape_clump(arg) if kind == "c" else shape_band(*arg)
        if near_all and not far_from_other_junctions(sh, node):
            continue
        if free(sh):
            put(sh)
            n_j += 1
            if _piece == 0:
                setbacks.append(min(dist(q, node) for q in sh[0][:-1]) if kind == "b"
                                else dist(arg, node) - r)
    # wzdłuż ścieżek, z dala od skrzyżowań
    segs = [(rd[k], rd[k + 1]) for rd in roads for k in range(len(rd) - 1) if dist(rd[k], rd[k + 1]) > 0]
    cum = []
    tot = 0.0
    for a_, b_ in segs:
        tot += dist(a_, b_)
        cum.append(tot)
    jnodes = [n for n, _a in juncs]
    jgrid = {}
    for q in jnodes:
        jgrid.setdefault((int(math.floor(q[0] / 50.0)), int(math.floor(q[1] / 50.0))), []).append(q)

    def far_from_junctions(pts):
        for c in pts:
            gi, gj = int(math.floor(c[0] / 50.0)), int(math.floor(c[1] / 50.0))
            k = int(math.ceil(zone / 50.0))
            for i in range(gi - k, gi + k + 1):
                for j in range(gj - k, gj + k + 1):
                    for q in jgrid.get((i, j), ()):
                        if dist(c, q) < zone:
                            return False
        return True

    tries = 0
    while len(placed) < n_total and tries < 400 * max(1, n_total) and segs:
        tries += 1
        u = rng.random() * tot
        lo, hi = 0, len(cum) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if cum[mid] < u:
                lo = mid + 1
            else:
                hi = mid
        a_, b_ = segs[lo]
        Ls = dist(a_, b_)
        t = rng.random()
        px, py = a_[0] + (b_[0] - a_[0]) * t, a_[1] + (b_[1] - a_[1]) * t
        side = 1.0 if rng.random() < 0.5 else -1.0
        if form == "clumps":
            nx, ny = -(b_[1] - a_[1]) / Ls * side, (b_[0] - a_[0]) / Ls * side
            c = (px + nx * (r + off), py + ny * (r + off))
            sh = shape_clump(c)
        else:
            ang = math.atan2(b_[1] - a_[1], b_[0] - a_[0])
            start = (px - math.cos(ang) * L / 2, py - math.sin(ang) * L / 2)
            sh = shape_band(start, ang, side)
        if far_from_junctions(sh[0][:-1]) and free(sh):
            put(sh)
    obstacles = [[ring] for ring in placed]
    area = sum(ring_area(ring) for ring in placed)
    info = {"form": form, "n_bushes": len(placed), "n_target": n_total, "area": round(area, 1),
            "area_target": float(p["bush_area_total"]), "n_junction": n_j,
            "junction_share": round(n_j / len(placed), 3) if placed else 0.0,
            # faktyczny odstęp krawędzi krzewów narożnych od węzła (m)
            "setback_mean": round(sum(setbacks) / len(setbacks), 2) if setbacks else None,
            "n_junctions": len(juncs), "junction_candidates": len(cands)}
    return obstacles, info


# ---------------------------------------------------------------------------
# Izowisty (analiza widoczności)
# ---------------------------------------------------------------------------

def _ray_hit(p, dx, dy, a, b):
    """Odległość wzdłuż promienia p + t(dx, dy) do odcinka a-b (albo None)."""
    ex, ey = b[0] - a[0], b[1] - a[1]
    den = dx * ey - dy * ex
    if abs(den) < 1e-12:
        return None
    wx, wy = a[0] - p[0], a[1] - p[1]
    t = (wx * ey - wy * ex) / den
    u = (wx * dy - wy * dx) / den
    if t >= 0 and 0 <= u <= 1:
        return t
    return None


def ray_lengths(p, obstacles, radius, rays=72, ignore=()):
    """Długości promieni z p do pierwszej przeszkody (najwyżej radius), równo co 360°/rays."""
    segs = []
    seen = set()
    for key in obstacles._cells(p[0] - radius, p[1] - radius, p[0] + radius, p[1] + radius):
        for a, b, pi in obstacles.grid.get(key, ()):
            if pi in ignore or (a, b) in seen:
                continue
            seen.add((a, b))
            if _point_seg_dist(p, a, b) <= radius:
                segs.append((a, b))
    lengths = []
    for k in range(rays):
        ang = 2 * math.pi * k / rays
        dx, dy = math.cos(ang), math.sin(ang)
        best = radius
        for a, b in segs:
            t = _ray_hit(p, dx, dy, a, b)
            if t is not None and t < best:
                best = t
        lengths.append(best)
    return lengths


def isovist(p, obstacles, radius, rays=72, ignore=()):
    """Izowista w punkcie p: (pole m², średnia długość promienia, udział promieni zasłoniętych)."""
    lengths = ray_lengths(p, obstacles, radius, rays, ignore)
    dth = 2 * math.pi / rays
    area = sum(0.5 * lengths[k] * lengths[(k + 1) % rays] * math.sin(dth) for k in range(rays))
    blocked = sum(1 for L in lengths if L < radius - 1e-9) / rays
    return area, sum(lengths) / rays, blocked


def isovist_by_edge(net, obstacles, radius, spacing=5.0, rays=72):
    """Średnia izowista na każdym odcinku (próbki co spacing m, co najmniej jedna na odcinek)."""
    out = []
    for e in net.edges:
        n = max(1, int(e.length // spacing))
        vals = []
        for k in range(n):
            q = e.point_at((k + 0.5) * e.length / n)[0]
            vals.append(isovist(q, obstacles, radius, rays, obstacles.containing(q)))
        out.append((sum(v[0] for v in vals) / n, sum(v[1] for v in vals) / n, sum(v[2] for v in vals) / n))
    return out


def _sd(v):
    if len(v) < 2:
        return 0.0
    m = sum(v) / len(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


def spearman(x, y):
    """Korelacja rang Spearmana (rangi wiązane uśrednione)."""
    n = len(x)
    if n < 3:
        return float("nan")

    def ranks(v):
        order = sorted(range(n), key=lambda i: v[i])
        rk = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                rk[order[k]] = (i + j) / 2.0
            i = j + 1
        return rk

    rx, ry = ranks(x), ranks(y)
    mx, my = sum(rx) / n, sum(ry) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    sy = math.sqrt(sum((b - my) ** 2 for b in ry))
    return sxy / (sx * sy) if sx and sy else float("nan")


# ---------------------------------------------------------------------------
# Sieć ścieżek (as_edge_graph)
# ---------------------------------------------------------------------------

class Edge:
    __slots__ = ("id", "a", "b", "pts", "cum", "length", "fear_memory", "weight")

    def __init__(self, eid, a, b, pts):
        self.id = eid
        self.a = a
        self.b = b
        self.pts = pts
        self.cum = [0.0]
        for i in range(len(pts) - 1):
            self.cum.append(self.cum[-1] + dist(pts[i], pts[i + 1]))
        self.length = self.cum[-1]
        self.fear_memory = 0.0
        self.weight = self.length

    def point_at(self, s):
        """Punkt i kierunek (rad) w odległości s od początku krawędzi."""
        s = max(0.0, min(self.length, s))
        cum = self.cum
        lo, hi = 0, len(cum) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if cum[mid] <= s:
                lo = mid
            else:
                hi = mid
        p, q = self.pts[lo], self.pts[lo + 1]
        seg = cum[lo + 1] - cum[lo]
        t = 0.0 if seg == 0 else (s - cum[lo]) / seg
        return (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t), math.atan2(q[1] - p[1], q[0] - p[0])


class Network:
    def __init__(self, polylines, largest_component=True, snap=1e-3):
        self.nodes = []
        index = {}

        def node_of(p):
            key = (round(p[0] / snap), round(p[1] / snap))
            if key not in index:
                index[key] = len(self.nodes)
                self.nodes.append(p)
            return index[key]

        edges = []
        for pts in polylines:
            pts = [tuple(p) for p in pts]
            clean = [pts[0]]
            for p in pts[1:]:
                if dist(p, clean[-1]) > 1e-9:
                    clean.append(p)
            if len(clean) < 2 or polyline_length(clean) <= 0:
                continue
            a, b = node_of(clean[0]), node_of(clean[-1])
            edges.append((a, b, clean))
        self.adj = [[] for _ in self.nodes]
        self.edges = []
        for a, b, pts in edges:
            e = Edge(len(self.edges), a, b, pts)
            self.edges.append(e)
            self.adj[a].append(e)
            self.adj[b].append(e)
        self.components = self._components()
        if largest_component and self.edges:
            best = max(set(self.components), key=lambda c: sum(e.length for e in self.edges if self.components[e.a] == c))
            self.active = [e for e in self.edges if self.components[e.a] == best]
        else:
            self.active = list(self.edges)
        if not self.active:
            raise ValueError("sieć ścieżek jest pusta")
        self.lengths = [e.length for e in self.edges]
        self.weights = list(self.lengths)
        self.active_len = [e.length for e in self.active]
        self.total_len = sum(self.active_len)

    def _components(self):
        comp = [-1] * len(self.nodes)
        c = 0
        for s in range(len(self.nodes)):
            if comp[s] >= 0:
                continue
            stack = [s]
            comp[s] = c
            while stack:
                u = stack.pop()
                for e in self.adj[u]:
                    v = e.b if e.a == u else e.a
                    if comp[v] < 0:
                        comp[v] = c
                        stack.append(v)
            c += 1
        return comp

    def n_components(self):
        return len(set(self.components)) if self.components else 0

    def reweight(self, aversion_strength):
        # waga = długość * (1 + aversion_strength * fear_memory)
        nw = getattr(self, "noise_w", None)     # Moduł 9, N1: mnożnik hałasu odcinka (None = wyłączony)
        for e in self.edges:
            e.weight = e.length * (1.0 + aversion_strength * e.fear_memory)
            if nw is not None:
                e.weight *= nw[e.id]
        self.weights = [e.weight for e in self.edges]

    def random_location(self, rng):
        """any_location_in(one_of(road)): losowa ścieżka, losowy punkt na niej."""
        e = self.active[rng.randrange(len(self.active))]
        return (e, rng.uniform(0.0, e.length))

    def random_target(self, model):
        """Cel ruchu. Domyślnie jak random_location (każdy odcinek równie prawdopodobny, więc krótkie odcinki przy
        skrzyżowaniach częściej). T-g (target_by_length): odcinek z p ∝ długości = punkt jednostajny na całej sieci."""
        rng = model.rng
        if not model.p["target_by_length"]:
            return self.random_location(rng)
        cum = self.__dict__.get("_cum_len")
        if cum is None or len(cum) != len(self.active):
            cum, t = [], 0.0
            for e in self.active:
                t += e.length
                cum.append(t)
            self._cum_len = cum
        i = min(bisect.bisect_left(cum, rng.random() * cum[-1]), len(cum) - 1)
        e = self.active[i]
        return (e, rng.uniform(0.0, e.length))

    def route(self, src, dst, weights=None):
        """Najkrótsza trasa (wagi) z (krawędź, s) do (krawędź, s): lista (krawędź, s_od, s_do).

        weights: lista wag indeksowana id krawędzi; None = wagi krawędzi (graf wspólny).
        """
        W = weights if weights is not None else self.weights
        e0, s0 = src
        e1, s1 = dst
        if e0 is e1:
            return [(e0, s0, s1)]
        f0 = W[e0.id] / e0.length if e0.length else 1.0
        f1 = W[e1.id] / e1.length if e1.length else 1.0
        best = {}
        prev = {}
        heap = []
        for node, cost, first in ((e0.a, s0 * f0, 0.0), (e0.b, (e0.length - s0) * f0, e0.length)):
            if cost < best.get(node, 1e300):
                best[node] = cost
                prev[node] = ("start", first)
                heapq.heappush(heap, (cost, node))
        goal = {e1.a: s1 * f1, e1.b: (e1.length - s1) * f1}
        best_total = 1e300
        best_end = None
        while heap:
            cost, u = heapq.heappop(heap)
            if cost > best.get(u, 1e300):
                continue
            if cost >= best_total:
                break
            if u in goal and cost + goal[u] < best_total:
                best_total = cost + goal[u]
                best_end = u
            for e in self.adj[u]:
                v = e.b if e.a == u else e.a
                nc = cost + W[e.id]
                if nc < best.get(v, 1e300):
                    best[v] = nc
                    prev[v] = (e, u)
                    heapq.heappush(heap, (nc, v))
        if best_end is None:
            return None
        legs = []
        if best_end == e1.a:
            legs.append((e1, 0.0, s1))
        else:
            legs.append((e1, e1.length, s1))
        u = best_end
        while True:
            p = prev[u]
            if p[0] == "start":
                legs.append((e0, s0, p[1]))
                break
            e, w = p
            legs.append((e, 0.0, e.length) if e.a == w else (e, e.length, 0.0))
            u = w
        legs.reverse()
        return [leg for leg in legs if leg[1] != leg[2] or len(legs) == 1]


class Obstacles:
    """Przeszkody (masked_by): odcinki blokujące widoczność w siatce przestrzennej."""

    def __init__(self, polygons, cell=10.0):
        self.polygons = polygons
        self.cell = cell
        self.grid = {}
        self.bboxes = []
        self.area_cells = {}   # komórki pokryte prostokątem otaczającym (duże wielokąty, np. zadrzewienia)
        for pi, rings in enumerate(polygons):
            pts = [p for r in rings for p in r]
            bb = (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
            self.bboxes.append(bb)
            for key in self._cells(*bb):
                self.area_cells.setdefault(key, []).append(pi)
            for r in rings:
                for k in range(len(r) - 1):
                    a, b = r[k], r[k + 1]
                    for key in self._cells(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])):
                        self.grid.setdefault(key, []).append((a, b, pi))

    def _cells(self, x0, y0, x1, y1):
        c = self.cell
        for i in range(int(math.floor(x0 / c)), int(math.floor(x1 / c)) + 1):
            for j in range(int(math.floor(y0 / c)), int(math.floor(y1 / c)) + 1):
                yield (i, j)

    def containing(self, p):
        out = set()
        for key in self._cells(p[0], p[1], p[0], p[1]):
            for pi in self.area_cells.get(key, ()):
                if pi in out:
                    continue
                x0, y0, x1, y1 = self.bboxes[pi]
                if x0 <= p[0] <= x1 and y0 <= p[1] <= y1 and point_in_ring(p, self.polygons[pi][0]):
                    out.add(pi)
        return out

    def visible(self, p, q, ignore=()):
        """Czy odcinek p->q nie przecina żadnej przeszkody (poza tymi, w których stoi obserwator)."""
        seen = set()
        for key in self._cells(min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1])):
            for a, b, pi in self.grid.get(key, ()):
                if pi in ignore:
                    continue
                k = (a, b)
                if k in seen:
                    continue
                seen.add(k)
                if segments_intersect(p, q, a, b):
                    return False
        # cel całkowicie wewnątrz przeszkody też jest zasłonięty
        for pi in self.containing(q):
            if pi not in ignore:
                return False
        return True


# ---------------------------------------------------------------------------
# Agenci
# ---------------------------------------------------------------------------

class Mover:
    __slots__ = ("edge", "s", "loc", "heading", "speed", "target", "target_loc", "route", "route_ver", "kind", "odo",
                 "vel", "wps", "wpi", "road", "lead", "followers", "zf", "sex", "stop_left", "stop_edge")

    def __init__(self, net, rng, speed):
        self.edge, self.s = net.random_location(rng)
        self.loc, self.heading = self.edge.point_at(self.s)
        self.speed = speed          # m/s
        self.target = (self.edge, self.s)
        self.target_loc = self.loc
        self.route = None
        self.route_ver = -1
        self.kind = "walk"          # typ bota: walk / older / run / bike (Z3b, Z12)
        self.odo = 0.0              # przebyta droga (m)
        self.vel = (0.0, 0.0)       # Z14: przesunięcie w ostatnim kroku (GAMA velocity)
        self.wps = None             # Z14: punkty trasy [(punkt, krawędź)] (GAMA waypoints)
        self.wpi = 0
        self.road = None            # Z14: krawędź bieżącego punktu trasy (rejestracja jak agents_on w GAMA)
        self.lead = None            # grupy: lider, z którym bot idzie (None = sam albo lider)
        self.followers = []         # grupy: członkowie i dzieci lidera
        self.zf = 1.0               # mnożnik stref Halla wobec tego bota (dziecko: child_zone_factor; płeć: male_zone_factor)
        self.sex = None             # płeć: "F" / "M" (None = wyłączona albo dziecko)
        self.stop_left = 0          # Moduł 9, R3: cykle postoju przy atraktorze
        self.stop_edge = None       # R3: odcinek z poprzedniego cyklu (wejście na nowy = losowanie postoju)

    def follow(self, lead):
        """Grupy: członek w miejscu lidera (bez szyku: 0,5–0,8 m << strefy Halla × 4)."""
        self.edge, self.s, self.loc, self.heading = lead.edge, lead.s, lead.loc, lead.heading
        self.target, self.target_loc = lead.target, lead.target_loc

    def normal_move(self, model):
        if model.sfm:
            start = self.loc
            if self.wps is None:
                if self.kind == "bike" and model.bike_edges:
                    e = model.bike_edges[model.rng.randrange(len(model.bike_edges))]
                    self.target = (e, model.rng.uniform(0.0, e.length))
                else:
                    self.target = model.net.random_target(model)
                self.target_loc = self.target[0].point_at(self.target[1])[0]
                sfm_virtual_path(model, self)
            elif isinstance(self, Phantom) and self.route_ver != model.graph_version:
                sfm_virtual_path(model, self)   # phantom: nowa trasa po przeliczeniu wag strachu
            sfm_walk(model, self)
            if model.p["hard_core"]:
                _core_fix(model, self, start)
            if self.loc != start:   # skill pedestrian nie ustawia heading: kierunek całego kroku (tak samo w GAML)
                self.heading = math.atan2(self.loc[1] - start[1], self.loc[0] - start[0])
            return
        # if target distance_to location < 1: nowy cel, w przeciwnym razie goto po road_network
        if dist(self.target_loc, self.loc) < 1.0:
            if self.kind == "bike" and model.bike_edges:
                # rowerzysta przy bike_paths_only: cel tylko na drodze rowerowej
                e = model.bike_edges[model.rng.randrange(len(model.bike_edges))]
                self.target = (e, model.rng.uniform(0.0, e.length))
            else:
                self.target = model.net.random_target(model)
            self.target_loc = self.target[0].point_at(self.target[1])[0]
            self.route = None
        else:
            self.goto(model)

    def route_weights(self, model):
        # bot: graf ważony (bot_graph = "weighted") albo same długości (bot_graph = "plain", jak GAML domyślnie)
        if self.kind == "bike" and model.bike_weights is not None:
            return model.bike_weights
        return model.bot_weights

    def goto(self, model):
        if self.route is None or self.route_ver != model.graph_version:
            self.route = model.net.route((self.edge, self.s), self.target, self.route_weights(model))
            self.route_ver = model.graph_version
            if self.route is None:
                return
        remaining = start = self.speed * model.step_s
        while remaining > 0 and self.route:
            e, s_from, s_to = self.route[0]
            left = abs(s_to - self.s) if e is self.edge else abs(s_to - s_from)
            if e is not self.edge:
                self.edge, self.s = e, s_from
            direction = 1.0 if s_to >= self.s else -1.0
            if remaining >= left:
                self.s = s_to
                remaining -= left
                self.route.pop(0)
            else:
                self.s += direction * remaining
                remaining = 0.0
            if e.length:
                self.loc, h = e.point_at(self.s)
                self.heading = h if direction > 0 else h + math.pi
        self.odo += start - remaining


class TrackPerson:
    """Osoba z zapisu ruchu: bodziec dla phantomów, jak bot, ale bez własnych reguł ruchu."""
    __slots__ = ("id", "loc", "heading", "kind", "zf", "sex", "lead", "followers", "present", "known", "moving", "outside")

    def __init__(self, i):
        self.id = i
        self.loc = (0.0, 0.0)
        self.heading = 0.0
        self.kind, self.zf, self.sex, self.lead, self.followers = "walk", 1.0, None, None, []
        self.present = False        # jest w parku w tym cyklu
        self.known = False          # był w parku w poprzednim cyklu (wejście do parku nie jest skokiem strefy)
        self.moving = False         # idzie ścieżką parku (False = siedzi, stoi albo jest poza siecią)
        self.outside = False        # idzie poza siecią ścieżek parku


class Tracks:
    """Zapis ruchu osób z innego modelu. Plik tekstowy, ten sam dla Pythona i GAMA:
      wiersz 1: psm-ruch;1;krok zapisu [s];liczba osób;liczba klatek;xmin;ymin;xmax;ymax (obrys sieci ścieżek w układzie pliku)
      dalej jedna klatka na wiersz: "id x y ruch" rozdzielone średnikami (ruch: 1 idzie, 0 siedzi lub stoi,
      2 idzie poza siecią ścieżek, np. ulicą obok parku: bodziec, ale nie phantom); "-" = nikogo.
    Między klatkami położenie jest interpolowane liniowo. Osoba bez następnej klatki czeka w ostatnim miejscu do końca klatki.
    Phantomy (track_observers = "file"): osoba o najniższym numerze, która idzie i nie ma jeszcze phantoma; gdy wyjdzie
    z parku albo na ulicę, phantom przechodzi na następną i zaczyna od initial_level. Numery w pliku są losowe, więc to losowa próba."""

    def __init__(self, path, net, step_s, cycles):
        with open(path, encoding="utf-8") as f:
            self.lines = f.read().split("\n")
        h = self.lines[0].split(";")
        if h[0] != "psm-ruch" or h[1] != "1":
            raise ValueError("%s: to nie jest zapis ruchu psm-ruch w wersji 1" % path)
        self.frame_s, self.n, self.frames = float(h[2]), int(h[3]), int(h[4])
        x0, y0, x1, y1 = map(float, h[5:9])
        pts = [q for e in net.active for q in e.pts]
        xs, ys = [q[0] for q in pts], [q[1] for q in pts]
        if abs((max(xs) - min(xs)) - (x1 - x0)) > 0.5 or abs((max(ys) - min(ys)) - (y1 - y0)) > 0.5:
            raise ValueError("%s: zapis ruchu powstał na innej sieci ścieżek (obrys się nie zgadza)" % path)
        if (cycles - 1) * step_s > (self.frames - 1) * self.frame_s + 1e-6:
            raise ValueError("%s: zapis ma %.0f s, a przebieg trwa %.0f s" % (path, (self.frames - 1) * self.frame_s, cycles * step_s))
        self.dx, self.dy = min(xs) - x0, min(ys) - y0
        self.step_s = step_s
        self.i = -1
        self.a = self.b = {}
        self.grid = {}              # siatka odcinków sieci: na którym odcinku stoi phantom
        for e in net.active:
            for q, r in zip(e.pts, e.pts[1:]):
                for cx in range(int(min(q[0], r[0]) // 20), int(max(q[0], r[0]) // 20) + 1):
                    for cy in range(int(min(q[1], r[1]) // 20), int(max(q[1], r[1]) // 20) + 1):
                        self.grid.setdefault((cx, cy), []).append((e, q, r))

    def frame(self, i):
        out = {}
        line = self.lines[i + 1].strip()
        if line != "-":
            for rec in line.split(";"):
                k, x, y, m = rec.split(" ")
                out[int(k)] = (float(x) + self.dx, float(y) + self.dy, m)
        return out

    def nearest_edge(self, p):
        cx, cy = int(p[0] // 20), int(p[1] // 20)
        best = None
        for k in (1, 3):
            for i in range(cx - k, cx + k + 1):
                for j in range(cy - k, cy + k + 1):
                    for e, q, r in self.grid.get((i, j), ()):
                        d = _point_seg_dist(p, q, r)
                        if best is None or d < best[0]:
                            best = (d, e)
            if best is not None:
                return best[1]
        raise ValueError("osoba z zapisu ruchu jest dalej niż 60 m od sieci ścieżek: %s" % (p,))

    def place(self, model):
        """Położenia wszystkich osób w bieżącym cyklu (jak reflex track_place w GAML)."""
        x = model.cycle * self.step_s / self.frame_s + 1e-9
        i = int(x)
        f = x - i
        if i != self.i:
            self.a = self.b if self.i >= 0 and i == self.i + 1 else self.frame(i)
            self.b = self.frame(i + 1) if i + 1 < self.frames else self.a
            self.i = i
        for o in model.bots:
            o.known = o.present
            q = self.a.get(o.id)
            o.present = q is not None
            if q is not None:
                r = self.b.get(o.id, q)
                o.loc = (q[0] + f * (r[0] - q[0]), q[1] + f * (r[1] - q[1]))
                o.moving, o.outside = q[2] == "1", q[2] == "2"
                if dist(q, r) > 1e-9:
                    o.heading = math.atan2(r[1] - q[1], r[0] - q[0])
        if model.p["track_observers"] == "file":
            self.observe(model)

    def observe(self, model):
        P = model.bots
        for ph in model.phantoms:
            if ph.track_id is not None and (not P[ph.track_id].present or P[ph.track_id].outside):
                ph.track_id = None
        taken = {ph.track_id for ph in model.phantoms}
        for ph in model.phantoms:
            if ph.track_id is None:
                free = [o for o in P if o.present and not o.outside and o.id not in taken]
                o = next((o for o in free if o.moving), free[0] if free else None)
                if o is None:
                    continue        # w parku nie ma nikogo wolnego: phantom czeka
                ph.track_id = o.id
                taken.add(o.id)
                ph.where_were_they, ph.mem_level, ph.gaze = [], None, None
                ph.in_fear = False
                ph.vigilance = ph.adrenaline = ph.cortisol = float(model.p["initial_level"])
            else:
                ph.odo += dist(ph.loc, P[ph.track_id].loc)
            o = P[ph.track_id]
            ph.loc, ph.heading, ph.edge = o.loc, o.heading, self.nearest_edge(o.loc)


class Phantom(Mover):
    __slots__ = ("vigilance", "adrenaline", "cortisol", "total_adrenaline", "total_cortisol",
                 "total_vigilance", "where_are_they", "where_were_they", "fear_events", "fear", "weights",
                 "gaze", "look", "scan_phase", "mem_level", "mem_cycle", "jumps", "zself", "cgain", "dark_f", "company",
                 "track_id", "in_fear")

    def __init__(self, net, rng, speed, level):
        Mover.__init__(self, net, rng, speed)
        self.vigilance = level
        self.adrenaline = level
        self.cortisol = level
        self.total_adrenaline = 0.0
        self.total_cortisol = 0.0
        self.total_vigilance = 0.0
        self.where_are_they = []
        self.where_were_they = []
        self.fear_events = 0
        self.fear = {}          # własna pamięć strachu (fear_scope = "individual"): id odcinka -> wartość
        self.weights = None
        self.gaze = None        # kierunek spojrzenia (rad), Z4c; None = jeszcze nie ustawiony
        self.look = self.heading
        self.scan_phase = 0.0
        self.mem_level = None   # Z4d: ostatnia widziana strefa każdego bota
        self.mem_cycle = None   # Z4d: cykl, w którym bot był ostatnio widziany
        self.jumps = [0, 0, 0, 0, 0]   # liczba skoków strefy o 1, 2, 3, 4 (indeks = wielkość skoku)
        self.company = 0        # Z15: liczba spokojnych widocznych osób w ostatnim cyklu
        self.in_fear = False    # wariant B: czy trwa epizod strachu (adrenalina > próg w poprzednim cyklu)
        self.zself = 1.0        # płeć: mnożnik stref phantoma (kobieta: phantom_female_zone_factor)
        self.cgain = 1.0        # płeć: mnożnik cortisol_gain
        self.dark_f = 1.0       # płeć: mnożnik stref wobec bota w ciemności
        self.track_id = None    # ruch z pliku: numer osoby, którą jest phantom (None = żadna)

    def route_weights(self, model):
        # phantom: wspólny graf albo własne wagi z własnej pamięci strachu (fear_scope = "individual")
        return self.weights if model.p["fear_scope"] == "individual" else None

    def distance_number(self, model, q, zf=1.0):
        d = dist(self.loc, q)
        p = model.p
        if model.cone_half is not None:
            # Z4/Z4b: poza stożkiem widzenia (kąt od kierunku ruchu > fov_deg / 2) liczą się strefy "za plecami"
            off = abs((math.atan2(q[1] - self.loc[1], q[0] - self.loc[0]) - self.look + math.pi)
                      % (2 * math.pi) - math.pi)
            if off > model.cone_half:
                return self._rear_number(model, q, d)
        if d > p["public"]:
            return 0
        if model.lamps is not None and d > p["dark_detect_m"] and not model.lit(q):
            return 0
        if not model.obstacles.visible(self.loc, q, model._ignore):
            return 0
        if zf != 1.0:               # grupy i płeć: strefy × czynnik (dziecko, mężczyzna, phantom-kobieta; tylko z przodu)
            d = d / zf
        if self.dark_f != 1.0 and model.lamps is not None and not model.lit(q):
            d = d / self.dark_f     # płeć: phantom-kobieta wobec bota w ciemności
        if d <= p["intimate"]:
            return 4
        if d <= p["personal"]:
            return 3
        if d <= p["social"]:
            return 2
        return 1

    def _rear_number(self, model, q, d):
        """Strefy za plecami: promienie × rear_factor, tylko rear_zones stref od intymnej (Z4b)."""
        radii = model.rear_radii
        if not radii or d > radii[-1][1]:
            return 0
        p = model.p
        if model.lamps is not None and d > p["dark_detect_m"] and not model.lit(q):
            return 0
        if p["rear_masked"] and not model.obstacles.visible(self.loc, q, model._ignore):
            return 0
        for level, r in radii:
            if d <= r:
                return level
        return 0

    def required_vigilance(self):
        if not self.where_were_they:
            return 0.0
        total = 0.0
        jumps = self.jumps
        for was, now in zip(self.where_were_they, self.where_are_they):
            if was < now:
                diff = now - was
                total += diff * diff - 0.99
                jumps[diff] += 1
        return total

    def company_factor(self, model):
        """Z15: mnożnik czujności od spokojnych widocznych osób (strefa publiczna lub społeczna, bez zbliżenia)."""
        p = model.p
        c = 0
        if self.where_were_they:
            for was, now in zip(self.where_were_they, self.where_are_they):
                if 1 <= now <= 2 and now <= was:
                    c += 1
        self.company = c
        opt = float(p["company_opt"])
        if c == 0 or opt <= 0:
            return 1.0
        x = c / opt
        if p["company_shape"] == "inverted_u":
            return 1.0 - float(p["company_strength"]) * x * math.exp(1.0 - x)
        # nasycenie: 1 − exp(−ln3·x) = 2/3 przy c = company_opt, dąży do 1 przy tłoku
        return 1.0 - float(p["company_strength"]) * (1.0 - math.exp(-math.log(3.0) * x))

    def update_gaze(self, model):
        """Z4c: spojrzenie obraca się ku kierunkowi ruchu najwyżej o turn_rate_dps × krok, plus rozglądanie się."""
        p = model.p
        rate = float(p["turn_rate_dps"])
        if self.gaze is None or rate <= 0:
            self.gaze = self.heading
        else:
            d = (self.heading - self.gaze + math.pi) % (2 * math.pi) - math.pi
            if d > math.pi - 1.75e-9:   # zawrócenie o 180°: zawsze ta sama strona (jak w GAML), nie szum zaokrągleń
                d = -math.pi
            mx = math.radians(rate) * model.step_s
            self.gaze += max(-mx, min(mx, d))
        amp = float(p["scan_amp_deg"])
        self.look = self.gaze
        if amp > 0:
            t = model.cycle * model.step_s
            self.look += math.radians(amp) * math.sin(2 * math.pi * t / float(p["scan_period_s"]) + self.scan_phase)

    def remember(self, model):
        """Z4d: niewidoczny bot zachowuje ostatnią widzianą strefę przez memory_s sekund."""
        n = len(self.where_are_they)
        if self.mem_level is None or len(self.mem_level) != n:
            self.mem_level = [0] * n
            self.mem_cycle = [-10 ** 9] * n
        span = float(model.p["memory_s"]) / model.step_s
        now = self.where_are_they
        for i in range(n):
            if now[i] > 0:
                self.mem_level[i] = now[i]
                self.mem_cycle[i] = model.cycle
            elif model.cycle - self.mem_cycle[i] <= span:
                now[i] = self.mem_level[i]

    def fear_edges(self, model):
        """Odcinki, na które trafia depozyt strachu: bieżący, a przy fear_target = "junction" także pozostałe odcinki
        bliższego końca bieżącego odcinka, jeśli to skrzyżowanie (stopień >= 3) nie dalej niż fear_junction_m."""
        e = self.edge
        if model.p["fear_target"] != "junction":
            return (e,)
        net = model.net
        n = e.a if dist(net.nodes[e.a], self.loc) <= dist(net.nodes[e.b], self.loc) else e.b
        inc = {x.id: x for x in net.adj[n]}
        if len(inc) < 3 or dist(net.nodes[n], self.loc) > float(model.p["fear_junction_m"]):
            return (e,)
        inc.pop(e.id, None)
        return (e,) + tuple(inc[k] for k in sorted(inc))

    def update_psychophysiology(self, model):
        p = model.p
        model._ignore = model.obstacles.containing(self.loc)
        if model.cone_half is not None:
            self.update_gaze(model)
        zs = self.zself
        if model.tracks is None:
            self.where_are_they = [self.distance_number(model, b.loc, b.zf * zs) for b in model.bots]
        else:                       # ruch z pliku: tylko osoby w parku, bez samego siebie
            self.where_are_they = [self.distance_number(model, b.loc, b.zf * zs) if b.present and b.id != self.track_id else 0
                                   for b in model.bots]
        if float(p["memory_s"]) > 0:
            self.remember(model)
        if model.tracks is not None and self.where_were_they:
            for b in model.bots:    # wejście do parku to nie zbliżenie: pierwszy cykl osoby bez skoku strefy
                if not b.known:
                    self.where_were_they[b.id] = self.where_are_they[b.id]
        cc, ac = p["cortisol_cooldown"], p["adrenaline_cooldown"]
        if model.edge_L is not None and p["noise_on"] and p["noise_recovery_on"]:   # Moduł 9, N2: wolniejszy zanik w hałasie
            r = model.noise_r(model.edge_L[self.edge.id])
            cc, ac = 1.0 - (1.0 - cc) * r, 1.0 - (1.0 - ac) * r
        self.cortisol = self.cortisol * cc
        self.cortisol = self.cortisol + p["cortisol_gain"] * self.cgain * self.adrenaline / ((self.cortisol + 1.0) * (self.cortisol + 1.0))
        self.vigilance = self.required_vigilance()
        if p["company_on"]:
            self.vigilance *= self.company_factor(model)
        self.adrenaline = self.adrenaline * ac
        self.adrenaline = self.adrenaline + self.vigilance
        self.where_were_they = self.where_are_they
        feared = self.adrenaline > p["adrenaline_threshold"]
        if feared:
            if not any(dist(f[0], self.loc) <= p["fear_spacing"] for f in model.fears):
                model.fears.append((self.loc, int(min(255.0, 255.0 * self.adrenaline / 20.0))))
            # odłóż strach na odcinku, na którym stoi phantom (fear_memory odcinka = suma wszystkich phantomów);
            # wariant B: raz na epizod (fear_deposit_mode) i/lub na całe skrzyżowanie (fear_target)
            if p["fear_deposit_mode"] != "episode" or not self.in_fear:
                for e in self.fear_edges(model):
                    e.fear_memory += p["fear_deposit"]
                    self.fear[e.id] = self.fear.get(e.id, 0.0) + p["fear_deposit"]
            self.fear_events += 1
        self.in_fear = feared
        # mapa stresu: bodźce odebrane na odcinku, na którym phantom stoi w tym cyklu
        st = model.edge_stats[self.edge.id]
        st[0] += 1
        st[1] += self.adrenaline
        st[2] += self.vigilance
        if feared:
            st[3] += 1
        self.total_adrenaline += self.adrenaline
        self.total_cortisol += self.cortisol
        self.total_vigilance += self.vigilance


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------

SUMMARY_HEADER = ["bot_nb", "phantom_nb", "total_adrenaline", "total_cortisol", "total_vigilance"]


# ---------------------------------------------------------------------------
# Z14: siła społeczna 2D (odwzorowanie skilla pedestrian z GAMA 2025.6.4, model "advanced")
# ---------------------------------------------------------------------------

def _gama_angle_deg(a, b):
    """SpatialPunctal.angleInDegreesBetween({0,0}, a, b): kąt skierowany w stopniach, w przedziale 0–360."""
    na, nb = math.hypot(a[0], a[1]), math.hypot(b[0], b[1])
    if na == 0 or nb == 0:
        return 0.0
    c = round((a[0] * b[0] + a[1] * b[1]) / (na * nb), 10)
    ang = math.degrees(math.acos(max(-1.0, min(1.0, c))))
    r = ang if a[0] * b[1] - a[1] * b[0] > 0 else -ang
    while r < 0:
        r += 360
    while r > 360:
        r -= 360
    return r


def _norm(v):
    n = math.hypot(v[0], v[1])
    return (v[0] / n, v[1] / n) if n else (0.0, 0.0)


def sfm_avoid(model, a, loc, target, neighbors):
    """PedestrianSkill.avoidSFM: kierunek ruchu (wektor jednostkowy). Wzory i kolejność działań jak w GAMA,
    łącznie z tym, że cos() dostaje kąt w stopniach, a wektor n_ij jest modyfikowany w miejscu (fnorm, fsoc)."""
    p = model.p
    cur = a.vel
    sh = float(p["shoulder_length"])
    shoulderL = sh / 2.0 + float(p["minimal_distance"])
    dist0 = dist(loc, target)
    dt = model.step_s
    if dist0 == 0 or a.speed <= 0:
        return (0.0, 0.0)
    lam, gam, Ap, Bp = float(p["sfm_lambda"]), float(p["sfm_gamma"]), float(p["sfm_A_ped"]), float(p["sfm_B_ped"])
    k, kappa = float(p["sfm_k"]), float(p["sfm_kappa"])
    ei = _norm(cur)
    f = dist0 / min(a.speed, dist0 / dt)
    dv = ((target[0] - loc[0]) / f, (target[1] - loc[1]) / f)
    relax = float(p["sfm_relax"])
    fdest = ((dv[0] - cur[0]) / relax, (dv[1] - cur[1]) / relax)
    if ei == (0.0, 0.0):
        ei = fdest
    fx = fy = 0.0
    for o in neighbors:
        d = dist(a.loc, o.loc)
        if d <= 0:
            continue
        fact = Ap * math.exp((shoulderL + sh / 2.0 - d) / Bp)
        nx, ny = (a.loc[0] - o.loc[0]) / d, (a.loc[1] - o.loc[1]) / d
        phi = _gama_angle_deg(ei, (-nx, -ny))
        w = fact * (lam + (1 - lam) * (1 + math.cos(phi)) / 2.0)   # jak w GAMA: cos kąta w stopniach
        nx, ny = nx * w, ny * w                  # fnorm (ten sam obiekt co n_ij)
        tx, ty = -ny, nx
        ej = _norm(o.vel)
        if ei[0] * ej[0] + ei[1] * ej[1] <= 0:
            g = gam * math.hypot(nx, ny)
            nx, ny = nx + tx * g, ny + ty * g    # fsoc = fnorm + ftang (n_ij też)
        force = [nx, ny]
        omega = shoulderL + sh / 2.0 - d
        if omega > 0:
            force[0] += nx * omega * k
            force[1] += ny * omega * k
            ds = (o.vel[0] - cur[0]) * tx + (o.vel[1] - cur[1]) * ty
            force[0] += tx * omega * kappa * ds
            force[1] += ty * omega * kappa * ds
        fx += force[0]
        fy += force[1]
    return _norm((cur[0] + fdest[0] + fx, cur[1] + fdest[1] + fy))


def _in_free_space(model, e, q):
    a, b = e.pts[0], e.pts[-1]
    return min(_point_seg_dist(q, e.pts[i], e.pts[i + 1]) for i in range(len(e.pts) - 1)) <= model.edge_half[e.id]


def _closest_in_free_space(model, e, q):
    best, bp = 9e18, q
    for i in range(len(e.pts) - 1):
        a, b = e.pts[i], e.pts[i + 1]
        dx, dy = b[0] - a[0], b[1] - a[1]
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / L2))
        c = (a[0] + t * dx, a[1] + t * dy)
        d = dist(q, c)
        if d < best:
            best, bp = d, c
    h = model.edge_half[e.id] * (1 - 1e-9)
    if best <= h or best == 0:
        return q
    return (bp[0] + (q[0] - bp[0]) * h / best, bp[1] + (q[1] - bp[1]) * h / best)


def _project_on_edge(e, q):
    best, bs = 9e18, 0.0
    for i in range(len(e.pts) - 1):
        a, b = e.pts[i], e.pts[i + 1]
        dx, dy = b[0] - a[0], b[1] - a[1]
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / L2))
        d = dist(q, (a[0] + t * dx, a[1] + t * dy))
        if d < best:
            best, bs = d, e.cum[i] + t * math.sqrt(L2)
    return bs


def _seg_seg_dist(a, b, c, d):
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    if ((o1 > 0) != (o2 > 0)) and ((o3 > 0) != (o4 > 0)) and o1 * o2 < 0 and o3 * o4 < 0:
        return 0.0
    return min(_point_seg_dist(a, c, d), _point_seg_dist(b, c, d), _point_seg_dist(c, a, b), _point_seg_dist(d, a, b))


def _polyline_dist(P, Q):
    return min(_seg_seg_dist(P[i], P[i + 1], Q[j], Q[j + 1]) for i in range(len(P) - 1) for j in range(len(Q) - 1))


def _sfm_register(model, a, e, place=False):
    """PedestrianRoadSkill.register/unregister; place = True: jak w GAMA przy przejściu na kolejny punkt trasy
    agent spoza wolnej przestrzeni nowego odcinka trafia do najbliższego jej punktu."""
    if a.road is not None:
        model.on_edge[a.road.id].discard(a)
    a.road = e
    if e is not None:
        model.on_edge[e.id].add(a)
        if place and not _in_free_space(model, e, a.loc):
            a.loc = _closest_in_free_space(model, e, a.loc)


def sfm_virtual_path(model, a):
    """PedestrianSkill.compute_virtual_path: punkty trasy = wierzchołki odcinków trasy (bez pierwszego każdego
    odcinka) i punkt docelowy; trasa z bieżącego odcinka, po rzucie położenia na oś."""
    a.s = _project_on_edge(a.edge, a.loc)
    route = model.net.route((a.edge, a.s), a.target, a.route_weights(model))
    a.route_ver = model.graph_version
    if not route:
        a.wps = None
        return
    wps = []
    for e, s0, s1 in route:
        if s1 >= s0:
            inner = [e.pts[i] for i in range(1, len(e.pts) - 1) if s0 < e.cum[i] < s1]
        else:
            inner = [e.pts[i] for i in range(len(e.pts) - 2, 0, -1) if s1 < e.cum[i] < s0]
        for q in inner:
            wps.append((q, e))
        wps.append((e.point_at(s1)[0], e))
    a.wps, a.wpi = wps, 0
    _sfm_register(model, a, wps[0][1])
    if not _in_free_space(model, wps[0][1], a.loc):
        a.loc = _closest_in_free_space(model, wps[0][1], a.loc)


def _sfm_neighbors(model, a, e):
    out = []
    for eid in model.linked[e.id]:
        out.extend(model.on_edge[eid])
    return out


def _core_near(model, loc, r):
    """Twardy rdzeń sprawdza wszystkich agentów w promieniu r (zapytanie przestrzenne, jak at_distance w GAMA),
    niezależnie od rejestracji na odcinkach, która decyduje tylko o siłach."""
    return [o for o in model.walkers if abs(o.loc[0] - loc[0]) <= r and abs(o.loc[1] - loc[1]) <= r]


def _hard_block(a, loc, new, near, sh):
    """Pierwszy sąsiad, do którego ruch loc -> new zbliża na mniej niż shoulder_length (twardy rdzeń), albo None."""
    for o in near:
        if o is not a:
            dn = dist(new, o.loc)
            if dn < sh and dn < dist(loc, o.loc):
                return o
    return None


SIDESTEP_DEG = (30.0, 60.0, 90.0)


def _sidestep(model, a, e, loc, new, blk, near, sh):
    """Ruch zablokowany przez twardy rdzeń: ten sam krok obrócony o 30°, 60°, 90° najpierw w stronę przeciwną
    do blokującego (przy sąsiedzie dokładnie na wprost: w prawo), potem w drugą. Pierwszy krok, który mieści się
    w obrysie ścieżki i nie narusza rdzenia, wygrywa; brak takiego = stoi w miejscu (None)."""
    vx, vy = new[0] - loc[0], new[1] - loc[1]
    if vx == 0 and vy == 0:
        return None
    cr = vx * (blk.loc[1] - loc[1]) - vy * (blk.loc[0] - loc[0])   # > 0: blokujący po lewej
    first = -1.0 if cr >= 0 else 1.0                                 # -1 = obrót w prawo (zgodnie z zegarem)
    for sgn in (first, -first):
        for deg in SIDESTEP_DEG:
            t = math.radians(deg) * sgn
            c, s_ = math.cos(t), math.sin(t)
            q = (loc[0] + vx * c - vy * s_, loc[1] + vx * s_ + vy * c)
            if _in_free_space(model, e, q) and _hard_block(a, loc, q, near, sh) is None:
                return q
    return None


def sfm_walk(model, a):
    """Krok w przestrzeni ścieżki: PedestrianSkill.walk (_sfm_walk), a przy hard_core twardy rdzeń po kroku
    (_core_fix), dokładnie jak w GAML po do walk."""
    if a.wps:
        _sfm_walk(model, a)


def _core_fix(model, a, start):
    """Twardy rdzeń po kroku start -> a.loc (łącznie z przeliczeniem trasy i relokacjami skilla). Krok, który zbliża
    ciało na mniej niż shoulder_length do kogoś (i bliżej niż przed krokiem), jest obracany (_sidestep); gdy żaden
    obrót nie pasuje, agent wraca na start."""
    if a.loc == start:
        return
    sh = float(model.p["shoulder_length"])
    core = _core_near(model, start, sh + dist(start, a.loc))
    blk = _hard_block(a, start, a.loc, core, sh)
    if blk is None:
        return
    e = a.road if a.road is not None else a.edge
    q = _sidestep(model, a, e, start, a.loc, blk, core, sh)
    a.odo -= dist(start, a.loc)
    if q is None:
        a.loc, a.vel = start, (0.0, 0.0)
    else:
        a.loc, a.vel = q, (q[0] - start[0], q[1] - start[1])
        a.odo += dist(start, q)


def _sfm_walk(model, a):
    """PedestrianSkill.walk + walkWithForceModel (avoid_other = true, bez przeszkód: ściany = obrys ścieżki).
    Twardy rdzeń (hard_core): ruch, po którym ciało jest bliżej niż shoulder_length od innego i bliżej niż przed
    ruchem, poprawia potem _core_fix (po całym kroku, jak w GAML)."""
    p = model.p
    max_dist = a.speed * model.step_s
    tol = float(p["waypoint_tolerance"])
    pdet = float(p["proba_detour"])
    sh = float(p["shoulder_length"])
    percep = max(max_dist, float(p["ped_consideration_m"]))
    while True:
        target, e = a.wps[a.wpi]
        prev = a.loc
        loc = a.loc
        dist0 = dist(loc, target)
        if dist0 > 0:
            near = [o for o in _sfm_neighbors(model, a, e) if dist(o.loc, loc) <= percep]
            v = sfm_avoid(model, a, loc, target, near)
            v = (v[0] * dist0, v[1] * dist0)
            dT = math.hypot(v[0], v[1])
            new = loc
            if dT > 0:
                c = min(max_dist / dT, 1.0)
                new = (loc[0] + v[0] * c, loc[1] + v[1] * c)
            if not _in_free_space(model, e, new):
                new = _closest_in_free_space(model, e, new)
            accept = model.walk_rng.random() >= 1.0 - pdet or dist(new, target) <= dist(loc, target)
            if accept:
                a.vel = (new[0] - loc[0], new[1] - loc[1])
                a.odo += math.hypot(a.vel[0], a.vel[1])
                a.loc = new
            else:
                a.vel = (0.0, 0.0)
        a.edge = e
        if dist(a.loc, target) <= tol:
            if a.wpi < len(a.wps) - 1:
                a.wpi += 1
                _sfm_register(model, a, a.wps[a.wpi][1], place=True)
                max_dist -= dist(a.loc, prev)
                if max_dist > 0:
                    continue
            else:
                _sfm_register(model, a, None)
                a.wps = None
        break


class Model:
    def __init__(self, params=None, seed=None, roads=None, obstacles=None, boundary=None, extras=None):
        self.p = resolved_params(params)
        self.visit_info = None
        if self.p["bot_count_mode"] != "fixed":
            self._visit_bot_count()
        if extras is None:
            extras = getattr(roads, "extras", None) or {}
        self.seed = seed if seed is not None else random.randrange(1 << 30)
        self.rng = random.Random(self.seed)
        p = self.p
        if roads is None:
            roads, obstacles, boundary = generate_park(int(p["park_seed"]), float(p["park_width"]),
                                                       float(p["park_height"]), int(p["park_bushes"]))
            self.source = "generated"
        else:
            self.source = "file"
        roads, obstacles, boundary, extras = self._normalize(roads, obstacles or [], boundary or [], extras)
        self.winter_removed = 0
        self.sfm = False
        self.planting_info = {}
        if p["planting"] == "controlled":
            obstacles, self.planting_info = plant_bushes(roads, p)
        elif p["planting"] == "none":
            obstacles = []
        if p["season"] == "winter":
            obstacles = self._winter(obstacles, extras.get("obstacle_leaf") if p["planting"] == "default" else None)
        self.boundary = boundary
        self.net = Network(roads, largest_component=bool(p["largest_component"]))
        self.obstacles = Obstacles(obstacles)
        self.bot_weights = None if p["bot_graph"] == "weighted" else self.net.lengths
        # Z4/Z4b: stożek widzenia; None = okręgi jak dotąd
        fov = float(p["fov_deg"])
        self.cone_half = math.radians(fov) / 2 if fov < 360.0 else None
        rf = float(p["rear_factor"])
        self.rear_radii = [(lv, p[k] * rf) for lv, k in ((4, "intimate"), (3, "personal"), (2, "social"), (1, "public"))
                           ][:int(p["rear_zones"])]
        # Z5: lampy (indeks siatki); None = bez ciemności
        self.lamps = None
        self.lamp_points = extras.get("lamps") or []
        if p["dark_on"]:
            c = max(float(p["lamp_radius"]), 1e-6)
            self.lamps = {}
            for q in self.lamp_points:
                self.lamps.setdefault((int(math.floor(q[0] / c)), int(math.floor(q[1] / c))), []).append(q)
        # Z12: drogi rowerowe (bike_paths_only)
        self.bike_edges = []
        self.bike_weights = None
        # [cykle phantoma na odcinku, suma adrenaliny, suma czujności, epizody lęku]
        self.edge_stats = [[0, 0.0, 0.0, 0] for _ in self.net.edges]
        self.isovist_edges = None
        self._ignore = set()
        self.step_s = float(p["step_min"]) * 60.0
        self.cycle = 0
        self.graph_version = 0
        self.finished = False
        self.fears = []
        self.summary_rows = []
        self.history = []   # (cycle, adrenaline, cortisol, vigilance) phantoma 0
        kmh = 1000.0 / 3600.0
        self.bots = []
        self.tracks = None
        if p["track_on"]:           # ruch z pliku: osoby z zapisu zamiast botów (nic się nie losuje)
            self.tracks = Tracks(p["track_file"], self.net, self.step_s, int(p["end_cycle"]))
            self.bots = [TrackPerson(i) for i in range(self.tracks.n)]
            p["bot_nb"] = self.tracks.n
        for _ in range(0 if p["track_on"] else int(p["bot_nb"])):
            sp = float(p["bot_speed_kmh"]) * kmh + self.rng.gauss(0.0, float(p["bot_speed_sd"]))
            self.bots.append(Mover(self.net, self.rng, max(0.0, sp)))
        self.phantoms = [Phantom(self.net, self.rng, float(p["phantom_speed_kmh"]) * kmh, float(p["initial_level"]))
                         for _ in range(int(p["phantom_nb"]))]
        self._assign_bot_types(extras.get("bike_lines") or [])
        if p["sex_on"]:
            self._setup_sex()
        self._setup_space(extras.get("width_lines") or [])
        self._setup_env(extras.get("env_lines") or [])
        self._setup_sun(extras.get("shade_lines") or [])
        self.group_leads = []
        if p["bot_group_on"]:
            self._setup_bot_groups()
        if float(p["scan_amp_deg"]) > 0:
            srng = random.Random(self.seed ^ 0x6A2E)
            for ph in self.phantoms:
                ph.scan_phase = srng.uniform(0.0, 2 * math.pi)
        self.rebuild_graph()

    def _setup_env(self, env_lines):
        """Moduł 9: hałas (noise_db) i liczba atraktorów (att_stop_n) każdego odcinka z najbliższej linii danych
        (środek odcinka < BIKE_MATCH_M od linii), N1 (mnożnik wagi trasy); R3 ma osobny generator."""
        p = self.p
        self.noise_w = None
        self.edge_L = None
        self.edge_stop = None
        self.env_rng = None
        self.env_stops = 0
        on_n, on_a = bool(p["noise_on"]), bool(p["att_stop_on"])
        if not (on_n or on_a):
            return
        if float(p["noise_r_hi"]) <= float(p["noise_r_lo"]) or not 0.0 <= float(p["noise_r_min"]) <= 1.0:
            raise ValueError("Moduł 9: noise_r_hi > noise_r_lo i 0 <= noise_r_min <= 1")
        if not (0.0 <= float(p["att_stop_min_s"]) <= float(p["att_stop_max_s"]) and 0.0 <= float(p["att_stop_p"]) <= 1.0):
            raise ValueError("Moduł 9: 0 <= att_stop_min_s <= att_stop_max_s, att_stop_p w [0, 1]")
        L0 = float(p["noise_default_db"])
        self.edge_L = [L0] * len(self.net.edges)
        self.edge_stop = [0] * len(self.net.edges)
        if env_lines:
            idxs = [(SegIndex(parts, cell=10.0), L, n) for parts, L, n in env_lines]
            for e in self.net.edges:
                mid = e.point_at(e.length / 2)[0]
                best = min(((ix.nearest(mid, limit=5.0), i) for i, (ix, _L, _n) in enumerate(idxs)), default=(9e9, -1))
                if best[0] < BIKE_MATCH_M:
                    _ix, L, n = idxs[best[1]]
                    if L is not None:
                        self.edge_L[e.id] = L
                    self.edge_stop[e.id] = n
        if on_n and float(p["noise_beta_path"]) > 0:
            b, l0 = float(p["noise_beta_path"]), float(p["noise_l0"])
            self.noise_w = [math.exp(b * max(0.0, L - l0)) for L in self.edge_L]
            self.net.noise_w = self.noise_w
            if self.bot_weights is not None and p["noise_bots_avoid"]:   # boty (bot_graph = plain): długość × hałas
                self.bot_weights = [x * k for x, k in zip(self.net.lengths, self.noise_w)]
        if on_a:
            self.env_rng = random.Random(self.seed * 7919 + 9)

    def _setup_sun(self, shade_lines):
        """T5: cień odcinka z najbliższej linii danych (środek odcinka < BIKE_MATCH_M), mnożnik wagi trasy
        1 + (β − 1) · s składany z hałasem (N1) w noise_w; bez losowania. β = 1: nic się nie zmienia."""
        p = self.p
        self.sun_w = None
        self.edge_shade = None
        self.edge_shade_both = None
        if not p["route_sun_on"]:
            return
        b, rho = float(p["route_sun_beta"]), float(p["route_sun_tree_rho"])
        if b <= 0 or not 0.0 <= rho <= 1.0:
            raise ValueError("T5: route_sun_beta > 0, route_sun_tree_rho w [0, 1]")
        k = 1 if p["season"] == "winter" else 0
        self.edge_shade = [float(p["path_shade_default"])] * len(self.net.edges)
        self.edge_shade_both = [(self.edge_shade[0], self.edge_shade[0])] * len(self.net.edges) if self.net.edges else []
        if shade_lines:
            idxs = [(SegIndex(parts, cell=10.0), sh) for parts, *sh in shade_lines]
            for e in self.net.edges:
                mid = e.point_at(e.length / 2)[0]
                best = min(((ix.nearest(mid, limit=5.0), i) for i, (ix, _s) in enumerate(idxs)), default=(9e9, -1))
                if best[0] < BIKE_MATCH_M:
                    self.edge_shade[e.id] = idxs[best[1]][1][k]
                    self.edge_shade_both[e.id] = tuple(idxs[best[1]][1])
        if b == 1.0:
            return
        self.sun_w = [1.0 + (b - 1.0) * (1.0 - rho * sh) for sh in self.edge_shade]   # s = 1 − ρ·cień (Melnikov 2022)
        self.noise_w = (self.sun_w if self.noise_w is None
                        else [x * y for x, y in zip(self.noise_w, self.sun_w)])   # mnożnik trasy: hałas × słońce
        self.net.noise_w = self.noise_w
        if self.bot_weights is not None and p["route_sun_bots"]:
            self.bot_weights = [x * k2 for x, k2 in zip(self.bot_weights, self.sun_w)]

    def noise_r(self, L):
        """N2: mnożnik tempa zaniku stresu przy poziomie L (dB): 1 do noise_r_lo, liniowo do noise_r_min."""
        p = self.p
        lo, hi = float(p["noise_r_lo"]), float(p["noise_r_hi"])
        t = min(1.0, max(0.0, (L - lo) / (hi - lo)))
        return 1.0 - t * (1.0 - float(p["noise_r_min"]))

    def env_stop_check(self, a):
        """R3: po ruchu, przy wejściu na nowy odcinek, postój z p = 1 − (1 − att_stop_p)^n przez U(min, max) s."""
        e = a.road if (self.sfm and a.road is not None) else a.edge
        if e is a.stop_edge:
            return
        a.stop_edge = e
        n = self.edge_stop[e.id] if e is not None else 0
        p = self.p
        if n and self.env_rng.random() < 1.0 - (1.0 - float(p["att_stop_p"])) ** n:
            sec = self.env_rng.uniform(float(p["att_stop_min_s"]), float(p["att_stop_max_s"]))
            a.stop_left = max(1, int(math.floor(sec / self.step_s + 0.5)))
            self.env_stops += 1

    def _assign_bot_types(self, bike_lines):
        """Z3b, Z12: typy botów losowane osobnym generatorem po utworzeniu wszystkich agentów,
        więc przy udziałach 0 nic się nie losuje, a self.rng zostaje jak dotąd."""
        p = self.p
        so, sr, sb = float(p["bot_older_share"]), float(p["bot_run_share"]), float(p["bot_bike_share"])
        if so + sr + sb <= 0:
            return
        kmh = 1000.0 / 3600.0
        prng = random.Random(self.seed ^ 0x5EED)
        for b in self.bots:
            u = prng.random()
            if u < sr:
                b.kind = "run"
                b.speed = max(0.0, float(p["bot_run_speed_kmh"]) * kmh + prng.gauss(0.0, float(p["bot_run_speed_sd"])))
            elif u < sr + sb:
                b.kind = "bike"
                b.speed = max(0.0, float(p["bot_bike_speed_kmh"]) * kmh + prng.gauss(0.0, float(p["bot_bike_speed_sd"])))
            elif u < sr + sb + so:
                b.kind = "older"
                b.speed *= float(p["bot_older_speed_factor"])
        if sb > 0 and p["bike_paths_only"]:
            idx = SegIndex(bike_lines, cell=10.0) if bike_lines else None
            active = {e.id for e in self.net.active}
            self.bike_edges = [e for e in self.net.edges if e.id in active and idx is not None
                               and idx.nearest(e.point_at(e.length / 2)[0], limit=5.0) < BIKE_MATCH_M]
            if self.bike_edges:
                bike = {e.id for e in self.bike_edges}
                # poza drogą rowerową waga ×1000: rowerzysta przejedzie tamtędy tylko, gdy nie ma innej drogi
                self.bike_weights = [L if i in bike else L * 1000.0 for i, L in enumerate(self.net.lengths)]
                for b in self.bots:
                    if b.kind == "bike":
                        e = self.bike_edges[prng.randrange(len(self.bike_edges))]
                        b.edge, b.s = e, prng.uniform(0.0, e.length)
                        b.loc, b.heading = e.point_at(b.s)
                        b.target, b.target_loc, b.route = (e, b.s), b.loc, None

    def _setup_sex(self):
        """Płeć: boty piesze (walk, older; biegacze i rowerzyści też dostają płeć, bez zmiany prędkości) z osobnego
        generatora (seed ^ 0x5E70); bot-mężczyzna: zf = male_zone_factor; phantom wg phantom_sex. Przy wyłączonej
        płci nic się nie losuje."""
        p = self.p
        if not 0.0 <= float(p["bot_female_share"]) <= 1.0:
            raise ValueError("bot_female_share w [0, 1]")
        for k in ("male_zone_factor", "phantom_female_zone_factor", "phantom_female_cortisol_gain", "dark_female_factor",
                  "speed_factor_female", "speed_factor_female_older"):
            if float(p[k]) <= 0:
                raise ValueError("%s > 0" % k)
        if str(p["phantom_sex"]) not in ("F", "M"):
            raise ValueError("phantom_sex: F albo M")
        srng = random.Random(self.seed ^ 0x5E70)
        for b in self.bots:
            b.sex = "F" if srng.random() < float(p["bot_female_share"]) else "M"
            if b.sex == "M":
                b.zf = float(p["male_zone_factor"])
            elif b.kind == "walk":
                b.speed *= float(p["speed_factor_female"])
            elif b.kind == "older":
                b.speed *= float(p["speed_factor_female_older"])
        if str(p["phantom_sex"]) == "F":
            for ph in self.phantoms:
                ph.sex = "F"
                ph.speed *= float(p["speed_factor_female"])
                ph.zself = float(p["phantom_female_zone_factor"])
                ph.cgain = float(p["phantom_female_cortisol_gain"])
                ph.dark_f = float(p["dark_female_factor"])
        else:
            for ph in self.phantoms:
                ph.sex = "M"

    def _setup_bot_groups(self):
        """Grupy: podział pieszych botów (walk, older) na jednostki wg bot_group_shares; w grupie 2+ z p =
        bot_child_share 1 (para) albo 1–2 (grupa 3+) miejsca zajmują dzieci-boty dodane ponad bot_nb.
        Osobny generator (seed ^ 0x6A0F): przy wyłączonych grupach nic się nie losuje."""
        p = self.p
        try:
            sh = [float(x) for x in str(p["bot_group_shares"]).replace(";", ",").split(",") if x.strip()]
        except ValueError:
            raise ValueError("bot_group_shares: liczby oddzielone przecinkami")
        if not sh or any(x < 0 for x in sh) or sum(sh) <= 0:
            raise ValueError("bot_group_shares: nieujemne udziały o dodatniej sumie")
        tot = sum(sh)
        sh = [x / tot for x in sh]
        grng = random.Random(self.seed ^ 0x6A0F)
        kmh = 1000.0 / 3600.0
        pool = [b for b in self.bots if b.kind in ("walk", "older")]
        grng.shuffle(pool)
        i = 0
        while i < len(pool):
            u, k, acc = grng.random(), len(sh), 0.0
            for j, x in enumerate(sh):
                acc += x
                if u < acc:
                    k = j + 1
                    break
            nchild = 0
            if k >= 2 and grng.random() < float(p["bot_child_share"]):
                nchild = 1 if k == 2 else grng.randint(1, 2)
            adults = pool[i:i + k - nchild]
            i += k - nchild
            if len(adults) + nchild < 2:
                continue
            lead = adults[0]
            kids = []
            for _ in range(nchild):
                c = Mover(self.net, grng, 0.0)
                c.kind = "child"
                c.zf = float(p["child_zone_factor"])
                c.speed = max(0.0, (float(p["bot_speed_kmh"]) * kmh + grng.gauss(0.0, float(p["bot_speed_sd"])))
                              * float(p["bot_child_speed_factor"]))
                kids.append(c)
            self.bots.extend(kids)
            n = len(adults) + nchild
            lead.speed = min(b.speed for b in adults + kids) * max(0.05, 1.0 - float(p["bot_group_speed_penalty"]) * (n - 1))
            lead.followers = adults[1:] + kids
            for f in lead.followers:
                f.lead = lead
                f.follow(lead)
            self.group_leads.append(lead)
        if self.sfm:                 # członkowie poza siłą społeczną i twardym rdzeniem (idą w miejscu lidera)
            self.walkers = [a for a in self.walkers if a.lead is None]

    def _visit_bot_count(self):
        """W-k: bot_nb i bot_older_share z puli i wzoru udziału (przed tworzeniem botów)."""
        v = visit_counts(self.p)
        self.visit_info = v
        self.p["bot_nb"] = v["n"]
        rest = float(self.p["bot_run_share"]) + float(self.p["bot_bike_share"])
        if v["n"] > 0:                                    # starsi jako udział wszystkich botów (obok biegaczy i rowerzystów)
            self.p["bot_older_share"] = min(1.0 - rest, v["n_older"] / v["n"])

    def _setup_space(self, width_lines):
        """Z14: połowa szerokości każdego odcinka (właściwość width, gdy środek odcinka leży ≤ 3 m od takiej linii;
        inaczej path_width_m), sąsiedztwo odcinków (wspólny węzeł) i rejestr agentów na odcinkach."""
        p = self.p
        self.sfm = bool(p["path_space"])
        if not self.sfm:
            return
        w0 = float(p["path_width_m"])
        self.edge_half = [w0 / 2.0] * len(self.net.edges)
        if width_lines:
            idxs = [(SegIndex(parts, cell=10.0), w) for parts, w in width_lines]
            for e in self.net.edges:
                mid = e.point_at(e.length / 2)[0]
                best = min(((ix.nearest(mid, limit=5.0), w) for ix, w in idxs), default=(9e9, w0))
                if best[0] < BIKE_MATCH_M:
                    self.edge_half[e.id] = best[1] / 2.0
        self.linked = self._linked_edges()
        self.on_edge = [set() for _ in self.net.edges]
        self.walk_rng = random.Random(self.seed ^ 0x5F3)   # proba_detour, osobny generator
        self.walkers = self.bots + self.phantoms
        # start w losowym miejscu przekroju ścieżki (na osi wszyscy szliby gęsiego i zderzali się czołowo)
        # (do 20 prób, by nie zacząć bliżej niż shoulder_length od już ustawionych)
        sh = float(p["shoulder_length"])
        placed = []
        for a in self.bots + self.phantoms:
            h = max(0.0, self.edge_half[a.edge.id] - sh / 2.0)
            base = a.loc
            for _ in range(20):
                off = self.walk_rng.uniform(-h, h)
                a.loc = (base[0] - math.sin(a.heading) * off, base[1] + math.cos(a.heading) * off)
                if all(dist(a.loc, q) >= sh for q in placed):
                    break
            placed.append(a.loc)

    def _linked_edges(self):
        """Jak build_intersection_areas w GAMA: odcinki, których wolne przestrzenie (bufory o połowie szerokości)
        się przecinają, łącznie z samym odcinkiem."""
        E = self.net.edges
        box = []
        for e in E:
            xs, ys, h = [q[0] for q in e.pts], [q[1] for q in e.pts], self.edge_half[e.id]
            box.append((min(xs) - h, min(ys) - h, max(xs) + h, max(ys) + h))
        cell = 20.0
        grid = {}
        for i, b in enumerate(box):
            for gx in range(int(math.floor(b[0] / cell)), int(math.floor(b[2] / cell)) + 1):
                for gy in range(int(math.floor(b[1] / cell)), int(math.floor(b[3] / cell)) + 1):
                    grid.setdefault((gx, gy), []).append(i)
        out = [{i} for i in range(len(E))]
        seen = set()
        for ids in grid.values():
            for x in range(len(ids)):
                for y in range(x + 1, len(ids)):
                    i, j = ids[x], ids[y]
                    if (i, j) in seen:
                        continue
                    seen.add((i, j))
                    bi, bj = box[i], box[j]
                    if bi[0] > bj[2] or bj[0] > bi[2] or bi[1] > bj[3] or bj[1] > bi[3]:
                        continue
                    if _polyline_dist(E[i].pts, E[j].pts) <= self.edge_half[i] + self.edge_half[j]:
                        out[i].add(j)
                        out[j].add(i)
        return [sorted(o) for o in out]

    def _winter(self, obstacles, leafs):
        """Z6: zimą znikają przeszkody leaf_cycle = deciduous; przeszkody bez leaf_cycle zostają z prawdopodobieństwem
        bush_evergreen_share (jedno losowanie na przeszkodę z generatora planting_seed, więc położenia są te same
        co latem, a mniejszy udział to podzbiór większego). Inna wartość leaf_cycle (evergreen, mixed, ...) zostaje."""
        share = float(self.p["bush_evergreen_share"])
        wrng = random.Random(int(self.p["planting_seed"]) * 1000003 + 0x317E)
        keep = []
        for i, ob in enumerate(obstacles):
            u = wrng.random()
            leaf = leafs[i] if leafs and i < len(leafs) else None
            if leaf == "deciduous":
                continue
            if leaf is None and u >= share:
                continue
            keep.append(ob)
        self.winter_removed = len(obstacles) - len(keep)
        return keep

    def lit(self, q):
        """Z5: czy punkt jest w kręgu którejś lampy."""
        r = float(self.p["lamp_radius"])
        ci, cj = int(math.floor(q[0] / r)), int(math.floor(q[1] / r))
        for i in (ci - 1, ci, ci + 1):
            for j in (cj - 1, cj, cj + 1):
                for L in self.lamps.get((i, j), ()):
                    if (L[0] - q[0]) ** 2 + (L[1] - q[1]) ** 2 <= r * r:
                        return True
        return False

    @staticmethod
    def _normalize(roads, obstacles, boundary, extras=None):
        feats = [("roads", roads)] + [("obstacles", o) for o in obstacles] + [("boundary", boundary)]
        # współrzędne w metrach (stopnie rzutuje wcześniej load_inputs); przesunięcie do (0, 0) jak envelope w GAMA
        pts = [p for _k, parts in feats for part in parts for p in part]
        x0 = min(p[0] for p in pts)
        y0 = min(p[1] for p in pts)
        feats = [(k, [[(x - x0, y - y0) for x, y in part] for part in parts]) for k, parts in feats]
        # lampy i drogi rowerowe przesunięte o to samo (nie wpływają na x0, y0)
        ex = dict(extras or {})
        if ex.get("lamps"):
            ex["lamps"] = [(x - x0, y - y0) for x, y in ex["lamps"]]
        if ex.get("bike_lines"):
            ex["bike_lines"] = [[(x - x0, y - y0) for x, y in part] for part in ex["bike_lines"]]
        if ex.get("width_lines"):
            ex["width_lines"] = [([[(x - x0, y - y0) for x, y in part] for part in parts], w)
                                 for parts, w in ex["width_lines"]]
        if ex.get("env_lines"):
            ex["env_lines"] = [([[(x - x0, y - y0) for x, y in part] for part in parts], L, n)
                               for parts, L, n in ex["env_lines"]]
        if ex.get("shade_lines"):
            ex["shade_lines"] = [([[(x - x0, y - y0) for x, y in part] for part in parts], a, b)
                                 for parts, a, b in ex["shade_lines"]]
        return feats[0][1], [f[1] for f in feats[1:-1]], feats[-1][1], ex

    # --- reflexy globalne ---
    def rebuild_graph(self):
        beta = float(self.p["aversion_strength"])
        self.net.reweight(beta)
        if self.p["fear_scope"] == "individual":
            for ph in self.phantoms:
                w = list(self.net.lengths)
                for eid, f in ph.fear.items():
                    w[eid] = self.net.lengths[eid] * (1.0 + beta * f)
                if self.noise_w is not None:
                    w = [x * k for x, k in zip(w, self.noise_w)]
                ph.weights = w
        self.graph_version += 1

    def update_aversion(self):
        decay = float(self.p["fear_decay"])
        for e in self.net.edges:
            e.fear_memory *= decay
        for ph in self.phantoms:
            for eid in ph.fear:
                ph.fear[eid] *= decay
        self.rebuild_graph()

    def save_results(self):
        for ph in self.phantoms:
            self.summary_rows.append([int(self.p["bot_nb"]), int(self.p["phantom_nb"]),
                                      ph.total_adrenaline, ph.total_cortisol, ph.total_vigilance])

    def step(self):
        if self.finished:
            return False
        p = self.p
        if self.cycle >= int(p["end_cycle"]):
            self.finished = True
            return False
        if self.cycle % int(p["reweight_every"]) == 0:
            self.update_aversion()
        if self.cycle == int(p["end_cycle"]) - 1:
            self.save_results()
        stops = self.env_rng is not None
        if self.tracks is not None:
            self.tracks.place(self)
        for b in self.bots if self.tracks is None else ():
            if b.lead is not None:            # grupy: członek idzie z liderem
                continue
            if stops and b.stop_left > 0:     # Moduł 9, R3: postój przy atraktorze
                b.stop_left -= 1
                continue
            b.normal_move(self)
            if stops:
                self.env_stop_check(b)
            for f in b.followers:
                f.follow(b)
        from_file = self.tracks is not None and p["track_observers"] == "file"
        for ph in self.phantoms:
            if from_file and ph.track_id is None:
                continue
            ph.update_psychophysiology(self)
            if from_file:                     # ruch z pliku: położenie ustawia Tracks.place
                continue
            if stops and ph.stop_left > 0:
                ph.stop_left -= 1
                continue
            ph.normal_move(self)
            if stops:
                self.env_stop_check(ph)
        if self.phantoms:
            ph = self.phantoms[0]
            self.history.append((self.cycle, ph.adrenaline, ph.cortisol, ph.vigilance))
        self.cycle += 1
        return True

    def run(self, cycles=None):
        target = int(self.p["end_cycle"]) if cycles is None else self.cycle + cycles
        while self.cycle < target and self.step():
            pass
        return self

    # --- eksport ---
    def summary_csv(self):
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(SUMMARY_HEADER)
        w.writerows(self.summary_rows)
        return buf.getvalue()

    def timeseries_csv(self):
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["cycle", "adrenaline", "cortisol", "vigilance"])
        w.writerows(self.history)
        return buf.getvalue()

    def fear_csv(self):
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["edge_id", "length_m", "fear_memory", "weight"])
        for e in self.net.edges:
            w.writerow([e.id, round(e.length, 3), e.fear_memory, e.weight])
        return buf.getvalue()

    def edge_csv(self):
        """Mapa stresu i widoczności na odcinkach."""
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["edge_id", "length_m", "phantom_cycles", "mean_adrenaline", "vigilance_sum",
                    "fear_events", "fear_memory", "weight", "isovist_area_m2", "isovist_mean_ray_m", "isovist_blocked_share"])
        for e in self.net.edges:
            v, a, g, f = self.edge_stats[e.id]
            iso = self.isovist_edges[e.id] if self.isovist_edges else ("", "", "")
            w.writerow([e.id, round(e.length, 3), v, round(a / v, 4) if v else "", round(g, 4), f,
                        round(e.fear_memory, 4), round(e.weight, 3)] +
                       [round(x, 3) if x != "" else "" for x in iso])
        return buf.getvalue()

    def compute_isovists(self):
        p = self.p
        self.isovist_edges = isovist_by_edge(self.net, self.obstacles, float(p["isovist_radius"]),
                                             float(p["isovist_spacing"]), int(p["isovist_rays"]))
        return self.isovist_edges

    def isovist_comparison(self, min_cycles=30):
        """Spearman: widoczność odcinka vs stres na nim (odcinki odwiedzone co najmniej min_cycles cykli)."""
        if self.isovist_edges is None:
            self.compute_isovists()
        rows = [(self.isovist_edges[i], st) for i, st in enumerate(self.edge_stats) if st[0] >= min_cycles]
        area = [r[0][0] for r in rows]
        blocked = [r[0][2] for r in rows]
        adr = [r[1][1] / r[1][0] for r in rows]
        vig = [r[1][2] / r[1][0] for r in rows]
        fear = [r[1][3] / r[1][0] for r in rows]
        return {
            "n_edges": len(rows),
            "rho_area_adrenaline": spearman(area, adr),
            "rho_area_vigilance": spearman(area, vig),
            "rho_area_fear": spearman(area, fear),
            "rho_blocked_adrenaline": spearman(blocked, adr),
            "rho_blocked_vigilance": spearman(blocked, vig),
            "rho_blocked_fear": spearman(blocked, fear),
        }

    def metrics(self):
        ph = self.phantoms[0] if self.phantoms else None
        fear = [e.fear_memory for e in self.net.edges]
        stress = [st[1] / st[0] for st in self.edge_stats if st[0] >= 30]
        return {
            "cycle": self.cycle,
            "adrenaline": ph.adrenaline if ph else 0.0,
            "cortisol": ph.cortisol if ph else 0.0,
            "vigilance": ph.vigilance if ph else 0.0,
            "total_adrenaline": ph.total_adrenaline if ph else 0.0,
            "total_cortisol": ph.total_cortisol if ph else 0.0,
            "total_vigilance": ph.total_vigilance if ph else 0.0,
            "fear_events": ph.fear_events if ph else 0,
            "fear_markers": len(self.fears),
            "feared_edges": sum(1 for f in fear if f > 0.01),
            "max_fear_memory": max(fear) if fear else 0.0,
            "n_bushes": len(self.obstacles.polygons),
            "bush_area": round(sum(ring_area(r[0]) for r in self.obstacles.polygons), 1),
            # rozkład stresu w przestrzeni: odchylenie standardowe średniej adrenaliny między odcinkami
            "edge_stress_sd": _sd(stress),
            # profile wieku: wolniejszy phantom przechodzi mniej, więc porównania na km (propozycje, 3.1)
            "phantom_km": round(ph.odo / 1000.0, 4) if ph else 0.0,
            "adrenaline_per_km": ph.total_adrenaline / (ph.odo / 1000.0) if ph and ph.odo > 0 else 0.0,
            "fear_events_per_km": ph.fear_events / (ph.odo / 1000.0) if ph and ph.odo > 0 else 0.0,
            "bots_older": sum(1 for b in self.bots if b.kind == "older"),
            "bots_run": sum(1 for b in self.bots if b.kind == "run"),
            "bots_bike": sum(1 for b in self.bots if b.kind == "bike"),
            "n_lamps": len(self.lamp_points),
            "winter_removed": self.winter_removed,
            # rozkład wielkości skoków strefy (artefakt drabiny stref: same skoki o 2+ przy zmienionych strefach)
            "jumps_1": ph.jumps[1] if ph else 0, "jumps_2": ph.jumps[2] if ph else 0,
            "jumps_3": ph.jumps[3] if ph else 0, "jumps_4": ph.jumps[4] if ph else 0,
        }

    # --- dane do przeglądarki ---
    def network_json(self):
        r = lambda v: round(v, 2)
        active = {e.id for e in self.net.active}
        xs = [p[0] for e in self.net.edges for p in e.pts]
        ys = [p[1] for e in self.net.edges for p in e.pts]
        return json.dumps({
            "edges": [[[r(x), r(y)] for x, y in e.pts] for e in self.net.edges],
            "active": [1 if e.id in active else 0 for e in self.net.edges],
            "obstacles": [[[r(x), r(y)] for x, y in rings[0]] for rings in self.obstacles.polygons],
            "boundary": [[[r(x), r(y)] for x, y in ring] for ring in self.boundary],
            "bbox": [0.0, 0.0, max(xs), max(ys)],
            "n_edges": len(self.net.edges), "n_nodes": len(self.net.nodes),
            "n_components": self.net.n_components(), "length": r(self.net.total_len),
            "source": self.source,
            "planting": self.planting_info,
        })

    def _zone_polys(self, loc, rays=180):
        """Strefy publiczna i społeczna przycięte przeszkodami (jak masked_by w GAMA), tylko do rysowania."""
        if not self.obstacles.polygons:
            return None
        pub, soc = float(self.p["public"]), float(self.p["social"])
        lengths = ray_lengths(loc, self.obstacles, pub, rays, self.obstacles.containing(loc))
        out = []
        for rad in (pub, soc):
            pts = []
            for k, L in enumerate(lengths):
                a = 2 * math.pi * k / rays
                d = min(L, rad)
                pts += [round(loc[0] + d * math.cos(a), 2), round(loc[1] + d * math.sin(a), 2)]
            out.append(pts)
        return out

    def snapshot_json(self):
        r = lambda v: round(v, 2)
        p = self.p
        return json.dumps({
            "cycle": self.cycle, "finished": self.finished,
            "bots": [[r(b.loc[0]), r(b.loc[1]), round(b.heading, 2)] for b in self.bots
                     if self.tracks is None or b.present],
            "phantoms": [[r(ph.loc[0]), r(ph.loc[1]), round(ph.heading, 2)] for ph in self.phantoms],
            "zones": [p["intimate"], p["personal"], p["social"], p["public"]],
            "zone_polys": [self._zone_polys(ph.loc) for ph in self.phantoms],
            "fears": [[r(f[0][0]), r(f[0][1]), f[1]] for f in self.fears],
            "fear_memory": [round(e.fear_memory, 3) for e in self.net.edges],
            "edge_stress": [round(st[1] / st[0], 3) if st[0] else None for st in self.edge_stats],
            "metrics": self.metrics(),
        })

    def history_json(self, since=0):
        return json.dumps([[c, round(a, 4), round(co, 4), round(v, 4)] for c, a, co, v in self.history[since:]])


# ---------------------------------------------------------------------------
# Wczytywanie danych do modelu (wspólne dla CLI i przeglądarki)
# ---------------------------------------------------------------------------

OSM_BRIDGE_GAP = 50.0   # m; np. szeroka ulica rozdzielająca dwie części parku
OSM_SIMPLIFY = True     # łączenie zdublowanych ścieżek i węzłów (simplify_roads) oraz ślepych końców (link_dead_ends)
OSM_PRUNE_DEAD_END = 15.0   # m; ślepe odnogi dłuższe niż tyle są odcinane (prune_dead_ends); 0 = bez odcinania
LOAD_INFO = {}


def load_inputs(roads_data=None, obstacles_data=None, roads_name="", obstacles_name="", bridge_gap=None,
                simplify=None, lamps_data=None, lamps_name=""):
    """Bajty/tekst plików -> Inputs (roads, obstacles, boundary; .extras). Obsługuje .shp i .geojson/.json.

    bridge_gap: łączenie rozłącznych części sieci (m); domyślnie OSM_BRIDGE_GAP dla danych z Overpass
    i GeoJSON (zwykle wyeksportowanych z OSM), 0 dla SHP (schematy A/B mają zostać jak w GAMA).
    lamps_data: osobny plik lamp (.shp z punktami albo GeoJSON; każdy punkt to lampa). Lampy mogą też być
    warstwą "lamps" w pliku ścieżek albo przeszkód. extras: "lamps" (punkty), "obstacle_leaf" (leaf_cycle każdej
    przeszkody albo None), "bike_lines" (ścieżki z bicycle = yes/designated przed poprawkami sieci)."""
    roads, obstacles, boundary = [], [], []
    is_osm = []
    marks = []

    def feats_of(data, name, all_points_lamps=False):
        props = []
        if name.lower().endswith(".shp"):
            out = [("roads" if k == "line" else "obstacles" if k == "polygon" else
                    ("lamps" if all_points_lamps else "point"), parts) for k, parts in read_shp(bytes(data))]
            return out, [{}] * len(out)
        text = data.decode("utf-8") if isinstance(data, (bytes, bytearray)) else data
        obj = json.loads(text)
        if obj.get(PROCESSED_MARK):
            marks.append(obj[PROCESSED_MARK])
        if obj.get("elements") is not None:
            is_osm.append(True)
            out = osm_to_features(obj)
            return out, [{}] * len(out)
        is_osm.append(True)
        if all_points_lamps:
            # plik lamp: każdy punkt jest lampą, niezależnie od warstwy
            out = []
            for f in (obj.get("features", []) if obj.get("type") == "FeatureCollection" else [obj]):
                g = f.get("geometry") if f.get("type") == "Feature" else f
                if g and g.get("type") == "Point":
                    out.append(("lamps", [[tuple(g["coordinates"][:2])]]))
                elif g and g.get("type") == "MultiPoint":
                    out += [("lamps", [[tuple(q[:2])]]) for q in g["coordinates"]]
            return out, [{}] * len(out)
        out = geojson_features(obj, props)
        return out, props

    feats, props = [], []
    if roads_data is not None:
        f, pr = feats_of(roads_data, roads_name)
        feats += f
        props += pr
    if obstacles_data is not None:
        # w pliku przeszkód linie też są przeszkodami (np. żywopłoty)
        f, pr = feats_of(obstacles_data, obstacles_name)
        for (k, parts), q in zip(f, pr):
            if k in ("line", "roads"):
                for part in parts:
                    feats.append(("obstacles", [part + part[::-1][1:]]))
                    props.append(q)
            elif k != "point":
                feats.append(("obstacles" if k != "lamps" else k, parts))
                props.append(q)
    if lamps_data is not None:
        is_osm_before = list(is_osm)
        f, pr = feats_of(lamps_data, lamps_name, all_points_lamps=True)
        is_osm[:] = is_osm_before   # plik lamp nie zmienia obróbki sieci
        feats += f
        props += pr
    # lampy nie wpływają na wykrycie stopni, środek rzutu ani przesunięcie do (0, 0): wynik bez lamp jak dotąd
    core = [ft for ft in feats if ft[0] != "lamps"]
    origin = None
    if core and looks_geographic([p for _k, parts in core for part in parts for p in part]):
        # plik po poprawkach: ten sam punkt rzutu co przy jego zapisie
        origin = tuple(marks[0]["origin"]) if marks and marks[0].get("origin") else lonlat_origin(core)
        feats = project_lonlat(feats, origin)
    extras = {}
    roads, obstacles, boundary = split_layers(feats, props, extras)
    if not roads:
        raise ValueError("w danych nie ma ścieżek (linii)")
    LOAD_INFO.clear()
    LOAD_INFO["origin"] = origin
    if extras.get("lamps"):
        LOAD_INFO["lamps"] = len(extras["lamps"])
    if marks:
        # sieć już poprawiona (processed_geojson): druga obróbka zmieniłaby ją
        LOAD_INFO["processed"] = True
        LOAD_INFO["parts_before"] = LOAD_INFO["parts_after"] = len(set(_road_components(roads)))
        return Inputs(roads, obstacles, boundary, extras)
    gap = (OSM_BRIDGE_GAP if is_osm else 0.0) if bridge_gap is None else bridge_gap
    LOAD_INFO["parts_before"] = len(set(_road_components(roads)))
    if gap > 0 and LOAD_INFO["parts_before"] > 1:
        roads, LOAD_INFO["bridges"] = bridge_gaps(roads, gap)
    LOAD_INFO["parts_after"] = len(set(_road_components(roads)))
    if (OSM_SIMPLIFY if simplify is None else simplify) and is_osm:
        roads, info = simplify_roads(roads)
        LOAD_INFO.update(info)
        roads, LOAD_INFO["dead_ends_linked"] = link_dead_ends(roads, boundary)
        if OSM_PRUNE_DEAD_END > 0:
            roads, LOAD_INFO["dead_ends_cut"], LOAD_INFO["dead_ends_cut_m"] = prune_dead_ends(roads, OSM_PRUNE_DEAD_END, boundary)
            LOAD_INFO["exits_trimmed"] = prune_dead_ends.trimmed
        LOAD_INFO["parts_after"] = len(set(_road_components(roads)))
    return Inputs(roads, obstacles, boundary, extras)


def load_files(roads_path, obstacles_path=None, lamps_path=None):
    with open(roads_path, "rb") as f:
        rd = f.read()
    od = ld = None
    if obstacles_path:
        with open(obstacles_path, "rb") as f:
            od = f.read()
    if lamps_path:
        with open(lamps_path, "rb") as f:
            ld = f.read()
    return load_inputs(rd, od, roads_path, obstacles_path or "", lamps_data=ld, lamps_name=lamps_path or "")


# ---------------------------------------------------------------------------
# Eksperymenty: przegląd parametrów, eksperyment nasadzeń, analiza wrażliwości
# ---------------------------------------------------------------------------

OUTPUTS = ["total_adrenaline", "total_cortisol", "total_vigilance", "fear_events", "fear_markers",
           "feared_edges", "max_fear_memory", "edge_stress_sd", "n_bushes", "bush_area"]

# parametry analizy wrażliwości: (dolna, górna granica dla LHS); OAT zmienia wartość bazową o ±delta.
# Dla współczynników wygaszania zaburzana jest szybkość wygaszania 1 - c, a nie samo c.
SENS_PARAMS = {
    "adrenaline_threshold": (8.0, 15.0),
    "adrenaline_cooldown": (0.98, 0.995),
    "cortisol_cooldown": (0.998, 0.9995),
    "cortisol_gain": (0.1, 0.3),
    "hall_multiplier": (3.0, 5.0),
    "aversion_strength": (0.0, 10.0),
    "fear_deposit": (0.5, 2.0),
    "fear_decay": (0.995, 0.9999),
    "bot_nb": (40, 120),
}
# dodatkowe kolumny (--per-km), poza OUTPUTS, żeby domyślne pliki wyników miały te same kolumny co dotąd
PER_KM_OUTPUTS = ["phantom_km", "adrenaline_per_km", "fear_events_per_km", "jumps_1", "jumps_2", "jumps_3", "jumps_4"]
RATE_PARAMS = {"adrenaline_cooldown", "cortisol_cooldown", "fear_decay"}


def batch_plan(sweep, repeat, base_seed):
    """sweep: {parametr: [wartości]} -> lista (nadpisania, seed, etykieta); iloczyn kartezjański × powtórzenia."""
    keys = list(sweep)
    combos = [{}]
    for k in keys:
        combos = [dict(c, **{k: v}) for c in combos for v in sweep[k]]
    plan = []
    for c in combos:
        for r in range(repeat):
            # ten sam seed dla danego powtórzenia we wszystkich wariantach (wspólne liczby losowe)
            plan.append((c, base_seed + r, ""))
    return plan


def planting_plan(distances=(1.0, 4.0, 8.0, 12.0), shares=(0.0, 0.5, 1.0), repeat=5, base_seed=1, planting_seeds=1):
    """Eksperyment nasadzeń: stała powierzchnia krzewów, zmienny odstęp od skrzyżowań i udział w narożnikach.

    planting_seeds > 1 powtarza każdy wariant na kilku losowaniach nasadzeń (seed nasadzeń = seed przebiegu).
    """
    sweep = {"bush_junction_distance": list(distances), "bush_junction_share": list(shares)}
    plan = []
    for c, seed, _l in batch_plan(sweep, repeat, base_seed):
        c = dict(c, planting="controlled")
        if planting_seeds > 1:
            c["planting_seed"] = 1 + (seed - base_seed) % planting_seeds
        plan.append((c, seed, ""))
    return plan


def _perturb(name, base, delta, sign):
    if name in RATE_PARAMS:
        return 1.0 - (1.0 - base) * (1.0 + sign * delta)
    v = base * (1.0 + sign * delta)
    return int(round(v)) if isinstance(DEFAULTS[name], int) else v


def oat_plan(names=None, delta=0.1, repeat=5, base_seed=1, params=None):
    """Wrażliwość lokalna (one-at-a-time): baza + każdy parametr ±delta, te same seedy."""
    names = list(names or SENS_PARAMS)
    base = resolved_params(params)
    plan = []
    for r in range(repeat):
        plan.append(({}, base_seed + r, "base"))
    for n in names:
        for sign, tag in ((-1, "-"), (1, "+")):
            v = _perturb(n, base[n], delta, sign)
            for r in range(repeat):
                plan.append(({n: v}, base_seed + r, n + tag))
    return plan


def lhs_plan(names=None, n=40, base_seed=1):
    """Wrażliwość globalna: próbkowanie hipersześcianu łacińskiego w zakresach SENS_PARAMS."""
    names = list(names or SENS_PARAMS)
    rng = random.Random(base_seed * 7919 + 17)
    cols = {}
    for name in names:
        lo, hi = SENS_PARAMS[name]
        strata = [(k + rng.random()) / n for k in range(n)]
        rng.shuffle(strata)
        vals = [lo + (hi - lo) * u for u in strata]
        if isinstance(DEFAULTS[name], int):
            vals = [int(round(v)) for v in vals]
        cols[name] = vals
    return [({name: cols[name][i] for name in names}, base_seed + i, "lhs") for i in range(n)]


def make_model(overrides, seed, cycles, params=None, inputs=None):
    pp = dict(params or {})
    pp.update(overrides)
    pp["end_cycle"] = cycles
    if inputs:
        return Model(pp, seed=seed, roads=inputs[0], obstacles=inputs[1], boundary=inputs[2],
                     extras=getattr(inputs, "extras", None))
    return Model(pp, seed=seed)


def result_row(i, model, overrides, label="", isovist=False, per_km=False):
    m = model.metrics()
    row = {"run": i, "seed": model.seed, "label": label, "cycles": model.cycle}
    for k in sorted(overrides):
        row[k] = overrides[k]
    for k in OUTPUTS + (PER_KM_OUTPUTS if per_km else []):
        v = m[k]
        row[k] = round(v, 4) if isinstance(v, float) else v
    if model.planting_info:
        row["junction_share_real"] = model.planting_info["junction_share"]
        row["setback_real"] = model.planting_info.get("setback_mean")
    if isovist:
        cmp_ = model.isovist_comparison()
        L = [e.length for e in model.net.edges]
        row["isovist_area_mean"] = round(sum(a[0] * l for a, l in zip(model.isovist_edges, L)) / sum(L), 2)
        row["isovist_blocked_mean"] = round(sum(a[2] * l for a, l in zip(model.isovist_edges, L)) / sum(L), 4)
        for k, v in cmp_.items():
            row[k] = round(v, 4) if isinstance(v, float) and v == v else (v if not isinstance(v, float) else "")
    return row


def _run_one(job):
    i, overrides, seed, label, cycles, params, inputs, isovist = job[:8]
    per_km = job[8] if len(job) > 8 else False
    model = make_model(overrides, seed, cycles, params, inputs).run()
    return result_row(i, model, overrides, label, isovist, per_km)


def run_plan(plan, cycles=3000, params=None, inputs=None, progress=None, jobs=1, isovist=False, per_km=False):
    """Uruchamia plan; jobs > 1 = procesy równoległe (tylko CPython, nie w przeglądarce)."""
    work = [(i, o, s, l, cycles, params, inputs, isovist, per_km) for i, (o, s, l) in enumerate(plan)]
    rows = []
    if jobs and jobs > 1:
        import multiprocessing as mp
        with mp.Pool(jobs) as pool:
            for k, row in enumerate(pool.imap(_run_one, work, chunksize=1)):
                rows.append(row)
                if progress:
                    progress(k + 1, len(plan))
        return rows
    for k, job in enumerate(work):
        rows.append(_run_one(job))
        if progress:
            progress(k + 1, len(plan))
    return rows


def run_batch(sweep, repeat=3, cycles=3000, base_seed=1, params=None, inputs=None, progress=None):
    return run_plan(batch_plan(sweep, repeat, base_seed), cycles, params, inputs, progress)


def dict_rows_csv(rows):
    keys = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=keys)
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def rows_csv(header, rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue()


def group_summary(rows, keys, outputs=None):
    """Średnia ± SD wyników w grupach o tych samych wartościach keys."""
    outputs = outputs or ["total_adrenaline", "total_cortisol", "total_vigilance", "fear_events", "edge_stress_sd"]
    groups = {}
    for r in rows:
        groups.setdefault(tuple(r.get(k) for k in keys), []).append(r)
    out = []
    for g, rs in groups.items():
        row = dict(zip(keys, g))
        row["n"] = len(rs)
        for o in outputs:
            vals = [r[o] for r in rs]
            row[o + "_mean"] = round(sum(vals) / len(vals), 4)
            row[o + "_sd"] = round(_sd(vals), 4)
        out.append(row)
    return out


def oat_analysis(rows, params=None, outputs=None):
    """Elastyczności: (ΔY / Y_baza) / (ΔX / X_baza) z różnicy centralnej (średnie po powtórzeniach)."""
    outputs = outputs or ["total_adrenaline", "total_cortisol", "total_vigilance", "fear_events"]
    base = resolved_params(params)
    by = {}
    for r in rows:
        by.setdefault(r["label"], []).append(r)
    mean = lambda rs, o: sum(r[o] for r in rs) / len(rs)
    out = []
    names = [l[:-1] for l in by if l.endswith("+")]
    for n in names:
        lo, hi = by.get(n + "-"), by.get(n + "+")
        if not lo or not hi or "base" not in by:
            continue
        x0 = (1.0 - base[n]) if n in RATE_PARAMS else base[n]
        xl = (1.0 - lo[0][n]) if n in RATE_PARAMS else lo[0][n]
        xh = (1.0 - hi[0][n]) if n in RATE_PARAMS else hi[0][n]
        row = {"parameter": n + (" (1 - c)" if n in RATE_PARAMS else ""), "base": round(x0, 6),
               "low": round(xl, 6), "high": round(xh, 6)}
        for o in outputs:
            y0 = mean(by["base"], o)
            dy = mean(hi, o) - mean(lo, o)
            dx = xh - xl
            row[o] = round((dy / y0) / (dx / x0), 3) if y0 and dx and x0 else float("nan")
        out.append(row)
    return out


def lhs_analysis(rows, names=None, outputs=None):
    """Korelacja rang Spearmana parametr–wynik w próbie LHS."""
    names = list(names or [k for k in SENS_PARAMS if rows and k in rows[0]])
    outputs = outputs or ["total_adrenaline", "total_cortisol", "total_vigilance", "fear_events"]
    out = []
    for n in names:
        row = {"parameter": n}
        for o in outputs:
            row[o] = round(spearman([r[n] for r in rows], [r[o] for r in rows]), 3)
        out.append(row)
    return out


# ---------------------------------------------------------------------------
# Testy
# ---------------------------------------------------------------------------

def _square_net():
    # kwadrat 100 x 100 m z dwiema trasami z (0,0) do (100,100)
    return [[(0, 0), (100, 0)], [(100, 0), (100, 100)], [(0, 0), (0, 100)], [(0, 100), (100, 100)]]


def _tiny_model(params=None, obstacles=None, seed=1):
    pp = {"bot_nb": 0, "phantom_nb": 1}
    pp.update(params or {})
    return Model(pp, seed=seed, roads=_square_net(), obstacles=obstacles or [], boundary=[])


def test_defaults_match_gaml():
    p = resolved_params()
    assert abs(p["intimate"] - 1.8) < 1e-9 and abs(p["personal"] - 4.8) < 1e-9
    assert abs(p["social"] - 14.4) < 1e-9 and abs(p["public"] - 40.0) < 1e-9
    assert p["bot_nb"] == 80 and p["phantom_nb"] == 1 and p["end_cycle"] == 10000
    m = _tiny_model()
    assert abs(m.step_s - 0.3) < 1e-12
    assert abs(m.phantoms[0].speed - 4 / 3.6) < 1e-12


def test_zero_aversion_weights_equal_length():
    m = _tiny_model({"aversion_strength": 0.0})
    for e in m.net.edges:
        e.fear_memory = 3.0
    m.rebuild_graph()
    assert all(abs(e.weight - e.length) < 1e-12 for e in m.net.edges)


def test_weights_formula():
    m = _tiny_model({"aversion_strength": 5.0})
    e = m.net.edges[0]
    e.fear_memory = 2.0
    m.rebuild_graph()
    assert abs(e.weight - e.length * (1 + 5.0 * 2.0)) < 1e-9


def test_route_avoids_feared_edge():
    m = _tiny_model({"aversion_strength": 5.0})
    net = m.net
    e_bottom, e_right, e_left, e_top = net.edges
    src = (e_bottom, 0.0)
    dst = (e_top, 100.0)          # punkt (100,100)
    e_bottom.weight = e_bottom.length * 1.0
    r1 = net.route(src, dst)
    # obie trasy mają 200 m; po nałożeniu strachu na prawą ścianę wybrana jest lewa
    e_right.fear_memory = 1.0
    m.rebuild_graph()
    r2 = net.route(src, dst)
    assert all(leg[0] is not e_right for leg in r2), r2
    assert abs(sum(abs(l[2] - l[1]) for l in r2) - 200.0) < 1e-9
    assert r1 is not None


def test_mover_follows_route_and_arrives():
    m = _tiny_model({"phantom_nb": 1, "aversion_strength": 0.0})
    ph = m.phantoms[0]
    ph.edge, ph.s = m.net.edges[0], 0.0
    ph.loc = (0.0, 0.0)
    ph.target = (m.net.edges[1], 50.0)
    ph.target_loc = (100.0, 50.0)
    ph.route = None
    steps = 0
    while dist(ph.loc, ph.target_loc) >= 1.0 and steps < 1000:
        ph.goto(m)
        steps += 1
    expected = 149.0 / (ph.speed * m.step_s)
    assert abs(steps - expected) <= 2, (steps, expected)


def test_zones_and_line_of_sight():
    bush = [[(20, 1), (22, 1), (22, 9), (20, 9), (20, 1)]]
    m = _tiny_model(obstacles=[bush])
    ph = m.phantoms[0]
    ph.loc = (10.0, 5.0)
    m._ignore = set()
    assert ph.distance_number(m, (11.0, 5.0)) == 4
    assert ph.distance_number(m, (13.0, 5.0)) == 3
    assert ph.distance_number(m, (10.0, 17.0)) == 2
    assert ph.distance_number(m, (10.0, 40.0)) == 1
    assert ph.distance_number(m, (10.0, 56.0)) == 0
    # za krzakiem: zasłonięte
    assert ph.distance_number(m, (30.0, 5.0)) == 0
    assert ph.distance_number(m, (30.0, 25.0)) == 1
    # wewnątrz krzaka: zasłonięte
    assert ph.distance_number(m, (21.0, 5.0)) == 0


def test_zone_polys_masked_by_bush():
    bush = [[(20, -5), (22, -5), (22, 5), (20, 5), (20, -5)]]
    m = _tiny_model(obstacles=[bush])
    pub_pts, soc_pts = m._zone_polys((10.0, 0.0))
    # promień 0 (w stronę krzaka) kończy się na krzaku, promień 180° na pełnym promieniu
    assert abs(pub_pts[0] - 20.0) < 1e-6 and abs(soc_pts[0] - 20.0) < 1e-6
    k = len(pub_pts) // 4  # indeks pary dla 180°
    assert abs(pub_pts[2 * (k)] - (10.0 - m.p["public"])) < 0.01
    assert json.loads(m.snapshot_json())["zone_polys"][0] is not None
    assert _tiny_model()._zone_polys((0.0, 0.0)) is None


def test_psychophysiology_equations():
    m = _tiny_model({"bot_nb": 2})
    ph = m.phantoms[0]
    ph.loc = (50.0, 0.0)
    ph.edge, ph.s = m.net.edges[0], 50.0
    m.bots[0].loc = (95.0, 0.0)      # poza public
    m.bots[1].loc = (50.0, 30.0)     # public
    ph.update_psychophysiology(m)
    assert ph.where_are_they == [0, 1]
    assert ph.vigilance == 0.0       # pierwsze wywołanie: brak where_were_they
    c = 0.5 * 0.999
    c = c + 0.2 * 0.5 / ((c + 1) ** 2)
    assert abs(ph.cortisol - c) < 1e-12
    assert abs(ph.adrenaline - 0.5 * 0.99) < 1e-12
    m.bots[0].loc = (51.0, 0.0)      # 0 -> 4: 16 - 0.99
    m.bots[1].loc = (50.0, 10.0)     # 1 -> 2: 1 - 0.99
    a_prev = ph.adrenaline
    ph.update_psychophysiology(m)
    assert abs(ph.vigilance - (15.01 + 0.01)) < 1e-9
    assert abs(ph.adrenaline - (a_prev * 0.99 + ph.vigilance)) < 1e-12
    # oddalanie się nie daje czujności
    m.bots[0].loc = (95.0, 0.0)
    ph.update_psychophysiology(m)
    assert ph.vigilance == 0.0


def test_fear_deposit_and_marker_spacing():
    m = _tiny_model({"bot_nb": 1, "fear_deposit": 1.0})
    ph = m.phantoms[0]
    ph.loc = (50.0, 0.0)
    ph.edge, ph.s = m.net.edges[0], 50.0
    ph.adrenaline = 20.0
    m.bots[0].loc = (90.0, 90.0)
    ph.update_psychophysiology(m)
    assert m.net.edges[0].fear_memory == 1.0 and len(m.fears) == 1
    ph.loc = (55.0, 0.0)            # 5 m od znacznika: bez nowego znacznika, ale depozyt jest
    ph.update_psychophysiology(m)
    assert m.net.edges[0].fear_memory == 2.0 and len(m.fears) == 1
    ph.loc = (70.0, 0.0)
    ph.update_psychophysiology(m)
    assert len(m.fears) == 2


def test_fear_episode_and_junction():
    """Wariant B: depozyt raz na epizod i na całe skrzyżowanie (krzyż 4 ramion, węzeł w (50, 50))."""
    roads = [[(0, 50), (50, 50)], [(50, 50), (100, 50)], [(50, 0), (50, 50)], [(50, 50), (50, 100)]]
    m = Model({"bot_nb": 1, "phantom_nb": 1, "fear_deposit_mode": "episode", "fear_target": "junction"},
              seed=1, roads=roads, obstacles=[], boundary=[])
    ph = m.phantoms[0]
    e0 = next(e for e in m.net.edges if e.pts[0] == (0.0, 50.0) or e.pts[-1] == (0.0, 50.0))
    ph.edge, ph.loc = e0, (45.0, 50.0)
    m.bots[0].loc = (0.0, 0.0)
    ph.adrenaline = 20.0
    ph.update_psychophysiology(m)
    assert all(abs(e.fear_memory - 1.0) < 1e-12 for e in m.net.edges), [e.fear_memory for e in m.net.edges]
    ph.adrenaline = 20.0
    ph.update_psychophysiology(m)          # ten sam epizod: bez nowego depozytu
    assert all(abs(e.fear_memory - 1.0) < 1e-12 for e in m.net.edges)
    ph.adrenaline = 0.0
    ph.update_psychophysiology(m)          # koniec epizodu
    ph.loc = (20.0, 50.0)                  # 30 m od skrzyżowania: tylko własny odcinek
    ph.adrenaline = 20.0
    ph.update_psychophysiology(m)
    assert abs(e0.fear_memory - 2.0) < 1e-12
    assert all(abs(e.fear_memory - 1.0) < 1e-12 for e in m.net.edges if e is not e0)


def test_fear_defaults_cycle_edge():
    roads = [[(0, 50), (50, 50)], [(50, 50), (100, 50)], [(50, 0), (50, 50)], [(50, 50), (50, 100)]]
    m = Model({"bot_nb": 1, "phantom_nb": 1}, seed=1, roads=roads, obstacles=[], boundary=[])
    ph = m.phantoms[0]
    e0 = next(e for e in m.net.edges if e.pts[0] == (0.0, 50.0) or e.pts[-1] == (0.0, 50.0))
    ph.edge, ph.loc = e0, (45.0, 50.0)
    m.bots[0].loc = (0.0, 0.0)
    for _ in range(2):
        ph.adrenaline = 20.0
        ph.update_psychophysiology(m)
    assert abs(e0.fear_memory - 2.0) < 1e-12 and sum(e.fear_memory for e in m.net.edges) == e0.fear_memory


def test_decay_every_reweight():
    m = _tiny_model({"reweight_every": 20, "fear_decay": 0.5, "end_cycle": 100})
    m.net.edges[0].fear_memory = 8.0
    m.phantoms = []
    m.step()                          # cykl 0: zanikanie
    assert m.net.edges[0].fear_memory == 4.0
    for _ in range(19):
        m.step()
    assert m.net.edges[0].fear_memory == 4.0
    m.step()                          # cykl 20
    assert m.net.edges[0].fear_memory == 2.0


def test_end_and_summary():
    m = Model({"bot_nb": 5, "end_cycle": 50, "park_bushes": 10}, seed=3)
    m.run()
    assert m.finished is False and m.cycle == 50
    assert m.step() is False and m.finished
    assert len(m.summary_rows) == 1
    ph = m.phantoms[0]
    # zapis w cyklu 49 przed ruchem agentów: sumy z 49 kroków
    assert m.summary_rows[0][:2] == [5, 1]
    assert m.summary_rows[0][2] <= ph.total_adrenaline
    assert m.summary_csv().splitlines()[0] == ",".join(SUMMARY_HEADER)


def test_determinism():
    a = Model({"bot_nb": 20, "end_cycle": 300}, seed=7).run().metrics()
    b = Model({"bot_nb": 20, "end_cycle": 300}, seed=7).run().metrics()
    assert a == b


def test_generated_park_connected():
    for s in range(1, 6):
        roads, obs, _b = generate_park(s)
        net = Network(roads, largest_component=False)
        assert net.n_components() == 1, s
        assert len(obs) > 20
        o = Obstacles(obs)
        # żaden wierzchołek alejki nie leży w krzaku
        for r in roads:
            for p in r:
                assert not o.containing(p)


def test_shp_roundtrip():
    lines = [[[(0.0, 0.0), (10.0, 0.0)]], [[(10.0, 0.0), (10.0, 10.0), (20.0, 10.0)]]]
    polys = [[[(2.0, 2.0), (4.0, 2.0), (4.0, 4.0), (2.0, 2.0)]]]
    roads, obstacles, _b = load_inputs(write_shp(lines, "line"), write_shp(polys, "polygon"), "r.shp", "o.shp")
    assert roads == [[(0.0, 0.0), (10.0, 0.0)], [(10.0, 0.0), (10.0, 10.0), (20.0, 10.0)]]
    assert obstacles == [[[(2.0, 2.0), (4.0, 2.0), (4.0, 4.0), (2.0, 2.0)]]]
    net = Network(roads)
    assert len(net.nodes) == 3 and net.n_components() == 1


def test_osm_conversion_splits_at_junctions():
    # sieci testowe to drzewa z długimi odnogami; odcinanie ślepych odnóg ma osobny test
    global OSM_PRUNE_DEAD_END
    saved, OSM_PRUNE_DEAD_END = OSM_PRUNE_DEAD_END, 0.0
    try:
        _test_osm_conversion_splits_at_junctions()
    finally:
        OSM_PRUNE_DEAD_END = saved


def _test_osm_conversion_splits_at_junctions():
    g = lambda lon, lat: {"lon": lon, "lat": lat}
    osm = {"elements": [
        {"type": "way", "id": 1, "tags": {"highway": "footway"}, "nodes": [1, 2, 3],
         "geometry": [g(17.0, 51.1), g(17.001, 51.1), g(17.002, 51.1)]},
        {"type": "way", "id": 2, "tags": {"highway": "path"}, "nodes": [2, 4],
         "geometry": [g(17.001, 51.1), g(17.001, 51.101)]},
        {"type": "way", "id": 3, "tags": {"natural": "scrub"}, "nodes": [5, 6, 7, 5],
         "geometry": [g(17.0005, 51.1002), g(17.0007, 51.1002), g(17.0006, 51.1004), g(17.0005, 51.1002)]},
        {"type": "way", "id": 4, "tags": {"leisure": "park", "name": "Park Testowy"}, "nodes": [8, 9, 10, 8],
         "geometry": [g(16.999, 51.099), g(17.003, 51.099), g(17.003, 51.102), g(16.999, 51.099)]},
    ]}
    roads, obstacles, boundary = load_inputs(json.dumps(osm), None, "park.json")
    assert len(roads) == 3, roads          # droga 1 podzielona w węźle 2
    assert len(obstacles) == 1 and len(boundary) == 1
    net = Network(roads)
    assert net.n_components() == 1 and len(net.nodes) == 4
    # ok. 70 m na 0.001° długości przy 51.1° N
    lens = sorted(e.length for e in net.edges)
    assert 65 < lens[0] < 75 and 65 < lens[1] < 75, lens
    gj = features_to_geojson(osm_to_features(osm))
    back = load_inputs(json.dumps(gj), None, "park.geojson")
    assert len(back[0]) == 3 and len(back[1]) == 1


def test_prune_dead_ends_cuts_long_spurs_only():
    # pętla z trzema odnogami: 20 m (odcięta), 10 m (zostaje) i drzewko 2 × 12 m + 8 m (po odcięciu liści nic,
    # bo liście < 15 m, więc drzewko zostaje)
    loop = [[(0.0, 0.0), (50.0, 0.0)], [(50.0, 0.0), (50.0, 50.0)], [(50.0, 50.0), (0.0, 50.0)], [(0.0, 50.0), (0.0, 0.0)]]
    long_spur = [[(50.0, 0.0), (60.0, 0.0)], [(60.0, 0.0), (70.0, 0.0)]]      # 20 m z węzłem stopnia 2 w środku
    short_spur = [[(0.0, 0.0), (-10.0, 0.0)]]
    tree = [[(50.0, 50.0), (50.0, 58.0)], [(50.0, 58.0), (40.0, 65.0)], [(50.0, 58.0), (60.0, 65.0)]]
    roads, n, m = prune_dead_ends(loop + long_spur + short_spur + tree, 15.0)
    assert n == 1 and abs(m - 20.0) < 1e-6, (n, m)
    assert len(roads) == len(loop) + 1 + 3
    # drzewko z długimi liśćmi: najpierw liście (2 × 20 m), potem pień 8 m staje się odnogą < 15 m i zostaje
    tree2 = [[(50.0, 50.0), (50.0, 58.0)], [(50.0, 58.0), (50.0, 78.0)], [(50.0, 58.0), (70.0, 58.0)]]
    roads, n, m = prune_dead_ends(loop + tree2, 15.0)
    assert n == 2 and len(roads) == len(loop) + 1, (n, len(roads))
    # odnoga kończąca się przy obrysie parku (wyjście) zostaje, ta sama odnoga daleko za obrysem znika
    exit_spur = [[(50.0, 0.0), (65.0, 0.0)], [(65.0, 0.0), (80.0, 0.0)]]    # 30 m do wyjścia przy obrysie
    roads, n, _m = prune_dead_ends(loop + exit_spur, 15.0, [[(84.0, -100.0), (84.0, 100.0)]])
    assert n == 0 and prune_dead_ends.trimmed == 1, n
    spur = [r for r in roads if r not in loop]
    assert len(spur) == 1 and abs(polyline_length(spur[0]) - 15.0) < 1e-6, spur   # wyjście przesunięte na 15 m
    roads, n, _m = prune_dead_ends(loop + exit_spur, 15.0, [[(200.0, -100.0), (200.0, 100.0)]])
    assert n == 1, n
    # osobny odcinek bez skrzyżowania zostaje
    roads, n, _m = prune_dead_ends(loop + [[(200.0, 0.0), (300.0, 0.0)]], 15.0)
    assert n == 0 and len(roads) == len(loop) + 1


def test_link_dead_ends_joins_close_ends_inside_park():
    # dwie ścieżki kończą się po obu stronach placu (12 m odstępu), trzecia kończy się daleko
    a = [(0.0, 0.0), (44.0, 0.0)]
    b = [(56.0, 0.0), (100.0, 0.0)]
    c = [(0.0, 60.0), (40.0, 60.0)]
    boundary = [[(-50.0, -50.0), (150.0, -50.0), (150.0, 150.0), (-50.0, 150.0), (-50.0, -50.0)]]
    roads, n = link_dead_ends([a, b, c], boundary, gap=25.0)
    assert n == 2, n                      # dwa końce przy placu
    net = Network(roads)
    assert net.n_components() == 2        # a+b połączone przez plac, c osobno
    # końce przy granicy parku (wejścia) nie są łączone
    roads, n = link_dead_ends([a, b], [[(40.0, -50.0), (40.0, 50.0)], [(60.0, -50.0), (60.0, 50.0)]], gap=25.0)
    assert n == 0, n


def test_query_mentions_park_and_city():
    q = overpass_query("Park Staszica")
    assert "Park Staszica" in q and "Wrocław" in q and "scrub" in q


def test_bridge_gaps_joins_close_parts_only():
    a = [(0.0, 0.0), (100.0, 0.0)]
    b = [(50.0, 10.0), (50.0, 60.0)]      # koniec 10 m od środka linii a
    c = [(300.0, 0.0), (400.0, 0.0)]      # 200 m dalej: zostaje osobno
    roads, n = bridge_gaps([a, b, c], gap=25.0)
    assert n == 1
    assert len(set(_road_components(roads))) == 2
    net = Network(roads, largest_component=True)
    assert abs(net.total_len - (100 + 50 + 10)) < 1e-6   # a podzielona na dwie części + łącznik 10 m


def test_geojson_bridged_but_shp_distance_kept():
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"layer": "roads"},
         "geometry": {"type": "LineString", "coordinates": [[0, 0], [100, 0]]}},
        {"type": "Feature", "properties": {"layer": "roads"},
         "geometry": {"type": "LineString", "coordinates": [[140, 0], [240, 0]]}}]}
    load_inputs(json.dumps(fc), None, "p.geojson")
    assert LOAD_INFO["parts_before"] == 2 and LOAD_INFO["parts_after"] == 1   # 40 m < OSM_BRIDGE_GAP
    load_inputs(json.dumps(fc), None, "p.geojson", bridge_gap=0)
    assert LOAD_INFO["parts_after"] == 2


def test_processed_geojson_roundtrip_skips_second_pass():
    # sieci testowe to drzewa z długimi odnogami; odcinanie ślepych odnóg ma osobny test
    global OSM_PRUNE_DEAD_END
    saved, OSM_PRUNE_DEAD_END = OSM_PRUNE_DEAD_END, 0.0
    try:
        _test_processed_geojson_roundtrip_skips_second_pass()
    finally:
        OSM_PRUNE_DEAD_END = saved


def _test_processed_geojson_roundtrip_skips_second_pass():
    # dwa kawałki sieci 40 m od siebie + zdublowana ścieżka 1 m obok (stopnie, okolice Wrocławia)
    d = 1.0 / 111195.0
    line = lambda pts: {"type": "Feature", "properties": {"layer": "roads"}, "geometry": {
        "type": "LineString", "coordinates": [[17.0 + x * d / 0.6293, 51.1 + y * d] for x, y in pts]}}
    fc = {"type": "FeatureCollection", "features": [line([(0, 0), (100, 0)]), line([(0, 1), (100, 1)]),
                                                     line([(100, 0), (100, 80)]), line([(140, 0), (240, 0)])]}
    r1, o1, b1 = load_inputs(json.dumps(fc), None, "p.geojson")
    info = dict(LOAD_INFO)
    assert info["origin"] and info["parts_after"] == 1
    out = processed_geojson(r1, o1, b1, info["origin"], info)
    assert out[PROCESSED_MARK]["version"] == 1
    assert {f["properties"]["layer"] for f in out["features"]} == {"roads"}
    r2, _o, _b = load_inputs(json.dumps(out), None, "p.geojson")
    assert LOAD_INFO.get("processed") and len(r2) == len(r1)
    err = max(dist(p, q) for a, b in zip(r1, r2) for p, q in zip(a, b))
    assert err < 0.05, err   # ta sama sieć (zaokrąglenie do 1e-7°)


def test_simplify_merges_parallel_paths_and_junction_clusters():
    a = [(0.0, 0.0), (200.0, 0.0)]
    b = [(0.0, 3.0), (200.0, 3.0)]               # druga linia 3 m obok: ta sama alejka
    c = [(100.0, 0.0), (100.0, 120.0)]           # boczna ścieżka
    d = [(108.0, 0.0), (108.0, -80.0)]           # druga boczna 8 m dalej: jedno skupisko skrzyżowań
    lines, info = simplify_roads([a, b, c, d], parallel=6.0, junction=15.0)
    total = sum(polyline_length(l) for l in lines)
    assert abs(total - (200 + 120 + 80)) < 25, total
    assert len(junctions(lines)) == 1 and info["junctions_after"] == 1
    assert len(set(_road_components(lines))) == 1


def test_setback_scope_all_keeps_distance_to_every_junction():
    roads = [[(0.0, 0.0), (100.0, 0.0)], [(100.0, 0.0), (125.0, 0.0)], [(125.0, 0.0), (300.0, 0.0)],
             [(100.0, -100.0), (100.0, 0.0)], [(100.0, 0.0), (100.0, 100.0)], [(125.0, 0.0), (125.0, 100.0)]]
    base = {"planting": "controlled", "bush_junction_share": 1.0, "bush_junction_distance": 15.0,
            "bush_area_total": 3000.0}
    js = [n for n, _a in junctions(roads)]
    assert len(js) == 2
    for scope in ("own", "all"):
        obs, info = plant_bushes(roads, resolved_params(dict(base, bush_setback_scope=scope)))
        near = obs[:info["n_junction"]]
        assert near
        dmin = min(min(dist(q, j) for q in ring[0][:-1] for j in js) for ring in near)
        if scope == "all":
            assert dmin >= 15.0 - 1e-6, dmin
        else:
            assert dmin < 15.0      # bez warunku krzew stoi 15 m od swojego, ale bliżej sąsiedniego skrzyżowania


def test_assemble_rings_from_fragments():
    rings = assemble_rings([[(0, 0), (1, 0), (1, 1)], [(0, 1), (0, 0)], [(1, 1), (0, 1)]])
    assert len(rings) == 1 and len(rings[0]) == 5


def test_osm_relation_obstacle_and_bridging():
    # sieci testowe to drzewa z długimi odnogami; odcinanie ślepych odnóg ma osobny test
    global OSM_PRUNE_DEAD_END
    saved, OSM_PRUNE_DEAD_END = OSM_PRUNE_DEAD_END, 0.0
    try:
        _test_osm_relation_obstacle_and_bridging()
    finally:
        OSM_PRUNE_DEAD_END = saved


def _test_osm_relation_obstacle_and_bridging():
    lat0, m = 51.1, 1.0 / 111320.0
    g = lambda x, y: {"lon": 17.0 + x * m / 0.628, "lat": lat0 + y * m}
    osm = {"elements": [
        {"type": "way", "id": 1, "nodes": [1, 2], "tags": {"highway": "footway"}, "geometry": [g(0, 0), g(100, 0)]},
        {"type": "way", "id": 2, "nodes": [3, 4], "tags": {"highway": "footway"}, "geometry": [g(50, 8), g(50, 80)]},
        {"type": "relation", "id": 9, "tags": {"natural": "wood", "type": "multipolygon"}, "members": [
            {"type": "way", "role": "outer", "geometry": [g(60, 20), g(90, 20), g(90, 50)]},
            {"type": "way", "role": "outer", "geometry": [g(90, 50), g(60, 50), g(60, 20)]}]},
    ]}
    roads, obstacles, _b = load_inputs(json.dumps(osm), None, "park.json")
    assert len(obstacles) == 1
    assert LOAD_INFO["parts_before"] == 2 and LOAD_INFO["parts_after"] == 1
    obs = Obstacles(obstacles, cell=5.0)
    xs = [p[0] for p in obstacles[0][0]]
    ys = [p[1] for p in obstacles[0][0]]
    centre = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
    assert obs.containing(centre) == {0}     # środek dużego wielokąta, daleko od jego krawędzi


def test_bots_share_weighted_graph():
    m = _tiny_model({"bot_nb": 3, "aversion_strength": 5.0, "bot_graph": "weighted"})
    m.net.edges[1].fear_memory = 1.0
    v = m.graph_version
    m.rebuild_graph()
    assert m.graph_version == v + 1
    for b in m.bots:
        b.route = []
        b.route_ver = v
        b.target_loc = (1000.0, 1000.0)
        b.goto(m)
        assert b.route_ver == m.graph_version


def test_full_default_run_smoke():
    m = Model({"end_cycle": 400}, seed=11)
    t = time.time()
    m.run()
    assert m.cycle == 400
    assert m.phantoms[0].total_cortisol > 0
    assert time.time() - t < 60


def test_individual_memory_equals_shared_for_one_phantom():
    a = Model({"bot_nb": 30, "end_cycle": 1500}, seed=3).run().metrics()
    b = Model({"bot_nb": 30, "end_cycle": 1500, "fear_scope": "individual"}, seed=3).run().metrics()
    assert a == b


def test_individual_memory_is_separate():
    m = _tiny_model({"phantom_nb": 2, "fear_scope": "individual", "aversion_strength": 5.0})
    p0, p1 = m.phantoms
    p0.fear[1] = 2.0
    m.net.edges[1].fear_memory = 2.0
    m.rebuild_graph()
    assert abs(p0.weights[1] - 100.0 * 11.0) < 1e-9
    assert p1.weights[1] == 100.0
    assert p0.route_weights(m) is p0.weights


def test_plain_bot_graph_ignores_fear():
    m = _tiny_model({"bot_nb": 1, "bot_graph": "plain", "aversion_strength": 5.0})
    m.net.edges[1].fear_memory = 10.0
    m.rebuild_graph()
    bot = m.bots[0]
    assert bot.route_weights(m) == m.net.lengths
    r = m.net.route((m.net.edges[0], 90.0), (m.net.edges[3], 99.0), bot.route_weights(m))
    assert any(leg[0] is m.net.edges[1] for leg in r)   # krótsza droga przez "straszny" odcinek
    m2 = _tiny_model({"bot_nb": 1, "aversion_strength": 5.0, "bot_graph": "weighted"})
    assert m2.bots[0].route_weights(m2) is None           # weighted: wspólny graf ważony
    m3 = _tiny_model({"bot_nb": 1, "aversion_strength": 5.0})
    assert m3.bots[0].route_weights(m3) == m3.net.lengths  # domyślnie boty nie znają strachu phantoma


def test_edge_stats_accumulate():
    m = Model({"bot_nb": 10, "end_cycle": 200, "phantom_nb": 2}, seed=2).run()
    assert sum(st[0] for st in m.edge_stats) == 200 * 2
    ev = sum(st[3] for st in m.edge_stats)
    assert ev == sum(ph.fear_events for ph in m.phantoms)
    assert m.edge_csv().splitlines()[0].startswith("edge_id,length_m,phantom_cycles")


def test_controlled_planting_constant_area():
    roads, _o, _b = generate_park(2)
    areas = []
    for d in (1.0, 6.0, 12.0):
        for share in (0.0, 0.5, 1.0):
            p = resolved_params({"planting": "controlled", "bush_junction_distance": d, "bush_junction_share": share})
            obs, info = plant_bushes(roads, p)
            areas.append(info["area"])
            r, off = p["bush_radius"], p["bush_path_offset"]
            idx = SegIndex(roads)
            js = [n for n, _a in junctions(roads)]
            for rings in obs:
                ring = rings[0]
                c = (sum(q[0] for q in ring[:-1]) / (len(ring) - 1), sum(q[1] for q in ring[:-1]) / (len(ring) - 1))
                assert idx.nearest(c) >= r + off - 1e-6
                dj = min(dist(c, q) for q in js)
                # narożny: krawędź >= d od węzła; przy ścieżce: poza strefą skrzyżowania
                assert dj - r >= min(d, p["junction_zone"]) - 1e-6, (d, dj)
            if share == 0.0:
                assert info["n_junction"] == 0
    one = ring_area(circle_ring((0, 0), 4.0))
    assert max(areas) - min(areas) <= one + 1e-6, areas
    assert abs(areas[0] - 2500.0) <= one


def test_band_planting_clearance_and_area():
    roads, _o, _b = generate_park(3)
    idx = SegIndex(roads)
    for d in (0.0, 10.0, 20.0):
        p = resolved_params({"planting": "controlled", "bush_form": "band", "bush_junction_distance": d,
                             "bush_junction_share": 1.0, "bush_area_total": 1500.0})
        obs, info = plant_bushes(roads, p)
        assert info["n_bushes"] == info["n_target"] == 62
        assert abs(info["area"] - 62 * 24.0) < 1e-6
        for rings in obs:
            for q in rings[0]:
                assert idx.nearest(q) >= p["bush_path_offset"] - 1e-6
        # faktyczny odstęp pierwszych odcinków od węzła nie mniejszy niż zadany (min. off + w)
        assert info["setback_mean"] >= max(d, 3.0) - 1e-6
    # pasy się nie nakładają: środki odcinków pasów oddalone o co najmniej szerokość
    cs = [(sum(q[0] for q in r[0][:-1]) / 4, sum(q[1] for q in r[0][:-1]) / 4) for r in obs]
    o = Obstacles(obs)
    for c in cs:
        assert len(o.containing(c)) == 1


def test_cortisol_gain_parameter():
    m = _tiny_model({"bot_nb": 0, "cortisol_gain": 0.4})
    ph = m.phantoms[0]
    ph.update_psychophysiology(m)
    c = 0.5 * 0.999
    assert abs(ph.cortisol - (c + 0.4 * 0.5 / (c + 1) ** 2)) < 1e-12


def test_parallel_plan_matches_serial():
    if sys.platform == "emscripten":      # w przeglądarce (Pyodide) nie ma procesów
        return
    plan = batch_plan({"bot_nb": [5, 10]}, 1, 1)
    a = run_plan(plan, cycles=80)
    b = run_plan(plan, cycles=80, jobs=2)
    assert a == b


def test_isovist_row_columns():
    rows = run_plan([({"planting": "controlled"}, 1, "")], cycles=300, isovist=True)
    assert rows[0]["isovist_area_mean"] > 0 and "rho_area_adrenaline" in rows[0]


def test_isovist_open_and_blocked():
    empty = Obstacles([])
    area, mean_ray, blocked = isovist((0.0, 0.0), empty, 10.0, 72)
    assert abs(area - math.pi * 100) / (math.pi * 100) < 0.01 and blocked == 0.0 and mean_ray == 10.0
    wall = Obstacles([[[(2.0, -50.0), (3.0, -50.0), (3.0, 50.0), (2.0, 50.0), (2.0, -50.0)]]])
    area2, _m, blocked2 = isovist((0.0, 0.0), wall, 10.0, 72)
    # ściana x = 2 zasłania promienie o |kąt| < acos(0.2) ≈ 78.5° (ok. 44%)
    assert 0.4 < blocked2 < 0.47 and area2 < 0.65 * area


def test_spearman():
    assert abs(spearman([1, 2, 3, 4], [10, 20, 30, 40]) - 1.0) < 1e-12
    assert abs(spearman([1, 2, 3, 4], [4, 3, 2, 1]) + 1.0) < 1e-12
    assert abs(spearman([1, 2, 3, 4, 5], [2, 1, 4, 3, 5]) - 0.8) < 1e-12


def test_oat_plan_and_elasticity():
    plan = oat_plan(["hall_multiplier", "adrenaline_cooldown"], 0.1, 2, 1)
    labels = [l for _o, _s, l in plan]
    assert labels.count("base") == 2 and labels.count("hall_multiplier+") == 2
    hm = [o["hall_multiplier"] for o, _s, l in plan if l == "hall_multiplier-"]
    assert abs(hm[0] - 3.6) < 1e-9
    ac = [o["adrenaline_cooldown"] for o, _s, l in plan if l == "adrenaline_cooldown+"]
    assert abs((1 - ac[0]) - 0.011) < 1e-12      # zaburzana szybkość wygaszania
    # sztuczne wyniki: Y = 100 * hall_multiplier -> elastyczność 1
    rows = []
    for o, _s, l in plan:
        hmv = o.get("hall_multiplier", 4.0)
        rows.append(dict(o, label=l, total_adrenaline=100 * hmv, total_cortisol=1.0,
                         total_vigilance=1.0, fear_events=1.0))
    an = {r["parameter"]: r for r in oat_analysis(rows)}
    assert abs(an["hall_multiplier"]["total_adrenaline"] - 1.0) < 1e-9
    assert an["hall_multiplier"]["total_cortisol"] == 0.0


def test_lhs_plan_stratified():
    plan = lhs_plan(["adrenaline_threshold", "bot_nb"], 10, 1)
    vals = sorted(o["adrenaline_threshold"] for o, _s, _l in plan)
    for k, v in enumerate(vals):
        assert 8.0 + 0.7 * k <= v <= 8.0 + 0.7 * (k + 1)
    assert all(isinstance(o["bot_nb"], int) for o, _s, _l in plan)
    assert len({s for _o, s, _l in plan}) == 10


def test_run_plan_rows():
    rows = run_plan(planting_plan((2.0,), (0.0, 1.0), 1, 1), cycles=100)
    assert len(rows) == 2 and rows[0]["bush_junction_share"] == 0.0 and rows[1]["planting"] == "controlled"
    assert abs(rows[0]["bush_area"] - rows[1]["bush_area"]) <= ring_area(circle_ring((0, 0), 4.0)) + 1e-6
    assert "total_adrenaline" in dict_rows_csv(rows).splitlines()[0]
    summ = group_summary(rows, ["bush_junction_share"])
    assert len(summ) == 2 and summ[0]["n"] == 1


# --- profile wieku, percepcja, ciemność, sezon (feature/profile-wieku) ---

def test_new_defaults_do_not_change_run():
    # wartości domyślne nowych parametrów = przebieg identyczny z przebiegiem bez nich
    a = Model({"end_cycle": 400}, seed=3).run()
    neutral = {"end_cycle": 400, "fov_deg": 360.0, "rear_factor": 0.6, "rear_zones": 2, "dark_on": False,
               "season": "summer", "bot_older_share": 0.0, "bot_run_share": 0.0, "bot_bike_share": 0.0,
               "bike_paths_only": True}
    b = Model(neutral, seed=3).run()
    assert a.history == b.history and [bt.loc for bt in a.bots] == [bt.loc for bt in b.bots]


def test_bot_types_shares_and_speeds():
    m = Model({"bot_nb": 400, "bot_older_share": 0.25, "bot_run_share": 0.25, "bot_bike_share": 0.25,
               "end_cycle": 10}, seed=5)
    kinds = [b.kind for b in m.bots]
    for k in ("walk", "older", "run", "bike"):
        assert 60 < kinds.count(k) < 140, (k, kinds.count(k))
    mean = lambda k: sum(b.speed for b in m.bots if b.kind == k) / kinds.count(k)
    assert mean("bike") > mean("run") > mean("walk") > mean("older")
    assert abs(mean("older") / mean("walk") - 0.85) < 0.08
    # te same położenia startowe co bez typów (osobny generator), poza rowerzystami przy bike_paths_only
    m0 = Model({"bot_nb": 400, "end_cycle": 10}, seed=5)
    assert [b.loc for b in m.bots] == [b.loc for b in m0.bots]
    assert m.phantoms[0].loc == m0.phantoms[0].loc


def test_bike_paths_only_keeps_bikes_on_bike_edges():
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"bicycle": "designated"},
         "geometry": {"type": "LineString", "coordinates": [[0, 0], [100, 0]]}},
        {"type": "Feature", "properties": {"bicycle": "designated"},
         "geometry": {"type": "LineString", "coordinates": [[100, 0], [100, 100]]}},
        {"type": "Feature", "properties": {},
         "geometry": {"type": "LineString", "coordinates": [[0, 0], [0, 100]]}},
        {"type": "Feature", "properties": {},
         "geometry": {"type": "LineString", "coordinates": [[0, 100], [100, 100]]}}]}
    inp = load_inputs(json.dumps(fc), None, "p.geojson", simplify=False)
    assert len(inp.extras["bike_lines"]) == 2
    m = Model({"bot_nb": 20, "phantom_nb": 0, "bot_bike_share": 1.0, "bike_paths_only": True, "end_cycle": 3000},
              seed=2, roads=inp[0], obstacles=inp[1], boundary=inp[2], extras=inp.extras)
    bike = {e.id for e in m.bike_edges}
    assert len(bike) == 2
    for _ in range(1500):
        m.step()
        for b in m.bots:
            assert b.edge.id in bike, b.edge.id


def test_cone_rear_zones():
    m = _tiny_model({"fov_deg": 180.0, "rear_factor": 0.6, "rear_zones": 2})
    ph = m.phantoms[0]
    ph.loc, ph.heading = (50.0, 50.0), 0.0      # idzie w stronę +x
    ph.update_gaze(m)
    m._ignore = set()
    # z przodu jak dotąd
    assert ph.distance_number(m, (51.0, 50.0)) == 4
    assert ph.distance_number(m, (80.0, 50.0)) == 1
    # z tyłu: intymna 1,8 × 0,6 = 1,08 m, osobista 4,8 × 0,6 = 2,88 m, dalej nic
    assert ph.distance_number(m, (49.0, 50.0)) == 4
    assert ph.distance_number(m, (48.0, 50.0)) == 3
    assert ph.distance_number(m, (45.0, 50.0)) == 0
    assert ph.distance_number(m, (20.0, 50.0)) == 0
    # dokładnie z boku (90°) jeszcze w stożku 180°
    assert ph.distance_number(m, (50.0, 80.0)) == 1
    # rear_zones = 0: czysty stożek (Z4)
    m0 = _tiny_model({"fov_deg": 180.0, "rear_zones": 0})
    q = m0.phantoms[0]
    q.loc, q.heading = (50.0, 50.0), math.pi
    q.update_gaze(m0)
    m0._ignore = set()
    assert q.distance_number(m0, (51.0, 50.0)) == 0 and q.distance_number(m0, (49.0, 50.0)) == 4


def test_gaze_turns_gradually():
    m = _tiny_model({"fov_deg": 180.0, "rear_factor": 0.6, "rear_zones": 2, "turn_rate_dps": 90.0})
    ph = m.phantoms[0]
    ph.loc, ph.heading = (50.0, 50.0), 0.0
    m._ignore = set()
    ph.update_gaze(m)
    assert ph.look == 0.0
    ph.heading = math.pi                     # zawraca
    ph.update_gaze(m)                        # 90°/s × 0,3 s = 27°
    assert abs(abs(ph.gaze) - math.radians(27)) < 1e-9
    assert ph.distance_number(m, (60.0, 50.0)) == 2   # nadal widzi to, co było przed nim
    for _ in range(7):
        ph.update_gaze(m)
    assert abs((ph.gaze - ph.heading + math.pi) % (2 * math.pi) - math.pi) < 1e-9   # po 8 krokach (216°) dogonił
    # bez turn_rate spojrzenie = kierunek ruchu
    m0 = _tiny_model({"fov_deg": 180.0})
    q = m0.phantoms[0]
    q.heading = 1.0
    q.update_gaze(m0)
    assert q.look == 1.0


def test_scan_moves_look():
    m = _tiny_model({"fov_deg": 120.0, "scan_amp_deg": 30.0, "scan_period_s": 4.0})
    ph = m.phantoms[0]
    ph.heading = 0.0
    looks = []
    for c in range(14):
        m.cycle = c
        ph.update_gaze(m)
        looks.append(ph.look)
    assert max(looks) - min(looks) > math.radians(50) and max(abs(x) for x in looks) <= math.radians(30) + 1e-9


def test_memory_of_seen_bots():
    bush = [[(60, 45), (62, 45), (62, 55), (60, 55), (60, 45)]]
    for mem, want in ((0.0, 3.01), (10.0, 0.0)):
        m = _tiny_model({"memory_s": mem}, obstacles=[bush])
        ph = m.phantoms[0]
        ph.loc = (50.0, 50.0)
        b = Mover(m.net, m.rng, 0.0)
        m.bots = [b]
        vs = []
        # widoczny w strefie społecznej (12 m), znika za krzakiem, po 3 cyklach wraca w to samo miejsce
        for c, q in enumerate([(50.0, 62.0), (50.0, 62.0), (70.0, 50.0), (70.0, 50.0), (70.0, 50.0), (50.0, 62.0)]):
            m.cycle = c
            b.loc = q
            ph.update_psychophysiology(m)
            vs.append(ph.vigilance)
        assert abs(vs[-1] - want) < 1e-9, (mem, vs)


def test_rear_masked_switch():
    bush = [[(47.5, 49), (48.0, 49), (48.0, 51), (47.5, 51), (47.5, 49)]]
    for masked, want in ((True, 0), (False, 3)):
        m = _tiny_model({"fov_deg": 180.0, "rear_factor": 0.6, "rear_zones": 2, "rear_masked": masked},
                        obstacles=[bush])
        ph = m.phantoms[0]
        ph.loc, ph.heading = (50.0, 50.0), 0.0
        ph.update_gaze(m)
        m._ignore = set()
        assert ph.distance_number(m, (47.2, 50.0)) == want, masked


def test_darkness_from_lamps():
    m = Model({"bot_nb": 0, "phantom_nb": 1, "dark_on": True, "lamp_radius": 10.0, "dark_detect_m": 5.0},
              seed=1, roads=_square_net(), obstacles=[], boundary=[], extras={"lamps": [(80.0, 50.0)]})
    ph = m.phantoms[0]
    ph.loc = (50.0, 50.0)
    m._ignore = set()
    assert ph.distance_number(m, (75.0, 50.0)) == 1      # w kręgu lampy: widoczny
    assert ph.distance_number(m, (50.0, 70.0)) == 0      # w ciemności, dalej niż 5 m: niewidoczny
    assert ph.distance_number(m, (50.0, 54.0)) == 3      # w ciemności, ale bliżej niż 5 m
    # bez lamp przy dark_on = pełna ciemność poza dark_detect_m
    m2 = Model({"bot_nb": 0, "phantom_nb": 1, "dark_on": True}, seed=1, roads=_square_net(), obstacles=[], boundary=[])
    ph2 = m2.phantoms[0]
    ph2.loc = (50.0, 50.0)
    m2._ignore = set()
    assert ph2.distance_number(m2, (50.0, 60.0)) == 0 and ph2.distance_number(m2, (50.0, 53.0)) == 3


def test_lamps_layer_loaded_and_shifted():
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {"type": "LineString", "coordinates": [[10, 10], [110, 10]]}},
        {"type": "Feature", "properties": {"layer": "lamps"}, "geometry": {"type": "Point", "coordinates": [60, 12]}},
        {"type": "Feature", "properties": {"layer": "entrances"}, "geometry": {"type": "Point", "coordinates": [10, 10]}}]}
    inp = load_inputs(json.dumps(fc), None, "p.geojson", simplify=False)
    assert inp.extras["lamps"] == [(60, 12)]
    r, o, b = inp                       # rozpakowanie jak dotąd
    m = Model({"bot_nb": 0, "dark_on": True}, seed=1, roads=r, obstacles=o, boundary=b, extras=inp.extras)
    assert m.lamp_points == [(50, 2)]   # przesunięte razem z siecią do (0, 0)
    # osobny plik lamp (wszystkie punkty to lampy)
    lamps = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {"type": "MultiPoint", "coordinates": [[20, 10], [30, 10]]}}]}
    inp2 = load_inputs(json.dumps(fc), None, "p.geojson", simplify=False, lamps_data=json.dumps(lamps), lamps_name="l.geojson")
    assert len(inp2.extras["lamps"]) == 3


def test_winter_removes_deciduous_and_share():
    sq = lambda x: [[(x, 20), (x + 2, 20), (x + 2, 22), (x, 22), (x, 20)]]
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {"type": "LineString", "coordinates": [[0, 0], [200, 0]]}}] + [
        {"type": "Feature", "properties": {"layer": "obstacles", "leaf_cycle": lc},
         "geometry": {"type": "Polygon", "coordinates": sq(10 * i)}}
        for i, lc in enumerate(["deciduous", "evergreen", "deciduous", None])]}
    for f in fc["features"]:
        if f["properties"].get("leaf_cycle", 1) is None:
            del f["properties"]["leaf_cycle"]
    inp = load_inputs(json.dumps(fc), None, "p.geojson", simplify=False)
    assert inp.extras["obstacle_leaf"] == ["deciduous", "evergreen", "deciduous", None]
    mk = lambda pp: Model(dict({"bot_nb": 0}, **pp), seed=1, roads=inp[0], obstacles=inp[1], boundary=inp[2],
                          extras=inp.extras)
    assert len(mk({}).obstacles.polygons) == 4
    assert len(mk({"season": "winter"}).obstacles.polygons) == 2          # bez leaf_cycle zostaje (udział 1)
    assert len(mk({"season": "winter", "bush_evergreen_share": 0.0}).obstacles.polygons) == 1
    # kontrolowane nasadzenia: zimą podzbiór tych samych krzewów
    s = Model({"planting": "controlled", "bot_nb": 0}, seed=1)
    w = Model({"planting": "controlled", "bot_nb": 0, "season": "winter", "bush_evergreen_share": 0.4}, seed=1)
    keep = {tuple(r[0][0]) for r in w.obstacles.polygons}
    assert keep <= {tuple(r[0][0]) for r in s.obstacles.polygons}
    assert 0.2 < len(w.obstacles.polygons) / len(s.obstacles.polygons) < 0.6


def test_per_km_metrics():
    m = Model({"end_cycle": 300}, seed=1).run()
    km = m.metrics()["phantom_km"]
    assert abs(km - 300 * 0.3 * 4 / 3.6 / 1000) < 0.01, km
    rows = run_plan(batch_plan({"phantom_speed_kmh": [3.4]}, 1, 1), cycles=100, per_km=True)
    assert "adrenaline_per_km" in rows[0]
    assert "adrenaline_per_km" not in run_plan(batch_plan({"bot_nb": [10]}, 1, 1), cycles=50)[0]


def _line_model(params, n_bots=1):
    """Prosta ścieżka 100 m wzdłuż osi x: phantom i boty ustawiane ręcznie."""
    pp = {"bot_nb": n_bots, "phantom_nb": 1, "path_space": True, "path_width_m": 2.5}
    pp.update(params)
    return Model(pp, seed=3, roads=[[(0.0, 0.0), (50.0, 0.0), (100.0, 0.0)]], obstacles=[], boundary=[])


def _send(m, a, x, y, goal_s):
    e = m.net.edges[0] if m.net.edges[0].length >= 99 else max(m.net.edges, key=lambda f: f.length)
    a.loc, a.edge, a.vel, a.wps = (x, y), e, (0.0, 0.0), None
    a.target = (e, goal_s)
    a.target_loc = e.point_at(goal_s)[0]
    sfm_virtual_path(m, a)


def test_sfm_head_on_pass_without_overlap():
    m = _line_model({})
    ph, b = m.phantoms[0], m.bots[0]
    _send(m, ph, 10.0, 0.0, 95.0)       # oba dokładnie na osi, czołowo
    _send(m, b, 90.0, 0.0, 5.0)
    m.rebuild_graph()
    ph.route_ver = b.route_ver = m.graph_version
    mind = 9e9
    for _ in range(400):
        for a in (b, ph):
            if a.wps is not None:
                st = a.loc
                sfm_walk(m, a)
                _core_fix(m, a, st)
        mind = min(mind, dist(ph.loc, b.loc))
        for a in (b, ph):
            assert abs(a.loc[1]) <= m.edge_half[a.edge.id] + 1e-6, a.loc
    assert ph.loc[0] > 80 and b.loc[0] < 20, (ph.loc, b.loc)   # minęli się
    assert mind >= m.p["shoulder_length"] - 1e-9, mind          # bez przenikania


def test_sfm_run_stays_in_path_and_hard_core():
    m = Model({"path_space": True, "bot_nb": 40, "end_cycle": 600}, seed=2)
    sh = m.p["shoulder_length"]
    for c in range(600):
        m.step()
        if c % 25 == 0:
            ag = m.bots + m.phantoms
            for a in ag:
                e = a.road or a.edge
                ex = min(min(_point_seg_dist(a.loc, f.pts[k], f.pts[k + 1]) for k in range(len(f.pts) - 1))
                         - m.edge_half[f.id] for f in (m.net.edges[i] for i in m.linked[e.id]))
                assert ex <= 1e-6, ex
            dmin = min(dist(ag[i].loc, ag[j].loc) for i in range(len(ag)) for j in range(i + 1, len(ag)))
            assert dmin >= sh - 1e-9, dmin
    mt = m.metrics()
    assert mt["phantom_km"] > 0.15 and sum(mt["jumps_%d" % i] for i in range(1, 5)) > 0


def test_sfm_width_property_per_edge():
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"highway": "footway", "width": "4"},
         "geometry": {"type": "LineString", "coordinates": [[10, 10], [110, 10]]}},
        {"type": "Feature", "properties": {"highway": "footway"},
         "geometry": {"type": "LineString", "coordinates": [[110, 10], [110, 90]]}}]}
    inp = load_inputs(json.dumps(fc), None, "p.geojson", simplify=False)
    r, o, b = inp
    m = Model({"path_space": True, "bot_nb": 0}, seed=1, roads=r, obstacles=o, boundary=b, extras=inp.extras)
    halves = sorted(m.edge_half)
    assert abs(halves[0] - 1.25) < 1e-9 and abs(halves[-1] - 2.0) < 1e-9, halves


# --- Z15: uspokajająca obecność innych (feature/obecnosc-innych) ---

def test_company_off_identical_and_strength_zero_identical():
    a = Model({"end_cycle": 400}, seed=3).run()
    b = Model({"end_cycle": 400, "company_on": False, "company_strength": 0.9}, seed=3).run()
    c = Model({"end_cycle": 400, "company_on": True, "company_strength": 0.0}, seed=3).run()
    assert a.history == b.history == c.history


def test_company_factor_shape():
    # wariant wrażliwości: odwrócone U z maksimum przy company_opt
    m = _tiny_model({"company_on": True, "company_strength": 0.3, "company_opt": 5.0, "company_shape": "inverted_u"})
    ph = m.phantoms[0]
    def f(was, now):
        ph.where_were_they, ph.where_are_they = was, now
        return ph.company_factor(m)
    assert f([], []) == 1.0 and ph.company == 0
    assert f([2, 2], [3, 4]) == 1.0                       # tylko zbliżenia: brak spokojnych osób
    assert abs(f([1] * 5, [1] * 5) - 0.7) < 1e-12 and ph.company == 5   # maksimum przy company_opt
    assert f([2], [1]) < 1.0 and f([1], [2]) == 1.0       # oddalanie się liczy się, zbliżanie nie
    assert f([0, 3], [0, 3]) == 1.0                       # niewidoczni i bliscy (strefa 3+) się nie liczą
    vals = [f([1] * n, [1] * n) for n in (1, 3, 5, 10, 40)]
    assert vals[2] == min(vals) and vals[0] > vals[2] and vals[3] > vals[2] and vals[4] > 0.99


def test_company_factor_saturation_default():
    assert DEFAULTS["company_shape"] == "saturation"
    m = _tiny_model({"company_on": True, "company_strength": 0.3, "company_opt": 5.0})
    ph = m.phantoms[0]
    def f(n):
        ph.where_were_they, ph.where_are_they = [1] * n, [1] * n
        return ph.company_factor(m)
    assert f(0) == 1.0
    assert abs((1.0 - f(5)) / 0.3 - 2.0 / 3.0) < 1e-12   # 2/3 maksimum przy company_opt
    vals = [f(n) for n in (1, 3, 5, 10, 40)]
    assert all(a > b for a, b in zip(vals, vals[1:]))      # monotonicznie: więcej osób, mniejsza czujność
    assert abs(vals[-1] - 0.7) < 1e-3                       # przy tłoku dąży do 1 − strength
    try:
        Model({"company_shape": "u"}, seed=1)
        assert False
    except ValueError:
        pass


def test_company_lowers_stress_with_bots():
    a = Model({"end_cycle": 1500, "bot_nb": 30}, seed=2).run()
    b = Model({"end_cycle": 1500, "bot_nb": 30, "company_on": True, "company_strength": 0.5}, seed=2).run()
    ta, tb = a.phantoms[0].total_vigilance, b.phantoms[0].total_vigilance
    assert tb <= ta and b.phantoms[0].company >= 0


def _track_file(frames, n, frame_s=1.5, bbox=None):
    """Zapis ruchu na sieci _square_net; frames: lista {id: (x, y, ruch)}."""
    import tempfile
    net = Network(_square_net())
    pts = [q for e in net.active for q in e.pts]
    bbox = bbox or (min(q[0] for q in pts), min(q[1] for q in pts), max(q[0] for q in pts), max(q[1] for q in pts))
    f = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
    f.write("psm-ruch;1;%s;%d;%d;%s\n" % (frame_s, n, len(frames), ";".join(map(str, bbox))))
    f.write("\n".join(";".join("%d %.3f %.3f %d" % ((k,) + tuple(v)) for k, v in sorted(q.items())) or "-" for q in frames) + "\n")
    f.close()
    return f.name


def _track_model(frames, n, cycles, params=None, **kw):
    path = _track_file(frames, n, **kw)
    pp = dict({"track_on": True, "track_file": path, "aversion_strength": 0.0, "phantom_nb": 1, "end_cycle": cycles}, **(params or {}))
    try:
        return Model(pp, seed=1, roads=_square_net(), obstacles=[], boundary=[])
    finally:
        os.unlink(path)


def test_track_positions_and_observer():
    """Ruch z pliku: interpolacja, phantom = idąca osoba o najniższym numerze, zmiana osoby po jej wyjściu z parku."""
    fr = [{0: (0, 0, 0), 1: (0, 0, 1), 2: (90, 0, 1)}, {0: (0, 0, 0), 1: (3, 0, 1), 2: (90, 0, 1)},
          {0: (0, 0, 0), 2: (90, 0, 1)}, {0: (0, 0, 0), 2: (90, 0, 1)}]
    m = _track_model(fr, 3, 14)
    ph = m.phantoms[0]
    m.step()
    assert ph.track_id == 1 and dist(ph.loc, (0.0, 0.0)) < 1e-6 and len(m.bots) == 3
    m.step()
    assert abs(ph.loc[0] - 0.6) < 1e-6 and abs(ph.odo - 0.6) < 1e-6
    ph.adrenaline = 9.0
    while m.cycle < 11:
        m.step()
    assert ph.track_id == 2 and abs(ph.loc[0] - 90.0) < 1e-6 and ph.adrenaline < 1.0   # nowa osoba od initial_level


def test_track_entry_is_not_a_jump():
    """Osoba, która wchodzi do parku obok phantoma, nie daje skoku; jej dalsze zbliżenie już tak."""
    fr = [{0: (0, 0, 1)}, {0: (0, 0, 1), 1: (10, 0, 1)}, {0: (0, 0, 1), 1: (3, 0, 1)}, {0: (0, 0, 1), 1: (3, 0, 1)}]
    m = _track_model(fr, 2, 14)
    ph = m.phantoms[0]
    v = []
    while m.step():
        v.append(ph.vigilance)
    assert v[5] == 0.0 and ph.where_are_they[0] == 0          # wejście w strefie społecznej; sam siebie nie widzi
    assert abs(sum(v) - 0.01) < 1e-9                           # jeden skok społeczna -> osobista: 1² − 0,99


def test_track_outside_people_are_only_stimuli():
    """Osoba idąca ulicą obok parku (ruch 2) jest bodźcem, ale nie phantomem."""
    fr = [{0: (0, -90, 2), 1: (0, 0, 1)}, {0: (0, -3, 2), 1: (0, 0, 1)}, {0: (0, -3, 2), 1: (0, -10, 2)}, {0: (0, -3, 2)}]
    m = _track_model(fr, 2, 14)
    ph = m.phantoms[0]
    for _ in range(10):
        m.step()
    assert ph.track_id == 1 and ph.total_vigilance > 3.0
    m.step()
    assert ph.track_id is None


def test_track_model_observers_and_errors():
    fr = [{0: (0, 0, 1)}] * 3
    m = _track_model(fr, 1, 10, {"track_observers": "model", "aversion_strength": 5.0}).run()
    assert m.phantoms[0].track_id is None and m.phantoms[0].odo > 0
    for bad, kw in (({"aversion_strength": 5.0}, {}), ({"sex_on": True}, {}), ({"end_cycle": 100}, {}), ({}, {"bbox": (0, 0, 7, 7)})):
        try:
            _track_model(fr, 1, 10, bad, **kw)
        except ValueError:
            continue
        raise AssertionError("brak błędu: %s %s" % (bad, kw))


def test_bot_groups_off_and_on():
    m = Model({"bot_nb": 60, "end_cycle": 50}, seed=3)
    assert m.group_leads == [] and len(m.bots) == 60 and all(b.lead is None and b.zf == 1.0 for b in m.bots)
    m = Model({"bot_nb": 60, "end_cycle": 50, "bot_group_on": True, "bot_older_share": 0.2, "bot_bike_share": 0.1,
               "child_zone_factor": 0.5}, seed=3)
    kids = [b for b in m.bots if b.kind == "child"]
    assert m.group_leads and kids and len(m.bots) == 60 + len(kids)
    assert all(b.zf == 0.5 for b in kids) and all(b.lead is not None for b in kids)
    assert all(b.lead is None for b in m.bots if b.kind == "bike")       # grupy tylko z pieszych
    for lead in m.group_leads:
        n = 1 + len(lead.followers)
        assert 2 <= n <= 5 and all(f.lead is lead for f in lead.followers)
    m.run()
    for lead in m.group_leads:
        assert all(f.loc == lead.loc for f in lead.followers)            # członkowie idą w miejscu lidera


def test_child_zone_factor():
    m = Model({"bot_nb": 1, "end_cycle": 5, "planting": "none"}, seed=1)
    ph = m.phantoms[0]
    p = m.p
    q = (ph.loc[0] + p["personal"] * 0.9, ph.loc[1])
    m._ignore = set()
    if not m.obstacles.visible(ph.loc, q, m._ignore):
        return
    assert ph.distance_number(m, q) == 3
    assert ph.distance_number(m, q, 0.5) == 2                         # strefy × 0,5: ta sama odległość dalej



def test_sex_off_and_neutral():
    """Płeć z osobnego generatora: przy czynnikach 1,0 przebieg jak bez płci; domyślnie wyłączona nic nie losuje."""
    base = {"bot_nb": 40, "end_cycle": 120, "bot_group_on": True, "bot_older_share": 0.3}
    a = Model(dict(base), seed=5)
    neutral = dict(base, sex_on=True, male_zone_factor=1.0, phantom_female_zone_factor=1.0, speed_factor_female=1.0,
                   speed_factor_female_older=1.0)
    b = Model(neutral, seed=5)
    assert all(x.sex is None for x in a.bots) and a.phantoms[0].sex is None
    assert any(x.sex == "F" for x in b.bots) and any(x.sex == "M" for x in b.bots) and b.phantoms[0].sex == "F"
    for _ in range(120):
        a.step()
        b.step()
    pa, pb = a.phantoms[0], b.phantoms[0]
    assert (pa.total_adrenaline, pa.total_cortisol, pa.loc) == (pb.total_adrenaline, pb.total_cortisol, pb.loc)


def test_sex_factors():
    m = Model({"bot_nb": 400, "end_cycle": 5, "sex_on": True, "bot_older_share": 0.3, "planting": "none"}, seed=2)
    p = m.p
    men = [b for b in m.bots if b.sex == "M"]
    assert 0.4 < len(men) / len(m.bots) < 0.6
    assert all(b.zf == p["male_zone_factor"] for b in men)
    assert all(b.zf == 1.0 for b in m.bots if b.sex == "F")
    ref = Model({"bot_nb": 400, "end_cycle": 5, "bot_older_share": 0.3, "planting": "none"}, seed=2)
    for b, r in zip(m.bots, ref.bots):
        f = {"walk": p["speed_factor_female"], "older": p["speed_factor_female_older"]}.get(b.kind, 1.0) \
            if b.sex == "F" else 1.0
        assert abs(b.speed - r.speed * f) < 1e-12
    ph = m.phantoms[0]
    assert ph.zself == p["phantom_female_zone_factor"] and abs(ph.speed - ref.phantoms[0].speed * 0.95) < 1e-12
    mm = Model({"bot_nb": 1, "end_cycle": 5, "sex_on": True, "phantom_sex": "M"}, seed=2)
    assert mm.phantoms[0].zself == 1.0 and mm.phantoms[0].cgain == 1.0
    for bad in ({"phantom_sex": "X"}, {"bot_female_share": 1.5}, {"male_zone_factor": 0.0}):
        try:
            Model(dict({"bot_nb": 2, "sex_on": True}, **bad), seed=1)
        except ValueError:
            continue
        raise AssertionError("niepoprawne parametry płci powinny być zablokowane: %s" % bad)


def test_sex_cortisol_gain():
    m = _tiny_model({"sex_on": True, "phantom_female_cortisol_gain": 1.5})
    ph = m.phantoms[0]
    c, a = ph.cortisol, ph.adrenaline
    ph.update_psychophysiology(m)
    c1 = c * m.p["cortisol_cooldown"]
    assert abs(ph.cortisol - (c1 + m.p["cortisol_gain"] * 1.5 * a / (c1 + 1) ** 2)) < 1e-12


def test_visit_count_fixed_is_default():
    """W-k: tryb fixed nic nie zmienia, także przy przestawionych parametrach wzoru."""
    a = Model({"bot_nb": 30, "end_cycle": 100}, seed=4)
    b = Model({"bot_nb": 30, "end_cycle": 100, "visit_pool": 999, "visit_hour": 20.0, "visit_park": "zachodni",
               "visit_dark_on": True}, seed=4)
    assert a.visit_info is None and b.visit_info is None and len(b.bots) == 30
    a.run(); b.run()
    assert a.metrics() == b.metrics()


def test_target_by_length():
    """T-g: przy target_by_length odcinek celu z p ∝ długości; domyślnie każdy odcinek równie prawdopodobny."""
    m = Model({"end_cycle": 1}, seed=3)
    net = m.net
    act = net.active
    L = sum(e.length for e in act)
    longest = max(act, key=lambda e: e.length)
    m.p["target_by_length"] = True
    n = 20000
    hits = sum(net.random_target(m)[0] is longest for _ in range(n))
    assert abs(hits / n - longest.length / L) < 0.01, (hits / n, longest.length / L)
    m.p["target_by_length"] = False
    hits = sum(net.random_target(m)[0] is longest for _ in range(n))
    assert abs(hits / n - 1.0 / len(act)) < 0.01


def test_visit_count_formula():
    """Liczba botów = pula × udział s_g(h, m, dzień, Ta); wartości jak bank_share w SIPD (5b)."""
    base = {"bot_count_mode": "visit", "visit_pool": 1000, "visit_present_share": 0.5, "visit_month": 7,
            "visit_older_pool_share": 0.0, "visit_weekday": 6, "end_cycle": 5}
    m = Model(dict(base, visit_hour=10.5), seed=1)
    assert m.visit_info["n"] == 500 and len(m.bots) == 500 and m.p["bot_older_share"] == 0.0
    m = Model(dict(base, visit_hour=10.5, visit_month=1), seed=1)
    assert m.visit_info["n"] == 200                                    # styczeń × 0,4
    wd = visit_counts(dict(resolved_params(dict(base, visit_weekday=2, visit_hour=10.5))))
    assert wd["n"] == 200                                              # dzień roboczy 8–16 h × 0,4 (GUS BCL 2023)
    old = visit_counts(resolved_params(dict(base, visit_hour=13.0, visit_park="staszica")))
    assert old["older_pool_share"] == 0.290
    assert old["n_older"] == 73 and old["n_regular"] == 248         # 72,5 -> 73; 1000 × 0,71 × 0,35 = 248,4999… -> 248


def test_visit_count_weather_and_dark():
    base = resolved_params({"bot_count_mode": "visit", "visit_pool": 1000, "visit_month": 7, "visit_hour": 15.0,
                            "visit_weekday": 6, "visit_older_pool_share": 0.3})
    typ = visit_counts(dict(base, visit_t_air=27.0, visit_t_typ=27.0))
    hot = visit_counts(dict(base, visit_t_air=35.0, visit_t_typ=27.0))
    assert typ == visit_counts(base)                                   # dzień typowy = bez pogody
    assert hot["share_older"] / typ["share_older"] < hot["share_regular"] / typ["share_regular"] < 1.0
    nost = visit_counts(dict(base, visit_t_air=35.0, visit_t_typ=27.0, visit_stay_heat_on=False))
    assert nost["share_regular"] > hot["share_regular"]                # W-i: upał skraca też pobyt
    jan = dict(base, visit_month=1)
    ev, ev_d = visit_counts(dict(jan, visit_hour=19.0)), visit_counts(dict(jan, visit_hour=19.0, visit_dark_on=True))
    md, md_d = visit_counts(dict(jan, visit_hour=12.0)), visit_counts(dict(jan, visit_hour=12.0, visit_dark_on=True))
    assert ev_d["share_regular"] < ev["share_regular"] and md_d["share_regular"] > md["share_regular"]
    for bad in ({"visit_park": "nowy"}, {"visit_dark_d": 0.0}, {"visit_hour_factors": [1.0] * 5}):
        try:
            Model(dict({"bot_count_mode": "visit"}, **bad), seed=1)
        except ValueError:
            continue
        raise AssertionError("niepoprawne parametry wzoru odwiedzin: %s" % bad)


def test_visit_count_population():
    """Tryb population: suma obecnych po godzinach okna × 1 h = wejścia dnia × pobyt (h); konkurencja parków liniowo."""
    base = resolved_params({"bot_count_mode": "population", "visit_park": "staszica", "visit_month": 7,
                            "visit_weekday": 6, "visit_catchment_share": 0.5})
    v = visit_counts(dict(base, visit_hour=10.0))
    assert v["n"] > 0 and v["older_pool_share"] == 3716 / (27415 + 3716)
    mf = base["visit_month_factors"]
    s = 0.0
    for j in range(64):                                                # całka po oknie 6–22 (kwadranse)
        q = visit_counts(dict(base, visit_hour=6.0 + (j + 0.5) / 4.0))
        s += (q["share_regular"] * 27415 + q["share_older"] * 3716) / 4.0
    daily = 0.5 * (27415 * 0.135 + 3716 * 0.254) * mf[6] / (sum(mf) / 12.0)
    assert abs(s - daily * base["visit_stay_min"] / 60.0) / s < 1e-9, (s, daily)
    half = visit_counts(dict(base, visit_hour=10.0, visit_catchment_share=0.25))
    assert abs(half["n"] - v["n"] / 2.0) <= 1


def test_visit_count_huff_by_park():
    """W-t a: visit_catchment_share = −1 bierze udział Huffa wg parku, osobno < 65 i 65+; bez parku 1."""
    base = resolved_params({"bot_count_mode": "population", "visit_park": "zachodni", "visit_month": 7,
                            "visit_weekday": 6, "visit_hour": 10.0})
    v = visit_counts(base)
    full = visit_counts(dict(base, visit_catchment_share=1.0))
    c, c_old = VISIT_CATCHMENT_PARK["zachodni"]
    assert abs(v["share_regular"] - c * full["share_regular"]) < 1e-12
    assert abs(v["share_older"] - c_old * full["share_older"]) < 1e-12
    nopark = resolved_params({"bot_count_mode": "population", "visit_population": 1000, "visit_population_older": 500})
    one = resolved_params(dict(nopark, visit_catchment_share=1.0))
    assert visit_counts(nopark)["n"] == visit_counts(one)["n"]


def _env_lines():
    # kwadrat: dolna krawędź 70 dB, prawa 60 dB z 2 atraktorami, lewa bez wartości, górna 52 dB
    net = _square_net()
    return [([net[0]], 70.0, 0), ([net[1]], 60.0, 2), ([net[2]], None, 1), ([net[3]], 52.0, 0)]


def _env_model(params=None, seed=1):
    pp = {"bot_nb": 0, "phantom_nb": 1}
    pp.update(params or {})
    return Model(pp, seed=seed, roads=_square_net(), obstacles=[], boundary=[], extras={"env_lines": _env_lines()})


def test_visit_social_equilibrium():
    """R5: Φ zgodne z erf; przy t ≈ 0 starsi spadają do m_min; przy t ≈ 1 bez zmian; punkt stały spełnia równanie."""
    for x in (-2.0, -0.3, 0.0, 0.7, 2.5):
        assert abs(_phi(x) - 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))) < 2e-7
    base = resolved_params({"bot_count_mode": "population", "visit_park": "zachodni", "visit_month": 7,
                            "visit_weekday": 6, "visit_hour": 10.0})
    v0 = visit_counts(base)
    assert visit_counts(dict(base, visit_social_on=True, visit_social_tol_mu=1.0, visit_social_tol_sd=0.0)) == v0
    lo = visit_counts(dict(base, visit_social_on=True, visit_social_tol_mu=0.0, visit_social_tol_sd=0.0))
    assert abs(lo["share_older"] - 0.05 * v0["share_older"]) < 1e-12 and lo["n_regular"] == v0["n_regular"]
    p = dict(base, visit_social_on=True, visit_social_tol_mu=0.6, visit_social_tol_sd=0.05)
    er, eo = 100.0, 60.0
    mr, mo = _visit_social(p, er, eo)
    s = er * mr / (er * mr + eo * mo)
    assert mr == 1.0 and abs(mo - (1.0 - _phi((s - 0.6) / 0.05) * 0.95)) < 1e-9 and 0.05 < mo < 1.0
    try:
        _visit_social(dict(p, visit_social_groups=["youth"]), er, eo)
    except ValueError:
        pass
    else:
        raise AssertionError("R5: zła grupa przyjęta")


def test_env_off_is_inert():
    """Moduł 9 wyłączony: dane hałasu w sieci nic nie zmieniają (ten sam przebieg co bez nich)."""
    a = Model({"bot_nb": 6, "phantom_nb": 1, "end_cycle": 300}, seed=3, roads=_square_net(), obstacles=[], boundary=[])
    b = Model({"bot_nb": 6, "phantom_nb": 1, "end_cycle": 300}, seed=3, roads=_square_net(), obstacles=[], boundary=[],
              extras={"env_lines": _env_lines()})
    a.run(); b.run()
    pa, pb = a.phantoms[0], b.phantoms[0]
    assert (pa.total_adrenaline, pa.total_cortisol, pa.loc) == (pb.total_adrenaline, pb.total_cortisol, pb.loc)
    assert b.edge_L is None and b.noise_w is None and b.env_rng is None


def test_env_noise_edges_weights_and_recovery():
    """N1: waga = długość × exp(β·max(0, L − 55)); brak wartości = noise_default_db; N2: r(L) liniowo 50–80 dB."""
    m = _env_model({"noise_on": True})
    byL = sorted(m.edge_L)
    assert byL == [50.0, 52.0, 60.0, 70.0], byL
    for e in m.net.edges:
        assert abs(e.weight - e.length * math.exp(0.05 * max(0.0, m.edge_L[e.id] - 55.0))) < 1e-9
    assert m.noise_r(50.0) == 1.0 and abs(m.noise_r(65.0) - (1.0 - 0.5 * 0.37)) < 1e-12 and abs(m.noise_r(90.0) - 0.63) < 1e-12
    # N2: phantom na odcinku 70 dB traci adrenalinę wolniej niż przy wyłączonym N2
    slow = _env_model({"noise_on": True, "noise_beta_path": 0.0})
    fast = _env_model({"noise_on": True, "noise_beta_path": 0.0, "noise_recovery_on": False})
    for mm in (slow, fast):
        ph = mm.phantoms[0]
        ph.edge = next(e for e in mm.net.edges if mm.edge_L[e.id] == 70.0)
        ph.adrenaline, ph.cortisol = 5.0, 1.0
        ph.update_psychophysiology(mm)
    assert slow.phantoms[0].adrenaline > fast.phantoms[0].adrenaline
    k = 1.0 - (1.0 - 0.99) * slow.noise_r(70.0)
    assert abs(slow.phantoms[0].adrenaline - 5.0 * k) < 1e-9


def test_env_noise_bots_avoid_switch():
    """N1, S 6.12: noise_bots_avoid = false → boty (bot_graph plain) na samych długościach, phantom dalej omija hałas."""
    on = _env_model({"noise_on": True, "bot_graph": "plain"})
    off = _env_model({"noise_on": True, "bot_graph": "plain", "noise_bots_avoid": False})
    assert on.bot_weights != on.net.lengths and off.bot_weights == off.net.lengths
    assert [e.weight for e in on.net.edges] == [e.weight for e in off.net.edges]


def test_env_noise_route_avoids_loud_edge():
    """N1: przy dużym β trasa z (0,0) do (100,100) idzie cichą stroną (lewa + górna), nie głośną (dolna 70 dB)."""
    m = _env_model({"noise_on": True, "noise_beta_path": 1.0})
    src = next(e for e in m.net.edges if m.edge_L[e.id] == 70.0)
    dst = next(e for e in m.net.edges if m.edge_L[e.id] == 52.0)
    r = m.net.route((src, 0.0 if src.pts[0] == (0, 0) else src.length), (dst, dst.length / 2))
    assert all(m.edge_L[e.id] != 60.0 for e, _a, _b in r), [m.edge_L[e.id] for e, _a, _b in r]


def test_env_attractor_stops():
    """R3: przy p = 1 wejście na odcinek z atraktorem zawsze zatrzymuje na 30–60 s; bez atraktora nigdy."""
    m = _env_model({"att_stop_on": True, "att_stop_p": 1.0, "bot_nb": 0})
    ph = m.phantoms[0]
    for e in m.net.edges:
        ph.edge, ph.stop_left, ph.stop_edge = e, 0, None
        m.env_stop_check(ph)
        if m.edge_stop[e.id]:
            assert 100 <= ph.stop_left <= 200, ph.stop_left
        else:
            assert ph.stop_left == 0
    ph.stop_left = 3
    c0 = ph.loc
    m.step()
    assert ph.stop_left == 2 and ph.loc == c0          # postój: phantom stoi, stres liczony dalej
    m2 = _env_model({"att_stop_on": True, "att_stop_p": 0.0, "bot_nb": 4, "end_cycle": 200})
    m2.run()
    assert m2.env_stops == 0


def test_env_air_multiplier():
    """A1: klasa PIJP 5 mnoży liczbę botów (population) przez 0,62; tabela z pliku wg miesiąca i godziny."""
    import tempfile, os
    base = resolved_params({"bot_count_mode": "population", "visit_park": "zachodni", "visit_month": 7,
                            "visit_weekday": 6, "visit_hour": 10.0})
    v0 = visit_counts(base)
    v5 = visit_counts(dict(base, visit_air_on=True, visit_air_mode="class", visit_air_class=5))
    assert abs(v5["share_regular"] - 0.62 * v0["share_regular"]) < 1e-12
    d = tempfile.mkdtemp()
    f = os.path.join(d, "air.csv")
    with open(f, "w") as fh:
        fh.write("month,hour,air_mult\n" + "".join("7,%d,%s\n" % (h, "0.9" if h == 10 else "1.0") for h in range(24)))
    vt = visit_counts(dict(base, visit_air_on=True, visit_air_file=f))
    assert abs(vt["share_older"] - 0.9 * v0["share_older"]) < 1e-12


# --- T5 (R1 przeglądu ABM 7.12): koszt trasy w słońcu ---
def _shade_lines():
    # kwadrat: dolna i prawa krawędź w słońcu (cień 0), lewa i górna w cieniu (latem 1, bez liści 0,2)
    net = _square_net()
    return [([net[0]], 0.0, 0.0), ([net[1]], 0.0, 0.0), ([net[2]], 1.0, 0.2), ([net[3]], 1.0, 0.2)]


def _sun_model(params=None, seed=1, bots=0):
    pp = {"bot_nb": bots, "phantom_nb": 1}
    pp.update(params or {})
    return Model(pp, seed=seed, roads=_square_net(), obstacles=[], boundary=[], extras={"shade_lines": _shade_lines()})


def test_sun_off_and_neutral_are_inert():
    """T5 wyłączony albo β = 1: dane cienia nic nie zmieniają (ten sam przebieg co bez nich)."""
    kw = {"bot_nb": 6, "phantom_nb": 1, "end_cycle": 300}
    a = Model(dict(kw), seed=3, roads=_square_net(), obstacles=[], boundary=[])
    b = Model(dict(kw), seed=3, roads=_square_net(), obstacles=[], boundary=[], extras={"shade_lines": _shade_lines()})
    c = Model(dict(kw, route_sun_on=True), seed=3, roads=_square_net(), obstacles=[], boundary=[],
              extras={"shade_lines": _shade_lines()})
    for m in (a, b, c):
        m.run()
    pa = a.phantoms[0]
    for m in (b, c):
        pm = m.phantoms[0]
        assert (pa.total_adrenaline, pa.total_cortisol, pa.loc) == (pm.total_adrenaline, pm.total_cortisol, pm.loc)
    assert b.sun_w is None and c.sun_w is None and c.edge_shade is not None and b.noise_w is None and c.noise_w is None


def test_sun_weights_formula_and_season():
    m = _sun_model({"route_sun_on": True, "route_sun_beta": 1.16})
    for e in m.net.edges:
        sh = m.edge_shade[e.id]
        assert abs(e.weight - e.length * (1.0 + 0.16 * (1.0 - 0.5 * sh))) < 1e-9
    assert sorted(m.edge_shade) == [0.0, 0.0, 1.0, 1.0]
    w = _sun_model({"route_sun_on": True, "route_sun_beta": 1.16, "season": "winter"})
    assert sorted(w.edge_shade) == [0.0, 0.0, 0.2, 0.2]


def test_sun_route_avoids_sunny_side():
    """β > 1: trasa z (0,0) do (100,100) idzie stroną w cieniu (lewa + górna)."""
    m = _sun_model({"route_sun_on": True, "route_sun_beta": 2.0})
    src = next(e for e in m.net.edges if (0, 0) in (e.pts[0], e.pts[-1]) and m.edge_shade[e.id] == 0.0)
    dst = next(e for e in m.net.edges if (100, 100) in (e.pts[0], e.pts[-1]) and m.edge_shade[e.id] == 1.0)
    r = m.net.route((src, 0.0 if src.pts[0] == (0, 0) else src.length), (dst, dst.length / 2))
    assert all(m.edge_shade[e.id] == 1.0 for e, a, b in r if abs(b - a) > 1e-9), [m.edge_shade[e.id] for e, _a, _b in r]


def test_sun_combines_with_noise_and_bots_switch():
    pp = {"route_sun_on": True, "route_sun_beta": 2.0, "bot_graph": "plain"}
    on = Model(dict(pp, bot_nb=0, phantom_nb=1), seed=1, roads=_square_net(), obstacles=[], boundary=[],
               extras={"shade_lines": _shade_lines(), "env_lines": _env_lines()})
    off = Model(dict(pp, bot_nb=0, phantom_nb=1, route_sun_bots=False), seed=1, roads=_square_net(), obstacles=[],
                boundary=[], extras={"shade_lines": _shade_lines()})
    assert off.bot_weights == off.net.lengths and on.bot_weights != on.net.lengths
    n = Model(dict(pp, bot_nb=0, phantom_nb=1, noise_on=True), seed=1, roads=_square_net(), obstacles=[], boundary=[],
              extras={"shade_lines": _shade_lines(), "env_lines": _env_lines()})
    for e in n.net.edges:
        nw = math.exp(0.05 * max(0.0, n.edge_L[e.id] - 55.0))
        assert abs(e.weight - e.length * nw * n.sun_w[e.id]) < 1e-9


TESTS = [(name, fn) for name, fn in sorted(globals().items()) if name.startswith("test_") and callable(fn)]


def run_tests(names=None):
    results = []
    for name, fn in TESTS:
        if names and name not in names:
            continue
        t = time.time()
        try:
            fn()
            results.append((name, True, "", round(time.time() - t, 3)))
        except Exception as ex:  # noqa: BLE001 - raport testu
            results.append((name, False, "%s: %s" % (type(ex).__name__, ex), round(time.time() - t, 3)))
    return results


def run_tests_json():
    return json.dumps(run_tests())


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_list(s, cast=float):
    return [cast(x) for x in s.split(",") if x.strip()]


def _cast(k, v):
    d = DEFAULTS.get(k)
    if k in CHOICES:
        return v
    if isinstance(d, bool):
        return v.lower() in ("1", "true", "yes", "tak")
    if isinstance(d, int):
        return int(float(v))
    return float(v)


def _write(path, text):
    if path:
        with open(path, "w", newline="", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)


def _table(rows):
    if not rows:
        return ""
    keys = list(rows[0])
    return "\n".join(["\t".join(keys)] + ["\t".join(str(r.get(k, "")) for k in keys) for r in rows])


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description="PSM – Proxemic Stress Model z awersją do tras (port GAMA).")
    ap.add_argument("--test", action="store_true", help="uruchom testy")
    ap.add_argument("--run", action="store_true", help="pojedynczy przebieg")
    ap.add_argument("--batch", action="store_true", help="przegląd parametrów (--sweep, --aversion, --bots)")
    ap.add_argument("--planting-experiment", action="store_true",
                    help="nasadzenia przy stałej powierzchni: odstęp od skrzyżowań × udział w narożnikach")
    ap.add_argument("--sensitivity", choices=["oat", "lhs"], help="analiza wrażliwości stałych modelu")
    ap.add_argument("--fetch-osm", metavar="NAZWA", help="pobierz park z OpenStreetMap (Overpass) i zapisz GeoJSON")
    ap.add_argument("--process", metavar="PLIK", help="zapisz GeoJSON/Overpass po poprawkach sieci (--out)")
    ap.add_argument("--city", default="Wrocław")
    ap.add_argument("--out", default="park.geojson")
    ap.add_argument("--roads", help="plik ścieżek: .shp, .geojson albo odpowiedź Overpass .json")
    ap.add_argument("--obstacles", help="plik przeszkód: .shp albo .geojson")
    ap.add_argument("--lamps", help="plik lamp (punkty): .shp albo .geojson (Z5, dark_on)")
    ap.add_argument("--per-km", action="store_true",
                    help="eksperymenty: dodaj kolumny przebytej drogi phantoma i stresu na km (profile wieku)")
    ap.add_argument("--cycles", type=int, default=None)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--sweep", action="append", default=[], metavar="PARAM=W1,W2",
                    help="przegląd dowolnego parametru (można podać kilka razy)")
    ap.add_argument("--aversion", default=None, help="skrót: --sweep aversion_strength=...")
    ap.add_argument("--bots", default=None, help="skrót: --sweep bot_nb=...")
    ap.add_argument("--distances", default="1,4,8,12", help="eksperyment nasadzeń: bush_junction_distance (m)")
    ap.add_argument("--shares", default="0,0.5,1", help="eksperyment nasadzeń: bush_junction_share")
    ap.add_argument("--planting-seeds", type=int, default=1, help="ile losowań nasadzeń na wariant")
    ap.add_argument("--params", default=None, help="parametry wrażliwości, np. adrenaline_threshold,hall_multiplier")
    ap.add_argument("--delta", type=float, default=0.1, help="OAT: względna zmiana parametru")
    ap.add_argument("--samples", type=int, default=40, help="LHS: liczba próbek")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--isovist", action="store_true", help="policz izowisty i korelację ze stresem (--run i eksperymenty)")
    ap.add_argument("--jobs", type=int, default=1, help="liczba procesów równoległych w eksperymentach")
    ap.add_argument("--set", action="append", default=[], metavar="KLUCZ=WARTOŚĆ")
    ap.add_argument("--csv", default=None, help="plik wynikowy CSV (wiersz = przebieg)")
    ap.add_argument("--summary", default=None, help="plik CSV z podsumowaniem (średnie, elastyczności, korelacje)")
    ap.add_argument("--edges", default=None, help="--run: mapa stresu i widoczności na odcinkach (CSV)")
    a = ap.parse_args(argv)

    params = {}
    for kv in a.set:
        k, v = kv.split("=", 1)
        params[k] = _cast(k, v)

    if a.test:
        res = run_tests()
        for name, ok, msg, t in res:
            print("%s %-45s %6.2fs %s" % ("OK  " if ok else "FAIL", name, t, msg))
        bad = sum(1 for r in res if not r[1])
        print("%d/%d testów przeszło" % (len(res) - bad, len(res)))
        return 1 if bad else 0

    if a.fetch_osm or a.process:
        if a.fetch_osm:
            data, name = json.dumps(fetch_osm(a.fetch_osm, a.city)), "osm.json"
        else:
            with open(a.process, "rb") as f:
                data, name = f.read(), a.process
        # zapis po poprawkach (łączenie kawałków, uproszczenie, ślepe końce), jak w aplikacji
        roads, obstacles, boundary = load_inputs(data, None, name)
        if LOAD_INFO.get("origin") is None:
            raise SystemExit("plik nie jest w stopniach (WGS84) – nie da się zapisać GeoJSON po poprawkach")
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(processed_geojson(roads, obstacles, boundary, LOAD_INFO["origin"], LOAD_INFO), f,
                      separators=(",", ":"))
        print("zapisano %s (po poprawkach): %d odcinków ścieżek, %d przeszkód, %d skrzyżowań" %
              (a.out, len(roads), len(obstacles), len(junctions(roads))))
        return 0

    inputs = load_files(a.roads, a.obstacles, a.lamps) if a.roads else None
    prog = lambda i, n: print("\r%d/%d" % (i, n), end="", file=sys.stderr)

    if a.run:
        if a.cycles:
            params["end_cycle"] = a.cycles
        kw = dict(roads=inputs[0], obstacles=inputs[1], boundary=inputs[2], extras=inputs.extras) if inputs else {}
        m = Model(params, seed=a.seed, **kw)
        t = time.time()
        m.run()
        m.step()
        print("przebieg: %d cykli w %.1f s, sieć: %d krawędzi, %d składowych" %
              (m.cycle, time.time() - t, len(m.net.edges), m.net.n_components()))
        if m.planting_info:
            print("nasadzenia:", json.dumps(m.planting_info))
        print(json.dumps(m.metrics(), indent=1))
        if a.isovist:
            t = time.time()
            cmp_ = m.isovist_comparison()
            print("izowisty vs stres (Spearman, %.1f s):" % (time.time() - t),
                  json.dumps({k: round(v, 3) for k, v in cmp_.items()}))
        if a.edges:
            _write(a.edges, m.edge_csv())
        if a.csv:
            _write(a.csv, m.summary_csv())
        return 0

    cycles = a.cycles or 3000
    if a.batch or a.planting_experiment or a.sensitivity:
        if a.batch:
            sweep = {}
            for kv in a.sweep:
                k, v = kv.split("=", 1)
                sweep[k] = [_cast(k, x) for x in v.split(",") if x.strip()]
            if a.aversion:
                sweep["aversion_strength"] = _parse_list(a.aversion)
            if a.bots:
                sweep["bot_nb"] = _parse_list(a.bots, int)
            if not sweep:
                sweep = {"aversion_strength": [0.0, 5.0]}
            plan = batch_plan(sweep, a.repeat, a.seed)
            keys = list(sweep)
        elif a.planting_experiment:
            plan = planting_plan(_parse_list(a.distances), _parse_list(a.shares), a.repeat, a.seed, a.planting_seeds)
            keys = ["bush_junction_distance", "bush_junction_share"]
        elif a.sensitivity == "oat":
            plan = oat_plan(a.params.split(",") if a.params else None, a.delta, a.repeat, a.seed, params)
        else:
            plan = lhs_plan(a.params.split(",") if a.params else None, a.samples, a.seed)
        rows = run_plan(plan, cycles, params, inputs, prog, a.jobs, a.isovist, a.per_km)
        print(file=sys.stderr)
        if a.csv:
            _write(a.csv, dict_rows_csv(rows))
        if a.sensitivity == "oat":
            summ = oat_analysis(rows, params)
        elif a.sensitivity == "lhs":
            summ = lhs_analysis(rows, a.params.split(",") if a.params else None)
        else:
            summ = group_summary(rows, keys)
        print(_table(summ))
        if a.summary:
            _write(a.summary, dict_rows_csv(summ))
        return 0

    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
