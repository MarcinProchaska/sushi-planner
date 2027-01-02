#!/usr/bin/env python3
"""
Sushi Planner — serwer.

Zero zależności zewnętrznych: tylko biblioteka standardowa Pythona 3.8+.
Zużycie pamięci ~20 MB, więc mieści się nawet na Mikrusie 1.0 (384 MB RAM).

Użycie:
    python3 server.py init                      # katalog danych + klucz sesji
    python3 server.py adduser szef@lokal.pl owner
    python3 server.py adduser radek@lokal.pl admin
    python3 server.py adduser ania@lokal.pl staff
    python3 server.py users                     # lista kont
    python3 server.py passwd szef@lokal.pl      # zmiana hasła
    python3 server.py deluser radek@lokal.pl
    python3 server.py run --port 30123          # uruchomienie

Cztery poziomy uprawnień:
    owner  — właściciel: wszystko; jego konta nie da się usunąć ani zdegradować
    admin  — administrator: to samo, poza kontem właściciela
    staff  — pracownik: panel dnia i receptury BEZ CEN, zapisuje się na zmiany
    viewer — podgląd: to samo co pracownik, ale niczego nie zmienia
"""

import argparse
import datetime
import base64
import io
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get('SUSHI_DATA', os.path.join(BASE, 'data'))
INDEX = os.path.join(BASE, 'sushi-planner.html')

USERS_F = lambda: os.path.join(DATA_DIR, 'users.json')
DATA_F = lambda: os.path.join(DATA_DIR, 'data.json')
SECRET_F = lambda: os.path.join(DATA_DIR, 'secret')
# Jeden plik na miesiąc — patrz nagłówek pliku, punkt 1.
SPRZEDAZ_F = lambda ym: os.path.join(DATA_DIR, 'sprzedaz-%s.json' % ym)
# Zakupy trzymamy dokładnie tak samo jak sprzedaż: miesiąc na plik, poza `data.json`.
# `data.json` jest przepisywany w całości przy każdym zapisie i wczytywany na starcie —
# księga, która rośnie bez końca, nie ma prawa w nim siedzieć.
ZAKUPY_F = lambda ym: os.path.join(DATA_DIR, 'zakupy-%s.json' % ym)
# Stan zobowiązań z CU 2.0 — trzy liczby, nadpisywane w całości przy każdym przebiegu
# n8n. To nie jest księga, tylko migawka: historii nikt tu nie czyta, a gdyby była
# potrzebna, jest w CU 2.0, czyli w systemie, który te faktury prowadzi.
PLATNOSCI_F = lambda: os.path.join(DATA_DIR, 'platnosci.json')
# Tyle faktur przyjmiemy w jednym zgłoszeniu. Lokal ma ich kilkadziesiąt; tysiąc to
# już nie „dużo faktur", tylko pomyłka po drugiej stronie, a dysk Mikrusa jest mały.
MAX_FAKTUR = 1000
# Klucz do CU 2.0 i id firmy. Do 1.114.0 serwer ich NIE MIAŁ: liczył je n8n i wysyłał
# gotowe trzy liczby, a reguła brzmiała „serwer nie trzyma klucza do CU 2.0". Reguła
# padła wraz z n8n — ale padła świadomie i w jedną stronę: klucz leży TUTAJ, w pliku
# 600, a nie w przeglądarce. W przeglądarce oznaczałby klucz do finansów firmy
# na telefonie każdego, kto się zaloguje, bo ustawienia jadą przez /api/data do
# wszystkich urządzeń. Do tego CU 2.0 nie wysyła nagłówków CORS, więc przeglądarka
# i tak nie miałaby jak tam zadzwonić.
CU20_F = lambda: os.path.join(DATA_DIR, 'cu20.json')
CU20_API = 'https://cu.dephos.com/api/v1'
CU20_TIMEOUT = 25
# Bufor, żeby każde wejście na stronę u każdego użytkownika nie było osobnym przebiegiem
# po CU 2.0. Dwie minuty: faktura kosztowa nie zmienia się częściej, a zmiana statusu
# z aplikacji unieważnia bufor od razu, więc własnego ruchu nikt nie czeka.
CU20_BUFOR = 120
CU20_NA_STRONE = 200               # maksimum, które CU 2.0 przyjmuje w `limit`
CU20_STRON = 25                    # 25 × 200 = 5000 dokumentów; dalej to już pomyłka
# Co jest ZOBOWIĄZANIEM. INBOX i OTRZYMANY to etapy obiegu: dokument dopiero wpadł
# i nikt jeszcze nie potwierdził, że mamy go płacić. Te dwie listy rządzą SUMAMI;
# na zestawieniu widać wszystkie niezapłacone, bo status da się z niego zmienić.
CU20_LICZONE = ('DO ZAPŁATY', 'W KOSZYKU')
CU20_KOSZYK = ('W KOSZYKU',)
# Ostatnia udana migawka + znacznik czasu. Trzymana w pamięci procesu, nie na dysku:
# to nie jest księga, tylko odpowiedź sprzed chwili.
_cu20_bufor = {'czas': 0, 'dane': None}

# Powiadomienia o załadowanym automacie: adres webhooka (n8n albo strona) i to, co już
# poszło. Osobno od bazy, bo post w mediach jest publiczny i nie do cofnięcia — o tym,
# czy się ukazał, nie może decydować stan, który ktoś właśnie cofnął krzyżykiem.
OGL_USTAW_F = lambda: os.path.join(DATA_DIR, 'ogloszenia-ustawienia.json')
OGL_F = lambda: os.path.join(DATA_DIR, 'ogloszenia.json')
OGL_TIMEOUT = 20
# Tyle czeka się między kliknięciem kierowcy a wysyłką. Pomyłka cofnięta w tym czasie
# nie wychodzi na zewnątrz.
OGL_ZWLOKA = float(os.environ.get('SUSHI_OGLOSZENIA_ZWLOKA', '600'))
OGL_PROBY = 3
OGL_HISTORIA = 200                 # kilka automatów dziennie — ponad miesiąc wstecz
_ogl_lock = threading.Lock()

TOKEN_F = lambda: os.path.join(DATA_DIR, 'token-sprzedaz')
BACKUP_D = lambda: os.path.join(DATA_DIR, 'backup')

MAX_BODY = 32 * 1024 * 1024        # 32 MB — z zapasem na zdjęcia
# Gotenberg zamienia HTML na PDF. Na Mikrusie chodzi w Dockerze, więc widać go
# pod adresem mostka docker0. Zmienna pozwala wskazać inny adres albo wyłączyć.
GOTENBERG = os.environ.get('SUSHI_GOTENBERG', 'http://172.17.0.1:3001')
PDF_TIMEOUT = 90

# aktualizacja: skrypt i jednostka systemd, którą uruchamia timer
SERVICE = os.environ.get('SUSHI_SERVICE', 'sushi-planner')
UPDATE_SH = os.environ.get('SUSHI_UPDATE_SH', os.path.join(BASE, 'update.sh'))

# ---------------------------------------------------------------------------
# IKONA NA PULPIT TELEFONU
# Sygnet Noto Sushi na firmowej czerwieni, 512x512 PNG w 16 kolorach (~7 kB).
# Siedzi w kodzie, a nie w pliku obok, z tego samego powodu co cała aplikacja
# w jednym HTML-u: wdrożenie to skopiowanie dwóch plików i nic więcej. iOS bierze
# ją przez `apple-touch-icon` i sam skaluje; Android przez manifest.
# Zrobiona z tego samego `ZNAK_D`, co znak w nagłówku — jeśli znak się zmieni,
# trzeba wygenerować ją na nowo (`/root/ikona/ikona.html`).
# ---------------------------------------------------------------------------
IKONA_B64 = (
    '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'
    'AJdx+X8cB9jRBRUSYwAAAABJRU5ErkJggg=='
)
UPDATE_UNIT = SERVICE + '-update.service'
UPDATE_LOG = lambda: os.path.join(DATA_DIR, 'aktualizacja.log')
SESSION_DAYS = 30
KEEP_BACKUPS = 20
# Cztery poziomy, od pełnych praw do samego patrzenia:
#   owner  — wszystko; konta nie da się usunąć ani odebrać mu roli
#   admin  — wszystko oprócz skasowania właściciela i zmiany jego roli
#   staff  — panel dnia i receptury BEZ CEN; zapisuje i wypisuje siebie z grafiku
#   viewer — to samo co staff, ale grafiku nie rusza
ROLES = ('owner', 'admin', 'staff', 'viewer')
MANAGERS = ('owner', 'admin')      # pełny dostęp do bazy i do kont
BEZ_CEN = ('staff', 'viewer')      # tym kontom ceny nie wychodzą z serwera


def moze_grafik(u):
    """Czy to konto układa grafik INNYM ludziom.

    Wcześniej było to osobne uprawnienie doklejane do roli. Przy czterech poziomach
    nie ma po co: kto zarządza bazą, ten zarządza i grafikiem, a kto nie — wpisuje
    wyłącznie siebie."""
    return bool(u) and u.get('role') in MANAGERS


def moze_edytowac(u):
    """Czy to konto zapisuje bazę: receptury, ceny, załadunki, automaty."""
    return bool(u) and u.get('role') in MANAGERS


def chroniony(u, email):
    """Konta właściciela nie rusza nikt poza nim samym — ani skasować, ani zmienić roli.
    Dzięki temu administrator nie może odciąć właściciela od jego własnego lokalu."""
    return bool(u) and u.get('role') != 'owner' and rola_konta(email) == 'owner'


def rola_konta(email):
    kon = read_json(USERS_F(), {}) or {}
    u = kon.get(str(email or '').strip().lower())
    return (u or {}).get('role')

_lock = threading.Lock()


# --------------------------------------------------------------------------
# pliki
# --------------------------------------------------------------------------
def ensure_dirs():
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(BACKUP_D(), exist_ok=True)


def read_json(path, default):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json_atomic(path, obj):
    """Zapis przez plik tymczasowy + rename — przerwanie w trakcie nie niszczy danych."""
    ensure_dirs()
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, separators=(',', ':'))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def backup_data():
    src = DATA_F()
    if not os.path.exists(src):
        return
    ensure_dirs()
    dst = os.path.join(BACKUP_D(), time.strftime('data-%Y%m%d-%H%M%S.json'))
    try:
        shutil.copy2(src, dst)
    except OSError:
        return
    old = sorted(os.listdir(BACKUP_D()))
    for name in old[:-KEEP_BACKUPS]:
        try:
            os.remove(os.path.join(BACKUP_D(), name))
        except OSError:
            pass


def secret():
    ensure_dirs()
    p = SECRET_F()
    if not os.path.exists(p):
        with open(p, 'wb') as f:
            f.write(secrets.token_bytes(32))
        os.chmod(p, 0o600)
    with open(p, 'rb') as f:
        return f.read()


def przyjmij_platnosci(b):
    """Trzy liczniki zobowiązań z CU 2.0: niezapłacone, w koszyku, przeterminowane.

    Liczy je n8n, bo to on ma klucz do CU 2.0 — tutaj tylko sprawdzamy kształt i zapisujemy.
    Sprawdzamy jednak NAPRAWDĘ: kafelek z pieniędzmi, który pokazuje liczbę wziętą
    z niesprawdzonego ciała żądania, prędzej czy później pokaże `null zł`."""
    if not isinstance(b, dict):
        return None, 'Błędne dane.'
    wynik = {}
    for grupa in ('niezaplacone', 'koszyk', 'przeterminowane'):
        g = b.get(grupa)
        if not isinstance(g, dict):
            return None, 'Brakuje grupy „%s".' % grupa
        try:
            ile = int(g.get('ile'))
            kwota = round(float(g.get('kwota')), 2)
        except (TypeError, ValueError):
            return None, 'Grupa „%s" ma nieliczbowe „ile" albo „kwota".' % grupa
        if ile < 0 or kwota < 0:
            return None, 'Grupa „%s" nie może być ujemna.' % grupa
        wynik[grupa] = {'ile': ile, 'kwota': kwota}
    # Czas bierzemy ZE SWOJEGO zegara, nie z ciała żądania. „Stan na" ma mówić, kiedy
    # te liczby do nas doszły — gdyby podawał go nadawca, zatrzymany n8n z zepsutym
    # zegarem mógłby w nieskończoność twierdzić, że dane są świeże.
    # Lista faktur, nie tylko sumy: kafelek odpowiada „ile wisi", a ekran pod nim —
    # „co konkretnie". Pola są dokładnie te, które stoją w zestawieniu; reszty, którą
    # CU 2.0 trzyma o fakturze, nie przepisujemy, bo byłaby to druga kopia rejestru
    # utrzymywana po to, żeby nikt na nią nie patrzył.
    fak = b.get('faktury')
    if fak is None:
        fak = []
    if not isinstance(fak, list):
        return None, 'Pole „faktury" musi być listą.'
    # Górny limit jest po to, żeby pomyłka po drugiej stronie nie zapisała nam
    # megabajtów na dysk Mikrusa. Przy przekroczeniu mówimy wprost, zamiast po cichu
    # uciąć listę — ucięta lista wygląda dokładnie jak kompletna.
    if len(fak) > MAX_FAKTUR:
        return None, 'Za dużo faktur (%d, maksimum %d).' % (len(fak), MAX_FAKTUR)
    lista = []
    for i, f in enumerate(fak):
        if not isinstance(f, dict):
            return None, 'Faktura nr %d nie jest obiektem.' % (i + 1)
        try:
            kwota = round(float(f.get('kwota')), 2)
        except (TypeError, ValueError):
            return None, 'Faktura nr %d ma nieliczbową kwotę.' % (i + 1)
        termin = f.get('termin')
        if termin is not None:
            termin = str(termin)[:10]
            if not re.match(r'^\d{4}-\d{2}-\d{2}$', termin):
                return None, 'Faktura nr %d ma termin spoza formatu RRRR-MM-DD.' % (i + 1)
        # `kwota` to brutto z faktury — to ona stoi w zestawieniu. `doZaplaty` bywa
        # mniejsze, gdy część pokrył już wyciąg; wtedy i tylko wtedy pokazujemy obie,
        # bo kolumna brutto przestaje się wtedy sumować do kwoty z kafelka.
        try:
            do_zaplaty = round(float(f.get('doZaplaty', kwota)), 2)
        except (TypeError, ValueError):
            return None, 'Faktura nr %d ma nieliczbowe „doZaplaty".' % (i + 1)
        lista.append({'dostawca': str(f.get('dostawca') or '')[:160],
                      'numer': str(f.get('numer') or '')[:80],
                      'termin': termin,
                      'kwota': kwota,
                      'doZaplaty': do_zaplaty,
                      'status': str(f.get('status') or '')[:40]})
    # Najpilniejsze na górze: po terminie, potem najbliższy termin. Faktura bez terminu
    # idzie na koniec — nie ma czego przekroczyć, więc nie ma jak jej spieszyć.
    lista.sort(key=lambda f: (f['termin'] is None, f['termin'] or '', -f['kwota']))
    wynik['faktury'] = lista
    # Czas bierzemy ZE SWOJEGO zegara, nie z ciała żądania. Dane starsze niż doba
    # przygaszają kafelek — gdyby czas podawał nadawca, zatrzymany n8n z zepsutym
    # zegarem mógłby w nieskończoność twierdzić, że są świeże.
    wynik['czas'] = int(time.time())
    wynik['firma'] = str(b.get('firma') or '')[:120]
    write_json_atomic(PLATNOSCI_F(), wynik)
    return wynik, None


def write_secret_json(path, obj):
    """Jak `write_json_atomic`, ale prawa 600 zakłada PRZED podmianą nazwy.

    Chmod po `os.replace` zostawia okno, w którym klucz do finansów firmy leży
    na dysku z prawami domyślnymi. Okno jest krótkie, ale nie ma powodu, żeby było."""
    ensure_dirs()
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, separators=(',', ':'))
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def cu20_config():
    """Klucz i id firmy. Czyta się je WYŁĄCZNIE tutaj — do przeglądarki nie wracają
    nigdy, nawet właścicielowi: pole w Ustawieniach odpowiada na pytanie „czy jest
    ustawiony", a nie „jaki jest"."""
    c = read_json(CU20_F(), {})
    return c if isinstance(c, dict) else {}


def cu20_zapisz_config(token=None, firma=None, api=None):
    c = cu20_config()
    if token is not None:
        c['token'] = token
    if firma is not None:
        c['firma'] = firma
    if api is not None:
        c['api'] = api or CU20_API
    write_secret_json(CU20_F(), c)
    _cu20_bufor['czas'] = 0           # inne dane logowania = inna firma, bufor do kosza
    _cu20_bufor['dane'] = None
    return c


def cu20_zadanie(metoda, sciezka, ciało=None, cfg=None):
    """Jedno żądanie do CU 2.0. Oddaje `(kod, treść, błąd)`.

    `błąd` jest po polsku i nadaje się na ekran — to on trafia do właściciela, gdy
    klucz wygasł albo id firmy jest nie to. `kod` i `treść` są dla wołającego."""
    cfg = cfg if cfg is not None else cu20_config()
    token = (cfg.get('token') or '').strip()
    firma = (cfg.get('firma') or '').strip()
    if not token or not firma:
        return 0, None, 'Nie ustawiono klucza CU 2.0 ani id firmy.'
    baza = (cfg.get('api') or CU20_API).rstrip('/')
    url = baza + '/companies/' + urllib.parse.quote(firma, safe='') + sciezka
    dane = None
    if ciało is not None:
        dane = json.dumps(ciało, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(url, data=dane, method=metoda)
    req.add_header('Authorization', 'Bearer ' + token)
    req.add_header('Content-Type', 'application/json')
    req.add_header('Accept', 'application/json')
    try:
        with urllib.request.urlopen(req, timeout=CU20_TIMEOUT) as r:
            surowe = r.read()
            kod = r.getcode()
    except urllib.error.HTTPError as e:
        kod = e.code
        try:
            surowe = e.read()
        except Exception:
            surowe = b''
        tresc = None
        try:
            tresc = json.loads(surowe.decode('utf-8'))
        except Exception:
            pass
        # Komunikat ma mówić, CO ZROBIĆ, a nie powtarzać numer. Numery i tak wracają
        # w `kod`, gdyby ktoś czytał to z konsoli.
        if kod == 401:
            return kod, tresc, 'CU 2.0 nie przyjął klucza — wygasł albo został wyłączony.'
        if kod == 403:
            return kod, tresc, ('Klucz nie ma uprawnienia do tej czynności '
                                '(potrzebny zakres „koszty.dokumenty").')
        if kod == 404:
            return kod, tresc, 'CU 2.0 nie zna tej firmy ani dokumentu — sprawdź id firmy.'
        if kod == 429:
            return kod, tresc, 'CU 2.0 przyjmuje za dużo żądań naraz — spróbuj za chwilę.'
        szczegol = ''
        if isinstance(tresc, dict):
            szczegol = str(tresc.get('message') or tresc.get('error') or '')[:200]
        return kod, tresc, ('CU 2.0 odpowiedziało błędem %d%s.'
                            % (kod, (': ' + szczegol) if szczegol else ''))
    except socket.timeout:
        return 0, None, 'CU 2.0 nie odpowiedziało w %d s.' % CU20_TIMEOUT
    except urllib.error.URLError as e:
        return 0, None, 'Nie udało się połączyć z CU 2.0 (%s).' % (e.reason,)
    except Exception as e:
        return 0, None, 'Nie udało się połączyć z CU 2.0 (%s).' % (e,)
    try:
        return kod, json.loads(surowe.decode('utf-8')), None
    except Exception:
        return kod, None, 'CU 2.0 odpowiedziało czymś, co nie jest JSON-em.'


def cu20_statusy(cfg=None):
    """Słownik statusów kosztów: `[{id, name, marksPaid, sortOrder}]`.

    Bierzemy go z CU 2.0, zamiast wpisywać pięć nazw do kodu: statusy są słownikiem
    firmy i właściciel może je w panelu dodać, przemianować albo przestawić."""
    kod, tresc, blad = cu20_zadanie('GET', '/document-statuses?docType=cost', cfg=cfg)
    if blad:
        return None, blad
    poz = tresc.get('items') if isinstance(tresc, dict) else tresc
    if not isinstance(poz, list):
        return None, 'CU 2.0 oddało słownik statusów w nieznanym kształcie.'
    out = []
    for st in poz:
        if not isinstance(st, dict) or not st.get('name'):
            continue
        # Kolor jest w CU 2.0 polem obowiązkowym i zawsze ma postać `#RRGGBB`
        # (w bazie pilnuje tego CHECK na wyrażeniu regularnym). Mimo to sprawdzamy:
        # to jest wartość z cudzego systemu, a trafia prosto do atrybutu `style`.
        kol = str(st.get('color') or '')
        if not re.match(r'^#[0-9A-Fa-f]{6}$', kol):
            kol = ''
        out.append({'id': str(st.get('id') or ''),
                    'nazwa': str(st.get('name') or '').upper(),
                    'skrot': str(st.get('shortCode') or '')[:1],
                    'kolor': kol,
                    'placi': bool(st.get('marksPaid')),
                    'kolejnosc': st.get('sortOrder') if isinstance(
                        st.get('sortOrder'), int) else 100})
    out.sort(key=lambda x: (x['kolejnosc'], x['nazwa']))
    return out, None


def cu20_dokumenty(cfg=None):
    """Wszystkie niezapłacone koszty z folderu głównego, stronicowane kursorem."""
    wiersze = []
    kursor = None
    for _ in range(CU20_STRON):
        q = ('/documents?docType=cost&folder=main&isPaid=false&limit=%d'
             '&sort=dueDate&order=asc' % CU20_NA_STRONE)
        if kursor:
            q += '&cursor=' + urllib.parse.quote(str(kursor), safe='')
        kod, tresc, blad = cu20_zadanie('GET', q, cfg=cfg)
        if blad:
            return None, blad
        if not isinstance(tresc, dict):
            return None, 'CU 2.0 oddało listę dokumentów w nieznanym kształcie.'
        poz = tresc.get('items')
        if not isinstance(poz, list):
            return None, 'CU 2.0 oddało listę dokumentów bez pola „items".'
        wiersze.extend(poz)
        kursor = tresc.get('nextCursor')
        if not kursor:
            break
    return wiersze, None


def _cu20_liczba(x):
    # Kwoty w CU 2.0 to STRINGI z kropką — nigdy liczby zmiennoprzecinkowe.
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def cu20_przelicz(wiersze, dzis=None):
    """Sumy na kafelek i lista na ekran. Rachunek przeniesiony z węzła Code w n8n
    bez zmiany ani jednej reguły — zmieniło się tylko to, KTO go wykonuje.

    Dzień bierzemy z zegara serwera, tak samo jak miesiąc sprzedaży i zakupów:
    gdyby strefa Mikrusa była nie ta, księgi rozjechałyby się dawno temu."""
    dzis = dzis or time.strftime('%Y-%m-%d', time.localtime())
    pusta = lambda: {'ile': 0, 'kwota': 0.0}
    niezaplacone, koszyk, przeterminowane = pusta(), pusta(), pusta()
    faktury = []
    for w in wiersze:
        if not isinstance(w, dict):
            continue
        st = w.get('status') or {}
        if not isinstance(st, dict):
            st = {}
        nazwa = str(st.get('name') or st.get('shortCode') or '').upper()
        # Pozostało do zapłaty = kwota z faktury minus to, co już na nią poszło.
        # Faktura walutowa: skalujemy wartość w złotych tą samą proporcją, bo kursu
        # w wierszu listy nie ma. Przy złotówkowych to tożsamość.
        due = _cu20_liczba(w.get('amountDue'))
        reszta = due - _cu20_liczba(w.get('paidAmount'))
        if reszta <= 0:
            do_zaplaty = 0.0
        elif not w.get('currency') or w.get('currency') == 'PLN' or due == 0:
            do_zaplaty = reszta
        else:
            do_zaplaty = _cu20_liczba(w.get('grossPln')) * (reszta / due)
        termin = w.get('dueDate') or None
        if termin is not None:
            termin = str(termin)[:10]
            if not re.match(r'^\d{4}-\d{2}-\d{2}$', termin):
                termin = None
        # Ekran „Do zapłacenia" pokazuje DOKŁADNIE to, co jest do zapłacenia —
        # ani jednej faktury więcej. INBOX, OTRZYMANY i wszystko inne odpada tu,
        # a nie dopiero w przeglądarce: lista i sumy mają mówić o tym samym zbiorze,
        # bo inaczej pierwsze pytanie brzmi „czemu suma nie zgadza się z tabelą".
        if nazwa not in CU20_LICZONE or do_zaplaty <= 0:
            continue
        niezaplacone['ile'] += 1
        niezaplacone['kwota'] += do_zaplaty
        if nazwa in CU20_KOSZYK:
            koszyk['ile'] += 1
            koszyk['kwota'] += do_zaplaty
        # Bez terminu nie ma czego przekroczyć.
        if termin and termin < dzis:
            przeterminowane['ile'] += 1
            przeterminowane['kwota'] += do_zaplaty
        brutto = _cu20_liczba(w.get('grossPln')) or due
        faktury.append({
            'id': str(w.get('id') or ''),
            'dostawca': str(w.get('counterpartyName') or '')[:160],
            'numer': str(w.get('number') or w.get('ksefNumber') or '')[:80],
            'termin': termin,
            'kwota': round(brutto, 2),
            'doZaplaty': round(do_zaplaty, 2),
            'status': nazwa[:40]})
    for g in (niezaplacone, koszyk, przeterminowane):
        g['kwota'] = round(g['kwota'], 2)
    # Najpilniejsze na górze: po terminie, potem najbliższy termin, bez terminu na koniec.
    faktury.sort(key=lambda f: (f['termin'] is None, f['termin'] or '', -f['kwota']))
    return {'niezaplacone': niezaplacone, 'koszyk': koszyk,
            'przeterminowane': przeterminowane, 'faktury': faktury}


def cu20_stan(odswiez=False):
    """Migawka zobowiązań. Z bufora, chyba że ktoś prosi wprost albo bufor wystygł."""
    cfg = cu20_config()
    if not (cfg.get('token') and cfg.get('firma')):
        return None, 'Nie ustawiono klucza CU 2.0 ani id firmy.'
    teraz = time.time()
    if (not odswiez and _cu20_bufor['dane']
            and teraz - _cu20_bufor['czas'] < CU20_BUFOR):
        return _cu20_bufor['dane'], None
    statusy, blad = cu20_statusy(cfg)
    if blad:
        return None, blad
    wiersze, blad = cu20_dokumenty(cfg)
    if blad:
        return None, blad
    stan = cu20_przelicz(wiersze)
    stan['statusy'] = statusy
    stan['firma'] = str(cfg.get('nazwa') or '')[:120]
    stan['czas'] = int(teraz)
    stan['zrodlo'] = 'cu20'
    _cu20_bufor['czas'] = teraz
    _cu20_bufor['dane'] = stan
    return stan, None


def cu20_zmien_status(doc_id, nazwa_statusu):
    """Zmiana statusu jednej faktury kosztowej.

    UWAGA, to jest tu najważniejsze: kanałem klucza API **nieznany status wraca
    jako 200**, z dokumentem bez zmian i uwagą w `review.issues` — a nie jako błąd
    HTTP. Kod 200 nie dowodzi więc niczego. Sukces czytamy ze statusu dokumentu
    w odpowiedzi; inaczej aplikacja pokazywałaby „zmieniono" po czymś, co się
    nie wydarzyło, i rozjechałaby się z CU 2.0 po cichu."""
    cfg = cu20_config()
    chciany = str(nazwa_statusu or '').strip().upper()
    if not chciany:
        return None, 'Nie podano statusu.'
    kod, tresc, blad = cu20_zadanie(
        'POST', '/documents/' + urllib.parse.quote(str(doc_id), safe='') + '/status',
        {'statusName': chciany}, cfg=cfg)
    if blad:
        return None, blad
    if not isinstance(tresc, dict):
        return None, 'CU 2.0 odpowiedziało w nieznanym kształcie.'
    dok = tresc.get('document') if isinstance(tresc.get('document'), dict) else tresc
    st = dok.get('status') if isinstance(dok.get('status'), dict) else {}
    teraz = str(st.get('name') or '').upper()
    if teraz == chciany:
        _cu20_bufor['czas'] = 0       # następne wejście ma zobaczyć nowy stan
        _cu20_bufor['dane'] = None
        return {'status': teraz, 'id': str(dok.get('id') or doc_id)}, None
    # Status się nie zmienił — szukamy powodu tam, gdzie CU 2.0 go zapisało.
    uwagi = []
    rev = tresc.get('review')
    if isinstance(rev, dict) and isinstance(rev.get('issues'), list):
        for u in rev['issues']:
            if isinstance(u, dict) and u.get('code'):
                uwagi.append(str(u.get('code')))
    if 'unknown_status' in uwagi:
        return None, 'CU 2.0 nie zna statusu „%s" w rejestrze kosztów.' % chciany
    if uwagi:
        return None, 'CU 2.0 nie zmieniło statusu (%s).' % ', '.join(uwagi[:3])
    return None, 'CU 2.0 nie zmieniło statusu i nie podało powodu.'


def token_sprzedazy(nowy=False):
    """Klucz, którym n8n podpisuje wysyłkę sprzedaży.

    To nie jest konto: n8n nie jest człowiekiem, nie ma nazwiska w grafiku i nie ma po co
    dawać mu sesji. Zwykły klucz w nagłówku wystarcza, a przy okazji nie da się nim
    zalogować do aplikacji ani niczego w niej zobaczyć."""
    ensure_dirs()
    p = TOKEN_F()
    if nowy or not os.path.exists(p):
        with open(p, 'w') as f:
            f.write(secrets.token_urlsafe(32))
        os.chmod(p, 0o600)
    with open(p) as f:
        return f.read().strip()


# --------------------------------------------------------------------------
# powiadomienie o załadowanym automacie
# --------------------------------------------------------------------------
def ogl_config():
    c = read_json(OGL_USTAW_F(), {})
    return c if isinstance(c, dict) else {}


def ogl_wpisy():
    w = read_json(OGL_F(), {})
    return w if isinstance(w, dict) else {}


def ogl_zapisz(klucz, wpis, pomin=()):
    """Jeden wiersz rejestru; `None` go usuwa. Najstarsze wypadają.

    Gdy wiersz ma już stan z `pomin`, nic nie zmienia i oddaje False. Sprawdzenie i zapis
    idą pod jednym zamkiem, bo dwa szybkie kliknięcia dałyby inaczej dwie wysyłki."""
    with _ogl_lock:
        w = ogl_wpisy()
        if w.get(klucz, {}).get('stan') in pomin:
            return False
        w.pop(klucz, None)
        if wpis is not None:
            w[klucz] = wpis
        for stary in sorted(w)[:-OGL_HISTORIA]:
            del w[stary]
        write_json_atomic(OGL_F(), w)
    return True


def ogl_wyslij(tresc):
    """Jedno żądanie pod ustawiony adres. Oddaje komunikat błędu albo None.

    Podpisuje je ten sam klucz, którym n8n podpisuje wysyłkę sprzedaży: to ten sam n8n,
    a drugi klucz byłby tylko drugą rzeczą do przepisania."""
    url = (ogl_config().get('url') or '').strip()
    if not url:
        return 'Nie ustawiono adresu.'
    req = urllib.request.Request(
        url, data=json.dumps(tresc, ensure_ascii=False).encode('utf-8'), method='POST')
    req.add_header('Content-Type', 'application/json')
    req.add_header('X-Token', token_sprzedazy())
    try:
        with urllib.request.urlopen(req, timeout=OGL_TIMEOUT):
            return None
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return 'Odbiorca nie przyjął klucza (%d).' % e.code
        if e.code == 404:
            return 'Pod tym adresem nic nie ma (404) — automatyzacja jest wyłączona albo adres jest inny.'
        return 'Odbiorca odpowiedział błędem %d.' % e.code
    except Exception as e:
        return 'Nie udało się połączyć (%s).' % (getattr(e, 'reason', None) or e)


def ogl_zglos(dzien, mid):
    """Kierowca zatowarował automat: odkłada wysyłkę na `OGL_ZWLOKA` sekund.

    Jeden automat ogłaszamy raz dziennie. Cofnięcie i ponowne kliknięcie nie daje
    drugiego posta; ponawia się tylko to, co poprzednio nie wyszło."""
    if not ogl_config().get('wlaczone'):
        return
    # Wpis uzupełniony wstecz nie jest wiadomością: automat załadowano wczoraj.
    if dzien != time.strftime('%Y-%m-%d'):
        return
    klucz = klucz_zdarzenia(dzien, 'automat', mid)
    if ogl_zapisz(klucz, {'stan': 'czeka', 'czas': int(time.time())},
                  pomin=('czeka', 'wyslane')):
        ogl_zaplanuj(klucz, dzien, mid)


def ogl_zaplanuj(klucz, dzien, mid, zwloka=None):
    t = threading.Timer(OGL_ZWLOKA if zwloka is None else zwloka, ogl_wykonaj, (klucz, dzien, mid))
    t.daemon = True
    t.start()


def ogl_matsuri(data, dzien, mid):
    """Czy w planie na ten dzień automat ma choć jedną szafkę z zestawem Matsuri.

    To plan załadunku, nie spis z natury: aplikacja nie wie, co kierowca naprawdę włożył."""
    k = ('pn', 'wt', 'sr', 'cz', 'pt', 'so', 'nd')[datetime.date.fromisoformat(dzien).weekday()]
    lid = (data.get('week') or {}).get(k)
    zal = next((z for z in (data.get('loads') or [])
                if z.get('id') == lid and not z.get('archived')), None)
    if not lid or not zal:
        return False
    uklad = (data.get('vending') or {}).get('layout') or {}
    nazwy = {s.get('id'): str(s.get('name') or '') for s in (data.get('sets') or [])}
    szafki = (zal.get('slots') or {}).get(mid) or {}
    return any(wl and 'matsuri' in nazwy.get(uklad.get(n), '').lower()
               for n, wl in szafki.items())


def ogl_wykonaj(klucz, dzien, mid):
    try:
        blad = None
        for proba in range(OGL_PROBY):
            if proba:
                time.sleep(min(OGL_ZWLOKA, 15) * proba)
            # Bazę czytamy przy każdej próbie: przez ten czas wpis mógł zostać cofnięty.
            data = (read_json(DATA_F(), {}) or {}).get('data') or {}
            zdarzenie = (data.get('zdarzenia') or {}).get(klucz)
            m = next((x for x in (data.get('machines') or []) if x.get('id') == mid), None)
            if not zdarzenie or not m or not ogl_config().get('wlaczone'):
                ogl_zapisz(klucz, None)
                return
            # Cofnięte i kliknięte od nowa: zwłoka liczy się od ostatniego kliknięcia.
            zostalo = (zdarzenie.get('czas') or 0) + OGL_ZWLOKA - time.time()
            if zostalo > 1:
                ogl_zaplanuj(klucz, dzien, mid, zostalo)
                return
            # Kto załadował, nie jedzie: odbiorca publikuje to w internecie.
            blad = ogl_wyslij({
                'zdarzenie': 'automat-zaladowany', 'proba': False, 'id': klucz,
                'data': dzien, 'czas': zdarzenie.get('czas'),
                'matsuri': ogl_matsuri(data, dzien, mid),
                'automat': {'id': mid, 'kod': m.get('code') or '',
                            'nazwa': m.get('name') or '', 'adres': m.get('addr') or ''}})
            if not blad:
                break
        ogl_zapisz(klucz, {'stan': 'blad' if blad else 'wyslane',
                           'czas': int(time.time()), 'blad': blad})
    except Exception as e:
        # Wątek, który umiera po cichu, zostawiłby wpis na zawsze jako „czeka".
        ogl_zapisz(klucz, {'stan': 'blad', 'czas': int(time.time()), 'blad': str(e)[:200]})


def ogl_wznow():
    """Po starcie serwera: to, co czekało, gdy poprzedni proces kończył pracę."""
    for klucz, w in ogl_wpisy().items():
        if w.get('stan') != 'czeka':
            continue
        dzien, _, mid = klucz.split('|', 2)
        if dzien == time.strftime('%Y-%m-%d'):
            ogl_zaplanuj(klucz, dzien, mid)
        else:
            ogl_zapisz(klucz, {'stan': 'blad', 'czas': w.get('czas'),
                               'blad': 'Serwer był wyłączony.'})


def ogl_stan():
    """To, co widzi karta w Ustawieniach: adres, włącznik i pięć ostatnich wysyłek."""
    cfg = ogl_config()
    maszyny = ((read_json(DATA_F(), {}) or {}).get('data') or {}).get('machines') or []
    nazwy = {m.get('id'): m.get('name') for m in maszyny}
    wpisy = sorted(ogl_wpisy().items(), key=lambda x: x[1].get('czas') or 0, reverse=True)
    return {'url': cfg.get('url') or '', 'wlaczone': bool(cfg.get('wlaczone')),
            'ostatnie': [dict(w, automat=nazwy.get(k.split('|', 2)[2]) or k.split('|', 2)[2])
                         for k, w in wpisy[:5]]}


# --------------------------------------------------------------------------
# hasła i sesje
# --------------------------------------------------------------------------
def hash_pw(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode('utf-8'), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return base64.b64encode(salt).decode() + '$' + base64.b64encode(dk).decode()


def check_pw(password, stored):
    try:
        salt_b64, dk_b64 = stored.split('$')
        salt = base64.b64decode(salt_b64)
        expect = base64.b64decode(dk_b64)
    except (ValueError, TypeError):
        return False
    dk = hashlib.scrypt(password.encode('utf-8'), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return hmac.compare_digest(dk, expect)


def zapisz_uzytkownikow(users):
    write_json_atomic(USERS_F(), users)
    try:
        os.chmod(USERS_F(), 0o600)
    except OSError:
        pass


def migruj_role():
    """Konta sprzed podziału na cztery poziomy.

    Rola „kucharz" miała pełną edycję bazy bez dostępu do kont — w nowym podziale
    to administrator. Osobny przełącznik „układa grafik" też znika: kto go miał,
    ten zarządzał ludźmi, więc zostaje administratorem. Nikomu nie zabieramy tu
    uprawnień; migracja ma być cicha i jednorazowa."""
    users = read_json(USERS_F(), {})
    if not isinstance(users, dict) or not users:
        return
    zmiana = False
    for e, u in users.items():
        if not isinstance(u, dict):
            continue
        rola = u.get('role', 'viewer')
        if rola == 'chef' or (u.get('sched') and rola != 'owner'):
            rola = 'admin'
        if rola not in ROLES:
            rola = 'viewer'
        if rola != u.get('role'):
            u['role'] = rola
            zmiana = True
        if 'sched' in u:
            u.pop('sched', None)
            zmiana = True
    if zmiana:
        zapisz_uzytkownikow(users)


def ilu_wlascicieli(users, pomin=None):
    """Ilu AKTYWNYCH właścicieli zostaje, gdy pominąć jednego.

    Wyłączony właściciel nie jest kimś, komu można przekazać konta — nie zaloguje
    się. Liczenie go tutaj pozwoliłoby wyłączyć ostatniego czynnego właściciela
    pod warunkiem, że ktoś wcześniej wyłączył innego, i zamknąć drzwi od środka."""
    return sum(1 for e, u in users.items()
               if u.get('role') == 'owner' and e != pomin and u.get('active') is not False)


def make_token(email, role):
    """Podpisany token — sesje przeżywają restart serwera."""
    exp = int(time.time()) + SESSION_DAYS * 86400
    payload = json.dumps({'e': email, 'r': role, 'x': exp}, separators=(',', ':')).encode()
    body = base64.urlsafe_b64encode(payload).decode().rstrip('=')
    sig = hmac.new(secret(), body.encode(), hashlib.sha256).hexdigest()[:32]
    return body + '.' + sig


def read_token(token):
    if not token or '.' not in token:
        return None
    body, sig = token.rsplit('.', 1)
    good = hmac.new(secret(), body.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig, good):
        return None
    try:
        pad = '=' * (-len(body) % 4)
        data = json.loads(base64.urlsafe_b64decode(body + pad))
    except Exception:
        return None
    if data.get('x', 0) < time.time():
        return None
    users = read_json(USERS_F(), {})
    u = users.get(data['e'])
    if not u:
        return None
    # Konto nieaktywne traktujemy jak nieistniejące — i to tutaj, a nie dopiero
    # przy logowaniu. Inaczej wyłączenie konta działałoby dopiero po wylogowaniu
    # się tej osoby, czyli wtedy, kiedy sama zechce; a wyłącza się je zwykle
    # właśnie dlatego, że ma przestać mieć dostęp TERAZ.
    if u.get('active') is False:
        return None
    # rola zawsze z pliku, nie z ciasteczka — zmiana roli działa natychmiast
    return {'email': data['e'], 'role': u.get('role', 'viewer')}


# --------------------------------------------------------------------------
# aktualizacja
# --------------------------------------------------------------------------
_update_proc = None          # gdy nie ma systemd, trzymamy uchwyt do potomka


def wersja():
    try:
        with open(os.path.join(BASE, 'VERSION')) as f:
            return f.read().strip()
    except OSError:
        return '?'


def polecenie(args, timeout=120, cwd=None):
    """Uruchamia polecenie i zwraca (kod, wyjście). Brak programu to nie wyjątek."""
    try:
        p = subprocess.run(args, cwd=cwd or BASE, timeout=timeout,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return p.returncode, p.stdout.decode('utf-8', 'replace')
    except FileNotFoundError:
        return 127, 'Brak polecenia: %s' % args[0]
    except subprocess.TimeoutExpired:
        return 124, 'Polecenie przekroczyło czas: %s' % ' '.join(args)
    except Exception as e:
        return 1, '%s: %s' % (type(e).__name__, e)


def commit():
    rc, out = polecenie(['git', 'rev-parse', '--short', 'HEAD'], timeout=15)
    return out.strip() if rc == 0 else ''


def systemd_jest():
    return os.path.isdir('/run/systemd/system')


def update_trwa():
    if systemd_jest():
        rc, out = polecenie(['systemctl', 'is-active', UPDATE_UNIT], timeout=15)
        return out.strip() in ('activating', 'active')
    return _update_proc is not None and _update_proc.poll() is None


def update_log():
    if systemd_jest():
        rc, out = polecenie(['journalctl', '-u', UPDATE_UNIT, '-n', '200',
                             '--no-pager', '--output=cat'], timeout=20)
        if rc == 0 and out.strip():
            return out
    try:
        with open(UPDATE_LOG(), encoding='utf-8', errors='replace') as f:
            return f.read()[-20000:]
    except OSError:
        return ''


def update_start():
    """Odpala aktualizację. Zwraca (ok, komunikat)."""
    global _update_proc
    if update_trwa():
        return False, 'Aktualizacja już trwa.'
    if systemd_jest():
        # Własna jednostka jest tu istotna: update.sh restartuje usługę, więc
        # potomek odpalony z tego procesu zginąłby razem z nią.
        rc, out = polecenie(['systemctl', 'start', '--no-block', UPDATE_UNIT], timeout=30)
        if rc == 0:
            return True, ''
        blad = out.strip()
    else:
        blad = ''
    if not os.path.exists(UPDATE_SH):
        return False, 'Nie znalazłem skryptu aktualizacji (%s). %s' % (UPDATE_SH, blad)
    try:
        ensure_dirs()
        f = open(UPDATE_LOG(), 'ab')
        _update_proc = subprocess.Popen(['/bin/sh', UPDATE_SH], cwd=BASE,
                                        stdout=f, stderr=subprocess.STDOUT,
                                        start_new_session=True)
        return True, ''
    except Exception as e:
        return False, 'Nie udało się uruchomić aktualizacji: %s' % e


def multipart(czesci):
    """Składa ciało multipart/form-data. Każda część to (nazwa, nazwa_pliku, bajty)."""
    granica = '----sushi' + secrets.token_hex(16)
    buf = io.BytesIO()
    for nazwa, plik, dane in czesci:
        buf.write(('--%s\r\n' % granica).encode())
        if plik:
            buf.write(('Content-Disposition: form-data; name="%s"; filename="%s"\r\n'
                       'Content-Type: text/html; charset=utf-8\r\n\r\n' % (nazwa, plik)).encode())
        else:
            buf.write(('Content-Disposition: form-data; name="%s"\r\n\r\n' % nazwa).encode())
        buf.write(dane if isinstance(dane, bytes) else str(dane).encode('utf-8'))
        buf.write(b'\r\n')
    buf.write(('--%s--\r\n' % granica).encode())
    return granica, buf.getvalue()


# Układy stron dla Gotenberga. Wymiary w calach, bo tyle rozumie Chromium.
# Etykieta to 90 x 130 mm z marginesem 7 mm ze wszystkich stron — format
# opakowania, nie nasz wybór, więc siedzi w stałej, a nie w polu żądania.
MM = 1 / 25.4
UKLADY_STRON = {
    'a4': {'marginTop': '0.5', 'marginBottom': '0.5',
           'marginLeft': '0.4', 'marginRight': '0.4'},
    'etykieta': {'paperWidth': '%.4f' % (90 * MM), 'paperHeight': '%.4f' % (130 * MM),
                 'marginTop': '%.4f' % (7 * MM), 'marginBottom': '%.4f' % (7 * MM),
                 'marginLeft': '%.4f' % (7 * MM), 'marginRight': '%.4f' % (7 * MM)},
}


# Ile PDF-ów wolno zamówić jednym kliknięciem. Każdy to osobne wywołanie
# Gotenberga, więc paczka na sto pozycji trzymałaby połączenie minutami.
MAX_PDF_W_PACZCE = 60


def nazwa_w_paczce(nazwa, i, uzyte):
    """Nazwa pliku wewnątrz ZIP-a: bez znaków, których nie zniesie Windows.

    Polskie litery zostają — ZIP ma od tego flagę UTF-8, a nazwa pliku ma się
    czytać tak samo jak nazwa zestawu w aplikacji. Wycinamy tylko to, czego
    system plików nie przyjmie, i pilnujemy, żeby dwa zestawy o tej samej
    nazwie nie nadpisały się w paczce.
    """
    czyste = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '-', str(nazwa or '')).strip(' .')
    czyste = re.sub(r'\s+', ' ', czyste)[:80] or ('etykieta-%02d' % (i + 1))
    plik, n = czyste + '.pdf', 2
    while plik.lower() in uzyte:
        plik = '%s (%d).pdf' % (czyste, n)
        n += 1
    uzyte.add(plik.lower())
    return plik


def html_to_pdf(html, stopka=None, opcje=None):
    """HTML → PDF przez Gotenberga. Zwraca (bajty, None) albo (None, komunikat)."""
    if not GOTENBERG:
        return None, 'Generowanie PDF jest wyłączone na tym serwerze.'
    czesci = [('files', 'index.html', html.encode('utf-8'))]
    if stopka:
        czesci.append(('files', 'footer.html', stopka.encode('utf-8')))
    for k, v in (opcje or {}).items():
        czesci.append((k, None, v))
    granica, ciało = multipart(czesci)
    # Gotenberg 7/8 słucha pod /forms/chromium/..., starsza szóstka pod /convert/...
    sciezki = ['/forms/chromium/convert/html', '/convert/html']
    pdf, ostatni = None, 'Nie udało się połączyć z generatorem PDF.'
    for sciezka in sciezki:
        req = urllib.request.Request(GOTENBERG.rstrip('/') + sciezka, data=ciało, method='POST')
        req.add_header('Content-Type', 'multipart/form-data; boundary=' + granica)
        try:
            with urllib.request.urlopen(req, timeout=PDF_TIMEOUT) as r:
                pdf = r.read()
            break
        except urllib.error.HTTPError as e:
            ostatni = 'Gotenberg odrzucił dokument (HTTP %s).' % e.code
            if e.code == 404:
                continue                         # spróbujmy starszego adresu
            return None, ostatni
        except Exception as e:                   # sieć, timeout, brak usługi
            return None, 'Nie udało się połączyć z generatorem PDF (%s).' % type(e).__name__
    if pdf is None:
        return None, ostatni
    if not pdf.startswith(b'%PDF'):
        return None, 'Generator zwrócił coś, co nie jest PDF-em.'
    return pdf, None


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = 'SushiPlanner'
    sys_version = ''
    protocol_version = 'HTTP/1.1'

    # Jeden obiekt obsługuje całe połączenie, więc flagę trzeba zerować przy
    # każdym żądaniu — inaczej drugie zapytanie uzna, że już wyczytało treść.
    def handle_one_request(self):
        self._body_done = False
        BaseHTTPRequestHandler.handle_one_request(self)

    # ---- pomocnicze ----
    def _drain(self):
        """Wyczytuje treść żądania, jeśli nikt jej nie odczytał.

        Bez tego odpowiedź 401/403/404 zostawia bajty w gnieździe i przy
        keep-alive rozjeżdża NASTĘPNE zapytanie na tym samym połączeniu —
        przeglądarka dostaje wtedy z pozoru losowe 400.
        """
        if getattr(self, '_body_done', False):
            return
        self._body_done = True
        n = int(self.headers.get('Content-Length') or 0)
        if n <= 0:
            return
        if n > MAX_BODY:                       # śmieci nie wciągamy — zamykamy
            self.close_connection = True
            return
        left = n
        while left > 0:
            chunk = self.rfile.read(min(left, 65536))
            if not chunk:
                break
            left -= len(chunk)

    def _send(self, code, body=b'', ctype='application/json; charset=utf-8', extra=None):
        self._drain()
        if isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'same-origin')
        for k, v in (extra or []):
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def _json(self, code, obj, extra=None):
        self._send(code, json.dumps(obj, ensure_ascii=False), extra=extra)

    def _body(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n > MAX_BODY:
            return None
        raw = self.rfile.read(n) if n else b'{}'
        self._body_done = True
        try:
            return json.loads(raw or b'{}')
        except json.JSONDecodeError:
            return None

    def _user(self):
        raw = self.headers.get('Cookie')
        if not raw:
            return None
        c = SimpleCookie(raw)
        if 'sp_session' not in c:
            return None
        return read_token(c['sp_session'].value)

    def _https(self):
        return (self.headers.get('X-Forwarded-Proto', '').lower() == 'https'
                or self.headers.get('X-Forwarded-Ssl', '').lower() == 'on')

    def _cookie(self, value, days):
        parts = ['sp_session=' + value, 'Path=/', 'HttpOnly', 'SameSite=Lax',
                 'Max-Age=' + str(days * 86400)]
        if self._https():
            parts.append('Secure')
        return ('Set-Cookie', '; '.join(parts))

    def log_message(self, fmt, *args):
        sys.stderr.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), fmt % args))

    # ---- routing ----
    def do_GET(self):
        path = self.path.split('?')[0]

        if path in ('/', '/index.html'):
            try:
                with open(INDEX, 'rb') as f:
                    html = f.read()
            except FileNotFoundError:
                self._send(500, 'Brak pliku sushi-planner.html obok server.py', 'text/plain; charset=utf-8')
                return
            self._send(200, html, 'text/html; charset=utf-8',
                       [('Cache-Control', 'no-cache')])
            return

        # Ikona i manifest idą BEZ logowania: przeglądarka pobiera je, zanim ktokolwiek
        # zdąży się zalogować, a nie ma w nich niczego prócz znaku firmowego.
        if path in ('/ikona.png', '/apple-touch-icon.png',
                    '/apple-touch-icon-precomposed.png', '/favicon.ico'):
            self._send(200, base64.b64decode(IKONA_B64), 'image/png',
                       [('Cache-Control', 'max-age=604800')])
            return

        if path == '/manifest.webmanifest':
            # `display: standalone` to jest właśnie ten tryb bez paska przeglądarki,
            # dla którego aplikacja ma własny pasek nawigacji na dole ekranu.
            self._send(200, json.dumps({
                'name': 'Sushi Planner', 'short_name': 'Sushi Planner',
                'lang': 'pl', 'dir': 'ltr',
                'start_url': '/', 'scope': '/', 'display': 'standalone',
                'orientation': 'any',
                'background_color': '#F7F6F4', 'theme_color': '#BD172F',
                'icons': [
                    {'src': '/ikona.png', 'sizes': '512x512', 'type': 'image/png',
                     'purpose': 'any'},
                    {'src': '/ikona.png', 'sizes': '512x512', 'type': 'image/png',
                     'purpose': 'maskable'},
                ],
            }, ensure_ascii=False), 'application/manifest+json; charset=utf-8',
                [('Cache-Control', 'max-age=3600')])
            return

        if path == '/api/health':
            self._json(200, {'ok': True, 'time': int(time.time()),
                             'version': wersja(), 'commit': commit()})
            return

        if path == '/api/users':
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] not in MANAGERS:
                self._json(403, {'error': 'Kontami zarządza właściciel i administrator.'})
                return
            users = read_json(USERS_F(), {})
            # `active` brak w starych plikach kont znaczy „aktywne" — konta zakładane
            # przed 1.116 nie miały tego pola i nie wolno ich uznać za wyłączone.
            lista = [{'email': e, 'role': v.get('role', 'viewer'),
                       'created': v.get('created'),
                       'active': v.get('active') is not False}
                     for e, v in sorted(users.items())]
            self._json(200, {'users': lista})
            return

        if path in ('/api/update/check', '/api/update/status'):
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] not in MANAGERS:
                self._json(403, {'error': 'Aktualizuje właściciel albo administrator.'})
                return
            wsp = {'version': wersja(), 'commit': commit()}

            if path == '/api/update/status':
                self._json(200, dict(wsp, busy=update_trwa(), log=update_log()))
                return

            if update_trwa():
                self._json(200, dict(wsp, busy=True))
                return
            if not os.path.exists(UPDATE_SH):
                self._json(200, dict(wsp, ok=False, available=False,
                                     output='Nie znalazłem skryptu aktualizacji: ' + UPDATE_SH))
                return
            rc, out = polecenie(['/bin/sh', UPDATE_SH, '--check'], timeout=90)
            self._json(200, dict(wsp, ok=(rc == 0), available=('Dostępna nowa wersja' in out),
                                 output=out))
            return

        if path == '/api/me':
            u = self._user()
            if not u:
                self._json(401, {'mode': 'server', 'user': None})
            else:
                self._json(200, {'mode': 'server', 'user': u})
            return

        if path == '/api/sprzedaz/dni':
            # Pyta o to n8n przed zaciągnięciem archiwum, więc klucz w nagłówku,
            # nie ciasteczko. Sama lista dat nie mówi nic o pieniądzach.
            podany = self.headers.get('X-Token', '')
            if not hmac.compare_digest(podany, token_sprzedazy()):
                self._json(401, {'error': 'Zły klucz.'})
                return
            self._json(200, {'dni': dni_sprzedazy()})
            return

        if path == '/api/sprzedaz/eksport':
            # Stoi PRZED trasą miesiąca, bo tamta łapie po przedrostku i zażądałaby `ym`.
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] in BEZ_CEN:
                self._json(403, {'error': 'Twoje konto nie widzi cen.'})
                return
            with _lock:
                st = read_json(DATA_F(), {'rev': 0, 'data': None})
            dane = eksport_sprzedazy(st.get('data') or {})
            tresc = json.dumps(dane, ensure_ascii=False, indent=1).encode('utf-8')
            nazwa = 'sprzedaz-eksport-%s.json' % time.strftime('%Y-%m-%d')
            self._send(200, tresc, 'application/json; charset=utf-8',
                       [('Content-Disposition', 'attachment; filename="%s"' % nazwa)])
            return

        if path == '/api/zakupy/sprawdz':
            # Jedno pytanie zamiast dwóch: „czy tego dostawcę pomijamy" i „czy tę
            # fakturę już mam" mają wspólną odpowiedź — „pobierać czy nie". Pyta o to
            # n8n PRZED pobraniem faktury z KSeF, więc klucz w nagłówku, nie ciasteczko.
            podany = self.headers.get('X-Token', '')
            if not hmac.compare_digest(podany, token_sprzedazy()):
                self._json(401, {'error': 'Zły klucz.'})
                return
            q = {}
            if '?' in self.path:
                for kawalek in self.path.split('?', 1)[1].split('&'):
                    if '=' in kawalek:
                        k, w = kawalek.split('=', 1)
                        q[k] = urllib.parse.unquote(w)
            nip = (q.get('nip') or '').strip()
            if nip:
                # Sam NIP, bez faktury — do filtrowania listy metadanych z KSeF, zanim
                # w ogóle padnie pytanie o konkretny dokument.
                self._json(200, {'nip': nip, 'pomijany': nip in pomijane_nipy()})
                return
            numer = (q.get('ksef') or '').strip()
            if not numer:
                self._json(400, {'error': 'Podaj ksef=NUMER albo nip=NIP.'})
                return
            self._json(200, werdykt_faktury(numer, pomijane_nipy(), spis_faktur()))
            return

        if path == '/api/zakupy/pomijani':
            # Cała lista naraz — n8n odpytuje ją raz na przebieg i filtruje u siebie
            # setki wierszy metadanych bez setek żądań.
            podany = self.headers.get('X-Token', '')
            if not hmac.compare_digest(podany, token_sprzedazy()):
                self._json(401, {'error': 'Zły klucz.'})
                return
            lista = sorted(pomijane_nipy())
            self._json(200, {'ile': len(lista), 'nipy': lista})
            return

        if path == '/api/zakupy/znane':
            # Pyta o to n8n PRZED pobraniem faktury z KSeF, więc klucz w nagłówku,
            # nie ciasteczko. Same numery KSeF nie niosą ani grosza.
            podany = self.headers.get('X-Token', '')
            if not hmac.compare_digest(podany, token_sprzedazy()):
                self._json(401, {'error': 'Zły klucz.'})
                return
            q = {}
            if '?' in self.path:
                for kawalek in self.path.split('?', 1)[1].split('&'):
                    if '=' in kawalek:
                        k, w = kawalek.split('=', 1)
                        q[k] = urllib.parse.unquote(w)
            numer = (q.get('ksef') or '').strip()
            if numer:
                wynik = faktura_znana(numer)
                if wynik is None:
                    self._json(400, {'error': 'Pusty numer KSeF.'})
                    return
                wynik['ksef'] = numer
                self._json(200, wynik)
                return
            mies = re.compile(r'^\d{4}-\d{2}$')
            if mies.match(q.get('od', '')) and mies.match(q.get('do', '')):
                od, do = sorted([q['od'], q['do']])
                lista, biezacy = [], od
                while biezacy <= do and len(lista) < 36:
                    lista.append(biezacy)
                    r, m = int(biezacy[:4]), int(biezacy[5:]) + 1
                    if m > 12:
                        r, m = r + 1, 1
                    biezacy = '%04d-%02d' % (r, m)
                numery = znane_faktury(lista)
                self._json(200, {'od': od, 'do': do, 'ile': len(numery), 'ksef': numery})
                return
            ym = q.get('ym', '')
            if mies.match(ym):
                numery = znane_faktury([ym])
                self._json(200, {'ym': ym, 'ile': len(numery), 'ksef': numery})
                return
            self._json(400, {'error': 'Podaj ksef=NUMER albo ym=RRRR-MM, albo zakres od= i do=.'})
            return

        if path == '/api/zakupy':
            # Dokładna ścieżka, nie przedrostek. Jako `startswith` ta gałąź łapała
            # WSZYSTKO pod /api/zakupy/… i literówka albo trasa z nowszej wersji
            # dostawała 401 „Zaloguj się." zamiast 404. Automatyzacja w n8n zgłaszała
            # wtedy błąd autoryzacji do Plannera i szukało się go w kluczu, którego
            # nikt nie ruszał — a brakowało po prostu trasy.
            # Faktury zakupowe to ceny — czyta je ten sam krąg, co sprzedaż.
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] in BEZ_CEN:
                self._json(403, {'error': 'Twoje konto nie widzi cen.'})
                return
            q = {}
            if '?' in self.path:
                for kawalek in self.path.split('?', 1)[1].split('&'):
                    if '=' in kawalek:
                        k, w = kawalek.split('=', 1)
                        q[k] = w
            mies = re.compile(r'^\d{4}-\d{2}$')
            if mies.match(q.get('od', '')) and mies.match(q.get('do', '')):
                od, do = sorted([q['od'], q['do']])
                lista, biezacy = [], od
                while biezacy <= do and len(lista) < 36:
                    lista.append(biezacy)
                    r, m = int(biezacy[:4]), int(biezacy[5:]) + 1
                    if m > 12:
                        r, m = r + 1, 1
                    biezacy = '%04d-%02d' % (r, m)
                wynik = {}
                for ym in lista:
                    wynik.update(read_json(ZAKUPY_F(ym), {}) or {})
                self._json(200, {'od': od, 'do': do, 'zakupy': wynik})
                return
            ym = q.get('ym', '')
            if not mies.match(ym):
                self._json(400, {'error': 'Podaj miesiąc jako ym=RRRR-MM albo zakres od= i do=.'})
                return
            self._json(200, {'ym': ym, 'zakupy': read_json(ZAKUPY_F(ym), {}) or {}})
            return

        if path == '/api/platnosci/ustawienia':
            # Dane logowania do cudzego systemu finansowego to nie są ustawienia
            # aplikacji — ustawia je WŁAŚCICIEL i nikt poza nim, nawet administrator.
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] != 'owner':
                self._json(403, {'error': 'To może ustawić tylko właściciel.'})
                return
            cfg = cu20_config()
            # Tokena nie oddajemy ani w całości, ani w kawałku. Pole w Ustawieniach
            # odpowiada na pytanie „czy jest ustawiony", bo tylko na to można
            # odpowiedzieć, nie wynosząc klucza z serwera.
            self._json(200, {'ustawiony': bool(cfg.get('token')),
                             'firma': cfg.get('firma') or '',
                             'api': cfg.get('api') or CU20_API,
                             'zapisano': cfg.get('zapisano')})
            return

        if path == '/api/ogloszenia/ustawienia':
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] != 'owner':
                self._json(403, {'error': 'To może ustawić tylko właściciel.'})
                return
            self._json(200, ogl_stan())
            return

        if path == '/api/platnosci':
            # Zobowiązania to pieniądze, więc ta sama granica, co przy sprzedaży:
            # „pracownik" i „podgląd" ich nie widzą.
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] in BEZ_CEN:
                self._json(403, {'error': 'Twoje konto nie widzi cen.'})
                return
            cfg = cu20_config()
            if not (cfg.get('token') and cfg.get('firma')):
                # Klucza nie ma: zostaje to, co kiedyś przysłał n8n. Trasa przyjmująca
                # wysyłkę stoi dalej, więc stara droga działa do dnia, w którym
                # właściciel wpisze klucz — i ani chwili dłużej.
                self._json(200, read_json(PLATNOSCI_F(), {'czas': None}))
                return
            # Każda gałąź rozbiera sobie zapytanie sama — tu potrzebny jest jeden znacznik.
            odswiez = ('?' in self.path
                       and 'odswiez=1' in self.path.split('?', 1)[1].split('&'))
            stan, blad = cu20_stan(odswiez=odswiez)
            if blad:
                # Nieudane pytanie do CU 2.0 nie kasuje tego, co już wiemy. Stara
                # migawka z dopisanym błędem jest uczciwsza niż pusty ekran: liczby
                # są prawdziwe, tylko nie są najnowsze, i ekran to mówi.
                stary = _cu20_bufor.get('dane')
                if stary:
                    kopia = dict(stary)
                    kopia['blad'] = blad
                    self._json(200, kopia)
                    return
                self._json(200, {'czas': None, 'blad': blad})
                return
            self._json(200, stan)
            return

        if path == '/api/sprzedaz':
            # Dokładna ścieżka z tego samego powodu, co przy zakupach wyżej.
            # W sprzedaży są pieniądze, więc poziomy „pracownik" i „podgląd" jej nie dostają —
            # tak samo, jak nie dostają cen w bazie.
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] in BEZ_CEN:
                self._json(403, {'error': 'Twoje konto nie widzi cen.'})
                return
            q = {}
            if '?' in self.path:
                for kawalek in self.path.split('?', 1)[1].split('&'):
                    if '=' in kawalek:
                        k, w = kawalek.split('=', 1)
                        q[k] = w
            mies = re.compile(r'^\d{4}-\d{2}$')
            # Jeden miesiąc albo zakres. Wykresy patrzą rok wstecz i pytanie o trzynaście
            # miesięcy po jednym byłoby trzynastoma żądaniami zamiast jednego.
            if mies.match(q.get('od', '')) and mies.match(q.get('do', '')):
                od, do = sorted([q['od'], q['do']])
                lista, biezacy = [], od
                while biezacy <= do and len(lista) < 36:
                    lista.append(biezacy)
                    r, m = int(biezacy[:4]), int(biezacy[5:]) + 1
                    if m > 12:
                        r, m = r + 1, 1
                    biezacy = '%04d-%02d' % (r, m)
                wynik = {}
                for ym in lista:
                    wynik.update(read_json(SPRZEDAZ_F(ym), {}) or {})
                self._json(200, {'od': od, 'do': do, 'sprzedaz': wynik})
                return
            ym = q.get('ym', '')
            if not mies.match(ym):
                self._json(400, {'error': 'Podaj miesiąc jako ym=RRRR-MM albo zakres od= i do=.'})
                return
            self._json(200, {'ym': ym, 'sprzedaz': read_json(SPRZEDAZ_F(ym), {}) or {}})
            return

        if path == '/api/data':
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            with _lock:
                st = read_json(DATA_F(), {'rev': 0, 'data': None, 'updatedAt': None, 'updatedBy': None})
            if u['role'] in BEZ_CEN:
                st = dict(st)
                st['data'] = bez_cen(st.get('data'))
                st['limited'] = True
            self._json(200, st)
            return

        self._json(404, {'error': 'Nie znaleziono.'})

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        path = self.path.split('?')[0]

        if path == '/api/login':
            b = self._body()
            if b is None:
                self._json(400, {'error': 'Błędne dane.'})
                return
            email = str(b.get('email', '')).strip().lower()
            pw = str(b.get('password', ''))
            users = read_json(USERS_F(), {})
            u = users.get(email)
            time.sleep(0.25)                       # hamulec na zgadywanie haseł
            if not u or not check_pw(pw, u.get('pw', '')):
                self._json(401, {'error': 'Nieprawidłowy e-mail lub hasło.'})
                return
            # Dopiero PO sprawdzeniu hasła mówimy, że konto jest wyłączone. Przed nim
            # byłaby to odpowiedź na pytanie „czy ten adres u was istnieje", zadane
            # przez kogoś, kto hasła nie zna. Po nim nie zdradza już niczego, a mówi
            # wprost to, co właściciel musi usłyszeć, gdy kucharz dzwoni z pretensją.
            if u.get('active') is False:
                self._json(403, {'error': 'Konto jest nieaktywne — '
                                          'odezwij się do właściciela.'})
                return
            tok = make_token(email, u.get('role', 'viewer'))
            self._json(200, {'user': {'email': email, 'role': u.get('role', 'viewer')}},
                       extra=[self._cookie(tok, SESSION_DAYS)])
            return

        if path in ('/api/users', '/api/users/update', '/api/users/delete'):
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] not in MANAGERS:
                self._json(403, {'error': 'Kontami zarządza właściciel i administrator.'})
                return
            b = self._body()
            if b is None:
                self._json(400, {'error': 'Błędne dane.'})
                return
            email = str(b.get('email', '')).strip().lower()
            if '@' not in email:
                self._json(400, {'error': 'Podaj poprawny adres e-mail.'})
                return
            haslo = b.get('password')
            rola = b.get('role')
            if rola is not None and rola not in ROLES:
                self._json(400, {'error': 'Nieznana rola.'})
                return
            aktywne = b.get('active')
            if aktywne is not None and not isinstance(aktywne, bool):
                self._json(400, {'error': 'Pole „active" musi być prawdą albo fałszem.'})
                return

            with _lock:
                users = read_json(USERS_F(), {})

                if path == '/api/users':
                    if email in users:
                        self._json(409, {'error': 'Takie konto już istnieje.'})
                        return
                    if not haslo or len(str(haslo)) < 8:
                        self._json(400, {'error': 'Hasło musi mieć co najmniej 8 znaków.'})
                        return
                    if rola == 'owner' and u['role'] != 'owner':
                        self._json(403, {'error': 'Konto właściciela zakłada tylko właściciel.'})
                        return
                    users[email] = {'pw': hash_pw(str(haslo)), 'role': rola or 'viewer',
                                    'created': int(time.time())}
                    zapisz_uzytkownikow(users)
                    self._json(200, {'ok': True})
                    return

                if email not in users:
                    self._json(404, {'error': 'Nie ma takiego konta.'})
                    return

                if path == '/api/users/delete':
                    if email == u['email']:
                        self._json(400, {'error': 'Nie da się usunąć własnego konta.'})
                        return
                    if chroniony(u, email):
                        self._json(403, {'error': 'Konta właściciela nie da się usunąć.'})
                        return
                    if users[email].get('role') == 'owner' and ilu_wlascicieli(users, email) == 0:
                        self._json(400, {'error': 'To ostatni właściciel — musi zostać ktoś, kto zarządza kontami.'})
                        return
                    del users[email]
                    zapisz_uzytkownikow(users)
                    self._json(200, {'ok': True})
                    return

                # /api/users/update
                if haslo:
                    if len(str(haslo)) < 8:
                        self._json(400, {'error': 'Hasło musi mieć co najmniej 8 znaków.'})
                        return
                    users[email]['pw'] = hash_pw(str(haslo))
                if rola and rola != users[email].get('role'):
                    if chroniony(u, email):
                        self._json(403, {'error': 'Roli właściciela zmienić nie można.'})
                        return
                    if rola == 'owner' and u['role'] != 'owner':
                        self._json(403, {'error': 'Właściciela mianuje tylko właściciel.'})
                        return
                    if (users[email].get('role') == 'owner'
                            and ilu_wlascicieli(users, email) == 0):
                        self._json(400, {'error': 'To ostatni właściciel — nie ma komu przekazać kont.'})
                        return
                    users[email]['role'] = rola
                if aktywne is not None and aktywne != (users[email].get('active') is not False):
                    # Własnego konta nie wyłączamy: to zamknięcie drzwi od środka,
                    # po którym nie ma już jak ich otworzyć z tej strony.
                    if not aktywne and email == u['email']:
                        self._json(400, {'error': 'Nie da się wyłączyć własnego konta.'})
                        return
                    if not aktywne and chroniony(u, email):
                        self._json(403, {'error': 'Konta właściciela nie da się wyłączyć.'})
                        return
                    if (not aktywne and users[email].get('role') == 'owner'
                            and ilu_wlascicieli(users, email) == 0):
                        self._json(400, {'error': 'To ostatni właściciel — '
                                                  'musi zostać ktoś, kto zarządza kontami.'})
                        return
                    users[email]['active'] = bool(aktywne)
                zapisz_uzytkownikow(users)
            self._json(200, {'ok': True})
            return

        if path == '/api/update/run':
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] not in MANAGERS:
                self._json(403, {'error': 'Aktualizuje właściciel albo administrator.'})
                return
            ok, blad = update_start()
            if not ok:
                self._json(409 if 'trwa' in blad else 500, {'error': blad})
                return
            self._json(200, {'ok': True})
            return

        if path == '/api/pdf':
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            b = self._body()
            if b is None or not str(b.get('html', '')).strip():
                self._json(400, {'error': 'Brak dokumentu do wydrukowania albo za duży.'})
                return
            # Rozmiar strony i marginesy zna WYŁĄCZNIE serwer — z zamkniętej listy.
            # Klient podaje nazwę układu, nigdy liczby: inaczej byle żądanie mogłoby
            # kazać Gotenbergowi rysować dowolny format, a marginesy zaczęłyby się
            # liczyć w dwóch miejscach naraz.
            opcje = dict(UKLADY_STRON.get(str(b.get('strona') or 'a4'), UKLADY_STRON['a4']))
            opcje['preferCssPageSize'] = 'false'
            opcje['printBackground'] = 'true'
            if b.get('landscape'):
                opcje['landscape'] = 'true'
            pdf, blad = html_to_pdf(str(b['html']), b.get('footer'), opcje)
            if blad:
                self._json(502, {'error': blad})
                return
            nazwa = ''.join(c for c in str(b.get('name', 'wydruk'))
                            if c.isalnum() or c in '-_') or 'wydruk'
            self._send(200, pdf, 'application/pdf',
                       [('Content-Disposition', 'attachment; filename="%s.pdf"' % nazwa)])
            return

        # Etykiety mają być OSOBNYMI plikami, nie jednym dokumentem z wieloma
        # stronami: drukarka etykiet dostaje jeden plik na wzór, a nie stos do
        # rozcinania. Przeglądarka nie pobierze kilkunastu plików naraz bez
        # pytania użytkownika o zgodę przy każdym, więc pakujemy je tutaj w ZIP.
        if path == '/api/pdf/zip':
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            b = self._body()
            pliki = (b or {}).get('files')
            if not isinstance(pliki, list) or not pliki:
                self._json(400, {'error': 'Brak dokumentów do wydrukowania.'})
                return
            if len(pliki) > MAX_PDF_W_PACZCE:
                self._json(400, {'error': 'Za dużo dokumentów naraz (limit %d).'
                                          % MAX_PDF_W_PACZCE})
                return
            opcje = dict(UKLADY_STRON.get(str(b.get('strona') or 'a4'), UKLADY_STRON['a4']))
            opcje['preferCssPageSize'] = 'false'
            opcje['printBackground'] = 'true'
            buf = io.BytesIO()
            uzyte = set()
            with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
                for i, f in enumerate(pliki):
                    html = str((f or {}).get('html') or '')
                    if not html.strip():
                        self._json(400, {'error': 'Pusty dokument w paczce.'})
                        return
                    pdf, blad = html_to_pdf(html, None, opcje)
                    if blad:
                        self._json(502, {'error': blad})
                        return
                    nazwa = nazwa_w_paczce((f or {}).get('name'), i, uzyte)
                    z.writestr(nazwa, pdf)
            paczka = ''.join(c for c in str(b.get('name', 'etykiety'))
                             if c.isalnum() or c in '-_') or 'etykiety'
            self._send(200, buf.getvalue(), 'application/zip',
                       [('Content-Disposition', 'attachment; filename="%s.zip"' % paczka)])
            return

        if path == '/api/sprzedaz/dopasuj':
            # Tę klika człowiek w przeglądarce, więc ciasteczko sesji, a nie klucz n8n:
            # to nie jest przyjmowanie danych z zewnątrz, tylko naprawa własnych.
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] in BEZ_CEN:
                self._json(403, {'error': 'Twoje konto nie widzi cen.'})
                return
            with _lock:
                st = read_json(DATA_F(), {'rev': 0, 'data': None})
                if not isinstance(st.get('data'), dict):
                    self._json(409, {'error': 'Baza jest pusta.'})
                    return
                # Jak przy przyjmowaniu: bazy nie ruszamy, więc `rev` stoi w miejscu.
                wynik = dopasuj_sprzedaz(st['data'])
            self._json(200, wynik)
            return

        if path == '/api/zakupy':
            # Wysyła to n8n po pobraniu faktur z KSeF — nagłówek z kluczem, nie ciasteczko.
            # Ten sam klucz, co przy sprzedaży: to ta sama automatyzacja i ten sam lokal.
            podany = self.headers.get('X-Token', '')
            if not hmac.compare_digest(podany, token_sprzedazy()):
                self._json(401, {'error': 'Zły klucz.'})
                return
            b = self._body()
            if b is None:
                self._json(400, {'error': 'Błędne dane.'})
                return
            with _lock:
                st = read_json(DATA_F(), {'rev': 0, 'data': None})
                if not isinstance(st.get('data'), dict):
                    self._json(409, {'error': 'Baza jest pusta.'})
                    return
                # Bazy nie ruszamy — czytamy ją tylko po listę pomijanych dostawców,
                # więc `rev` stoi w miejscu i otwarte karty nic nie tracą.
                wynik, blad = przyjmij_zakupy(st['data'], b.get('zakupy'))
                if blad:
                    self._json(400, {'error': blad})
                    return
            self._json(200, wynik)
            return

        if path == '/api/zakupy/sprawdz':
            # Wariant zbiorczy. KSeF oddaje metadane całego miesiąca jednym zapytaniem,
            # więc i my odpowiadamy o całej liście naraz: przy trzystu fakturach to
            # jedno żądanie zamiast trzystu, a pliki miesięczne czytamy raz.
            podany = self.headers.get('X-Token', '')
            if not hmac.compare_digest(podany, token_sprzedazy()):
                self._json(401, {'error': 'Zły klucz.'})
                return
            b = self._body()
            if b is None:
                self._json(400, {'error': 'Błędne dane.'})
                return
            numery = b.get('ksef')
            if not isinstance(numery, list):
                self._json(400, {'error': 'Oczekiwano listy numerów w polu "ksef".'})
                return
            if len(numery) > 5000:
                self._json(400, {'error': 'Za dużo numerów naraz — najwyżej 5000.'})
                return
            pomijani, spis = pomijane_nipy(), spis_faktur()
            wyniki = [werdykt_faktury(x, pomijani, spis) for x in numery]
            self._json(200, {
                'ile': len(wyniki),
                'doPobrania': [w['ksef'] for w in wyniki if w['pobierac']],
                'pomijanych': sum(1 for w in wyniki if w['pomijany']),
                'znanych': sum(1 for w in wyniki if w['jest']),
                'bledne': [w['ksef'] for w in wyniki if not w['nip']],
                'wyniki': wyniki})
            return

        if path == '/api/zakupy/paczka':
            # Paczkę wgrywa CZŁOWIEK z przeglądarki, więc ciasteczko i rola zarządu —
            # inaczej niż przy `/api/zakupy`, gdzie puka n8n z kluczem w nagłówku.
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] not in MANAGERS:
                self._json(403, {'error': 'To robi właściciel albo administrator.'})
                return
            b = self._body()
            if b is None:
                self._json(400, {'error': 'Błędne dane.'})
                return
            czesci = b.get('czesci')
            if not isinstance(czesci, list) or not czesci:
                self._json(400, {'error': 'Nie ma żadnego pliku paczki.'})
                return
            try:
                # Kolejność części ma znaczenie: to kawałki JEDNEGO strumienia. Sortujemy
                # po nazwie, bo tak właśnie n8n je numeruje (cz01, cz02, …).
                posortowane = sorted(czesci, key=lambda c: str(c.get('nazwa') or ''))
                sklejone = b''.join(base64.b64decode(c.get('b64') or '') for c in posortowane)
            except Exception:
                self._json(400, {'error': 'Nie udało się odczytać przesłanych plików.'})
                return
            if not sklejone:
                self._json(400, {'error': 'Przesłane pliki są puste.'})
                return
            try:
                if b.get('klucz'):
                    sklejone = odszyfruj_bajty(sklejone, b.get('klucz'))
                wiersze, bez_numeru = wiersze_z_paczki(sklejone)
            except ValueError as e:
                self._json(400, {'error': str(e)})
                return
            except Exception as e:
                self._json(400, {'error': 'To nie wygląda na paczkę z KSeF: %s' % e})
                return
            with _lock:
                st = read_json(DATA_F(), {'rev': 0, 'data': None})
                if not isinstance(st.get('data'), dict):
                    self._json(409, {'error': 'Baza jest pusta.'})
                    return
                wynik, blad = przyjmij_zakupy(st['data'], wiersze)
            if blad:
                self._json(400, {'error': blad})
                return
            wynik['pozycji'] = len(wiersze)
            wynik['bezNumeru'] = bez_numeru
            self._json(200, wynik)
            return

        if path == '/api/zakupy/sprzataj':
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] not in MANAGERS:
                self._json(403, {'error': 'To robi właściciel albo administrator.'})
                return
            b = self._body() or {}
            nip = str(b.get('nip') or '').strip()
            if not (len(nip) == 10 and nip.isdigit()):
                self._json(400, {'error': 'Podaj NIP dostawcy.'})
                return
            with _lock:
                ile = sprzataj_zakupy(nip)
            self._json(200, {'usuniete': ile})
            return

        if path == '/api/listy':
            # Wąska trasa, na wzór POST /api/shift: zmienia WYŁĄCZNIE pole `zrobione`
            # jednej pozycji jednej listy. Istnieje dlatego, że kucharz ma odhaczać
            # zakupy w sklepie, a nie ma — i mieć nie powinien — prawa zapisu całej
            # bazy: jednym PUT-em nadpisałby cenniki, receptury i grafik.
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] == 'viewer':
                self._json(403, {'error': 'Twoje konto niczego nie zmienia.'})
                return
            b = self._body()
            if not isinstance(b, dict):
                self._json(400, {'error': 'Błędne dane.'})
                return
            id_listy = str(b.get('lista') or '')
            id_poz = str(b.get('pozycja') or '')
            if not id_listy or not id_poz:
                self._json(400, {'error': 'Podaj listę i pozycję.'})
                return
            zrobione = bool(b.get('zrobione'))
            with _lock:
                stan = read_json(DATA_F(), None)
                if not isinstance(stan, dict) or not isinstance(stan.get('data'), dict):
                    self._json(409, {'error': 'Baza nie jest jeszcze gotowa.'})
                    return
                dane = stan['data']
                listy = dane.get('listyZakupow')
                lista = None
                if isinstance(listy, list):
                    for l in listy:
                        if isinstance(l, dict) and l.get('id') == id_listy:
                            lista = l
                            break
                if lista is None:
                    self._json(404, {'error': 'Nie ma takiej listy.'})
                    return
                # Kto może tę listę ruszać: zarząd zawsze, reszta tylko wtedy, gdy
                # lista jest jej przypisana albo z nią współdzielona. Osobę dochodzimy
                # po adresie konta, bo tylko ten niesie sesja.
                if u['role'] not in MANAGERS:
                    moj = None
                    for o in (dane.get('staff') or []):
                        if isinstance(o, dict) and str(o.get('email') or '').lower() \
                                == u['email'].lower():
                            moj = o.get('id')
                            break
                    udo = lista.get('udostepniona') or []
                    if not moj or (lista.get('osoba') != moj and moj not in udo):
                        self._json(403, {'error': 'Ta lista nie jest dla Ciebie.'})
                        return
                if lista.get('zamknieta'):
                    self._json(409, {'error': 'Lista jest zamknięta.'})
                    return
                poz = None
                for x in (lista.get('pozycje') or []):
                    if isinstance(x, dict) and x.get('id') == id_poz:
                        poz = x
                        break
                if poz is None:
                    self._json(404, {'error': 'Nie ma takiej pozycji.'})
                    return
                # I tyle. Ani nazwy, ani ceny, ani ilości — jedno pole.
                poz['zrobione'] = zrobione
                lista['zmieniona'] = time.strftime('%Y-%m-%dT%H:%M:%S')
                stan['rev'] = int(stan.get('rev') or 0) + 1
                stan['updatedAt'] = int(time.time())
                stan['updatedBy'] = u['email']
                write_json_atomic(DATA_F(), stan)
            self._json(200, {'lista': id_listy, 'pozycja': id_poz,
                             'zrobione': zrobione, 'rev': stan['rev']})
            return

        if path == '/api/platnosci/ustawienia':
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] != 'owner':
                self._json(403, {'error': 'To może ustawić tylko właściciel.'})
                return
            b = self._body()
            if not isinstance(b, dict):
                self._json(400, {'error': 'Błędne dane.'})
                return
            firma = str(b.get('firma') or '').strip()[:80]
            api = str(b.get('api') or '').strip()[:200] or CU20_API
            if not api.startswith('https://') and not api.startswith('http://localhost'):
                # Klucz do finansów nie jedzie nieszyfrowanym połączeniem. Wyjątek
                # dla localhosta, bo tam chodzi wersja deweloperska CU 2.0.
                self._json(400, {'error': 'Adres API musi zaczynać się od https://.'})
                return
            # Puste pole tokena = „nie zmieniam", nie „kasuję". Inaczej każda zmiana
            # id firmy kasowałaby klucz, bo pole tokena jest zawsze puste: nigdy
            # nie dostaje wartości z serwera, więc nie ma czego w nim zostawić.
            token = b.get('token')
            token = str(token).strip() if token else None
            if token == '':
                token = None
            if b.get('zapomnij'):
                write_secret_json(CU20_F(), {})
                _cu20_bufor['czas'] = 0
                _cu20_bufor['dane'] = None
                self._json(200, {'ustawiony': False, 'firma': '', 'api': CU20_API})
                return
            cfg = cu20_zapisz_config(token=token, firma=firma or None, api=api)
            cfg['zapisano'] = int(time.time())
            write_secret_json(CU20_F(), cfg)
            # Zapisujemy i od razu pytamy CU 2.0, czy to w ogóle działa. Ustawienia,
            # które milczą do następnego wejścia na ekran faktur, każą szukać błędu
            # w miejscu, w którym go nie ma.
            statusy, blad = cu20_statusy(cfg)
            self._json(200, {'ustawiony': bool(cfg.get('token')),
                             'firma': cfg.get('firma') or '',
                             'api': cfg.get('api') or CU20_API,
                             'zapisano': cfg.get('zapisano'),
                             'dziala': not blad,
                             'statusy': statusy or [],
                             'blad': blad})
            return

        if path in ('/api/ogloszenia/ustawienia', '/api/ogloszenia/proba'):
            # Ta karta decyduje, co firma publikuje w internecie, więc — jak klucz
            # do CU 2.0 — należy do właściciela.
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] != 'owner':
                self._json(403, {'error': 'To może ustawić tylko właściciel.'})
                return
            if path == '/api/ogloszenia/proba':
                # `proba: true` mówi odbiorcy, żeby niczego nie publikował.
                blad = ogl_wyslij({'zdarzenie': 'automat-zaladowany', 'proba': True,
                                   'id': 'proba', 'data': time.strftime('%Y-%m-%d'),
                                   'czas': int(time.time()),
                                   'automat': {'id': 'proba', 'nazwa': 'Próba', 'adres': ''}})
                self._json(200, dict(ogl_stan(), dziala=not blad, blad=blad))
                return
            b = self._body()
            if not isinstance(b, dict):
                self._json(400, {'error': 'Błędne dane.'})
                return
            url = str(b.get('url') or '').strip()[:500]
            if url and not url.startswith('https://') and not url.startswith('http://localhost'):
                self._json(400, {'error': 'Adres musi zaczynać się od https://.'})
                return
            if b.get('wlaczone') and not url:
                self._json(400, {'error': 'Podaj adres, pod który mają iść powiadomienia.'})
                return
            write_secret_json(OGL_USTAW_F(), {'url': url, 'wlaczone': bool(b.get('wlaczone'))})
            self._json(200, ogl_stan())
            return

        if path == '/api/platnosci/sprawdz':
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] != 'owner':
                self._json(403, {'error': 'To może sprawdzić tylko właściciel.'})
                return
            statusy, blad = cu20_statusy()
            self._json(200, {'dziala': not blad, 'statusy': statusy or [], 'blad': blad})
            return

        if path == '/api/platnosci/status':
            # Zmiana statusu zmienia CUDZY rejestr finansowy, więc granica jest ta sama,
            # co przy zapisie bazy: właściciel i administrator.
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] not in ('owner', 'admin'):
                self._json(403, {'error': 'Twoje konto nie zmienia statusów faktur.'})
                return
            b = self._body()
            if not isinstance(b, dict):
                self._json(400, {'error': 'Błędne dane.'})
                return
            doc_id = str(b.get('id') or '').strip()
            status = str(b.get('status') or '').strip()
            if not doc_id or not status:
                self._json(400, {'error': 'Podaj fakturę i status.'})
                return
            wynik, blad = cu20_zmien_status(doc_id, status)
            if blad:
                self._json(400, {'error': blad})
                return
            self._json(200, wynik)
            return

        if path == '/api/platnosci':
            # Ten sam klucz, co sprzedaż i zakupy: to ten sam n8n i ten sam rodzaj ruchu.
            # Trasa ZOSTAJE mimo przejścia na rozmowę wprost: dopóki właściciel nie
            # wpisze klucza, to jedyne źródło liczb na kafelku, a wyłączona integracja
            # n8n nie powinna przestawać działać przez cudzą zmianę w aplikacji.
            podany = self.headers.get('X-Token', '')
            if not hmac.compare_digest(podany, token_sprzedazy()):
                self._json(401, {'error': 'Zły klucz.'})
                return
            b = self._body()
            wynik, blad = przyjmij_platnosci(b)
            if blad:
                self._json(400, {'error': blad})
                return
            self._json(200, wynik)
            return

        if path == '/api/sprzedaz':
            # Wysyła to n8n, nie przeglądarka — więc nagłówek z kluczem, nie ciasteczko.
            podany = self.headers.get('X-Token', '')
            if not hmac.compare_digest(podany, token_sprzedazy()):
                self._json(401, {'error': 'Zły klucz.'})
                return
            b = self._body()
            if b is None:
                self._json(400, {'error': 'Błędne dane.'})
                return
            with _lock:
                st = read_json(DATA_F(), {'rev': 0, 'data': None})
                if not isinstance(st.get('data'), dict):
                    self._json(409, {'error': 'Baza jest pusta.'})
                    return
                # Sprzedaż NIE rusza bazy — czytamy ją tylko po to, żeby rozpoznać automat
                # i zestaw. Dlatego `rev` nie idzie do przodu i otwarte karty nic nie tracą.
                wynik, blad = przyjmij_sprzedaz(st['data'], b.get('sprzedaz'))
                if blad:
                    self._json(400, {'error': blad})
                    return
            self._json(200, wynik)
            return

        if path == '/api/zdarzenie':
            # Druga wąska trasa zapisu, obok /api/shift i z tego samego powodu:
            # rejestruje kierowca i osoba pakująca, czyli konta, które nie zapisują bazy.
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] == 'viewer':
                self._json(403, {'error': 'Twoje konto ma tylko podgląd.'})
                return
            b = self._body()
            if b is None:
                self._json(400, {'error': 'Błędne dane.'})
                return
            with _lock:
                st = read_json(DATA_F(), {'rev': 0, 'data': None})
                if not isinstance(st.get('data'), dict):
                    self._json(409, {'error': 'Baza jest pusta — najpierw otwórz aplikację jako menedżer.'})
                    return
                blad = zmien_zdarzenie(st['data'], u, b)
                if blad:
                    self._json(400, {'error': blad})
                    return
                backup_data()
                nowy = {'rev': st.get('rev', 0) + 1, 'data': st['data'],
                        'updatedAt': int(time.time()), 'updatedBy': u['email']}
                write_json_atomic(DATA_F(), nowy)
            # Dopiero po zapisie i poza zamkiem: kierowca nie czeka na cudzy serwer.
            if b.get('rodzaj') == 'automat' and b.get('on'):
                try:
                    ogl_zglos(str(b.get('date')), str(b.get('machine')))
                except Exception as e:
                    print('Ogłoszenie o automacie nie ruszyło: %s' % e, file=sys.stderr)
            self._json(200, {'rev': nowy['rev'],
                             'zdarzenia': nowy['data'].get('zdarzenia', {}),
                             'staff': nowy['data'].get('staff', [])})
            return

        if path == '/api/shift':
            # Jedyna droga zapisu dla roli `staff`. Celowo wąska: bierze dzień,
            # zmianę i „chcę / nie chcę", a tożsamość czyta z ciasteczka — nie da się
            # przez nią zapisać kogoś innego ani ruszyć czegokolwiek poza grafikiem.
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if u['role'] == 'viewer':
                self._json(403, {'error': 'Twoje konto ma tylko podgląd.'})
                return
            b = self._body()
            if b is None:
                self._json(400, {'error': 'Błędne dane.'})
                return
            # Granica biegnie po tym, KOGO wpis dotyczy, a nie jak nazywa się operacja:
            # swój wpis — także na kilka dni naraz — rusza każdy, cudzy tylko właściciel
            # i administrator. Brak uprawnienia to odmowa dostępu, nie błędne dane:
            # przeglądarka ma to odróżnić, a i w logu 403 czyta się inaczej niż 400.
            if b.get('person') and not moze_grafik(u):
                self._json(403, {'error': 'Nie masz uprawnienia do układania grafiku.'})
                return
            with _lock:
                st = read_json(DATA_F(), {'rev': 0, 'data': None})
                if not isinstance(st.get('data'), dict):
                    self._json(409, {'error': 'Baza jest pusta — najpierw otwórz aplikację jako menedżer.'})
                    return
                wynik = {'zrobione': [], 'pominiete': []}
                blad = zmien_grafik(st['data'], u, b, wynik)
                if blad:
                    self._json(400, {'error': blad})
                    return
                backup_data()
                nowy = {'rev': st.get('rev', 0) + 1, 'data': st['data'],
                        'updatedAt': int(time.time()), 'updatedBy': u['email']}
                write_json_atomic(DATA_F(), nowy)
            self._json(200, {'rev': nowy['rev'],
                             'signups': nowy['data'].get('signups', {}),
                             'staff': nowy['data'].get('staff', []),
                             'zrobione': wynik['zrobione'],
                             'pominiete': wynik['pominiete']})
            return

        if path == '/api/logout':
            self._json(200, {'ok': True}, extra=[self._cookie('', 0)])
            return

        self._json(404, {'error': 'Nie znaleziono.'})

    def do_PUT(self):
        path = self.path.split('?')[0]

        if path == '/api/data':
            u = self._user()
            if not u:
                self._json(401, {'error': 'Zaloguj się.'})
                return
            if not moze_edytowac(u):
                self._json(403, {'error': 'Twoje konto ma tylko podgląd.'})
                return
            b = self._body()
            if b is None or 'data' not in b:
                self._json(400, {'error': 'Błędne dane albo plik za duży.'})
                return
            with _lock:
                st = read_json(DATA_F(), {'rev': 0, 'data': None})
                cur = st.get('rev', 0)
                sent = b.get('rev', 0)
                if st.get('data') is not None and sent != cur:
                    self._json(409, {'error': 'Ktoś inny zapisał zmiany w międzyczasie.',
                                     'rev': cur, 'updatedBy': st.get('updatedBy'),
                                     'updatedAt': st.get('updatedAt')})
                    return
                nowe = b['data']
                backup_data()
                new = {'rev': cur + 1, 'data': nowe,
                       'updatedAt': int(time.time()), 'updatedBy': u['email']}
                write_json_atomic(DATA_F(), new)
            self._json(200, {'rev': new['rev'], 'updatedAt': new['updatedAt'],
                             'updatedBy': new['updatedBy']})
            return

        self._json(404, {'error': 'Nie znaleziono.'})


# --------------------------------------------------------------------------
# grafik zmian
# --------------------------------------------------------------------------
# Pola, które w ogóle wychodzą na konto pracownika. Reszta bazy — ceny zakupu,
# receptury, marże, faktury — nie ma z grafikiem nic wspólnego i nie ma powodu
# opuszczać serwera tylko dlatego, że ktoś dostał dostęp do zapisów na zmiany.
# Pola, w których siedzą pieniądze. Wszystko inne — gramatury, receptury, układ szafek,
# plan tygodnia — poziomom 3 i 4 jest potrzebne do pracy.
POLA_CEN = {
    'ingredients': ('packPrice',),
    'items': ('prices', 'vats', 'sheetNet', 'sheetFc'),
    # Ceny i stawki Too Good To Go to też pieniądze: cena paczki, opłata za opakowanie
    # i prowizja, od której liczy się, ile z paczki zostaje. Kucharzowi niepotrzebne.
    'sets': ('prices', 'vats', 'sheetFc', 'tggCena', 'tggOpak',
             'tggProwizja', 'tggProwizjaMin'),
}


def bez_cen(data):
    """Baza dla poziomów „pracownik" i „podgląd": wszystko oprócz pieniędzy.

    Kucharz przy blacie potrzebuje gramatur, kolejności składników i tego, ile czego
    zejdzie danego dnia. Nie potrzebuje wiedzieć, ile kosztuje kilogram łososia — a od
    tej wiedzy do rozmowy o marżach na zapleczu jest jeden krok.

    Ceny nie są tu CHOWANE w interfejsie, tylko wycinane po stronie serwera: nawet
    z konsolą przeglądarki nie da się do nich dojść, bo ich tam po prostu nie ma.
    Historia cen znika w całości — to sama tabela pieniędzy."""
    if not isinstance(data, dict):
        return data
    out = dict(data)
    for kolekcja, pola in POLA_CEN.items():
        lista = out.get(kolekcja)
        if not isinstance(lista, list):
            continue
        out[kolekcja] = [
            {k: v for k, v in poz.items() if k not in pola} if isinstance(poz, dict) else poz
            for poz in lista
        ]
    out['history'] = []
    # Pozycje list zakupów niosą WŁASNE ceny — przepisane z faktur, a nie wzięte
    # ze składnika. Gdyby nie wyciąć także ich, kucharz zobaczyłby na liście
    # dokładnie te liczby, które aplikacja chowa przed nim wszędzie indziej.
    # Sama lista zostaje: to po nią idzie do sklepu.
    listy = out.get('listyZakupow')
    if isinstance(listy, list):
        czyste = []
        for l in listy:
            if not isinstance(l, dict):
                continue
            kopia = dict(l)
            kopia['pozycje'] = [
                {k: v for k, v in poz.items() if k not in ('cena', 'vat')}
                if isinstance(poz, dict) else poz
                for poz in (l.get('pozycje') or [])
            ]
            czyste.append(kopia)
        out['listyZakupow'] = czyste
    ust = dict(out.get('settings') or {})
    for k in ('targetFc', 'alertFc', 'vats'):
        ust.pop(k, None)
    out['settings'] = ust
    return out


DNI_KOD = ('pn', 'wt', 'sr', 'cz', 'pt', 'so', 'nd')


def _iso_tydzien(dzien):
    """„2026-W33" — ten sam numer, który liczy przeglądarka. `isocalendar()`
    trzyma się ISO-8601, więc przełom roku wychodzi tak samo po obu stronach."""
    rok, nr, _ = datetime.date.fromisoformat(dzien).isocalendar()
    return '%04d-W%02d' % (rok, nr)


def _zmiany_dnia(data, dzien):
    """Zmiany obowiązujące tego dnia — z nadpisania tygodnia, a jak go nie ma,
    z szablonu. Ta sama reguła co w przeglądarce, tylko po stronie serwera."""
    nad = (data.get('shiftWeeks') or {}).get(_iso_tydzien(dzien))
    zrodlo = nad if isinstance(nad, dict) else (data.get('shiftTpl') or {})
    dzien_tyg = DNI_KOD[datetime.date.fromisoformat(dzien).weekday()]
    return [z for z in (zrodlo.get(dzien_tyg) or []) if isinstance(z, dict) and z.get('id')]


def _zmiana_dnia(data, dzien, sid):
    """Zmiana o danym id obowiązująca TEGO dnia. Nie wystarczy sprawdzić, czy takie id
    gdziekolwiek istnieje: zmiana skasowana z wtorku nie może przyjmować zapisów
    na wtorek."""
    for zm in _zmiany_dnia(data, dzien):
        if str(zm.get('id')) == sid:
            return zm
    return None


def _osoba_dla(data, email):
    """Kartoteka pracownika po e-mailu; zakłada wpis przy pierwszym zgłoszeniu,
    żeby menedżer nie musiał dublować każdego konta ręcznie."""
    data.setdefault('staff', [])
    for o in data['staff']:
        if str(o.get('email') or '').lower() == email.lower():
            return o
    o = {'id': 'os-%s' % secrets.token_hex(4), 'name': email.split('@')[0],
         'email': email, 'archived': False}
    data['staff'].append(o)
    return o


MAX_ZAPISOW = 20000


OPERACJE = ('self', 'set', 'batch')


def _wpis(data, dzien, zmiana, os_id, chce):
    """Wpisuje albo wypisuje jedną osobę z jednej zmiany.

    Zwraca True, gdy się udało. Jedyny powód niepowodzenia to brak miejsca —
    kto pierwszy, ten stoi, a gdy komplet, trzeba się z kimś dogadać."""
    klucz = '%s|%s' % (dzien, zmiana['id'])
    osoby = list((data['signups'].get(klucz) or {}).get('osoby') or [])
    if chce:
        if os_id not in osoby:
            if len(osoby) >= int(zmiana.get('slots') or 0):
                return False
            osoby.append(os_id)
    else:
        osoby = [x for x in osoby if x != os_id]
    if osoby:
        data['signups'][klucz] = {'osoby': osoby}
    else:
        data['signups'].pop(klucz, None)
    return True


def _kogo(data, u, b):
    """Kogo dotyczy operacja. Zwraca (błąd, osoba).

    W grafiku może stać wyłącznie ktoś, kto ma konto w aplikacji — nie ma osobnej
    listy nazwisk do utrzymywania i nie da się wpisać człowieka, który nigdy się nie
    zaloguje, więc i tak nie zobaczy, że ma przyjść."""
    wskazany = b.get('person')
    if not wskazany:
        return None, _osoba_dla(data, u['email'])
    if isinstance(wskazany, dict) and wskazany.get('email'):
        mail = str(wskazany['email']).strip().lower()
        if mail not in read_json(USERS_F(), {}):
            return 'Ta osoba nie ma konta w aplikacji.', None
        return None, _osoba_dla(data, mail)
    osoba = next((o for o in data['staff'] if o.get('id') == str(wskazany)), None)
    if osoba is None:
        return 'Nie ma takiej osoby na liście.', None
    return None, osoba


def dni_sprzedazy():
    """Dni, w których mamy już choć jedną sprzedaż.

    Import z archiwum i import z maili opisują tę samą rzeczywistość, ale innym kluczem —
    ten sam zakup wjechałby z obu źródeł jako dwie sprzedaże. Klucz po `Message-ID` tego
    nie złapie, bo nie ma wspólnego identyfikatora. Dlatego granicę stawiamy na dniach:
    dzień, który zna już aplikacja, archiwum pomija w całości. Dzień połowicznie
    zaimportowany zostaje więc niepełny — ale niepełny widać, a podwojony nie.
    """
    dni = set()
    if not os.path.isdir(DATA_DIR):
        return []
    for nazwa in sorted(os.listdir(DATA_DIR)):
        if not (nazwa.startswith('sprzedaz-') and nazwa.endswith('.json')):
            continue
        for w in (read_json(os.path.join(DATA_DIR, nazwa), {}) or {}).values():
            if isinstance(w, dict) and w.get('czas'):
                dni.add(time.strftime('%Y-%m-%d', time.localtime(w['czas'])))
    return sorted(dni)


def eksport_sprzedazy(data):
    """Wszystkie miesiące sprzedaży w jednym pliku, razem z kluczem do ich odczytania.

    Sama sprzedaż to numery seryjne i identyfikatory — bez listy automatów i układu
    szafek nie da się z niej nic wyczytać. Dlatego eksport niesie i jedno, i drugie:
    plik ma się tłumaczyć sam, także za rok i na cudzym komputerze.

    Automaty wypisujemy WSZYSTKIE, także archiwalne. Eksport służy do dochodzenia,
    co się stało; automat schowany po drodze jest wtedy najciekawszy.
    """
    mies = {}
    if os.path.isdir(DATA_DIR):
        for nazwa in sorted(os.listdir(DATA_DIR)):
            if nazwa.startswith('sprzedaz-') and nazwa.endswith('.json'):
                mies[nazwa[9:-5]] = read_json(os.path.join(DATA_DIR, nazwa), {}) or {}
    pole = lambda o, klucze: dict((k, o.get(k)) for k in klucze)
    return {
        'pobrano': int(time.time()),
        'wersja': wersja(),
        'automaty': [pole(m, ('id', 'code', 'name', 'addr', 'serial', 'archived'))
                     for m in (data.get('machines') or [])],
        'szafki': ((data.get('vending') or {}).get('layout') or {}),
        'zestawy': [pole(z, ('id', 'name', 'archived')) for z in (data.get('sets') or [])],
        'sprzedaz': mies,
    }


def dopasuj_sprzedaz(data):
    """Przypisuje automat i zestaw tym sprzedażom, którym się to nie udało przy przyjęciu.

    Numer seryjny bywa wpisany do automatu PÓŹNIEJ, niż przyszła pierwsza sprzedaż.
    Wtedy pieniądze leżą w koszyku „Nierozpoznane" i nie ma powodu, żeby zostały tam
    na zawsze — brakowało tylko jednej informacji, a teraz jest.

    Paczka z kanału TGG nie ma automatu z definicji — przy niej wystarcza sam zestaw,
    rozwiązany po nazwie albo przez alias wskazany w karcie „Nierozpoznane".

    **Rusza wyłącznie wpisy z polem `nieznane`.** Sprzedaż raz przypisana jest przypisana
    do NASZEGO identyfikatora automatu i zostaje przy nim — numer seryjny służy tylko do
    rozpoznania w chwili przyjęcia. Nie ma gwarancji, że operator nie zmieni sposobu
    wysyłania maili ani samych numerów; gdyby przypisanie szło za numerem przy każdym
    kliknięciu, taka zmiana po ich stronie przepisywałaby nam historię wstecz przez
    zamknięte miesiące. Pomyłkę w numerze prostuje się więc **zanim** sprzedaż zostanie
    przypisana, nie po.

    Z tego samego powodu zamrożony jest zestaw: uzupełniamy go tylko wtedy, gdy wpis go
    nie ma. Układ szafek zmienia się w czasie i sprzedaż sprzed miesiąca musi zostać
    przy zestawie, który wtedy w tej szafce stał.

    Do wpisu, którego dalej nie umiemy przypisać, nie dopisujemy śladu po próbie:
    ma wyglądać dokładnie tak samo jak przed kliknięciem.
    """
    wynik = {'sprawdzone': 0, 'przypisane': 0, 'zostalo': 0, 'miesiace': []}
    if not os.path.isdir(DATA_DIR):
        return wynik
    szafki = ((data.get('vending') or {}).get('layout') or {})
    for nazwa in sorted(os.listdir(DATA_DIR)):
        if not (nazwa.startswith('sprzedaz-') and nazwa.endswith('.json')):
            continue
        sciezka = os.path.join(DATA_DIR, nazwa)
        plik = read_json(sciezka, {}) or {}
        zmiana = 0
        for w in plik.values():
            if not isinstance(w, dict) or 'nieznane' not in w:
                continue
            wynik['sprawdzone'] += 1
            # Paczka z innego kanału (TGG) nie ma numeru seryjnego ani szafki i nigdy mieć
            # nie będzie — wymaganie automatu zostawiłoby cały kanał w „Nierozpoznanych"
            # na zawsze, choć brakuje w nim wyłącznie zestawu. Ta sama reguła, co przy
            # przyjęciu: automatu szukamy tylko tam, gdzie kanał jest pusty.
            kanal = w.get('kanal')
            maszyna = None if kanal else _maszyna_po_numerze(data, w.get('serial'))
            # Nazwa przed układem szafek — tak samo jak przy przyjęciu. Dzięki temu
            # wskazanie aliasu i kliknięcie „Dopasuj ponownie" naprawia całą historię
            # tej nazwy naraz, a nie tylko sprzedaże, które akurat trafiły w swoją szafkę.
            zid = (w.get('zestaw') or _zestaw_po_nazwie(data, w.get('nazwa'))
                   or szafki.get(str(w.get('szafka'))))
            if not (zid and (maszyna or kanal)):
                wynik['zostalo'] += 1
                continue
            if maszyna:
                w['maszyna'] = maszyna.get('id')
            w['zestaw'] = zid
            # Kwoty uzupełniamy tylko tam, gdzie jej nie ma — raz zapisana kwota
            # z automatu jest odczytem i nie wolno jej nadpisać cennikiem. W TGG cennika
            # nie ma w ogóle (ten sam zestaw idzie raz za 10 zł, raz za 30), więc kwota
            # zostaje taka, jaką podał raport, nawet gdyby była pusta.
            if not w.get('kwota') and not kanal:
                z_cennika = cennik_zestawu(data, zid)
                if z_cennika:
                    w['kwota'] = z_cennika
                    w['zCennika'] = True
            del w['nieznane']
            zmiana += 1
        if zmiana:
            write_json_atomic(sciezka, plik)
            wynik['przypisane'] += zmiana
            wynik['miesiace'].append(nazwa[9:-5])
    return wynik


def _numer(s):
    """Numer seryjny sprowadzony do znaków znaczących.

    W temacie maila numer stoi przed nazwą lokalu, oddzielony myślnikiem. Operator raz
    stawia przed tym myślnikiem spację, raz nie — i wtedy myślnik przykleja się do numeru
    (`SM-0240-26-`). To dalej ta sama maszyna. Ogranicznik na końcu napisu nie ma prawa
    decydować o tym, do kogo trafią pieniądze, więc obcinamy go po obu stronach
    porównania. Myślniki W ŚRODKU zostają: one numer budują (`SH01-100-22-24`).
    """
    return str(s or '').replace(' ', '').upper().strip('-–—_.,;:')


def cennik_zestawu(data, zid):
    """Cena katalogowa zestawu w kanale VENDING, brutto.

    Automat sprzedaje w vendingu i nigdzie indziej, więc kanał nie jest tu wyborem.
    Ceny sprzedaży w tej aplikacji są zawsze brutto — i taka też jest kwota, którą
    automat raportuje przy zwykłej sprzedaży, więc jedno z drugim się zgadza.
    """
    for z in (data.get('sets') or []):
        if z.get('id') == zid:
            try:
                c = float(((z.get('prices') or {}).get('vending')))
            except (TypeError, ValueError):
                return None
            return round(c, 2) if c > 0 else None
    return None


def _aliasy_zestawow(data):
    """Nazwa z automatu -> identyfikator zestawu, wskazana ręcznie przez właściciela.

    Automaty przeszły przez dwie epoki nazw („Duży mieszany 32 szt" i „Naka Yaki"),
    a w obrębie każdej jest po kilka pisowni tej samej rzeczy. Dopasowanie po przedrostku
    radzi sobie z pisownią, ale nie z przemianowaniem całej karty — i nie ma jak sobie
    poradzić, bo to nie jest pytanie o tekst, tylko o to, co właściciel wtedy sprzedawał.

    Mapa mieszka w BAZIE, nie w n8n: ta sama reguła w dwóch miejscach rozjeżdża się przy
    pierwszej zmianie karty, a tutaj pilnują jej testy i poprawia ją człowiek bez wchodzenia
    w automatyzację.
    """
    sur = ((data.get('vending') or {}).get('aliasy') or {})
    if not isinstance(sur, dict):
        return {}
    gotowe = {}
    for k, v in sur.items():
        klucz = ' '.join(str(k or '').lower().split())
        if klucz and v:
            gotowe[klucz] = v
    return gotowe


def _zestaw_po_nazwie(data, nazwa):
    """Zestaw rozpoznany po nazwie produktu, tak jak zapisał ją automat.

    Archiwum ELDRUT-a podaje przy sprzedaży nazwę („Duży mieszany 32 szt"), czego maile
    nie robią. Dla danych sprzed miesięcy jest ona **lepszym świadkiem niż układ szafek**:
    układ zmieniał się przez ten czas, a nazwa mówi wprost, co wtedy wyjechało.

    Dopasowujemy po przedrostku i bierzemy NAJDŁUŻSZE trafienie — nazwa z automatu niesie
    jeszcze liczbę kawałków („… 32 szt"), a przy dwóch pasujących zestawach dłuższa nazwa
    jest tą właściwą.
    """
    n = ' '.join(str(nazwa or '').lower().split())
    if not n:
        return None
    # Wskazanie człowieka wygrywa z dopasowaniem po przedrostku: to ono jest po to,
    # żeby rozstrzygać przypadki, których tekst nie rozstrzyga.
    recznie = _aliasy_zestawow(data).get(n)
    if recznie:
        return recznie
    najlepszy = None
    for z in (data.get('sets') or []):
        zn = ' '.join(str(z.get('name') or '').lower().split())
        if zn and n.startswith(zn) and (najlepszy is None or len(zn) > najlepszy[0]):
            najlepszy = (len(zn), z.get('id'))
    return najlepszy[1] if najlepszy else None


def _maszyna_po_numerze(data, serial):
    s = _numer(serial)
    if not s:
        return None
    for m in (data.get('machines') or []):
        if _numer(m.get('serial')) == s:
            return m
    return None


def nip_z_ksef(numer):
    """NIP wystawcy z numeru KSeF.

    Numer KSeF ma 35 znaków w czterech segmentach: NIP wystawcy (10 cyfr), data wysyłki
    `RRRRMMDD`, dwanaście znaków technicznych i suma kontrolna — na przykład
    `9876543210-20260716-4C2F8A1B9E0D-3B`. Dostawcę rozpoznajemy właśnie stąd, a nie
    z nazwy: nazwa bywa raz „MAKRO", raz „MAKRO Cash and Carry Polska S.A.", a NIP jest
    jeden i ten sam.
    """
    n = str(numer or '').strip()
    return n[:10] if len(n) >= 10 and n[:10].isdigit() else None


def data_z_ksef(numer):
    """Data wysyłki z drugiego segmentu numeru — awaryjnie, gdy wiersz jej nie niesie."""
    n = str(numer or '').strip()
    kawalki = n.split('-')
    if len(kawalki) >= 2 and len(kawalki[1]) == 8 and kawalki[1].isdigit():
        return '%s-%s-%s' % (kawalki[1][:4], kawalki[1][4:6], kawalki[1][6:])
    return None


def _pole(p, *nazwy):
    """Pierwsze niepuste z podanych pól.

    Wiersze przychodzą z n8n, a n8n zmienia nazwy kolumn wraz z arkuszem, z którego
    czyta. Zamiast umawiać się na jedno brzmienie i wywracać się przy pierwszej zmianie,
    przyjmujemy wszystkie znane — razem z oznaczeniami z samej struktury KSeF (`P_7`
    to nazwa towaru, `P_8B` ilość, `P_11` wartość netto).
    """
    for n in nazwy:
        if n in p and p[n] not in (None, ''):
            return p[n]
    return None


def _liczba(v):
    """Liczba z pola, które równie dobrze może być tekstem — z przecinkiem i spacjami."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v).replace(' ', ' ').replace(' ', '').replace(',', '.')
    try:
        return float(t)
    except ValueError:
        return None


def klucz_opisu(opis):
    """Nazwa fakturowa sprowadzona do postaci, po której da się ją rozpoznać.

    Ten sam towar wraca co tydzień z tą samą nazwą, ale bywa raz z dwiema spacjami,
    raz z małą literą. Dopasowanie ma być zrobione RAZ, więc porównujemy postać
    znormalizowaną, a wyświetlamy oryginał.
    """
    return ' '.join(str(opis or '').split()).upper()


def przyjmij_zakupy(data, wiersze):
    """Dopisuje pozycje faktur zakupowych do plików miesięcznych.

    Wiersz z n8n jest już przetworzony: numer KSeF, numer pozycji, opis, ilość, jm,
    cena katalogowa, cena po rabacie, wartość netto. Klucz przeciw duplikatom to
    `numer KSeF|numer pozycji` — dzięki temu ściągnięcie całego roku można powtórzyć
    dowolną liczbę razy i nic się nie zdubluje.

    Cenę jednostkową liczymy TUTAJ, z `wartość ÷ ilość`, a nie bierzemy z faktury:
    MAKRO rabatuje 117 pozycji ze 125, więc `CenaN` jest ceną katalogową, nie tą,
    którą się płaci. Obie ceny z faktury zapisujemy obok — jako kontrolę.

    Dostawcy z listy pomijanych (serwis auta, telefon, czynsz) nie wchodzą do pliku
    w ogóle, ale ich liczba wraca w odpowiedzi. Ciche znikanie wierszy to ten sam błąd,
    co połknięty wyjątek — raz nas to kosztowało cztery maile.
    """
    wynik = {'przyjete': 0, 'powtorzone': 0, 'pominieci': 0, 'odrzucone': []}
    if not isinstance(wiersze, list):
        return None, 'Oczekiwano listy pozycji.'
    if len(wiersze) > 5000:
        return None, 'Za dużo pozycji naraz — najwyżej 5000.'
    pomijani = set((data.get('zakupy') or {}).get('pomijaniNip') or [])

    wg_miesiaca = {}
    for p in wiersze:
        if not isinstance(p, dict):
            wynik['odrzucone'].append('pozycja nie jest obiektem')
            continue
        ksef = str(_pole(p, 'ksef', 'numerKsef', 'NumerKSeF', 'KSeF', 'nrKsef') or '').strip()
        nip = nip_z_ksef(ksef)
        if not nip:
            wynik['odrzucone'].append('brak numeru KSeF albo NIP nie do odczytania: %r' % ksef[:40])
            continue
        if nip in pomijani:
            wynik['pominieci'] += 1
            continue
        poz = _pole(p, 'poz', 'lp', 'Lp', 'LpPozycji', 'pozycja', 'NrPozycji')
        try:
            poz = int(poz)
        except (TypeError, ValueError):
            wynik['odrzucone'].append(ksef + ': brak numeru pozycji')
            continue
        opis = ' '.join(str(_pole(p, 'opis', 'Opis', 'nazwaTowaru', 'towar', 'P_7') or '').split())
        if not opis:
            wynik['odrzucone'].append('%s|%d: brak opisu pozycji' % (ksef, poz))
            continue
        dzien = str(_pole(p, 'data', 'Data', 'dataWystawienia', 'P_1') or '')[:10]
        if not (len(dzien) == 10 and dzien[4] == '-' and dzien[7] == '-'):
            dzien = data_z_ksef(ksef)
        if not dzien:
            wynik['odrzucone'].append('%s|%d: brak daty' % (ksef, poz))
            continue
        wg_miesiaca.setdefault(dzien[:7], []).append((ksef, poz, dzien, nip, opis, p))

    for ym, lista in wg_miesiaca.items():
        plik = read_json(ZAKUPY_F(ym), {}) or {}
        zmiana = False
        for ksef, poz, dzien, nip, opis, p in lista:
            klucz = '%s|%d' % (ksef, poz)
            if klucz in plik:
                wynik['powtorzone'] += 1
                continue
            ilosc = _liczba(_pole(p, 'ilosc', 'Ilosc', 'P_8B'))
            wartosc = _liczba(_pole(p, 'wartoscN', 'WartoscN', 'wartosc', 'P_11'))
            cenaN = _liczba(_pole(p, 'cenaN', 'CenaN', 'P_9A'))
            rabat = _liczba(_pole(p, 'cenaNRabat', 'CenaNRabat', 'cenaPoRabacie'))
            # Cena jednostkowa: najpierw z wartości i ilości, bo ta para nie kłamie nigdy;
            # dopiero gdy wartości nie ma — z ceny po rabacie, a katalogowa na końcu.
            cena = None
            if wartosc is not None and ilosc:
                cena = round(wartosc / ilosc, 6)
            elif rabat is not None:
                cena = rabat
            elif cenaN is not None:
                cena = cenaN
            wpis = {'data': dzien, 'nip': nip, 'opis': opis, 'klucz': klucz_opisu(opis),
                    'ilosc': ilosc, 'jm': str(_pole(p, 'jm', 'Jm', 'jednostka', 'P_8A') or '').strip(),
                    'cena': cena, 'wartosc': wartosc}
            if cenaN is not None:
                wpis['cenaN'] = cenaN
            if rabat is not None:
                wpis['cenaRabat'] = rabat
            # Pełny zapis wiersza: brutto, opust i kwota VAT. Do liczenia cen składników
            # służy netto, ale przy sprawdzaniu „czy to ta pozycja z tamtej faktury"
            # patrzy się na to, co widać na papierze — a tam stoi brutto.
            for nazwa_pola, warianty in (('cenaB', ('cenaB', 'CenaB', 'P_9B')),
                                         ('wartoscB', ('wartoscB', 'WartoscB', 'P_11A')),
                                         ('opust', ('rabat', 'Rabat', 'opust', 'P_10')),
                                         ('vatKwota', ('vatKwota', 'VAT', 'P_11Vat'))):
                v = _liczba(_pole(p, *warianty))
                if v is not None:
                    wpis[nazwa_pola] = v
            dost = ' '.join(str(_pole(p, 'dostawca', 'Dostawca', 'sprzedawca', 'nazwaDostawcy') or '').split())
            if dost:
                wpis['dostawca'] = dost
            vat = _liczba(_pole(p, 'vat', 'Vat', 'stawka', 'P_12'))
            if vat is not None:
                wpis['vat'] = vat
            plik[klucz] = wpis
            wynik['przyjete'] += 1
            zmiana = True
        if zmiana:
            write_json_atomic(ZAKUPY_F(ym), plik)
    return wynik, None


def _odszyfruj_paczke(sciezki, klucz_json):
    """Skleja części paczki i odszyfrowuje ją kluczem z pliku obok.

    KSeF oddaje paczkę jako ZIP zaszyfrowany AES-256-CBC, pocięty na części. Części to
    kawałki JEDNEGO strumienia, więc najpierw się je skleja, a dopiero potem odszyfrowuje —
    odwrotna kolejność daje śmieci, i to bez błędu, po cichu.

    Deszyfrujemy `openssl`, a nie biblioteką: serwer stoi na samej bibliotece standardowej
    Pythona, w której AES-a nie ma, a openssl jest na każdym Linuksie. Jedna zależność
    mniej to jedna rzecz mniej do zepsucia przy aktualizacji.
    """
    kj = json.load(io.open(klucz_json, encoding='utf-8'))
    sklejone = b''.join(open(p, 'rb').read() for p in sciezki)
    return odszyfruj_bajty(sklejone, kj)


def odszyfruj_bajty(sklejone, kj):
    """To samo, ale na bajtach — tą drogą wchodzi paczka wgrana z przeglądarki."""
    klucz = (kj or {}).get('kluczBase64') or (kj or {}).get('klucz')
    iv = (kj or {}).get('ivBase64') or (kj or {}).get('iv')
    if not (klucz and iv):
        raise ValueError('W pliku klucza brakuje pól kluczBase64 i ivBase64.')
    kh = base64.b64decode(klucz).hex()
    ih = base64.b64decode(iv).hex()

    wej = os.path.join(BACKUP_D(), '.paczka-%d.aes' % os.getpid())
    wyj = os.path.join(BACKUP_D(), '.paczka-%d.zip' % os.getpid())
    ensure_dirs()
    try:
        with open(wej, 'wb') as f:
            f.write(sklejone)
        r = subprocess.run(['openssl', 'enc', '-d', '-aes-256-cbc', '-K', kh, '-iv', ih,
                            '-in', wej, '-out', wyj], capture_output=True, text=True)
        if r.returncode != 0:
            # Najczęstszy powód: klucz nie od tej paczki albo części w złej kolejności.
            raise ValueError('Nie udało się odszyfrować paczki: %s' % (r.stderr or '').strip())
        return open(wyj, 'rb').read()
    finally:
        for p in (wej, wyj):
            try:
                os.remove(p)
            except OSError:
                pass


def _tekst(el):
    return (el.text or '').strip() if el is not None else ''


def _dziecko(el, nazwa):
    """Dziecko po nazwie BEZ przestrzeni nazw — te w fakturach KSeF bywają różne."""
    if el is None:
        return None
    for x in el:
        if x.tag.split('}')[-1] == nazwa:
            return x
    return None


def _sciezka(el, *nazwy):
    for n in nazwy:
        el = _dziecko(el, n)
        if el is None:
            return None
    return el


def wiersze_z_faktury(xml_bajty, ksef):
    """Pozycje jednej faktury w postaci, którą rozumie `przyjmij_zakupy`.

    Czytamy z XML-a, a nie z `_metadata.json`: metadane niosą numer KSeF i sumy, ale
    pozycji już nie. Numer KSeF przychodzi z zewnątrz, bo w samej fakturze go nie ma —
    nadaje go system dopiero przy przyjęciu dokumentu.
    """
    import xml.etree.ElementTree as ET
    korzen = ET.fromstring(xml_bajty)
    fa = _dziecko(korzen, 'Fa')
    if fa is None:
        return [], 'brak sekcji Fa'
    p1 = _dziecko(korzen, 'Podmiot1')
    nazwa = _tekst(_sciezka(p1, 'DaneIdentyfikacyjne', 'Nazwa'))
    dzien = _tekst(_dziecko(fa, 'P_1'))[:10]
    wiersze = []
    for w in fa:
        if w.tag.split('}')[-1] != 'FaWiersz':
            continue
        poz = _tekst(_dziecko(w, 'NrWierszaFa'))
        pole = lambda n: _tekst(_dziecko(w, n))
        wiersze.append({'ksef': ksef, 'poz': poz, 'data': dzien, 'dostawca': nazwa,
                        'opis': pole('P_7'), 'jm': pole('P_8A'), 'ilosc': pole('P_8B'),
                        'CenaN': pole('P_9A'), 'CenaB': pole('P_9B'), 'Rabat': pole('P_10'),
                        'WartoscN': pole('P_11'), 'WartoscB': pole('P_11A'),
                        'VAT': pole('P_11Vat'), 'vat': pole('P_12')})
    return wiersze, None


def wiersze_z_paczki(zip_bajty):
    """Wszystkie pozycje z paczki + lista faktur, których nie dało się przypisać.

    Numer KSeF bierzemy z `_metadata.json`, dopasowując po nazwie pliku. Gdy metadane
    milczą, próbujemy jeszcze samej nazwy pliku — bywa nią numer KSeF. Faktura bez numeru
    NIE wchodzi do bazy, bo nie miałaby klucza; wraca na listę, zamiast zniknąć.
    """
    import zipfile
    wynik, bez_numeru = [], []
    with zipfile.ZipFile(io.BytesIO(zip_bajty)) as z:
        nazwy = z.namelist()
        wg_pliku = {}
        for meta_nazwa in [n for n in nazwy if n.lower().endswith('_metadata.json')]:
            try:
                meta = json.loads(z.read(meta_nazwa).decode('utf-8'))
            except Exception:
                continue
            lista = meta if isinstance(meta, list) else (meta.get('invoices') or
                    meta.get('invoiceMetadata') or meta.get('items') or [])
            for m in lista:
                if not isinstance(m, dict):
                    continue
                numer = m.get('ksefNumber') or m.get('KsefNumber') or m.get('ksefReferenceNumber')
                plik = (m.get('fileName') or m.get('FileName') or m.get('invoiceFileName')
                        or m.get('file') or '')
                if numer and plik:
                    wg_pliku[os.path.basename(plik)] = numer

        for n in nazwy:
            if not n.lower().endswith('.xml'):
                continue
            baza = os.path.basename(n)
            numer = wg_pliku.get(baza)
            if not numer:
                goly = baza[:-4]
                # Numer KSeF: 10 cyfr NIP-u, myślnik, data — po tym go poznajemy.
                if len(goly) >= 20 and goly[:10].isdigit() and goly[10] == '-':
                    numer = goly
            if not numer:
                bez_numeru.append(baza)
                continue
            try:
                w, blad = wiersze_z_faktury(z.read(n), numer)
            except Exception as e:
                bez_numeru.append('%s (%s)' % (baza, e))
                continue
            if blad:
                bez_numeru.append('%s (%s)' % (baza, blad))
                continue
            wynik.extend(w)
    return wynik, bez_numeru


def _pliki_zakupow():
    if not os.path.isdir(DATA_DIR):
        return []
    return sorted(n for n in os.listdir(DATA_DIR)
                  if n.startswith('zakupy-') and n.endswith('.json'))


def spis_faktur():
    """Wszystkie znane numery KSeF naraz: numer → {pozycji, miesiac}.

    `faktura_znana` czyta wszystkie pliki miesięczne dla JEDNEJ faktury. Przy pytaniu
    o listę z całego miesiąca — a tak właśnie pyta n8n, bo KSeF oddaje metadane hurtem —
    kosztowałoby to trzysta razy dwanaście odczytów pliku. Tu czytamy każdy plik raz.
    """
    spis = {}
    for nazwa in _pliki_zakupow():
        ym = nazwa[7:14]
        for k in (read_json(os.path.join(DATA_DIR, nazwa), {}) or {}):
            numer = k.split('|')[0]
            w = spis.get(numer)
            if w:
                w['pozycji'] += 1
            else:
                spis[numer] = {'pozycji': 1, 'miesiac': ym}
    return spis


def pomijane_nipy():
    """NIP-y dostawców, których faktur w ogóle nie przyjmujemy.

    Jedno źródło prawdy: ta sama lista, którą czyta `przyjmij_zakupy`. Gdyby n8n miał
    własną kopię, po pierwszym dopisaniu dostawcy w aplikacji pobierałby jeszcze przez
    tydzień faktury, które serwer i tak wyrzuca — płacąc za każdą minutą.
    """
    st = read_json(DATA_F(), {'rev': 0, 'data': None})
    dane = st.get('data') or {}
    return set((dane.get('zakupy') or {}).get('pomijaniNip') or [])


def werdykt_faktury(numer, pomijani, spis):
    """Czy tę fakturę pobierać z KSeF — jedna odpowiedź zamiast dwóch pytań.

    Decyzję liczymy tu, a nie w n8n, bo obie przesłanki są nasze: lista pomijanych
    dostawców i księgi zakupów. Automatyzacja ma zapytać i posłuchać, a nie odtwarzać
    u siebie reguły, która przy następnej zmianie rozjedzie się z serwerem.

    Numer nie do odczytania kończy się `pobierac: False` z podanym powodem, a nie
    domyślnym „pobierz": bez NIP-u i tak nie mielibyśmy czym zakluczyć wierszy, więc
    faktura wpadłaby do KSeF-owego limitu na darmo.
    """
    numer = str(numer or '').strip()
    nip = nip_z_ksef(numer)
    w = {'ksef': numer, 'nip': nip, 'pomijany': False,
         'jest': False, 'pozycji': 0, 'miesiac': None}
    if not nip:
        w['pobierac'] = False
        w['powod'] = 'numer KSeF nie do odczytania'
        return w
    if nip in pomijani:
        w['pomijany'] = True
        w['pobierac'] = False
        w['powod'] = 'dostawca pomijany'
        return w
    znana = spis.get(numer)
    if znana:
        w['jest'] = True
        w['pozycji'] = znana['pozycji']
        w['miesiac'] = znana['miesiac']
        w['pobierac'] = False
        w['powod'] = 'faktura już zarejestrowana'
        return w
    w['pobierac'] = True
    w['powod'] = None
    return w


def faktura_znana(numer):
    """Czy faktura o tym numerze KSeF ma już u nas zapisane pozycje.

    Szukamy po WSZYSTKICH miesiącach, a nie po miesiącu z numeru KSeF: numer niesie datę
    WYSŁANIA, a wpis leży pod datą wystawienia. Faktura z 31 stycznia wysłana 2 lutego
    ma w numerze luty, a u nas siedzi w styczniu — szukanie po jednym pliku by jej nie
    znalazło i n8n pobrałby ją drugi raz.
    """
    pref = str(numer or '').strip() + '|'
    if pref == '|':
        return None
    for nazwa in _pliki_zakupow():
        plik = read_json(os.path.join(DATA_DIR, nazwa), {}) or {}
        ile = sum(1 for k in plik if k.startswith(pref))
        if ile:
            return {'jest': True, 'pozycji': ile, 'miesiac': nazwa[7:14]}
    return {'jest': False, 'pozycji': 0, 'miesiac': None}


def znane_faktury(miesiace):
    """Numery KSeF faktur, które już mamy — dla podanych miesięcy.

    Odpowiedź na jedno pytanie n8n: „których faktur nie muszę pobierać?". Pobranie jednej
    faktury z KSeF kosztuje kilkadziesiąt sekund, więc lista znanych numerów skraca
    powtórzony import z godzin do minut. Sama lista numerów nie mówi nic o pieniądzach.
    """
    ksef = set()
    for ym in miesiace:
        for k in (read_json(ZAKUPY_F(ym), {}) or {}):
            ksef.add(k.split('|')[0])
    return sorted(ksef)


def sprzataj_zakupy(nip):
    """Usuwa z ksiąg wszystko, co przyszło od tego dostawcy.

    Wołane wtedy, gdy dostawca zostaje oznaczony jako pomijany, a jego faktury zdążyły
    już wpaść. Nie jest to konieczne — pomijany dostawca i tak nie liczy się do cen —
    ale trzymanie w bazie dwóch lat faktur za serwis auta nie ma sensu.
    """
    ile = 0
    for nazwa in sorted(os.listdir(DATA_DIR)):
        if not (nazwa.startswith('zakupy-') and nazwa.endswith('.json')):
            continue
        sciezka = os.path.join(DATA_DIR, nazwa)
        plik = read_json(sciezka, {}) or {}
        zostaje = {k: w for k, w in plik.items() if w.get('nip') != nip}
        if len(zostaje) != len(plik):
            ile += len(plik) - len(zostaje)
            write_json_atomic(sciezka, zostaje)
    return ile


def przyjmij_sprzedaz(data, pozycje):
    """Dopisuje sprzedaże do plików miesięcznych. Zwraca podsumowanie.

    Pozycja z n8n: {msgId, serial, szafka, kwota, czas}. Wszystko poza tym — nazwę
    automatu, zestaw, cenę katalogową — dokładamy tutaj, w chwili przyjęcia.

    Czego NIE odrzucamy: sprzedaży z nieznanego numeru seryjnego ani z szafki bez
    przypisanego zestawu. Takie wpisy zostają z powodem w polu `nieznane` — sprzedaż
    naprawdę się wydarzyła i pieniądze naprawdę wpłynęły, więc wyrzucenie jej dlatego,
    że my czegoś nie wiemy, byłoby zamiataniem problemu pod dywan. Widać je na ekranie.

    Pozycja z Too Good To Go ma `kanal='tgg'` i wygląda inaczej: ma czas, kwotę i nazwę
    zestawu, a nie ma numeru seryjnego ani szafki — bo paczki nie wydaje automat. Brak
    automatu NIE jest przy niej usterką i nie wolno jej z tego powodu oznaczać jako
    nierozpoznanej: trafiłaby do koszyka na błędy importu co do jednej sztuki.
    """
    wynik = {'przyjete': 0, 'powtorzone': 0, 'nieznane': 0, 'pominiete': 0,
             'odrzucone': []}
    if not isinstance(pozycje, list):
        return None, 'Oczekiwano listy sprzedaży.'
    if len(pozycje) > 5000:
        return None, 'Za dużo pozycji naraz — najwyżej 5000.'

    # Grupujemy po miesiącu, żeby każdy plik otworzyć i zapisać RAZ, a nie raz na sprzedaż.
    # Przy zaciąganiu całej skrzynki wstecz to różnica między jednym zapisem a tysiącem.
    wg_miesiaca = {}
    for p in pozycje:
        if not isinstance(p, dict):
            wynik['odrzucone'].append('pozycja nie jest obiektem')
            continue
        mid = str(p.get('msgId') or '').strip()
        if not mid:
            wynik['odrzucone'].append('brak Message-ID')
            continue
        try:
            czas = int(p.get('czas'))
        except (TypeError, ValueError):
            wynik['odrzucone'].append(mid + ': brak czasu')
            continue
        kanal = str(p.get('kanal') or '').strip().lower()
        if kanal and kanal not in KANALY_SPRZEDAZY:
            # Literówka w n8n nie ma prawa założyć czwartego kanału po cichu — wtedy
            # sprzedaż wpadałaby do zestawień jako osobne źródło, którego nikt nie zna.
            wynik['odrzucone'].append(mid + ': nieznany kanał ' + kanal)
            continue
        ym = time.strftime('%Y-%m', time.localtime(czas))
        wg_miesiaca.setdefault(ym, []).append((mid, czas, p))

    for ym, lista in wg_miesiaca.items():
        plik = read_json(SPRZEDAZ_F(ym), {}) or {}
        zmiana = False
        for mid, czas, p in lista:
            if mid in plik:
                wynik['powtorzone'] += 1
                continue
            serial = str(p.get('serial') or '').strip()
            # Jeden mail potrafi zaraportować DWIE szafki naraz („z szafek 1, 15") —
            # to jeden klient, który zapłacił raz za dwa zestawy. Kwota jest wtedy
            # wspólna i nie da się jej rozdzielić bez cen z załadunku, więc na razie
            # liczy się przy PIERWSZEJ szafce z listy. Całą listę zapisujemy obok:
            # bez niej nie dałoby się tego później rozliczyć, a i nie byłoby wiadomo,
            # że sprzedaż w ogóle była zbiorcza.
            szafki = []
            for x in (p.get('szafki') if isinstance(p.get('szafki'), list) else [p.get('szafka')]):
                try:
                    szafki.append(int(x))
                except (TypeError, ValueError):
                    pass
            szafka = szafki[0] if szafki else None
            try:
                kwota = round(float(p.get('kwota')), 2)
            except (TypeError, ValueError):
                kwota = None

            kanal = str(p.get('kanal') or '').strip().lower()
            # Paczka z TGG za 0 zł to pozycja gratisowa w zamówieniu — zestaw wyszedł,
            # ale pieniądze nie, a jego cena jest zmienna, więc nie ma czego podstawić.
            # Właściciel zdecydował: takie wiersze pomijamy, zamiast wpuszczać zera,
            # które zaniżałyby średnią kwotę paczki i podbijały licznik sztuk.
            if kanal == 'tgg' and not kwota:
                wynik['pominiete'] += 1
                continue

            wpis = {'czas': czas, 'serial': serial, 'szafka': szafka, 'kwota': kwota}
            if kanal:
                wpis['kanal'] = kanal
                # Paczka nie ma szafki ani numeru seryjnego — puste pola tylko
                # udawałyby, że czegoś nie wiemy o automacie, którego tu nie ma.
                wpis.pop('serial', None)
                wpis.pop('szafka', None)
            if len(szafki) > 1:
                wpis['szafki'] = szafki
            nazwa = ' '.join(str(p.get('nazwa') or '').split())
            if nazwa:
                wpis['nazwa'] = nazwa
            if kanal != 'tgg':
                maszyna = _maszyna_po_numerze(data, serial)
                if maszyna:
                    wpis['maszyna'] = maszyna.get('id')
                else:
                    wpis['nieznane'] = 'nieznany numer seryjny'

            # Zestaw: najpierw po nazwie z archiwum, bo ta pochodzi z chwili sprzedaży;
            # dopiero gdy jej nie ma — z układu szafek OBOWIĄZUJĄCEGO TERAZ. Tak czy tak
            # zapisujemy go na stałe.
            zid = _zestaw_po_nazwie(data, nazwa)
            if not zid and kanal != 'tgg':
                zid = ((data.get('vending') or {}).get('layout') or {}).get(str(szafka))
            if zid:
                wpis['zestaw'] = zid
            elif 'nieznane' not in wpis:
                # Przy TGG jedynym świadkiem jest nazwa z arkusza: nie ma szafki,
                # z której dałoby się zestaw dojść, więc powód nazywa rzecz po imieniu.
                wpis['nieznane'] = ('nazwa spoza katalogu zestawów' if kanal == 'tgg'
                                    else 'szafka bez przypisanego zestawu')

            # Sprzedaż bez kwoty to sprzedaż z aplikacji: zestaw wyjechał, a zapłata
            # poszła inną drogą, więc automat raportuje zero. Pieniądze są prawdziwe,
            # tylko automat ich nie widział — bierzemy cenę z cennika i ZNACZYMY to,
            # bo liczba, której nie podał automat, nie może udawać jego odczytu.
            # Kanałem TGG kwota jest zawsze z arkusza: w Too Good To Go nie ma cennika,
            # bo ten sam zestaw idzie raz za dziesięć złotych, raz za trzydzieści.
            if (kwota is None or kwota == 0) and zid and kanal != 'tgg':
                z_cennika = cennik_zestawu(data, zid)
                if z_cennika:
                    wpis['kwota'] = z_cennika
                    wpis['zCennika'] = True

            if 'nieznane' in wpis:
                wynik['nieznane'] += 1
            plik[mid] = wpis
            wynik['przyjete'] += 1
            zmiana = True
        if zmiana:
            write_json_atomic(SPRZEDAZ_F(ym), plik)
    return wynik, None


# Kanały sprzedaży inne niż automat. Pusty kanał znaczy „automat" i tak wygląda cała
# historia sprzed 1.125 — nowe pole pojawia się tylko tam, gdzie coś znaczy.
KANALY_SPRZEDAZY = ('tgg',)

ZDARZENIA = ('wyjazd', 'automat')
MAX_OPOZNIENIE = 7 * 86400   # tyle kliknięcie może czekać w telefonie na zasięg
MAX_ZDARZEN = 20000          # ~7 wpisow dziennie przez osiem lat; hamulec na zapetlenie


def klucz_zdarzenia(dzien, rodzaj, mid):
    """Ten sam wzór co w zapisach grafiku: dzień, pion, reszta. Płaski klucz zamiast
    zagnieżdżonych obiektów, bo dzięki temu każda operacja rusza dokładnie jeden wiersz
    i dwa równoczesne zapisy nie mają jak się nadpisać."""
    return dzien + '|' + rodzaj + (('|' + mid) if rodzaj == 'automat' else '')


def zmien_zdarzenie(data, u, b):
    """Rejestracja wyjazdu z kuchni albo zatowarowania jednego automatu.

    Jedno zdarzenie na dzień: samochód wyjeżdża raz, każdy automat jest zatowarowany raz.
    Powtórzone kliknięcie nie jest błędem — po prostu nic nie zmienia.

    Godzina to moment kliknięcia. Telefon podaje, ile sekund temu kliknięto (`sekTemu`),
    a odejmujemy my, od zegara serwera: źle ustawiony telefon nie ma jak zepsuć zapisu,
    a kliknięcie bez zasięgu nie dostaje godziny, o której zasięg wrócił. Wpis, który
    szedł dłużej niż minutę, niesie też `doslano` — widać, że godzinę podał telefon.

    Zwraca komunikat błędu albo None."""
    rodzaj = str(b.get('rodzaj') or '')
    if rodzaj not in ZDARZENIA:
        return 'Nieznane zdarzenie.'

    dzien = str(b.get('date') or '')
    if not re.match(r'^\d{4}-\d{2}-\d{2}$', dzien):
        return 'Błędna data.'
    try:
        datetime.date.fromisoformat(dzien)
    except ValueError:
        return 'Błędna data.'
    # Wyjazdu, którego jeszcze nie było, nie da się zarejestrować. Wstecz owszem —
    # ktoś mógł zapomnieć kliknąć, a data i godzina stempla i tak powiedzą prawdę.
    if dzien > time.strftime('%Y-%m-%d'):
        return 'Ten dzień jeszcze nie nadszedł.'

    mid = str(b.get('machine') or '')
    if rodzaj == 'automat':
        if not re.match(r'^[A-Za-z0-9_-]{1,40}$', mid):
            return 'Błędny identyfikator automatu.'
        if not any(m.get('id') == mid for m in (data.get('machines') or [])):
            return 'Nie ma takiego automatu.'

    data.setdefault('zdarzenia', {})
    klucz = klucz_zdarzenia(dzien, rodzaj, mid)
    osoba = _osoba_dla(data, u['email'])

    if b.get('on'):
        if klucz in data['zdarzenia']:
            return None                      # już zarejestrowane — powtórka to nie błąd
        if len(data['zdarzenia']) >= MAX_ZDARZEN:
            return 'Rejestr jest przepełniony.'
        teraz = int(time.time())
        temu = b.get('sekTemu')
        if isinstance(temu, bool) or not isinstance(temu, (int, float)) or not temu > 0:
            temu = 0
        if temu > MAX_OPOZNIENIE:
            return 'Kliknięcie czekało w telefonie dłużej niż tydzień. Zarejestruj je jeszcze raz.'
        wpis = {'osoba': osoba['id'], 'czas': teraz - int(temu)}
        if temu >= 60:
            wpis['doslano'] = teraz
        data['zdarzenia'][klucz] = wpis
        return None

    wpis = data['zdarzenia'].get(klucz)
    if not wpis:
        return None                          # nie ma czego cofać
    # Swoje cofa każdy, cudze — właściciel albo administrator. Ta sama zasada,
    # co przy krzyżyku obok plakietki w grafiku.
    if wpis.get('osoba') != osoba['id'] and not moze_grafik(u):
        return 'To nie twój wpis — cofnie go właściciel albo administrator.'
    data['zdarzenia'].pop(klucz, None)
    return None


def zmien_grafik(data, u, b, wynik):
    """Operacja na zapisach: własny wpis, cudzy albo wiele dni naraz.

    Wszystko, co dotyczy zapisów, przechodzi tędy — także z konta układającego grafik.
    Dzięki temu wpis pracownika nie unieważnia stanu jego strony: każda odpowiedź
    oddaje nowy `rev`, a operacje nie nadpisują się nawzajem, bo każda rusza tylko
    swój wiersz. Szablon zmian i kartoteka jadą zwykłym zapisem bazy.

    Zwraca komunikat błędu albo None; szczegóły wykonania dopisuje do `wynik`."""
    op = str(b.get('op') or 'self')
    chce = bool(b.get('on'))
    grafikowy = moze_grafik(u)

    if op not in OPERACJE:
        return 'Nieznana operacja.'
    # `person` wskazuje kogoś innego; bez niego operacja dotyczy tego, kto ją wysłał —
    # a swój wpis, choćby na czterdziestu dniach, każdy stawia sam
    if b.get('person') and not grafikowy:
        return 'Nie masz uprawnienia do układania grafiku.'

    data.setdefault('signups', {})
    data.setdefault('staff', [])
    if chce and len(data['signups']) >= MAX_ZAPISOW:
        return 'Grafik jest przepełniony — odezwij się do osoby układającej grafik.'

    blad, osoba = _kogo(data, u, b)
    if blad:
        return blad

    dzis = time.strftime('%Y-%m-%d')

    # --- wiele dni naraz: po NAZWIE zmiany, bo identyfikator bywa inny w każdym tygodniu
    if op == 'batch':
        dni = b.get('days')
        if not isinstance(dni, list) or not dni:
            return 'Nie zaznaczono żadnego dnia.'
        if len(dni) > 200:
            return 'Za dużo dni naraz — zaznacz najwyżej 200.'
        nazwa = str(b.get('shiftName') or '').strip()
        if not nazwa:
            return 'Nie podano zmiany.'
        for dzien in dni:
            dzien = str(dzien)
            if not re.match(r'^\d{4}-\d{2}-\d{2}$', dzien):
                return 'Błędna data.'
            try:
                datetime.date.fromisoformat(dzien)
            except ValueError:
                return 'Błędna data.'
            if chce and not grafikowy and dzien < dzis:
                wynik['pominiete'].append(dzien)
                continue
            zmiana = next((z for z in _zmiany_dnia(data, dzien) if z.get('name') == nazwa), None)
            if zmiana is None or not _wpis(data, dzien, zmiana, osoba['id'], chce):
                wynik['pominiete'].append(dzien)
            else:
                wynik['zrobione'].append(dzien)
        return None

    # --- pojedynczy dzień
    dzien = str(b.get('date') or '')
    sid = str(b.get('shift') or '')
    if not re.match(r'^\d{4}-\d{2}-\d{2}$', dzien):
        return 'Błędna data.'
    try:
        datetime.date.fromisoformat(dzien)
    except ValueError:
        return 'Błędna data.'
    # grafik bywa uzupełniany po fakcie, więc wstecz może poprawiać ten, kto go układa
    if not grafikowy and dzien < dzis:
        return 'Ten dzień już minął.'
    if not re.match(r'^[A-Za-z0-9_-]{1,40}$', sid):
        return 'Błędny identyfikator zmiany.'
    zmiana = _zmiana_dnia(data, dzien, sid)
    if zmiana is None:
        return 'Tego dnia nie ma takiej zmiany.'
    if not _wpis(data, dzien, zmiana, osoba['id'], chce):
        return 'Na tej zmianie nie ma już wolnego miejsca.'
    wynik['zrobione'].append(dzien)
    return None


# --------------------------------------------------------------------------
# komendy
# --------------------------------------------------------------------------
def cmd_init(_a):
    ensure_dirs()
    secret()
    print('Katalog danych: ' + DATA_DIR)
    print('Klucz sesji utworzony.')
    if not read_json(USERS_F(), {}):
        print('\nNie ma jeszcze żadnego konta. Dodaj pierwsze:')
        print('  python3 server.py adduser twoj@email.pl owner')


def _set_password(email, role=None):
    users = read_json(USERS_F(), {})
    p1 = getpass.getpass('Hasło: ')
    if len(p1) < 8:
        print('Hasło musi mieć co najmniej 8 znaków.')
        return False
    if p1 != getpass.getpass('Powtórz hasło: '):
        print('Hasła się różnią.')
        return False
    entry = users.get(email, {})
    entry['pw'] = hash_pw(p1)
    if role:
        entry['role'] = role
    entry.setdefault('role', 'viewer')
    users[email] = entry
    write_json_atomic(USERS_F(), users)
    try:
        os.chmod(USERS_F(), 0o600)
    except OSError:
        pass
    return True


def cmd_adduser(a):
    if a.role not in ROLES:
        print('Rola musi być jedną z: ' + ', '.join(ROLES))
        sys.exit(1)
    email = a.email.strip().lower()
    ensure_dirs()
    if _set_password(email, a.role):
        print('Dodano konto %s (rola: %s).' % (email, a.role))


def cmd_passwd(a):
    email = a.email.strip().lower()
    users = read_json(USERS_F(), {})
    if email not in users:
        print('Nie ma takiego konta.')
        sys.exit(1)
    if _set_password(email):
        print('Hasło zmienione.')


def cmd_deluser(a):
    email = a.email.strip().lower()
    users = read_json(USERS_F(), {})
    if users.pop(email, None) is None:
        print('Nie ma takiego konta.')
        sys.exit(1)
    write_json_atomic(USERS_F(), users)
    print('Usunięto konto %s.' % email)


def cmd_token(a):
    print(token_sprzedazy(nowy=a.nowy))
    if a.nowy:
        print('\nStary klucz przestał działać — wpisz nowy w n8n.', file=sys.stderr)


def cmd_sprzedaz(a):
    """Odkłada sprzedaż do kopii i zostawia puste miejsce — całą albo od podanego dnia.

    Potrzebne przy każdej zmianie ŹRÓDŁA. Klucz przeciw duplikatom pilnuje, żeby ten sam
    zapis nie wszedł dwa razy — ale ten sam zakup przyniesiony z dwóch różnych źródeł ma
    dwa różne klucze, więc bez wyczyszczenia wszedłby podwójnie. Nic nie kasujemy
    bezpowrotnie: pliki i wycięte wpisy lądują w katalogu kopii.

    `--od RRRR-MM-DD` tnie po DNIU, a nie po pliku. Arkusz logów sięga 10.09.2026,
    a historia z maili dalej wstecz: gdyby czyścić całymi miesiącami, wrzesień zniknąłby
    razem z dziewięcioma dniami, których nie ma skąd odtworzyć.
    """
    ensure_dirs()
    pliki = sorted(n for n in os.listdir(DATA_DIR)
                   if n.startswith('sprzedaz-') and n.endswith('.json'))
    if not pliki:
        print('Nie ma czego czyścić — żadnego pliku sprzedaży.')
        return
    od = str(getattr(a, 'od', '') or '').strip()
    if od and not re.match(r'^\d{4}-\d{2}-\d{2}$', od):
        print('Dzień podaje się jako RRRR-MM-DD, np. 2026-09-10.')
        return
    if not a.wyczysc:
        print('Pliki sprzedaży (%d):' % len(pliki))
        for n in pliki:
            print('  %-24s %8d B  %d pozycji'
                  % (n, os.path.getsize(os.path.join(DATA_DIR, n)),
                     len(read_json(os.path.join(DATA_DIR, n), {}) or {})))
        print('\nAby odłożyć wszystko do kopii i zacząć import od nowa:'
              ' sushi sprzedaz --wyczysc')
        print('Aby wyciąć tylko nowszą część: sushi sprzedaz --wyczysc --od 2026-09-10')
        return
    kat = os.path.join(BACKUP_D(), 'sprzedaz-' + time.strftime('%Y%m%d-%H%M%S'))
    os.makedirs(kat)
    if not od:
        for n in pliki:
            os.rename(os.path.join(DATA_DIR, n), os.path.join(kat, n))
        print('Odłożono %d plików do %s' % (len(pliki), kat))
        print('Sprzedaż jest teraz pusta — puść import od nowa.')
        return
    wyciete = zostalo = 0
    for n in pliki:
        sciezka = os.path.join(DATA_DIR, n)
        plik = read_json(sciezka, {}) or {}
        # Wpis bez czasu nie da się przypisać do dnia, więc ZOSTAJE. Wycięcie go
        # „na wszelki wypadek" byłoby skasowaniem danych na podstawie niewiedzy.
        do_kopii = {k: w for k, w in plik.items()
                    if isinstance(w, dict) and w.get('czas')
                    and time.strftime('%Y-%m-%d', time.localtime(w['czas'])) >= od}
        if not do_kopii:
            zostalo += len(plik)
            continue
        reszta = {k: w for k, w in plik.items() if k not in do_kopii}
        write_json_atomic(os.path.join(kat, n), do_kopii)
        if reszta:
            write_json_atomic(sciezka, reszta)
        else:
            os.rename(sciezka, os.path.join(kat, n + '.pusty'))
        wyciete += len(do_kopii)
        zostalo += len(reszta)
    print('Wycięto %d sprzedaży od %s; zostało %d. Kopia: %s' % (wyciete, od, zostalo, kat))
    print('Puść import od nowa — wytnięty okres zaciągnie się ze źródła.')


def cmd_zakupy(a):
    """Podgląd, wczytanie paczki i czyszczenie ksiąg zakupowych."""
    ensure_dirs()
    if a.paczka:
        # Kolejność części ma znaczenie — to kawałki jednego strumienia, nie osobne pliki.
        czesci = sorted(a.paczka)
        for p in czesci:
            if not os.path.exists(p):
                raise SystemExit('Nie ma pliku: %s' % p)
        zaszyfrowana = a.klucz or any(p.endswith('.aes') for p in czesci)
        if zaszyfrowana and not a.klucz:
            raise SystemExit('Paczka jest zaszyfrowana — podaj plik klucza: --klucz ksef-RRRR-MM-klucz.json')
        print('Paczka: %s' % ', '.join(os.path.basename(p) for p in czesci))
        if a.klucz:
            print('Odszyfrowuję kluczem z %s…' % os.path.basename(a.klucz))
            zip_bajty = _odszyfruj_paczke(czesci, a.klucz)
        else:
            zip_bajty = b''.join(open(p, 'rb').read() for p in czesci)

        wiersze, bez_numeru = wiersze_z_paczki(zip_bajty)
        print('Pozycji w paczce: %d' % len(wiersze))
        if bez_numeru:
            # Cicho pominięta faktura wygląda tak samo, jak faktura, której nie było.
            print('UWAGA — %d faktur bez numeru KSeF, pominięte:' % len(bez_numeru))
            for n in bez_numeru[:10]:
                print('  %s' % n)
        if not wiersze:
            print('Nie ma czego wczytać.')
            return

        with _lock:
            st = read_json(DATA_F(), {'rev': 0, 'data': None})
            if not isinstance(st.get('data'), dict):
                raise SystemExit('Baza jest pusta — najpierw uruchom serwer i zaloguj się.')
            # Ta sama droga, co przy n8n: ten sam klucz (numer KSeF + numer pozycji),
            # ta sama lista pomijanych dostawców, ten sam rachunek ceny jednostkowej.
            wynik, blad = przyjmij_zakupy(st['data'], wiersze)
        if blad:
            raise SystemExit(blad)
        print('Przyjęte: %d   powtórzone: %d   od pomijanych dostawców: %d'
              % (wynik['przyjete'], wynik['powtorzone'], wynik['pominieci']))
        if wynik['odrzucone']:
            print('Nierozczytane wiersze (%d):' % len(wynik['odrzucone']))
            for x in wynik['odrzucone'][:10]:
                print('  %s' % x)
        return

    pliki = sorted(n for n in os.listdir(DATA_DIR)
                   if n.startswith('zakupy-') and n.endswith('.json'))
    if not pliki:
        print('Nie ma czego czyścić — żadnego pliku zakupów.')
        return
    if not a.wyczysc:
        print('Pliki zakupów (%d):' % len(pliki))
        for n in pliki:
            print('  %-24s %8d B  %d pozycji'
                  % (n, os.path.getsize(os.path.join(DATA_DIR, n)),
                     len(read_json(os.path.join(DATA_DIR, n), {}) or {})))
        print('\nAby je odłożyć do kopii i zacząć import od nowa: sushi zakupy --wyczysc')
        return
    kat = os.path.join(BACKUP_D(), 'zakupy-' + time.strftime('%Y%m%d-%H%M%S'))
    os.makedirs(kat)
    for n in pliki:
        os.rename(os.path.join(DATA_DIR, n), os.path.join(kat, n))
    print('Odłożono %d plików do %s' % (len(pliki), kat))
    print('Zakupy są teraz puste — puść import w n8n od nowa.')


def cmd_users(_a):
    users = read_json(USERS_F(), {})
    if not users:
        print('Brak kont.')
        return
    for e, u in sorted(users.items()):
        print('%-34s %s' % (e, u.get('role', 'viewer')))


class DualStackServer(ThreadingHTTPServer):
    """Nasłuch na IPv4 i IPv6 jednocześnie — subdomeny mikrus.cloud wymagają IPv6."""
    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def cmd_run(a):
    ensure_dirs()
    secret()
    migruj_role()
    if not read_json(USERS_F(), {}):
        print('UWAGA: nie ma żadnego konta. Dodaj je komendą "adduser", '
              'inaczej nikt się nie zaloguje.', file=sys.stderr)
    if a.host in ('0.0.0.0', '::'):
        try:
            srv = DualStackServer(('::', a.port), Handler)
        except OSError:                       # system bez IPv6 — schodzimy do IPv4
            srv = ThreadingHTTPServer(('0.0.0.0', a.port), Handler)
    else:
        srv = ThreadingHTTPServer((a.host, a.port), Handler)
    srv.daemon_threads = True
    ogl_wznow()
    print('Sushi Planner słucha na http://%s:%d  (dane: %s)' % (a.host, a.port, DATA_DIR))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print('\nZatrzymano.')


def main():
    p = argparse.ArgumentParser(description='Sushi Planner — serwer')
    sub = p.add_subparsers(dest='cmd')

    sub.add_parser('init', help='utwórz katalog danych i klucz sesji').set_defaults(fn=cmd_init)

    q = sub.add_parser('adduser', help='dodaj konto')
    q.add_argument('email')
    q.add_argument('role', nargs='?', default='staff', choices=list(ROLES))
    q.set_defaults(fn=cmd_adduser)

    q = sub.add_parser('passwd', help='zmień hasło')
    q.add_argument('email')
    q.set_defaults(fn=cmd_passwd)

    q = sub.add_parser('deluser', help='usuń konto')
    q.add_argument('email')
    q.set_defaults(fn=cmd_deluser)

    sub.add_parser('users', help='lista kont').set_defaults(fn=cmd_users)

    z = sub.add_parser('zakupy', help='pliki zakupów: podgląd, wczytanie paczki, czyszczenie')
    z.add_argument('--wyczysc', action='store_true', help='odłóż wszystkie do kopii')
    z.add_argument('--paczka', nargs='+', metavar='PLIK',
                   help='wczytaj paczkę eksportową z KSeF (części podaj po kolei)')
    z.add_argument('--klucz', metavar='PLIK',
                   help='plik ksef-RRRR-MM-klucz.json do odszyfrowania paczki')
    z.set_defaults(fn=cmd_zakupy)

    q = sub.add_parser('sprzedaz', help='pliki sprzedaży: podgląd i czyszczenie')
    q.add_argument('--wyczysc', action='store_true',
                   help='odłóż pliki sprzedaży do kopii i zacznij od zera')
    q.add_argument('--od', metavar='RRRR-MM-DD',
                   help='czyść tylko sprzedaż od tego dnia w górę (wcześniejsza zostaje)')
    q.set_defaults(fn=cmd_sprzedaz)

    q = sub.add_parser('token', help='klucz dla n8n do wysyłania sprzedaży')
    q.add_argument('--nowy', action='store_true', help='wygeneruj nowy i unieważnij stary')
    q.set_defaults(fn=cmd_token)

    q = sub.add_parser('run', help='uruchom serwer')
    q.add_argument('--port', type=int, default=int(os.environ.get('PORT', 8080)))
    q.add_argument('--host', default='0.0.0.0')
    q.set_defaults(fn=cmd_run)

    a = p.parse_args()
    if not getattr(a, 'fn', None):
        p.print_help()
        sys.exit(1)
    a.fn(a)


if __name__ == '__main__':
    main()
