# Sushi Planner — zasady pracy nad kodem

Aplikacja do liczenia food costu i planowania produkcji dla Noto Sushi.
Działa w trzech trybach: lokalnym (plik z dysku), serwerowym (Mikrus) i chmurowym (Supabase).

## Architektura — przeczytaj, zanim cokolwiek zmienisz

`sushi-planner.html` to **plik generowany**. Nigdy go nie edytuj ręcznie.

```
template.html  (CSS + silnik)
part2.js       (widoki)          →  assemble.py  →  sushi-planner.html
seed.json      (dane startowe)
```

Zmieniasz `template.html`, `part2.js` albo `seed.json`, potem uruchamiasz `assemble.py`.

**Wszystkie trzy źródła leżą w tym repozytorium** — razem z `assemble.py`. Do 09.2026 tak nie
było: istniały wyłącznie w piaskownicy, a repozytorium miało sam wynik składania. Piaskownica
została wyczyszczona i źródła trzeba było odzyskiwać z `sushi-planner.html`. Odzyskanie wyszło
co do bajtu, ale **plik generowany nie jest kopią zapasową źródeł** i nie wolno go za taką
uważać.

Znaczniki, w które `assemble.py` wstawia treść, to `/*SEED*/` i `/*PART2*/` w `template.html`
— każdy dokładnie raz. Wstawka idzie jako tekst, bez ponownej serializacji JSON-a: inaczej
każde złożenie dawałoby inny plik przy identycznych danych.

`server.py` to osobny byt — serwer HTTP na **samej bibliotece standardowej Pythona 3.8+**.
Żadnych zależności zewnętrznych, ma się mieścić w ~25 MB RAM.

## Dyscyplina zmian

**Każda zmiana w wygenerowanych źródłach to skrypt Pythona**, który najpierw weryfikuje
wszystkie wzorce, a dopiero potem zapisuje:

```python
if src.count(old) != 1:
    sys.exit(f"wzorzec nie jest unikalny: {src.count(old)} trafień")
src = src.replace(old, new)
```

Nigdy nie zapisuj pliku „w ciemno". Jeśli wzorzec nie pasuje dokładnie raz — przerwij i zgłoś.

## Testy — obowiązkowe przed każdym wydaniem

| Skrypt | Co sprawdza | Czas |
|---|---|---|
| `test-offline.py` | 1755 asercji, Playwright, tryb offline | ~85 s |
| `test-serwer.py` | 578–579 asercji, end-to-end trybu serwerowego, wszystkie trasy API | ~70 s |
| `test-aktualizacji.sh` | pełny cykl samoaktualizacji na prawdziwym repo git | dłużej |

Do iterowania nad jedną rzeczą: `test-offline.py --do NAZWA_SEKCJI` (≈6 s).

**Nie zgłaszaj zadania jako zrobionego, jeśli testy nie przechodzą.**

## Czego pilnować szczególnie

- **Klucz do CU 2.0 leży na SERWERZE, nigdy w przeglądarce.** Ustawienia aplikacji
  jadą przez `/api/data` na każde zalogowane urządzenie — klucz do finansów firmy
  trafiłby tą drogą na telefon kucharza. Pole w Ustawieniach jest tylko do ZAPISU:
  serwer nie oddaje klucza ani w kawałku, więc puste pole znaczy „nie zmieniam",
  a nie „kasuję" (inaczej każda poprawka id firmy wyrzucałaby klucz). Plik `cu20.json`
  dostaje prawa 600 PRZED podmianą nazwy, nie po niej.
- **`DB.zakupy.dostawcy` NIE jest rejestrem dostawców.** To podręczna mapa nazw,
  zapisywana wyłącznie w oknie „Pomijaj", żeby pominięty dostawca miał czytelną
  nazwę w tabeli, gdy jego faktury przestają wchodzić do bazy. Lista dostawców
  powstaje z FAKTUR — `zakDostawcy()`. Wybór zbudowany z tamtej mapy zawierał
  dokładnie tych, u których nic się nie kupuje: bez MAKRO i bez Kuchni Świata.
  Zanim weźmiesz strukturę za rejestr, sprawdź, kto do niej PISZE.
- **Nazwę z cudzej kolekcji zapisuj przy wyborze, nie dochodź jej przy rysowaniu.**
  Pozycje faktur dociąga tylko zarząd, więc nazwa dostawcy dochodzona z `ZAK`
  pokazywała kucharzowi goły NIP. Lista niesie dziś własne pole `dostawca`.
- **Aplikacja dociąga bazę `setInterval`-em co minutę przy włączonym `SRV.on`.**
  Sekcja testu offline, która trzyma tryb serwerowy dłużej niż chwilę, prędzej
  czy później trafia w to okno i sypie błędem przez `file://` — raz na kilka
  przebiegów, w miejscu niezwiązanym z przyczyną. Podstawiaj `SRV.pull` razem
  z `SRV.pushNow`.
- **Kafelek bez sufitu rozpycha cały rząd siatki, a sufitu nie da się wziąć
  z wysokości sąsiada.** Komórki siatki rozciągają się do najwyższej w rzędzie, więc
  karta obok ma zawsze dokładnie tyle, co my — rachunek wychodzi kołowy i przycina
  do zera. Mierz TREŚĆ sąsiada (tu: miniaturę kalendarza), nie jego kartę. I pamiętaj,
  że „obie karty są równej wysokości" nie dowodzi niczego: rosną zgodnie.
- **`setTimeout(()=>this.pushNow(), 600)` rozwiązuje `pushNow` dopiero przy odpaleniu.**
  Sekcja testu, która podstawia `SRV.pushNow` i przywraca go na końcu, zostawia zaległy
  licznik wołający JUŻ PRZYWRÓCONY, prawdziwy zapis — przez `file://`. Raz na kilka
  przebiegów sypie to błędem w konsoli, w miejscu niezwiązanym z przyczyną. Przed
  przywróceniem: `clearTimeout(SRV.timer)`.
- **Bezpośredni `PUT /api/data` w teście podbija `rev` za plecami strony.** Następna
  sekcja zapisuje ze starym numerem, dostaje 409 i po cichu nie zakłada swoich danych —
  a wywraca się dopiero ona, dziesięć asercji dalej. Po takim zapisie: `await SRV.pull()`.
- **Cudza paleta jest gwarantowana na CUDZYCH tłach.** Barwy statusów z CU 2.0 trzymają
  4,5:1 u nich; na naszym tle ciemnym `#006300` spada do 2,3:1. Biorąc kolor z innego
  systemu, przelicz kontrast względem SWOICH teł — `czytelnyKolor()` podnosi jasność
  bez ruszania odcienia i liczy obie wersje naraz, bo motywu, którego nie widać,
  nie da się odczytać z `getComputedStyle`.
- **Cudzy CHECK w bazie to nie nasza asercja.** `color` ma w CU 2.0 wymuszony format
  `#RRGGBB`, a mimo to sprawdzamy go u siebie: wartość jedzie prosto do atrybutu `style`.
  Wszystko, co przychodzi z cudzego systemu do DOM-u, przechodzi przez sito formatu.
- **Kod 200 z CU 2.0 nie dowodzi, że cokolwiek się stało.** Kanałem klucza API nieznany
  status wraca jako 200 z dokumentem BEZ ZMIAN i uwagą w `review.issues`. Sukces czyta
  się ze statusu dokumentu w odpowiedzi, nie z kodu HTTP. Przy każdej nowej trasie
  do CU 2.0 sprawdź w `docs/09-api-dla-n8n.md`, czy nie zachowuje się tak samo.
- **Dokumentacja API CU 2.0 jest w prywatnym repozytorium `MarcinProchaska/cu20`**,
  plik `docs/09-api-dla-n8n.md` (czyta się go konektorem GitHuba; ma ~185 tys. znaków,
  więc wyciągaj sekcje, nie całość). Umowy z cudzym API bierz stamtąd, nie z pamięci.
- **`server.py` nigdy nie może się skurczyć.** Raz opublikowanie starszej wersji skasowało
  `/api/update/*`, `/api/users/*` i poprawkę keep-alive. Przed zmianą porównaj listę tras
  z tą w `test-serwer.py`.
- **Migracje danych dopisuj do `migrateAll()`**, nie do pojedynczej ścieżki wczytywania.
  Ten sam błąd (migracja w `load()`, ale nie w `load2()`) zdarzył się dwa razy.
- **Na Pulpicie nie ma pieniędzy.** Żaden ekran dnia nie pokazuje cen, kosztów ani food costu.
  Test szuka wzorca „liczba + zł" na każdym ekranie Pulpitu i musi nie znaleźć nic.
- **Marginesy wydruku ustawia wyłącznie Gotenberg.** W CSS tylko `@page{size:A4}` —
  własne `margin` liczyło się dwa razy i wydruk lądował na drugiej stronie. Wyjątek:
  wydruk z przeglądarki (tryb bez serwera), gdzie nie ma komu ich podać — wtedy i tylko
  wtedy dokument dostaje `margin` w `@page`. Format strony klient wybiera NAZWĄ układu
  (`strona:'etykieta'`), nigdy liczbami: wymiary siedzą w `UKLADY_STRON` w `server.py`.
- **Etykieta na opakowanie to jedyne miejsce bez Montserrata.** Naklejki składane dotąd
  w Wordzie są w Aptosie, a Montserrat jest od niego o 17% szerszy — akapit o alergenach
  łamał się na cztery linijki zamiast trzech. Aptosa (Microsoft) nie wolno wysłać na serwer,
  więc stack to `Aptos,Lato,…`: na maszynie z Office'em przeglądarka znajdzie oryginał,
  na serwerze rysuje Lato, dobrane pomiarem czterech zdań o znanej szerokości z gotowych
  etykiet (odchyłka 1,8%; Inter 11%, Montserrat 17%).
- **Etykieta ma dwa bloki i każdy odpowiada na inne pytanie.** Pierwszy — co jest
  w pudełku: ilość krążków i nazwa rolki, ciągiem, po kropce. Drugi — z czego to jest:
  składniki CAŁEGO zestawu, każdy raz, malejąco według masy, półprodukty rozłożone.
  Rozbicie składu na rolki stawiało tę samą sałatę na liście pięć razy i nikt nie
  doczytywał jej do końca. Kolejność po masie to nie ozdoba — tak wygląda wykaz
  składników na każdym opakowaniu w sklepie. Dodatki (kategoria z ustawień) idą
  na KONIEC pierwszego bloku, nie do składu: leżą obok sushi, a nie w nim, i przy
  sortowaniu masą lądowały wśród ilości śladowych. Liczy się to tylko dla dodatków
  samego zestawu — ten sam sezam użyty w środku rolki zostaje w składzie, bo zjada
  się go razem z sushi. Decyduje PIERWSZE wejście, a rolki liczymy przed dodatkami.
- **Masy liczą się przez mnożnik, nie przez sumowanie porcji.** Pozycja rolki wchodzi
  jako `kawałki/kawałki w rolce`, wejście w półprodukt dzieli przez jego wydajność.
  Składnik bez przelicznika na gramy (`unitGrams` = null) ZOSTAJE na liście, ale na
  końcu — i panel mówi o tym wprost, bo inaczej jego miejsce kłamałoby.
- **Ceny Too Good To Go stoją OBOK rachunku, nie w nim.** `tggCena` i `tggOpak` przy
  zestawie nie wchodzą do `setCalc` — food cost, marża i rabat liczą się wyłącznie
  z kanałów Vending i Dostawa i mają się nie zmienić ani o grosz przez to, że zestaw
  dostał drugą cenę na inny serwis. Trzy asercje pilnują tego wprost (koszt, food cost,
  marża przed zmianą i po). Gdyby kiedyś miało być inaczej, to decyzja właściciela.
- **`<datalist>` to nie jest lista rozwijana.** Wygląda jak zwykłe pole tekstowe, podpowiada
  dopiero w trakcie pisania i nie daje się rozwinąć klikiem — a kategoria wpisywana z palca
  kończy się „Bazowe" obok „bazowe". Wszędzie, gdzie człowiek ma COŚ WYBRAĆ, idzie
  `combo()` + `fillCombo()`. Gdy wartość musi dać się także utworzyć (kategorie, jednostki
  — lista powstaje z tego, co już wpisano), dochodzi `{wolny:true}`: tekst spoza listy jest
  wtedy prawidłową wartością. Bez tej flagi lista zostaje ZAMKNIĘTA i wpis spoza niej jest
  po cichu cofany — tak ma być przy wyborze rolki czy składnika.
- **Wpis własny trafia do ukrytego pola dopiero przy zamknięciu listy.** Cokolwiek ma
  nadążać za pisaniem (podgląd ceny, przelicznik), czyta `#id_q`, a nie `#id`, i słucha
  `input` na `#id_q`.
- **Przekierowanie `>` pisze przez dowiązanie symboliczne** — zawsze `rm -f` przed zapisem.
- **Pliki wgrane przez stronę GitHuba tracą bit wykonywalności** (`install.sh`, `*.sh`).
- **Skrypty publikujące nie pomijają NICZEGO, w tym siebie.** Każdy miał na liście wyjątków
  własną nazwę — i `publikuj.ps1` nie było ani w repozytorium, ani w historii gita, bo żaden
  skrypt nigdy go nie wysłał; trzeba je było napisać od nowa, kiedy zniknął dysk, na którym
  leżało. Lista wyjątków to dziś tylko `.*`, `Icon*`, `desktop.ini`, `*.download`, `~$*`.
- **Ścieżki w testach liczą się od położenia pliku testu** (`KAT`), nigdy wpisane na sztywno.
  Wpisany katalog piaskownicy zniknął razem z nią i żaden test nie ruszył.
  Przy okazji sprawdź nazwę pliku, a nie tylko katalog: `KAT + '/fixture.png'` wskazywało
  obok `test-fixture.png` i Playwright czekał 30 s, zanim padł.
- **Zmiana mechanizmu wyróżnienia wymaga przeszukania WSZYSTKICH asercji.** Gdy `--ramka-wybor`
  przeszło z `box-shadow: inset` na `outline`, trzy stare asercje (`.nav.on` w dwóch miejscach,
  `.kal td.zaz`) dalej pytały o `boxShadow` i zgłosiły awarię czegoś, co działało.
  `grep -n boxShadow test-offline.py` przed zmianą, nie po niej. Uwaga: `inset` w kodzie
  granicy miesiąca i pustego miejsca w grafiku to co innego — tam zostaje.
- **Dwa `pg.on('dialog', …)` naraz to wyjątek przy PIERWSZYM okienku po rejestracji.**
  Drugi nasłuch dostaje okienko już obsłużone i wywala „Cannot accept dialog which is
  already handled" — w miejscu, które z przyczyną nie ma nic wspólnego. Rejestrując
  kolejny, zdejmij poprzedni (`pg.remove_listener`), więc trzymaj go pod nazwą.
- **Funkcja `async`, na którą nikt nie czeka, kończy się przed czasem.** `pdfEtykiety`
  wołało `zrobPdf` bez `await`; test zdążył przywrócić prawdziwy `confirm`, zanim doszła
  odpowiedź serwera, i okienko wyskoczyło naprawdę. Jeśli funkcja jest `async`, to
  wszystko, co w niej czeka na sieć, ma być `await`-owane — nawet gdy wołający wyniku
  nie używa.
- **Zanim wstawisz pole wyboru w ciasne miejsce, policz, co ma w nim się zmieścić.**
  Lista w wolnym miejscu grafiku dostała pole szerokie na 54 px, a miała pokazywać
  „Bartłomiej Przybylski · 118 h" — czyli godziny, jedyny powód, dla którego ta lista
  podaje cokolwiek poza nazwiskiem, były ucięte. Rozwiązanie: element w komórce tylko
  OTWIERA okienko, a okienko ma własną szerokość i nie musi się w nim mieścić.
- **`font: inherit` na przycisku zabiera też rozmiar pisma.** Pastylka jako `<button>`
  brała 11 px z rodzica zamiast 10 px z `.kod` i była o dwa piksele wyższa od zwykłej —
  rząd w komórce dnia falował. Resetując chrom przycisku: `font-family`, nie `font`.
- **Pole formularza w klikalnym kontenerze musi zatrzymać kliknięcie.** Komórka dnia
  w grafiku ma nasłuch, który zaznacza dzień i woła `render()`. Lista wolnego miejsca
  siedzi w tej komórce, więc klik w nią przerysowywał grafik i wymieniał pole pod palcem:
  lista otwierała się na `mousedown` (przez `focus`) i znikała na `mouseup`. Wygląda to
  jak „lista nie działa", a jest to konflikt dwóch nasłuchów. Wstawiając interaktywny
  element w coś, co już reaguje na klik: `stopPropagation` na `mousedown` i `click`.
  Skutek uboczny do sprawdzenia w testach: asercje klikające `[data-graf-dzien]` trafiały
  w środek komórki, czyli teraz w listę — celują w `.dn`.
- **Ta sama osoba wpisana dwa razy zajmuje JEDNO miejsce.** Fikstrura „obsadź zmianę
  do kompletu" pętlą po `slots` z jednym `os-a` daje jedno zajęte miejsce, nie komplet —
  aplikacja słusznie nie dubluje. Do kompletu potrzeba tylu różnych osób, ile miejsc.
- **Powtórzony znak w menu musi znaczyć powtórzoną rzecz.** Nowa zakładka „Faktury"
  dostała `faktura`, którego używają już „Zakupy" — asercja złapała to od razu.
  Nowa zakładka = nowy znak w `IKONY`, chyba że naprawdę prowadzi tam, gdzie istniejąca.
- **Nierozrywalne słowo wyznacza minimalną szerokość kolumny — i tylko `anywhere`
  to zmienia.** Numer faktury `E/TM/BC051016/0010/26` i „ODPOWIEDZIALNOŚCIĄ" w nazwie
  spółki nie mają gdzie się złamać, więc kolumna dostawcy nie schodziła poniżej ich
  długości i wypychała kwotę poza kartę. `overflow-wrap:break-word` tu NIE pomaga:
  nie rusza min-content, czyli nie pozwala kolumnie się zwęzić — potrzebne jest
  `overflow-wrap:anywhere`. Zanim zaczniesz chować kolumny, sprawdź, czy winne nie
  jest jedno słowo bez spacji.
- **Zamiana znacznika na klasę zostawia osierocone selektory, które nic nie mówią.**
  `<b>` na kafelku zobowiązań ustąpiło `<span class="kw">`, a reguła
  `#pulPlatnosci .okna .alarm b{color:…}` przestała cokolwiek łapać: etykieta „PO TERM."
  była czerwona, a kwota obok niej czarna. Nic się nie zepsuło głośno — po prostu połowa
  sygnału zniknęła. Zmieniając znacznik: `grep` po nim w CAŁYM CSS, nie tylko w regułach,
  które właśnie edytujesz.
- **Dwa kafelki o tym samym układzie porównuj ze sobą, nie z wpisaną wartością.** Asercja
  „etykieta ma 11 px" przechodzi w obu kafelkach i nie zauważy, że jeden ma `font-weight:600`
  więcej. Asercja „kafelek faktur ma ten sam krój co kafelek sprzedaży" złapie każdą
  rozbieżność i nie trzeba jej poprawiać przy zmianie kroju.
- **`position:sticky` w przewijanej tabeli odkleja `position:fixed` na iPhonie.**
  Przyklejona pierwsza kolumna (`.tw.przyklej`) na ekranie faktur odsuwała dolny pasek
  nawigacji od krawędzi ekranu — objaw w zupełnie innym miejscu niż przyczyna.
  `przyklej` zakładaj tylko tabelom, które naprawdę się nie mieszczą; jeśli dałoby się
  je zmieścić pismem i łamaniem, zmieść je.
- **Fikstrura z krótkimi nazwami nie sprawdza układu.** Asercje o mieszczeniu się tabeli
  faktur przechodziły na „MAKRO Cash and Carry" i `FV/2026/10/4412`, a na produkcji
  kwota uciekała poza kartę. W testach układu używaj najdłuższych PRAWDZIWYCH danych,
  jakie system widuje.
- **Do ekranu prowadzą TRZY drogi: kafelek, pozycja w menu i adres.** Granica uprawnień
  musi stać we wszystkich trzech — sam ukryty kafelek nie chroni niczego, bo `go()`
  wywołane z adresu albo z historii omija go bokiem.
- **`1fr` w siatce to `minmax(auto, 1fr)`, więc kolumna rozpycha się pod treść.**
  Kafelek z najdłuższą kwotą był na telefonie szerszy od sąsiada, choć siatka miała
  „dwie równe kolumny". `minmax(0, 1fr)` odbiera kolumnie prawo do rośnięcia. Ta sama
  pułapka co `min-width:auto` we flexie.
- **Reguła dla telefonu pisana na `a.card` omija kafelki, które nie są odnośnikami.**
  Kafelek faktur donikąd nie prowadzi, więc jest `div`-em — i jako jedyny zostawał
  z większym luzem i widocznym podtytułem. Selektor pisz na `.card`, chyba że chodzi
  właśnie o klikalność.
- **Reguła biznesowa poza repozytorium i tak musi mieć test.** Trzy liczby na kafelku
  zobowiązań liczy węzeł Code w `n8n-platnosci-cu20.json`, czyli JavaScript, którego
  nie wykonuje ani aplikacja, ani serwer. Sekcja testów wyciąga `jsCode` z pliku workflow
  i puszcza go na fikstrurach w stronie Playwrighta — to ten sam silnik. Inaczej pierwszym
  sprawdzeniem byłby przebieg na produkcji, a pomyłka w statusach wychodzi dopiero wtedy,
  gdy ktoś porówna kafelek z CU 2.0.
- **Piąty raz test zależny od kalendarza — tym razem nie od daty, tylko od DNIA TYGODNIA.**
  Sekcja grafiku ustawiała szablon na JUTRO, a potem brała `querySelector('.tyg
  [data-graf-wolne]')`, czyli PIERWSZĄ pastylkę w widoku tygodnia — a ta należy do
  poniedziałku. Zgadzało się to raz na siedem dni i przez cztery dni wyglądało jak
  zepsuty wybór z listy. Reguła rozszerza się: **asercja ma adresować to, co sama
  ustawiła** (tu: selektor z `data-graf-wolne^="<iso>|"`), a nie to, co akurat wyszło
  pierwsze. „Pierwszy na ekranie" jest bezpieczne tylko wtedy, gdy na ekranie jest jeden.
- **Włączenie `SRV.on` w teście offline budzi WSZYSTKIE kafelki serwerowe.** Nowa sekcja
  o zobowiązaniach podniosła tryb serwerowy i kafelek Sprzedaży obok sięgnął po dane
  przez `file://` — błąd konsoli wypadł dopiero w sekcji BŁĘDY KONSOLI na końcu suity,
  czyli jak najdalej od przyczyny. Podnosząc `SRV.on`, uciszaj sąsiadów (tu: podstawiony
  `SPRZ_PUL_KLUCZ`) i przywracaj stan na końcu sekcji.
- **PowerShell NIE rozróżnia wielkości liter w nazwach zmiennych, bash rozróżnia.**
  Przy przepisywaniu `publikuj.command` na `publikuj.ps1` `$ZDALNE` (tablica plików
  z GitHuba) i `$zdalne` (SHA jednego pliku) skleiły się w jedną zmienną: pierwszy plik
  jeszcze się porównał, drugi poszedł na PUT bez `sha` (HTTP 422), trzeci indeksował już
  `$null`. To samo siedziało w `$REPO` kontra `$repo`. Pilnuje tego teraz sekcja
  **SKRYPTY PUBLIKUJĄCE** w `test-offline.py` — czyta plik, nie uruchamia go, bo
  PowerShella w piaskownicy nie ma. Przepisując cokolwiek z basha na PowerShell:
  najpierw przejrzyj nazwy zmiennych, potem logikę.
- **Skryptów publikujących nie da się tu uruchomić — więc sprawdzaj je statycznie.**
  `publikuj.ps1` pojechał do Marcina nigdy nieodpalony i wywrócił się na drugim pliku.
  Co da się sprawdzić bez PowerShella: BOM, końce wierszy, kolizje nazw zmiennych,
  zawartość listy wyjątków, zgodność liczenia SHA blobu z `git hash-object`.
- **`outline-width` liczy się na 3 px, gdy ramki nie ma.** Wartość początkowa to `medium`,
  czyli 3 px — `outlineWidth === 0` nie znaczy „bez ramki" i nigdy nie będzie prawdą.
  O braku ramki mówi `outlineStyle === 'none'`. Asercja „dziś bez drugiej ramki" przechodziła
  tylko dlatego, że komórka zawsze miała klasę `.zaz`; wywróciła się, gdy raz jej nie miała.
- **Element przeniesiony do `body` wychodzi z `opacity` i z koloru rodzica — ale wpada pod
  `<dialog>`.** Okienko listy musi wyjść z komórki dnia, bo rodzic z `opacity` przygasza
  także `position:fixed`, a rodzic z własnym `color` przebarwia tekst. W oknie jest odwrotnie:
  `<dialog>` rysuje się w warstwie NAD stroną, więc okienko w `body` jest widoczne, ale
  żadne kliknięcie go nie dosięga („element is not visible / intercepts pointer events"
  w Playwrightcie). Stąd `if(!q.closest('dialog')) document.body.appendChild(pop)`.
- **Dodanie opakowania w środku komórki psuje wszystkie reguły pisane na dzieci.**
  `.zm` dostało wiersz `.gl`, a reguły telefonu celowały w `.kal .zm>span:first-child`
  i `.kal .zm .ludzie` jako dziecko `.zm` — po zmianie nic z nich nie działało i plakietki
  łamały pasek na dwie linie. Przy zmianie struktury: `grep -n '\.zm' template.html`.
- **Puste miejsce po klawiszu trzeba zarezerwować, inaczej rząd się rozjeżdża.**
  `.xbtn.puste` to span bez treści o wymiarach krzyżyka. Pamiętaj wtedy o asercjach
  liczących klawisze: `.xbtn` łapie i prawdziwe, i puste — w testach `:not(.puste)`.
- **Kartoteka osób jest WSPÓLNA dla całej suity offline.** Nowa sekcja podmieniła `DB.staff`
  na własne osoby i na koniec wyzerowała je „po sobie" — zabierając obsadę sekcji
  „GRAFIK: WSZYSCY ALBO TYLKO JA", która wywróciła się dwa tysiące wierszy dalej, na
  kliknięciu w przełącznik, czyli w miejscu bez związku z przyczyną. Sekcja ODKŁADA stan
  (`window.__zapas…`), nie zeruje go, i nie zakłada własnych identyfikatorów tam, gdzie
  wystarczy `active(DB.staff)[0]`.
- **Liczbę asercji bierz z przebiegu, który WIDZIAŁEŚ do końca.** `test-offline.py | grep -c`
  na przebiegu przerwanym wyjątkiem podał 1205 zamiast 1596 i prawie wylądowało to
  w README jako „spadek pokrycia". Najpierw `tail` i „WSZYSTKO PRZESZŁO", potem liczenie.
- **Okno kończące się na dniu niepełnym znaczy co innego o ósmej rano niż o dwudziestej.**
  Suma „ostatnie 7 dni" z dniem bieżącym w środku rosła w ciągu dnia pod niezmienioną nazwą,
  a automaty sprzedają do wieczora. Okna porównawcze (7 i 30 dni) kończą się dziś na dniu
  POPRZEDNIM; sam dzień stoi osobno wielką liczbą i tam niepełny być może, bo niczego
  nie udaje. Nazwa okna („7 dni") tego nie mówi, więc daty jadą w `title`.
- **Tabela, która sumuje się w stopce obok kafelka o tej samej nazwie, musi liczyć TO SAMO
  okno.** Przesunięcie sumy „30 dni" o jeden dzień zostawiło pod nią raport dzienny liczący
  po staremu — dwie liczby pod tą samą nazwą, na jednym ekranie, różniące się o utarg dnia
  bieżącego i nie do rozstrzygnięcia, która kłamie. Zmieniając okno, `grep` po KAŻDYM miejscu,
  które to okno podsumowuje, nie tylko po funkcji, którą się właśnie edytuje.
- **Zrzut `full_page` KŁAMIE o pasku `position:fixed`.** Pasek maluje się na nim raz,
  w miejscu okna — czyli w środku wysokiego obrazka — i wygląda dokładnie jak usterka
  „pasek odkleił się od dołu ekranu", którą naprawialiśmy naprawdę. Kosztowało to
  fałszywy alarm właściciela. Zrzuty telefonu do oceny rób BEZ `full_page`, a dowodem,
  że pasek trzyma się krawędzi, niech będzie POMIAR (`innerHeight - rect.bottom === 0`)
  po przewinięciu na dół, nie obrazek.
- **Ekran podrzędny bez własnej zakładki gasi całe menu.** `.nav.on` dopasowuje się do
  `VIEW`, a ekranu jednej listy nie ma w menu — bez `navDla()` człowiek stoi na ekranie,
  na którym spędza najwięcej czasu, i nic mu nie mówi, gdzie jest. Ta sama funkcja musi
  pójść do `render()` ORAZ do `go()`: podświetlenie ustawiają oba.
- **Rozdzielenie jednego ekranu na dwa przesuwa granicę uprawnień.** Odhaczanie,
  poprawianie pozycji i ustawienia zjechały na ekran jednej listy, a asercje o tym,
  czego pracownik NIE może, dalej patrzyły na spis — i przechodziły, nie sprawdzając
  niczego, bo na spisie tych elementów nie ma u nikogo. Dzieląc ekran, przejdź asercje
  uprawnień jedna po drugiej i zapytaj, na którym ekranie stoi teraz badany element.
- **Jednostka na fakturze znaczy u różnych towarów co innego.** Raz jest nią opakowanie
  („2 × opak. po 118,40"), raz kilogram z dwukilowego pudełka („2 × kg po 59,20") — i z samych
  danych nie da się odróżnić jednego od drugiego, bo faktura nie ma pola „co to jest jedno
  opakowanie". Dlatego na listę zakupów wchodzi JEDNA jednostka z jej ceną, a ilość wpisuje
  człowiek; okno wyboru mówi tylko, co i za ile weszło ostatnio. Pierwsza wersja brała ilość
  z faktury i byłaby liczbą wziętą znikąd przy każdym towarze ważonym. **Zanim wyliczysz coś
  z cudzej jednostki, sprawdź, czy ta jednostka znaczy to samo w każdym wierszu.**
- **Brak pola to nie zero.** Faktury przyjęte przed 1.119 nie mają `ilosc`. Fragment „ostatnio
  N × jm" pojawia się tylko wtedy, gdy ilość naprawdę jest — wypisane „1 ×" na wszelki wypadek
  byłoby zmyśleniem, a nie wartością domyślną. Osobna asercja pilnuje, że przy takiej fakturze
  w oknie nie ma o ilości ani słowa.
- **Lokalna nazwa przykrywa globalny pomocnik i wywraca render w innym miejscu.**
  W `vSprzedaz` siedział lokalny `const grupuj = (klucz)=>{…}` — a `grupuj()` to globalny
  formater liczb. Dopisane w tej funkcji `grupuj(g.ile)` wołało tamtą strzałkę z liczbą
  w miejscu funkcji i cały ekran stawał na „klucz is not a function", pokazując w kółko
  „Wczytuję sprzedaż…". Objaw wyglądał na niedoczekanie na dane. Lokalna zmienna nigdy
  nie może nazywać się jak globalny pomocnik (`grupuj`, `zl`, `esc`, `num`); tamta
  nazywa się dziś `wgKlucza`.
- **Sprzedaż bez kwoty to sprzedaż z aplikacji, nie darmowa.** Automat raportuje wtedy
  zero (i `Payment: null`), bo zapłata poszła inną drogą. Kwotę bierzemy z cennika kanału
  Vending i **znaczymy ją** `zCennika`: liczba, której nie podał automat, nie może udawać
  jego odczytu. Kolumna „Różnica" dla takiej pozycji z definicji wyjdzie zero, więc kafelek
  „Wg automatów" mówi, ilu pozycji to dotyczy — inaczej zgodność utargu z cennikiem
  wyglądałaby na dowód, że wszystko się zgadza.
- **Raz zapisana kwota z automatu jest ODCZYTEM i cennik jej nie nadpisuje.** Uzupełniamy
  tylko pustą — tak samo jak zestaw, który uzupełnia się tylko wtedy, gdy wpisu nie ma.
- **Mapa nazw z automatu mieszka w BAZIE (`DB.vending.aliasy`), nie w n8n.** Automaty
  przeszły przez dwie epoki nazw zestawów; dopasowanie po przedrostku radzi sobie
  z pisownią, ale nie z przemianowaniem karty. Ta sama reguła w dwóch miejscach rozjedzie
  się przy pierwszej zmianie — a w n8n nie ma testów. Wskazanie robi człowiek w karcie
  „Nierozpoznane", po czym okno samo puszcza `/api/sprzedaz/dopasuj`: sam alias nie zmienia
  niczego, co widać, więc wyglądałby na nieskuteczny.
- **Workflow z regułą biznesową leży TAKŻE w repozytorium.** Obok
  `n8n-platnosci-cu20.json` są dziś `n8n-sprzedaz-arkusz.json` (rozczytanie pola `summary`
  z logów automatów) i `n8n-tgg-arkusz.json` (paczki z Too Good To Go) — reguły, od których
  zależy każda złotówka utargu, a n8n nie ma testów. Plik jest przy okazji kopią zapasową
  — 2.09.2026 workflow w n8n znalazł się PUSTY i trzeba było odtwarzać go z historii.
  **Po każdej zmianie w n8n wyeksportuj plik na nowo**, inaczej test pilnuje wczorajszej
  reguły. Sekcja testu wyciąga z pliku `jsCode` i puszcza go w przeglądarce Playwrighta
  — ten sam silnik, co w n8n.
- **Prowizja TGTG liczy się od CENY ZESTAWU, nie od kwoty zapłaconej przez klienta.**
  `max(minimum; procent × (kwota − opakowanie))`; opłata za opakowanie wpływa do nas
  w całości. Minimum (2,75 zł przy 27,5%) to reguła TGTG, nie zaokrąglenie — przy paczce
  za 8,72 zł procent dałby 2,12 zł. Reguła odczytana z dwóch faktur trafia w każdą pozycję
  co do grosza; stawki stoją przy ZESTAWIE, bo opakowanie różni się między nimi (1–4 zł).
  Brak stawki daje `null`, nie zero: zero znaczyłoby „TGTG nic nie pobrał".
- **Dziedziczenie alergenów przenosi tylko to, co ktoś zaznaczył.** „Olej Sezamowy" stał
  z pustą listą w półprodukcie „Łosoś Pieczony", więc żaden zestaw Yaki nie miał sezamu —
  a lista alergenów zestawu wyglądała normalnie, bo brakujący alergen nie zostawia dziury,
  tylko krótszą listę. Dlatego `ALERG_SLOWA` + `alergZNazwy()`: składnik, którego NAZWA
  mówi o alergenie spoza jego listy, dostaje znacznik na liście i ostrzeżenie w panelu.
  Wzorce muszą być WĄSKIE — ostrzeżenie mylące się co drugi raz przestaje być czytane
  (stąd brak „majonezu" i „wina", a „krewetka" wskazuje skorupiaki, nie ryby).
- **Półprodukt z jednym brakiem wypadał z wartości odżywczych w CAŁOŚCI.** `prepNutr`
  oddawał `ok:false`, a `nutrOf` brało wtedy `null` — zestawy Yaki traciły cały łosoś
  (509 kcal zamiast ~700) przy ostrzeżeniu mówiącym tylko „wartości są zaniżone". Dziś
  `prepNutr` oddaje też `any` (czy cokolwiek się policzyło), półprodukt wchodzi częściowo,
  a braki płyną w górę **pod nazwami składników**, bo to one wymagają uzupełnienia.
  Zero w miejscu znanej części jest gorsze niż liczba z przypisem.
- **`go('widok')` bez id ZERUJE wybór** (`SEL[klucz] = id || null`). Asercja ustawiała
  `SEL.ing` przed `go('ing')` i panel zostawał pusty — wyglądało to na brak ostrzeżenia
  w kodzie, a było błędem testu. Wybór podaje się przez `go('ing', id)`.
- **Asercja o wyglądzie mierzy też `:hover`.** Playwright zostawia kursor tam, gdzie
  ostatnio kliknął, a pastylka wolnego miejsca ma w `:hover` ciemniejszą ramkę — porównanie
  jej ze świeżo utworzonym elementem wywracało się TYLKO w pełnym przebiegu i wyglądało
  na regresję CSS. Przed pomiarem stylu: `pg.mouse.move(2, 2)` i **czekanie na koniec
  przejścia** (odczyt po 80 ms łapie kolor w połowie animacji).
- **Kafelek „Sprzedaż" na Pulpicie to SAM utarg automatów** (decyzja właściciela,
  12.2026) — `sumySprzedazyPulpit(true)`. Ekran dnia i Analizy liczą oba kanały. Kafelek
  był tak podpisany od zawsze, a od 1.125 liczył też paczki; rozjazd podpisu z liczbą
  trwał dwa wydania i nikt by go nie zauważył, bo obie liczby wyglądają poprawnie.
  Asercja serwerowa porównująca kafelek z rachunkiem musi wołać tę funkcję z tym samym
  argumentem, co kafelek — inaczej pilnuje czegoś innego, niż stoi na ekranie.
- **Korektę liczymy przy wyświetlaniu, a nie zapisujemy do pliku sprzedaży.** Surowa kwota
  z raportu jest świadkiem i zgadza się z rozliczeniem TGTG; nadpisana nie dałaby się już
  z niczym porównać, a poprawiona stawka nie przeliczyłaby historii. Ta sama zasada, co
  „raz zapisana kwota z automatu jest ODCZYTEM". Jedno miejsce pokazuje kwotę surową —
  karta „Prowizja Too Good To Go"; wszędzie indziej idzie `kwotaSprz()`.
- **Dokładając pole, w którym siedzą pieniądze, dopisz je do `POLA_CEN` w `server.py`.**
  Stawki TGG pojechałyby inaczej na telefon kucharza razem z całą bazą — tak samo jak
  kiedyś zrobiłyby to ceny zestawów. Asercja serwerowa szuka ich dziś w surowym JSON-ie.
- **`round()` na napisie wywraca przebieg.** Asercja o kwocie po prowizji brała
  `round(prow['kwMin'], 2)`, a na kodzie sprzed zmiany fikstura zwraca tam „brak funkcji" —
  `TypeError` ubił cały przebieg po czterech niepowodzeniach i wyglądało to na asercje,
  które „nie pilnują". Po zabezpieczeniu: 14 z 15. Trzeci raz ta sama rodzina błędów,
  więc reguła brzmi: **wszystko, co fikstura może zwrócić jako „nie ma tego", musi przejść
  przez porównanie odporne na typ**.
- **Wyjątek dopisany w jednym miejscu nie obowiązuje w drugim.** „Przy TGG nie szukamy
  automatu" weszło do `przyjmij_sprzedaz()`, ale nie do `dopasuj_sprzedaz()` — a tam warunek
  brzmiał `if not (maszyna and zid)`. Skutek wyszedł dopiero na produkcji: alias „Toka → Toku"
  zapisał się w bazie, „Dopasuj ponownie" odpowiedziało „przypisano 0" i **702 paczki zostały
  w „Nierozpoznanych", choć aplikacja wiedziała o nich wszystko**. Nic nie krzyknęło, bo
  „zostało" jest normalnym stanem tej trasy. Dopisując wyjątek dla nowego kanału albo źródła,
  `grep` po KAŻDYM miejscu, które pyta o automat, szafkę czy numer seryjny — nie tylko
  po tym, które właśnie piszesz.
- **Węzeł HTTP w n8n wykonuje się RAZ NA POZYCJĘ, choć `jsonBody` składa całą paczkę.**
  Wysyłka paczek TGG bez `executeOnce` posłała komplet pierwszym żądaniem (47 przyjętych),
  a potem 58 razy tę samą paczkę — każda odpowiedź `powtorzone: 47`. Klucz wszystko odbił,
  więc **nic się nie zepsuło i nic nie krzyknęło**; przy imporcie historycznym byłyby to
  dwa tysiące żądań po 500 pozycji. Wzorzec jest w workflow automatów od dawna, tylko nowy
  workflow go nie dostał. Asercja pilnuje go teraz w OBU plikach naraz. Ogólniej: **kopiując
  wzorzec, kopiuj też ustawienia węzła, nie same parametry** — ustawień nie widać w kodzie.
- **Klucz przeciw duplikatom składa się tylko wtedy, gdy nie ma gotowego.** Przy automatach
  składamy go z serialu, sekundy i szafki, bo nic innego nie ma; przy TGG arkusz podaje
  `TGTG-0016843-01`, unikalny co do wiersza na 1985 wierszach. Ten sam wzorzec co przy
  automatach (data + nazwa) skleiłby cztery identyczne paczki z jednej sekundy w jedną
  i trzy sprzedaże by przepadły. **Zanim ułożysz klucz, sprawdź, czy źródło już go nie ma.**
- **Reguła biznesowa zostaje po stronie, która ma testy.** Paczki za 0 zł pomija
  `server.py`, a nie węzeł w n8n, choć tam byłoby o jeden wiersz taniej. Reguła w dwóch
  miejscach rozjedzie się przy pierwszej zmianie, a połowa bez testów rozjedzie się po cichu.
- **`truncateData` w odczycie przebiegu n8n KŁAMIE o liczbie pozycji.** Ustawione na 3
  pokazało „3 sprzedaże z jednego automatu" tam, gdzie naprawdę było 81 z sześciu —
  i wyglądało to jak zepsuta pętla, więc zdążyłem zacząć ją przebudowywać. Liczby
  bierz z odczytu BEZ `truncateData` (duży wynik i tak ląduje w pliku, który czyta
  się `jq`), a `truncateData` zostaw do oglądania kształtu pojedynczej pozycji.
- **Karta otwarta przed publikacją chodzi na starym kodzie.** Okno Aktualizacji pyta serwera,
  więc pokaże nową wersję, choć plik aplikacji w tej karcie jest sprzed wydania. Objaw:
  funkcja „przestała działać", a w konsoli `typeof nowaFunkcja === 'undefined'`. Zanim
  zaczniesz szukać w kodzie — twarde przeładowanie (`Cmd+Shift+R`). Kosztowało to jedno
  śledztwo 05.09.2026.
- **Cennik zestawów jest WSPÓLNY dla całej suity offline — tak samo jak kartoteka osób.**
  Sekcja karty „Z załadunku zeszło" podstawiła dwóm zestawom ceny 100 i 50 zł, żeby rachunek
  dał się policzyć w pamięci, i nie odłożyła starych — wywróciła się sekcja o food coście
  dodatków tysiąc wierszy dalej, w miejscu bez związku z przyczyną. Lista rzeczy do odłożenia
  (`window.__zapas…`) obejmuje KAŻDE pole, które sekcja podmienia, nie tylko te oczywiste:
  `DB.loads`, `DB.week`, układ szafek i `prices` zestawów to też stan wspólny.
- **Asercja o formacie liczb pytana o `textContent` całej tabeli pyta też o nagłówki.**
  „W sztukach nie ma złotówek" wywaliło się na własnym nagłówku „Załadowano", a potem
  „każda kwota ma zł" — na tym samym. Format liczb sprawdza się na KOMÓRKACH kolumn
  liczbowych (`tBodies` + `tFoot`, bez `tHead`), bo w pierwszej kolumnie stoi nazwa,
  w której może być cokolwiek. Przy okazji: wiersz „nic nie zeszło" ma jedną komórkę
  na całą szerokość, więc `cells[3]` go nie dotyczy — odfiltruj po `cells.length`.
- **Asercja na żywym serwerze o oknie kończącym się wczoraj potrzebuje wpisu z przeszłości.**
  Wszystkie sprzedaże w suicie serwerowej mają `czas: teraz`, więc karta „Z załadunku zeszło"
  stała cała w kreskach i pięć asercji przechodziło, nie sprawdzając niczego. Zanim
  sprawdzisz okno porównawcze, wyślij wpis sprzed dwóch dni.

- **Kolejność zestawów jest JEDNA i pochodzi z edycji** (`DB.sets`, lista Zestawów,
  „⇅ Kolejność"). Każde zestawienie idzie przez `pozZestawu()` / `wgZestawow()` — osiem
  miejsc sortowało dotąd malejąco po wartości, każde po innej (sprzedaż, liczba szafek,
  food cost), więc ten sam zestaw stał w każdej tabeli gdzie indziej. Wyjątki są dwa
  i oba celowe: sortowanie klikiem w główkę tabeli oraz wykresy słupkowe food costu
  (Foodcost, Symulacja), które zostają rankingami — tak zdecydował właściciel.
  Dopisując zestawienie zestawów, nie pisz własnego `sort` — zawołaj `wgZestawow`.
- **Fikstura z remisami nie sprawdza kolejności.** Pierwsza wersja sekcji o kolejności
  dawała każdemu zestawowi jedną szafkę i sprzedaż tylko z wczoraj: przy remisach
  `Array.sort` jest stabilny, więc stare sortowanie zwracało dokładnie tę kolejność,
  co nowe, i CZTERY asercje z dziesięciu przechodziły także na kodzie sprzed zmiany.
  Reguła: **nową asercję puść na kodzie SPRZED zmiany** (`git checkout HEAD -- part2.js`,
  `assemble.py`, `--do SEKCJA`, potem z powrotem) i policz, ile się wywróciło. Asercja,
  która przechodzi przed poprawką i po niej, nie pilnuje niczego.
- **Odkładając stan sekcji, restauruj po IDENTYCZNOŚCI, nie po miejscu na liście.**
  Sekcja o kolejności odwraca `DB.sets`, więc zapisane „ceny trzech pierwszych zestawów"
  wróciły po indeksie do innych zestawów niż te, którym je zabrano — i wywróciła się
  sekcja o food coście dodatków. Zapas trzyma parę `{obiekt, wartość}`.
- **Liczba asercji serwerowych zależy od DNIA TYGODNIA.** Sekcja grafiku zapełnia zmianę
  pętlą `for i in range(sloty - 1)`, a zmiana weekendowa ma jedno miejsce zamiast dwóch —
  więc suita daje 542 w tygodniu i 541, gdy „jutro" wypada w sobotę. Spadek o jedną asercję
  nie jest regresją; zanim zaczniesz szukać zgubionego `check`, sprawdź pętle.
- **Asercja, która na starym kodzie sypie WYJĄTKIEM, nie jest asercją.** Nowe asercje
  o food coście brały `fc['a']['fc'] - oczekiwane`; na kodzie sprzed zmiany pole nie
  istniało, więc Python wywracał się na `None - float` i zabierał ze sobą cały przebieg
  razem z liczeniem asercji. Sprawdzenie „czy w ogóle jest liczba" robi się JAWNIE
  (`None not in (...)`), żeby brak pola był czytelnym NIEPOWODZENIEM, nie awarią.
- **„Food cost" na karcie „Z załadunku zeszło" to KWOTA kosztu ZAŁADUNKU** — decyzja
  właściciela, powtórzona dwa razy, bo dwa razy zrobiłem co innego. Nie jest to food cost
  sprzedanego towaru (pierwsza wersja, po kwotach z rabatami) ani procent (druga) — tylko
  złotówki: ile z postawionego towaru kosztował surowiec, netto. Kolumna stoi przy kwocie
  załadunku, nie reaguje na sprzedaż, a stopka jest zwykłą SUMĄ kolumny — to główna
  przewaga kwoty nad procentem i osobna asercja tego pilnuje.
  Nauka ogólniejsza: **„food cost" nie znaczy automatycznie „procent"**. Przy prośbie
  o liczbę w zestawieniu kwot domyślną jednostką są pieniądze — zanim wstawisz procent
  w rząd złotówek, zapytaj.
- **Dwie tabele czytane jedna pod drugą muszą mieć WSPÓLNĄ siatkę kolumn.** Karta
  „Z załadunku zeszło" ma tabelę zestawów i tabelę automatów; każda liczyła szerokość
  z własnej treści, a nazwy automatów są dłuższe, więc „Sprzedano" w jednej stało
  kilkadziesiąt pikseli obok „Sprzedano" w drugiej. Lekarstwo to `table-layout:fixed`
  plus ten sam `colgroup` w obu (ten sam wzorzec, co `.tabpoz` na Zakupach), a dowodem
  jest POMIAR osi nagłówków w teście, nie zrzut ekranu.
- **Nagłówek dłuższy od swojej kolumny nie ma jak się złamać.** „Załadowano" potrzebuje
  65 px przy 10 px pisma, a kolumna na telefonie ma około 53 px — jedno słowo wchodziło
  na sąsiedni nagłówek, bo `white-space:normal` nie łamie w środku wyrazu. Rozwiązanie:
  dwa warianty w znaczniku (`.pelna` i `.krotka`), a o tym, który jest widoczny, decyduje
  CSS. Tą samą drogą idzie „zł" przy kwotach (`.jm`): na telefonie powtórzone w każdej
  komórce zabierało tyle miejsca, że „Zeszło" i „Food cost" wypadały poza ekran.
- **Too Good To Go to TRZECI KANAŁ SPRZEDAŻY, w zestawieniach „siódmy sushimat"** —
  nie nowy produkt i nie trzeci cennik. We wpisie sprzedaży `kanal: 'tgg'`; brak pola
  znaczy „automat", więc historia sprzed 1.125 nie wymagała migracji. Trzy rzeczy, które
  łatwo zepsuć: (1) brak automatu przy paczce NIE jest usterką — serwer szuka automatu
  tylko wtedy, gdy kanał jest pusty, inaczej cały kanał wpadłby do „Nierozpoznanych";
  (2) paczka ZESZŁA z załadunku i liczy się w karcie „Z załadunku zeszło" do „Sprzedano";
  (3) w TGG NIE MA CENNIKA — ten sam zestaw idzie raz za 10 zł, raz za 30, więc kwota
  bierze się wyłącznie z arkusza, kolumna „Wg cennika" dla TGG milczy, a kafelki
  „Wg cennika" i „Różnica" liczą samą sprzedaż automatową.
- **Paczka TGG za 0 zł jest POMIJANA przy przyjęciu** (decyzja właściciela) — to nie jest
  ten sam przypadek, co „sprzedaż z aplikacji" w automacie, gdzie podstawiamy cenę
  z cennika: tam automat nie widział zapłaty, tutaj zero bywa prawdziwą ceną, a cennika
  i tak nie ma. Serwer liczy takie wiersze w `pominiete`, żeby było widać, ile ich było.
- **Nowa globalna zmienna wywraca CAŁĄ sekcję testu na starym kodzie, nie jedną asercję.**
  Fikstura sekcji o TGG odkładała `SPRZ_ZRODLO`, którego na kodzie sprzed zmiany nie ma —
  `ReferenceError` ubił przebieg, zanim padła choć jedna asercja, i wyglądało to na
  „zero niepowodzeń", czyli dokładnie odwrotnie niż było. Fikstura czyta nowe globalne
  przez `typeof x === 'undefined' ? … : x`, a odczyty z DOM-u zabezpiecza przed `-1`
  i `null`. Dopiero wtedy pomiar „ile pada na starym kodzie" cokolwiek znaczy (tu: 14 z 18).

## Logika obliczeń — nie zmieniaj bez wyraźnego polecenia

- cena jednostkowa składnika = cena opakowania ÷ ilość w opakowaniu
- koszt półproduktu = suma kosztów składników (ilość + odpad) ÷ wydajność
- **food cost % = koszt netto ÷ przychód netto**, przychód netto = cena brutto ÷ (1 + VAT)
- koszt zestawu = Σ (koszt kawałka × liczba kawałków) + dodatki
- sugerowana cena = koszt netto × (1 + VAT) ÷ docelowy food cost, zaokrąglona do końcówki ,90
- średnia food costu jest **ważona**: sumuj koszty i przychody, dziel dopiero na końcu;
  pozycje bez cen składników wypadają ze średniej i są liczone osobno jako pominięte

Ceny zakupu zawsze **netto**, ceny sprzedaży zawsze **brutto**.
Dwa kanały sprzedaży: Vending (VAT 5%) i Dostawa (8%) — osobna cena i stawka.

## Identyfikacja wizualna

Czerwień `#BD172F`, tusz `#1D1D1B`, Montserrat z systemowym zapasem, znak firmowy jako SVG
w `currentColor`. Tryb ciemny ma własne, rozjaśnione warianty tokenów.
Odnośniki nie są podkreślone — podkreślenie pojawia się dopiero pod kursorem.

## Wydania

Numer wersji siedzi w pliku `VERSION` (semver, np. `1.59.0`). Podbij go w tym samym commicie,
co zmiana. Serwer produkcyjny zaciąga `main` sam, timerem systemd ok. 4:30, i **sam wraca
do poprzedniego commita**, jeśli po restarcie nie odpowiada.

### Publikowanie — Claude wysyła prosto do `main`, ale dopiero na słowo „publikuj”

Decyzja właściciela z 2.01.2027: gotową i przetestowaną zmianę Claude wypycha gitem prosto
do `main` — bez paczki zip, bez skryptu `publikuj.*` i bez pull requesta — **dopiero gdy
właściciel powie „publikuj”**. Do tego czasu zmiana czeka poza `main`, na gałęzi roboczej.
Co trafi do `main`, trafia najbliższej nocy do działającej aplikacji.

1. `git fetch origin main` i praca na jego aktualnym stanie.
2. Zmiana w źródłach → `assemble.py` → `VERSION` → README, jeśli zmiana go dotyczy.
3. `test-offline.py` i `test-serwer.py` do końca, na „WSZYSTKO PRZESZŁO". Zmiana
   w `server.py`, `install.sh` albo `update.sh` — także `test-aktualizacji.sh`.
   Świeża maszyna nie ma Playwrighta dla Pythona: `pip install playwright==WERSJA`, gdzie
   WERSJA to `node -p "require('playwright/package.json').version"` (inna nie znajdzie
   zainstalowanej przeglądarki). `test-aktualizacji.sh` czyta repozytorium z `/root/repo`,
   więc przed nim: `ln -s "$PWD" /root/repo`.
4. Jeden commit z KOMPLETEM plików, ale bez `out_test.*` i `shot-*.png`, które zostawiają testy. Nowy `server.py` obok starego `sushi-planner.html`
   raz już skasował połowę API.
5. Commit na gałąź roboczą i informacja dla właściciela, co jest gotowe. Dalej dopiero
   po „publikuj”.
6. `git push origin HEAD:main`, nigdy z `--force`. Odrzucony push znaczy, że ktoś wysłał coś
   w międzyczasie: pobierz, scal, puść testy jeszcze raz.
7. Wycofanie to `git revert` i zwykły push, nie przepisywanie historii.

Skrypty `publikuj.*` zostają w repozytorium jako droga zapasowa. Wysyłają wszystko, czym folder
na dysku różni się od GitHuba, więc **uruchomione ze starego folderu cofną nowsze zmiany**.
W sprawie publikowania ten opis zastępuje punkty 1 i 5 rozdziału 15 w `wytyczne-projektowe.md`.

## Czego NIE robić bez pytania

- **Nie zmieniaj cen zestawów.** Cennik jest niespójny (rabat od 0% do 32% względem sumy
  cen à la carte) i jest tego świadomy właściciel — decyzja należy do niego.
- Nie dodawaj zależności zewnętrznych ani do `server.py`, ani do aplikacji.
  Zero buildu i zero `node_modules` to celowa decyzja, nie niedopatrzenie.
- Nie ruszaj danych produkcyjnych (`/var/lib/sushi-planner`) — repozytorium zawiera tylko kod.

## Język

Interfejs, komunikaty, komentarze w kodzie i opisy commitów — **po polsku**.
Nazwy zmiennych i funkcji mogą być po angielsku tam, gdzie już takie są.
