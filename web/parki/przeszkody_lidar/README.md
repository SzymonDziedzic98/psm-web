# Przeszkody widoku z LiDAR (wariant danych PSM, 14.12.2026)

Pliki `park_<park>.geojson` = `web/parki/park_<park>.geojson` z warstwą `obstacles` = przeszkody OSM (`source: osm`) + przeszkody z LiDAR (`source: lidar`). Model PSM bez zmian w kodzie.

- Przeszkoda LiDAR (decyzje S 14.12): roślinność, która zasłania całego człowieka, czyli zwarta **od ziemi do co najmniej 1,2 m**, bez luki u dołu (jeśli widać nogi przechodnia, wiadomo, że tam jest). Komórka 1 m ma odbicia roślinności (klasy 3–5) w każdym z przedziałów 0,2–0,6, 0,6–0,9 i 0,9–1,5 m nad gruntem; wyższe krzewy i żywopłoty też się liczą, korony drzew i podkrzesane krzewy nie. Pas 0–0,2 m pominięty (trawa, szum). Próg 1,2 m: dorosły schyli się za takim krzewem (Evensen i in. 2021). Albo budynek. Nalot GUGiK 13.08.2025 (kampania 84169, 40 arkuszy, SHA-256 z `lista_arkuszy_LAZ.csv`).
- Bez przeszkód w pasie 1 m od osi ścieżek; uproszczenie 0,5 m; odrzucone < 2 m²; wielokąty z otworami pocięte na części bez otworów (PSM czyta tylko pierścień zewnętrzny).
- Uruchomienie: `python src/psm.py --run --roads web/parki/przeszkody_lidar/park_<park>.geojson` (bez `--obstacles` z tym samym plikiem, bo wtedy granica parku też staje się przeszkodą).
- Odtworzenie: `web/narzedzia_lidar/laz_maska.py` (LAZ → npz, pole `col`), potem `web/przeszkody_lidar.py KATALOG_NPZ KATALOG_WYJ`; porównanie: `web/porownaj_przeszkody_lidar.py KATALOG_WYJ KATALOG_PORÓWNANIA 10 10000` → `porownanie.md`, `porownanie_przebiegi.csv`.
- Uwaga: w Zachodnim i Szczytnickim OSM ma już duże wielokąty zadrzewień (76 i 379 tys. m²); przeszkody LiDAR nakładają się na nie.
