# Przeszkody widoku z LiDAR (wariant danych PSM, 14.12.2026)

Pliki `park_<park>.geojson` = `web/parki/park_<park>.geojson` z warstwą `obstacles` = przeszkody OSM (`source: osm`) + przeszkody z LiDAR (`source: lidar`). Model PSM bez zmian w kodzie.

- Przeszkoda LiDAR: komórka 1 m z ≥ 2 odbiciami roślinności (klasy 3–5) na wysokości **1,2–2,5 m** nad gruntem (krzew, w którym może ukryć się człowiek; decyzja S 14.12, C-b b, za regułą zarządców parku w Oslo, Evensen i in. 2021) albo z budynkiem. Nalot GUGiK 13.08.2025 (kampania 84169, 40 arkuszy, SHA-256 z `lista_arkuszy_LAZ.csv`).
- Bez przeszkód w pasie 1 m od osi ścieżek; uproszczenie 0,5 m; odrzucone < 2 m²; wielokąty z otworami pocięte na części bez otworów (PSM czyta tylko pierścień zewnętrzny).
- Uruchomienie: `python src/psm.py --run --roads web/parki/przeszkody_lidar/park_<park>.geojson` (bez `--obstacles` z tym samym plikiem, bo wtedy granica parku też staje się przeszkodą).
- Odtworzenie: `web/narzedzia_lidar/laz_maska.py` (LAZ → npz, pole `veg_hi`), potem `web/przeszkody_lidar.py KATALOG_NPZ KATALOG_WYJ`; porównanie: `web/porownaj_przeszkody_lidar.py KATALOG_WYJ KATALOG_PORÓWNANIA 10 10000` → `porownanie.md`, `porownanie_przebiegi.csv`.
- Uwaga: w Zachodnim i Szczytnickim OSM ma już duże wielokąty zadrzewień (76 i 379 tys. m²); przeszkody LiDAR nakładają się na nie. Gałęzie koron w pasie 1,2–2,5 m też są przeszkodą.
