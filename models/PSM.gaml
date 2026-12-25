/***
* Name: Hall with Adrenaline and Cortisol + Path Aversion
* Author: Mikołaj Szurlej; Maciej Kamiński (mod: stress->route feedback)
* Description: Phantom develops a soft, probabilistic aversion to path
*              segments where it experienced fear. Aversion biases route
*              choice via dynamic edge weights; it does NOT hard-block paths.
*              aversion_strength = 0.0 reproduces the original baseline model.
* Tags: ABM, proxemics, feedback, route choice
***/

model Hall_AC

global {

    string roads_file <- "Staszica_SHP_sciezki_01.shp";
	file shape_file_roads <- file(roads_file);

   	string obstacle_file <- "Staszica_SHP_krzaki_09.shp";
	file shape_file_obstacles <- file(obstacle_file);

    geometry shape <- envelope(shape_file_roads);
    graph road_network;
    float step <- 0.005 #mn;
    int number_of_flags <- 0;

	float hall_multiplier <- 4.0;

	float intimate   <-  0.45* hall_multiplier;
	float personal <-  1.2 * hall_multiplier;
	float social <-  3.6 * hall_multiplier;
	float public <- 10.0 * hall_multiplier;

	// >>> FEEDBACK: globalne parametry awersji <<<
	// Siła awersji: 0.0 = brak (model identyczny z oryginałem), wyższe = silniejsze unikanie.
	// To jest Twoja zmienna eksperymentalna (odpowiednik "beta" z koncepcji).
	float aversion_strength <- 5.0;
	// Ile "strachu" odkłada się na odcinku, gdy phantom przekroczy próg lęku w danym cyklu.
	float fear_deposit <- 1.0;
	// Tempo zanikania pamięci strachu na odcinku (na cykl). 1.0 = brak zanikania.
	float fear_decay <- 0.999;
	// Co ile cykli przeliczamy graf (przeliczanie co cykl jest kosztowne).
	int reweight_every <- 20;
	// <<< FEEDBACK

	// Boty chodzą po grafie bez wag strachu (nie znają uczuć phantoma). false = dawne zachowanie: boty na grafie ważonym.
	bool bots_plain_graph <- true;
	graph bot_network;
	// Pamięć strachu: false = wspólna na odcinku dla wszystkich phantomów, true = osobna dla każdego phantoma.
	// Przy jednym phantomie oba warianty dają to samo.
	bool individual_fear <- false;
	// Wariant B awersji (decyzja S 20.12.2026; domyślnie jak dotąd, jak w porcie Pythona: fear_target, fear_deposit_mode).
	// "edge" = depozyt na najbliższym odcinku; "junction" = też na pozostałych odcinkach bliższego końca tego odcinka,
	// jeśli to skrzyżowanie (>= 3 odcinki) nie dalej niż fear_junction_m.
	string fear_target <- "edge" among: ["edge", "junction"];
	float fear_junction_m <- 15.0;
	float fear_spacing <- 8.0;         // m, odstęp znaczników fear (tylko rysunek)
	float adrenaline_threshold <- 11.5;
	// "cycle" = depozyt w każdym cyklu z adrenaliną > progu; "episode" = raz na epizod (przy przekroczeniu progu w górę).
	string fear_deposit_mode <- "cycle" among: ["cycle", "episode"];
	// goto w GAMA traktuje wagi grafu także jako koszt RUCHU: na odcinku o wadze 10 × długość agent idzie 10× wolniej.
	// Przy awersji phantom zwalniał więc na odcinkach, na których się bał, zostawał w pobliżu źródła strachu i odkładał
	// kolejny strach (sprzężenie zwrotne; część phantomów prawie stawała). true = ruch z prędkością liczoną po długości,
	// wagi strachu służą tylko do wyboru trasy (jak w porcie Pythona). false = dawne zachowanie.
	bool move_by_length <- true;
	map<road, float> length_weights;

	// >>> ZGODNOŚĆ Z PORTEM (polecenie S 24.12.2026: kod GAML i Pythona ma być identyczny) <<<
	// true = te same reguły co src/psm.py: ruch po odcinku z położeniem s, własna trasa (route), widoczność jako linia
	// phantom -> bot, strach i hałas na odcinku, na którym agent stoi. Te same losowania dają ten sam wynik (replay_file).
	// false = dawne zachowanie: goto, masked_by (wielokąt widoczności), road closest_to (przebiegi sprzed 24.12.2026).
	// Przy path_space ruch zostaje w skillu pedestrian; percepcja i psychofizjologia jak w porcie.
	bool port_rules <- true;
	bool largest_component <- true;    // agenci tylko na największej składowej sieci (jak w porcie)
	string replay_file <- "";          // test zgodności: położenia, prędkości i cele agentów z pliku (web/zgodnosc_gama.py)
	list<string> replay_lines <- [];
	list<road> net_roads <- [];        // odcinki wg net_id
	list<point> net_nodes <- [];
	list<list<int>> net_adj <- [];     // węzeł -> odcinki
	list<float> bot_w <- [];           // wagi botów (plain) wg net_id
	list<float> road_w <- [];          // wagi wspólnego grafu strachu wg net_id
	list<float> bike_w <- [];
	int graph_version <- 0;

	// węzły (końce odcinków zaokrąglone do 1 mm), długości narastająco, największa składowa
	action setup_network {
		map<string, int> idx <- [];
		int k <- 0;
		ask road {
			seg <- [];
			loop q over: shape.points {
				if (empty(seg) or (last(seg) distance_to q) > 1e-9) { seg << q; }
			}
			// zamknięta pętla: GAMA przy wczytaniu SHP ustala własny kierunek obiegu, pole ccw przywraca kierunek z portu
			if (length(seg) > 3 and (first(seg) distance_to last(seg)) < 1e-9 and shape.attributes contains_key "ccw") {
				float ar <- 0.0;
				loop i from: 1 to: length(seg) - 1 { ar <- ar + seg[i - 1].x * seg[i].y - seg[i].x * seg[i - 1].y; }
				if ((ar < 0.0) != (int(shape get "ccw") = 1)) { seg <- reverse(seg); }   // oś y w GAMA idzie w dół
			}
			cum <- [0.0];
			loop i from: 1 to: length(seg) - 1 { cum << last(cum) + (seg[i - 1] distance_to seg[i]); }
			len <- last(cum);
			string ka <- string(int(round(first(seg).x * 1000))) + "_" + string(int(round(first(seg).y * 1000)));
			string kb <- string(int(round(last(seg).x * 1000))) + "_" + string(int(round(last(seg).y * 1000)));
			if !(idx contains_key ka) { idx[ka] <- length(net_nodes); net_nodes << first(seg); net_adj << []; }
			if !(idx contains_key kb) { idx[kb] <- length(net_nodes); net_nodes << last(seg); net_adj << []; }
			na <- idx[ka]; nb <- idx[kb];
			net_id <- k;
			k <- k + 1;
			net_roads << self;
			net_adj[na] << net_id;
			net_adj[nb] << net_id;
		}
		if (largest_component) {
			list<int> comp <- list_with(length(net_nodes), -1);
			int c <- 0;
			list<float> clen <- [];
			loop v from: 0 to: length(net_nodes) - 1 {
				if (comp[v] < 0) {
					list<int> stack <- [v];
					comp[v] <- c;
					loop while: !empty(stack) {
						int u <- last(stack);
						remove index: length(stack) - 1 from: stack;
						loop e over: net_adj[u] {
							int w <- net_roads[e].na = u ? net_roads[e].nb : net_roads[e].na;
							if (comp[w] < 0) { comp[w] <- c; stack << w; }
						}
					}
					clen << sum((net_roads where (comp[each.na] = c)) collect each.len);
					c <- c + 1;
				}
			}
			if (c > 1) {
				int best <- clen index_of max(clen);
				list<road> out <- net_roads where (comp[each.na] != best);
				write "Sieć: " + c + " składowych, pominięto " + length(out) + " odcinków poza największą";
				ask out { do die; }
				net_roads <- []; net_nodes <- []; net_adj <- [];
				do setup_network;
			}
		}
	}

	// położenie i kierunek na odcinku w odległości s od początku (jak Edge.point_at)
	point net_point(road e, float s) {
		int i <- net_seg(e, s);
		float g <- e.cum[i + 1] - e.cum[i];
		float t <- g = 0 ? 0.0 : (max([0.0, min([e.len, s])]) - e.cum[i]) / g;
		point a <- e.seg[i];
		point b <- e.seg[i + 1];
		return {a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t};
	}
	int net_seg(road e, float s) {
		int lo <- 0;
		int hi <- length(e.cum) - 1;
		loop while: hi - lo > 1 {
			int mid <- (lo + hi) div 2;
			if (e.cum[mid] <= s) { lo <- mid; } else { hi <- mid; }
		}
		return lo;
	}

	// najkrótsza trasa wg wag W z (e0, s0) do (e1, s1): [[odcinek, s_od, s_do], ...] (jak Network.route)
	list<list<float>> net_route(int e0, float s0, int e1, float s1, list<float> W) {
		if (e0 = e1) { return [[float(e0), s0, s1]]; }
		road r0 <- net_roads[e0];
		road r1 <- net_roads[e1];
		float f0 <- W[e0] / r0.len;
		float f1 <- W[e1] / r1.len;
		int n <- length(net_nodes);
		list<float> best <- list_with(n, 1e300);
		list<int> prev_e <- list_with(n, -1);   // -1 = start z odcinka e0
		list<int> prev_n <- list_with(n, -1);
		list<float> first_s <- list_with(n, 0.0);
		list<float> hd <- [];                   // kopiec binarny: koszty
		list<int> hv <- [];                     // kopiec binarny: węzły
		loop z from: 0 to: 1 {
			int v <- z = 0 ? r0.na : r0.nb;
			float c <- z = 0 ? s0 * f0 : (r0.len - s0) * f0;
			if (c < best[v]) {
				best[v] <- c;
				first_s[v] <- z = 0 ? 0.0 : r0.len;
				hd << c; hv << v;
				if (length(hd) = 2 and hd[1] < hd[0]) { hd <- [hd[1], hd[0]]; hv <- [hv[1], hv[0]]; }
			}
		}
		float best_total <- 1e300;
		int best_end <- -1;
		loop while: !empty(hd) {
			float cost <- hd[0];
			int u <- hv[0];
			int li <- length(hd) - 1;
			hd[0] <- hd[li]; hv[0] <- hv[li];
			remove index: li from: hd;
			remove index: li from: hv;
			int i <- 0;
			bool go <- true;
			loop while: go {
				int m <- i;
				int l <- 2 * i + 1;
				if (l < li and hd[l] < hd[m]) { m <- l; }
				if (l + 1 < li and hd[l + 1] < hd[m]) { m <- l + 1; }
				if (m = i) { go <- false; }
				else {
					float td <- hd[i]; hd[i] <- hd[m]; hd[m] <- td;
					int tv <- hv[i]; hv[i] <- hv[m]; hv[m] <- tv;
					i <- m;
				}
			}
			if (cost >= best_total) { break; }
			if (cost <= best[u]) {
				float gl <- 1e300;
				if (u = r1.na) { gl <- s1 * f1; }
				if (u = r1.nb) { gl <- (r1.na = r1.nb) ? (r1.len - s1) * f1 : min([gl, (r1.len - s1) * f1]); }
				if (cost + gl < best_total) { best_total <- cost + gl; best_end <- u; }
				loop e over: net_adj[u] {
					road r <- net_roads[e];
					int v <- r.na = u ? r.nb : r.na;
					float nc <- cost + W[e];
					if (nc < best[v]) {
						best[v] <- nc;
						prev_e[v] <- e;
						prev_n[v] <- u;
						hd << nc; hv << v;
						int j <- length(hd) - 1;
						loop while: j > 0 and hd[(j - 1) div 2] > hd[j] {
							int q <- (j - 1) div 2;
							float td <- hd[q]; hd[q] <- hd[j]; hd[j] <- td;
							int tv <- hv[q]; hv[q] <- hv[j]; hv[j] <- tv;
							j <- q;
						}
					}
				}
			}
		}
		if (best_end < 0) { return []; }
		list<list<float>> legs <- [[float(e1), best_end = r1.na ? 0.0 : r1.len, s1]];
		int u <- best_end;
		loop while: prev_e[u] >= 0 {
			int e <- prev_e[u];
			int w <- prev_n[u];
			legs << (net_roads[e].na = w ? [float(e), 0.0, net_roads[e].len] : [float(e), net_roads[e].len, 0.0]);
			u <- w;
		}
		legs << [float(e0), s0, first_s[u]];
		legs <- reverse(legs);
		return legs where (each[1] != each[2]);
	}

	// wagi grafów wg net_id (jak Network.reweight i Model.rebuild_graph)
	action rebuild_weights {
		road_w <- net_roads collect (each.len * (1.0 + aversion_strength * each.fear_memory) * each.noise_w);
		if (individual_fear) {
			ask phantom {
				my_w <- net_roads collect (each.len * each.noise_w);
				loop r over: my_fear.keys { my_w[r.net_id] <- r.len * (1.0 + aversion_strength * my_fear[r]) * r.noise_w; }
			}
		}
		graph_version <- graph_version + 1;
	}
	// <<< ZGODNOŚĆ Z PORTEM

	// >>> PROFILE WIEKU (gałąź feature/profile-wieku; wartości domyślne = model jak w v1.0-ufug) <<<
	// Z3a: prędkość phantoma i koniec przebiegu jako parametry (wcześniej 4 km/h i 10000 na sztywno)
	float phantom_speed_kmh <- 4.0;
	int end_cycle <- 10000;
	float bot_speed_kmh <- 4.0;
	float bot_speed_sd <- 0.3;         // m/s, gauss(0, 0.3) jak dotąd
	// Z3b, Z12: typy botów (udziały od wszystkich botów, suma <= 1; reszta to piesi jak dotąd)
	float bot_older_share <- 0.0;
	float bot_older_speed_factor <- 0.85;
	float bot_run_share <- 0.0;
	float bot_run_speed_kmh <- 10.0;
	float bot_run_speed_sd <- 0.5;     // m/s
	float bot_bike_share <- 0.0;
	float bot_bike_speed_kmh <- 16.0;
	float bot_bike_speed_sd <- 1.0;    // m/s
	bool bike_paths_only <- false;     // rowerzyści tylko na odcinkach z atrybutem bicycle = yes/designated
	// Grupy botów i dzieci (gałąź feature/grupy-dzieci; domyślnie wyłączone; jak _setup_bot_groups w porcie):
	// piesi (walk, older) w jednostkach 1–5 osób; lider idzie jak dotąd, reszta w jego miejscu (przy path_space
	// poza siłą społeczną); dzieci-boty ponad bot_nb; każdy bot grupy to osobny bodziec
	bool bot_group_on <- false;
	// udział jednostek 1..5 osób (12.12, sekcja C3): Pérez-Tejera i in. 2018, Whyte 1980, Moussaïd i in. 2010;
	// poprzedni wektor "0.34,0.30,0.18,0.12,0.06" jako wariant wrażliwości
	string bot_group_shares <- "0.45,0.35,0.10,0.06,0.04";
	float bot_group_speed_penalty <- 0.03;   // prędkość grupy = najwolniejszy × (1 - kara × (n - 1)) (Moussaïd 2010)
	float bot_child_share <- 0.4;            // udział grup 2+ z dzieckiem [założenie]
	float bot_child_speed_factor <- 0.8;     // mnożnik prędkości dziecka (Rygelová 2023)
	float child_zone_factor <- 1.0;          // strefy Halla wobec dziecka × czynnik (przed phantomem)
	// płeć (jak _setup_sex w porcie; domyślnie wyłączona = wynik jak dotąd; decyzje P-a..P-g = a, 2.12.2026)
	bool sex_on <- false;
	float bot_female_share <- 0.5;           // udział kobiet wśród botów [założenie]
	float male_zone_factor <- 1.2;           // odległość do bota-mężczyzny / czynnik (Ruggiero 2021, Iachini 2014)
	string phantom_sex <- "F";               // płeć phantoma: F / M
	float phantom_female_zone_factor <- 1.03;   // phantom-kobieta: strefy × (Sorokowska 2017; czułość 1,6)
	float phantom_female_cortisol_gain <- 1.0;  // phantom-kobieta: przyrost kortyzolu × (czułość 1,2; Grillon 2008)
	float dark_female_factor <- 1.0;         // phantom-kobieta, bot w ciemności: strefy × (czułość 1,3) [założenie]
	float speed_factor_female <- 0.95;       // prędkość kobiet × (Bohannon, Andrews 2011)
	float speed_factor_female_older <- 0.90; // boty older-kobiety ×
	graph bike_network;
	list<road> bike_roads <- [];
	// Z4, Z4b: stożek widzenia i strefy za plecami
	float fov_deg <- 360.0;            // 360 = okręgi jak dotąd
	float rear_factor <- 1.0;          // mnożnik promieni poza stożkiem (Yu i in. 2020: ok. 0,6)
	int rear_zones <- 4;               // ile stref od intymnej istnieje za plecami: 4 = wszystkie, 2 = intymna i osobista
	bool rear_masked <- true;          // za plecami też maskowanie przeszkodami
	// Z4c: kierunek spojrzenia (tylko przy fov_deg < 360)
	float turn_rate_dps <- 0.0;        // °/s, maks. szybkość obrotu spojrzenia; 0 = spojrzenie = kierunek ruchu
	float scan_amp_deg <- 0.0;         // °, amplituda rozglądania się; 0 = brak
	float scan_period_s <- 4.0;        // s, okres rozglądania się
	// Z4d: pamięć widzianych osób: niewidoczny bot zachowuje ostatnią strefę przez memory_s sekund; 0 = bez pamięci
	float memory_s <- 0.0;
	// Z15: uspokajająca obecność innych: spokojni widoczni ludzie (strefa publiczna/społeczna, bez zbliżenia)
	// zmniejszają czujność. false = jak dotąd. Kształt domyślny "saturation" (nasycenie, bez spadku przy tłoku):
	// Lis & Zalewska 2024, Nasar & Jones 1997, Mak & Jim 2018, Jorgensen i in. 2013; "inverted_u" tylko wrażliwość.
	bool company_on <- false;
	float company_strength <- 0.3;     // maks. względne zmniejszenie czujności
	float company_opt <- 5.0;          // [Z] saturation: liczba osób z ok. 2/3 efektu; inverted_u: z maksimum
	string company_shape <- "saturation";  // "saturation" | "inverted_u"
	// Z5: ciemność z lamp
	bool dark_on <- false;
	string lamps_file <- "";           // SHP z punktami lamp; puste = brak lamp (przy dark_on: pełna ciemność)
	float lamp_radius <- 10.0;
	float dark_detect_m <- 9.0;   // mediana fiksacji po zmroku 8,9 m (Fotios, Yang i Uttley 2015, s. 557); wrażliwość 5–10
	// T-g (UF7): cel ruchu na odcinku z p ∝ długości (wariant wrażliwości); false = one_of(road) jak dotąd
	bool target_by_length <- false;
	list<float> road_len_w <- [];
	// Z6: sezon
	string season <- "summer";         // "winter": przeszkody z leaf_cycle = deciduous znikają
	float bush_evergreen_share <- 1.0; // zimą: udział zostających przeszkód bez leaf_cycle
	// Z14: przestrzeń ścieżki i ruch bez przenikania (skill pedestrian, model "advanced" = siła społeczna)
	bool path_space <- false;          // false = ruch po osi ścieżki jak dotąd (goto)
	float path_width_m <- 2.5;         // szerokość ścieżki bez atrybutu width w SHP
	float sfm_shoulder_length <- 0.45; // m, średnica ciała (shoulder_length skilla)
	float sfm_minimal_distance <- 0.25;
	float sfm_A_ped <- 0.16;
	float sfm_B_ped <- 0.1;
	float sfm_relax <- 0.5;
	float sfm_gamma <- 0.35;
	float sfm_lambda <- 0.1;
	float sfm_k <- 200.0;
	float sfm_kappa <- 400.0;
	float ped_consideration_m <- 3.0;
	float sfm_proba_detour <- 0.5;
	float waypoint_tolerance <- 1.0;
	bool hard_core <- true;            // krok zbliżający na < sfm_shoulder_length: krok w bok o 30/60/90° albo stoi
	graph space_network;               // graf odcinków (bez wag) do build_intersection_areas
	// boty i phantomy dla twardego rdzenia. Uwaga: kod gatunku bot nie może odwoływać się do gatunku phantom (także
	// pośrednio przez funkcje globalne): GAMA zmienia wtedy kolejność wykonywania gatunków i wyniki domyślne.
	list<agent> walkers <- [];
	// <<< PROFILE WIEKU

	// >>> RUCH Z PLIKU (decyzja S 24.12.2026: wspólny ruch ludzi SIPD i PSM; jak class Tracks w porcie) <<<
	// Położenia osób pochodzą z zapisu innego modelu (web/tracks_from_sipd.py), PSM liczy na nich tylko stres.
	// Plik: wiersz 1 = psm-ruch;1;krok zapisu [s];liczba osób;liczba klatek;xmin;ymin;xmax;ymax (obrys sieci), dalej jedna
	// klatka na wiersz: "id x y ruch" (1 idzie, 0 siedzi lub stoi, 2 idzie poza siecią, np. ulicą) rozdzielone średnikami, "-" = nikogo. Osoba o numerze i to bot[i].
	bool track_on <- false;            // false = boty z reguł PSM, jak dotąd
	string track_file <- "";
	string track_observers <- "file";  // "file": phantomy to osoby z zapisu; "model": phantomy chodzą po swojemu
	string track_log <- "";            // plik z przebiegiem phantomów cykl po cyklu (do porównania z Pythonem); "" = bez zapisu
	list<string> track_lines <- [];
	list<string> track_buf <- [];
	float track_frame_s <- 1.5;
	int track_frames <- 0;
	float track_x0 <- 0.0;
	float track_y1 <- 0.0;
	float track_level0 <- 0.5;
	int track_i <- -1;
	map<int, list<float>> track_a <- [];
	map<int, list<float>> track_b <- [];

	action setup_track {
		if (track_file = "") { error "track_on wymaga track_file (zapis z web/tracks_from_sipd.py)"; }
		if !(track_observers in ["file", "model"]) { error "track_observers: file / model, nie " + track_observers; }
		if (bot_older_share + bot_run_share + bot_bike_share > 0.0 or bike_paths_only or bot_group_on or sex_on or path_space
			or att_stop_on or bot_count_mode != "fixed") { error "track_on: ruch pochodzi z pliku, wyłącz typy botów, grupy, płeć, path_space, att_stop_on i bot_count_mode"; }
		if (track_observers = "file" and (aversion_strength != 0.0 or route_sun_on)) { error "track_on: trasa phantoma jest zapisana, więc aversion_strength = 0 i route_sun_on = false"; }
		track_lines <- list<string>(text_file(track_file).contents);
		list<string> h <- track_lines[0] split_with ";";
		if (h[0] != "psm-ruch" or h[1] != "1") { error track_file + ": to nie jest zapis ruchu psm-ruch w wersji 1"; }
		track_frame_s <- float(h[2]);
		bot_nb <- int(h[3]);
		track_frames <- int(h[4]);
		track_x0 <- float(h[5]);
		track_y1 <- float(h[8]);
		// GAMA przesuwa obrys sieci do (0, 0) i odwraca oś y
		if (abs(world.shape.width - (float(h[7]) - float(h[5]))) > 0.5 or abs(world.shape.height - (float(h[8]) - float(h[6]))) > 0.5) {
			error track_file + ": zapis ruchu powstał na innej sieci ścieżek (obrys się nie zgadza)";
		}
		if ((end_cycle - 1) * step > (track_frames - 1) * track_frame_s + 1e-6) { error track_file + ": zapis ruchu jest krótszy niż przebieg"; }
	}

	map<int, list<float>> track_parse (int i) {
		map<int, list<float>> out <- [];
		string ln <- track_lines[i + 1];
		if (ln != "-") {
			loop rec over: ln split_with ";" {
				list<string> v <- rec split_with " ";
				out[int(v[0])] <- [float(v[1]) - track_x0, track_y1 - float(v[2]), float(v[3])];
			}
		}
		return out;
	}

	// phantom = idąca osoba o najniższym numerze bez phantoma; po jej wyjściu z parku następna, od poziomu początkowego
	action track_observe {
		ask phantom {
			if (track_id >= 0 and (!(bot[track_id].present) or bot[track_id].outside)) { track_id <- -1; }
		}
		list<int> taken <- phantom collect each.track_id;
		ask phantom {
			if (track_id < 0) {
				list<bot> free <- bot where (each.present and !each.outside and !(int(each) in taken));
				bot o <- free first_with each.moving;
				if (o = nil and !empty(free)) { o <- first(free); }
				if (o != nil) {
					track_id <- int(o);
					taken << track_id;
					where_were_they <- [];
					mem_level <- [];
					gaze_ready <- false;
					vigilance <- track_level0;
					adrenaline <- track_level0;
					cortisol <- track_level0;
				}
			}
			if (track_id >= 0) {
				location <- bot[track_id].location;
				heading <- bot[track_id].heading;
				if (port_rules) { cur_road <- road closest_to location; }   // odcinek dla depozytu strachu i hałasu
			}
		}
	}
	// <<< RUCH Z PLIKU

	// Z14: twardy rdzeń po do walk. Krok start -> location, który zbliża ciało na mniej niż sfm_shoulder_length
	// do innego (i bliżej niż przed krokiem), jest obracany o 30°, 60°, 90° najpierw w stronę przeciwną do
	// blokującego, potem w drugą; pierwszy krok w wolnej przestrzeni bez naruszenia rdzenia wygrywa, inaczej powrót.
	agent core_block(agent a, point start, point q) {
		float sh <- sfm_shoulder_length;
		list<agent> near <- walkers where (each != a and (each.location distance_to start) <= sh + (start distance_to q) + 1e-9);
		loop o over: near {
			float dn <- q distance_to o.location;
			if (dn < sh and dn < (start distance_to o.location)) { return o; }
		}
		return nil;
	}
	point core_fix(agent a, point start, road r) {
		point q <- a.location;
		if (q = start) { return q; }
		agent blk <- core_block(a, start, q);
		if (blk = nil) { return q; }
		float vx <- q.x - start.x;
		float vy <- q.y - start.y;
		float cr <- vx * (blk.location.y - start.y) - vy * (blk.location.x - start.x);
		float fs <- (cr >= 0) ? -1.0 : 1.0;
		loop sgn over: [fs, 0.0 - fs] {
			loop deg over: [30.0, 60.0, 90.0] {
				float t <- deg * sgn;
				point c <- {start.x + vx * cos(t) - vy * sin(t), start.y + vx * sin(t) + vy * cos(t)};
				if ((r = nil or r.free_space covers c) and core_block(a, start, c) = nil) { return c; }
			}
		}
		return start;
	}

	reflex stop_after_steps {
        if (cycle >= end_cycle) {
           	ask phantom{
           		do die;
           	}
           	ask bot{
           		do die;
           	}
           	do pause;
        }
    }

	// ruch z pliku: położenia wszystkich osób w bieżącym cyklu, przed krokiem agentów
	reflex track_place when: track_on and cycle < end_cycle {
		float x <- cycle * step / track_frame_s + 1e-9;
		int i <- int(floor(x));
		float f <- x - i;
		if (i != track_i) {
			track_a <- (track_i >= 0 and i = track_i + 1) ? track_b : track_parse(i);
			track_b <- (i + 1 < track_frames) ? track_parse(i + 1) : track_a;
			track_i <- i;
		}
		ask bot {
			known <- present;
			present <- track_a contains_key int(self);
			if (present) {
				list<float> q <- track_a[int(self)];
				list<float> r <- (track_b contains_key int(self)) ? track_b[int(self)] : q;
				location <- {q[0] + f * (r[0] - q[0]), q[1] + f * (r[1] - q[1])};
				moving <- q[2] = 1.0;
				outside <- q[2] = 2.0;
				if (abs(r[0] - q[0]) + abs(r[1] - q[1]) > 1e-9) { heading <- {q[0], q[1]} towards {r[0], r[1]}; }
			}
		}
		if (track_observers = "file") { do track_observe; }
	}

	int phantom_nb <- 1;
	int bot_nb <- 80;

	// >>> MODUŁ 5c, decyzja W-k a (S, 4.12.2026): liczba botów z wzoru odwiedzin SIPD (jak visit_counts w porcie) <<<
	// s_g = min(1, share × S(m) × H_g(h) × G_g(dzień, h) × W_g(Ta) × W_stay,g(Ta) × D_g(h)); bot_nb = pula × s
	// "fixed" = bot_nb jak dotąd (domyślnie)
	string bot_count_mode <- "fixed";       // "fixed" | "visit" | "population"
	// population (uwaga S 4.12): obecni = Σ_g mieszkańcy_g × visit_catchment_share × p_dnia,g × S(m)/średnia S
	// × F_g(h) / Σ_okna F_g × pobyt [h]; F = H × G × D; boty 1:1 (stres zależy od rzeczywistej gęstości)
	int visit_population <- 0;              // < 65 lat w izochronie 1200 m (0 = z visit_park)
	int visit_population_older <- 0;        // 65+ w izochronie 900 m (spis 2021)
	float visit_catchment_share <- -1.0;    // udział mieszkańców chodzących do tego parku (model Huffa); −1 = wg visit_park, bez parku 1
	// W-t a (S 4.12): udział Huffa wg parku (< 65 w 1200 m, 65+ w 900 m; pula_odwiedzajacych/huff_udzialy.py)
	map<string, list<float>> visit_catchment_park <- ["staszica"::[0.326, 0.507], "poludniowy"::[0.488, 0.706],
		"grabiszynski"::[0.660, 0.740], "szczytnicki"::[0.730, 0.801], "zachodni"::[0.657, 0.705]];
	float visit_rate_day_regular <- 0.135;  // GUS BCL 2023
	float visit_rate_day_older <- 0.254;
	float visit_stay_min <- 60.0;           // średni pobyt w parku (min): Ma, Brindley i Lange 2024; wrażliwość 30–90
	map<string, list<int>> visit_pop_park <- ["staszica"::[27415, 3716], "poludniowy"::[23056, 4483],
		"grabiszynski"::[14836, 2899], "szczytnicki"::[22063, 4827], "zachodni"::[24459, 6813]];
	int visit_pool <- 400;
	float visit_present_share <- 0.25;
	float visit_hour <- 10.0;
	int visit_month <- 7;
	int visit_weekday <- 2;                 // 0 = poniedziałek; 5, 6 = wolne
	float visit_older_pool_share <- 0.2;
	string visit_park <- "";                // W-r: staszica / poludniowy / grabiszynski / szczytnicki / zachodni
	list<float> visit_month_factors <- [0.4, 0.45, 0.7, 0.95, 1.05, 1.0, 1.0, 1.0, 0.9, 0.75, 0.5, 0.4];
	list<float> visit_hour_factors <- [0.0, 0.0, 0.0, 0.0, 0.0, 0.05, 0.2, 0.4, 0.6, 0.8, 1.0, 0.9,
		0.7, 0.7, 0.8, 0.9, 1.0, 1.0, 0.9, 0.7, 0.5, 0.3, 0.1, 0.0];
	list<float> visit_hour_factors_older <- [0.0, 0.0, 0.0, 0.0, 0.0, 0.05, 0.3, 0.6, 0.9, 1.0, 1.0, 0.9,
		0.6, 0.5, 0.6, 0.7, 0.7, 0.6, 0.5, 0.3, 0.15, 0.05, 0.0, 0.0];
	bool visit_avail_on <- true;
	list<float> visit_avail_adult_workday <- [1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.4, 0.4, 0.4, 0.4,
		0.4, 0.4, 0.4, 0.4, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0];   // GUS BCL 2023, tabl. 2: ≈ 0,42 (jak SIPD)
	float visit_t_air <- -999.0;            // −999 = bez pogody (w porcie None)
	float visit_t_typ <- -999.0;
	float visit_cold_slope <- 0.016;
	float visit_heat_t <- 25.0;
	float visit_heat_slope <- 0.03;
	float visit_heat_slope_older <- 0.06;
	bool visit_stay_heat_on <- true;
	float visit_stay_heat_slope <- 0.03;
	float visit_stay_heat_slope_older <- 0.06;
	bool visit_dark_on <- false;
	float visit_dark_d <- 0.62;
	// Moduł 9 (decyzje H, P, R wg rekomendacji, S 4.12.2026; jak SIPD feature/srodowisko): hałas, powietrze, atraktory.
	// Dane: atrybuty odcinków noise_db (LDWN mapy 2022, suma źródeł) i att_stop_n (atraktory ≤ 10 m) w SHP ścieżek.
	bool noise_on <- false;
	float noise_default_db <- 50.0;       // odcinek bez wartości (poniżej progu mapy 55 dB)
	float noise_l0 <- 55.0;               // N1: próg „cichego obszaru” (dB)
	float noise_beta_path <- 0.05;        // N1: waga trasy × exp(β·max(0, L − L0))
	bool noise_bots_avoid <- true;        // N1 dla botów (S 6.12: domyślnie tak; false = tylko phantom, wrażliwość)
	bool noise_recovery_on <- true;       // N2: zanik adrenaliny i kortyzolu × r(L) (Alvarsson i in. 2010)
	float noise_r_lo <- 50.0;
	float noise_r_hi <- 80.0;
	float noise_r_min <- 0.63;
	bool att_stop_on <- false;            // R3 (tylko wrażliwość): krótki postój przy atraktorze
	float att_stop_p <- 0.1;              // p postoju na atraktor przy wejściu na odcinek: 1 − (1 − p)^n
	float att_stop_min_s <- 30.0;
	float att_stop_max_s <- 60.0;
	int env_stops <- 0;                   // licznik postojów (metryka)
	// T5 (R1 przeglądu ABM 7.12; jak SIPD Moduł 4b): koszt trasy w słońcu (Melnikov i in. 2022).
	// Waga odcinka × (1 + (β − 1) · s), s = 1 − (1 − ρ) · cień (pola SHP shade, shade_leaf przy season = winter).
	bool route_sun_on <- false;
	float route_sun_beta <- 1.0;          // β słońca (Singapur 1,16); PR-b a: do kalibracji z Z8
	float route_sun_tree_rho <- 0.5;      // ρ: odcinek w cieniu drzewa liczy się jak (1 − ρ) słońca (Melnikov i in. 2022)
	bool route_sun_bots <- true;          // boty też (jak noise_bots_avoid)
	float path_shade_default <- 0.0;      // cień odcinka bez danych
	bool visit_air_on <- false;           // A1 (P-a c, tylko wrażliwość): liczba botów × mnożnik powietrza
	string visit_air_file <- "";          // air_hourly.csv (month, hour, air_mult) z SIPD env_prep.py
	string visit_air_mode <- "table";     // table = typowy dzień miesiąca; class = cały dzień w klasie visit_air_class
	int visit_air_class <- 4;             // PIJP 0 bardzo dobry … 5 bardzo zły
	list<float> visit_air_mullan <- [1.0, 1.0, 0.94, 0.90, 0.78, 0.62];
	// R5 (S 7.12.2026; Picascia i Mitchell 2022): tolerancja składu odwiedzających, równowaga długookresowa reguły SIPD:
	// obecni grupy g × M_g = 1 − Φ((s_g − mu) / sd)·(1 − m_min), s_g = udział innych grup wśród obecnych (punkt stały)
	bool visit_social_on <- false;
	list<string> visit_social_groups <- ["older"];
	float visit_social_tol_mu <- 0.5;
	float visit_social_tol_sd <- 0.05;
	float visit_social_m_min <- 0.05;

	// Φ przez erf Abramowitza i Steguna 7.1.26 (jak _phi w porcie)
	float phi_cdf (float x) {
		float z <- abs(x) / sqrt(2.0);
		float t <- 1.0 / (1.0 + 0.3275911 * z);
		float er <- 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * exp(-z * z);
		return 0.5 * (1.0 + (x >= 0 ? er : -er));
	}

	float visit_social_over (float sh) {
		if (visit_social_tol_sd = 0) { return sh > visit_social_tol_mu ? 1.0 : 0.0; }
		return phi_cdf((sh - visit_social_tol_mu) / visit_social_tol_sd);
	}

	// R5: [M_regular, M_older] w równowadze (jak _visit_social w porcie)
	list<float> visit_social (float e_reg, float e_old) {
		if (empty(visit_social_groups) or !empty(visit_social_groups where !(each in ["regular", "older"]))) { error "visit_social_groups: regular / older"; }
		if (visit_social_tol_sd < 0 or visit_social_m_min <= 0 or visit_social_m_min > 1) { error "R5: visit_social_tol_sd >= 0, visit_social_m_min w (0, 1]"; }
		float mr <- 1.0; float mo <- 1.0;
		bool done <- false;
		loop times: 500 {
			if (!done) {
				float tot <- e_reg * mr + e_old * mo;
				if (tot <= 0) { done <- true; }
				else {
					float nr <- ("regular" in visit_social_groups) ? 1.0 - visit_social_over(e_old * mo / tot) * (1.0 - visit_social_m_min) : 1.0;
					float no <- ("older" in visit_social_groups) ? 1.0 - visit_social_over(e_reg * mr / tot) * (1.0 - visit_social_m_min) : 1.0;
					if (abs(nr - mr) < 1e-12 and abs(no - mo) < 1e-12) { done <- true; }
					else { mr <- nr; mo <- no; }
				}
			}
		}
		return [mr, mo];
	}

	// A1: mnożnik powietrza dla godziny i miesiąca scenariusza (1 przy visit_air_on = false)
	float visit_air {
		if (!visit_air_on) { return 1.0; }
		if (visit_air_mode = "class") {
			if (visit_air_class < 0 or visit_air_class >= length(visit_air_mullan)) { error "visit_air_class: 0–" + (length(visit_air_mullan) - 1); }
			return visit_air_mullan[visit_air_class];
		}
		if (visit_air_mode != "table") { error "visit_air_mode: table / class, nie " + visit_air_mode; }
		if (visit_air_file = "") { error "visit_air_mode = table wymaga visit_air_file (air_hourly.csv)"; }
		matrix m <- matrix(csv_file(visit_air_file, ",", true));
		int h <- int(visit_hour - 24.0 * floor(visit_hour / 24.0));
		loop i from: 0 to: m.rows - 1 {
			if (int(m[0, i]) = visit_month and int(m[1, i]) = h) { return float(m[2, i]); }
		}
		error visit_air_file + ": brak miesiąca " + visit_month + ", godziny " + h;
		return 1.0;
	}

	// N2: mnożnik tempa zaniku stresu przy L dB: 1 do noise_r_lo, liniowo do noise_r_min przy noise_r_hi
	float noise_r (float L) {
		float t <- min([1.0, max([0.0, (L - noise_r_lo) / (noise_r_hi - noise_r_lo)])]);
		return 1.0 - t * (1.0 - noise_r_min);
	}

	// R3: liczba cykli postoju po wejściu na odcinek e (0 = bez postoju); losuje tylko przy att_n > 0
	int env_stop_draw (road e) {
		if (e = nil or e.att_n <= 0) { return 0; }
		if (flip(1.0 - (1.0 - att_stop_p) ^ e.att_n)) {
			env_stops <- env_stops + 1;
			return max([1, int(floor(rnd(att_stop_min_s, att_stop_max_s) / step + 0.5))]);
		}
		return 0;
	}

	// Moduł 9: odczyt noise_db / att_stop_n z SHP i mnożnik wagi N1 (tylko przy włączonym module)
	action setup_env {
		if (noise_r_hi <= noise_r_lo or noise_r_min < 0 or noise_r_min > 1) { error "Moduł 9: noise_r_hi > noise_r_lo i 0 <= noise_r_min <= 1"; }
		if !(att_stop_min_s >= 0 and att_stop_min_s <= att_stop_max_s and att_stop_p >= 0 and att_stop_p <= 1) { error "Moduł 9: 0 <= att_stop_min_s <= att_stop_max_s, att_stop_p w [0, 1]"; }
		ask road {
			noise_db <- noise_default_db;
			string ls <- string(shape get "noise_db");
			if (ls != nil and ls != "" and ls != "nil") { noise_db <- float(ls); }
			string ns <- string(shape get "att_stop_n");
			if (ns != nil and ns != "" and ns != "nil") { att_n <- int(float(ns)); }
			if (noise_on and noise_beta_path > 0) { noise_w <- exp(noise_beta_path * max([0.0, noise_db - noise_l0])); }
		}
	}
	// T-g: cel ruchu; domyślnie any_location_in(one_of(road)) (to samo losowanie co dotąd)
	point random_target {
		if (!target_by_length) { return any_location_in(one_of(road)); }
		if (empty(road_len_w)) { road_len_w <- list(road) collect each.shape.perimeter; }
		return any_location_in(list(road)[rnd_choice(road_len_w)]);
	}
	// T5: cień odcinka z SHP i mnożnik trasy 1 + (β − 1) · s, składany z hałasem w noise_w (jak _setup_sun)
	action setup_sun {
		if (route_sun_beta <= 0 or route_sun_tree_rho < 0 or route_sun_tree_rho > 1) { error "T5: route_sun_beta > 0, route_sun_tree_rho w [0, 1]"; }
		ask road {
			shade <- path_shade_default;
			string ss <- string(shape get (season = "winter" ? "shade_leaf" : "shade"));
			if (ss = nil or ss = "" or ss = "nil") and season = "winter" { ss <- string(shape get "shade"); }
			if (ss != nil and ss != "" and ss != "nil") { shade <- float(ss); }
			if (route_sun_beta != 1.0) {
				sun_w <- 1.0 + (route_sun_beta - 1.0) * (1.0 - route_sun_tree_rho * shade);   // s = 1 − ρ·cień
				noise_w <- noise_w * sun_w;
			}
		}
	}
	map<string, float> visit_older_share_park <- ["staszica"::0.290, "poludniowy"::0.362, "grabiszynski"::0.365,
		"szczytnicki"::0.378, "zachodni"::0.413];
	list<list<float>> visit_sun_15 <- [[7.188, 7.825, 16.192, 16.829], [6.54, 7.112, 17.092, 17.665], [5.589, 6.138, 17.912, 18.461],
		[5.397, 5.98, 19.757, 20.34], [4.366, 5.044, 20.554, 21.232], [3.823, 4.6, 21.13, 21.907],
		[4.148, 4.884, 21.038, 21.774], [4.999, 5.621, 20.271, 20.892], [5.865, 6.421, 19.153, 19.71],
		[6.666, 7.222, 18.028, 18.583], [6.517, 7.125, 16.1, 16.707], [7.151, 7.812, 15.753, 16.414]];

	float visit_dark (float t, float d) {
		list<float> sn <- visit_sun_15[(visit_month - 1) mod 12];
		if (sn[1] <= t and t <= sn[2]) { return 1.0; }
		if (sn[2] < t and t < sn[3]) { return 1.0 - (1.0 - d) * (t - sn[2]) / (sn[3] - sn[2]); }
		if (sn[0] < t and t < sn[1]) { return d + (1.0 - d) * (t - sn[0]) / (sn[1] - sn[0]); }
		return d;
	}

	float visit_w (float x, bool older) {
		float heat <- older ? visit_heat_slope_older : visit_heat_slope;
		return max([0.05, 1.0 - visit_cold_slope * max([0.0, 20.0 - x])]) * max([0.05, 1.0 - heat * max([0.0, x - visit_heat_t])]);
	}

	float visit_avail (bool older, int hh) {
		return (visit_avail_on and (visit_weekday mod 7) < 5 and !older) ? visit_avail_adult_workday[hh] : 1.0;
	}

	float visit_share (bool older, bool population) {
		float t <- visit_hour - 24.0 * floor(visit_hour / 24.0);
		int h <- int(t);
		list<float> hours <- older ? visit_hour_factors_older : visit_hour_factors;
		float f <- visit_month_factors[(visit_month - 1) mod 12] * hours[h] * visit_avail(older, h);
		if (population) {
			f <- visit_month_factors[(visit_month - 1) mod 12] / (sum(visit_month_factors) / 12.0) * hours[h] * visit_avail(older, h);
			float den <- 0.0;
			loop j from: 0 to: 63 {
				int hj <- int(6.0 + (j + 0.5) / 4.0);
				den <- den + hours[hj] * visit_avail(older, hj);
			}
			den <- den / 4.0;
			f <- den > 0 ? f / den : 0.0;
		}
		if (visit_t_air > -998.0 and visit_t_typ > -998.0) {
			f <- f * visit_w(visit_t_air, older) / visit_w(visit_t_typ, older);
			if (visit_stay_heat_on) {
				float ks <- older ? visit_stay_heat_slope_older : visit_stay_heat_slope;
				f <- f * max([0.3, 1.0 - ks * max([0.0, visit_t_air - visit_heat_t])]) / max([0.3, 1.0 - ks * max([0.0, visit_t_typ - visit_heat_t])]);
			}
		}
		if (visit_dark_on) {
			float a <- 0.0; float b <- 0.0;
			loop j from: 0 to: 63 {
				float x <- 6.0 + (j + 0.5) / 4.0;
				a <- a + hours[int(x)] * visit_avail(older, int(x));
				b <- b + hours[int(x)] * visit_avail(older, int(x)) * visit_dark(x, visit_dark_d);
			}
			f <- f * visit_dark(t, visit_dark_d) * (b > 0 ? a / b : 1.0);
		}
		f <- f * visit_air();                   // Moduł 9, A1: powietrze (1 przy visit_air_on = false)
		if (population) { return f * visit_stay_min / 60.0; }
		return min([1.0, visit_present_share * f]);
	}

	action visit_bot_count {
		if !(bot_count_mode in ["fixed", "visit", "population"]) { error "bot_count_mode: fixed / visit / population, nie " + bot_count_mode; }
		loop v over: [visit_rate_day_regular, visit_rate_day_older] {
			if (v < 0 or v > 1) { error "visit_rate_day_* w [0, 1]: " + v; }
		}
		if !(visit_catchment_share = -1.0 or (visit_catchment_share >= 0 and visit_catchment_share <= 1)) { error "visit_catchment_share: −1 albo [0, 1]"; }
		if (visit_stay_min <= 0 or visit_population < 0 or visit_population_older < 0) { error "visit_stay_min > 0, visit_population(_older) >= 0"; }
		if (length(visit_month_factors) != 12 or length(visit_hour_factors) != 24 or length(visit_hour_factors_older) != 24
			or length(visit_avail_adult_workday) != 24) { error "visit_*: tabele 12 miesięcy i 24 godzin"; }
		if !(visit_present_share > 0 and visit_present_share <= 1) or visit_pool < 0 { error "visit_present_share w (0, 1], visit_pool >= 0"; }
		if !(visit_dark_d > 0 and visit_dark_d <= 1) { error "visit_dark_d w (0, 1]"; }
		string pk <- lower_case(visit_park);
		if (pk != "" and !(visit_older_share_park contains_key pk)) { error "visit_park: staszica / poludniowy / grabiszynski / szczytnicki / zachodni, nie " + visit_park; }
		float old_sh <- pk != "" ? visit_older_share_park[pk] : visit_older_pool_share;
		int n_old <- 0; int n_reg <- 0;
		if (bot_count_mode = "population") {
			int pop <- visit_population; int pop_old <- visit_population_older;
			if (pk != "" and pop = 0 and pop_old = 0) { pop <- visit_pop_park[pk][0]; pop_old <- visit_pop_park[pk][1]; }
			float c <- visit_catchment_share; float c_old <- visit_catchment_share;
			if (c < 0) {                         // W-t a: udział Huffa wg parku
				c <- pk != "" ? visit_catchment_park[pk][0] : 1.0;
				c_old <- pk != "" ? visit_catchment_park[pk][1] : 1.0;
			}
			float e_reg <- pop * c * visit_rate_day_regular * visit_share(false, true);
			float e_old <- pop_old * c_old * visit_rate_day_older * visit_share(true, true);
			if (visit_social_on) { list<float> mm <- visit_social(e_reg, e_old); e_reg <- e_reg * mm[0]; e_old <- e_old * mm[1]; }   // R5
			n_reg <- int(floor(e_reg + 0.5));
			n_old <- int(floor(e_old + 0.5));
		} else {
			float s_reg <- visit_share(false, false);
			float s_old <- visit_share(true, false);
			if (visit_social_on) {                // R5
				list<float> mm <- visit_social(visit_pool * (1.0 - old_sh) * s_reg, visit_pool * old_sh * s_old);
				s_reg <- s_reg * mm[0]; s_old <- s_old * mm[1];
			}
			n_old <- int(floor(visit_pool * old_sh * s_old + 0.5));
			n_reg <- int(floor(visit_pool * (1.0 - old_sh) * s_reg + 0.5));
		}
		bot_nb <- n_reg + n_old;
		if (bot_nb > 0) { bot_older_share <- min([1.0 - bot_run_share - bot_bike_share, n_old / bot_nb]); }
		write "W-k: boty " + bot_nb + " (zwykli " + n_reg + ", starsi " + n_old + ")";
	}

    init {
    	if (track_on) { do setup_track; }
    	if (bot_count_mode != "fixed") { do visit_bot_count(); }
    	if (season = "winter") {
    		// Z6: zimą krzewy liściaste nie zasłaniają (atrybut leaf_cycle w SHP przeszkód, jak w OSM)
    		create obstacle from: shape_file_obstacles with: [leaf::string(read("leaf_cycle"))];
    		ask obstacle {
    			if (leaf = "deciduous") { do die; }
    			else if ((leaf = nil or leaf = "" or leaf = "nil") and !flip(bush_evergreen_share)) { do die; }
    		}
    	} else {
    		create from: shape_file_obstacles species: obstacle  ;
    	}
    	if (bike_paths_only) {
    		create road from: shape_file_roads with: [bike_tag::string(read("bicycle"))];
    	} else {
        	create road from: shape_file_roads ;
        }
        if (port_rules) { do setup_network; }
        if (path_space) {
        	// Z14: atrybut width (m) z SHP, jeśli jest
        	ask road {
        		string ws <- string(shape get "width");
        		if (ws != nil and ws != "" and ws != "nil") { width_m <- float(ws); }
        	}
        }
        if (noise_on or att_stop_on) { do setup_env; }   // Moduł 9 (bez losowania)
        if (route_sun_on) { do setup_sun; }              // T5 (bez losowania)
        if (replay_file != "") {
        	replay_lines <- list<string>(text_file(replay_file).contents);
        	bot_nb <- replay_lines count (each at 0 = "b");
        	phantom_nb <- replay_lines count (each at 0 = "p");
        }
        create bot number: bot_nb {
        	speed <- bot_speed_kmh #km/#h + gauss(0, bot_speed_sd);
			if (port_rules) { speed <- max([0.0, speed]); do net_place(road(one_of(road)), -1.0); }
			else { location <- any_location_in( one_of(road) ); }
			target <- location;
			shape <- triangle(5);
        }
        create phantom number: phantom_nb {
        	speed <- phantom_speed_kmh #km/#h ;
			if (port_rules) { do net_place(road(one_of(road)), -1.0); }
			else { location <- any_location_in(one_of(road)); }
			target <- location;
			shape <- triangle(10);
		}
		if (replay_file != "") {
			list<net_mover> all <- list<net_mover>(bot) + list<net_mover>(phantom);
			loop i from: 0 to: length(all) - 1 { ask all[i] { do load_replay(replay_lines[i]); } }
		}
		// Z3b, Z12: typy botów po utworzeniu agentów (przy udziałach 0 nic się nie losuje: generator jak dotąd)
		if (bot_older_share + bot_run_share + bot_bike_share > 0.0) {
			ask bot {
				float u <- rnd(1.0);
				if (u < bot_run_share) {
					kind <- "run";
					speed <- max([0.0, bot_run_speed_kmh #km/#h + gauss(0, bot_run_speed_sd)]);
				} else if (u < bot_run_share + bot_bike_share) {
					kind <- "bike";
					speed <- max([0.0, bot_bike_speed_kmh #km/#h + gauss(0, bot_bike_speed_sd)]);
				} else if (u < bot_run_share + bot_bike_share + bot_older_share) {
					kind <- "older";
					speed <- speed * bot_older_speed_factor;
				}
			}
			if (bike_paths_only and bot_bike_share > 0.0) {
				bike_roads <- road where (each.bike_tag = "yes" or each.bike_tag = "designated");
				if (!empty(bike_roads)) {
					bike_network <- as_edge_graph(bike_roads);
					// jak w porcie: cała sieć, poza drogą rowerową waga × 1000 (rowerzysta nie utknie na oderwanym kawałku)
					if (port_rules) { bike_w <- net_roads collect ((each in bike_roads) ? each.len : each.len * 1000.0); }
					ask bot where (each.kind = "bike") {
						if (port_rules) { do net_place(one_of(bike_roads), -1.0); }
						else { location <- any_location_in(one_of(bike_roads)); }
						target <- location;
					}
				}
			}
		}
		// płeć (po typach botów, przed przestrzenią ścieżki i grupami)
		if (sex_on) { do setup_sex; }
		// Z14: wolna przestrzeń odcinków (bufor o połowę szerokości), sąsiedztwo, parametry skilla pedestrian
		if (path_space) {
			ask road {
				float w <- (width_m > 0.0) ? width_m : path_width_m;
				do initialize distance: w / 2.0;
				free_space <- shape + (w / 2.0);   // zaokrąglone końce: bez szczelin na załamaniach (jak w Pythonie)
				half_width <- w / 2.0;
			}
			space_network <- as_edge_graph(road);
			ask road { do build_intersection_areas pedestrian_graph: space_network; }
			walkers <- list<agent>(bot) + list<agent>(phantom);
			list<point> placed <- [];
			ask bot {
				do setup_space(placed);
				placed << location;
			}
			ask phantom {
				do setup_space(placed);
				placed << location;
			}
		}
		// grupy botów i dzieci (po przestrzeni ścieżki: członkowie poza walkers)
		if (bot_group_on) { do setup_bot_groups; }
		// Z4c: losowa faza rozglądania się (losowanie tylko przy scan_amp_deg > 0)
		if (scan_amp_deg > 0.0) {
			ask phantom { scan_phase <- rnd(360.0); }
			if (replay_file != "") { ask phantom { scan_phase <- float((replay_lines[bot_nb + int(self)] split_with ";")[5]); } }
		}
		// Z5: lampy
		if (lamps_file != "") {
			create lamp from: file(lamps_file);
		}

		// >>> FEEDBACK: graf z wagami zależnymi od pamięci strachu <<<
		// weights: dla każdej krawędzi (road) waga = długość * (1 + aversion_strength * fear_memory).
		// Przy fear_memory = 0 wszędzie -> waga = długość -> identyczny routing jak w oryginale.
		bot_network <- as_edge_graph(road);
		bool bot_n <- noise_on and noise_beta_path > 0 and noise_bots_avoid;
		bool bot_s <- route_sun_on and route_sun_beta != 1.0 and route_sun_bots;
		if (bot_n or bot_s) {   // Moduł 9, N1 i T5: boty na grafie długość × hałas × słońce
			bot_network <- as_edge_graph(road) with_weights (road as_map (each::(each.shape.perimeter
				* (bot_n ? each.noise_w / each.sun_w : 1.0) * (bot_s ? each.sun_w : 1.0))));
		}
		length_weights <- road as_map (each::each.shape.perimeter);
		bot_w <- net_roads collect (each.len * (bot_n ? each.noise_w / each.sun_w : 1.0) * (bot_s ? each.sun_w : 1.0));
		do rebuild_graph;
		// <<< FEEDBACK
		if (track_on and phantom_nb > 0) { track_level0 <- first(phantom).adrenaline; }
    }

	// płeć: boty i phantom (jak _setup_sex w porcie; GAML: wspólny generator, porównanie statystyczne)
	action setup_sex {
		if (bot_female_share < 0 or bot_female_share > 1) { error "bot_female_share w [0, 1]"; }
		if (min([male_zone_factor, phantom_female_zone_factor, phantom_female_cortisol_gain, dark_female_factor,
				speed_factor_female, speed_factor_female_older]) <= 0) { error "czynniki płci > 0"; }
		if (!(phantom_sex in ["F", "M"])) { error "phantom_sex: F albo M"; }
		ask bot {
			sex <- flip(bot_female_share) ? "F" : "M";
			if (sex = "M") { zf <- male_zone_factor; }
			else if (kind = "walk") { speed <- speed * speed_factor_female; }
			else if (kind = "older") { speed <- speed * speed_factor_female_older; }
		}
		ask phantom {
			sex <- phantom_sex;
			if (sex = "F") {
				speed <- speed * speed_factor_female;
				zself <- phantom_female_zone_factor;
				cgain <- phantom_female_cortisol_gain;
				dark_f <- dark_female_factor;
			}
		}
	}

	// grupy: podział pieszych botów na jednostki (jak _setup_bot_groups w porcie)
	action setup_bot_groups {
		list<float> sh <- (bot_group_shares split_with ",;") collect float(each);
		if (empty(sh) or !empty(sh where (each < 0)) or sum(sh) <= 0) { error "bot_group_shares: nieujemne udziały o dodatniej sumie"; }
		float tot <- sum(sh);
		sh <- sh collect (each / tot);
		list<bot> pool <- shuffle(bot where (each.kind = "walk" or each.kind = "older"));
		int i <- 0;
		loop while: i < length(pool) {
			float u <- rnd(1.0);
			int k <- length(sh);
			float acc <- 0.0;
			bool found <- false;
			loop j from: 0 to: length(sh) - 1 {
				if (!found) {
					acc <- acc + sh[j];
					if (u < acc) { k <- j + 1; found <- true; }
				}
			}
			int nchild <- 0;
			if (k >= 2 and flip(bot_child_share)) { nchild <- (k = 2) ? 1 : rnd(1, 2); }
			int na <- min([k - nchild, length(pool) - i]);
			list<bot> adults <- copy_between(pool, i, i + na);
			i <- i + na;
			if (length(adults) + nchild >= 2) {
				bot lead <- adults[0];
				list<bot> kids <- [];
				if (nchild > 0) {
					create bot number: nchild returns: made {
						kind <- "child";
						zf <- child_zone_factor;
						speed <- max([0.0, (bot_speed_kmh #km/#h + gauss(0, bot_speed_sd)) * bot_child_speed_factor]);
						shape <- triangle(5);
					}
					kids <- made;
				}
				int n <- length(adults) + nchild;
				float slow <- min((adults collect each.speed) + (kids collect each.speed));
				ask lead {
					speed <- slow * max([0.05, 1.0 - bot_group_speed_penalty * (n - 1)]);
					followers <- copy_between(adults, 1, length(adults)) + kids;
					loop f over: followers {
						ask f { lead_bot <- myself; do copy_place(myself); }
					}
				}
			}
		}
		if (path_space) { walkers <- walkers where (bot(each) = nil or bot(each).lead_bot = nil); }
	}

	// >>> FEEDBACK: przebudowa ważonego grafu <<<
	action rebuild_graph {
		if (port_rules) { do rebuild_weights; }
		if (port_rules and !path_space) { return; }   // grafy GAMA tylko dla dawnych reguł i skilla pedestrian
		map<road, float> weights <- road as_map (each:: (each.shape.perimeter * (1.0 + aversion_strength * each.fear_memory) * each.noise_w));
		road_network <- as_edge_graph(road) with_weights weights;
		if (individual_fear) {
			ask phantom {
				map<road, float> w <- road as_map (each:: (each.shape.perimeter * (1.0 + aversion_strength * ((my_fear contains_key each) ? my_fear[each] : 0.0)) * each.noise_w));
				my_network <- as_edge_graph(road) with_weights w;
			}
		}
	}

	// Okresowa aktualizacja: zanikanie strachu na wszystkich odcinkach + przeliczenie grafu.
	reflex update_aversion when: (cycle mod reweight_every) = 0 {
		ask road {
			fear_memory <- fear_memory * fear_decay;
		}
		ask phantom {
			loop r over: my_fear.keys {
				my_fear[r] <- my_fear[r] * fear_decay;
			}
		}
		do rebuild_graph;
	}
	// <<< FEEDBACK

    reflex save_results when: cycle = end_cycle - 1 {
    ask phantom {
        save [
            myself.bot_nb,
            myself.phantom_nb,
            total_adrenaline,
            total_cortisol,
            total_vigilance
        ]
        rewrite: false
        to: "results/summary.csv"
        header: ["bot_nb", "phantom_nb", "total_adrenaline", "total_cortisol", "total_vigilance"];
    }
}

}
species obstacle {
	string leaf <- "";   // Z6: leaf_cycle (tylko przy season = "winter")
	aspect default {
		draw shape color: rgb(0,255,0) at: location ;
	}
}

// ruch po sieci jak Mover w porcie: odcinek + położenie s, trasa liczona przez net_route
species net_mover skills: [pedestrian] {
	point target;
	road cur_road <- nil;       // odcinek, na którym agent stoi
	float cur_s <- 0.0;
	road tgt_road <- nil;
	float tgt_s <- 0.0;
	list<list<float>> legs <- [];
	int leg_i <- 0;
	bool has_route <- false;
	int route_ver <- -1;
	list<string> replay <- [];  // test zgodności: kolejne cele "odcinek:s"
	int replay_i <- 0;

	action net_place(road r, float s) {      // s < 0: losowe położenie na odcinku
		cur_road <- r;
		cur_s <- s < 0 ? rnd(r.len) : s;
		location <- world.net_point(r, cur_s);
		int i <- world.net_seg(r, cur_s);
		heading <- r.seg[i] towards r.seg[i + 1];
		has_route <- false;
	}
	action load_replay(string line) {        // rodzaj;prędkość;odcinek;s;cel,cel,...
		list<string> f <- line split_with ";";
		speed <- float(f[1]);
		do net_place(net_roads[int(f[2])], float(f[3]));
		target <- location;
		replay <- f[4] split_with ",";
	}
	action copy_place(net_mover l) {         // grupy: członek w miejscu lidera
		location <- l.location;
		heading <- l.heading;
		target <- l.target;
		cur_road <- l.cur_road;
		cur_s <- l.cur_s;
	}
	action net_target(list<road> among_roads) {   // nowy cel; pusta lista = cała sieć
		if (!empty(replay)) {
			list<string> q <- replay[replay_i] split_with ":";
			replay_i <- replay_i + 1;
			tgt_road <- net_roads[int(q[0])];
			tgt_s <- float(q[1]);
		} else {
			if (!empty(among_roads)) { tgt_road <- one_of(among_roads); }
			else if (target_by_length) {
				if (empty(road_len_w)) { road_len_w <- net_roads collect each.len; }
				tgt_road <- net_roads[rnd_choice(road_len_w)];
			} else { tgt_road <- one_of(net_roads); }
			tgt_s <- rnd(tgt_road.len);
		}
		target <- world.net_point(tgt_road, tgt_s);
		has_route <- false;
	}
	// fixed_w: wagi stałe w przebiegu, więc trasy nie trzeba liczyć od nowa po przebudowie grafu
	action net_goto(list<float> W, bool fixed_w) {
		if (!has_route or (!fixed_w and route_ver != graph_version)) {
			legs <- world.net_route(cur_road.net_id, cur_s, tgt_road.net_id, tgt_s, W);
			leg_i <- 0;
			has_route <- true;
			route_ver <- graph_version;
		}
		float remaining <- speed * step;
		loop while: remaining > 0 and leg_i < length(legs) {
			list<float> g <- legs[leg_i];
			road e <- net_roads[int(g[0])];
			float s_to <- g[2];
			float left <- (e = cur_road) ? abs(s_to - cur_s) : abs(s_to - g[1]);
			if (e != cur_road) { cur_road <- e; cur_s <- g[1]; }
			bool fwd <- s_to >= cur_s;
			if (remaining >= left) {
				cur_s <- s_to;
				remaining <- remaining - left;
				leg_i <- leg_i + 1;
			} else {
				cur_s <- cur_s + (fwd ? remaining : 0.0 - remaining);
				remaining <- 0.0;
			}
			int i <- world.net_seg(e, cur_s);
			location <- world.net_point(e, cur_s);
			heading <- fwd ? (e.seg[i] towards e.seg[i + 1]) : (e.seg[i + 1] towards e.seg[i]);
		}
	}
}

species bot parent: net_mover {
	string kind <- "walk";   // Z3b, Z12: walk / older / run / bike; grupy: child
	bot lead_bot <- nil;     // grupy: lider, z którym bot idzie
	list<bot> followers <- [];   // grupy: członkowie i dzieci lidera
	float zf <- 1.0;         // grupy: mnożnik stref Halla wobec tego bota (dziecko: child_zone_factor; płeć: male_zone_factor)
	string sex <- "";        // płeć: F / M ("" = wyłączona albo dziecko)
	bool present <- false;   // ruch z pliku: jest w parku w tym cyklu
	bool known <- false;     // ruch z pliku: był w parku w poprzednim cyklu
	bool moving <- false;    // ruch z pliku: idzie ścieżką parku (false = siedzi, stoi albo jest poza siecią)
	bool outside <- false;   // ruch z pliku: idzie poza siecią ścieżek: bodziec, ale nie phantom

	// Z14: start w losowym miejscu przekroju ścieżki (do 20 prób bez nakładania), ciało = punkt, parametry SFM
	action setup_space(list<point> placed) {
		road r <- road closest_to self;
		float h <- max([0.0, r.half_width - sfm_shoulder_length / 2.0]);
		geometry zone <- (h > 0.0) ? (r.shape + h) : r.shape;
		loop times: 20 {
			location <- any_location_in(zone);
			if (empty(placed where ((each distance_to location) < sfm_shoulder_length))) { break; }
		}
		shape <- location;
		pedestrian_model <- "advanced";
		shoulder_length <- sfm_shoulder_length;
		minimal_distance <- sfm_minimal_distance;
		A_pedestrians_SFM <- sfm_A_ped;
		B_pedestrians_SFM <- sfm_B_ped;
		relaxion_SFM <- sfm_relax;
		gama_SFM <- sfm_gamma;
		lambda_SFM <- sfm_lambda;
		k_SFM <- sfm_k;
		kappa_SFM <- sfm_kappa;
		pedestrian_consideration_distance <- ped_consideration_m;
		proba_detour <- sfm_proba_detour;
		tolerance_waypoint <- waypoint_tolerance;
		avoid_other <- true;
		obstacle_species <- [];
	}

	// Moduł 9, R3: przy wejściu na nowy odcinek losuj postój przy atraktorze (jak env_stop_check w porcie)
	int stop_left <- 0;
	road stop_edge <- nil;
	action env_stop_check {
		road e <- nil;
		if (path_space) {
			e <- (current_waypoint != nil and roads_waypoints contains_key current_waypoint) ? road(roads_waypoints[current_waypoint]) : nil;
		} else if (port_rules) {
			e <- cur_road;
		} else if (current_edge != nil) {
			e <- road(current_edge);
			if (e = nil) { e <- road closest_to self; }
		}
		if (e != stop_edge) {
			stop_edge <- e;
			stop_left <- world.env_stop_draw(e);
		}
	}

	reflex normal_move when: lead_bot = nil and !track_on {   // grupy: członek idzie w miejscu lidera (ustawia go lider)
		if (att_stop_on and stop_left > 0) {   // Moduł 9, R3: postój przy atraktorze
			stop_left <- stop_left - 1;
		} else {
			bool on_bike_net <- (kind = "bike") and (bike_network != nil);
			if (path_space) {
				point start <- location;
				if (final_waypoint = nil) {
					target <- on_bike_net ? any_location_in(one_of(bike_roads)) : world.random_target();
					do compute_virtual_path pedestrian_graph: (on_bike_net ? bike_network : (bots_plain_graph ? bot_network : road_network)) target: target;
				}
				do walk;
				if (hard_core) {
					road r <- (current_waypoint != nil and roads_waypoints contains_key current_waypoint) ? road(roads_waypoints[current_waypoint]) : (road closest_to self);
					location <- world.core_fix(self, start, r);
				}
				if (location != start) { heading <- start towards location; }   // walk nie ustawia heading
				if (port_rules) {
					road wr <- (current_waypoint != nil and roads_waypoints contains_key current_waypoint) ? road(roads_waypoints[current_waypoint]) : nil;
					if (wr != nil) { cur_road <- wr; }
				}
			} else if (port_rules) {
				if ((target distance_to location) < 1) { do net_target(on_bike_net ? bike_roads : []); }
				else if (on_bike_net) { do net_goto(bike_w, true); }
				else if (bots_plain_graph) { do net_goto(bot_w, true); }
				else { do net_goto(road_w, false); }
			} else {
				if ((target distance_to location)<1) {
					target <- on_bike_net ? any_location_in(one_of(bike_roads)) : world.random_target();
				}
				else {
					if (on_bike_net) {
						do goto target: target on: bike_network;
					} else if (move_by_length) {
						do goto target: target on: (bots_plain_graph ? bot_network : road_network) move_weights: length_weights;
					} else {
						do goto target: target on: (bots_plain_graph ? bot_network : road_network);
					}
				}
			}
			if (att_stop_on) { do env_stop_check; }
		}
		loop f over: followers {               // grupy: członkowie w miejscu lidera
			ask f { do copy_place(myself); }
		}
	}

	aspect default {
		if (path_space) { draw triangle(1.0) rotate: heading + 90 color: #brown; }
		else { draw shape rotate: heading + 90 color: #brown; }
	}
}

species fear {
	float transparency;
	aspect default {
    	draw circle(10) color: rgb(255, 0, 0, int(transparency));
	}
}

species phantom parent: net_mover {

   float total_adrenaline <- 0.0;
    float total_cortisol   <- 0.0;
    float total_vigilance  <- 0.0;

   // własna pamięć strachu i graf (tylko przy individual_fear = true)
   map<road, float> my_fear <- [];
   list<float> my_w <- [];   // własne wagi odcinków (port_rules)
   graph my_network;
   bool in_fear <- false;   // wariant B: czy trwa epizod strachu

   float vigilance <- 0.5;
   float adrenaline <- 0.5;
   float cortisol <- 0.5;

   float adrenaline_cooldown <- 0.99;
   float cortisol_cooldown <- 0.999;

   list<int> where_are_they <- [];
   list<int> where_were_they <- [];
   string sex <- "";        // płeć phantoma ("" = wyłączona)
   float zself <- 1.0;      // płeć: mnożnik stref phantoma
   float cgain <- 1.0;      // płeć: mnożnik przyrostu kortyzolu
   float dark_f <- 1.0;     // płeć: mnożnik stref wobec bota w ciemności

   geometry public_perception_geometry update: port_rules ? nil : (circle(public, location) masked_by obstacle);
   geometry social_perception_geometry update: port_rules ? nil : (circle(social, location) masked_by obstacle);
   geometry personal_perception_geometry update: port_rules ? nil : (circle(personal, location) masked_by obstacle);
   geometry intimate_perception_geometry update: port_rules ? nil : (circle(intimate, location) masked_by obstacle);
   // Z4b: strefy za plecami (liczone tylko przy fov_deg < 360; promienie × rear_factor, rear_zones stref od intymnej)
   geometry rear_intimate_geometry update: (!port_rules and fov_deg < 360.0 and rear_zones >= 1) ? (rear_masked ? (circle(intimate * rear_factor, location) masked_by obstacle) : circle(intimate * rear_factor, location)) : nil;
   geometry rear_personal_geometry update: (!port_rules and fov_deg < 360.0 and rear_zones >= 2) ? (rear_masked ? (circle(personal * rear_factor, location) masked_by obstacle) : circle(personal * rear_factor, location)) : nil;
   geometry rear_social_geometry   update: (!port_rules and fov_deg < 360.0 and rear_zones >= 3) ? (rear_masked ? (circle(social * rear_factor, location) masked_by obstacle) : circle(social * rear_factor, location)) : nil;
   geometry rear_public_geometry   update: (!port_rules and fov_deg < 360.0 and rear_zones >= 4) ? (rear_masked ? (circle(public * rear_factor, location) masked_by obstacle) : circle(public * rear_factor, location)) : nil;

   // Z4c: spojrzenie obraca się ku kierunkowi ruchu najwyżej o turn_rate_dps × krok, plus rozglądanie się
   float gaze <- 0.0;
   float look <- 0.0;
   bool gaze_ready <- false;
   float scan_phase <- 0.0;
   reflex update_gaze when: fov_deg < 360.0 {
      // port_rules: kąty jak w porcie (oś y w górę; w GAMA oś y idzie w dół, więc znak przeciwny)
      float hd <- port_rules ? 0.0 - heading : heading;
      if (!gaze_ready or turn_rate_dps <= 0.0) {
         gaze <- hd;
         gaze_ready <- true;
      } else {
         float d <- hd - gaze;
         d <- d - 360.0 * floor((d + 180.0) / 360.0);
         if (port_rules and d > 180.0 - 1e-7) { d <- -180.0; }   // zawrócenie: zawsze ta sama strona, nie szum zaokrągleń
         float mx <- turn_rate_dps * step;
         gaze <- gaze + max([0.0 - mx, min([mx, d])]);
      }
      look <- gaze;
      if (scan_amp_deg > 0.0) {
         look <- gaze + scan_amp_deg * sin(360.0 * time / scan_period_s + scan_phase);
      }
   }

   int track_id <- -1;   // ruch z pliku: numer osoby, którą jest phantom (-1 = żadna)

   list<int> mem_level <- [];
   list<int> mem_cycle <- [];

   // strefa bota jak distance_number w porcie: odległość + linia widoczności (przeszkody, w których stoi phantom, pomijane)
   list<obstacle> inside_obst <- [];
   bool sees(point q) {
      return empty((obstacle overlapping line([location, q])) - inside_obst);
   }
   bool lit(point q) {
      lamp l <- lamp closest_to q;
      return l != nil and (l distance_to q) <= lamp_radius;
   }
   int zone_port(point q, float zfac) {
      float d <- location distance_to q;
      if (fov_deg < 360.0) {
         float off <- (d > 0.0 ? 0.0 - (location towards q) : 0.0) - look;
         off <- abs(off - 360.0 * floor((off + 180.0) / 360.0));
         if (off > fov_deg / 2.0) {            // za plecami: rear_zones stref od intymnej, promienie × rear_factor
            int lv <- (d <= intimate * rear_factor) ? 4 : ((d <= personal * rear_factor) ? 3 : ((d <= social * rear_factor) ? 2 : ((d <= public * rear_factor) ? 1 : 0)));
            if (lv < 5 - rear_zones) { return 0; }
            if (dark_on and d > dark_detect_m and !lit(q)) { return 0; }
            if (rear_masked and !sees(q)) { return 0; }
            return lv;
         }
      }
      if (d > public) { return 0; }
      if (dark_on and d > dark_detect_m and !lit(q)) { return 0; }
      if (!sees(q)) { return 0; }
      if (zfac != 1.0) { d <- d / zfac; }
      if (dark_f != 1.0 and dark_on and !lit(q)) { d <- d / dark_f; }
      return (d <= intimate) ? 4 : ((d <= personal) ? 3 : ((d <= social) ? 2 : 1));
   }

   reflex update_psychophysiology when: !track_on or track_observers = "model" or track_id >= 0 {
      if (port_rules) { inside_obst <- obstacle overlapping location; }
      if (track_on) {   // ruch z pliku: tylko osoby w parku, bez samego siebie
         where_are_they <- bot collect ((each.present and int(each) != track_id) ? (port_rules ? zone_port(each.location, 1.0) : distance_number(each.location)) : 0);
      } else if (port_rules) {
         where_are_they <- bot collect zone_port(each.location, each.zf * zself);
      } else { where_are_they <- bot collect ((each.zf * zself = 1.0 and dark_f = 1.0) ? distance_number(each.location) : distance_number_z(each.location, each.zf * zself)); }
      if (memory_s > 0.0) {
         if (length(mem_level) != length(where_are_they)) {
            mem_level <- list_with(length(where_are_they), 0);
            mem_cycle <- list_with(length(where_are_they), -1000000000);
         }
         float span <- memory_s / step;
         loop i from: 0 to: (length(where_are_they) - 1) {
            if (where_are_they[i] > 0) {
               mem_level[i] <- where_are_they[i];
               mem_cycle[i] <- cycle;
            } else if ((cycle - mem_cycle[i]) <= span) {
               where_are_they[i] <- mem_level[i];
            }
         }
      }

      if (track_on and !empty(where_were_they)) {   // wejście do parku to nie zbliżenie: pierwszy cykl osoby bez skoku strefy
         ask bot where !each.known { myself.where_were_they[int(self)] <- myself.where_are_they[int(self)]; }
      }

      float cc <- cortisol_cooldown;
      float ac <- adrenaline_cooldown;
      if (noise_on and noise_recovery_on) {   // Moduł 9, N2: wolniejszy zanik w hałasie
         road rn <- port_rules ? cur_road : (road closest_to self);
         if (rn != nil) {
            float r <- world.noise_r(rn.noise_db);
            cc <- 1.0 - (1.0 - cc) * r;
            ac <- 1.0 - (1.0 - ac) * r;
         }
      }
      cortisol <- cortisol * cc;
      cortisol <- cortisol + 0.2 * cgain * adrenaline / ((cortisol + 1.0)*(cortisol + 1.0));

      vigilance <- required_vigilance();
      if (company_on) {
         vigilance <- vigilance * company_factor();
      }

      adrenaline <- adrenaline * ac;
      adrenaline <- adrenaline + vigilance;

      where_were_they <- where_are_they;
      if (adrenaline > adrenaline_threshold) {
    	if (port_rules ? empty(fear where ((each.location distance_to location) <= fear_spacing)) : empty(fear at_distance 8)) {
        	create fear {
           		location <- myself.location;
            	transparency <- int(min(255.0, 255.0 * myself.adrenaline / 20.0));
      		}
   		}

   		// >>> FEEDBACK: odłóż strach na NAJBLIŻSZYM odcinku ścieżki <<<
   		// To jest "ślad" — odcinek, na którym phantom się przestraszył,
   		// staje się mniej atrakcyjny przy przyszłym wyborze trasy.
   		road scared_road <- port_rules ? cur_road : (road closest_to self);
   		if (scared_road != nil and (fear_deposit_mode != "episode" or !in_fear)) {
   			list<road> scared <- [scared_road];
   			if (fear_target = "junction") {
   				point pa <- first(scared_road.shape.points);
   				point pb <- last(scared_road.shape.points);
   				point nd <- ((pa distance_to location) <= (pb distance_to location)) ? pa : pb;
   				list<road> inc <- port_rules ? remove_duplicates(net_adj[(pa distance_to location) <= (pb distance_to location) ? scared_road.na : scared_road.nb] collect net_roads[each]) : road where ((first(each.shape.points) distance_to nd) < 0.001 or (last(each.shape.points) distance_to nd) < 0.001);
   				if (length(inc) >= 3 and (nd distance_to location) <= fear_junction_m) {
   					scared <- [scared_road] + (inc - scared_road);
   				}
   			}
   			loop sr over: scared {
   				sr.fear_memory <- sr.fear_memory + fear_deposit;
   				if (individual_fear) {
   					my_fear[sr] <- ((my_fear contains_key sr) ? my_fear[sr] : 0.0) + fear_deposit;
   				}
   			}
   		}
   		// <<< FEEDBACK
   		in_fear <- true;
   	} else {
   		in_fear <- false;
   	}
   	total_adrenaline <- total_adrenaline + adrenaline;
        total_cortisol   <- total_cortisol   + cortisol;
        total_vigilance  <- total_vigilance  + vigilance;
      if (track_on and track_log != "") {
         track_buf << "" + cycle + "," + int(self) + "," + track_id + "," + (track_id >= 0 and bot[track_id].moving ? 1 : 0) + "," + (location.x + track_x0)
            + "," + (track_y1 - location.y) + "," + vigilance + "," + adrenaline + "," + cortisol;
      }
}
   reflex track_save when: track_on and track_log != "" and int(self) = phantom_nb - 1 and ((cycle mod 500) = 499 or cycle >= end_cycle - 1) {
      if (!empty(track_buf)) { save concatenate(track_buf, "\n") + "\n" to: track_log format: "text" rewrite: false; }
      track_buf <- [];
   }

   int distance_number(geometry loc) {
      // Z5: osoba poza kręgiem lampy niewidoczna dalej niż dark_detect_m
      if (dark_on and (location distance_to loc) > dark_detect_m) {
         lamp l <- lamp closest_to loc;
         if (l = nil or (l distance_to loc) > lamp_radius) { return 0; }
      }
      // Z4, Z4b: poza stożkiem widzenia (kąt od kierunku ruchu > fov_deg / 2) tylko strefy za plecami
      if (fov_deg < 360.0 and (location distance_to loc) > 0.0) {
         float off <- (self towards loc) - look;
         off <- abs(off - 360.0 * floor((off + 180.0) / 360.0));
         if (off > fov_deg / 2.0) {
            if (rear_intimate_geometry != nil and rear_intimate_geometry covers loc) { return 4; }
            if (rear_personal_geometry != nil and rear_personal_geometry covers loc) { return 3; }
            if (rear_social_geometry != nil and rear_social_geometry covers loc) { return 2; }
            if (rear_public_geometry != nil and rear_public_geometry covers loc) { return 1; }
            return 0;
         }
      }
      if (intimate_perception_geometry covers loc)     { return 4; }
      if (personal_perception_geometry covers loc)   { return 3; }
      if (social_perception_geometry covers loc)   { return 2; }
      if (public_perception_geometry covers loc)   { return 1; }
      return 0;
   }

   int company <- 0;

   // Z15: mnożnik czujności od spokojnych widocznych osób
   float company_factor {
      int c <- 0;
      if (length(where_were_they) > 0) {
         loop i from: 0 to: (length(where_are_they) - 1) {
            if (where_are_they[i] >= 1 and where_are_they[i] <= 2 and where_are_they[i] <= where_were_they[i]) {
               c <- c + 1;
            }
         }
      }
      company <- c;
      if (c = 0 or company_opt <= 0.0) { return 1.0; }
      float x <- c / company_opt;
      if (company_shape = "inverted_u") { return 1.0 - company_strength * x * exp(1.0 - x); }
      // nasycenie: 1 − exp(−ln3·x) = 2/3 przy c = company_opt
      return 1.0 - company_strength * (1.0 - exp(-ln(3.0) * x));
   }

   // grupy: strefa wobec dziecka – widoczność jak dla dorosłego, poziom z odległości / zf (tylko przed phantomem)
   int distance_number_z(geometry loc, float zfac) {
      int z <- distance_number(loc);
      if (z = 0) { return 0; }
      float d <- location distance_to loc;
      if (fov_deg < 360.0 and d > 0.0) {
         float off <- (self towards loc) - look;
         off <- abs(off - 360.0 * floor((off + 180.0) / 360.0));
         if (off > fov_deg / 2.0) { return z; }
      }
      d <- d / zfac;
      if (dark_f != 1.0 and dark_on) {          // płeć: phantom-kobieta wobec bota poza kręgiem lampy
         lamp l <- lamp closest_to loc;
         if (l = nil or (l distance_to loc) > lamp_radius) { d <- d / dark_f; }
      }
      return (d <= intimate) ? 4 : ((d <= personal) ? 3 : ((d <= social) ? 2 : ((d <= public) ? 1 : 0)));
   }

   float required_vigilance {
      if (length(where_were_they) = 0) {
         return 0.0;
      }
      float total <- 0.0;
      loop i from: 0 to: (length(where_are_they) - 1) {
         if (where_were_they[i] < where_are_they[i]) {
            int diff <- where_are_they[i] - where_were_they[i];
            total <- total + (diff * diff - 0.99);
         }
      }
      return total;
   }

	// >>> FEEDBACK: routing po WAŻONYM grafie <<<
	// goto z parametrem on: road_network (ważony) -> phantom wybiera trasę
	// minimalizującą sumę wag, czyli unika odcinków o wysokim fear_memory.
	// Mechanika ruchu i losowania celu pozostaje bez zmian.
	// Z14: jak u botów
	action setup_space(list<point> placed) {
		road r <- road closest_to self;
		float h <- max([0.0, r.half_width - sfm_shoulder_length / 2.0]);
		geometry zone <- (h > 0.0) ? (r.shape + h) : r.shape;
		loop times: 20 {
			location <- any_location_in(zone);
			if (empty(placed where ((each distance_to location) < sfm_shoulder_length))) { break; }
		}
		shape <- location;
		pedestrian_model <- "advanced";
		shoulder_length <- sfm_shoulder_length;
		minimal_distance <- sfm_minimal_distance;
		A_pedestrians_SFM <- sfm_A_ped;
		B_pedestrians_SFM <- sfm_B_ped;
		relaxion_SFM <- sfm_relax;
		gama_SFM <- sfm_gamma;
		lambda_SFM <- sfm_lambda;
		k_SFM <- sfm_k;
		kappa_SFM <- sfm_kappa;
		pedestrian_consideration_distance <- ped_consideration_m;
		proba_detour <- sfm_proba_detour;
		tolerance_waypoint <- waypoint_tolerance;
		avoid_other <- true;
		obstacle_species <- [];
	}

	// Moduł 9, R3: przy wejściu na nowy odcinek losuj postój przy atraktorze (jak env_stop_check w porcie)
	int stop_left <- 0;
	road stop_edge <- nil;
	action env_stop_check {
		road e <- nil;
		if (path_space) {
			e <- (current_waypoint != nil and roads_waypoints contains_key current_waypoint) ? road(roads_waypoints[current_waypoint]) : nil;
		} else if (port_rules) {
			e <- cur_road;
		} else if (current_edge != nil) {
			e <- road(current_edge);
			if (e = nil) { e <- road closest_to self; }
		}
		if (e != stop_edge) {
			stop_edge <- e;
			stop_left <- world.env_stop_draw(e);
		}
	}

	reflex normal_move when: !track_on or track_observers = "model" {   // ruch z pliku: położenie ustawia track_place
		if (att_stop_on and stop_left > 0) {   // Moduł 9, R3: postój przy atraktorze
			stop_left <- stop_left - 1;
		} else {
			if (path_space) {
				// ten sam cel; trasa przeliczana po każdej przebudowie wag strachu (co reweight_every cykli)
				point start <- location;
				if (final_waypoint = nil) {
					target <- world.random_target();
					do compute_virtual_path pedestrian_graph: (individual_fear ? my_network : road_network) target: target;
				} else if ((cycle mod reweight_every) = 0) {
					do compute_virtual_path pedestrian_graph: (individual_fear ? my_network : road_network) target: target;
				}
				do walk;
				if (hard_core) {
					road r <- (current_waypoint != nil and roads_waypoints contains_key current_waypoint) ? road(roads_waypoints[current_waypoint]) : (road closest_to self);
					location <- world.core_fix(self, start, r);
				}
				if (location != start) { heading <- start towards location; }   // walk nie ustawia heading
				if (port_rules) {
					road wr <- (current_waypoint != nil and roads_waypoints contains_key current_waypoint) ? road(roads_waypoints[current_waypoint]) : nil;
					if (wr != nil) { cur_road <- wr; }
				}
			} else if (port_rules) {
				if ((target distance_to location) < 1) { do net_target([]); }
				else { do net_goto(individual_fear ? my_w : road_w, false); }
			} else {
				if ((target distance_to location)<1) {
					target <- world.random_target();
				}
				else {
					if (move_by_length) {
						do goto target: target on: (individual_fear ? my_network : road_network) move_weights: length_weights;
					} else {
						do goto target: target on: (individual_fear ? my_network : road_network);
					}
				}
			}
			if (att_stop_on) { do env_stop_check; }
		}
	}
	// <<< FEEDBACK

	aspect hall {
    	draw (port_rules ? (circle(public, location) masked_by obstacle) : public_perception_geometry) color: blend(#brown, #blue, 0.3) ;
	}
	aspect hall2 {
    	draw (port_rules ? (circle(social, location) masked_by obstacle) : social_perception_geometry) color: blend(#brown, #blue, 0.8) ;
	}
	aspect default {
		if (path_space) { draw triangle(2.0) rotate: heading + 90 color: #blue; }
		else { draw shape rotate: heading + 90 color: #blue; }
	}
}

species road skills: [pedestrian_road] {
    rgb color <- rgb(0,0,0) ;
    int net_id <- -1;        // port_rules: numer odcinka, węzły końcowe, punkty, długość narastająco
    int na <- -1;
    int nb <- -1;
    list<point> seg <- [];
    list<float> cum <- [];
    float len <- 0.0;
    string bike_tag <- "";   // Z12: atrybut bicycle (tylko przy bike_paths_only)
    float width_m <- 0.0;    // Z14: atrybut width z SHP (0 = brak, wtedy path_width_m)
    float half_width <- 0.0;
    float noise_db <- 0.0;   // Moduł 9: LDWN odcinka (dB; ustawiane tylko przy noise_on / att_stop_on)
    int att_n <- 0;          // Moduł 9, R3: liczba atraktorów przy odcinku
    float noise_w <- 1.0;    // Moduł 9, N1 (i T5): mnożnik wagi trasy (1 = wyłączony)
    float shade <- 0.0;      // T5: udział cienia odcinka
    float sun_w <- 1.0;      // T5: mnożnik słońca (1 = wyłączony)

	// >>> FEEDBACK: pamięć strachu na odcinku <<<
	float fear_memory <- 0.0;
	// <<< FEEDBACK

    aspect default {
    	// >>> FEEDBACK: wizualizacja awersji — im więcej strachu, tym bardziej czerwony odcinek <<<
    	draw shape color: rgb(int(min(255.0, 40.0 + fear_memory * 30.0)), 0, 0) width: 2.0;
    	// <<< FEEDBACK
	}
}

// Z5: lampa (punkt z pliku lamps_file)
species lamp {
	aspect default {
		draw circle(lamp_radius) color: rgb(255, 230, 120, 60) border: false;
	}
}

experiment Hall  type: gui {
	parameter "liczba phantomów" var: phantom_nb;
	parameter "liczba botów" var: bot_nb;
	parameter "distance intimate" var: intimate;
	parameter "distance personal" var: personal;
	parameter "distance social" var: social;
	parameter "distance public" var: public;
	parameter "Obstacle file" var: obstacle_file;
	parameter "Road file" var: roads_file;
	// >>> FEEDBACK: parametry awersji dostępne w GUI <<<
	parameter "Siła awersji (0 = baseline)" var: aversion_strength;
	parameter "Depozyt strachu" var: fear_deposit;
	parameter "Zanikanie strachu" var: fear_decay;
	parameter "Boty na grafie bez wag strachu" var: bots_plain_graph;
	parameter "Osobna pamięć strachu phantomów" var: individual_fear;
	parameter "Prędkość po długości (wagi tylko do trasy)" var: move_by_length;
	parameter "Reguły jak w Pythonie (false = dawny GAML)" var: port_rules;
	parameter "Tylko największa składowa sieci" var: largest_component;
	parameter "Próg adrenaliny" var: adrenaline_threshold;
	parameter "Gdzie odkładać strach" var: fear_target;
	parameter "Zasięg skrzyżowania dla depozytu (m)" var: fear_junction_m;
	parameter "Depozyt strachu: co cykl / raz na epizod" var: fear_deposit_mode;
	// <<< FEEDBACK
	// >>> PROFILE WIEKU <<<
	parameter "Prędkość phantoma (km/h)" var: phantom_speed_kmh category: "Populacja";
	parameter "Średnia prędkość botów (km/h)" var: bot_speed_kmh category: "Populacja";
	parameter "Odch. std. prędkości botów (m/s)" var: bot_speed_sd category: "Populacja";
	parameter "Koniec (cykl)" var: end_cycle category: "Przebieg";
	parameter "Udział starszych pieszych" var: bot_older_share category: "Typy botów";
	parameter "Mnożnik prędkości starszych" var: bot_older_speed_factor category: "Typy botów";
	parameter "Udział biegaczy" var: bot_run_share category: "Typy botów";
	parameter "Prędkość biegaczy (km/h)" var: bot_run_speed_kmh category: "Typy botów";
	parameter "Odch. std. biegaczy (m/s)" var: bot_run_speed_sd category: "Typy botów";
	parameter "Udział rowerzystów" var: bot_bike_share category: "Typy botów";
	parameter "Prędkość rowerzystów (km/h)" var: bot_bike_speed_kmh category: "Typy botów";
	parameter "Odch. std. rowerzystów (m/s)" var: bot_bike_speed_sd category: "Typy botów";
	parameter "Rowerzyści tylko na drogach rowerowych" var: bike_paths_only category: "Typy botów";
	parameter "Grupy botów i dzieci" var: bot_group_on category: "Grupy i dzieci";
	parameter "Udział jednostek 1–5 osób" var: bot_group_shares category: "Grupy i dzieci";
	parameter "Spadek prędkości na osobę w grupie" var: bot_group_speed_penalty category: "Grupy i dzieci";
	parameter "Udział grup z dzieckiem (wśród 2+)" var: bot_child_share category: "Grupy i dzieci";
	parameter "Mnożnik prędkości dziecka" var: bot_child_speed_factor category: "Grupy i dzieci";
	parameter "Strefy wobec dziecka × czynnik" var: child_zone_factor category: "Grupy i dzieci";
	parameter "Płeć botów i phantoma" var: sex_on category: "Płeć";
	parameter "Udział kobiet wśród botów" var: bot_female_share min: 0.0 max: 1.0 category: "Płeć";
	parameter "Strefy wobec mężczyzny × czynnik" var: male_zone_factor category: "Płeć";
	parameter "Płeć phantoma (F / M)" var: phantom_sex among: ["F", "M"] category: "Płeć";
	parameter "Phantom-kobieta: strefy × czynnik" var: phantom_female_zone_factor category: "Płeć";
	parameter "Phantom-kobieta: kortyzol × czynnik" var: phantom_female_cortisol_gain category: "Płeć";
	parameter "Phantom-kobieta: strefy w ciemności × czynnik" var: dark_female_factor category: "Płeć";
	parameter "Mnożnik prędkości – kobiety" var: speed_factor_female category: "Płeć";
	parameter "Mnożnik prędkości – starsze kobiety" var: speed_factor_female_older category: "Płeć";
	parameter "Kąt stożka widzenia (°)" var: fov_deg category: "Percepcja";
	parameter "Mnożnik stref za plecami" var: rear_factor category: "Percepcja";
	parameter "Strefy za plecami (od intymnej)" var: rear_zones category: "Percepcja";
	parameter "Za plecami maskowanie przeszkodami" var: rear_masked category: "Percepcja";
	parameter "Szybkość obrotu spojrzenia (°/s)" var: turn_rate_dps category: "Percepcja";
	parameter "Rozglądanie się: amplituda (°)" var: scan_amp_deg category: "Percepcja";
	parameter "Rozglądanie się: okres (s)" var: scan_period_s category: "Percepcja";
	parameter "Pamięć widzianych osób (s)" var: memory_s category: "Percepcja";
	parameter "Uspokajająca obecność innych" var: company_on category: "Obecność innych";
	parameter "Maks. zmniejszenie czujności" var: company_strength category: "Obecność innych";
	parameter "Liczba osób z ok. 2/3 efektu (U: z maksimum)" var: company_opt category: "Obecność innych";
	parameter "Kształt efektu obecności innych" var: company_shape among: ["saturation", "inverted_u"] category: "Obecność innych";
	parameter "Liczba botów: fixed / visit / population" var: bot_count_mode among: ["fixed", "visit", "population"] category: "Liczba botów (5c, W-k)";
	parameter "Mieszkańcy < 65 w 1200 m" var: visit_population category: "Liczba botów (5c, W-k)";
	parameter "Mieszkańcy 65+ w 900 m" var: visit_population_older category: "Liczba botów (5c, W-k)";
	parameter "Udział mieszkańców chodzących do tego parku (−1 = Huff wg parku)" var: visit_catchment_share category: "Liczba botów (5c, W-k)";
	parameter "Spacer na dzień – < 65" var: visit_rate_day_regular category: "Liczba botów (5c, W-k)";
	parameter "Spacer na dzień – 65+" var: visit_rate_day_older category: "Liczba botów (5c, W-k)";
	parameter "Średni pobyt w parku (min)" var: visit_stay_min category: "Liczba botów (5c, W-k)";
	parameter "Pula odwiedzających" var: visit_pool category: "Liczba botów (5c, W-k)";
	parameter "Udział puli w parku (mnożniki = 1)" var: visit_present_share category: "Liczba botów (5c, W-k)";
	parameter "Godzina scenariusza" var: visit_hour category: "Liczba botów (5c, W-k)";
	parameter "Miesiąc" var: visit_month category: "Liczba botów (5c, W-k)";
	parameter "Dzień tygodnia (0 = pon.)" var: visit_weekday category: "Liczba botów (5c, W-k)";
	parameter "Park (udział starszych)" var: visit_park category: "Liczba botów (5c, W-k)";
	parameter "Udział starszych w puli (bez parku)" var: visit_older_pool_share category: "Liczba botów (5c, W-k)";
	parameter "Ta scenariusza (°C, −999 = bez pogody)" var: visit_t_air category: "Liczba botów (5c, W-k)";
	parameter "Ta dnia typowego (°C)" var: visit_t_typ category: "Liczba botów (5c, W-k)";
	parameter "Dostępność w dni robocze" var: visit_avail_on category: "Liczba botów (5c, W-k)";
	parameter "Upał skraca pobyt" var: visit_stay_heat_on category: "Liczba botów (5c, W-k)";
	parameter "Ciemność" var: visit_dark_on category: "Liczba botów (5c, W-k)";
	parameter "R5: tolerancja składu odwiedzających" var: visit_social_on category: "Liczba botów (5c, W-k)";
	parameter "R5: średnia tolerancja t" var: visit_social_tol_mu category: "Liczba botów (5c, W-k)";
	parameter "Powietrze (wrażliwość)" var: visit_air_on category: "Liczba botów (5c, W-k)";
	parameter "Plik powietrza (air_hourly.csv)" var: visit_air_file category: "Liczba botów (5c, W-k)";
	parameter "Powietrze: table / class" var: visit_air_mode among: ["table", "class"] category: "Liczba botów (5c, W-k)";
	parameter "Klasa PIJP dnia (class)" var: visit_air_class category: "Liczba botów (5c, W-k)";
	parameter "Hałas (mapa akustyczna 2022)" var: noise_on category: "Hałas i atraktory (Moduł 9)";
	parameter "Próg hałasu L0 (dB)" var: noise_l0 category: "Hałas i atraktory (Moduł 9)";
	parameter "β hałasu – trasa" var: noise_beta_path category: "Hałas i atraktory (Moduł 9)";
	parameter "Boty też omijają hałas" var: noise_bots_avoid category: "Hałas i atraktory (Moduł 9)";
	parameter "Hałas spowalnia zanik stresu r(L)" var: noise_recovery_on category: "Hałas i atraktory (Moduł 9)";
	parameter "r przy 80 dB" var: noise_r_min category: "Hałas i atraktory (Moduł 9)";
	parameter "Krótki postój przy atraktorze" var: att_stop_on category: "Hałas i atraktory (Moduł 9)";
	parameter "p postoju na atraktor" var: att_stop_p category: "Hałas i atraktory (Moduł 9)";
	parameter "T5: koszt trasy w słońcu" var: route_sun_on category: "Hałas i atraktory (Moduł 9)";
	parameter "T5: β słońca" var: route_sun_beta category: "Hałas i atraktory (Moduł 9)";
	parameter "T5: ρ cienia drzewa" var: route_sun_tree_rho category: "Hałas i atraktory (Moduł 9)";
	parameter "T5: boty też omijają słońce" var: route_sun_bots category: "Hałas i atraktory (Moduł 9)";
	parameter "T5: cień odcinka bez danych" var: path_shade_default category: "Hałas i atraktory (Moduł 9)";
	parameter "Ciemność (widać tylko w kręgu lamp)" var: dark_on category: "Ciemność i sezon";
	parameter "Plik lamp (SHP, punkty)" var: lamps_file category: "Ciemność i sezon";
	parameter "Promień kręgu lampy (m)" var: lamp_radius category: "Ciemność i sezon";
	parameter "Wykrycie w ciemności (m)" var: dark_detect_m category: "Ciemność i sezon";
	parameter "T-g: cel ważony długością odcinka" var: target_by_length category: "Ciemność i sezon";
	parameter "Sezon" var: season among: ["summer", "winter"] category: "Ciemność i sezon";
	parameter "Zimą udział zasłaniających (bez leaf_cycle)" var: bush_evergreen_share category: "Ciemność i sezon";
	parameter "Przestrzeń ścieżki (siła społeczna 2D)" var: path_space category: "Przestrzeń ścieżki";
	parameter "Szerokość ścieżki bez atrybutu width (m)" var: path_width_m category: "Przestrzeń ścieżki";
	parameter "Średnica ciała (m)" var: sfm_shoulder_length category: "Przestrzeń ścieżki";
	parameter "Minimalny odstęp (m)" var: sfm_minimal_distance category: "Przestrzeń ścieżki";
	parameter "SFM: A pieszych" var: sfm_A_ped category: "Przestrzeń ścieżki";
	parameter "SFM: B pieszych" var: sfm_B_ped category: "Przestrzeń ścieżki";
	parameter "SFM: czas relaksacji (s)" var: sfm_relax category: "Przestrzeń ścieżki";
	parameter "SFM: gamma" var: sfm_gamma category: "Przestrzeń ścieżki";
	parameter "SFM: lambda (anizotropia)" var: sfm_lambda category: "Przestrzeń ścieżki";
	parameter "SFM: k (sprężystość ciała)" var: sfm_k category: "Przestrzeń ścieżki";
	parameter "SFM: kappa (tarcie)" var: sfm_kappa category: "Przestrzeń ścieżki";
	parameter "Zasięg uwzględniania pieszych (m)" var: ped_consideration_m category: "Przestrzeń ścieżki";
	parameter "Prawdopodobieństwo objazdu" var: sfm_proba_detour category: "Przestrzeń ścieżki";
	parameter "Tolerancja punktu trasy (m)" var: waypoint_tolerance category: "Przestrzeń ścieżki";
	parameter "Twardy rdzeń (bez przenikania)" var: hard_core category: "Przestrzeń ścieżki";
	// <<< PROFILE WIEKU
	parameter "Ruch osób z pliku (np. z SIPD)" var: track_on category: "Ruch z pliku";
	parameter "Zapis ruchu (web/tracks_from_sipd.py)" var: track_file category: "Ruch z pliku";
	parameter "Phantomy: file = osoby z zapisu, model = reguły PSM" var: track_observers among: ["file", "model"] category: "Ruch z pliku";
	parameter "Zapis phantomów cykl po cyklu (puste = bez)" var: track_log category: "Ruch z pliku";

    output {
        display city_display autosave: cycle=end_cycle type:opengl {
   	        species road  refresh: true;   // >>> FEEDBACK: było false; true, by widzieć narastającą awersję
   	        species obstacle refresh: false;
   	        species phantom aspect: hall;
   	        species phantom aspect: hall2;
   	        species phantom aspect: default;
   	        species lamp;
   	        species bot;
   	        species fear;
   	    }
   	    display chart type:2d refresh:every(1#cycle) {
			chart "Data" memorize: false y_range:{-0.1,55} type: series {
				data "adrenaline" value: phantom[0].adrenaline color:#blue;
				data "kortyzol" value: phantom[0].cortisol color: #purple;
				data "vigilance" value: phantom[0].vigilance color: rgb(0,0,0);
				}
			}
    }
}
