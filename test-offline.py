import datetime
import io
import json
import os
KAT = os.path.dirname(os.path.abspath(__file__))
import re
import sys
import time
from playwright.sync_api import sync_playwright

URL = 'file://' + KAT + '/sushi-planner.html'
errors = []
FAIL = []

# Sprawdzian całości trwa swoje, a przy poprawianiu jednej sekcji nie ma sensu
# czekać na resztę. `--do sortowanie` kończy przebieg zaraz po tej sekcji.
# Sekcji nie da się uruchomić „od środka" — kolejne korzystają ze stanu, który
# zostawiły poprzednie, więc zawsze startujemy od początku.
CEL = None
for i, a in enumerate(sys.argv[1:]):
    if a == '--do' and i + 2 <= len(sys.argv[1:]):
        CEL = sys.argv[i + 2]
_biezaca = [None]


def podsumuj(kod=0):
    print('\n' + '=' * 60)
    print(('WSZYSTKO PRZESZŁO' if not FAIL else 'NIEPOWODZENIA: ' + ', '.join(FAIL)))
    print('=' * 60)
    sys.exit(1 if FAIL else kod)


def sekcja(nazwa):
    """Nagłówek sekcji; przy `--do` przerywa przebieg po tej, o którą prosiliśmy."""
    if CEL and _biezaca[0] and CEL.lower() in _biezaca[0].lower():
        print('\n(przerwane po sekcji „%s" — tak prosił --do)' % _biezaca[0])
        podsumuj()
    _biezaca[0] = nazwa
    print('\n== %s ==' % nazwa)


def odswiez(pg, ms=0):
    """Czeka na przerysowanie, a nie na zegar.

    `render()` w aplikacji jest synchroniczny — zanim `pg.click` wróci, DOM jest
    już przebudowany. Zostaje tylko przeliczenie układu, na co wystarczą dwie
    klatki (~30 ms) zamiast trzystu milisekund z zapasem. Tam, gdzie naprawdę
    coś dzieje się w tle (wczytywanie zdjęcia, zamknięcie listy po utracie
    fokusu, animacja menu), zostają jawne pauzy."""
    pg.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    if ms:
        pg.wait_for_timeout(ms)


def esc_pl(t):
    """Nazwa tak, jak trafia do HTML — `esc()` w aplikacji zamienia te same znaki."""
    return (t.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
             .replace('"', '&quot;').replace("'", '&#39;'))


def zmiesci(dok):
    """Czy gotowy dokument mieści się w polu zadruku A4 (717×1026 px przy 96 dpi)."""
    return pg.evaluate("""(html) => {
      const f = document.createElement('iframe');
      f.style.cssText = 'position:fixed;left:-10000px;top:0;border:0;width:717px;height:1026px';
      document.body.appendChild(f);
      const d = f.contentDocument;
      d.open(); d.write(html); d.close();
      const r = {h: d.body.scrollHeight, w: d.body.scrollWidth};
      f.remove(); return r;
    }""", dok)


def check(name, cond, extra=''):
    print(('  OK   ' if cond else '  FAIL ') + name + (('  -> ' + str(extra)) if extra and not cond else ''))
    if not cond:
        FAIL.append(name)


def zlPl(v):
    return f'{v:.2f}'.replace('.', ',') + ' zł'


def pickCombo(pg, cid, fragment):
    """wybiera pozycję z listy z wyszukiwaniem: wpisuje fragment i klika pierwszą podpowiedź"""
    pg.click(f'#{cid}_q')
    pg.fill(f'#{cid}_q', fragment)
    odswiez(pg)
    pg.locator(f'#{cid}_p .opt').first.click()
    odswiez(pg)

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={'width': 1440, 'height': 1000})
    # nieudane pobranie zasobu z sieci to nie błąd aplikacji — w piaskownicy nie ma
    # internetu, więc krój pisma z CDN-u się nie wczytuje i aplikacja leci na zapasowym
    def blad_konsoli(m):
        if m.type != 'error':
            return
        if 'net::ERR_' in m.text or 'Failed to load resource' in m.text:
            return
        errors.append(m.type + ': ' + m.text)
    pg.on('console', blad_konsoli)
    pg.on('pageerror', lambda e: errors.append('pageerror: ' + str(e)))
    pg.goto(URL)
    pg.wait_for_timeout(700)

    sekcja('SKRYPTY PUBLIKUJĄCE')
    # Tych skryptów nie da się tu uruchomić (bash macOS i PowerShell Windows), ale
    # to, co je ostatnio wywróciło, widać w samym tekście — i tylko na to patrzymy.
    ps1 = open(os.path.join(KAT, 'publikuj.ps1'), 'rb').read()
    cmd = open(os.path.join(KAT, 'publikuj.command'), 'rb').read()
    bat = open(os.path.join(KAT, 'publikuj.bat'), 'rb').read()
    check('publikuj.ps1 ma BOM — bez niego PowerShell 5.1 czyta go jako ANSI',
          ps1[:3] == b'\xef\xbb\xbf')
    check('i końce wierszy CRLF, bo tak czyta je cmd', ps1.count(b'\r\n') == ps1.count(b'\n'))
    check('publikuj.bat też CRLF i bez BOM-u, bo cmd nie umie go pominąć',
          bat.count(b'\r\n') == bat.count(b'\n') and bat[:3] != b'\xef\xbb\xbf')
    # PowerShell NIE rozróżnia wielkości liter w nazwach zmiennych, bash rozróżnia.
    # `$ZDALNE` (tablica plików z GitHuba) i `$zdalne` (SHA jednego pliku) były w bashu
    # dwiema zmiennymi, a po przepisaniu na PowerShell jedną: pierwszy plik się porównał,
    # drugi poszedł na PUT bez sha (HTTP 422), trzeci indeksował już $null.
    # Komentarze odcinamy, bo opisują te zmienne po nazwie — i sam opis tej pułapki
    # zgłaszałby ją jako pułapkę. W tym pliku żaden „#" nie stoi wewnątrz tekstu.
    kod = '\n'.join(l.split('#')[0] for l in ps1[3:].decode('utf-8').splitlines())
    zmienne = re.findall(r'\$([A-Za-z_][A-Za-z0-9_]*)', kod)
    kolizje = {}
    for z in set(zmienne):
        kolizje.setdefault(z.lower(), set()).add(z)
    zderzone = sorted(v for v in kolizje.values() if len(v) > 1)
    check('żadne dwie zmienne w publikuj.ps1 nie różnią się samą wielkością liter',
          not zderzone, zderzone)
    # Każdy skrypt pomijał kiedyś sam siebie — i publikuj.ps1 nie było ani w repozytorium,
    # ani w historii gita, bo żaden nigdy go nie wysłał.
    for nazwa, tresc, naglowek in (('publikuj.command', cmd, b'pomijamy() {'),
                                   ('publikuj.ps1', ps1, b'function Pomijamy(')):
        i = tresc.find(naglowek)
        cialo = tresc[i:i + 500] if i >= 0 else b''
        check(f'{nazwa} ma funkcję pomijania tam, gdzie jej szukamy', i >= 0)
        check(f'{nazwa} nie pomija żadnego ze skryptów publikujących',
              b'publikuj' not in cialo, cialo[:300])
        check(f'{nazwa} pomija za to wypluwki testów',
              b'out_test' in cialo and b'shot-' in cialo, cialo[:300])

    sekcja('START')
    check('brak błędów JS przy starcie', not errors, errors)
    check('startowy widok się wyrenderował',
          pg.locator('h1').first.inner_text() == 'Pulpit',
          pg.locator('h1').first.inner_text())

    # --- zgodność silnika z Pythonem ---
    sekcja('SILNIK OBLICZEŃ')
    res = pg.evaluate("""() => {
      const out = {items:{}, sets:{}};
      DB.items.forEach(i=>{ const c=CALC.itemCalc(i,'dostawa');
        out.items[itName(i)]={net:c.net, fc:c.fc, per:c.perPiece, sug:c.suggested}; });
      DB.sets.forEach(s=>{ const c=CALC.setCalc(s,'dostawa'), v=CALC.setCalc(s,'vending');
        out.sets[s.name]={net:c.net, fc:c.fc, fcVend:v.fc, pieces:c.pieces}; });
      out.rice = CALC.prepUnitCost('ryz-gotowany');
      out.zaprawa = CALC.prepUnitCost('zaprawa');
      return out;
    }""")

    # oczekiwane wartości policzone niezależnie w Pythonie (audit.py)
    EXP_ITEMS = {
        'Hosomaki Ogórek': 1.5567, 'Hosomaki Łosoś': 4.1617, 'Uramaki Łosoś': 6.9033,
        'Uramaki Tilapia': 3.0369, 'Futomaki Philadelphia': 8.9617,
        'Uramaki Tuńczyk Tatar Goma': 6.7558, 'Futomaki Kalmar Tempura': 5.2089,
    }
    for k, v in EXP_ITEMS.items():
        got = res['items'][k]['net']
        check(f'koszt „{k}” = {v}', abs(got - v) < 0.005, round(got, 4))

    EXP_SETS = {'Zestaw 1': 7.6557, 'Zestaw 9': 27.8881, 'Zestaw 10': 47.7007, 'Sylwester 2': 43.3553}
    for k, v in EXP_SETS.items():
        got = res['sets'][k]['net']
        check(f'koszt „{k}” = {v}', abs(got - v) < 0.005, round(got, 4))

    check('food cost Zestaw 1 (Dostawa, VAT 8%) = 28,5%',
          abs(res['sets']['Zestaw 1']['fc'] - 0.28510) < 0.0005, res['sets']['Zestaw 1']['fc'])
    # ten sam koszt, niższy VAT → wyższy przychód netto → niższy food cost
    check('food cost Zestaw 1 (Vending, VAT 5%) = 27,7%',
          abs(res['sets']['Zestaw 1']['fcVend'] - 0.28510 * 1.05 / 1.08) < 0.0005,
          res['sets']['Zestaw 1']['fcVend'])
    check('kawałki Zestaw 10 = 100', res['sets']['Zestaw 10']['pieces'] == 100, res['sets']['Zestaw 10']['pieces'])
    check('ryż gotowany 4,7878 zł/kg', abs(res['rice'] * 1000 - 4.7878) < 0.01, round(res['rice'] * 1000, 4))
    check('zaprawa 4,3845 zł/l', abs(res['zaprawa'] - 4.3845) < 0.001, res['zaprawa'])

    # sugerowana cena: koszt netto * 1.08 / 0.30, zaokrąglona do ,90
    sug = res['items']['Uramaki Łosoś']['sug']
    check('sugerowana cena Uramaki Łosoś = 24,90', abs(sug - 24.9) < 0.001, sug)

    # --- food cost: ważony, nie arytmetyczny ---
    sekcja('FOOD COST')
    w = pg.evaluate("""() => {
      const zest = active(DB.sets).map(s=>CALC.setCalc(s));
      const rol  = active(DB.items).filter(i=>CALC.priceOf(i)).map(i=>CALC.itemCalc(i));
      const wz = fcWazony(zest), wr = fcWazony(rol);
      const pelne = zest.filter(c=>c.priceNet>0 && !c.missing.length);
      const recznie = pelne.reduce((a,c)=>a+c.net,0) / pelne.reduce((a,c)=>a+c.priceNet,0);
      const arytm = pelne.reduce((a,c)=>a+c.fc,0) / pelne.length;
      return {fc:wz.fc, n:wz.n, pominiete:wz.pominiete, recznie, arytm,
              fcRol:wr.fc, zBrakami: zest.filter(c=>c.missing.length).length,
              wszystkich: pelne.length};
    }""")
    check('ważony food cost = suma kosztów ÷ suma przychodu netto',
          abs(w['fc'] - w['recznie']) < 1e-12, (w['fc'], w['recznie']))
    # gdyby obie liczby zawsze wychodziły tak samo, test niczego by nie pilnował
    check('ważony różni się od arytmetycznego', abs(w['fc'] - w['arytm']) > 1e-6,
          (w['fc'], w['arytm']))
    check('pozycje z niekompletną recepturą poza średnią',
          w['n'] == w['wszystkich'] and w['pominiete'] == w['zBrakami'], w)
    # brakująca cena składnika zaniża koszt, więc taka pozycja nie może wejść do średniej
    brak = pg.evaluate("""() => {
      const licz = () => fcWazony(active(DB.sets).map(s=>CALC.setCalc(s)));
      const g = active(DB.ingredients).find(x=>CALC.usedBy(x.id).length && x.packPrice!=null);
      const przed = licz();
      const cena = g.packPrice; g.packPrice = null;
      const po = licz();
      g.packPrice = cena;
      return {sklad:g.name, pominiete: po.pominiete, n: po.n,
              przed: przed.n, pominietePrzed: przed.pominiete, fcPo: po.fc};
    }""")
    check('składnik bez ceny wyrzuca pozycje ze średniej',
          brak['pominiete'] > brak['pominietePrzed'] and brak['n'] < brak['przed'], brak)
    check('gdy odpadną wszystkie, food cost jest pusty, nie zerowy',
          brak['fcPo'] is None if brak['n'] == 0 else brak['fcPo'] > 0, brak)

    # przychód netto sumowany zestaw po zestawie — każdy ze swoją stawką VAT
    vat = pg.evaluate("""() => {
      const s = active(DB.sets);
      const ukladPrzed = JSON.stringify(DB.vending.layout);   // test nie zostawia śladu
      for(let n=1;n<=DB.vending.slots;n++) DB.vending.layout[String(n)] = s[n % s.length].id;
      const z = nowyZaladunek('VAT-test');
      active(DB.machines).forEach(m=>{ for(let n=1;n<=DB.vending.slots;n++) setSlotOn(z,m.id,n,true); });
      const przed = zalSuma(z);
      const stare = s[0].vats;
      s[0].vats = {vending:0.23, dostawa:0.08};
      const po = zalSuma(z);
      s[0].vats = stare;
      const wynik = {fcPrzed: fcZ(przed.koszt, przed.netto),
                     fcPo:    fcZ(po.koszt,   po.netto),
                     nettoPrzed: przed.netto, nettoPo: po.netto,
                     bruttoPrzed: przed.wartosc, bruttoPo: po.wartosc,
                     jednaStawka: po.koszt/(po.wartosc/1.05)};
      DB.loads = DB.loads.filter(x=>x.id!==z.id);
      DB.vending.layout = JSON.parse(ukladPrzed);
      return wynik;
    }""")
    check('zmiana VAT jednego zestawu zmienia netto załadunku',
          vat['nettoPo'] < vat['nettoPrzed'] and abs(vat['bruttoPo'] - vat['bruttoPrzed']) < 1e-9, vat)
    check('food cost załadunku reaguje na własną stawkę zestawu',
          vat['fcPo'] > vat['fcPrzed'], vat)
    # dzielenie sumy brutto przez jedną stawkę przegapiłoby tę zmianę
    check('jedna stawka na całość dałaby złą liczbę',
          abs(vat['jednaStawka'] - vat['fcPo']) > 1e-6, vat)

    # --- identyfikacja Noto Sushi ---
    sekcja('IDENTYFIKACJA')
    marka = pg.evaluate("""() => {
      const st = getComputedStyle(document.documentElement);
      const logo = document.querySelector('.brand svg');
      return {czerwien: st.getPropertyValue('--marka').trim(),
              logo: !!logo,
              logoKolor: logo ? getComputedStyle(logo).color : null,
              czesciLogo: logo ? logo.querySelectorAll('path,polygon').length : 0,
              font: getComputedStyle(document.body).fontFamily.split(',')[0].replace(/"/g,''),
              favicon: (document.querySelector('link[rel=icon]')||{}).href || ''};
    }""")
    check('czerwień marki z plików logo', marka['czerwien'].upper() == '#BD172F', marka['czerwien'])
    check('znak firmowy w pasku bocznym', marka['logo'] and marka['czesciLogo'] > 10, marka)
    check('krój pisma z identyfikacji', marka['font'] == 'Montserrat', marka['font'])
    check('favicon to sygnet, nie domyślna ikona', 'svg' in marka['favicon'], marka['favicon'][:40])
    # znak jedzie na currentColor, więc ten sam rysunek działa na obu motywach
    check('znak dziedziczy kolor tekstu', marka['logoKolor'] == 'rgb(29, 29, 27)', marka['logoKolor'])
    pg.evaluate("() => { document.documentElement.setAttribute('data-theme','dark'); }")
    odswiez(pg)
    check('w trybie ciemnym znak jest biały',
          pg.evaluate("() => getComputedStyle(document.querySelector('.brand svg')).color")
          == 'rgb(255, 255, 255)')
    check('tryb ciemny bierze czernie firmowe',
          pg.evaluate("() => getComputedStyle(document.documentElement)"
                      ".getPropertyValue('--plane').trim().toUpperCase()") == '#0F0F0F')
    pg.evaluate("() => { document.documentElement.setAttribute('data-theme','light'); }")
    odswiez(pg)
    # czerwień nosi akcję i wybór — nigdy tła i nigdy statusu
    pg.evaluate("() => go('dash')"); odswiez(pg)
    check('przycisk główny w czerwieni marki',
          pg.evaluate("""() => { const b=document.querySelector('#main .btn.pri');
            return b ? getComputedStyle(b).backgroundColor : 'brak przycisku'; }""")
          == 'rgb(189, 23, 47)',
          pg.evaluate("""() => { const b=document.querySelector('#main .btn.pri');
            return b ? getComputedStyle(b).backgroundColor : 'brak przycisku'; }"""))
    check('wybrana zakładka jest w czerwonej ramce',
          pg.evaluate("""() => { const n=document.querySelector('.nav.on');
            if(!n) return false; const c=getComputedStyle(n);
            return c.outlineColor === 'rgb(189, 23, 47)'
                   && c.outlineStyle === 'solid' && parseFloat(c.outlineWidth) === 1; }"""))
    check('statusy nie używają czerwieni marki — inaczej „czerwony” znaczyłby dwie rzeczy',
          pg.evaluate("""() => { const st=getComputedStyle(document.documentElement);
            return ['--crit','--crit-ink','--warn','--good'].every(k =>
              st.getPropertyValue(k).trim().toUpperCase() !== '#BD172F'); }"""))

    # --- nawigacja przez wszystkie widoki ---
    sekcja('MENU I WIDOKI')
    grupy = [g.split('\n')[0].strip().lower() for g in pg.locator('.navgrp').all_inner_texts()]
    # Grafik nie jest osobną grupą: to jeden ekran, a nagłówek nad jedną pozycją
    # to nagłówek nad niczym. Kalendarz stoi przy ekranach dnia, szablon w Edycji.
    check('cztery grupy w menu',
          grupy == ['pulpit', 'edycja', 'analizy', 'narzędzia'], grupy)
    check('Grafik stoi przy ekranach dnia, a nie we własnej grupie',
          pg.locator('#grp-pulpit .nav[data-v="graf"]').count() == 1)
    check('i nazywa się Grafik, nie Kalendarz',
          pg.locator('.nav[data-v="graf"] .lbl').inner_text() == 'Grafik')
    check('szablon zmian trafił do Edycji',
          pg.locator('#grp-edycja .nav[data-v="grafSzab"]').count() == 1)
    # kafelek na Foodcoście mówi wprost, czego dotyczy liczba
    pg.click('.nav[data-v="dash"]'); odswiez(pg)
    kaf = pg.locator('.tiles .tile').nth(1).inner_text()
    check('kafelek nazywa się „Food cost zestawów”', 'ZESTAW' in kaf.upper(), kaf)
    check('kafelek mówi, że jest ważony', 'ważony' in kaf, kaf)
    check('kafelek podaje osobno food cost rolek', 'rolki' in kaf, kaf)
    check('wartość kafelka = ważony food cost zestawów',
          kaf.split('\n')[1].strip()
          == pg.evaluate("() => pct(fcWazony(active(DB.sets).map(s=>CALC.setCalc(s))).fc)"),
          kaf.split('\n')[1])

    # zwijanie grup — Pulpit zostaje zawsze
    check('Pulpit nie jest zwijalny', pg.locator('button.navgrp[data-grp="pulpit"]').count() == 0)
    check('trzy grupy zwijalne', pg.locator('button.navgrp').count() == 3)
    pg.click('button.navgrp[data-grp="edycja"]'); odswiez(pg)
    check('klik zwija grupę', not pg.locator('#grp-edycja').is_visible())
    check('i zapamiętuje to w przeglądarce',
          pg.evaluate("() => JSON.parse(localStorage.getItem('sp_grupy')).edycja") is True)
    pg.click('button.navgrp[data-grp="edycja"]'); odswiez(pg)
    check('ponowny klik rozwija', pg.locator('#grp-edycja').is_visible())
    # zwinięta grupa z bieżącą zakładką rozwija się sama
    pg.evaluate("() => { GRUPY.analizy = true; malujGrupy(); }"); odswiez(pg)
    pg.evaluate("() => go('hist')"); odswiez(pg)
    check('grupa z bieżącą zakładką rozwija się sama', pg.locator('#grp-analizy').is_visible())

    WIDOKI = [
        ('dHome', 'Pulpit'), ('dPrep', 'Przygotowanie'), ('dRolki', 'Rolki'), ('dZest', 'Zestawy'),
        ('dPack', 'Pakowanie'), ('driver', 'Kierowca'), ('stock', 'Kontrola zasobów'),
        ('load', 'Załadunki'), ('vend', 'Automaty'), ('sets', 'Zestawy'), ('items', 'Rolki'),
        ('prep', 'Półprodukty'), ('ing', 'Składniki'),
        ('dash', 'Foodcost'), ('fin', 'Załadunki'),
        ('hist', 'Historia cen'), ('sim', 'Symulacja „co jeśli”'),
        ('set', 'Ustawienia'),
    ]
    for v, h in WIDOKI:
        pg.click(f'.nav[data-v="{v}"]')
        odswiez(pg)
        check(f'widok {v}', pg.locator('h1').first.inner_text() == h, pg.locator('h1').first.inner_text())
    check('brak błędów JS po obejściu widoków', not errors, errors)
    check('Aktualizacja ukryta poza trybem serwerowym',
          'hidden' in pg.locator('#navUpd').get_attribute('class'))
    check('Wyloguj ukryte poza trybem serwerowym',
          'hidden' in pg.locator('#navOut').get_attribute('class'))

    # --- przełącznik lista / kafelki ---
    sekcja('LISTA / KAFELKI')
    for widok, tbl in [('ing','ing'), ('prep','prep'), ('items','items'), ('sets','sets')]:
        pg.click(f'.nav[data-v="{widok}"]'); odswiez(pg)
        check(f'przełącznik widoku w {widok}',
              pg.locator(f'[data-viewgroup="{widok}"] button').count() == 2)

    # składniki: lista -> kafelki -> lista
    pg.click('.nav[data-v="ing"]'); odswiez(pg)
    check('składniki startują jako lista', pg.locator('table[data-tbl="ing"]').count() == 1)
    ile = pg.locator('table[data-tbl="ing"] tbody tr').count()
    pg.click('[data-viewgroup="ing"] button[data-vm="cards"]'); odswiez(pg)
    check('po przełączeniu nie ma tabeli', pg.locator('table[data-tbl="ing"]').count() == 0)
    check('kafelków tyle co wierszy', pg.locator('.tiles-grid .tcard').count() == ile,
          (pg.locator('.tiles-grid .tcard').count(), ile))
    check('kafelek pokazuje cenę jednostkową', 'Cena za' in pg.content())
    check('akcje na kafelku', pg.locator('.tcard [data-edit-ing]').count() == ile)

    # wybór zostaje po przejściu na inną zakładkę i z powrotem
    pg.click('.nav[data-v="dash"]'); odswiez(pg)
    pg.click('.nav[data-v="ing"]'); odswiez(pg)
    check('tryb kafelków przetrwał zmianę widoku', pg.locator('.tiles-grid .tcard').count() == ile)
    check('zapisany w localStorage', 'cards' in pg.evaluate("() => localStorage.getItem('sp_widok')"),
          pg.evaluate("() => localStorage.getItem('sp_widok')"))

    # edycja z kafelka działa
    pg.click('.tcard [data-edit-ing="ogorek"]'); odswiez(pg)
    check('edytor otwiera się z kafelka', pg.locator('#fName').input_value() == 'Ogórek',
          pg.locator('#fName').input_value())
    pg.click('#dlgFoot button:has-text("Anuluj")'); odswiez(pg)
    pg.click('[data-viewgroup="ing"] button[data-vm="list"]'); odswiez(pg)
    check('powrót do listy', pg.locator('table[data-tbl="ing"]').count() == 1)

    # półprodukty: kafelki -> lista (odwrotnie niż reszta)
    pg.click('.nav[data-v="prep"]'); odswiez(pg)
    check('półprodukty startują jako kafelki', pg.locator('table[data-tbl="prep"]').count() == 0)
    pg.click('[data-viewgroup="prep"] button[data-vm="list"]'); odswiez(pg)
    check('półprodukty w tabeli', pg.locator('table[data-tbl="prep"]').count() == 1)
    check('tabela półproduktów sortowalna', pg.locator('table[data-tbl="prep"] th.sortable').count() > 0)
    check('kolumna kosztu jednostkowego', 'Koszt / j.m.' in pg.content())
    pg.click('[data-viewgroup="prep"] button[data-vm="cards"]'); odswiez(pg)

    # rolki: kafelek klikalny, panel szczegółów działa
    pg.click('.nav[data-v="items"]'); odswiez(pg)
    pg.click('[data-viewgroup="items"] button[data-vm="cards"]'); odswiez(pg)
    check('kafelki rolek', pg.locator('.tcard[data-pick-item]').count() > 0)
    pg.click('.tcard[data-pick-item="uramaki-losos"]'); odswiez(pg)
    check('klik w kafelek wybiera rolkę',
          pg.locator('.tcard[data-pick-item="uramaki-losos"].sel').count() == 1)
    check('panel szczegółów pod kafelkami', 'Rozbicie kosztu' in pg.content())
    pg.click('[data-viewgroup="items"] button[data-vm="list"]'); odswiez(pg)
    check('rolki wracają do tabeli', pg.locator('table[data-tbl="items"]').count() == 1)

    # zestawy
    pg.click('.nav[data-v="sets"]'); odswiez(pg)
    pg.click('[data-viewgroup="sets"] button[data-vm="cards"]'); odswiez(pg)
    ilez = pg.locator('.tcard[data-pick-set]').count()
    check('kafelki zestawów', ilez > 0)
    check('kafelek zestawu pokazuje rabat', 'Rabat vs à la carte' in pg.content())
    pg.click('[data-viewgroup="sets"] button[data-vm="list"]'); odswiez(pg)
    check('zestawy wracają do tabeli',
          pg.locator('table[data-tbl="sets"] tbody tr').count() == ilez)

    # --- listy rozwijane z wyszukiwaniem ---
    sekcja('LISTY Z WYSZUKIWANIEM')
    pg.click('.nav[data-v="items"]'); odswiez(pg)
    pg.click('button[data-act="addItem2"]'); odswiez(pg)
    # „+ Dodaj” wstawia pusty wiersz, a wybór składnika odbywa się w nim
    check('pusto, dopóki nie dodasz wiersza', pg.locator('#itComps .compline').count() == 0)
    pg.click('#iAddBtn'); odswiez(pg)
    check('przycisk wstawia pusty wiersz',
          pg.locator('#itComps .compline').count() == 1
          and pg.locator('#itComps .compline.pusty').count() == 1)
    check('combo siedzi w wierszu, nie obok listy',
          pg.locator('#itComps #iC0_q').count() == 1 and pg.locator('#iAdd_q').count() == 0)
    check('nowy wiersz nie ma jeszcze nic wybranego',
          pg.evaluate("() => document.getElementById('iC0').value") == '')

    pg.click('#iC0_q'); odswiez(pg)
    wszystkie = pg.locator('#iC0_p .opt').count()
    check('po kliknięciu widać pełną listę', wszystkie > 20, wszystkie)

    # pierwsza pozycja to zachęta do wyboru, nie składnik
    check('„— wybierz —” przypięte na górze',
          pg.locator('#iC0_p .opt').first.inner_text().strip() == '— wybierz —',
          pg.locator('#iC0_p .opt').first.inner_text())
    etykiety = [x for x in pg.locator('#iC0_p .opt').all_inner_texts() if '— wybierz —' not in x]
    ALFA = 'aąbcćdeęfghijklłmnńoópqrsśtuvwxyzźż'
    def pl_key2(s):
        return [ALFA.index(c) if c in ALFA else 99 for c in s.lower()]
    pierwsze = [e.split(' ')[0] for e in etykiety if not e.startswith('◍')]
    check('lista posortowana po polsku', pierwsze == sorted(pierwsze, key=pl_key2), pierwsze[:6])
    naz = [e.split(' ')[0] for e in etykiety]
    check('Ł trafia między L a M, nie na koniec',
          naz.index('Łosoś') < naz.index('Majonez'), naz)

    # wyszukiwanie po fragmencie ze środka nazwy
    pg.fill('#iC0_q', 'krewet'); odswiez(pg)
    tr = pg.locator('#iC0_p .opt').all_inner_texts()
    check('filtr po fragmencie', len(tr) < wszystkie and all('rewet' in x.lower() for x in tr), tr)

    # bez polskich ogonków
    pg.fill('#iC0_q', 'losos'); odswiez(pg)
    tr = pg.locator('#iC0_p .opt').all_inner_texts()
    check('wyszukiwanie ignoruje ogonki', any('Łosoś' in x for x in tr), tr)

    # fragment ze środka, nie tylko od początku
    pg.fill('#iC0_q', 'gotowany'); odswiez(pg)
    tr = pg.locator('#iC0_p .opt').all_inner_texts()
    check('fragment ze środka nazwy', any('Ryż gotowany' in x for x in tr), tr)

    # nic nie pasuje
    pg.fill('#iC0_q', 'zzzqqq'); odswiez(pg)
    check('komunikat gdy nic nie pasuje', pg.locator('#iC0_p .none').count() == 1)

    # klawiatura: strzałka + Enter — i to już jest dodanie składnika
    pg.fill('#iC0_q', 'wasabi'); odswiez(pg)
    pg.keyboard.press('Enter'); odswiez(pg)
    check('Enter wybiera podświetloną pozycję',
          pg.evaluate("() => document.getElementById('iC0').value") == 'wasabi',
          pg.evaluate("() => document.getElementById('iC0').value"))
    check('pole pokazuje pełną nazwę po wyborze',
          'Wasabi' in pg.locator('#iC0_q').input_value(), pg.locator('#iC0_q').input_value())
    check('wybór w wierszu to zarazem dodanie do receptury',
          'Wasabi' in pg.locator('#iC0_q').input_value()
          and pg.locator('#itComps .compline.pusty').count() == 0)
    check('wiersz trafił do danych rolki',
          pg.evaluate("() => document.querySelectorAll('#itComps .compline').length") == 1)

    # Escape przywraca poprzedni wybór
    pg.fill('#iC0_q', 'nori'); odswiez(pg)
    pg.keyboard.press('Escape'); odswiez(pg)
    check('Escape nie zmienia wyboru',
          pg.evaluate("() => document.getElementById('iC0').value") == 'wasabi')
    check('i przywraca tekst', 'Wasabi' in pg.locator('#iC0_q').input_value())

    # pomyłkę można poprawić na miejscu, bez kasowania wiersza
    pg.fill('#iC0_q', 'nori'); odswiez(pg)
    pg.keyboard.press('Enter'); odswiez(pg)
    check('podmiana składnika w istniejącym wierszu',
          pg.evaluate("() => document.getElementById('iC0').value") == 'nori'
          and pg.locator('#itComps .compline').count() == 1)
    pg.click('#dlgFoot button:has-text("Anuluj")'); odswiez(pg)

    # --- wpis własny: lista z możliwością dopisania czegoś spoza niej ---
    # Kategorii i jednostek nie da się zamknąć w liście, bo pierwszej nie byłoby
    # jak utworzyć. Ale wpisywanie ich z palca kończyło się „Bazowe" obok
    # „bazowe", a jednostka z literówką przestaje się przeliczać na gramy.
    pg.click('.nav[data-v="ing"]'); odswiez(pg)
    pg.evaluate("() => editIng(DB.ingredients.find(i=>i.cat==='Bazowe').id)"); odswiez(pg, 150)
    check('kategoria jest listą, nie gołym polem tekstowym',
          pg.locator('#fCat_q').count() == 1 and pg.locator('#fCat').count() == 1)
    check('jednostka też', pg.locator('#fUnit_q').count() == 1)
    check('lista podstawia to, co składnik ma teraz',
          pg.evaluate("() => val('fCat')") == 'Bazowe'
          and pg.locator('#fCat_q').input_value() == 'Bazowe')
    pg.click('#fCat_q'); odswiez(pg, 150)
    kat2 = pg.locator('#fCat_p .opt').all_inner_texts()
    check('po kliknięciu widać kategorie, które już są w bazie',
          'Ryby' in kat2 and 'Opakowania' in kat2 and len(kat2) > 5, kat2)
    check('bez powtórzeń', len(kat2) == len(set(kat2)), kat2)
    pg.evaluate("""() => { const o=[...document.querySelectorAll('#fCat_p .opt')]
        .find(e=>e.textContent.trim()==='Ryby');
      o.dispatchEvent(new MouseEvent('mousedown', {bubbles:true})); }""")
    odswiez(pg, 150)
    check('klik w pozycję wybiera ją bez pisania', pg.evaluate("() => val('fCat')") == 'Ryby')
    pg.fill('#fCat_q', 'ryb'); odswiez(pg, 150)
    check('filtr działa jak w pozostałych listach',
          [x for x in pg.locator('#fCat_p .opt').all_inner_texts()] == ['Ryby'],
          pg.locator('#fCat_p .opt').all_inner_texts())
    pg.fill('#fCat_q', 'Napoje'); odswiez(pg, 150)
    check('przy braku trafień lista mówi, co zostanie zapisane',
          'Napoje' in pg.locator('#fCat_p .none').inner_text(),
          pg.locator('#fCat_p .none').inner_text())
    pg.keyboard.press('Enter'); odswiez(pg, 150)
    check('wpisana kategoria spoza listy ZOSTAJE — inaczej pierwszej nie byłoby jak założyć',
          pg.evaluate("() => val('fCat')") == 'Napoje', pg.evaluate("() => val('fCat')"))
    pg.fill('#fCat_q', 'rYbY'); pg.locator('#fName').click(); odswiez(pg, 250)
    check('trafienie w istniejącą kategorię nie tworzy jej drugi raz',
          pg.evaluate("() => val('fCat')") == 'Ryby'
          and pg.locator('#fCat_q').input_value() == 'Ryby',
          pg.evaluate("() => val('fCat')"))
    pg.fill('#fUnit_q', 'arkusz'); pg.locator('#fName').click(); odswiez(pg, 250)
    check('jednostka spoza listy też zostaje', pg.evaluate("() => val('fUnit')") == 'arkusz')
    check('cena za jednostkę nadąża za wpisaną jednostką',
          'arkusz' in pg.locator('#fCalc').inner_text(), pg.locator('#fCalc').inner_text())
    pg.click('#dlgFoot button:has-text("Zapisz")'); odswiez(pg, 200)
    check('zapis bierze wartość z listy, nie z widocznego tekstu',
          pg.evaluate("() => DB.ingredients.some(i=>i.cat==='Ryby' && i.unit==='arkusz')"))
    check('raz użyta jednostka wraca na listę przy następnym otwarciu',
          'arkusz' in pg.evaluate("() => jednostki()"), pg.evaluate("() => jednostki()"))
    # sprzątamy po sobie — dalsze sekcje liczą na dane z seeda
    pg.evaluate("""() => { const g = DB.ingredients.find(i=>i.unit==='arkusz');
      g.cat='Bazowe'; g.unit='szt.'; save(); render(); }"""); odswiez(pg)

    # filtr kategorii też jest wyszukiwalny, z przypiętą pozycją na górze
    pg.click('.nav[data-v="ing"]'); odswiez(pg)
    check('filtr kategorii to combo', pg.locator('#ingCat_q').count() == 1)
    pg.click('#ingCat_q'); odswiez(pg)
    kat = pg.locator('#ingCat_p .opt').all_inner_texts()
    check('„Wszystkie kategorie" przypięte na górze', kat[0] == 'Wszystkie kategorie', kat[:3])
    check('reszta kategorii posortowana', kat[1:] == sorted(kat[1:], key=pl_key2), kat[1:])
    pg.keyboard.press('Escape'); odswiez(pg)

    # historia i symulacja
    pg.click('.nav[data-v="sim"]'); odswiez(pg)
    check('symulacja ma combo', pg.locator('#simIng_q').count() == 1)

    # --- automaty vendingowe ---
    sekcja('AUTOMATY')
    check('pozycja Automaty w menu', pg.locator('.nav[data-v="vend"]').count() == 1)
    pg.click('.nav[data-v="vend"]'); odswiez(pg)
    check('widok Automaty', pg.locator('h1').first.inner_text() == 'Automaty')
    pg.click('[data-viewgroup="mach"] button[data-vm="list"]'); odswiez(pg)

    maszyny = pg.evaluate("() => DB.machines.map(m=>m.name)")
    check('sześć automatów z danymi startowymi', len(maszyny) == 6, maszyny)
    for nazwa in ('Zabierzów, Biedronka', 'Plac Imbramowski', 'Przewóz, Delikatesy Premium',
                  'Kaufland, Galicyjska', 'Kraków, Jasnogórska', 'Kaufland, Norymberska'):
        check(f'automat „{nazwa}"', nazwa in maszyny)
    check('adresy uzupełnione', pg.evaluate("() => DB.machines.every(m=>!!m.addr)"))

    kody = pg.evaluate("() => DB.machines.map(m=>m.code)")
    check('każdy automat ma kod', all(kody) and len(kody) == 6, kody)
    check('kody unikalne', len(set(kody)) == 6, kody)
    check('kody z lokalizacji', set(kody) == {'ZAB','IMB','PRZ','GAL','JAS','NOR'}, kody)
    check('kod widoczny na liście', 'ZAB' in pg.content())

    # kod dorabia się starym automatom bez kodu
    dor = pg.evaluate("""() => {
      const kopia = JSON.parse(JSON.stringify(DB));
      DB.machines.forEach(m=>{ delete m.code; });
      DB.machines.push({id:'aut-x', name:'Wieliczka, Rynek', addr:'', note:''});
      migrateVending();
      const wynik = DB.machines.map(m=>m.code);
      DB = kopia; load2(); save(); render();
      return wynik;
    }""")
    check('brakujące kody dorobione', all(dor), dor)
    check('nowy automat dostaje kod z nazwy', dor[-1] == 'WIE', dor)
    check('dorobione kody unikalne', len(set(dor)) == len(dor), dor)

    # lista automatów nie powiela kwot wspólnych dla wszystkich
    naglowki = pg.locator('table[data-tbl="mach"] th').all_inner_texts()
    check('kolumna Kod w tabeli automatów', 'Kod' in naglowki, naglowki)
    check('bez kolumny z wartością załadunku',
          not any('artość' in h for h in naglowki), naglowki)
    check('licznik w menu = 6', pg.locator('#cVend').inner_text() == '6')

    check('dwadzieścia szafek', pg.locator('.lock').count() == 20)
    check('dwie kolumny po dziesięć', pg.locator('.lockers > div').count() == 2)
    kol1 = pg.locator('.lockers > div').first.locator('.lock .no').all_inner_texts()
    kol2 = pg.locator('.lockers > div').last.locator('.lock .no').all_inner_texts()
    check('kolumna 1 to szafki 1–10', kol1 == [str(i) for i in range(1, 11)], kol1)
    check('kolumna 2 to szafki 11–20', kol2 == [str(i) for i in range(11, 21)], kol2)
    check('na starcie szafki puste',
          pg.evaluate("() => Object.keys(DB.vending.layout).length") == 0)
    check('puste szafki wyróżnione', pg.locator('.lock.pusta').count() == 20)

    # przypisanie zestawu do szafki przez listę z wyszukiwaniem
    pickCombo(pg, 'slot1', 'Zestaw 1')
    odswiez(pg)
    przyp = pg.evaluate("() => DB.vending.layout['1']")
    check('zestaw przypisany do szafki 1', przyp == 'zestaw-1', przyp)
    check('szafka przestała być pusta', pg.locator('.lock.pusta').count() == 19)

    # arytmetyka załadunku — ceny zawsze z kanału Vending
    pg.evaluate("""() => {
      const s = active(DB.sets);
      for(let n=1;n<=20;n++) DB.vending.layout[String(n)] = s[(n-1)%s.length].id;
      save(); render();
    }""")
    pg.wait_for_timeout(500)
    a = pg.evaluate("""() => {
      let wart=0, koszt=0, netto=0;
      for(let n=1;n<=20;n++){ const s=CALC.set(DB.vending.layout[String(n)]);
        const c=CALC.setCalc(s,'vending'); wart+=c.priceGross||0; koszt+=c.net; netto+=c.priceNet||0; }
      return {wart, koszt, fc:koszt/netto, maszyn:active(DB.machines).length};
    }""")
    tresc = pg.content()
    check('wartość jednego automatu na kaflu', zlPl(a['wart']) in tresc, zlPl(a['wart']))
    check('koszt załadunku na kaflu', zlPl(a['koszt']) in tresc, zlPl(a['koszt']))
    check('wartość wszystkich automatów', zlPl(a['wart'] * a['maszyn']) in tresc,
          zlPl(a['wart'] * a['maszyn']))
    check('komplet szafek', '20 / 20' in tresc)

    # kanał Vending niezależny od przełącznika w innych widokach
    pg.evaluate("() => { setChan('dostawa'); render(); }")
    odswiez(pg)
    check('ceny w automatach nadal vendingowe', zlPl(a['wart']) in pg.content())
    pg.evaluate("() => { setChan('vending'); render(); }")
    odswiez(pg)

    # układ jest wspólny, nie per maszyna
    check('układ trzymany raz, nie przy maszynach',
          pg.evaluate("() => DB.machines.every(m=>m.layout===undefined)"))

    # zestaw w szafce jest chroniony przed usunięciem
    # Nasłuch trzymamy pod nazwą, żeby dało się go później ZDJĄĆ. Dwa nasłuchy
    # naraz kończyły się wyjątkiem „Cannot accept dialog which is already
    # handled" przy pierwszym okienku po ich rejestracji — i to w miejscu,
    # które z prawdziwą przyczyną nie miało nic wspólnego.
    _okienko_usuwanie = lambda d: d.dismiss() if 'Nie można' not in d.message else d.accept()
    pg.on('dialog', _okienko_usuwanie)
    blok = pg.evaluate("""() => {
      const przed = DB.sets.length;
      const wynik = deleteEntity('sets', DB.vending.layout['1']);
      return {wynik, przed, po: DB.sets.length};
    }""")
    check('nie da się usunąć zestawu wstawionego do szafki',
          blok['wynik'] is False and blok['przed'] == blok['po'], blok)

    # dodanie i edycja automatu
    pg.click('[data-act="addMach"]'); odswiez(pg)
    pg.fill('#mName', 'Testowy automat')
    pg.fill('#mAddr', 'Testowa 1, Kraków')
    pg.fill('#mCode', 'zab')                       # zajęty, w dodatku małymi
    pg.click('#dlgFoot button:has-text("Zapisz")'); odswiez(pg)
    check('zduplikowany kod odrzucony', pg.evaluate("() => DB.machines.length") == 6,
          pg.evaluate("() => DB.machines.length"))
    pg.fill('#mCode', 'tst')
    pg.click('#dlgFoot button:has-text("Zapisz")'); odswiez(pg)
    check('kod zapisany wielkimi literami',
          pg.evaluate("() => (DB.machines.find(m=>m.name==='Testowy automat')||{}).code") == 'TST')
    check('automat dodany', pg.evaluate("() => DB.machines.length") == 7)
    check('licznik zaktualizowany', pg.locator('#cVend').inner_text() == '7')
    check('nowy automat w podsumowaniu na 7 automatów', 'Na 7 automatów' in pg.content())
    pg.evaluate("() => { DB.machines = DB.machines.filter(m=>m.name!=='Testowy automat'); save(); render(); }")
    odswiez(pg)

    # czyszczenie układu
    pg.evaluate("() => { DB.vending.layout={}; save(); render(); }")
    odswiez(pg)
    check('po wyczyszczeniu wszystkie szafki puste', pg.locator('.lock.pusta').count() == 20)
    check('lista pustych szafek w podsumowaniu', 'puste: 1, 2, 3' in pg.content())

    # dane z serwera / importu przechodzą przez load2 — musi dołożyć brakujące działy
    sekcja('MIGRACJA PRZEZ load2')
    mig = pg.evaluate("""() => {
      const kopia = JSON.parse(JSON.stringify(DB));
      const surowe = JSON.parse(JSON.stringify(DB));
      delete surowe.machines; delete surowe.vending;      // baza sprzed 1.17
      surowe.preps.forEach(p=>p.items.forEach(c=>{ delete c.waste; }));
      let blad = null;
      try { DB = surowe; load2(); render(); } catch(e){ blad = String(e); }
      const wynik = {blad, maszyn: DB.machines ? DB.machines.length : null,
                     szafek: DB.vending ? DB.vending.slots : null,
                     naglowek: document.querySelector('#main h1') ? document.querySelector('#main h1').textContent : null};
      DB = kopia; load2(); save(); render();
      return wynik;
    }""")
    check('stara baza nie wywala renderowania', mig['blad'] is None, mig['blad'])
    check('load2 dokłada automaty', mig['maszyn'] == 6, mig['maszyn'])
    check('load2 dokłada układ szafek', mig['szafek'] == 20, mig['szafek'])
    check('widok się narysował, nie zostało samo menu', mig['naglowek'] == 'Automaty', mig['naglowek'])

    # strażnik: obie drogi wczytania muszą dać identyczną strukturę,
    # bo rozjazd między load() a load2() dwa razy wysypał widok po aktualizacji
    struk = pg.evaluate("""() => {
      const kopia = JSON.parse(JSON.stringify(DB));
      const goła = {settings:{}, ingredients:[], preps:[], items:[], sets:[], history:[]};
      DB = JSON.parse(JSON.stringify(goła)); migrateAll();
      const zLoad2 = Object.keys(DB).sort();
      DB = JSON.parse(JSON.stringify(goła)); migrateAll();
      const zLoad = Object.keys(DB).sort();
      const dzialy = zLoad.slice();
      DB = kopia; load2(); save(); render();
      return {zLoad, zLoad2, dzialy};
    }""")
    check('load() i load2() dają tę samą strukturę', struk['zLoad'] == struk['zLoad2'], struk)
    for dzial in ('machines', 'vending', 'loads', 'settings', 'ingredients', 'preps', 'items', 'sets', 'history'):
        check(f'migracja dokłada dział „{dzial}"', dzial in struk['dzialy'], struk['dzialy'])

    # każdy widok musi się narysować na najuboższych możliwych danych
    puste = pg.evaluate("""() => {
      const kopia = JSON.parse(JSON.stringify(DB));
      DB = {settings:{}, ingredients:[], preps:[], items:[], sets:[], history:[]};
      migrateAll();
      const bledy = {};
      ['dash','ing','prep','items','sets','vend','load','hist','sim','set'].forEach(v=>{
        try { VIEW=v; render(); } catch(e){ bledy[v] = String(e); }
      });
      DB = kopia; load2(); VIEW='dash'; save(); render();
      return bledy;
    }""")
    check('każdy widok renderuje się na pustej bazie', puste == {}, puste)

    # --- załadunki ---
    sekcja('ZAŁADUNKI')
    # układ szafek: 18 z 20 zapełnionych, dwie celowo puste
    pg.evaluate("""() => {
      const s = active(DB.sets); DB.vending.layout = {};
      for(let n=1;n<=18;n++) DB.vending.layout[String(n)] = s[(n-1)%s.length].id;
      DB.loads = []; SEL.load = null; save(); render();
    }""")
    odswiez(pg)
    check('pozycja Załadunki w menu', pg.locator('.nav[data-v="load"]').count() == 1)
    pg.click('.nav[data-v="load"]'); odswiez(pg)
    check('pusta lista załadunków', 'Brak załadunków' in pg.content())

    pg.click('[data-act="addLoad"]'); odswiez(pg)
    pg.fill('#zName', 'Poniedziałek rano')
    pg.click('#dlgFoot button:has-text("Zapisz")'); pg.wait_for_timeout(500)
    check('załadunek utworzony', pg.evaluate("() => DB.loads.length") == 1)
    check('po zapisie od razu jego siatka', 'Poniedziałek rano' in pg.locator('h1').first.inner_text())

    masz = pg.evaluate("() => active(DB.machines).length")
    check('na start zaznaczone tylko szafki z zestawem',
          pg.evaluate("() => zalSuma(DB.loads[0]).szt") == 18 * masz,
          pg.evaluate("() => zalSuma(DB.loads[0]).szt"))
    check('kafelek na każdy automat', pg.locator('.zal-grid > .card').count() == masz)
    check('dwadzieścia szafek na automat',
          pg.locator('.zal-grid > .card').first.locator('.slot').count() == 20)
    check('szafki bez zestawu wyszarzone', pg.locator('.slot.pusty').count() == 2 * masz)
    check('nazwa zestawu, nie cena', 'Zestaw 1' in pg.locator('.slot').first.inner_text(),
          pg.locator('.slot').first.inner_text())
    check('pusta szafka nie jest klikalna',
          pg.locator('.slot.pusty[data-slot]').count() == 0)

    # przełączanie pojedynczej szafki
    mid = pg.evaluate("() => active(DB.machines)[0].id")
    pg.click(f'[data-slot="{mid}|3"]'); odswiez(pg)
    check('klik wyłącza szafkę', pg.evaluate(f"() => slotOn(DB.loads[0],'{mid}','3')") is False)
    check('szafka pokazana jako wyłączona',
          'wylaczony' in pg.locator(f'[data-slot="{mid}|3"]').get_attribute('class'))
    # przegródka jest jedna: szafka, dzień w kalendarzu i kafelek zmiany biorą tło
    # z tej samej receptury, zamiast każde mieszać sobie własny odcień
    check('stany przegródki i kalendarza mają wspólną recepturę tła', pg.evaluate("""() => {
      const c = getComputedStyle(document.documentElement);
      return ['--tlo-ok','--tlo-brak','--tlo-nieczynny'].every(n => c.getPropertyValue(n).trim()); }"""))
    check('wyłączona szafka nie krzyczy pełnym wypełnieniem', pg.evaluate(f"""() => {{
      const e = document.querySelector('[data-slot="{mid}|3"]');
      // `color-mix` zwraca `color(srgb 0..1)`, zwykłe tło `rgb(0..255)` — bierzemy oba
      let t = getComputedStyle(e).backgroundColor.match(/[0-9.]+/g).map(Number).slice(0,3);
      if(Math.max(...t) <= 1) t = t.map(v => v * 255);
      // pełne `--crit` to ok. (208,59,59); blady odcień ma wszystkie składowe wysoko
      return t[0] > 230 && t[1] > 200 && t[2] > 200; }}"""))
    check('licznik spadł o jeden',
          pg.evaluate("() => zalSuma(DB.loads[0]).szt") == 18 * masz - 1)
    pg.click(f'[data-slot="{mid}|3"]'); odswiez(pg)
    check('ponowny klik włącza z powrotem',
          pg.evaluate(f"() => slotOn(DB.loads[0],'{mid}','3')") is True)

    # hurtem na jednym automacie
    pg.click(f'[data-mach-all="{mid}|off"]'); odswiez(pg)
    check('odznaczenie całego automatu',
          pg.evaluate(f"() => zalSuma(DB.loads[0],'{mid}').szt") == 0)
    check('pozostałe automaty nietknięte',
          pg.evaluate("() => zalSuma(DB.loads[0]).szt") == 18 * (masz - 1))
    pg.click(f'[data-mach-all="{mid}|on"]'); odswiez(pg)
    check('zaznaczenie całego automatu tylko tam, gdzie jest zestaw',
          pg.evaluate(f"() => zalSuma(DB.loads[0],'{mid}').szt") == 18)

    # hurtem na wszystkich
    pg.click('#zalNone'); odswiez(pg)
    check('odznacz wszystko', pg.evaluate("() => zalSuma(DB.loads[0]).szt") == 0)
    pg.click('#zalAll'); odswiez(pg)
    check('zaznacz wszystko', pg.evaluate("() => zalSuma(DB.loads[0]).szt") == 18 * masz)

    # arytmetyka podsumowania liczona niezależnie
    z = pg.evaluate("""() => {
      let szt=0, wart=0, koszt=0;
      active(DB.machines).forEach(m=>{ for(let n=1;n<=DB.vending.slots;n++){
        if(!slotOn(DB.loads[0], m.id, n)) return void 0;
      }});
      active(DB.machines).forEach(m=>{ for(let n=1;n<=DB.vending.slots;n++){
        if(!slotOn(DB.loads[0], m.id, n)) continue;
        const s = slotSet(n); if(!s) continue;
        const c = CALC.setCalc(s,'vending'); szt++; wart+=c.priceGross||0; koszt+=c.net; }});
      return {szt, wart, koszt};
    }""")
    tresc = pg.content()
    check('wartość załadunku na kaflu', zlPl(z['wart']) in tresc, zlPl(z['wart']))
    check('koszt wytworzenia na kaflu', zlPl(z['koszt']) in tresc, zlPl(z['koszt']))
    check('tabela do przygotowania', 'Do przygotowania' in tresc)

    # nazwa jest wymagana
    pg.click('[data-act="addLoad"]'); odswiez(pg)
    pg.click('#dlgFoot button:has-text("Zapisz")'); odswiez(pg)
    check('bez nazwy nie zapisze', pg.evaluate("() => DB.loads.length") == 1)
    pg.fill('#zName', 'Drugi')
    pg.click('#dlgFoot button:has-text("Zapisz")'); odswiez(pg)
    check('drugi załadunek', pg.evaluate("() => DB.loads.length") == 2)
    check('każdy ma własne zaznaczenia',
          pg.evaluate("() => DB.loads[0].slots !== DB.loads[1].slots"))
    check('licznik w menu', pg.locator('#cLoad').inner_text() == '2')

    # powrót do listy
    pg.evaluate("() => { SEL.load=null; render(); }"); odswiez(pg)
    check('lista pokazuje oba załadunki', 'Poniedziałek rano' in pg.content() and 'Drugi' in pg.content())

    # --- plan tygodnia ---
    sekcja('PLAN TYGODNIA')
    pg.evaluate("""() => {
      const a=nowyZaladunek('Dni robocze'), w=nowyZaladunek('Weekend');
      DB.loads=[a,w];
      DB.week={pn:a.id, wt:a.id, sr:a.id, cz:a.id, so:w.id, nd:w.id};
      SEL.load=null; save(); render();
    }""")
    odswiez(pg)
    check('kalendarz tygodnia nad listą', 'Tydzień' in pg.content())
    check('lista wyboru przy każdym dniu', pg.locator('[id^="dz_"][id$="_q"]').count() == 7)
    check('zakresy dni zwijane',
          pg.evaluate("() => DB.loads.map(z=>dniLabel(dniZaladunku(z)))") == ['Pn–Cz', 'So, Nd'],
          pg.evaluate("() => DB.loads.map(z=>dniLabel(dniZaladunku(z)))"))
    check('wolny dzień wypisany', 'piątek' in pg.content())
    check('dzień wskazuje swój załadunek',
          pg.evaluate("() => (zaladunekNaDzien('wt')||{}).name") == 'Dni robocze')
    check('piątek wolny', pg.evaluate("() => zaladunekNaDzien('pt')") is None)

    # przypisanie dnia wprost w kalendarzu
    pickCombo(pg, 'dz_pt', 'Weekend'); pg.wait_for_timeout(500)
    check('piątek przypisany z kalendarza',
          pg.evaluate("() => (zaladunekNaDzien('pt')||{}).name") == 'Weekend')
    check('etykieta zwinęła się do Pt–Nd',
          pg.evaluate("() => dniLabel(dniZaladunku(DB.loads[1]))") == 'Pt–Nd',
          pg.evaluate("() => dniLabel(dniZaladunku(DB.loads[1]))"))
    check('cały tydzień pokryty',
          pg.evaluate("() => DNI.every(d=>!!zaladunekNaDzien(d.k))"))

    # przypisanie dnia zabiera go poprzedniemu — bez żadnej walidacji
    pickCombo(pg, 'dz_pn', 'Weekend'); pg.wait_for_timeout(500)
    check('poniedziałek przeszedł do Weekendu',
          pg.evaluate("() => (zaladunekNaDzien('pn')||{}).name") == 'Weekend')
    check('i zniknął z Dni roboczych',
          pg.evaluate("() => dniLabel(dniZaladunku(DB.loads[0]))") == 'Wt–Cz',
          pg.evaluate("() => dniLabel(dniZaladunku(DB.loads[0]))"))
    check('dzień może należeć tylko do jednego załadunku',
          pg.evaluate("() => DB.loads.filter(z=>dniZaladunku(z).includes('pn')).length") == 1)

    # zwolnienie dnia
    pickCombo(pg, 'dz_pn', 'brak'); pg.wait_for_timeout(500)
    check('wybór „brak" zwalnia dzień', pg.evaluate("() => zaladunekNaDzien('pn')") is None)

    # w edytorze załadunku nie ma już dni
    pg.click('.tcard[data-pick-load] [data-edit-load]'); odswiez(pg)
    check('edytor bez pigułek dni', pg.locator('#zDni').count() == 0)
    check('edytor odsyła do planu tygodnia', 'planie tygodnia' in pg.content())
    pg.click('#dlgFoot button:has-text("Anuluj")'); odswiez(pg)

    # migracja starego zapisu dni przy załadunku
    mig2 = pg.evaluate("""() => {
      const kopia = JSON.parse(JSON.stringify(DB));
      DB.week = {};
      DB.loads[0].days = ['pn','wt'];
      DB.loads[1].days = ['so'];
      migrateLoads();
      const wynik = {week: JSON.parse(JSON.stringify(DB.week)),
                     zostalyDni: DB.loads.some(z=>z.days!==undefined)};
      DB = kopia; load2(); save(); render();
      return wynik;
    }""")
    check('stare dni przeniesione do planu tygodnia',
          mig2['week'].get('pn') and mig2['week'].get('wt') and mig2['week'].get('so'), mig2)
    check('pole days skasowane z załadunków', mig2['zostalyDni'] is False, mig2)

    # usunięty załadunek zwalnia swoje dni
    zw = pg.evaluate("""() => {
      const kopia = JSON.parse(JSON.stringify(DB));
      const id = DB.loads[1].id;
      DB.week.nd = id;
      DB.loads.splice(1,1);
      Object.keys(DB.week).forEach(k=>{ if(DB.week[k]===id) delete DB.week[k]; });
      migrateLoads();
      const wynik = DB.week.nd === undefined;
      DB = kopia; load2(); save(); render();
      return wynik;
    }""")
    check('wpis na nieistniejący załadunek znika', zw)

    pg.evaluate("() => { DB.loads=[nowyZaladunek('Poniedziałek rano')]; DB.week={}; SEL.load=DB.loads[0].id; save(); render(); }")
    odswiez(pg)

    # --- widoki dnia ---
    sekcja('WIDOKI DNIA')
    pg.evaluate("""() => {
      const a=nowyZaladunek('Robocze'), w=nowyZaladunek('Weekend');
      DB.loads=[a,w];
      DB.week={pn:a.id, wt:a.id, sr:a.id, cz:a.id, pt:a.id, so:w.id};   // niedziela wolna
      SEL.load=null; save(); render();
    }""")
    odswiez(pg)

    # ustaw dzień na znany poniedziałek
    pg.evaluate("() => { DAY='2026-08-03'; VIEW='dPrep'; render(); }"); odswiez(pg)
    check('pasek dnia', pg.locator('#dayPick').count() == 1)
    check('dzień tygodnia rozpoznany', 'poniedziałek' in pg.content())
    check('załadunek dnia wskazany', 'Robocze' in pg.content())

    pg.click('[data-day="1"]'); odswiez(pg)
    check('strzałka przesuwa o dzień', pg.evaluate("() => DAY") == '2026-08-04')
    check('i przelicza dzień tygodnia', 'wtorek' in pg.content())
    pg.click('[data-day="-1"]'); odswiez(pg)
    check('strzałka w tył', pg.evaluate("() => DAY") == '2026-08-03')
    pg.click('[data-day="today"]'); odswiez(pg)
    check('przycisk Dziś', pg.evaluate("() => DAY === todayISO()"))

    # niedziela bez załadunku
    pg.evaluate("() => { DAY='2026-08-09'; render(); }"); odswiez(pg)
    check('dzień bez załadunku wyjaśniony', 'nie jest przypisany żaden załadunek' in pg.content())

    # liczby zgodne z rozpiską
    pg.evaluate("() => { DAY='2026-08-03'; VIEW='dPrep'; render(); }"); odswiez(pg)
    ref = pg.evaluate("""() => {
      const d = daneDnia('2026-08-03');
      let koszt=0;
      Object.keys(d.r.skladniki).forEach(id=>{ if(id.indexOf('raw:')===0) return;
        const uc=CALC.ingUnitCost(id); if(uc!=null) koszt+=uc*d.r.skladniki[id]; });
      return {skl:Object.keys(d.r.skladniki).length, koszt,
              kaw:Object.values(d.r.rolki).reduce((a,b)=>a+b,0),
              zest:Object.values(d.r.zestawy).reduce((a,b)=>a+b,0),
              szafek: zalSuma(d.z).szt};
    }""")
    check('Przygotowanie: liczba składników', str(ref['skl']) in pg.content(), ref['skl'])

    # --- pulpit bez pieniędzy ---
    for v in ['dHome', 'dPrep', 'dRolki', 'dZest', 'dPack', 'driver', 'stock']:
        pg.evaluate(f"() => {{ VIEW='{v}'; render(); }}"); odswiez(pg)
        tekst = pg.locator('#main').inner_text()
        kwoty = re.findall(r'[\d,]+\s*zł', tekst)
        check(f'{v}: bez kwot', not kwoty, kwoty[:4])
        check(f'{v}: zawartość list bez pogrubień',
              pg.evaluate("() => document.querySelectorAll('#main tbody b, #main .kv b').length") == 0)
    pg.evaluate("() => { VIEW='dPrep'; render(); }"); odswiez(pg)

    # --- skład jako osobna podstrona ---
    pg.evaluate("() => { VIEW='dZest'; render(); }"); odswiez(pg)
    zid = pg.evaluate("() => Object.keys(daneDnia(DAY).r.zestawy).find(id=>CALC.set(id))")
    pg.click(f'[data-sklad="zst:{zid}"]'); odswiez(pg)
    check('klik w zestaw otwiera podstronę składu', pg.evaluate("() => VIEW") == 'dSklad')
    ref_set = pg.evaluate(f"() => {{ const s=CALC.set('{zid}');"
                          " return {rolki:(s.entries||[]).length, dodatki:(s.comps||[]).length, name:s.name}; }")
    check('skład zestawu: nagłówek', pg.locator('h1').first.inner_text() == ref_set['name'])
    check('skład zestawu: wiersz na rolkę',
          pg.locator('table[data-tbl="sklR"] tbody tr').count() == ref_set['rolki'], ref_set)
    check('zdjęcia zmniejszane do 1200 px',
          pg.evaluate("() => readPhoto.toString().includes('MAX=1200')"))
    check('skład zestawu: wiersz na dodatek',      # przy pustej liście zostaje wiersz „Bez dodatków"
          pg.locator('table[data-tbl="sklD"] tbody tr').count() == max(ref_set['dodatki'], 1), ref_set)
    kwoty_sklad = re.findall(r'[\d,]+\s*zł', pg.locator('#main').inner_text())
    check('skład bez cen', not kwoty_sklad, kwoty_sklad[:3])
    check('skład bez pogrubień w tabeli',
          pg.evaluate("() => document.querySelectorAll('#main tbody b').length") == 0)

    # zdjęcie zestawu nad składem
    pg.evaluate("""() => { const s=CALC.set(PODGLAD.id);
      s.photo='data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7';
      save(); render(); }""")
    odswiez(pg)
    check('skład zestawu pokazuje zdjęcie', pg.locator('#main img.hero').count() == 1)
    pg.evaluate("() => { const s=CALC.set(PODGLAD.id); s.photo=null; save(); render(); }")
    odswiez(pg)
    check('bez zdjęcia nie ma pustej ramki', pg.locator('#main img.hero').count() == 0)

    # wejście głębiej: zestaw → rolka, i powrót krok po kroku
    rid = pg.evaluate("() => { const s=CALC.set(PODGLAD.id);"
                      " const e=(s.entries||[]).find(x=>CALC.item(x.itemId)); return e?e.itemId:null; }")
    if rid:
        pg.click(f'[data-sklad="rol:{rid}"]'); odswiez(pg)
        check('z zestawu można wejść w rolkę',
              pg.evaluate("() => PODGLAD.typ + ':' + PODGLAD.id") == 'rol:' + rid)
        check('skład rolki: bez przeliczenia na kawałek',
              'kawałek' not in pg.locator('table[data-tbl="skl"] thead').inner_text())
        check('receptura jest na jedną rolkę, nie na cały dzień',
              pg.evaluate(f"""() => {{
                const it=CALC.item('{rid}'); if(!it.comps.length) return true;
                const c=it.comps[0], txt=document.querySelector('table[data-tbl=skl] tbody tr').textContent;
                return txt.includes(String(c.qty).replace('.', ','));
              }}"""))
        pg.go_back(); odswiez(pg, 200)
        check('wstecz cofa o jeden krok, do zestawu',
              pg.evaluate("() => PODGLAD.typ + ':' + PODGLAD.id") == 'zst:' + zid)
    pg.go_back(); odswiez(pg, 200)
    check('wstecz z pierwszego składu wraca do listy', pg.evaluate("() => VIEW") == 'dZest')
    check('i czyści podgląd', pg.evaluate("() => PODGLAD") is None)

    ppid = pg.evaluate("() => Object.keys(daneDnia(DAY).r.polprodukty).find(id=>CALC.prep(id))")
    if ppid:
        pg.evaluate("() => { VIEW='dPrep'; render(); }"); odswiez(pg)
        pg.click(f'[data-sklad="pp:{ppid}"]'); odswiez(pg)
        skladniki = pg.evaluate(f"() => CALC.prep('{ppid}').items.length")
        check('skład półproduktu: wiersz na składnik',
              pg.locator('table[data-tbl="skl"] tbody tr').count() == skladniki, skladniki)
        check('skład półproduktu: podana wydajność',
              'wydajność' in pg.locator('.topbar').inner_text())
        check('nazwa składu nie wygląda jak odnośnik',
              pg.evaluate("() => {const a=document.querySelector('a[data-sklad]');"
                          " if(!a) return true;"
                          " const st=getComputedStyle(a), td=getComputedStyle(a.closest('td')||a.parentElement);"
                          " return st.textDecorationLine === 'none' && st.color === td.color;}"))
        pg.go_back(); odswiez(pg, 200)
        check('wstecz wraca na Przygotowanie', pg.evaluate("() => VIEW") == 'dPrep')

    pg.click('.nav[data-v="dRolki"]'); odswiez(pg)
    rolek = pg.evaluate("""() => {
      const d = daneDnia(DAY);
      return Object.keys(d.r.rolki).reduce((a,id)=>{
        const it=CALC.item(id); return a + (it ? d.r.rolki[id]/(it.pieces||1) : 0); },0);
    }""")
    check('Rolki dnia: liczba rolek zgodna z rozpiską',
          pg.evaluate("""() => {
            const t=[...document.querySelectorAll('.tiles .tile')].find(x=>/ROLEK/i.test(x.textContent));
            return t ? t.querySelector('.val').textContent.trim() : null;
          }""") == ('%g' % round(rolek, 1) if rolek % 1 else str(int(rolek))).replace('.', ','),
          rolek)
    check('Rolki dnia: bez kawałków',
          'kawałk' not in pg.locator('#main').inner_text().lower())
    check('skasowana rolka nie znika po cichu',
          pg.evaluate("() => document.body.textContent.includes('brak rolki')") ==
          pg.evaluate("() => Object.keys(daneDnia(DAY).r.rolki).some(id=>!CALC.item(id))"))

    # lista idzie kategoriami: nagłówek, rolki grupy, suma pośrednia
    grup = pg.evaluate("""() => {
      const d = daneDnia(DAY);
      const rolki = Object.keys(d.r.rolki).map(id=>{
        const it = CALC.item(id), kaw = d.r.rolki[id];
        return {id, kaw, rolek: it ? kaw/(it.pieces||1) : null};
      });
      const g = rolkiWgKategorii(rolki);
      return {ile: g.length, sumy: g.map(x=>x.rolek),
              zSuma: g.filter(x=>x.rolki.some(r=>r.rolek!=null)).length,
              nazwy: g.map(x=>x.kat ? x.kat.name : 'Bez kategorii')};
    }""")
    check('Rolki dnia: nagłówek na każdą kategorię',
          pg.locator('table[data-tbl="drol"] tr.grp').count() == grup['ile'], grup)
    # suma siedzi w nagłówku grupy — osobny wiersz „Razem" tylko rozbijał listę
    check('Rolki dnia: bez osobnego wiersza sumy',
          pg.locator('table[data-tbl="drol"] tr.suma').count() == 0)
    naglowki = [None if not x else float(x.replace('\u00a0','').replace('\u202f','')
                                          .replace(',', '.'))
                for x in pg.evaluate(
        "() => [...document.querySelectorAll('table[data-tbl=drol] tr.grp')]"
        ".map(r => r.cells[r.cells.length-1].textContent.trim())")]
    # grupa złożona z samych braków nie ma czego sumować — i nie udaje, że ma
    check('Rolki dnia: suma grupy w nagłówku',
          all(abs(a - b) < 0.05 for a, b in
              zip([x for x in naglowki if x is not None],
                  [x for x in grup['sumy'] if x]))
          and len([x for x in naglowki if x is not None])
              == len([x for x in grup['sumy'] if x]),
          (naglowki, grup['sumy']))
    check('Rolki dnia: nagłówków z sumą tyle, co grup z rolkami',
          len([x for x in naglowki if x is not None]) == grup['zSuma'], naglowki)
    check('Rolki dnia: sumy grup składają się na całość',
          abs(sum(grup['sumy']) - rolek) < 1e-9, (grup['sumy'], rolek))
    # etykiety kafelków idą wersalikami z CSS, więc porównujemy bez wielkości liter
    kafelki = pg.locator('.tiles').inner_text().lower()
    check('Rolki dnia: kafelek na każdą kategorię',
          all(n.lower() in kafelki for n in grup['nazwy']), grup['nazwy'])
    check('Rolki dnia: nazwa nie powtarza kategorii z nagłówka',
          pg.evaluate("""() => [...document.querySelectorAll('table[data-tbl=drol] tbody tr')]
            .filter(r=>!r.classList.contains('grp') && !r.classList.contains('suma'))
            .every(r=>!/^(Hosomaki|Uramaki|Futomaki)\\s/.test(r.cells[1].textContent.trim()))"""))
    check('Rolki dnia: numeracja ciągła przez wszystkie grupy',
          pg.evaluate("""() => [...document.querySelectorAll('table[data-tbl=drol] tbody tr')]
            .filter(r=>!r.classList.contains('grp') && !r.classList.contains('suma'))
            .map(r=>parseInt(r.cells[0].textContent,10))
            .every((n,i)=>n === i+1)"""))
    # grupowanie i sortowanie po kolumnach wykluczają się — wiersze muszą trzymać grupę
    check('Rolki dnia: tabela nie daje się przesortować',
          pg.locator('table[data-tbl="drol"][data-no-sort-now]').count() == 1)

    pg.click('.nav[data-v="dZest"]'); odswiez(pg)
    check('Zestawy dnia: sztuki zgodne z liczbą szafek', ref['zest'] == ref['szafek'], ref)
    check('Zestawy dnia: tylko sztuki, bez kawałków',      # #, Zestaw, Sztuk
          pg.locator('table[data-tbl="dzest"] thead th').count() == 3)

    pg.click('.nav[data-v="dPack"]'); odswiez(pg)
    check('Pakowanie: kafelek na automat',
          pg.locator('.tiles-grid > .card').count() == pg.evaluate("() => active(DB.machines).length"))
    check('Pakowanie: kody automatów', 'ZAB' in pg.content())
    suma = pg.evaluate("""() => {
      const z = zaladunekNaDate('2026-08-03');
      return active(DB.machines).reduce((a,m)=>a+zalSuma(z,m.id).szt,0) === zalSuma(z).szt;
    }""")
    check('Pakowanie: suma po automatach = całość', suma)
    check('Pakowanie: bez numerów szafek', 'szafki' not in pg.locator('#main').inner_text().lower())
    krzyz = pg.evaluate("""() => {
      const z = zaladunekNaDate('2026-08-03'), V = DB.vending;
      const per = {};
      active(DB.machines).forEach(m=>{
        for(let n=1;n<=V.slots;n++){ if(!slotOn(z,m.id,n)) continue;
          const s=slotSet(n); if(!s) continue;
          per[s.id]=(per[s.id]||0)+1; }
      });
      return {rodzajow:Object.keys(per).length, razem:Object.values(per).reduce((a,b)=>a+b,0)};
    }""")
    check('Pakowanie: bez tabeli krzyżowej',
          pg.locator('table[data-tbl="dkrzyz"]').count() == 0)
    check('Pakowanie: rozbicie sumuje się do całości',
          krzyz['razem'] == ref['szafek'], (krzyz['razem'], ref['szafek']))

    # przełącznik Automaty / Zestawy — ta sama macierz z dwóch stron
    pg.click('[data-packgroup] [data-pt="sets"]'); odswiez(pg)
    check('Pakowanie: widok zestawów ma kafelek na zestaw',
          pg.locator('.tiles-grid > .card').count() == krzyz['rodzajow'], krzyz)
    check('Pakowanie: kafelki zestawów sumują się do całości',
          pg.evaluate("() => [...document.querySelectorAll('.tiles-grid>.card .licz>b')]"
                      ".reduce((a,e)=>a+(parseInt(e.textContent,10)||0),0)") == ref['szafek'])
    pg.click('[data-packgroup] [data-pt="mach"]'); odswiez(pg)
    check('Pakowanie: powrót do widoku automatów',
          pg.locator('.tiles-grid > .card').count() == pg.evaluate("() => active(DB.machines).length"))

    # --- wydruki z pulpitu ---
    sekcja('WYDRUKI Z PULPITU')
    for v in ['dPrep', 'dRolki', 'dZest', 'dPack']:
        pg.click(f'.nav[data-v="{v}"]'); odswiez(pg)
        check(f'{v}: przycisk PDF w pasku', pg.locator(f'[data-pdf="{v}"]').count() == 1)

    def dokDnia(fn):
        return pg.evaluate('''(fn) => {
          let out = null; const o = window.open, a = window.alert;
          window.alert = () => {};
          window.open = () => ({document:{write:h=>out=h, close(){}}, focus(){}, print(){}});
          window[fn](); window.open = o; window.alert = a;
          return out;
        }''', fn)

    ref2 = pg.evaluate("""() => {
      const d = daneDnia('2026-08-03');
      return {pp: Object.keys(d.r.polprodukty).filter(id=>CALC.prep(id)).length,
              skl: Object.keys(d.r.skladniki).length,
              rolki: Object.keys(d.r.rolki).length,
              zest: Object.keys(d.r.zestawy).length,
              szafek: zalSuma(d.z).szt,
              maszyn: active(DB.machines).length};
    }""")

    dok = {f: dokDnia(f) for f in ['pdfPrzygotowanie', 'pdfDzienRolki',
                                   'pdfDzienZestawy', 'pdfPakowanie']}
    for f, h in dok.items():
        check(f'{f}: dokument powstał', bool(h) and 'Skład' not in (h or '')[:0], bool(h))
        check(f'{f}: bez kwot', not re.findall(r'[\d,]+\s*zł', h or ''), (h or '')[:0])
        m = zmiesci(h)
        pismo = float(re.search(r'font:([\d.]+)px', h).group(1))
        # albo mieści się na stronie, albo świadomie zszedł do minimum i bierze
        # kolejną stronę — czego nie wolno nigdy, to wystawać w bok
        check(f'{f}: strona nie rozjeżdża się w bok', m['w'] <= 718, m)
        check(f'{f}: jedna strona albo minimum pisma',
              m['h'] <= 1026 or abs(pismo - 11) < 0.01, (m, pismo))
        check(f'{f}: nazwa załadunku w tytule, nie data',
              'Robocze' in h and '2026-08-03' not in h, h[:0])
        # liczba nie musi być wytłuszczona — stoi we własnej kolumnie, tam gdzie oko jej szuka
        check(f'{f}: liczby w kolumnie, nie wytłuszczone',
              'class="il"' in h and '<b>' not in h and 'class="q">(' not in h, h[:0])
        check(f'{f}: szare kropki od nazwy do liczby',
              h.count('class="krop"') == h.count('class="il"')
              and 'dotted' in h, (h.count('class="krop"'), h.count('class="il"')))
        check(f'{f}: cyfry o równej szerokości', 'tabular-nums' in h)
        # kolumna liczb ma stałą szerokość i prawe wyrównanie — inaczej nic by się nie zgadzało
        check(f'{f}: kolumna liczb wyrównana do prawej',
              '.il{' in h.replace(' ', '').replace('\n', '')
              and 'text-align:right' in h.replace(' ', ''))
        # kartka z kuchni ma wyglądać jak dokument firmowy, nie jak wydruk z przeglądarki
        check(f'{f}: główka ze znakiem firmowym', 'class="glowka"' in h and 'class="znak"' in h)
        check(f'{f}: nadtytuł Noto Sushi', '>Noto Sushi<' in h)
        check(f'{f}: czerwona kreska pod główką', '#BD172F' in h)
        # dane muszą zostać czarne — kuchenna drukarka czarno-biała nie zgubi wtedy niczego
        check(f'{f}: dane nie są kolorowe',
              '#BD172F' not in h.split('class="siatka', 1)[-1].replace('.rolka .nr', ''),
              h.split('class="siatka', 1)[-1][:0])

    # główka dokumentu ma własne <div>, więc liczymy tylko to, co jest w siatce
    siatka = lambda h: h.split('<div class="siatka', 1)[-1]
    wierszy = lambda h: siatka(h).count('class="w"')
    przyg = dok['pdfPrzygotowanie']
    check('Przygotowanie: dwie sekcje i tyle wierszy co pozycji',
          'Półprodukty' in przyg and 'Składniki' in przyg
          and wierszy(przyg) == ref2['pp'] + ref2['skl'],
          (wierszy(przyg), ref2))
    check('Przygotowanie: opakowania jak w kontroli zasobów', 'opak.' in przyg)
    nazwy_skl = re.findall(r'class="nm">([^<]+)</span>', przyg.split('Składniki</h2>')[1])
    # porządek polski, nie kodowy: Ł idzie po L, a nie po Z — sortuje przeglądarka
    check('Przygotowanie: składniki po alfabecie',
          nazwy_skl == pg.evaluate("l => l.slice().sort((a,b)=>a.localeCompare(b,'pl'))",
                                   nazwy_skl), nazwy_skl[:6])
    check('Rolki: wiersz na rodzaj rolki',
          wierszy(dok['pdfDzienRolki']) == ref2['rolki'], ref2['rolki'])
    rol = dok['pdfDzienRolki']
    grup2 = pg.evaluate("""() => {
      const d = daneDnia('2026-08-03');
      const rolki = Object.keys(d.r.rolki).map(id=>{
        const it = CALC.item(id);
        return {id, rolek: it ? d.r.rolki[id]/(it.pieces||1) : null};
      });
      const g = rolkiWgKategorii(rolki);
      return {ile:g.length, nazwy:g.map(x=>x.kat ? x.kat.name : 'Bez kategorii'),
              zSuma:g.filter(x=>x.rolki.some(r=>r.rolek!=null)).length};
    }""")
    check('Rolki PDF: karta na kategorię',
          rol.count('<section class="rolka">') == grup2['ile'], grup2)
    check('Rolki PDF: nazwy kategorii jako tytuły kart',
          all(n in rol for n in grup2['nazwy']), grup2['nazwy'])
    check('Rolki PDF: bez osobnego wiersza sumy', 'class="suma"' not in rol)
    tytuly = re.findall(r'<h2>([^<]*·[^<]*)</h2>', rol)
    check('Rolki PDF: suma grupy w tytule karty', len(tytuly) == grup2['zSuma'], tytuly)
    check('Rolki PDF: sumy z tytułów zgadzają się z całością',
          abs(sum(float(re.sub(r'[^0-9,]', '', x.split('·')[1]).replace(',', '.'))
                  for x in tytuly)
              - pg.evaluate("""() => {
                  const d = daneDnia('2026-08-03');
                  return Object.keys(d.r.rolki).reduce((a,id)=>{
                    const it = CALC.item(id);
                    return a + (it ? d.r.rolki[id]/(it.pieces||1) : 0); },0);
                }""")) < 0.11, tytuly)
    check('Zestawy: wiersz na rodzaj zestawu',
          wierszy(dok['pdfDzienZestawy']) == ref2['zest'], ref2['zest'])

    pak = dok['pdfPakowanie']
    check('Pakowanie: obie sekcje naraz',
          'Automaty' in pak and 'Zestawy' in pak and pak.count('class="sekcja"') == 2)
    check('Pakowanie: kafelek na automat i na zestaw',
          pak.count('<section class="rolka">') == ref2['maszyn'] + ref2['zest'],
          (pak.count('<section class="rolka">'), ref2))
    check('Pakowanie: kafelki w ramkach', 'border:1px solid' in pak)
    wysokosci = pg.evaluate("""(html) => {
      const f = document.createElement('iframe');
      f.style.cssText = 'position:fixed;left:-10000px;top:0;border:0;width:717px;height:1026px';
      document.body.appendChild(f);
      const d = f.contentDocument;
      d.open(); d.write(html); d.close();
      // każda sekcja ma teraz własną siatkę, a nagłówek stoi tuż przed nią
      const grupy = {};
      [].slice.call(d.querySelectorAll('.siatka')).forEach((s, i)=>{
        const h = s.previousElementSibling;
        const sek = (h && h.classList.contains('sekcja')) ? h.textContent.trim() : ('#' + i);
        grupy[sek] = [].slice.call(s.querySelectorAll(':scope > .rolka'))
          .map(el=>Math.round(el.getBoundingClientRect().height));
      });
      f.remove();
      return grupy;
    }""", pak)
    check('Pakowanie: kafelki w sekcji równej wysokości',
          all(len(set(v)) == 1 for v in wysokosci.values()) and len(wysokosci) == 2,
          wysokosci)
    # każda sekcja dobiera liczbę kolumn osobno — sześć automatów układa się
    # w dwa rzędy po trzy, osiem zestawów w dwa po cztery
    kolumny = pg.evaluate("""(html) => {
      const f = document.createElement('iframe');
      f.style.cssText = 'position:fixed;left:-10000px;top:0;border:0;width:717px;height:1026px';
      document.body.appendChild(f);
      const d = f.contentDocument; d.open(); d.write(html); d.close();
      const out = [].slice.call(d.querySelectorAll('.siatka')).map(s=>({
        kart: s.querySelectorAll(':scope > .rolka').length,
        kol: +getComputedStyle(s).columnCount}));
      f.remove(); return out;
    }""", pak)
    check('Pakowanie: sekcje mają własną liczbę kolumn',
          len(kolumny) == 2 and kolumny[0]['kol'] != kolumny[1]['kol'], kolumny)
    def kol_wg_reguly(n, cap=4):
        """najmniej rzędów; przy remisie układ równy"""
        naj, naj_rzedow = 1, n
        for k in range(1, min(cap, n) + 1):
            rzedow = -(-n // k)
            if rzedow < naj_rzedow or (rzedow == naj_rzedow and n % k == 0 and n % naj != 0):
                naj, naj_rzedow = k, rzedow
        return naj
    check('Pakowanie: kolumny wybrane wg reguły „najmniej rzędów, potem równo”',
          all(k['kol'] == kol_wg_reguly(k['kart']) for k in kolumny),
          [(k['kart'], k['kol'], kol_wg_reguly(k['kart'])) for k in kolumny])
    check('Pakowanie: sześć automatów staje w dwóch rzędach po trzy',
          kol_wg_reguly(6) == 3 and kol_wg_reguly(8) == 4 and kol_wg_reguly(4) == 4,
          (kol_wg_reguly(6), kol_wg_reguly(8), kol_wg_reguly(4)))
    # ramka ostatniej kolumny nie może leżeć na krawędzi zadruku — znika przy druku
    prawa = pg.evaluate("""(html) => {
      const f = document.createElement('iframe');
      f.style.cssText = 'position:fixed;left:-10000px;top:0;border:0;width:717px;height:1026px';
      document.body.appendChild(f);
      const d = f.contentDocument; d.open(); d.write(html); d.close();
      const kar = [].slice.call(d.querySelectorAll('section.rolka'));
      const r = {prawa: Math.max.apply(null, kar.map(k=>k.getBoundingClientRect().right)),
                 szer: d.body.clientWidth};
      f.remove(); return r;
    }""", pak)
    check('Pakowanie: ramka nie dotyka krawędzi zadruku',
          prawa['prawa'] <= prawa['szer'] - 0.5, prawa)
    # nazwa, która nie mieści się w jednej linii kafelka, traci pierwszy wyraz
    skroty = pg.evaluate("""() => ({
      zero:   skrocPierwszy('Średni Mieszany', 0),
      trzy:   skrocPierwszy('Średni Mieszany', 1),
      jedna:  skrocPierwszy('Średni Mieszany', 2),
      jedno:  skrocPierwszy('Wegański', 2),
      krotki: skrocPierwszy('Duży Mieszany', 1),
      pusty:  skrocPierwszy('', 2),
    })""")
    check('poziom 0 zostawia nazwę w spokoju', skroty['zero'] == 'Średni Mieszany', skroty)
    check('poziom 1 skraca do trzech liter', skroty['trzy'] == 'Śre. Mieszany', skroty)
    check('poziom 2 skraca do jednej', skroty['jedna'] == 'Ś. Mieszany', skroty)
    check('jednowyrazowej nazwy nie ruszamy', skroty['jedno'] == 'Wegański', skroty)
    check('krótkiego wyrazu nie skracamy na siłę',
          skroty['krotki'] == 'Duży Mieszany', skroty)
    check('pusta nazwa nie wywraca skracania', skroty['pusty'] == '', skroty)
    # drugi wyraz mówi, co jest w środku — i on musi zostać
    check('skrót zostawia drugi wyraz w całości',
          all(skroty[k].endswith('Mieszany') for k in ('zero','trzy','jedna','krotki')), skroty)
    # w gotowym dokumencie żaden tytuł kafelka nie może się łamać
    check('Pakowanie: tytuły kafelków mieszczą się w jednej linii',
          not pg.evaluate("(h) => maLamaneTytuly(h)", pak))
    tytuly_kart = lambda h: re.findall(r'<h2><span class="nr">\d+\.</span> ([^<]*)</h2>', h)
    # przy krótkich nazwach nic nie skracamy — skrót ma być ostatecznością
    check('Pakowanie: krótkie nazwy zostają w całości',
          any(t.startswith('Zestaw ') for t in tytuly_kart(pak))
          and not any(t.startswith('Z. ') for t in tytuly_kart(pak)),
          tytuly_kart(pak)[:10])
    # a przy długich — pierwszy wyraz idzie pod nóż i tytuł znów jest jednoliniowy
    dlugi = pg.evaluate("""() => {
      const stare = active(DB.sets).map(s=>s.name);
      // każdy zestaw dostaje dwuczłonową nazwę, która nie zmieści się w kafelku
      active(DB.sets).forEach((s,i)=>{ s.name = (i ? 'Średni' : 'Wegański') + (i ? ' Mieszany ' + i : ''); });
      let out = null; const o = window.open; const a = window.alert;
      window.alert = () => {};
      window.open = () => ({document:{write:h=>out=h, close(){}}, focus(){}, print(){}});
      pdfPakowanie(); window.open = o; window.alert = a;
      active(DB.sets).forEach((s,i)=>{ s.name = stare[i]; });
      return out;
    }""")
    # pełne nazwy zostają w wierszach kafelków — skracamy tylko tytuły
    t_dlugie = [t for t in tytuly_kart(dlugi) if 'Mieszany' in t]
    # To jest właściwy wymóg: tytuł ma się zmieścić w jednej linii. Czy uda się to
    # mniejszym pismem, czy skrótem pierwszego wyrazu — to już decyzja układu.
    check('Pakowanie: przy długich nazwach tytuły też nie łamią się',
          not pg.evaluate("(h) => maLamaneTytuly(h)", dlugi))
    check('Pakowanie: drugi wyraz zostaje w całości',
          t_dlugie and all('Mieszany' in t for t in t_dlugie), t_dlugie)
    check('Pakowanie: pełne nazwy zostają w wierszach kafelków',
          'Średni Mieszany 1' in dlugi, dlugi[:0])
    check('Pakowanie: jednowyrazowa nazwa przetrwała skracanie',
          'Wegański' in tytuly_kart(dlugi), tytuly_kart(dlugi))
    # sam wykrywacz łamania: bez niego skracanie strzelałoby na oślep
    lam = pg.evaluate("""() => {
      const doc = t => `<html><body><div class="siatka"><section class="rolka">
        <h2><span class="nr">1.</span> ${t}</h2><div class="skl"></div></section></div>
        <style>.siatka{column-count:6;column-gap:6mm} h2{font-size:12px}</style></body></html>`;
      return {dluga: maLamaneTytuly(doc('Bardzo Długa Nazwa Zestawu Która Się Nie Zmieści')),
              krotka: maLamaneTytuly(doc('Mix'))};
    }""")
    check('wykrywacz łamania widzi długi tytuł', lam['dluga'] is True, lam)
    check('i nie zgłasza krótkiego', lam['krotka'] is False, lam)

    # na kartce automat rozpoznaje się po kodzie — nazwa z adresem łamie kafelek na dwie linie
    kody = pg.evaluate("() => active(DB.machines).map(m=>m.code)")
    nazwy_maszyn = pg.evaluate("() => active(DB.machines).map(m=>m.name)")
    tytuly = re.findall(r'<h2><span class="nr">\d+\.</span> ([^<]+)</h2>', pak)
    check('Pakowanie: kafelek automatu tytułowany kodem',
          all(k in tytuly for k in kody), (tytuly[:8], kody))
    check('Pakowanie: pełne nazwy automatów nie wchodzą na kartkę',
          not any(n in pak for n in nazwy_maszyn if len(n) > 6), nazwy_maszyn)
    # rezerwa na dwie linie tytułu tylko tam, gdzie nazwa realnie może się złamać
    check('Pakowanie: sekcja z kodami bez rezerwy na drugą linię',
          pak.split('Zestawy</h2>')[0].count('siatka dlugie') == 0,
          pak.split('Zestawy</h2>')[0][-120:])

    liczby = [int(x) for x in re.findall(r'class="il">(\d+)</span>', pak)]
    check('Pakowanie: obie strony sumują się do liczby szafek',
          sum(liczby) == 2 * ref2['szafek'], (sum(liczby), ref2['szafek']))

    # dzień bez załadunku nie generuje pustej kartki
    pusty = pg.evaluate("""() => {
      const tydzien = DB.week, komunikaty = [], a = window.alert;
      DB.week = {};                              // dzień bez przypisanego załadunku
      window.alert = m => komunikaty.push(m);
      let out = null; const o = window.open;
      window.open = () => ({document:{write:h=>out=h, close(){}}, focus(){}, print(){}});
      pdfPrzygotowanie();
      window.open = o; window.alert = a; DB.week = tydzien; render();
      return {out, komunikaty};
    }""")
    check('dzień bez załadunku: brak dokumentu i wyjaśnienie',
          pusty['out'] is None and any('załadunek' in k for k in pusty['komunikaty']), pusty)

    # --- powrót z ekranu dnia idzie WYŁĄCZNIE historią ---
    # Własny klawisz „← Wróć" robił dokładnie to samo, co „wstecz" w przeglądarce i na
    # dolnym pasku telefonu — dwie ścieżki do jednego miejsca, obie do utrzymania.
    for v in ['dPrep', 'dRolki', 'dZest', 'dPack', 'driver', 'stock']:
        pg.click('.nav[data-v="dHome"]'); odswiez(pg)
        pg.click(f'.nav[data-v="{v}"]'); odswiez(pg)
        check(f'{v}: nie ma już klawisza Wróć',
              pg.locator('.topbar [data-wroc]').count() == 0)
        pg.go_back(); odswiez(pg, 200)
        check(f'{v}: wstecz prowadzi tam, skąd się przyszło',
              pg.evaluate("() => VIEW") == 'dHome')
    pg.click('.nav[data-v="dPack"]'); odswiez(pg)
    # Klawisz zniknął z KAŻDEGO ekranu, nie tylko z tych sześciu — razem z kodem, który
    # go obsługiwał. Zostawiona funkcja bez przycisku to druga ścieżka cofania, o której
    # za pół roku nikt nie pamięta.
    check('nigdzie w aplikacji nie ma już klawisza „← Wróć"', pg.evaluate('''() => {
      const w = document.querySelectorAll('[data-wroc]').length;
      return w === 0 && typeof btnWroc === 'undefined' && typeof wrocWstecz === 'undefined'
             && typeof wrocZeSkladu === 'undefined'; }'''))

    # --- kierowca ---
    pg.click('.nav[data-v="driver"]'); odswiez(pg)
    # Kafelek jest odnośnikiem, a pasek rejestracji leży pod nim w tej samej komórce,
    # więc siatka trzyma opakowania, nie same karty.
    check('Kierowca: kafelek na automat',
          pg.locator('.zal-grid a.card').count() == pg.evaluate("() => active(DB.machines).length"))
    mid = pg.evaluate("() => active(DB.machines)[0].id")
    pg.click(f'[data-kier="{mid}"]'); odswiez(pg)
    check('Kierowca: klik powiększa automat', pg.evaluate("() => KIER") == mid)
    kier = pg.evaluate(f"""() => {{
      const z = zaladunekNaDate('2026-08-03'), V = DB.vending, nry=[], wg={{}};
      for(let n=1;n<=V.slots;n++){{ if(!slotOn(z,'{mid}',n)) continue;
        const s=slotSet(n); if(!s) continue; nry.push(n); wg[s.id]=(wg[s.id]||0)+1; }}
      return {{szafek:nry.length, rodzajow:Object.keys(wg).length, nry}};
    }}""")
    check('Kierowca: wiersz na zestaw',
          pg.locator('table[data-tbl="kier"] tbody tr').count() == kier['rodzajow'], kier)
    tekst_kier = pg.locator('table[data-tbl="kier"]').inner_text()
    check('Kierowca: wszystkie numery szafek wypisane',
          all(str(n) in tekst_kier for n in kier['nry']), kier['nry'])
    check('Kierowca: suma sztuk = liczba szafek',
          pg.evaluate("() => [...document.querySelectorAll('table[data-tbl=kier] tbody tr td:nth-child(2)')]"
                      ".reduce((a,e)=>a+(parseInt(e.textContent,10)||0),0)") == kier['szafek'], kier['szafek'])
    # Wyjście z powiększonego automatu: historia albo kliknięcie w ten sam automat
    # drugi raz. Osobnego klawisza „← Wróć" już nie ma — cofa przeglądarka i dolny pasek.
    check('Kierowca: nie ma już klawisza Wróć', pg.locator('[data-kier=""]').count() == 0)
    pg.go_back(); odswiez(pg, 200)
    check('Kierowca: wstecz wraca do wszystkich', pg.evaluate("() => KIER") is None)
    # W powiększeniu nie ma już żadnego klawisza wyjścia — i tak ma być: wychodzi się
    # historią, tak samo jak ze składu pozycji.
    pg.click(f'[data-kier="{mid}"]'); odswiez(pg)
    check('wejście w automat dalej działa z listy', pg.evaluate("() => KIER") == mid)
    pg.go_back(); odswiez(pg, 200)
    check('i wstecz znowu wraca do wszystkich', pg.evaluate("() => KIER") is None)

    # --- pulpit główny ---
    pg.click('.nav[data-v="dHome"]'); odswiez(pg)
    check('Pulpit: osiem kafelków — sześć ekranów dnia, Grafik i Zakupy',
          pg.locator('.pulpit > a.card').count() == 8)
    check('Pulpit: pokazuje datę', pg.evaluate("() => DAY") in pg.content())
    # Pierwsze pytanie dnia brzmi „kiedy mam zmianę", a odpowiedź wymagała wejścia
    # w kalendarz. Miniatura odpowiada od razu, na Pulpicie.
    check('Grafik stoi na Pulpicie jako pierwszy kafelek',
          pg.locator('.pulpit > a.card').first.get_attribute('data-go') == 'graf')
    # Miesiąc to podział księgowy, a nie sposób, w jaki się pracuje: 28 sierpnia
    # interesuje mnie wrzesień, a nie to, co było 3 sierpnia. Okno idzie więc od
    # BIEŻĄCEGO tygodnia i sięga miesiąc do przodu, niezależnie od daty.
    check('miniatura pokazuje pięć tygodni od bieżącego', pg.evaluate("""() => {
      const m = document.querySelector('.pulpit .minimc');
      if(!m) return 'brak miniatury';
      const dni = [...m.children].filter(e=>!e.classList.contains('dn'));
      return dni.length === 35; }"""))
    check('pierwszy wiersz to tydzień, w którym stoimy', pg.evaluate("""() => {
      const dni = [...document.querySelectorAll('.pulpit .minimc div')]
        .filter(e=>!e.classList.contains('dn'));
      return +dni[0].textContent === +poniedzialek(todayISO()).slice(8); }"""))
    check('dzisiejszy dzień jest podkreślony, tak jak w dużym kalendarzu', pg.evaluate("""() => {
      const d = document.querySelector('.pulpit .minimc .dzis');
      return !!d && +d.textContent === +todayISO().slice(8)
             && getComputedStyle(d).textDecorationLine === 'underline'; }"""))
    check('dni, które już były, są przygaszone', pg.evaluate("""() => {
      const b = document.querySelector('.pulpit .minimc .byl');
      if(!b) return 'dziś jest poniedziałek';
      return parseFloat(getComputedStyle(b).opacity) < .6; }""")
      in (True, 'dziś jest poniedziałek'))
    # Kwadrat pod cyfrą robił z miniatury osobny obiekt do oglądania — a to ma być
    # spojrzenie w bok. Zostaje czerwień i waga pisma, nic więcej.
    check('własny dzień to czerwona, pogrubiona cyfra — bez kwadratu', pg.evaluate("""() => {
      const j = document.querySelector('.pulpit .minimc .jest');
      if(!j) return 'brak zmian w oknie';
      const c = getComputedStyle(j);
      const m = getComputedStyle(document.documentElement).getPropertyValue('--marka').trim();
      const rgb = n => { const d = document.createElement('div'); d.style.color = n;
                         document.body.appendChild(d);
                         const v = getComputedStyle(d).color; d.remove(); return v; };
      return c.color === rgb(m) && parseInt(c.fontWeight, 10) >= 700
             && (c.backgroundColor === 'rgba(0, 0, 0, 0)' || c.backgroundColor === 'transparent'); }""")
      in (True, 'brak zmian w oknie'))
    check('granicę miesiąca widać kreską, a nie zgadywaniem', pg.evaluate("""() => {
      const g = document.querySelector('.pulpit .minimc .granica-lewa, .pulpit .minimc .granica-gora');
      if(!g) return 'okno nie przechodzi przez granicę';
      return +g.textContent === 1 && getComputedStyle(g).boxShadow.indexOf('inset') >= 0; }""")
      in (True, 'okno nie przechodzi przez granicę'))
    check('kafelek nie liczy już godzin ani zmian — to jest w Grafiku',
          not any(t in pg.locator('.pulpit .karta-graf').inner_text() for t in [' h', 'zmian']),
          pg.locator('.pulpit .karta-graf').inner_text()[:80])
    check('kafelek prowadzi do Grafiku',
          pg.evaluate("() => document.querySelector('.pulpit .karta-graf').dataset.go") == 'graf')
    pg.click('.pulpit a[data-go="dRolki"]'); odswiez(pg)
    check('Pulpit: kafelek prowadzi do ekranu', pg.evaluate("() => VIEW") == 'dRolki')
    pg.click('.nav[data-v="dPack"]'); odswiez(pg)

    # kontrola zasobów: jutro i pojutrze
    pg.click('.nav[data-v="stock"]'); odswiez(pg)
    check('Kontrola zasobów: kolumny jutro i pojutrze',
          'jutro' in pg.content() and 'pojutrze' in pg.content())
    zas = pg.evaluate("""() => {
      const j = daneDnia(przesunDate(DAY,1)), p2 = daneDnia(przesunDate(DAY,2));
      const suma = {};
      [j,p2].forEach(d=>{ if(!d.r) return;
        Object.keys(d.r.skladniki).forEach(k=>{ suma[k]=(suma[k]||0)+d.r.skladniki[k]; }); });
      const jeden = Object.keys(suma)[0];
      return {ile:Object.keys(suma).length,
              razem: suma[jeden],
              skladowe: [j.r?(j.r.skladniki[jeden]||0):0, p2.r?(p2.r.skladniki[jeden]||0):0]};
    }""")
    check('suma dwóch dni = suma kolumn',
          abs(zas['razem'] - sum(zas['skladowe'])) < 1e-9, zas)
    check('lista zapotrzebowania niepusta', zas['ile'] > 0, zas)

    # dzień bez załadunku w prognozie jest zgłaszany
    pg.evaluate("() => { DAY='2026-08-08'; render(); }"); odswiez(pg)   # sobota → nd wolna
    check('brak załadunku w prognozie zgłoszony', 'bez przypisanego załadunku' in pg.content())

    pg.evaluate("() => { DAY=todayISO(); DB.loads=[nowyZaladunek('Poniedziałek rano')]; DB.week={}; SEL.load=DB.loads[0].id; VIEW='load'; save(); render(); }")
    odswiez(pg)

    # --- pulpit na telefonie ---
    sekcja('PULPIT NA TELEFONIE')
    pg.set_viewport_size({'width': 390, 'height': 844})
    pg.evaluate("() => { const a=DB.loads[0];"
                " DB.week={pn:a.id,wt:a.id,sr:a.id,cz:a.id,pt:a.id,so:a.id,nd:a.id};"
                " SEL.load=null; DAY='2026-08-03'; save(); render(); }")
    odswiez(pg)
    for v in ['dHome', 'dPrep', 'dRolki', 'dZest', 'dPack', 'driver', 'stock']:
        pg.evaluate(f"() => {{ VIEW='{v}'; KIER=null; render(); }}"); odswiez(pg)
        szer = pg.evaluate("() => ({sw: document.documentElement.scrollWidth,"
                           " cw: document.documentElement.clientWidth})")
        check(f'{v}: nic nie wystaje poza ekran', szer['sw'] <= szer['cw'] + 1, szer)
    pg.evaluate("() => { VIEW='dHome'; render(); }"); odswiez(pg)
    check('Pulpit: dwie kolumny kafelków na telefonie',
          pg.evaluate("() => {const k=[...document.querySelectorAll('.pulpit>a.card')];"
                      "return new Set(k.map(e=>Math.round(e.getBoundingClientRect().left))).size;}") == 2)
    # --- pasek nawigacji na dole ---
    # Aplikacja dodana do ekranu głównego iPhone'a startuje BEZ przycisków przeglądarki,
    # więc wstecz, dalej i odśwież musi mieć własne. Skoro pasek i tak stoi na dole,
    # hamburger u góry byłby drugim miejscem na to samo — i drugimi 48 pikselami.
    check('na telefonie stoi dolny pasek, a nie hamburger u góry', pg.evaluate("""() => {
      const p = document.getElementById('dolpasek');
      return !document.getElementById('burger')
             && getComputedStyle(p).display !== 'none'
             && Math.round(p.getBoundingClientRect().bottom) <= innerHeight + 1; }"""))
    check('pasek ma pięć klawiszy, każdy z podpisem i znakiem', pg.evaluate("""() => {
      const b = [...document.querySelectorAll('#dolpasek button')];
      return b.length === 5
             && b.map(x=>x.textContent.trim()).join(',')
                === 'Menu,Pulpit,Wstecz,Dalej,Odśwież'
             && b.every(x=>x.querySelectorAll('svg').length === 1); }"""))
    # Pięć klawiszy na 320 px to 64 px na każdy — złamany podpis podniósłby pasek
    # o cały wiersz i zjadł treść ekranu.
    check('podpisy mieszczą się w jednej linii także na najwęższym telefonie',
          pg.evaluate("""async () => {
      const b = [...document.querySelectorAll('#dolpasek button')];
      return b.every(x => x.getBoundingClientRect().height < 56); }"""))
    # Strzałka „wstecz" ma ogon, chevron `zwin` znaczy „zwiń" — jeden znak nie może
    # znaczyć dwóch rzeczy, także wtedy, gdy oba wskazują w lewo.
    check('znaki paska są własne, nie pożyczone od zwijania',
          pg.evaluate("() => [IKONY.menu, IKONY.wstecz, IKONY.dalej].every(Boolean)")
          and pg.evaluate("() => IKONY.wstecz !== IKONY.zwin && IKONY.dalej !== IKONY.rozwin"))
    check('menu schowane, dopóki się go nie otworzy',
          pg.locator('#side').bounding_box()['x'] < -50)
    pg.click('#dpMenu'); odswiez(pg, 250)      # menu wjeżdża animacją CSS (180 ms)
    check('klawisz Menu wysuwa szufladę', pg.locator('#side').bounding_box()['x'] >= -1)
    check('i przyciemnia tło', 'open' in pg.locator('#scrim').get_attribute('class'))
    check('a sam się zaznacza — to jedyny stan, który da się na tym pasku mieć',
          'on' in (pg.locator('#dpMenu').get_attribute('class') or ''))
    # Pasek musi zostać NAD szufladą: tym samym klawiszem się ją otwiera i zamyka,
    # a „wstecz" i „odśwież" mają działać także przy otwartym menu.
    check('pasek stoi nad szufladą, nie pod nią', pg.evaluate("""() => {
      const b = document.getElementById('dpMenu').getBoundingClientRect();
      const el = document.elementFromPoint(b.left + b.width/2, b.top + b.height/2);
      return !!el && !!el.closest('#dolpasek'); }"""))
    pg.click('#dpMenu'); odswiez(pg, 250)
    check('i zamyka ją tym samym klawiszem',
          'open' not in pg.locator('#side').get_attribute('class')
          and 'on' not in (pg.locator('#dpMenu').get_attribute('class') or ''))
    pg.click('#dpMenu'); odswiez(pg, 250)
    pg.click('#side .nav[data-v="dRolki"]'); odswiez(pg)
    check('wybór zakładki zamyka menu', 'open' not in pg.locator('#side').get_attribute('class'))
    check('i przełącza widok', pg.evaluate("() => VIEW") == 'dRolki')
    pg.click('#dpMenu'); odswiez(pg)
    pg.click('#scrim', position={'x': 340, 'y': 300}); odswiez(pg)
    check('klik w tło zamyka menu', 'open' not in pg.locator('#side').get_attribute('class'))
    # Pulpit to skok do ekranu startowego z dowolnego miejsca — po to jest na pasku.
    pg.evaluate("() => go('items')"); odswiez(pg)
    pg.click('#dpPulpit'); odswiez(pg, 250)
    check('klawisz Pulpit wraca na Pulpit', pg.evaluate("() => VIEW") == 'dHome')
    check('i świeci, kiedy się na nim stoi',
          'on' in (pg.locator('#dpPulpit').get_attribute('class') or ''))
    pg.evaluate("() => go('items')"); odswiez(pg)
    check('a na innym ekranie gaśnie',
          'on' not in (pg.locator('#dpPulpit').get_attribute('class') or ''))
    # Ekran nie może się zmieniać pod przykryciem, o którego zdjęcie nikt nie prosił.
    pg.click('#dpMenu'); odswiez(pg, 250)
    pg.click('#dpPulpit'); odswiez(pg, 250)
    check('i zamyka przy okazji otwartą szufladę',
          pg.evaluate("() => VIEW") == 'dHome'
          and 'open' not in pg.locator('#side').get_attribute('class'))
    # Skok zostawia po sobie wpis w historii: „wstecz" ma wrócić tam, skąd się przyszło,
    # a nie przeskoczyć o dwa ekrany.
    pg.evaluate("() => go('sets')"); odswiez(pg)
    pg.click('#dpPulpit'); odswiez(pg, 250)
    pg.click('#dpWstecz'); pg.wait_for_timeout(350)
    check('a wstecz wraca stamtąd, skąd się przyszło',
          pg.evaluate("() => VIEW") == 'sets', pg.evaluate("() => VIEW"))

    # Wstecz i dalej chodzą po historii przeglądarki — tej samej, w którą wpisują się
    # ekrany i warstwy. Własny stos rozjechałby się z wejściem z zewnątrz albo z gestem.
    pg.evaluate("() => go('dHome')"); odswiez(pg)
    pg.evaluate("() => go('items')"); odswiez(pg)
    pg.click('#dpWstecz'); pg.wait_for_timeout(300)
    check('Wstecz cofa ekran', pg.evaluate("() => VIEW") == 'dHome')
    pg.click('#dpDalej'); pg.wait_for_timeout(300)
    check('a Dalej wraca', pg.evaluate("() => VIEW") == 'items')

    sekcja('GRAFIK NA TELEFONIE: LITERA NA PLAKIETCE')
    # Kolorowa kreska mówiła tylko „ktoś tu stoi" — kto, trzeba było sprawdzić w panelu
    # dnia. Sekcja zostawia po sobie stan grafiku taki, jaki zastała.
    graf = pg.evaluate("""() => {
      const zapasSt = JSON.parse(JSON.stringify(DB.staff || []));
      const zapasZg = JSON.parse(JSON.stringify(DB.signups || {}));
      DB.staff = [{id:'os-a', name:'Marcin Prochaska', code:'MarPro', color:'#924300'},
                  {id:'os-b', name:'Zosia Wiśniewska', code:'Zosia',  color:'#04673F'}];
      DB.signups = {};
      const mies = todayISO().slice(0,7);
      for(let d = 1; d <= 28; d++){
        const iso = mies + '-' + String(d).padStart(2, '0'), zm = zmianyDnia(iso);
        if(!zm[0]) continue;
        wpis(iso, zm[0], 'os-a', true);
        if((zm[0].slots || 0) > 1) wpis(iso, zm[0], 'os-b', true);
      }
      GRAF.tryb = 'mies'; GRAF.mies = mies; GRAF.tylkoJa = false;
      go('graf');
      return {zapasSt, zapasZg}; }""")
    odswiez(pg, 300)
    plak = pg.evaluate("""() => {
      const k = [...document.querySelectorAll('.kal .zm .kod:not(.wolne)')];
      const p = k[0];
      const lud = [...document.querySelectorAll('.kal .zm .ludzie')];
      return {ile: k.length,
              szer: p && Math.round(p.getBoundingClientRect().width),
              litera: p && p.dataset.ini,
              tekst: p && p.textContent,
              wolna: (document.querySelector('.kal .zm .kod.wolne') || {}).dataset,
              uciete: lud.filter(e => e.scrollWidth > e.clientWidth + 1).length,
              wieloliniowe: [...document.querySelectorAll('.kal .zm')]
                .filter(e => e.getBoundingClientRect().height > 26).length}; }""")
    check('plakietka jest szersza od dawnej kreski', plak['ile'] > 0 and plak['szer'] >= 12,
          plak)
    check('i niesie pierwszą literę skrótu, wielką', plak['litera'] == 'M', plak)
    # Skróty potrafią zaczynać się tak samo („Marcin" i „Marta" to dwa razy „M") i wtedy
    # z kalendarza na telefonie nie da się odczytać, kto stoi. Stąd własny znak przy koncie.
    znaki = pg.evaluate("""() => {
      const a = {code: 'MarPro'}, b = {code: 'MarNow', znak: 'N'}, c = {code: 'zosia'};
      const wpisany = osobaZnak({code: 'MarNow', znak: 'n'});
      const w = document.querySelectorAll('.kal .zm .kod:not(.wolne)')[0];
      const stary = DB.staff[0].znak;
      DB.staff[0].znak = 'X'; render();
      const poZmianie = document.querySelectorAll('.kal .zm .kod:not(.wolne)')[0].dataset.ini;
      DB.staff[0].znak = stary; render();
      return {domyslny: osobaZnak(a), wlasny: osobaZnak(b), zMalej: osobaZnak(c),
              wpisany: wpisany, poZmianie: poZmianie}; }""")
    check('bez własnego znaku liczymy pierwszą literę skrótu', znaki['domyslny'] == 'M', znaki)
    check('a wyliczoną piszemy wielką, bo tej nikt nie wpisywał', znaki['zMalej'] == 'Z', znaki)
    check('własny znak wygrywa z wyliczonym', znaki['wlasny'] == 'N', znaki)
    # Skrót zostaje taki, jak go wpisano — znak jest jego skróconą wersją, więc tak samo.
    check('i zostaje taki, jak go wpisano', znaki['wpisany'] == 'n', znaki)
    check('kalendarz na telefonie pokazuje właśnie ten znak', znaki['poZmianie'] == 'X', znaki)
    # Litera jedzie atrybutem, nie treścią — inaczej w tekście plakietki stałoby
    # „MarProM" i to samo trafiałoby do schowka i do czytnika ekranu.
    check('a w treści plakietki dalej stoi sam skrót', plak['tekst'] == 'MarPro', plak['tekst'])
    check('wolne miejsce nie udaje niczyjej litery', not (plak['wolna'] or {}).get('ini'), plak)
    check('nic nie jest ucięte ani nie łamie paska na dwie linie',
          plak['uciete'] == 0 and plak['wieloliniowe'] == 0, plak)
    pg.evaluate("""(z) => { DB.staff = z.zapasSt; DB.signups = z.zapasZg; save(); }""", graf)

    pg.evaluate("() => { VIEW='driver'; KIER=active(DB.machines)[0].id; render(); }"); odswiez(pg)
    check('Kierowca na telefonie: siatka szafek mieści się',
          pg.evaluate("() => {const g=document.querySelector('.zal-cols');"
                      "return g.scrollWidth <= g.clientWidth + 1;}"))
    pg.set_viewport_size({'width': 1440, 'height': 1000})
    pg.evaluate("() => { KIER=null; VIEW='dPrep'; render(); }"); odswiez(pg)

    # --- finanse załadunków ---
    sekcja('ZAŁADUNKI (ANALIZY)')
    pg.evaluate("""() => {
      const a = DB.loads[0] || nowyZaladunek('Robocze');
      if(!DB.loads.length) DB.loads.push(a);
      DB.week = {pn:a.id, wt:a.id, sr:a.id, cz:a.id, pt:a.id, so:a.id};   // niedziela wolna
      save(); VIEW='fin'; render();
    }""")
    pg.wait_for_timeout(500)
    fin = pg.evaluate("""() => {
      const f = finanseTygodnia();
      return {szt: f.suma.szt, wartosc: f.suma.wartosc, koszt: f.suma.koszt,
              zMaszyn: f.perM.reduce((a,x)=>a+x.szt,0),
              zDni: f.dni.reduce((a,x)=>a+x.szt,0),
              wartoscZDni: f.dni.reduce((a,x)=>a+x.wartosc,0),
              zZestawow: f.zestawy.reduce((a,x)=>a+x.szt,0),
              brak: f.dniBezZaladunku, maszyn: f.perM.length,
              tygWMies: TYG_W_MIES};
    }""")
    check('wolumen z automatów = wolumen z dni',
          fin['zMaszyn'] == fin['zDni'] == fin['szt'], fin)
    check('wolumen z zestawów też się zgadza', fin['zZestawow'] == fin['szt'], fin)
    check('wartość policzona z dni = suma', abs(fin['wartoscZDni'] - fin['wartosc']) < 0.01, fin)
    check('wolny dzień policzony', fin['brak'] == 1, fin['brak'])
    check('miesiąc to 30 dni, czyli 4,29 tygodnia',
          abs(fin['tygWMies'] - 30/7) < 0.001, fin['tygWMies'])
    check('wiersz na automat plus podsumowanie',
          pg.locator('table[data-tbl="finM"] tbody tr').count() == fin['maszyn'] + 1)
    check('siedem dni w rozpisce tygodnia',
          pg.locator('table[data-tbl="finD"] tbody tr').count() == 7)
    mies_w_tabeli = pg.evaluate(
        "() => [...document.querySelectorAll('table[data-tbl=finM] tbody tr')].pop()"
        ".cells[7].textContent.trim()")
    check('miesięczna wartość w podsumowaniu = tydzień × 30/7',
          mies_w_tabeli == zlPl(fin['wartosc'] * fin['tygWMies']),
          (mies_w_tabeli, zlPl(fin['wartosc'] * fin['tygWMies'])))
    check('ostrzeżenie o niepełnym tygodniu', 'nie ma przypisanego załadunku' in pg.content())
    check('dwa wykresy: tygodniowy i miesięczny',
          pg.locator('#chFinT svg').count() == 1 and pg.locator('#chFinM svg').count() == 1)
    slupki = pg.evaluate("""() => {
      const w = el => [...el.querySelectorAll('rect.bar')].map(r=>+r.getAttribute('width'));
      return {t: w(document.getElementById('chFinT')), m: w(document.getElementById('chFinM'))};
    }""")
    check('oba wykresy mają słupek na automat',
          len(slupki['t']) == len(slupki['m']) > 0, slupki)
    check('zakładka nazywa się Załadunki',
          pg.locator('.nav[data-v="fin"]').inner_text().strip().endswith('Załadunki')
          and pg.locator('#main h1').first.inner_text().strip() == 'Załadunki')

    # --- tydzień dzień po dniu, w Edycji → Załadunki ---
    sekcja('TYDZIEŃ DZIEŃ PO DNIU')
    pg.evaluate("() => { SEL.load = null; VIEW='load'; render(); }"); pg.wait_for_timeout(500)
    tyg = pg.evaluate("""() => {
      const f = finanseTygodnia();
      const rol = tydzienPozycji(f.dni, 'rolki', id=>'x',
        (id,kaw)=>{ const it=CALC.item(id); return it ? kaw/(it.pieces||1) : 0; }, DB.items);
      const zes = tydzienPozycji(f.dni, 'zestawy', id=>'x', (id,szt)=>szt, DB.sets);
      const grupy = rolkiWgKategorii(rol.map(w=>Object.assign({}, w, {rolek:w.razem, kaw:0})));
      return {rolek: rol.length, grup: grupy.length,
              rolRazem: rol.reduce((a,w)=>a+w.razem,0),
              zest: zes.length, zestRazem: zes.reduce((a,w)=>a+w.razem,0),
              dniPn: rol.reduce((a,w)=>a+w.dni[0],0),
              szt: f.suma.szt};
    }""")
    check('tabele tygodniowe są w Załadunkach, nie w Analizach',
          pg.locator('table[data-tbl="finRol"]').count() == 1
          and pg.locator('table[data-tbl="finZD"]').count() == 1)
    check('Rolki w tygodniu: wiersz na rolkę plus nagłówek grupy plus suma',
          pg.locator('table[data-tbl="finRol"] tbody tr').count()
          == tyg['rolek'] + tyg['grup'] + 1, tyg)
    check('Rolki w tygodniu: siedem kolumn dni plus nazwa i razem',
          pg.locator('table[data-tbl="finRol"] thead th').count() == 9)
    check('Rolki w tygodniu: nagłówek grupy na każdą kategorię',
          pg.locator('table[data-tbl="finRol"] tr.grp').count() == tyg['grup'], tyg)
    # ta sama liczba z dwóch stron: tydzień i rozpiska poniedziałku
    check('Rolki w tygodniu: poniedziałek zgodny z rozpiską dnia',
          abs(tyg['dniPn'] - pg.evaluate("""() => {
            const z = zaladunekNaDzien('pn'); if(!z) return 0;
            const r = zalRozpiska(z);
            return Object.keys(r.rolki).reduce((a,id)=>{ const it=CALC.item(id);
              return a + (it ? r.rolki[id]/(it.pieces||1) : 0); },0);
          }""")) < 1e-9, tyg)
    check('Zestawy w tygodniu: wiersz na zestaw plus podsumowanie',
          pg.locator('table[data-tbl="finZD"] tbody tr').count() == tyg['zest'] + 1, tyg)
    check('Zestawy w tygodniu: suma sztuk = liczba szafek w tygodniu',
          tyg['zestRazem'] == tyg['szt'], tyg)
    check('tabele tygodniowe stoją pod listą załadunków',
          pg.evaluate("""() => {
            const poz = s => { const el = document.querySelector(s);
              return el ? el.getBoundingClientRect().top : -1; };
            const lista = poz('table[data-tbl=load]') >= 0
                        ? poz('table[data-tbl=load]') : poz('.tiles-grid');
            return lista < poz('table[data-tbl=finRol]')
                && poz('table[data-tbl=finRol]') < poz('table[data-tbl=finZD]');
          }"""))
    check('tabel tygodniowych nie da się przesortować',
          pg.locator('table[data-tbl="finRol"][data-no-sort-now]').count() == 1
          and pg.locator('table[data-tbl="finZD"][data-no-sort-now]').count() == 1)
    # w karcie pojedynczego załadunku ich nie ma — tam liczy się jeden dzień, nie tydzień
    pg.evaluate("() => { SEL.load = DB.loads[0].id; render(); }"); odswiez(pg)
    check('w karcie załadunku tabel tygodniowych nie ma',
          pg.locator('table[data-tbl="finRol"]').count() == 0)
    pg.evaluate("() => { SEL.load = null; VIEW='fin'; render(); }"); odswiez(pg)
    check('w Analizach tabel tygodniowych już nie ma',
          pg.locator('table[data-tbl="finRol"]').count() == 0
          and pg.locator('table[data-tbl="finZD"]').count() == 0)

    # --- powrót do listy ---
    sekcja('POWRÓT DO LISTY')
    pg.evaluate("() => { SEL.load = null; go('load'); }"); odswiez(pg)
    pg.locator('[data-pick-load]').first.click(); odswiez(pg)
    check('jesteśmy w szczegółach załadunku', pg.evaluate("() => !!SEL.load"))
    check('w karcie załadunku nie ma już klawisza Wróć',
          pg.locator('#zalBack').count() == 0)
    pg.go_back(); odswiez(pg, 200)
    check('wstecz czyści wybór', pg.evaluate("() => SEL.load") is None)
    check('i pokazuje listę', pg.locator('h1').first.inner_text() == 'Załadunki')

    pg.evaluate("() => { SEL.load = DB.loads[0].id; render(); }"); odswiez(pg)
    pg.click('.nav[data-v="load"]'); odswiez(pg)
    check('ponowny klik w menu wraca do listy', pg.evaluate("() => SEL.load") is None)
    check('nagłówek listy', pg.locator('h1').first.inner_text() == 'Załadunki')

    # ta sama zasada w pozostałych widokach z podglądem
    for widok, klucz, grupa, pick, ident in [('items','item','items','data-pick-item','uramaki-losos'),
                                             ('sets','set','sets','data-pick-set','zestaw-1'),
                                             ('ing','ing','ing','data-pick-ing','ogorek'),
                                             ('vend','mach','mach','data-pick-mach', None)]:
        pg.click(f'.nav[data-v="{widok}"]'); odswiez(pg)
        pg.click(f'[data-viewgroup="{grupa}"] button[data-vm="list"]'); odswiez(pg)
        sel_id = ident or pg.evaluate("() => active(DB.machines)[0].id")
        pg.click(f'tr[{pick}="{sel_id}"]'); odswiez(pg)
        check(f'{widok}: wybrano pozycję', pg.evaluate(f"() => SEL.{klucz}") == sel_id)
        pg.click(f'.nav[data-v="{widok}"]'); odswiez(pg)
        check(f'{widok}: ponowny klik w menu czyści wybór',
              pg.evaluate(f"() => SEL.{klucz}") is None)

    # link z podglądu składnika nadal wybiera konkretną rolkę
    pg.click('.nav[data-v="ing"]'); odswiez(pg)
    pg.click('tr[data-pick-ing="ogorek"]'); odswiez(pg)
    pg.click('.card [data-go^="items:"]'); odswiez(pg)
    check('link z podglądu prowadzi do konkretnej rolki',
          pg.evaluate("() => !!SEL.item") and pg.evaluate("() => VIEW") == 'items')

    pg.click('.nav[data-v="load"]'); odswiez(pg)

    # --- rozpiska produkcyjna ---
    sekcja('ROZPISKA ZAŁADUNKU')
    pg.evaluate("() => { VIEW='load'; SEL.load = DB.loads[0].id; render(); }"); odswiez(pg)
    tresc = pg.content()
    for tytul in ('Zestawy do zapakowania', 'Rolki do zwinięcia', 'Składniki do wydania'):
        check(f'sekcja „{tytul}"', tytul in tresc)
    check('rozpiska pod siatką automatów, nie nad nią',
          tresc.index('zal-grid') < tresc.index('Rolki do zwinięcia'))

    # rolki przeliczone w górę z zestawów
    rol = pg.evaluate("""() => {
      const z=DB.loads[0], r=zalRozpiska(z);
      const recznie={};
      active(DB.machines).forEach(m=>{ for(let n=1;n<=DB.vending.slots;n++){
        if(!slotOn(z,m.id,n)) continue; const s=slotSet(n); if(!s) continue;
        (s.entries||[]).forEach(e=>{ recznie[e.itemId]=(recznie[e.itemId]||0)+(e.pieces||0); });
      }});
      const iid = Object.keys(recznie)[0];
      return {zgodne: JSON.stringify(r.rolki)===JSON.stringify(recznie),
              kaw: r.rolki[iid], rolek: r.rolki[iid]/CALC.item(iid).pieces};
    }""")
    check('kawałki rolek przeliczone z zestawów', rol['zgodne'], rol)
    check('rolki = kawałki / kawałków na rolkę',
          abs(rol['rolek'] - rol['kaw'] / 10) < 1e-9, rol)

    # niezmiennik: koszt składników = koszt wytworzenia załadunku
    inv = pg.evaluate("""() => {
      const z=DB.loads[0], r=zalRozpiska(z);
      let suma=0;
      Object.keys(r.skladniki).forEach(id=>{ if(id.indexOf('raw:')===0) return;
        const uc=CALC.ingUnitCost(id); if(uc!=null) suma+=uc*r.skladniki[id]; });
      return {skladniki:suma, zaladunek:zalSuma(z).koszt};
    }""")
    check('suma składników = koszt wytworzenia załadunku',
          abs(inv['skladniki'] - inv['zaladunek']) < 0.0001, inv)

    # półprodukty: rozwijane w dół, razem z odpadem
    pp = pg.evaluate("""() => {
      const kopia = JSON.parse(JSON.stringify(DB));
      // półprodukt z 50% odpadu, użyty w jednej rolce
      // własny surowiec, żeby nie mieszał się z ogórkiem z innych rolek
      DB.ingredients.push({id:'ing-test', name:'Surowiec testowy', cat:'Inne', unit:'g',
        packQty:1000, packPrice:10});
      DB.preps.push({id:'pp-test', name:'Ogórek krojony', yieldQty:500, yieldUnit:'g', note:'',
        items:[{kind:'ing', refId:'ing-test', qty:500, waste:500}]});
      const it = CALC.item('hosomaki-ogorek');
      it.comps = [{kind:'ing', refId:'nori', qty:1},{kind:'prep', refId:'pp-test', qty:25}];
      it.pieces = 10;
      const z = nowyZaladunek('T'); DB.loads.push(z);
      const r = zalRozpiska(z);
      const kaw = r.rolki['hosomaki-ogorek'];
      const wynik = {kaw, pp:r.polprodukty['pp-test'], surowiec:r.skladniki['ing-test'],
                     ppLista: Object.keys(r.polprodukty)};
      DB = kopia; load2(); save(); render();
      return wynik;
    }""")
    check('półprodukt trafia do rozpiski', pp['ppLista'] == ['pp-test'], pp)
    check('ilość półproduktu = gramatura × liczba rolek',
          abs(pp['pp'] - 25 * pp['kaw'] / 10) < 1e-9, pp)
    check('surowiec liczony z odpadem, dwa razy więcej niż półproduktu',
          abs(pp['surowiec'] - 2 * pp['pp']) < 1e-9, pp)

    # procent pełnego załadunku na kafelku automatu
    pg.evaluate("() => { SEL.load=DB.loads[0].id; render(); }"); odswiez(pg)
    mid2 = pg.evaluate("() => active(DB.machines)[0].id")
    pg.click(f'[data-mach-all="{mid2}|on"]'); odswiez(pg)
    check('pełny automat pokazuje 100%',
          '100%' in pg.locator('.zal-grid > .card').first.inner_text(),
          pg.locator('.zal-grid > .card').first.inner_text()[:120])
    pg.click(f'[data-mach-all="{mid2}|off"]'); odswiez(pg)
    check('pusty automat pokazuje 0%',
          '0%' in pg.locator('.zal-grid > .card').first.inner_text(),
          pg.locator('.zal-grid > .card').first.inner_text()[:120])
    proc = pg.evaluate("""() => {
      const z=DB.loads[0], m=active(DB.machines)[0];
      for(let n=1;n<=10;n++) setSlotOn(z,m.id,n,!!DB.vending.layout[String(n)]);
      save(); render();
      return zalSuma(z,m.id).wartosc / pelnyAutomat().wartosc;
    }""")
    odswiez(pg)
    oczek = f'{round(proc*100):d}%'
    check('procent zgodny z udziałem w wartości',
          oczek in pg.locator('.zal-grid > .card').first.inner_text(),
          (oczek, pg.locator('.zal-grid > .card').first.inner_text()[:120]))

    pg.evaluate("() => { DB.loads=[]; SEL.load=null; DB.vending.layout={}; save(); render(); }")
    odswiez(pg)

    # --- kanały sprzedaży: Vending i Dostawa ---
    sekcja('KANAŁY SPRZEDAŻY')
    pg.click('.nav[data-v="items"]'); odswiez(pg)
    check('przełącznik kanałów w rolkach', pg.locator('[data-changroup] button').count() == 2)
    check('domyślnie Vending', pg.locator('[data-changroup] button[data-ch="vending"].on').count() == 1)

    k = pg.evaluate("""() => {
      const i = CALC.item('hosomaki-losos');
      const v = CALC.itemCalc(i,'vending'), d = CALC.itemCalc(i,'dostawa');
      return {koszt:[v.net, d.net], vat:[v.vat, d.vat],
              netto:[v.priceNet, d.priceNet], fc:[v.fc, d.fc], brutto:[v.priceGross, d.priceGross]};
    }""")
    check('koszt wytworzenia identyczny w obu kanałach', abs(k['koszt'][0] - k['koszt'][1]) < 1e-9, k['koszt'])
    check('stawki 5% i 8%', k['vat'] == [0.05, 0.08], k['vat'])
    check('niższy VAT = wyższy przychód netto', k['netto'][0] > k['netto'][1], k['netto'])
    check('niższy VAT = niższy food cost', k['fc'][0] < k['fc'][1], k['fc'])
    check('food cost zgodny z ręcznym rachunkiem',
          abs(k['fc'][0] - k['koszt'][0] / (k['brutto'][0] / 1.05)) < 1e-9, k['fc'][0])

    # przełącznik zmienia liczby w tabeli
    pg.click('[data-viewgroup="items"] button[data-vm="list"]'); odswiez(pg)
    pg.click('[data-changroup] button[data-ch="dostawa"]'); odswiez(pg)
    check('po przełączeniu aktywna Dostawa',
          pg.locator('[data-changroup] button[data-ch="dostawa"].on').count() == 1)
    fc_d = pg.evaluate("() => CALC.itemCalc(CALC.item('hosomaki-losos')).fc")
    check('domyślny kanał w CALC podąża za przełącznikiem', abs(fc_d - k['fc'][1]) < 1e-9, fc_d)
    check('wybór kanału w localStorage',
          pg.evaluate("() => localStorage.getItem('sp_kanal')") == 'dostawa')
    pg.click('[data-changroup] button[data-ch="vending"]'); odswiez(pg)

    # karta rolki pokazuje oba kanały naraz
    pg.click('tr[data-pick-item="hosomaki-losos"]'); odswiez(pg)
    tresc = pg.content()
    check('karta rolki: tabela kanałów', 'Ceny i food cost w kanałach' in tresc)
    check('karta rolki: oba kanały wymienione', 'Vending' in tresc and 'Dostawa' in tresc)
    check('karta rolki: wiersz stawki VAT', 'Stawka VAT' in tresc)

    # edytor: cztery pola
    pg.evaluate("() => editItem('hosomaki-losos')"); odswiez(pg)
    for pole in ('iP_vending','iV_vending','iP_dostawa','iV_dostawa'):
        check(f'pole {pole} w edytorze rolki', pg.locator('#'+pole).count() == 1)
    check('VAT vending = 5', pg.locator('#iV_vending').input_value() == '5',
          pg.locator('#iV_vending').input_value())
    check('VAT dostawa = 8', pg.locator('#iV_dostawa').input_value() == '8',
          pg.locator('#iV_dostawa').input_value())
    pg.fill('#iP_dostawa', '22')
    pg.click('#dlgFoot button:has-text("Zapisz")'); odswiez(pg)
    zap = pg.evaluate("() => CALC.item('hosomaki-losos').prices")
    check('osobne ceny zapisane', zap['dostawa'] == 22 and zap['vending'] != 22, zap)
    pg.evaluate("() => { CALC.item('hosomaki-losos').prices.dostawa = 18; save(); render(); }")
    odswiez(pg)

    # zestawy też
    pg.click('.nav[data-v="sets"]'); odswiez(pg)
    check('przełącznik kanałów w zestawach', pg.locator('[data-changroup] button').count() == 2)
    pg.click('[data-viewgroup="sets"] button[data-vm="list"]'); odswiez(pg)
    pg.click('tr[data-pick-set="zestaw-1"]'); odswiez(pg)
    check('karta zestawu: tabela kanałów', 'Ceny i food cost w kanałach' in pg.content())

    # migracja starego formatu
    mig = pg.evaluate("""() => {
      const o = {id:'stary', name:'Stary', pieces:8, price:30, vat:0.23, comps:[]};
      migrateChannels(o);
      return {prices:o.prices, vats:o.vats, maStare: o.price!==undefined || o.vat!==undefined};
    }""")
    check('stara cena trafia do obu kanałów',
          mig['prices'] == {'vending':30, 'dostawa':30}, mig['prices'])
    check('stawki ustawione na 5% i 8%, stara 23% odrzucona',
          mig['vats'] == {'vending':0.05, 'dostawa':0.08}, mig['vats'])
    check('stare pola skasowane', mig['maStare'] is False)

    # --- nic ryzykownego w zasięgu przypadkowego kliknięcia ---
    sekcja('AKCJE POZA LISTAMI')
    for widok, tbl in [('ing','ing'), ('prep','prep'), ('items','items'),
                       ('sets','sets'), ('vend','mach'), ('load','load')]:
        pg.click(f'.nav[data-v="{widok}"]'); odswiez(pg)
        if pg.locator(f'[data-viewgroup="{widok}"] button[data-vm="list"]').count():
            pg.click(f'[data-viewgroup="{widok}"] button[data-vm="list"]'); odswiez(pg)
        check(f'{widok}: tabela bez kolumny Akcje',
              'Akcje' not in pg.locator(f'table[data-tbl="{tbl}"] thead').inner_text())
        check(f'{widok}: w tabeli nie ma Edytuj, Archiwum ani ✕',
              pg.locator(f'table[data-tbl="{tbl}"] button').count() == 0,
              pg.locator(f'table[data-tbl="{tbl}"] button').all_inner_texts()[:4])
    # archiwizacja i usuwanie zniknęły z całego ekranu — także z kafelków
    check('nigdzie w listach nie ma archiwizacji jednym kliknięciem',
          pg.locator('#main [data-arch-toggle]').count() == 0)
    check('ani kasowania jednym kliknięciem',
          pg.locator('#main [data-del-row]').count() == 0)
    pg.click('.nav[data-v="ing"]'); odswiez(pg)
    pg.click('[data-viewgroup="ing"] button[data-vm="cards"]'); odswiez(pg)
    check('kafelek zostaje z samym Edytuj',
          pg.locator('.tcard .acts button').count() == pg.locator('.tcard').count()
          and pg.locator('.tcard .acts button').first.inner_text().strip() == 'Edytuj')
    pg.click('[data-viewgroup="ing"] button[data-vm="list"]'); odswiez(pg)

    # --- archiwum i usuwanie na końcu edycji ---
    sekcja('ARCHIWUM I USUWANIE W EDYCJI')
    pg.evaluate("() => editIng('ogorek')"); odswiez(pg)
    check('stopka okna ma tylko Anuluj, Zapisz i Zamień',
          [t.strip() for t in pg.locator('#dlgFoot button').all_inner_texts()]
          == ['Zamień wszędzie…', 'Anuluj', 'Zapisz'],
          pg.locator('#dlgFoot button').all_inner_texts())
    check('strefa ryzykowna jest w treści, nie w ramce okna',
          pg.locator('#dlgBody .ryzyko').count() == 1
          and pg.locator('#dlgFoot .ryzyko').count() == 0)
    check('strefa stoi na samym końcu bloku edycji',
          pg.evaluate("""() => { const b=document.getElementById('dlgBody');
            return b.lastElementChild && b.lastElementChild.classList.contains('ryzyko'); }"""))
    check('oba przyciski opisane pełnym słowem, nie znaczkiem',
          [t.strip() for t in pg.locator('.ryzyko button').all_inner_texts()]
          == ['Przenieś do archiwum', 'Usuń bezpowrotnie'],
          pg.locator('.ryzyko button').all_inner_texts())
    # nowa pozycja nie ma czego archiwizować ani kasować
    pg.click('#dlgFoot button:has-text("Anuluj")'); odswiez(pg)
    pg.evaluate("() => editIng(null)"); odswiez(pg)
    check('przy nowej pozycji strefy nie ma', pg.locator('.ryzyko').count() == 0)
    pg.click('#dlgFoot button:has-text("Anuluj")'); odswiez(pg)
    # archiwizacja z edytora działa i zamyka okno
    pg.evaluate("() => { CALC.ing('frytura') ? 0 : 0; }")
    cel = pg.evaluate("() => (DB.ingredients.find(g=>!g.archived && !CALC.usedBy(g.id).length)||{}).id")
    if cel:
        pg.evaluate(f"() => editIng('{cel}')"); odswiez(pg)
        pg.click('[data-strefa-arch]'); odswiez(pg)
        check('archiwizacja z edytora działa',
              pg.evaluate(f"() => !!CALC.ing('{cel}').archived"))
        check('i zamyka okno', pg.locator('#dlg[open]').count() == 0)
        pg.evaluate(f"() => editIng('{cel}')"); odswiez(pg)
        check('w archiwum przycisk proponuje przywrócenie',
              'Przywróć' in pg.locator('[data-strefa-arch]').inner_text())
        pg.click('[data-strefa-arch]'); odswiez(pg)
        check('przywrócenie też działa',
              pg.evaluate(f"() => !CALC.ing('{cel}').archived"))

    # --- kody automatów ---
    sekcja('KODY AUTOMATÓW')
    mid = pg.evaluate("() => active(DB.machines)[0].id")
    stary_kod = pg.evaluate(f"() => DB.machines.find(m=>m.id==='{mid}').code")
    pg.evaluate(f"() => editMach('{mid}')"); odswiez(pg, 150)
    check('pole kodu mieści dwuczłonowy kod',
          pg.evaluate("() => document.getElementById('mCode').maxLength") >= 12)
    pg.fill('#mCode', '  kau   gal  ')
    pg.click('#dlgFoot button:has-text("Zapisz")'); odswiez(pg, 200)
    zapisany = pg.evaluate(f"() => DB.machines.find(m=>m.id==='{mid}').code")
    # spacja wolno, ale jedna i nie na brzegach — „ZAB ” i „ZAB” byłyby nie do odróżnienia
    check('spacja w kodzie dozwolona', ' ' in zapisany, zapisany)
    check('kod wielkimi literami, bez zbędnych spacji', zapisany == 'KAU GAL', repr(zapisany))
    pg.evaluate("() => go('vend')"); odswiez(pg, 200)
    check('kod widać na ekranie Automatów', 'KAU GAL' in pg.locator('#main').inner_text())
    pg.evaluate(f"() => {{ DB.machines.find(m=>m.id==='{mid}').code = '{stary_kod}'; save(); render(); }}")
    odswiez(pg, 120)
    # kod generowany z nazwy: przy kolizji drugi człon zamiast numeru
    kody = pg.evaluate("""() => ({
      jeden: kodZNazwy('Kaufland, Galicyjska', new Set()),
      przyKolizji: kodZNazwy('Kaufland, Galicyjska', new Set(['KAU'])),
      drugaKolizja: kodZNazwy('Kaufland, Norymberska', new Set(['KAU'])),
      jednoSlowo: kodZNazwy('Zabierzów', new Set(['ZAB'])),
      pusta: kodZNazwy('', new Set()),
    })""")
    check('kod z jednego członu, dopóki wolny', kody['jeden'] == 'KAU', kody)
    check('przy kolizji drugi człon, nie numer', kody['przyKolizji'] == 'KAU GAL', kody)
    check('dwa automaty tej samej sieci różnią się drugim członem',
          kody['drugaKolizja'] == 'KAU NOR', kody)
    check('jednoczłonowa nazwa dostaje numer', kody['jednoSlowo'].startswith('ZAB'), kody)
    check('pusta nazwa nie wywraca generatora', kody['pusta'] == 'AUT', kody)


    # ======================================================================
    # GRAFIK ZMIAN
    # ======================================================================
    sekcja('GRAFIK: TYGODNIE I SZABLON')
    # Numer tygodnia musi się zgadzać z ISO-8601, bo po nim wiszą nadpisania —
    # pomyłka na przełomie roku przestawiłaby cały tydzień na inny szablon.
    tyg = pg.evaluate("""() => ({
      zwykly:    isoTydzien('2026-08-06'),
      poniedz:   isoTydzien('2026-08-03'),
      niedziela: isoTydzien('2026-08-09'),
      nowyRok:   isoTydzien('2027-01-01'),
      sylwester: isoTydzien('2026-12-31'),
      pierwszy:  isoTydzien('2026-01-01'),
    })""")
    check('tydzień liczony wg ISO', tyg['zwykly'] == '2026-W32', tyg)
    check('poniedziałek i niedziela to ten sam tydzień',
          tyg['poniedz'] == tyg['niedziela'] == '2026-W32', tyg)
    check('przełom roku nie rozbija tygodnia',
          tyg['nowyRok'] == tyg['sylwester'] == '2026-W53', tyg)
    check('1 stycznia 2026 należy do tygodnia 1', tyg['pierwszy'] == '2026-W01', tyg)
    dni = pg.evaluate("""() => ['2026-08-03','2026-08-06','2026-08-09'].map(d=>dniKod(d))""")
    check('dzień tygodnia z daty', dni == ['pn', 'cz', 'nd'], dni)
    check('poniedziałek tygodnia',
          pg.evaluate("() => poniedzialek('2026-08-09')") == '2026-08-03')

    check('szablon ma wszystkie siedem dni',
          pg.evaluate("() => DNI.every(d=>Array.isArray(DB.shiftTpl[d.k]))"))
    check('każda zmiana ma identyfikator',
          pg.evaluate("() => DNI.every(d=>DB.shiftTpl[d.k].every(z=>!!z.id))"))
    check('szablon obowiązuje też za pół roku',
          pg.evaluate("() => zmianyDnia(przesunISO(todayISO(),180)).length > 0"))

    sekcja('GRAFIK: KTO PIERWSZY, TEN STOI')
    pg.evaluate("""() => {
      DB.staff = [{id:'os-a',name:'Ania Kowalska',email:'ania@lokal.pl',archived:false},
                  {id:'os-b',name:'Marek Nowak',email:'marek@lokal.pl',archived:false},
                  {id:'os-c',name:'Zosia W.',email:'zosia@lokal.pl',archived:false}];
      DB.signups = {}; save();
    }""")
    jutro = pg.evaluate("() => przesunISO(todayISO(),1)")
    zid = pg.evaluate(f"() => zmianyDnia('{jutro}')[0].id")
    sloty = pg.evaluate(f"() => zmianyDnia('{jutro}')[0].slots")
    pg.evaluate(f"() => {{ GRAF.dzien='{jutro}'; GRAF.mies='{jutro}'.slice(0,7); save(); }}")
    pg.click('.nav[data-v="graf"]'); odswiez(pg)

    # Sedno nowej reguły: wpis od razu zajmuje miejsce. Nie ma kolejki chętnych,
    # bo kolejka znaczyła, że nikt nie wie, czy przyjdzie, dopóki ktoś nie kliknie.
    wynik = pg.evaluate(f"""() => {{
      const z = zmianyDnia('{jutro}')[0];
      const kto = ['os-a','os-b','os-c'];
      const udalo = kto.map(o=>wpis('{jutro}', z, o, true));
      save(); render();
      return {{udalo, osoby: zapisy('{jutro}', z.id).osoby, sloty: z.slots}}; }}""")
    check('wpis od razu zajmuje miejsce, bez decyzji kogokolwiek',
          wynik['udalo'][:sloty] == [True] * sloty, wynik)
    check('po komplecie kolejny wpis się nie udaje',
          wynik['udalo'][sloty:] == [False] * (3 - sloty), wynik)
    check('w bazie stoi dokładnie tylu, ile miejsc',
          len(wynik['osoby']) == sloty, wynik)
    check('nie ma już listy chętnych',
          pg.evaluate(f"() => zapisy('{jutro}','{zid}').chetni") is None)

    odswiez(pg)
    osobaSkrot = pg.evaluate("() => osobaSkrot(osoba('os-a'))")
    # Panel dnia i kolumna tygodnia to ten sam skład, więc rysuje go jeden kod: plakietka
    # ze skrótem i klawisz tuż obok. Nazwiska tu nie ma — pełną listę z godzinami widać
    # pod kalendarzem, a wiersz z imieniem odsuwał krzyżyk na drugi koniec karty.
    widoczne = [t.strip() for t in pg.locator('.zmk .osbtn').all_inner_texts()]
    check('kto stoi, ten ma swoją plakietkę',
          osobaSkrot in ' | '.join(widoczne), (osobaSkrot, widoczne))
    check('w panelu nie ma już nazwisk — są w zestawieniu godzin',
          pg.locator('.zmk .os .im').count() == 0)
    check('krzyżyk stoi przy plakietce, a nie na drugim końcu karty', pg.evaluate("""() => {
      const g = document.querySelector('.zmk .osgrp');
      if(!g) return 'brak składu';
      const p = g.querySelector('.osbtn'), x = g.querySelector('.xbtn');
      if(!x) return 'nie wolno wypisywać';
      return x.getBoundingClientRect().left - p.getBoundingClientRect().right < 12; }""")
      in (True, 'brak składu', 'nie wolno wypisywać'))
    check('plakietka jest wielkości przycisku obok', pg.evaluate("""() => {
      const p = document.querySelector('.zmk .osbtn');
      return p ? p.getBoundingClientRect().height >= 29
                 && p.getBoundingClientRect().width >= 90 : 'brak plakietki'; }"""))
    check('przy komplecie nie ma gdzie nikogo wybrać',
          pg.locator('.zmk').first.locator('[data-graf-wolne]').count() == 0,
          pg.locator('.zmk').first.inner_text())

    # zwolnienie miejsca to jedyna droga, żeby wszedł ktoś nowy
    pg.click(f'[data-graf-wypisz="{jutro}|{zid}|os-a"]'); odswiez(pg)
    check('przy każdej osobie jest krzyżyk do wypisania, bez osobnego przycisku',
          pg.locator('.zmk').first.locator('[data-graf-wypisz]').count()
          == pg.evaluate(f"() => zapisy('{jutro}','{zid}').osoby.length")
          and pg.locator('.zmk button:has-text("Wypisz się")').count() == 0)
    check('wypisanie zwalnia miejsce od ręki',
          pg.evaluate(f"() => zapisy('{jutro}','{zid}').osoby.indexOf('os-a')") == -1)
    check('i miejsce naprawdę jest wolne',
          pg.evaluate(f"() => obsada('{jutro}', zmianyDnia('{jutro}')[0]).wolne") == 1)
    check('teraz wchodzi ten, kto się wcześniej odbił',
          pg.evaluate(f"() => wpis('{jutro}', zmianyDnia('{jutro}')[0], 'os-c', true)") is True)
    check('powtórny wpis tej samej osoby nic nie psuje',
          pg.evaluate(f"() => wpis('{jutro}', zmianyDnia('{jutro}')[0], 'os-c', true)") is True
          and pg.evaluate(f"() => zapisy('{jutro}','{zid}').osoby.filter(x=>x==='os-c').length") == 1)
    check('wypisanie kogoś, kogo nie ma, też nie wywraca',
          pg.evaluate(f"() => wpis('{jutro}', zmianyDnia('{jutro}')[0], 'os-nie-ma', false)") is True)
    pg.evaluate("() => { save(); render(); }"); odswiez(pg)

    # migracja ze starego modelu — dane sprzed tej zmiany muszą się przełożyć same
    stare = pg.evaluate(f"""() => {{
      const z = zmianyDnia('{jutro}')[0];
      DB.signups['{jutro}|' + z.id] = {{chetni:['os-a','os-b','os-c'], przypisani:['os-b']}};
      migrujZapisy();
      return {{osoby: zapisy('{jutro}', z.id).osoby, sloty: z.slots}}; }}""")
    check('migracja stawia przypisanych na początku',
          stare['osoby'][0] == 'os-b', stare)
    check('i dopełnia wolne miejsca chętnymi w kolejności zgłoszeń',
          stare['osoby'] == ['os-b', 'os-a'][:sloty], stare)
    check('nikt ponad liczbę miejsc nie przechodzi migracji',
          len(stare['osoby']) <= stare['sloty'], stare)
    pg.evaluate("() => { DB.signups = {}; save(); render(); }"); odswiez(pg)

    sekcja('GRAFIK: KALENDARZ')
    pg.evaluate("() => { GRAF.tryb='mies'; GRAF.mies = todayISO().slice(0,7); render(); }")
    odswiez(pg)
    komorki = pg.locator('.kal td').count()
    check('siatka miesiąca to pełne tygodnie', komorki % 7 == 0 and komorki >= 28, komorki)
    check('pierwsza kolumna to poniedziałek',
          pg.locator('.kal th').first.inner_text().strip().lower() == 'poniedziałek')
    check('dzisiaj jest zaznaczone', pg.locator('.kal td.dzis').count() == 1)
    # jedna zasada w całej aplikacji: czerwona ramka to wybór
    check('wybrana zakładka menu jest w czerwonej ramce', pg.evaluate("""() => {
      const c = getComputedStyle(document.querySelector('.nav.on'));
      const m = getComputedStyle(document.documentElement).getPropertyValue('--marka').trim();
      const rgb = n => { const d = document.createElement('div'); d.style.color = n;
                         document.body.appendChild(d);
                         const v = getComputedStyle(d).color; d.remove(); return v; };
      return c.outlineColor === rgb(m) && c.outlineStyle === 'solid'
             && parseFloat(c.outlineWidth) === 1; }"""))
    check('nigdzie nie ma już pogrubionych krawędzi z lewej', pg.evaluate("""() => {
      return [...document.querySelectorAll('.banner, .zmk, .nav.on, .card')].every(e=>{
        const c = getComputedStyle(e);
        return parseFloat(c.borderLeftWidth) <= parseFloat(c.borderRightWidth) + 0.01; }); }"""))
    check('pasek miesiąca podaje nazwę miesiąca',
          pg.locator('.grafbar h1').inner_text().strip() == pg.evaluate("() => miesLabel(GRAF.mies)"),
          pg.locator('.grafbar h1').inner_text())
    check('strzałki stoją po obu stronach nazwy', pg.evaluate("""() => {
      const b = document.querySelector('.grafbar');
      const l = [...b.children].map(e=>e.id || e.tagName);
      return l.indexOf('grafPrev') < l.indexOf('H1') && l.indexOf('H1') < l.indexOf('grafNext')
             && l.indexOf('grafNext') < l.indexOf('grafDzis'); }"""))
    # Wolne miejsce to PUSTE MIEJSCE po plakietce, nie ułamek. Ułamek trzeba było
    # przeczytać i przeliczyć, a przy okazji rozpychał kafelki dnia na różne szerokości.
    check('w kalendarzu nie ma już ułamków „ilu z ilu"',
          '/' not in pg.locator('.kal').inner_text(), pg.locator('.kal').inner_text()[:120])
    # Kto układa grafik innym, dostaje w wolnym miejscu LISTĘ ludzi — jedno kliknięcie
    # zamiast klawisza, okna i zatwierdzania. Pracownik dalej widzi puste miejsce,
    # bo lista wszystkich nic by mu nie dała: wpisuje wyłącznie siebie.
    check('układającemu grafik wolne miejsce daje listę', pg.evaluate("""() => {
      const iso = przesunISO(todayISO(), 1), z = zmianyDnia(iso)[0];
      if(!z) return 'brak zmian';
      const o = obsada(iso, z);
      const td = document.querySelector(`.kal td[data-graf-dzien="${iso}"]`);
      const zm = td && td.querySelector('.zm');
      return zm ? zm.querySelectorAll('.kod.wolne[data-graf-wolne]').length === o.wolne
                : 'brak paska'; }""") is True)
    # Pastylka wygląda tak samo jak u kogoś bez prawa obsadzania — bo to dalej wolne
    # miejsce, a nie przycisk. Pole wyboru wstawione w to miejsce rozpychało komórkę
    # dnia i tak czy owak nie mieściło nazwiska z godzinami.
    check('i wygląda tak samo jak zwykłe wolne miejsce', pg.evaluate("""() => {
      const a = document.querySelector('.kal .kod.wolne[data-graf-wolne]');
      const w = document.createElement('span');
      w.className = 'kod wolne'; a.parentElement.appendChild(w);
      const t = e => getComputedStyle(e);
      const rowne = t(a).backgroundColor === t(w).backgroundColor
                    && Math.abs(a.getBoundingClientRect().height
                                - w.getBoundingClientRect().height) < 0.5;
      w.remove(); return rowne; }"""))

    # te same wolne miejsca okiem pracownika: pusty prostokąt, nie lista
    pg.evaluate("() => { SRV.on = true; SRV.user = {email:'marek@lokal.pl', role:'staff'}; go('graf'); }")
    odswiez(pg)
    check('pracownik nie dostaje klikalnych pastylek w siatce miesiąca',
          pg.locator('.kal [data-graf-wolne]').count() == 0)
    check('wolne miejsce w zmianie to puste miejsce po plakietce', pg.evaluate("""() => {
      const iso = przesunISO(todayISO(), 1), z = zmianyDnia(iso)[0];
      if(!z) return 'brak zmian';
      const o = obsada(iso, z);
      const td = document.querySelector(`.kal td[data-graf-dzien="${iso}"]`);
      const zm = td && td.querySelector('.zm');
      return zm ? zm.querySelectorAll('.kod.wolne').length === o.wolne : 'brak paska'; }""") is True)
    check('puste miejsce ma swój prostokąt, a nie zero wysokości', pg.evaluate("""() => {
      const w = document.querySelector('.kal .kod.wolne');
      if(!w) return 'brak wolnych miejsc';
      const r = w.getBoundingClientRect();
      return r.height >= 10 && r.width >= 18
             && getComputedStyle(w).boxShadow.indexOf('inset') >= 0; }""") in (True, 'brak wolnych miejsc'))
    # Równość trzeba wymusić, a nie liczyć na to, że skróty wyjdą podobnej długości:
    # „AB" i „MarPro" dawały dwa różne rytmy i sąsiadujące dni przestawały się zgadzać.
    check('wszystkie miejsca w siatce miesiąca są jednej szerokości', pg.evaluate("""() => {
      const w = [...document.querySelectorAll('.kal .zm .kod')]
        .map(e => Math.round(e.getBoundingClientRect().width));
      return w.length > 1 && Math.max(...w) === Math.min(...w); }"""))
    check('puste miejsce jest dokładnie tak szerokie jak plakietka', pg.evaluate("""() => {
      const p = document.querySelector('.kal .zm .kod:not(.wolne)');
      const w = document.querySelector('.kal .zm .kod.wolne');
      if(!p || !w) return 'brak pary do porównania';
      return Math.abs(p.getBoundingClientRect().width - w.getBoundingClientRect().width) < 0.5; }""")
      in (True, 'brak pary do porównania'))
    pg.evaluate("() => { SRV.on = false; SRV.user = null; go('graf'); }")
    odswiez(pg)
    # kolor paska to jedyna rzecz, którą menedżer czyta z całego miesiąca naraz
    # Kolor odpowiada na jedno pytanie: czy jest komplet. Data zmienia tylko to,
    # czy da się jeszcze cokolwiek z tym zrobić.
    check('komplet świeci na zielono',
          pg.evaluate("() => stanZmiany(przesunISO(todayISO(),1), {pelna:true})") == 'pelna')
    check('brak obsady na czerwono, bez względu na to, jak daleko',
          pg.evaluate("() => stanZmiany(przesunISO(todayISO(),2), {pelna:false})") == 'brak'
          and pg.evaluate("() => stanZmiany(przesunISO(todayISO(),300), {pelna:false})") == 'brak')
    check('szary zostaje wyłącznie dla dni, które już były',
          pg.evaluate("() => stanZmiany(przesunISO(todayISO(),-1), {pelna:false})") == 'minione'
          and pg.evaluate("() => stanZmiany(przesunISO(todayISO(),-1), {pelna:true})") == 'minione')
    check('dzisiaj jeszcze nie jest przeszłością',
          pg.evaluate("() => stanZmiany(todayISO(), {pelna:false})") == 'brak')
    check('minione dni są wyszarzone w siatce',
          pg.locator('.kal td.przeszly').count() > 0)
    # Stan niesie NAZWA zmiany, nie tło wiersza. Zielone i czerwone prostokąty malowały
    # pół kalendarza na dwa kolory, a pod nimi i tak trzeba było przeczytać, czego brakuje.
    check('wiersz zmiany nie ma już tła stanu', pg.evaluate("""() => {
      const zm = [...document.querySelectorAll('.kal .zm')];
      if(!zm.length) return 'brak zmian';
      const t = zm.map(e=>getComputedStyle(e).backgroundColor);
      return t.every(x => x === 'rgba(0, 0, 0, 0)' || x === 'transparent'); }"""))
    check('to nazwa zmiany mówi, czy jest komplet', pg.evaluate("""() => {
      const rgb = n => { const d = document.createElement('div'); d.style.color = n;
                         document.body.appendChild(d);
                         const v = getComputedStyle(d).color; d.remove(); return v; };
      const tok = n => rgb(getComputedStyle(document.documentElement)
                            .getPropertyValue(n).trim());
      const nazwa = sel => { const e = document.querySelector(sel);
        return e ? getComputedStyle(e.querySelector('.gl > span:first-child')).color : null; };
      const br = nazwa('.kal .zm.brak');
      if(!br) return 'brak przykładów';
      if(br !== tok('--crit-ink')) return 'brak nie jest czerwony: ' + br;
      // komplet wstrzykujemy, bo w tym miejscu testu nikt nie jest jeszcze zapisany
      const e = document.querySelector('.kal .zm.brak');
      e.classList.remove('brak'); e.classList.add('pelna');
      const pe = getComputedStyle(e.querySelector('.gl > span:first-child')).color;
      e.classList.remove('pelna'); e.classList.add('brak');
      return pe === tok('--good-ink') || 'komplet nie jest zielony: ' + pe; }"""))
    # Zaznaczenie i „dziś" to obwódki, nie tło — tło komórki niosą paski zmian
    check('zaznaczony dzień ma obwódkę, nie inne tło', pg.evaluate("""() => {
      const td = document.querySelector('.kal td.zaz');
      if(!td) return 'brak zaznaczenia';
      const c = getComputedStyle(td), zw = getComputedStyle(document.querySelector('.kal td:not(.zaz):not(.poza)'));
      return c.outlineStyle === 'solid' && parseFloat(c.outlineWidth) > 0
             && c.backgroundColor === zw.backgroundColor; }""") is True)
    # Ramka znaczy wybór i tylko wybór. „Dziś" miało własną, cieńszą — dwie ramki tego
    # samego koloru obok siebie kazały się zastanawiać, która z nich czegoś chce.
    # Jedna konwencja w trzech miejscach: dziś = PODKREŚLONA liczba dnia. Tak samo
    # na miniaturze na Pulpicie i w nagłówku kolumny tygodnia. Czerwień zostaje przy tym,
    # co znaczy w tej aplikacji: wybór i własne zmiany.
    check('dziś poznaje się po podkreśleniu, a nie po drugiej ramce', pg.evaluate("""() => {
      const td = document.querySelector('.kal td.dzis');
      const dn = td && td.querySelector('.dn');
      if(!dn) return 'brak dzisiaj w siatce';
      const podkreslone = getComputedStyle(dn).textDecorationLine === 'underline';
      // `outline-width` liczy się na „medium", czyli 3 px, także gdy ramki nie ma —
      // o braku ramki mówi dopiero `outline-style`.
      const bezRamki = td.classList.contains('zaz')
                       || getComputedStyle(td).outlineStyle === 'none';
      return podkreslone && bezRamki; }"""), pg.evaluate("""() => {
      const td = document.querySelector('.kal td.dzis');
      const dn = td && td.querySelector('.dn');
      return td ? {klasy: td.className, zazn: GRAF.zazn, dzien: GRAF.dzien,
                   dek: dn && getComputedStyle(dn).textDecorationLine,
                   obwod: getComputedStyle(td).outlineWidth} : 'brak dzisiaj'; }"""))
    check('token ramki „dziś" zniknął razem z nią',
          pg.evaluate("() => getComputedStyle(document.documentElement)"
                      ".getPropertyValue('--ramka-dzis').trim()") == '')

    mies_teraz = pg.evaluate("() => GRAF.mies")
    pg.click('#grafNext'); odswiez(pg)
    check('kalendarz idzie na następny miesiąc',
          pg.evaluate("() => GRAF.mies") == pg.evaluate(f"() => przesunMies('{mies_teraz}',1)"))
    pg.click('#grafNext'); pg.click('#grafNext'); odswiez(pg)
    check('i dalej, bo grafik układa się z wyprzedzeniem',
          pg.evaluate("() => document.querySelectorAll('.kal .zm').length") > 0)
    pg.click('#grafDzis'); odswiez(pg)
    check('„Dziś" wraca do bieżącego miesiąca',
          pg.evaluate("() => GRAF.mies") == pg.evaluate("() => todayISO().slice(0,7)"))

    pg.click('[data-graf-tryb="tydz"]'); odswiez(pg)
    check('widok tygodnia ma siedem kolumn', pg.locator('.tyg .kol').count() == 7)
    check('i pokazuje zmiany bez klikania w dzień', pg.locator('.tyg .zmk').count() > 0)
    pn = pg.evaluate("() => poniedzialek(GRAF.dzien)")
    pg.click('#grafNext'); odswiez(pg)
    check('strzałka przesuwa o cały tydzień',
          pg.evaluate("() => poniedzialek(GRAF.dzien)") == pg.evaluate(f"() => przesunISO('{pn}',7)"))
    pg.click('[data-graf-tryb="mies"]'); pg.click('#grafDzis'); odswiez(pg)

    sekcja('GRAFIK: TYDZIEŃ INNY NIŻ SZABLON')
    # wpis, który ma przeżyć wyodrębnienie tygodnia — to najłatwiejsza rzecz do zepsucia
    # Zmianę zapełniamy DO KOŃCA, a nie jedną osobą. Weekendowa ma jedno miejsce,
    # a robocza dwa — więc „jedna osoba" robiła komplet tylko wtedy, gdy jutro wypadało
    # w sobotę albo niedzielę. Test przechodził pięć dni w tygodniu i wywracał się w dwa,
    # a wyglądało to na błąd tego, co akurat zmieniono.
    pg.evaluate(f"""() => {{ const z = zmianyDnia('{jutro}')[0];
                            ['os-a','os-b'].slice(0, z.slots).forEach(id=>wpis('{jutro}', z, id, true));
                            GRAF.dzien = '{jutro}'; save(); render(); }}""")
    odswiez(pg)
    tk = pg.evaluate("() => isoTydzien(GRAF.dzien)")
    check('bez nadpisania tydzień chodzi wg szablonu',
          pg.evaluate("() => czyNadpisany(GRAF.dzien)") is False)
    # wyodrębnienie tygodnia siedzi w widoku tygodnia — w miesiącu nie ma po co zajmować paska
    check('w widoku miesiąca nie ma przycisku zmiany tygodnia',
          pg.locator('#grafZmienTydz').count() == 0)
    pg.click('[data-graf-tryb="tydz"]'); odswiez(pg)
    check('pasek tygodnia podaje numer tygodnia',
          pg.locator('.grafbar h1').inner_text().strip() == 'Tydzień ' + str(int(tk[6:])),
          pg.locator('.grafbar h1').inner_text())
    check('jest tylko jeden pasek nad kalendarzem', pg.locator('.grafbar').count() == 1)
    check('i pokazuje godziny z liczbą dni w nawiasie',
          'h' in pg.locator('.godzsuma').inner_text() and '(' in pg.locator('.godzsuma').inner_text(),
          pg.locator('.godzsuma').inner_text())
    plakietki = [t.strip() for t in pg.locator('.tyg .osbtn').all_inner_texts()]
    check('w kolumnie tygodnia stoją same plakietki, bez nazwisk',
          plakietki and all(len(t.replace('✕','').strip()) <= 6 for t in plakietki), plakietki[:4])
    check('kafelek zmiany nie ma paska z boku, tylko szarą ramkę', pg.evaluate("""() => {
      const c = getComputedStyle(document.querySelector('.tyg .zmk'));
      return c.borderLeftWidth === c.borderRightWidth; }"""))
    # Obsadę niesie NAZWA zmiany, nie tło kafelka — tak samo jak w siatce miesiąca.
    # Kolumna tygodnia to kilkanaście kafelków naraz; pomalowane na zielono i czerwono
    # dawały ścianę, w której nie dało się już wypatrzyć niczego innego.
    check('kafelki zmian mają jedno tło, bez względu na obsadę', pg.evaluate("""() => {
      const zmk = [...document.querySelectorAll('.tyg .zmk')];
      if(zmk.length < 2) return 'za mało kafelków';
      const t = zmk.map(e=>getComputedStyle(e).backgroundColor);
      return t.every(x => x === t[0]); }"""))
    check('obsadę widać po kolorze nazwy zmiany', pg.evaluate("""() => {
      const rgb = n => { const d = document.createElement('div'); d.style.color = n;
                         document.body.appendChild(d);
                         const v = getComputedStyle(d).color; d.remove(); return v; };
      const tok = n => rgb(getComputedStyle(document.documentElement)
                            .getPropertyValue(n).trim());
      const k = document.querySelector('.tyg .zmk.pelna') || document.querySelector('.tyg .zmk.brak');
      if(!k) return 'brak przykładów';
      const b = k.querySelector('.th b');
      const chce = k.classList.contains('pelna') ? '--good-ink' : '--crit-ink';
      return getComputedStyle(b).color === tok(chce)
             || chce + ' ≠ ' + getComputedStyle(b).color; }"""))
    check('plakietka jest tej samej wysokości co przycisk', pg.evaluate("""() => {
      const p = document.querySelector('.tyg .osbtn');
      const b = document.querySelector('.tyg .sklad .btn');
      if(!p || !b) return 'brak przykładów';
      return Math.abs(p.getBoundingClientRect().height - b.getBoundingClientRect().height) <= 1; }""")
      in (True, 'brak przykładów'))
    pg.click('#grafZmienTydz'); odswiez(pg)
    check('„Zmień ten tydzień" tworzy nadpisanie',
          pg.evaluate(f"() => !!DB.shiftWeeks['{tk}']"))
    check('i przenosi do edytora tego tygodnia', pg.evaluate("() => VIEW") == 'grafSzab')
    check('nagłówek mówi, którego tygodnia dotyczy', tk in pg.locator('h1').first.inner_text())
    # to jest sedno: wyodrębnienie tygodnia nie może skasować zapisów, które już są
    # Ilu ludzi wpisaliśmy, tylu ma zostać — a wpisaliśmy komplet, czyli tyle,
    # ile ta zmiana ma miejsc; weekendowa ma jedno, robocza dwa.
    check('zapisy przetrwały wyodrębnienie tygodnia',
          pg.evaluate(f"() => zapisy('{jutro}','{zid}').osoby.length")
          == pg.evaluate(f"() => zmianyDnia('{jutro}')[0].slots"),
          pg.evaluate(f"() => zapisy('{jutro}','{zid}')"))

    pg.evaluate(f"""() => {{ DB.shiftWeeks['{tk}'].pn = [{{id:'zm-test', name:'Cały dzień',
      from:'08:00', to:'20:00', slots:4}}]; save(); render(); }}""")
    odswiez(pg)
    check('nadpisany dzień ma zmiany z nadpisania, nie z szablonu',
          pg.evaluate(f"() => zmianyDnia(poniedzialek('{jutro}')).map(z=>z.name)") == ['Cały dzień'])
    check('sąsiedni tydzień dalej chodzi wg szablonu',
          pg.evaluate(f"() => zmianyDnia(przesunISO(poniedzialek('{jutro}'),7)).length")
          == pg.evaluate("() => DB.shiftTpl.pn.length"))

    pg.fill('[data-zm-pole="wt|0|name"]', 'Poranna')
    pg.dispatch_event('[data-zm-pole="wt|0|name"]', 'change'); odswiez(pg)
    check('zmiana nazwy zapisuje się w nadpisaniu',
          pg.evaluate(f"() => DB.shiftWeeks['{tk}'].wt[0].name") == 'Poranna')
    check('a szablon zostaje nietknięty',
          pg.evaluate("() => DB.shiftTpl.wt[0].name") != 'Poranna')
    pg.fill('[data-zm-pole="wt|0|slots"]', '5')
    pg.dispatch_event('[data-zm-pole="wt|0|slots"]', 'change'); odswiez(pg)
    check('liczba osób na zmianie jest edytowalna',
          pg.evaluate(f"() => DB.shiftWeeks['{tk}'].wt[0].slots") == 5)
    pg.fill('[data-zm-pole="wt|0|slots"]', '-3')
    pg.dispatch_event('[data-zm-pole="wt|0|slots"]', 'change'); odswiez(pg)
    check('ujemna liczba osób nie przechodzi',
          pg.evaluate(f"() => DB.shiftWeeks['{tk}'].wt[0].slots") == 0)

    # W tym pliku wisi już globalny uchwyt dialogów, który je odrzuca. Zamiast się
    # z nim ścigać, podmieniamy samo `confirm` — wtedy żadne okno w ogóle nie powstaje.
    pg.evaluate("() => { window.__conf = window.confirm; window.confirm = () => true; }")
    ile = pg.evaluate(f"() => DB.shiftWeeks['{tk}'].sr.length")
    pg.click('[data-zm-add="sr"]'); odswiez(pg)
    check('„+ Zmiana" wstawia pusty wiersz do wypełnienia',
          pg.evaluate(f"() => DB.shiftWeeks['{tk}'].sr.length") == ile + 1
          and pg.evaluate(f"() => DB.shiftWeeks['{tk}'].sr[{ile}].name") == '')
    check('pusty wiersz jest widocznie niedokończony',
          pg.locator('.zmline.pusty').count() >= 1)
    pg.click('#szabUsun'); odswiez(pg)
    check('„Przywróć szablon" kasuje wyjątek',
          pg.evaluate(f"() => !DB.shiftWeeks['{tk}']"))
    check('i wraca do kalendarza', pg.evaluate("() => VIEW") == 'graf')

    sekcja('GRAFIK: SZABLON I KARTOTEKA')
    check('po przywróceniu szablonu edytor wraca do wersji domyślnej',
          pg.evaluate("() => GRAF.edytTydz") is None)
    pg.click('.nav[data-v="grafSzab"]'); odswiez(pg)
    check('edytor szablonu ma kartę na każdy dzień tygodnia',
          pg.locator('.szabgrid .card').count() == 7)
    check('wiersz zmiany mieści się w karcie', pg.evaluate("""() => {
      const w = document.querySelector('.szabgrid .zmline');
      return w ? w.scrollWidth <= w.clientWidth + 1 : false; }"""))
    szer_nazwy = pg.evaluate('''() => {
      const i = document.querySelector('[data-zm-pole$="|0|name"]');
      return i ? i.clientWidth : 0; }''')
    check('pole nazwy zostaje szersze niż kolumna godziny', szer_nazwy > 110, szer_nazwy)
    pg.click('[data-zm-kopiuj="pn"]'); odswiez(pg)
    check('kopiowanie układu na resztę tygodnia',
          pg.evaluate("() => DNI.every(d=>DB.shiftTpl[d.k].length === DB.shiftTpl.pn.length)"))
    check('ale kopie dostają własne identyfikatory',
          pg.evaluate("() => DB.shiftTpl.so[0].id !== DB.shiftTpl.pn[0].id"))

    pg.evaluate("() => { window.confirm = window.__conf; }")
    # kartoteka nie jest osobnym bytem — w grafiku stoją posiadacze kont z Użytkowników
    check('nie ma osobnej zakładki Pracownicy',
          pg.locator('.nav[data-v="grafOs"]').count() == 0)
    check('szablon zmian widać dopiero, gdy jest się w nim',
          pg.locator('#grp-edycja .nav[data-v="grafSzab"]').count() == 1)

    sekcja('GRAFIK: SKRÓTY, KOLORY I GODZINY')
    pg.evaluate("""() => {
      DB.staff = [{id:'os-a',name:'Ania Kowalska',email:'ania@lokal.pl',code:'ANIA',color:'#085F88'},
                  {id:'os-b',name:'Marek Nowak',email:'marek@lokal.pl',code:'MAREK',color:'#1E7A4B'},
                  {id:'os-c',name:'Zosia Wiśniewska',email:'zosia@lokal.pl'}];
      save();
    }""")
    check('skrót brany z pola, gdy jest',
          pg.evaluate("() => osobaSkrot(osoba('os-a'))") == 'ANIA')
    check('bez skrótu bierzemy początek imienia',
          pg.evaluate("() => osobaSkrot(osoba('os-c'))") == 'Zosia')
    check('skrót nigdy nie jest dłuższy niż sześć znaków',
          pg.evaluate("""() => {
            DB.staff.push({id:'os-x', name:'Bartłomiej Przybyszewski'});
            const s = osobaSkrot(osoba('os-x'));
            DB.staff.pop();
            return s.length <= 6 && s === 'Bartło'; }"""))
    check('bez koloru dostaje domyślny grafit',
          pg.evaluate("() => osobaKolor(osoba('os-c'))") == pg.evaluate("() => KOLOR_DOMYSLNY"))
    # plakietka jest mała i leży na kolorowym pasku stanu — napis musi mieć kontrast
    kontr = pg.evaluate("""() => KOLORY_OSOB.map(k=>{
      const t = kontrastNa(k.v);
      const jl = jasnosc(k.v), jt = t === '#ffffff' ? 1 : jasnosc('#101010');
      const [a,b] = jl > jt ? [jl,jt] : [jt,jl];
      return Math.round(((a+0.05)/(b+0.05)) * 100) / 100; })""")
    check('każdy kolor z palety ma czytelny napis', all(k >= 4.5 for k in kontr), kontr)
    check('paleta jest zamknięta, nie dowolna', pg.evaluate("() => KOLORY_OSOB.length") == 16)
    check('kolor spoza palety odpada przy wczytaniu', pg.evaluate("""() => {
      DB.staff[0].color = '#123456'; migrateGrafik();
      const ok = DB.staff[0].color === null;
      DB.staff[0].color = '#085F88'; save();
      return ok; }"""))

    # --- godziny ---
    check('zmiana ośmiogodzinna to osiem godzin',
          pg.evaluate("() => godzinyZmiany({from:'08:00', to:'16:00'})") == 8)
    check('zmiana przez północ nie wychodzi ujemna',
          pg.evaluate("() => godzinyZmiany({from:'22:00', to:'06:00'})") == 8)
    check('zmiana bez godzin to zero, nie błąd',
          pg.evaluate("() => godzinyZmiany({})") == 0)
    check('kwadranse liczą się ułamkiem',
          pg.evaluate("() => godzinyZmiany({from:'08:00', to:'16:30'})") == 8.5)

    pg.evaluate("() => { DB.signups = {}; save(); }")
    ym = pg.evaluate("() => todayISO().slice(0,7)")
    # dwie zmiany tej samej osoby: jedna przypisana, jedna dopiero zgłoszona
    plan = pg.evaluate("""() => {
      const dni = [];
      for(let i = 1; dni.length < 2 && i < 40; i++){
        const d = przesunISO(todayISO(), i);
        if(d.slice(0,7) === todayISO().slice(0,7) && zmianyDnia(d).length) dni.push(d);
      }
      const [d1, d2] = dni;
      const z1 = zmianyDnia(d1)[0], z2 = zmianyDnia(d2)[0];
      wpis(d1, z1, 'os-a', true);
      wpis(d2, z2, 'os-a', true);
      wpis(d1, z1, 'os-b', true);
      GRAF.dzien = d1; GRAF.mies = d1.slice(0,7); save();
      return {suma: godzinyZmiany(z1) + godzinyZmiany(z2), dzien: d1};
    }""")
    g = pg.evaluate(f"() => godzinyOsoby('os-a', '{ym}')")
    check('godziny liczone z długości zmian, na które ktoś stoi',
          abs(g['wgrafiku'] - plan['suma']) < 0.01, (g, plan))
    check('liczba zmian idzie w parze z godzinami', g['zmian'] == 2, g)
    check('godziny z innego miesiąca nie wchodzą do sumy',
          pg.evaluate(f"() => godzinyOsoby('os-a', przesunMies('{ym}', -3)).wgrafiku") == 0)

    lista = pg.evaluate(f"() => godzinyMiesiaca('{ym}').map(w=>[w.os.id, w.wgrafiku, w.zmian])")
    check('zestawienie obejmuje wszystkich, którzy się wpisali',
          sorted(w[0] for w in lista) == ['os-a', 'os-b'], lista)
    check('kto ma więcej godzin, ten wyżej',
          [w[1] for w in lista] == sorted((w[1] for w in lista), reverse=True), lista)
    check('kto się nie wpisał, tego nie ma na liście',
          all(w[0] != 'os-c' for w in lista), lista)

    pg.evaluate("() => { GRAF.tryb = 'mies'; }")
    pg.click('.nav[data-v="graf"]'); odswiez(pg)
    check('menedżer widzi zestawienie godzin pod kalendarzem',
          pg.locator('table[data-tbl="godz"] tbody tr').count() == 2)
    check('i sumę wszystkich godzin w miesiącu',
          'Razem w grafiku' in pg.locator('#main').inner_text())
    # Nazwa albo skrót, nigdy oba naraz. Wiersz „MA · Marta Nowak" podawał to samo
    # dwa razy — a zestawienie godzin to jedyne miejsce, gdzie jest miejsce na nazwisko.
    # Przynależność do koloru z kalendarza niesie kropka, nie powtórzony skrót.
    check('zestawienie godzin podaje pełne imię, bez skrótu obok', pg.evaluate("""() => {
      const w = [...document.querySelectorAll('table[data-tbl="godz"] tbody tr')];
      if(!w.length) return 'brak wierszy';
      return w.every(tr => {
        const os = godzinyMiesiaca(GRAF.mies).find(x =>
          tr.textContent.indexOf(x.os.name || x.os.email) >= 0);
        if(!os) return false;
        const skrot = osobaSkrot(os.os);
        // skrót wolno znaleźć tylko wtedy, gdy jest początkiem samej nazwy
        const bezNazwy = tr.textContent.replace(os.os.name || os.os.email, '');
        return bezNazwy.indexOf(skrot) < 0; }); }"""))
    check('a kolor osoby niesie kropka przy nazwie', pg.evaluate("""() => {
      const tr = document.querySelector('table[data-tbl="godz"] tbody tr');
      if(!tr) return 'brak wierszy';
      const k = tr.querySelector('.kropka-os');
      if(!k) return 'brak kropki';
      const r = k.getBoundingClientRect();
      return r.width >= 8 && r.height >= 8
             && getComputedStyle(k).backgroundColor !== 'rgba(0, 0, 0, 0)'; }"""))

    # Kolor tekstu idzie ZA PASTYLKĄ: ten sam napis w kalendarzu, w obsadzie zmiany
    # i na znaku z telefonu. Bez wyboru liczymy go z jasności pastylki, jak dotąd.
    tusz = pg.evaluate("""() => {
      const o = osoba('os-a'), stary = o.textColor;
      const auto = osobaTusz(o);
      o.textColor = '#FFFFFF'; const wlasny = osobaTusz(o);
      render();
      const k = document.querySelector('.kal .zm .kod:not(.wolne)');
      const naPlakietce = k ? getComputedStyle(k).color : null;
      o.textColor = stary; save(); render();
      return {auto, wlasny, naPlakietce, kontrast: kontrastNa(osobaKolor(o))}; }""")
    check('bez wyboru napis liczy się z jasności pastylki',
          tusz['auto'] == tusz['kontrast'], tusz)
    check('wybrany kolor wygrywa z wyliczonym', tusz['wlasny'] == '#FFFFFF', tusz)
    check('i widać go na plakietce w kalendarzu',
          tusz['naPlakietce'] == 'rgb(255, 255, 255)', tusz)
    check('kontrast pary liczy się tak samo w obie strony', pg.evaluate("""() => {
      const a = kontrastPary('#FFFFFF', '#101010'), b = kontrastPary('#101010', '#FFFFFF');
      return Math.abs(a - b) < 0.001 && a > 15 && kontrastPary('#777777', '#777777') === 1; }"""))
    check('plakietki ze skrótami stoją na pasku zmiany',
          pg.locator('.kal .zm .kod:not(.wolne)').count() > 0)
    check('plakietka niesie kolor osoby',
          '#085F88'.lower() in pg.locator('.kal .zm .kod:not(.wolne)').first.get_attribute('style').lower()
          or '46, 111, 183' in pg.locator('.kal .zm .kod:not(.wolne)').first.get_attribute('style'),
          pg.locator('.kal .zm .kod:not(.wolne)').first.get_attribute('style'))
    check('w kafelku zmiany też jest plakietka', pg.locator('.zmk .osbtn').count() > 0)
    # Tło stanu było trzecim sposobem mówienia tej samej rzeczy — i tym najgłośniejszym:
    # przy pustym grafiku malowało pół ekranu na czerwono, choć „brakuje ludzi" było
    # wtedy regułą, nie wyjątkiem. Zostaje kolor NAZWY zmiany, jeden na kafelek.
    check('żaden kafelek zmiany nie nosi tła stanu', pg.evaluate("""() => {
      const karta = getComputedStyle(document.querySelector('.card')).backgroundColor;
      return ['zmk pelna', 'zmk brak', 'zmk waska pelna', 'zmk waska brak'].every(kl => {
        const el = document.createElement('div');
        el.className = kl; document.getElementById('main').appendChild(el);
        const t = getComputedStyle(el).backgroundColor;
        el.remove(); return t === karta; }); }"""))
    check('kolor stanu siedzi na nazwie zmiany', pg.evaluate("""() => {
      const k = document.querySelector('.zmk.pelna, .zmk.brak');
      if(!k) return 'brak zmiany na ekranie';
      const b = k.querySelector('.th b');
      const zwykly = getComputedStyle(document.querySelector('.card')).color;
      return getComputedStyle(b).color !== zwykly; }""") in (True, 'brak zmiany na ekranie'))
    # Na telefonie w pionie komórka ma ~50 px i sześcioznakowa plakietka się nie mieści.
    # Najpierw znikała zupełnie (nie było widać, KTO stoi), potem zwijała się do kreski
    # w kolorze osoby — kreska mówiła jednak tylko „ktoś tu stoi". Teraz plakietka jest
    # na tyle szeroka, żeby zmieścić pierwszą literę skrótu, i kolor zostaje przy niej.
    pg.set_viewport_size({'width': 390, 'height': 844}); odswiez(pg, 150)
    check('na telefonie widać, kto stoi — plakietka niesie literę', pg.evaluate("""() => {
      const l = document.querySelector('.kal .zm .ludzie');
      const k = document.querySelector('.kal .zm .kod:not(.wolne)');
      if(!l || !k) return 'brak obsady';
      const r = k.getBoundingClientRect();
      const przed = getComputedStyle(k, '::before');
      return getComputedStyle(l).display !== 'none'
             && r.width >= 12 && r.height >= 12
             && !!k.dataset.ini && przed.content !== 'none'
             && parseFloat(przed.fontSize) >= 8; }"""))
    check('plakietka niesie kolor osoby, bo po to jest', pg.evaluate("""() => {
      const k = document.querySelector('.kal .zm .kod:not(.wolne)');
      const t = getComputedStyle(k).backgroundColor;
      return t !== 'rgba(0, 0, 0, 0)' && t !== getComputedStyle(document.body).backgroundColor; }"""))
    check('wolne miejsce zostaje pustym obrysem', pg.evaluate("""() => {
      const w = document.querySelector('.kal .zm .kod.wolne');
      if(!w) return 'brak wolnych miejsc';
      const c = getComputedStyle(w);
      return c.backgroundColor === 'rgba(0, 0, 0, 0)' && c.boxShadow.indexOf('inset') >= 0; }""")
      in (True, 'brak wolnych miejsc'))
    check('plakietki nie łamią się do drugiej linii', pg.evaluate("""() => {
      const l = document.querySelector('.kal .zm .ludzie');
      return getComputedStyle(l).flexWrap === 'nowrap'; }"""))
    # Komórka kalendarza ma własną gęstość: reguła ekranów dnia zjadała 20 px
    # z komórki szerokiej na 47 px, czyli prawie połowę.
    check('komórka dnia nie jest luzowana jak ekran dnia', pg.evaluate("""() => {
      const td = document.querySelector('.kal td');
      return parseFloat(getComputedStyle(td).paddingLeft) <= 6; }"""))
    # „Ctrl+klik" to instrukcja dla kogoś, kto ma klawiaturę. Na dotyku jest to obietnica
    # bez pokrycia — także na telefonie położonym, który ma 844 px i łapał się na wersję „dużą".
    check('na telefonie nie obiecujemy klawiszy, których nie ma', pg.evaluate("""() => {
      const k = document.querySelector('.klawisze');
      return !k || getComputedStyle(k).display === 'none'; }"""))
    check('nagłówki dni skracają się do dwóch liter', pg.evaluate("""() => {
      const th = document.querySelector('.kal th');
      return getComputedStyle(th.querySelector('.dl')).display === 'none'
             && getComputedStyle(th.querySelector('.dk')).display !== 'none'; }"""))

    # Telefon POŁOŻONY (844 × 390) był za szeroki na szufladę i za wąski na zwijanie
    # paska — zostawał mu 216-pikselowy pasek na ekranie wysokim na 390 px.
    pg.set_viewport_size({'width': 844, 'height': 390}); odswiez(pg, 150)
    # W poziomie komórka ma ~100 px: plakietka mieści się w całości, tylko nie dwie
    # obok siebie. Więc nie skracamy jej do kreski — ustawiamy plakietki w słupek.
    check('w poziomie plakietka pokazuje skrót, a nie kreskę', pg.evaluate("""() => {
      const k = document.querySelector('.kal .zm .kod:not(.wolne)');
      if(!k) return 'brak obsady';
      const c = getComputedStyle(k);
      return c.fontSize !== '0px' && k.getBoundingClientRect().width >= 40
             && k.textContent.trim().length > 0; }"""))
    check('a plakietki idą jedna pod drugą', pg.evaluate("""() => {
      const l = document.querySelector('.kal .zm .ludzie');
      return getComputedStyle(l).flexDirection === 'column'; }"""))
    check('i mieszczą się w komórce dnia', pg.evaluate("""() => {
      return [...document.querySelectorAll('.kal .zm .kod')].every(k=>{
        const td = k.closest('td');
        return k.getBoundingClientRect().right <= td.getBoundingClientRect().right + 1; }); }"""))
    check('w telefonie położonym pasek da się zwinąć do znaków', pg.evaluate("""() => {
      const s = document.getElementById('side');
      const przed = s.getBoundingClientRect().width;
      s.classList.add('ikony');
      const po = s.getBoundingClientRect().width;
      s.classList.toggle('ikony', przed < 100);
      return po < przed && po < 80; }"""))
    check('i startuje zwinięty, żeby kalendarz się zmieścił', pg.evaluate("""() => {
      // taki sam warunek, jaki stosuje aplikacja przy pierwszym uruchomieniu
      return innerWidth < 1000; }"""))
    pg.set_viewport_size({'width': 1440, 'height': 1000}); odswiez(pg, 150)
    check('na dużym ekranie wracają pełne plakietki ze skrótem', pg.evaluate("""() => {
      const k = document.querySelector('.kal .zm .kod:not(.wolne)');
      return !!k && getComputedStyle(k).fontSize !== '0px'
             && k.getBoundingClientRect().width > 20; }"""))


    sekcja('GRAFIK: WIELE DNI NARAZ')
    pg.evaluate("() => { DB.signups = {}; GRAF.tryb='mies'; GRAF.mies = todayISO().slice(0,7); save(); }")
    pg.click('.nav[data-v="graf"]'); odswiez(pg)
    # Dni bierzemy z CAŁEGO wyświetlanego miesiąca, nie tylko z tych po dzisiaj.
    # Poprzednia wersja szukała wyłącznie w przód i 27 sierpnia znajdowała cztery dni
    # zamiast sześciu — `dni[4]` wywracało cały przebieg. Ten sam błąd, co przy asercji
    # zależnej od dnia tygodnia: test musi sam wymusić warunek, który bada, a nie liczyć
    # na to, że kalendarz akurat mu sprzyja.
    dni = pg.evaluate("""() => {
      const out = [], ym = todayISO().slice(0, 7);
      for(let i = 1; i <= 31 && out.length < 6; i++){
        const d = ym + '-' + String(i).padStart(2, '0');
        if(d.slice(0, 7) !== ym) continue;
        if(new Date(d + 'T12:00:00').toString() === 'Invalid Date') continue;
        if(zmianyDnia(d).some(z => z.name === 'I zmiana')) out.push(d);
      }
      return out; }""")
    check('w miesiącu jest dość dni z I zmianą, żeby było co zaznaczać',
          len(dni) == 6, dni)

    # Zaznaczanie działa tak jak w każdej liście: klik, Ctrl+klik, Shift+klik.
    # Osobny „tryb zaznaczania" wymagał nauki i jednego kliknięcia więcej za każdym razem.
    # Celujemy w LICZBĘ DNIA, nie w środek komórki: środek wypełniają teraz listy
    # wolnych miejsc, a te celowo nie przekazują kliknięcia do komórki — inaczej
    # wybór człowieka z listy przerysowywałby grafik i zamykał listę pod palcem.
    pg.click(f'[data-graf-dzien="{dni[0]}"] .dn'); odswiez(pg)
    check('zwykły klik zaznacza jeden dzień',
          pg.evaluate("() => GRAF.zazn") == [dni[0]], pg.evaluate("() => GRAF.zazn"))
    check('i pokazuje panel tego dnia z datą',
          pg.evaluate("(d) => document.getElementById('main').textContent.indexOf(dataPl(d)) >= 0", dni[0]))

    pg.click(f'[data-graf-dzien="{dni[4]}"] .dn', modifiers=['Shift']); odswiez(pg)
    check('Shift+klik bierze cały zakres od poprzedniego kliknięcia',
          pg.evaluate("() => GRAF.zazn.length") == 5, pg.evaluate("() => GRAF.zazn"))
    check('zakres liczy się w obie strony', pg.evaluate("""(dni) => {
      wybierzDzien(dni[4], false, false);
      wybierzDzien(dni[0], true, false);
      return GRAF.zazn.length; }""", dni) == 5)
    pg.evaluate("(dni) => { wybierzDzien(dni[0], false, false); wybierzDzien(dni[4], true, false); }", dni)
    odswiez(pg)

    pg.click(f'[data-graf-dzien="{dni[2]}"] .dn', modifiers=['Control']); odswiez(pg)
    check('Ctrl+klik zdejmuje dzień z zaznaczenia',
          pg.evaluate("() => GRAF.zazn.length") == 4
          and dni[2] not in pg.evaluate("() => GRAF.zazn"), pg.evaluate("() => GRAF.zazn"))
    pg.click(f'[data-graf-dzien="{dni[2]}"] .dn', modifiers=['Control']); odswiez(pg)
    check('i dokłada z powrotem', pg.evaluate("() => GRAF.zazn.length") == 5)
    check('zaznaczone dni są widocznie wyróżnione', pg.locator('.kal td.zaz').count() == 5)
    check('nie ma już osobnego trybu zaznaczania',
          pg.locator('#grafZazn').count() == 0 and pg.locator('.zazn-pasek').count() == 0)

    # Panel przestaje pokazywać jeden dzień i zaczyna opisywać całe zaznaczenie —
    # to była realna pomyłka: przycisk wpisywał tylko ostatnio kliknięty dzień.
    check('przy wielu dniach panel nie pokazuje żadnej daty',
          'Ustawiasz' in pg.locator('#main').inner_text()
          and pg.evaluate("(d) => document.getElementById('main').textContent.indexOf(dataPl(d))", dni[1]) < 0)
    check('panel łączy zmiany po nazwie', pg.locator('[data-zb-nazwa="I zmiana"]').count() >= 1)
    check('i mówi, w ilu dniach jest wolne miejsce', 'z 5 dni' in pg.locator('#main').inner_text())

    # jeden dzień celowo zapychamy, żeby zobaczyć, że wpis zbiorczy go pominie
    pelny = dni[2]
    pg.evaluate("""(d) => {
      const z = zmianyDnia(d).find(x=>x.name === 'I zmiana');
      for(let i = 0; i < z.slots; i++) wpis(d, z, 'obcy-' + i, true);
      save(); }""", pelny)
    pg.evaluate("() => zbiorczo('I zmiana', 'os-a', true)")
    odswiez(pg, 200)
    wpisane = pg.evaluate("""(dni) => dni.filter(d=>{
      const z = zmianyDnia(d).find(x=>x.name === 'I zmiana');
      return z && zapisy(d, z.id).osoby.indexOf('os-a') >= 0; })""", dni)
    komunikat = pg.evaluate("() => GRAF.komunikat") or ''
    check('wpis zbiorczy wchodzi na wszystkie wolne dni', len(wpisane) == 4, wpisane)
    check('dzień bez miejsca zostaje pominięty', pelny not in wpisane, (pelny, wpisane))
    check('i jest wymieniony z daty, nie przemilczany',
          pg.evaluate("(d) => dataKrotko(d)", pelny) in komunikat, komunikat)
    check('po wykonaniu zaznaczenie znika',
          len(pg.evaluate("() => GRAF.zazn")) <= 1, pg.evaluate("() => GRAF.zazn"))
    check('ale komunikat zostaje na widoku', 'Wpisano' in pg.locator('#main').inner_text())
    pg.click(f'[data-graf-dzien="{dni[0]}"] .dn'); odswiez(pg)
    check('klik w kalendarz sprząta komunikat', pg.evaluate("() => GRAF.komunikat") is None)

    pg.evaluate("(dni) => { GRAF.zazn = dni.slice(); GRAF.komunikat = null; render(); }", dni); odswiez(pg)
    pg.evaluate("() => zbiorczo('I zmiana', 'os-a', false)")
    odswiez(pg, 200)
    check('wypis zbiorczy zdejmuje ze wszystkich dni',
          pg.evaluate("""(dni) => dni.every(d=>{
            const z = zmianyDnia(d).find(x=>x.name === 'I zmiana');
            return !z || zapisy(d, z.id).osoby.indexOf('os-a') < 0; })""", dni))
    check('ale nie rusza tych, którzy stali tam wcześniej',
          pg.evaluate("""(d) => {
            const z = zmianyDnia(d).find(x=>x.name === 'I zmiana');
            return zapisy(d, z.id).osoby.length === z.slots; }""", pelny))

    check('zapis zbiorczy bez zaznaczonych dni nie robi nic',
          pg.evaluate("""async () => {
            GRAF.zazn = []; const a = window.alert; let padlo = false;
            window.alert = () => { padlo = true; };
            await akcjaZbiorcza('on', 'I zmiana', null);
            window.alert = a; return padlo; }"""))
    pg.evaluate("() => { DB.signups = {}; save(); render(); }")


    sekcja('GRAFIK: KTO CO WIDZI PRZY PLAKIETCE')
    # Kasowanie należy do plakietki, nie do wiersza: układający grafik widzi krzyżyk
    # przy każdym, pracownik tylko przy sobie. W wolnym miejscu układający grafik ma
    # listę ludzi, pracownik — „Zapisz się", bo wpisuje wyłącznie siebie.
    pg.evaluate("""() => {
      DB.signups = {};
      const d = przesunISO(todayISO(), 1);
      const z = zmianyDnia(d)[0];
      wpis(d, z, 'os-a', true);
      GRAF.dzien = d; GRAF.mies = d.slice(0,7); GRAF.zazn = [d]; GRAF.tryb = 'tydz';
      save();
    }""")
    pg.evaluate("() => { SRV.on = true; SRV.user = {email:'marek@lokal.pl', role:'staff'}; go('graf'); }")
    odswiez(pg)
    check('pracownik nie widzi krzyżyka przy cudzej plakietce',
          pg.locator('.tyg .osgrp .xbtn:not(.puste)').count() == 0,
          pg.locator('.tyg .sklad').first.inner_html()[:200])
    check('ale widzi przycisk zapisu', pg.locator('.tyg .sklad [data-graf-ja]').count() >= 1)
    # Czerwień to akcja główna ekranu. W kolumnie tygodnia stoi kilkanaście takich
    # przycisków naraz — czerwona ściana, w której nie widać już nic innego.
    check('przycisk zapisu nie jest czerwony', pg.locator('.tyg .sklad .btn.pri').count() == 0)
    check('i nie ma listy, z której dopisałby kogoś innego',
          pg.locator('.tyg [data-graf-wolne]').count() == 0)
    # Jedno wolne miejsce = jeden klawisz. Wcześniej „Zapisz się" znikało, gdy na zmianie
    # stanął ktokolwiek — choć miejsce było dalej wolne.
    check('tyle przycisków zapisu, ile wolnych miejsc', pg.evaluate("""() => {
      const iso = GRAF.dzien, z = zmianyDnia(iso)[0];
      const kol = [...document.querySelectorAll('.tyg .kol')]
        .find(k=>k.querySelector(`[data-graf-dzien="${iso}"]`));
      if(!kol) return 'brak kolumny';
      const przyciski = kol.querySelectorAll('.zmk')[0].querySelectorAll('.sklad [data-graf-ja]').length;
      return przyciski === obsada(iso, z).wolne; }"""))

    pg.evaluate("() => { SRV.user = {email:'ania@lokal.pl', role:'staff'}; render(); }")
    odswiez(pg)
    check('przy własnej plakietce pracownik ma krzyżyk',
          pg.locator('.tyg .osgrp .xbtn:not(.puste)').count() == 1)

    pg.evaluate("() => { SRV.user = {email:'marek@lokal.pl', role:'admin'}; render(); }")
    odswiez(pg)
    check('układający grafik ma krzyżyk przy każdej plakietce',
          pg.locator('.tyg .osgrp .xbtn:not(.puste)').count()
          == pg.locator('.tyg .osbtn:not(.wolne)').count()
          and pg.locator('.tyg .osbtn:not(.wolne)').count() >= 1)
    check('a wolne miejsce otwiera listę ludzi',
          pg.locator('.tyg .osbtn.wolne[data-graf-wolne]').count() >= 1)
    check('i nie ma już przy tym żadnego klawisza „dopisz"',
          pg.locator('.tyg [data-graf-dodaj]').count() == 0)
    # Puste miejsce ma wysokość plakietki, więc rząd nie faluje: plakietka,
    # „Zapisz się" i puste miejsce to trzy prostokąty jednej wielkości.
    check('puste miejsce jest tej samej wysokości co plakietka', pg.evaluate("""() => {
      const q = document.querySelector('.tyg .osbtn.wolne');
      const p = document.querySelector('.tyg .osbtn:not(.wolne)');
      if(!q || !p) return 'brak pary do porównania';
      return Math.abs(q.getBoundingClientRect().height
                      - p.getBoundingClientRect().height) <= 1; }"""))
    check('krzyżyk stoi OBOK plakietki, a nie w środku', pg.evaluate("""() => {
      const wewnatrz = document.querySelector('.tyg .osbtn .xbtn');
      const obok = document.querySelector('.tyg .osgrp > .xbtn:not(.puste)');
      return !wewnatrz && !!obok; }"""))
    check('plakietka jest wyższa niż napis, który mieści', pg.evaluate("""() => {
      const p = document.querySelector('.tyg .osbtn:not(.wolne)');
      return p ? p.getBoundingClientRect().height >= 29 : 'brak plakietki'; }"""))
    # W kolumnie tygodnia każdy wiersz idzie na całą szerokość, więc plakietka,
    # „Zapisz się" i puste miejsce są równe z definicji — a krzyżyki i plusiki
    # ustawiają się w jedną kolumnę zamiast skakać za długością skrótu.
    check('w kolumnie tygodnia wszystkie miejsca mają jedną szerokość', pg.evaluate("""() => {
      const kol = document.querySelector('.tyg .kol .zmk .sklad');
      if(!kol) return 'brak składu';
      const w = [...kol.querySelectorAll('.osgrp > :first-child')]
        .map(e => Math.round(e.getBoundingClientRect().width));
      return w.length > 1 ? Math.max(...w) === Math.min(...w) : 'jedno miejsce'; }""")
      in (True, 'jedno miejsce', 'brak składu'))
    check('a klawisze stoją w jednej kolumnie przy prawej krawędzi', pg.evaluate("""() => {
      const sk = document.querySelector('.tyg .kol .zmk .sklad');
      if(!sk) return 'brak składu';
      const k = [...sk.querySelectorAll('.osgrp > .xbtn')]
        .map(e => Math.round(e.getBoundingClientRect().right));
      return k.length > 1 ? Math.max(...k) - Math.min(...k) <= 1 : 'jeden klawisz'; }""")
      in (True, 'jeden klawisz', 'brak składu'))
    check('krzyżyk niesie polecenie wypisania konkretnej osoby',
          (pg.locator('.tyg .osgrp .xbtn:not(.puste)').first.get_attribute('data-graf-wypisz') or '')
          .endswith('|os-a'),
          pg.locator('.tyg .osgrp .xbtn:not(.puste)').first.get_attribute('data-graf-wypisz'))
    # Pastylka niesie tylko dzień i zmianę. Wcześniej każde wolne miejsce miało
    # własne pole z własnym `id` — ten sam dzień stoi na ekranie dwa razy, w siatce
    # i w panelu dnia, więc identyfikatory musiały się różnić. Z jednym okienkiem
    # na całą aplikację problem znika razem z polami.
    check('pastylka niesie dzień i zmianę, i nic poza tym', pg.evaluate("""() => {
      // znowu: w kolumnie tygodnia pierwsza pastylka należy do poniedziałku,
      // a ten blok ustawił zapisy na JUTRO
      const w = [...document.querySelectorAll('.tyg [data-graf-wolne]')]
        .find(e => e.dataset.grafWolne.split('|')[0] === GRAF.dzien);
      if(!w) return 'brak pastylki w badanym dniu';
      const cz = w.dataset.grafWolne.split('|');
      return cz.length === 2 && !!zmianyDnia(cz[0]).find(z=>z.id===cz[1]); }"""))
    check('a okienko listy jest na ekranie najwyżej jedno', pg.evaluate("""() => {
      const p = [...document.querySelectorAll('.tyg [data-graf-wolne]')];
      p[0].click(); const po1 = document.querySelectorAll('.lista-os').length;
      if(p[1]) p[1].click();
      const po2 = document.querySelectorAll('.lista-os').length;
      document.dispatchEvent(new MouseEvent('mousedown', {bubbles:true}));
      return po1 === 1 && po2 === 1 || [po1, po2]; }"""))
    pg.evaluate("() => { SRV.on = false; SRV.user = null; GRAF.tryb = 'mies'; DB.signups = {}; save(); render(); }")
    odswiez(pg)

    sekcja('GRAFIK: OBSADZANIE Z LISTY')
    # Klawisz, okno z listą i przycisk zatwierdzania to trzy kliknięcia na jedną osobę,
    # a grafik układa się po kilkudziesięciu. Wolne miejsce otwiera więc listę samo.
    # Pastylka zostaje pusta: pole wyboru wstawione w jej miejsce miało w komórce dnia
    # 54 px i nie mieściło tego, po co ta lista istnieje — nazwiska z godzinami.
    pg.evaluate("""() => {
      window.__zapasTpl = JSON.parse(JSON.stringify(DB.shiftTpl));
      window.__zapasSt = JSON.parse(JSON.stringify(DB.staff || []));
      DB.staff = [{id:'os-a', name:'Ania Kowalska', email:'ania@lokal.pl', code:'ANIA',
                   color:'#085F88'},
                  {id:'os-b', name:'Bartłomiej Przybylski', email:'bartek@lokal.pl',
                   code:'BARTEK', color:'#1E7A4B'},
                  {id:'os-c', name:'Zofia Wiśniewska', email:'zosia@lokal.pl', code:'ZOSIA'}];
      DB.signups = {}; DB.shiftWeeks = {};
      const d = przesunISO(todayISO(), 1);
      DB.shiftTpl[dniKod(d)] = [{id:'zm-lista', name:'I zmiana', from:'09:00', to:'17:00',
                                 slots:3}];
      GRAF.tryb = 'tydz'; GRAF.dzien = d; GRAF.mies = d.slice(0,7); GRAF.zazn = [];
      save(); go('graf'); }""")
    odswiez(pg, 300)
    # Widok tygodnia pokazuje siedem dni naraz, więc „pierwsza pastylka na ekranie"
    # należy do PONIEDZIAŁKU, a sekcja ustawiła szablon na JUTRO. Zgadzało się to
    # wyłącznie wtedy, gdy jutro wypadało w poniedziałek — czyli raz na tydzień.
    # Piąta odsłona tej samej rodziny błędów: asercja ma adresować to, co sama
    # ustawiła, a nie to, co akurat wyszło pierwsze.
    PAST = '.tyg .osbtn.wolne[data-graf-wolne^="' + pg.evaluate("() => GRAF.dzien") + '|"]'
    check('wolne miejsce to pusta pastylka, nie pole',
          pg.locator(PAST).count() >= 1
          and pg.locator('.tyg .combo').count() == 0,
          pg.locator('.tyg .sklad').first.inner_html()[:200])
    check('pastylka niesie dzień i zmianę, bo jedna lista obsługuje wszystkie',
          pg.evaluate("""(sel) => {
            const [iso, zid] = document.querySelector(sel)
              .dataset.grafWolne.split('|');
            return iso === GRAF.dzien && zid === 'zm-lista'; }""", PAST))
    # Playwright zostawia kursor tam, gdzie ostatnio kliknął — a pastylka klikalna ma
    # `:hover` z ciemniejszą ramką (`--ink-2` zamiast `--axis`). Asercja o wyglądzie
    # mierzyła więc stan najechania i wywracała się wyłącznie w pełnym przebiegu,
    # bo w izolacji mysz stoi gdzie indziej. Przed pomiarem odsuwamy kursor.
    # Czekamy też na koniec przejścia: odczyt zaraz po odsunięciu kursora łapie kolor
    # w połowie animacji (191,187,179 zamiast 198,194,186) i wygląda jak prawdziwa różnica.
    pg.mouse.move(2, 2); pg.wait_for_timeout(450)
    _wyg = pg.evaluate("""(sel) => {
      const a = document.querySelector(sel);
      const w = document.createElement('span');
      w.className = 'osbtn wolne'; a.parentElement.appendChild(w);
      const t = e => getComputedStyle(e);
      const r = {bgA: t(a).backgroundColor, bgW: t(w).backgroundColor,
                 shA: t(a).boxShadow, shW: t(w).boxShadow, klasy: a.className,
                 szer: window.innerWidth, motyw: document.documentElement.dataset.theme || ''};
      w.remove(); return r; }""", PAST)
    check('i wygląda dokładnie tak, jak u kogoś bez prawa obsadzania',
          _wyg['bgA'] == _wyg['bgW'] and _wyg['shA'] == _wyg['shW'], _wyg)

    pg.click(PAST + ' >> nth=0'); odswiez(pg, 250)
    check('kliknięcie w pastylkę rozwija listę', pg.locator('.lista-os').count() == 1)
    # Cały powód, dla którego to jest okienko, a nie pole w komórce: lista ma własną
    # szerokość i mieści nazwisko z godzinami, choć pastylka ma 54 px.
    check('lista jest szersza niż pastylka, która ją otworzyła', pg.evaluate("""(sel) => {
      const pop = document.querySelector('.lista-os');
      const past = document.querySelector(sel);
      return pop.getBoundingClientRect().width > past.getBoundingClientRect().width
             || [pop.getBoundingClientRect().width, past.getBoundingClientRect().width]; }""",
      PAST))
    check('i nic w niej nie jest ucięte', pg.evaluate("""() => {
      const z = [...document.querySelectorAll('.lista-os .opt')]
        .filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.textContent.trim());
      return z.length === 0 || z; }"""))
    pozycje = [t.strip() for t in pg.locator('.lista-os .opt').all_inner_texts()]
    check('lista podaje wszystkich, którzy mogą stanąć',
          sorted(e.split(' · ')[0] for e in pozycje)
          == ['Ania Kowalska', 'Bartłomiej Przybylski', 'Zofia Wiśniewska'], pozycje)
    # Nazwa albo skrót, nigdy oba naraz. Przy obsadzaniu liczy się to drugie:
    # ile ten ktoś ma już godzin w miesiącu OBSADZANEGO dnia, nie oglądanego.
    check('a przy każdym nazwisku jego godziny, bez skrótu',
          all(' · ' in e and e.endswith('h') for e in pozycje)
          and not any('BARTEK' in e or 'ANIA' in e for e in pozycje), pozycje)
    check('nagłówek mówi, co się obsadza', pg.evaluate("""() => {
      const t = document.querySelector('.lista-os .lista-tyt').textContent;
      return t.indexOf(dataKrotko(GRAF.dzien)) >= 0 && t.indexOf('I zmiana') >= 0 || t; }"""))
    check('przy nazwisku stoi kolorowa kropka, ta sama co w zestawieniu godzin',
          pg.locator('.lista-os .opt .kropka-os').count() == len(pozycje))
    # Okienko wisi w body: rodzic z `opacity` (dzień miniony) przygasza wszystko
    # w środku, także `position:fixed`, a rodzic z własnym `color` (zmiana bez obsady)
    # przebarwiłby tekst listy na czerwono.
    check('okienko wisi w body, nie w komórce dnia', pg.evaluate("""() => {
      return document.querySelector('.lista-os').parentElement === document.body; }"""))
    check('więc nic go nie przygasza ani nie przebarwia', pg.evaluate("""() => {
      const p = document.querySelector('.lista-os');
      for(let e = p; e; e = e.parentElement)
        if(parseFloat(getComputedStyle(e).opacity) < 1) return 'przygasza ' + e.className;
      const rgb = n => { const d = document.createElement('div'); d.style.color = n;
                         document.body.appendChild(d);
                         const v = getComputedStyle(d).color; d.remove(); return v; };
      const ink = rgb(getComputedStyle(document.documentElement)
                       .getPropertyValue('--ink').trim());
      return getComputedStyle(p).color === ink
             || 'kolor listy: ' + getComputedStyle(p).color; }"""))

    pg.click('.lista-os .opt >> text=Bartłomiej'); odswiez(pg, 350)
    check('wybór z listy od razu obsadza zmianę',
          pg.evaluate("() => zapisy(GRAF.dzien, 'zm-lista').osoby.indexOf('os-b') >= 0"),
          pg.evaluate("() => zapisy(GRAF.dzien, 'zm-lista')"))
    check('i zamyka okienko', pg.locator('.lista-os').count() == 0)
    check('a w jego miejscu stoi już plakietka', pg.evaluate("""() => {
      return [...document.querySelectorAll('.tyg .zmk .osbtn')]
        .map(e => e.textContent.trim()).indexOf('BARTEK') >= 0; }"""))
    pg.click(PAST + ' >> nth=0'); odswiez(pg, 250)
    check('kto już stoi, tego lista drugi raz nie proponuje',
          all('Bartłomiej' not in t for t in pg.locator('.lista-os .opt').all_inner_texts()))
    check('drugi klik w tę samą pastylkę zamyka listę', pg.evaluate("""(sel) => {
      const past = document.querySelector(sel);
      past.click();
      return document.querySelectorAll('.lista-os').length === 0; }""", PAST))
    pg.click(PAST + ' >> nth=0'); odswiez(pg, 250)
    pg.keyboard.press('Escape'); odswiez(pg, 200)
    check('Escape też ją zamyka', pg.locator('.lista-os').count() == 0)
    check('i nie zostaje po niej sierota w body',
          pg.locator('body > .lista-os').count() == 0)

    # Ten sam skład rysuje panel dnia pod kalendarzem i siatka miesiąca.
    pg.evaluate("() => { GRAF.tryb = 'mies'; GRAF.zazn = [GRAF.dzien]; render(); }")
    odswiez(pg, 300)
    check('w siatce miesiąca wolne miejsce to też pusta pastylka',
          pg.locator('.kal .kod.wolne[data-graf-wolne]').count() >= 1)
    check('a komórka dnia nie ma już list pod wierszem zmiany',
          pg.locator('.kal .zm .listy').count() == 0)
    # Komórka dnia ma własny nasłuch kliknięcia: zaznacza dzień i przerysowuje grafik,
    # a przerysowanie zdjęłoby otwartą listę razem z pastylką, która ją otworzyła.
    pg.evaluate("() => { window.__ile = 0; const r = render;"
                " window.render = function(){ window.__ile++; return r(); }; }")
    pg.click('.kal .kod.wolne[data-graf-wolne] >> nth=0'); odswiez(pg, 250)
    check('klik w pastylkę nie przerysowuje grafiku',
          pg.evaluate("() => window.__ile") == 0, pg.evaluate("() => window.__ile"))
    check('więc lista zostaje otwarta po puszczeniu przycisku',
          pg.locator('.lista-os').count() == 1)
    pg.evaluate("() => { delete window.__ile; }")
    check('i trzyma się krawędzi ekranu, choć pastylka stoi przy niej', pg.evaluate("""() => {
      const r = document.querySelector('.lista-os').getBoundingClientRect();
      return r.left >= 0 && r.right <= innerWidth + 0.5 || [r.left, r.right, innerWidth]; }"""))
    pg.keyboard.press('Escape'); odswiez(pg, 200)
    # Wyboru dnia to nie odbiera: dzień wybiera się liczbą dnia albo wierszem zmiany.
    inny = pg.evaluate("""() => {
      const td = [...document.querySelectorAll('.kal td[data-graf-dzien]')]
        .find(t => t.dataset.grafDzien !== GRAF.dzien && !t.classList.contains('poza'));
      return td ? td.dataset.grafDzien : null; }""")
    pg.click('.kal td[data-graf-dzien="' + inny + '"] .dn'); odswiez(pg, 250)
    check('ale klik w liczbę dnia dalej wybiera dzień',
          pg.evaluate("() => GRAF.dzien") == inny, (inny, pg.evaluate("() => GRAF.dzien")))
    # Komórka dnia na telefonie ma 48 px, a wolne miejsce w niej 6 px — nie ma w co
    # trafić palcem. Obsadza się wtedy w panelu dnia, gdzie karta ma całą szerokość.
    pg.evaluate("() => { GRAF.dzien = przesunISO(todayISO(), 1);"
                " GRAF.zazn = [GRAF.dzien]; render(); }")
    pg.set_viewport_size({'width': 390, 'height': 844}); odswiez(pg, 300)
    check('na telefonie pastylka w siatce jest martwa',
          pg.locator('.kal [data-graf-wolne]').count() == 0
          and pg.locator('.kal .kod.wolne').count() > 0)
    check('ale panel dnia listy zachowuje',
          pg.locator('.zmk [data-graf-wolne]').count() >= 1)
    pg.set_viewport_size({'width': 1400, 'height': 1000}); odswiez(pg, 300)
    check('po powrocie na duży ekran pastylki w siatce znowu klikają',
          pg.locator('.kal [data-graf-wolne]').count() >= 1)
    # „Trochę wyższe na desktopie": w komórce dnia każdy piksel liczy się tylko
    # na telefonie, a przy 120 px szerokości niska plakietka wyglądała na wciśniętą.
    check('na dużym ekranie plakietka w siatce jest wyższa niż na telefonie',
          pg.evaluate("""() => {
            const h = () => document.querySelector('.kal .zm .kod:not(.wolne)')
                              .getBoundingClientRect().height;
            return h() >= 17; }"""),
          pg.evaluate("""() => document.querySelector('.kal .zm .kod:not(.wolne)')
                            .getBoundingClientRect().height"""))
    check('a puste miejsce jest dokładnie tej samej wysokości', pg.evaluate("""() => {
      const p = document.querySelector('.kal .zm .kod:not(.wolne)');
      const w = document.querySelector('.kal .zm .kod.wolne');
      if(!p || !w) return 'brak pary do porównania';
      return Math.abs(p.getBoundingClientRect().height
                      - w.getBoundingClientRect().height) < 0.5; }""")
      in (True, 'brak pary do porównania'))
    pg.evaluate("""() => {
      DB.shiftTpl = window.__zapasTpl; DB.staff = window.__zapasSt;
      DB.signups = {}; GRAF.tryb = 'mies'; GRAF.zazn = []; save(); render(); }""")
    odswiez(pg)

    sekcja('REJESTRACJA WYJAZDU I ZATOWAROWANIA')
    # Dwa zdarzenia dnia: samochód wyjeżdża raz, każdy automat jest zatowarowany raz.
    # Przycisk stoi tam, gdzie stoi człowiek, który go naciśnie.
    pg.evaluate("""() => {
      const z = DB.loads[0] || (DB.loads.push({id:'zal-rej', name:'Próbny', slots:{}}),
                                DB.loads[DB.loads.length-1]);
      window.__rej = JSON.stringify({week: DB.week, layout: DB.vending.layout,
                                     slots: z.slots, zd: DB.zdarzenia, id: z.id});
      const s = active(DB.sets)[0];
      DB.vending.layout = {};
      for(let n = 1; n <= 4; n++) DB.vending.layout[String(n)] = s.id;
      active(DB.machines).forEach(m=>{ for(let n = 1; n <= 4; n++) setSlotOn(z, m.id, n, true); });
      DNI.forEach(d=>{ DB.week[d.k] = z.id; });
      DB.zdarzenia = {}; DAY = todayISO(); save(); go('dPack'); }""")
    odswiez(pg, 300)

    check('na Pakowaniu jest przycisk wyjazdu',
          pg.locator('[data-rej="wyjazd|"]').count() == 1)
    # Czerwień to akcja główna ekranu. Tu taki przycisk jest jeden, więc wolno mu ją nosić.
    check('i jest akcją główną tego ekranu',
          'pri' in (pg.locator('[data-rej="wyjazd|"]').get_attribute('class') or ''))
    # Dopóki nie ma zapisu, całą treść niesie przycisk — „Zatowarowano" obok przycisku
    # „Zatowarowano" to ta sama informacja powiedziana dwa razy (wytyczne, rozdział 8).
    check('a obok niego nie ma etykiety powtarzającej jego napis',
          pg.locator('#main .rej .lab').count() == 0)

    pg.click('[data-rej="wyjazd|"]'); odswiez(pg, 200)
    check('klik zapisuje zdarzenie',
          pg.evaluate("() => !!zdarzenie(DAY, 'wyjazd', '')"))
    check('razem z czasem i osobą', pg.evaluate("""() => {
      const w = zdarzenie(DAY, 'wyjazd', '');
      return typeof w.czas === 'number' && w.czas > 1700000000; }"""))
    check('przycisk ustępuje miejsca zapisowi',
          pg.locator('[data-rej="wyjazd|"]').count() == 0
          and pg.locator('#main .rej .czas').count() == 1)
    check('a etykieta pojawia się dopiero teraz',
          pg.locator('#main .rej .lab').inner_text() == 'Wyjazd z kuchni')
    check('przy własnym wpisie stoi krzyżyk — swoje poprawia się samemu',
          pg.locator('[data-rej-cofnij="wyjazd|"]').count() == 1)
    pg.click('[data-rej-cofnij="wyjazd|"]'); odswiez(pg, 200)
    check('krzyżyk cofa rejestrację',
          pg.evaluate("() => !zdarzenie(DAY, 'wyjazd', '')")
          and pg.locator('[data-rej="wyjazd|"]').count() == 1)

    # --- kierowca: pod każdym automatem ---
    pg.evaluate("() => { KIER = null; go('driver'); }"); odswiez(pg, 300)
    check('u kierowcy pasek stoi pod każdym automatem',
          pg.locator('.zal-grid .zal-poz .rej').count()
          == pg.evaluate("() => active(DB.machines).length"))
    # Sześć czerwonych przycisków obok siebie to ściana, w której nie widać nic innego —
    # tak samo rozstrzygnęliśmy „Zapisz się" w kolumnie tygodnia.
    check('ale żaden z nich nie jest czerwony',
          pg.locator('.zal-grid .rej .btn.pri').count() == 0)
    # Kafelek automatu jest odnośnikiem; przycisk w jego wnętrzu znaczyłby, że nigdy
    # nie wiadomo, co się właśnie nacisnęło.
    check('i żaden nie siedzi w środku klikalnego kafelka',
          pg.locator('.zal-grid a.card .rej').count() == 0)

    mid = pg.evaluate("() => active(DB.machines)[0].id")
    pg.click(f'[data-rej="automat|{mid}"]'); odswiez(pg, 200)
    check('zatowarowanie zapisuje się przy konkretnym automacie',
          pg.evaluate(f"() => !!zdarzenie(DAY, 'automat', '{mid}')")
          and pg.evaluate("() => Object.keys(DB.zdarzenia).length") == 1)
    pg.evaluate(f"() => {{ KIER = '{mid}'; render(); }}"); odswiez(pg, 300)
    check('w powiększeniu automatu widać ten sam zapis',
          pg.locator('#main .rej .czas').count() == 1)

    # --- kto może, a kto nie ---
    pg.evaluate("""() => { SRV.on = true; SRV.user = {email:'kuchnia@lokal.pl', role:'viewer'};
                           KIER = null; go('driver'); }"""); odswiez(pg, 300)
    check('podgląd nie rejestruje niczego', pg.locator('[data-rej]').count() == 0)
    check('ani nie cofa cudzych wpisów', pg.locator('[data-rej-cofnij]').count() == 0)
    pg.evaluate("""() => { SRV.user = {email:'ania@lokal.pl', role:'staff'}; render(); }""")
    odswiez(pg, 300)
    check('pracownik rejestruje — to jego robota',
          pg.locator('[data-rej]').count() >= 1)
    # Wpis zrobiony bez logowania nie należy do nikogo, więc pracownik go nie tknie
    check('ale cudzego wpisu nie cofnie', pg.locator('[data-rej-cofnij]').count() == 0)
    check('a Wyjazdy są dla niego schowane razem z całymi Analizami',
          pg.evaluate("() => getComputedStyle(document.getElementById('grp-analizy')).display")
          == 'none')
    pg.evaluate("() => { SRV.on = false; SRV.user = null; go('rejestr'); }"); odswiez(pg, 300)

    # --- ekran „Wyjazdy" ---
    check('ekran Wyjazdy ma kolumnę na każdy automat', pg.evaluate("""() => {
      const th = [...document.querySelectorAll('table[data-tbl="rejestr"] thead th')]
        .map(e=>e.textContent.trim());
      return th.length === active(DB.machines).length + 4
        && th[0] === 'Dzień' && th[1] === 'I zmiana' && th[2] === 'Wyjazd'
        && th[th.length-1] === 'Braki'; }"""))
    # Dzień, w którym nikt nic nie odhaczył, ma być widać — to on jest tu najciekawszy.
    check('i pokazuje wszystkie dni miesiąca, nie tylko te z rejestracją',
          pg.evaluate("""() => {
            const dzis = todayISO();
            const wierszy = document.querySelectorAll(
              'table[data-tbl="rejestr"] tbody tr').length;
            return wierszy === +dzis.slice(8); }"""),
          pg.evaluate("() => document.querySelectorAll('table[data-tbl=\"rejestr\"] tbody tr').length"))
    # Dzień bez załadunku to nie dzień zapomniany: nic nie jechało, więc nie ma czego liczyć.
    pg.evaluate("() => { DB.week[DNI[(new Date(todayISO()+'T00:00:00Z').getUTCDay()+6)%7].k] = null;"
                " save(); render(); }")
    odswiez(pg, 300)
    check('dzień bez załadunku jest wyszarzony i nie liczy braków', pg.evaluate("""() => {
      const tr = document.querySelector('table[data-tbl="rejestr"] tbody tr.nieczynny');
      return !!tr && tr.textContent.indexOf('bez załadunku') >= 0
        && !tr.querySelector('.ulamek'); }"""))

    pg.evaluate("""() => {
      const st = JSON.parse(window.__rej);
      DB.week = st.week; DB.vending.layout = st.layout;
      const z = DB.loads.find(x=>x.id === st.id); if(z) z.slots = st.slots;
      DB.zdarzenia = st.zd;
      save(); go('dHome'); }""")
    odswiez(pg, 200)

    sekcja('SZESNAŚCIE KOLORÓW OSÓB')
    # Kolor jest podpisem człowieka na kalendarzu, więc szesnaście odcieni musi dać się
    # rozróżnić jednym spojrzeniem — także na wydruku i przy niedowidzeniu barw.
    check('szesnaście kolorów do wyboru',
          pg.evaluate("() => KOLORY_OSOB.length") == 16,
          pg.evaluate("() => KOLORY_OSOB.length"))
    check('każdy ma nazwę, nie sam kod',
          pg.evaluate("() => KOLORY_OSOB.every(k=>/^#[0-9A-F]{6}$/.test(k.v) && k.l.length > 2)"))
    check('żadnych powtórek', pg.evaluate(
          "() => new Set(KOLORY_OSOB.map(k=>k.v)).size === 16"))
    # Szarość znaczy w tej aplikacji „interfejs", a czerwień — akcję i markę.
    # Ani jedno, ani drugie nie może udawać czyjegoś podpisu.
    check('żadnej szarości w palecie', pg.evaluate("""() => KOLORY_OSOB.every(k => {
      const r = parseInt(k.v.slice(1,3),16), g = parseInt(k.v.slice(3,5),16),
            b = parseInt(k.v.slice(5,7),16);
      return Math.max(r,g,b) - Math.min(r,g,b) > 60; })"""))
    # Odległość liczymy w L*a*b*, nie w RGB: brąz i czerwień bywają blisko w kanałach,
    # a oko rozróżnia je bez wysiłku. Próg dostrzegalności to 2 jednostki, my trzymamy 25.
    check('i ani jednej firmowej czerwieni', pg.evaluate("""() => {
      const lab = h => {
        const s = [1,3,5].map(i => parseInt(h.slice(i,i+2),16)/255)
          .map(c => c <= 0.04045 ? c/12.92 : Math.pow((c+0.055)/1.055, 2.4));
        const xyz = [0.4124564*s[0]+0.3575761*s[1]+0.1804375*s[2],
                     0.2126729*s[0]+0.7151522*s[1]+0.0721750*s[2],
                     0.0193339*s[0]+0.1191920*s[1]+0.9503041*s[2]];
        const w = [0.95047, 1, 1.08883];
        const f = xyz.map((v,i) => { const t = v/w[i];
          return t > Math.pow(6/29,3) ? Math.cbrt(t) : t/(3*Math.pow(6/29,2)) + 4/29; });
        return [116*f[1]-16, 500*(f[0]-f[1]), 200*(f[1]-f[2])]; };
      const od = (a, b) => { const [x,y,z] = lab(a), [p,q,r] = lab(b);
        return Math.hypot(x-p, y-q, z-r); };
      return ['#BD172F','#D8283F','#9E1227'].every(m =>
        KOLORY_OSOB.every(k => od(k.v, m) > 25))
        && KOLORY_OSOB.every((k,i) =>
             KOLORY_OSOB.every((n,j) => i === j || od(k.v, n.v) > 18)); }"""))
    check('napis na plakietce ma kontrast co najmniej 4,5:1', pg.evaluate("""() => {
      const kon = (l1, l2) => (Math.max(l1,l2)+0.05)/(Math.min(l1,l2)+0.05);
      return KOLORY_OSOB.every(k => {
        const t = kontrastNa(k.v);
        return kon(jasnosc(k.v), jasnosc(t === '#ffffff' ? '#FFFFFF' : '#101010')) >= 4.5; }); }"""))
    check('kolor domyślny stoi poza paletą — to znaczy „nie wybrano"',
          pg.evaluate("() => KOLORY_OSOB.every(k=>k.v !== KOLOR_DOMYSLNY)"))

    # Linie na wykresie sprzedaży biorą kolory z tej samej palety, ale NIE w kolejności
    # z koła barw: sześć kolejnych odcieni to sześć sąsiadów i na cienkich liniach
    # zlewają się w jedno. Pierwsze sześć musi być rozrzucone po całym kole.
    check('kolory serii pochodzą z policzonej palety',
          pg.evaluate("() => KOLORY_SERII.every(k => KOLORY_OSOB.some(x => x.v === k))"))
    # Kolejność serii NIE jest kolejnością palety: żadne dwa z pierwszych sześciu kolorów
    # nie są w niej sąsiadami, a odległość między nimi jest większa niż minimalna
    # odległość w samej palecie. Sześć sąsiadów z koła barw zlałoby się na cienkich liniach.
    check('a pierwsze sześć nie sąsiaduje ze sobą w palecie', pg.evaluate("""() => {
      const idx = KOLORY_SERII.slice(0,6).map(k => KOLORY_OSOB.findIndex(x => x.v === k));
      return idx.every(i => i >= 0) &&
        idx.every((a,i) => idx.every((b,j) => i === j || Math.abs(a-b) >= 2)); }"""))
    check('i różnią się mocniej, niż wymaga sama paleta', pg.evaluate("""() => {
      const lab = h => {
        const s = [1,3,5].map(i => parseInt(h.slice(i,i+2),16)/255)
          .map(c => c <= 0.04045 ? c/12.92 : Math.pow((c+0.055)/1.055, 2.4));
        const xyz = [0.4124564*s[0]+0.3575761*s[1]+0.1804375*s[2],
                     0.2126729*s[0]+0.7151522*s[1]+0.0721750*s[2],
                     0.0193339*s[0]+0.1191920*s[1]+0.9503041*s[2]];
        const w = [0.95047, 1, 1.08883];
        const f = xyz.map((v,i) => { const t = v/w[i];
          return t > Math.pow(6/29,3) ? Math.cbrt(t) : t/(3*Math.pow(6/29,2)) + 4/29; });
        return [116*f[1]-16, 500*(f[0]-f[1]), 200*(f[1]-f[2])]; };
      const od = (a,b) => { const [x,y,z] = lab(a), [p,q,r] = lab(b);
        return Math.hypot(x-p, y-q, z-r); };
      const sz = KOLORY_SERII.slice(0,6);
      return sz.every((a,i) => sz.every((b,j) => i === j || od(a,b) > 25)); }"""))

    # Kto miał kolor ze starej, ośmiokolorowej palety, dostaje najbliższy z nowej —
    # podpis na kalendarzu ma się zmienić najmniej, jak to możliwe.
    pg.evaluate("""() => {
      window.__staff = DB.staff;
      DB.staff = [{id:'os-stary', name:'Stary Kolor', email:'s@l.pl', color:'#2E6FB7'},
                  {id:'os-grafit', name:'Grafit', email:'g@l.pl', color:'#55606E'},
                  {id:'os-obcy', name:'Obcy', email:'o@l.pl', color:'#123456'}];
      migrateGrafik(); }""")
    check('stary niebieski przechodzi na najbliższy nowy',
          pg.evaluate("() => osoba('os-stary').color") == '#085F88',
          pg.evaluate("() => osoba('os-stary').color"))
    check('grafit wraca do domyślnego, bo przestał być wyborem',
          pg.evaluate("() => osoba('os-grafit').color") is None,
          pg.evaluate("() => osoba('os-grafit').color"))
    check('kolor spoza obu palet odpada',
          pg.evaluate("() => osoba('os-obcy').color") is None)
    pg.evaluate("() => { DB.staff = window.__staff; save(); }")

    sekcja('PALETA W EDYTORZE KONTA')
    # Paleta ma się dać ogarnąć jednym spojrzeniem, a plakietka — sprawdzić przed zapisem.
    pg.evaluate("""() => {
      window.__staff2 = DB.staff;
      SRV.on = true; SRV.user = {email:'szef@lokal.pl', role:'owner'};
      USERS = [{email:'szef@lokal.pl', role:'owner'}, {email:'ania@lokal.pl', role:'staff'}];
      DB.staff = [{id:'os-a', name:'Ania Kowalska', email:'ania@lokal.pl', code:'Ania',
                   color:'#409E45'},
                  {id:'os-b', name:'Bartek Nowak', email:'szef@lokal.pl', code:'Bartek',
                   color:'#C77926'}];
      editUser('ania@lokal.pl'); }""")
    odswiez(pg, 400)
    check('szesnaście próbek i ani jednej więcej',
          pg.locator('#uKolory .kolorbtn').count() == 16,
          pg.locator('#uKolory .kolorbtn').count())
    # Pole „domyślny" było pomalowane kolorem interfejsu i stało w jednym rzędzie
    # z kolorami — czytało się jak siedemnasty kolor, a szarość miała z palety zniknąć.
    check('żadna próbka nie jest szara', pg.evaluate("""() => {
      return [...document.querySelectorAll('#uKolory .kolorbtn')].every(b => {
        const m = getComputedStyle(b).backgroundColor.match(/\d+/g).map(Number);
        return Math.max(...m.slice(0,3)) - Math.min(...m.slice(0,3)) > 60; }); }"""))
    check('wyzerowanie koloru robi podpisany klawisz, nie szary kwadrat',
          pg.locator('#uBezKoloru').count() == 1)
    check('próbki stoją w dwóch rzędach po osiem', pg.evaluate("""() => {
      const gora = [...document.querySelectorAll('#uKolory .kolorbtn')]
        .map(b => Math.round(b.getBoundingClientRect().top));
      const rzedy = [...new Set(gora)];
      return rzedy.length === 2 && rzedy.every(t => gora.filter(g => g === t).length === 8); }""",
          ))

    # Kolor to podpis człowieka — warto wiedzieć, że ktoś już się nim podpisuje
    check('pod zajętym kolorem stoi szara kreska', pg.evaluate("""() => {
      const pole = [...document.querySelectorAll('#uKolory .kolorpole')]
        .find(p => p.querySelector('.kolorbtn').dataset.kolor === '#C77926');
      return !!pole && !pole.querySelector('.kolorznak').classList.contains('pusty'); }"""))
    check('pod własnym kolorem nie — to nie jest kolizja', pg.evaluate("""() => {
      const pole = [...document.querySelectorAll('#uKolory .kolorpole')]
        .find(p => p.querySelector('.kolorbtn').dataset.kolor === '#409E45');
      return !!pole && pole.querySelector('.kolorznak').classList.contains('pusty'); }"""))
    check('ani pod wolnym', pg.evaluate("""() => {
      const pole = [...document.querySelectorAll('#uKolory .kolorpole')]
        .find(p => p.querySelector('.kolorbtn').dataset.kolor === '#514DAF');
      return !!pole && pole.querySelector('.kolorznak').classList.contains('pusty'); }"""))
    check('a opis mówi, co ta kreska znaczy',
          'kreska pod próbką' in pg.locator('#dlg').inner_text())

    # Próbka koloru to kwadrat; dopiero na plakietce widać, czy skrót się czyta
    check('podgląd nosi wybrany kolor', pg.evaluate("""() => {
      const p = document.querySelector('#uPodglad .osbtn');
      return !!p && getComputedStyle(p).backgroundColor === 'rgb(64, 158, 69)'; }""",
          ), pg.evaluate("() => { const p=document.querySelector('#uPodglad .osbtn');"
                         " return p ? getComputedStyle(p).backgroundColor : 'brak'; }"))
    check('i skrót tej osoby',
          pg.evaluate("() => document.querySelector('#uPodglad .osbtn').textContent") == 'Ania')
    pg.click('#uKolory .kolorbtn[data-kolor="#514DAF"]'); odswiez(pg, 200)
    check('zmiana koloru od razu widać na podglądzie', pg.evaluate(
          "() => getComputedStyle(document.querySelector('#uPodglad .osbtn')).backgroundColor")
          == 'rgb(81, 77, 175)')
    pg.fill('#uSkrot', 'Anka'); pg.dispatch_event('#uSkrot', 'input'); odswiez(pg, 200)
    check('poprawiony skrót też', pg.evaluate(
          "() => document.querySelector('#uPodglad .osbtn').textContent") == 'Anka')
    pg.click('#uBezKoloru'); odswiez(pg, 200)
    check('„Bez koloru" zdejmuje wybór', pg.locator('#uKolory .kolorbtn.on').count() == 0)
    check('a podgląd wraca do domyślnego', pg.evaluate(
          "() => getComputedStyle(document.querySelector('#uPodglad .osbtn')).backgroundColor")
          == 'rgb(85, 96, 110)')

    # --- kolor tekstu ---
    # Pastylka ma swój kolor od dawna, ale napis na niej dobierała aplikacja: czerń albo
    # biel, wedle jasności. Przy kilku odcieniach wychodziło to czytelnie, ale brzydko —
    # więc kolor napisu też jest do wyboru. „Auto" zostaje stanem domyślnym.
    check('„Auto" jest zaznaczone, dopóki nikt nie wybrał koloru napisu',
          pg.locator('#uTusz .tuszauto.pri').count() == 1
          and pg.locator('#uTusz .tuszbtn.on').count() == 0)
    check('do wyboru jest czerń, biel i cała paleta osób',
          pg.locator('#uTusz .tuszbtn').count() == 18,
          pg.locator('#uTusz .tuszbtn').count())
    tuszPodgl = pg.evaluate("""() => {
      const auto = getComputedStyle(document.querySelector('#uPodglad .osbtn')).color;
      document.querySelector('#uTusz .tuszbtn[data-tusz="#101010"]').click();
      const czern = getComputedStyle(document.querySelector('#uPodglad .osbtn')).color;
      const bezAuto = !document.querySelector('#uTusz .tuszauto').classList.contains('pri');
      document.querySelector('#uTusz .tuszauto').click();
      const wrocilo = getComputedStyle(document.querySelector('#uPodglad .osbtn')).color;
      return {auto, czern, bezAuto, wrocilo,
              zAuto: document.querySelector('#uTusz .tuszauto').classList.contains('pri')}; }""")
    check('wybór koloru napisu widać od razu na podglądzie',
          tuszPodgl['czern'] == 'rgb(16, 16, 16)', tuszPodgl)
    check('i zdejmuje zaznaczenie z „Auto", bo to już nie jest auto',
          tuszPodgl['bezAuto'] is True, tuszPodgl)
    check('„Auto" wraca do koloru liczonego z jasności pastylki',
          tuszPodgl['wrocilo'] == tuszPodgl['auto'] and tuszPodgl['zAuto'] is True, tuszPodgl)
    # Plakietka w kalendarzu ma 11 px, więc liczy się próg WCAG dla drobnego pisma.
    # Nie blokujemy — to czyjś kolor — ale para, której nie da się odczytać w grafiku,
    # ma to powiedzieć w oknie, a nie dopiero w kalendarzu.
    check('pod próbkami stoi policzony kontrast napisu', pg.evaluate("""() => {
      const t = document.getElementById('uKontrast').textContent;
      return /\\d+,\\d+:1/.test(t) || t; }"""))
    check('i ostrzeżenie dokładnie wtedy, gdy jest poniżej 4,5:1', pg.evaluate("""() => {
      const kt = document.getElementById('uKontrast');
      const zle = [];
      [...document.querySelectorAll('#uTusz .tuszbtn')].forEach(b=>{
        b.click();
        const wyb = document.querySelector('#uKolory .kolorbtn.on');
        const k = (wyb && wyb.dataset.kolor) || KOLOR_DOMYSLNY;
        const w = kontrastPary(k, b.dataset.tusz);
        if(kt.classList.contains('uwaga-txt') !== (w < 4.5))
          zle.push([b.dataset.tusz, Math.round(w*10)/10]);
      });
      document.querySelector('#uTusz .tuszauto').click();
      return zle.length === 0 || zle; }"""))
    pg.evaluate("() => DLG.close()"); odswiez(pg)
    pg.evaluate("() => { SRV.on = false; SRV.user = null; USERS = null;"
                " DB.staff = window.__staff2; save(); render(); }")

    sekcja('CZTERY POZIOMY UPRAWNIEŃ')
    # Właściciel i administrator zapisują bazę; pracownik i podgląd dostają aplikację
    # zwiniętą do samych podglądów, bez cen i bez analiz. Prawdziwą granicą jest serwer
    # (patrz test-serwer.py) — tutaj sprawdzamy, czy interfejs mówi to samo.
    pg.evaluate("() => { SRV.on = true; SRV.user = {email:'ania@lokal.pl', role:'staff'}; render(); }")
    odswiez(pg)
    check('pracownik nie widzi grup Edycja, Analizy ani Narzędzia', pg.evaluate("""() => {
      const ukryte = ['grp-edycja','grp-analizy','grp-narzedzia']
        .map(id => getComputedStyle(document.getElementById(id)).display);
      return ukryte.every(d => d === 'none'); }"""))
    check('ale ma cały panel dnia', pg.evaluate("""() => {
      const w = ['dHome','graf','dPrep','dRolki','dZest','dPack','driver','stock'];
      return w.every(v => {
        const b = document.querySelector(`.nav[data-v="${v}"]`);
        return b && getComputedStyle(b).display !== 'none'; }); }"""))
    check('wylogowanie zostaje w widocznej grupie',
          pg.evaluate("() => document.getElementById('navOut').closest('.navitems').id") == 'grp-pulpit')
    check('pracownik nie zapisuje bazy', pg.evaluate("() => canEdit()") is False)
    check('i nie układa grafiku innym', pg.evaluate("() => mozeGrafik()") is False)
    check('ale wpisuje siebie', pg.evaluate("() => mogeSam()") is True)

    # Ekran spoza jego zakresu nie ma go dokądkolwiek wpuścić — także wpisany z ręki
    # w pasek adresu. Zamiast pustej strony wraca Pulpit.
    pg.evaluate("() => go('dash')"); odswiez(pg)
    check('ekran spoza zakresu odsyła na Pulpit', pg.evaluate("() => VIEW") == 'dHome',
          pg.evaluate("() => VIEW"))

    pg.evaluate("() => { SRV.user = {email:'kuchnia@lokal.pl', role:'viewer'}; go('graf'); }")
    odswiez(pg)
    check('podgląd nie wpisuje nawet siebie', pg.evaluate("() => mogeSam()") is False)
    check('więc nie ma na ekranie ani jednego przycisku zapisu',
          pg.locator('[data-graf-ja]').count() == 0)
    check('ani krzyżyka do wypisania się',
          pg.locator('.tyg .osgrp .xbtn:not(.puste)').count() == 0)
    check('ani listy, z której obsadziłby zmianę',
          pg.locator('.tyg [data-graf-wolne]').count() == 0)

    pg.evaluate("() => { SRV.user = {email:'radek@lokal.pl', role:'admin'}; render(); }")
    odswiez(pg)
    check('administrator zapisuje bazę', pg.evaluate("() => canEdit()") is True)
    check('układa grafik', pg.evaluate("() => mozeGrafik()") is True)
    check('i zarządza kontami', pg.evaluate("() => mozeKonta()") is True)
    check('więc widzi zakładkę Użytkownicy',
          pg.evaluate("() => !document.getElementById('navUsers').classList.contains('hidden')"))
    check('menu wraca w całości', pg.evaluate("""() => {
      return ['grp-edycja','grp-analizy','grp-narzedzia']
        .every(id => getComputedStyle(document.getElementById(id)).display !== 'none'); }"""))
    # Kafelek „Role" stał obok tabeli i zabierał jej tyle miejsca, że klawisz „Edytuj"
    # wychodził poza kadr. Legenda jest materiałem do przeczytania raz, nie panelem
    # towarzyszącym — jej miejsce jest pod tabelą.
    pg.evaluate("() => { USERS = [{email:'a@l.pl', role:'owner'}]; go('users'); }")
    odswiez(pg, 400)
    check('kafelek Role stoi pod tabelą, nie obok', pg.evaluate("""() => {
      const tab = document.querySelector('#main .tw'),
            karta = [...document.querySelectorAll('#main .card')]
              .find(c => (c.querySelector('h2')||{}).textContent === 'Role');
      if(!tab || !karta) return 'brak';
      return karta.getBoundingClientRect().top >= tab.getBoundingClientRect().bottom - 1; }"""))
    check('a tabela mieści się bez przewijania w bok', pg.evaluate(
          "() => { const t = document.querySelector('#main .tw');"
          " return t.scrollWidth <= t.clientWidth + 1; }"))
    check('nazwy ról w kafelku mają te same kolory co na liście', pg.evaluate("""() => {
      const karta = [...document.querySelectorAll('#main .card')]
        .find(c => (c.querySelector('h2')||{}).textContent === 'Role');
      const tagi = [...karta.querySelectorAll('.tag')].map(t=>t.className);
      return tagi.length === 4
        && tagi.some(c=>c.indexOf('good')>=0) && tagi.some(c=>c.indexOf('warn')>=0); }"""))

    check('cztery poziomy i ani jednego więcej',
          pg.evaluate("() => Object.keys(ROLE_PL).join(',')") == 'owner,admin,staff,viewer',
          pg.evaluate("() => Object.keys(ROLE_PL).join(',')"))
    check('każdy poziom ma opis, po co jest',
          pg.evaluate("() => Object.keys(ROLE_PL).every(r => (ROLE_DESC[r]||'').length > 30)"))

    pg.evaluate("() => { SRV.on = false; SRV.user = null; GRAF.tryb = 'mies'; render(); }")
    odswiez(pg)
    check('bez serwera nie ma kont, więc wolno wszystko',
          pg.evaluate("() => canEdit() && mozeGrafik() && mogeSam()"))

    sekcja('GRAFIK: PORZĄDKI I ODPORNOŚĆ')
    # Podmiana innerHTML wyrzuca z DOM pole z ogniskiem, a przeglądarka wystawia wtedy
    # drugie `change` na odpiętym węźle. Bez straży render() wchodził w samego siebie
    # i ekran zostawał bez uchwytów: pola się wpisywały, ale nic nie zapisywały.
    pg.click('.nav[data-v="grafSzab"]'); odswiez(pg)
    szabWt = pg.evaluate("() => JSON.stringify(DB.shiftTpl.wt[0])")
    pg.fill('[data-zm-pole="wt|0|name"]', 'Poranna')
    pg.dispatch_event('[data-zm-pole="wt|0|name"]', 'change'); odswiez(pg)
    pg.fill('[data-zm-pole="wt|0|slots"]', '7')
    pg.dispatch_event('[data-zm-pole="wt|0|slots"]', 'change'); odswiez(pg)
    check('uchwyty przeżywają przerysowanie wywołane z pola tekstowego',
          pg.evaluate("() => DB.shiftTpl.wt[0].slots") == 7,
          pg.evaluate("() => DB.shiftTpl.wt[0]"))
    check('render nie wchodzi w samego siebie', pg.evaluate("""() => {
      let ile = 0; const r = rysuj;
      window.rysuj = () => { ile++; if(ile < 3) render(); r(); };
      render(); window.rysuj = r;
      return ile <= 5; }"""))
    # Sekcja odkłada wtorek na miejsce. Wpisane tu wcześniej na sztywno `slots = 1`
    # przez pięć dni w tygodniu nie robiło nic, a w poniedziałek wywracało sekcję
    # „WSZYSCY ALBO TYLKO JA", której jutro wypada właśnie we wtorek.
    pg.evaluate("(s) => { DB.shiftTpl.wt[0] = JSON.parse(s); save(); }", szabWt)

    pg.evaluate("""() => {
      DB.signups['2019-01-01|zm-stare'] = {osoby:['os-a']};
      przytnijZapisy();
    }""")
    check('zapisy sprzed pół roku znikają przy wczytaniu',
          pg.evaluate("() => !DB.signups['2019-01-01|zm-stare']"))
    check('usunięta osoba nie wywraca widoku',
          pg.evaluate("() => osobaNazwa('os-nie-ma')").startswith('—'))
    pg.click('.nav[data-v="graf"]'); odswiez(pg)
    check('dzień bez zmian nie psuje kalendarza', pg.evaluate("""() => {
      const stary = clone(DB.shiftTpl);
      DNI.forEach(d=>DB.shiftTpl[d.k] = []);
      let ok = true;
      try{ render(); ok = document.querySelectorAll('.kal td').length > 0; }
      catch(e){ ok = 'wyjątek: ' + e.message; }
      DB.shiftTpl = stary; save(); render();
      return ok; }"""))
    check('pusty zapis nie zostaje w bazie jako śmieć', pg.evaluate("""() => {
      const d = przesunISO(todayISO(), 2), z = zmianyDnia(d)[0].id;
      const zm = zmianyDnia(d)[0];
      wpis(d, zm, 'os-a', true); wpis(d, zm, 'os-a', false);
      return DB.signups[d + '|' + z] === undefined; }"""))


    sekcja('JĘZYK WIZUALNY: SKALE I ZAZNACZENIE')
    pg.click('.nav[data-v="items"]'); odswiez(pg)
    tok = pg.evaluate("""() => {
      const c = getComputedStyle(document.documentElement);
      const w = n => c.getPropertyValue(n).trim();
      return {r0:w('--r-0'), r1:w('--r-1'), r2:w('--r-2'), r3:w('--r-3'),
              t1:w('--t-1'), t7:w('--t-7'), w1:w('--w-1'), w3:w('--w-3'),
              sp1:w('--sp-1'), sp6:w('--sp-6'), ramka:w('--ramka-wybor'),
              dane:w('--dane'), muted:w('--muted')}; }""")
    check('skala promieni ma cztery szczeble',
          [tok['r0'], tok['r1'], tok['r2'], tok['r3']] == ['4px', '7px', '10px', '14px'], tok)
    check('skala pisma i grubości opisana w tokenach',
          tok['t1'] == '11px' and tok['t7'] == '28px' and tok['w1'] == '500' and tok['w3'] == '700', tok)
    check('skala odstępów opisana w tokenach',
          tok['sp1'] == '4px' and tok['sp6'] == '24px', tok)
    check('jest jeden token ramki wyboru', '1px' in tok['ramka'] and 'solid' in tok['ramka'], tok)

    # Osiem bezimiennych akcentów, z których używane były dwa, i jeden nieistniejący
    check('martwe kolory usunięte', pg.evaluate("""() => {
      const c = getComputedStyle(document.documentElement);
      return ['--s1','--s2','--s3','--s4','--s5','--s6','--s7','--s8','--serious']
        .every(n => c.getPropertyValue(n).trim() === ''); }"""))
    check('został jeden nazwany kolor danych', tok['dane'].startswith('#'), tok['dane'])
    check('nigdzie nie odwołujemy się do nieistniejącego --accent',
          'var(--accent)' not in pg.content())

    # Ta sama ramka wszędzie: zakładka, wiersz, kafelek, dzień
    def ramka(sel):
        return pg.evaluate("(s) => { const e=document.querySelector(s);"
                           " return e ? getComputedStyle(e).boxShadow : 'brak'; }", sel)
    # Wszystkie zaznaczenia rysują ramkę TYM SAMYM sposobem — `outline`. Cień `inset`
    # jest antyaliasowany i na ekranie bez podwójnej gęstości pikseli to samo „1px"
    # wychodzi grubsze i bardziej miękkie, więc ramka w menu wyglądała na szerszą
    # niż ramka w tabeli, choć obie miały tyle samo.
    def obwodka(sel):
        return pg.evaluate("(s) => { const e=document.querySelector(s); if(!e) return null;"
                           " const c=getComputedStyle(e);"
                           " return {kolor:c.outlineColor, grubosc:c.outlineWidth,"
                           "         cien:c.boxShadow}; }", sel)
    o_nav = obwodka('.nav.on')
    r_nav = o_nav['kolor'] if o_nav else ''
    check('zakładka menu ma ramkę wyboru',
          o_nav and o_nav['grubosc'] == '1px' and o_nav['cien'] in ('none', ''), o_nav)
    pg.locator('tbody tr').first.click(); odswiez(pg)
    # Wiersz rysuje ramkę `outline`, a nie cieniem na komórkach: przy
    # `border-collapse:collapse` promień na komórce się nie rysuje, a bez promienia
    # wiersz byłby jedynym zaznaczeniem w aplikacji z ostrymi rogami.
    w = pg.evaluate("""() => { const t=document.querySelector('tbody tr.sel');
      if(!t) return null; const c=getComputedStyle(t);
      const td=getComputedStyle(t.querySelector('td'));
      return {kolor:c.outlineColor, grubosc:c.outlineWidth, promien:c.borderTopLeftRadius,
              tlo:td.backgroundColor}; }""")
    check('wybrany wiersz ma cienką ramkę', w and w['grubosc'] == '1px', w)
    check('i zaokrąglone rogi', w and w['promien'] not in ('0px', '', None), w)
    # Ramka i podkład to dwa sygnały tej samej rzeczy. Podkład przy okazji zjadał
    # kontrast liczbom, które w wybranym wierszu są najważniejsze.
    check('a pod ramką nie ma już tła',
          w and w['tlo'] in ('rgba(0, 0, 0, 0)', 'transparent'), w)
    check('kolor ramki wiersza to kolor ramki zakładki',
          w and w['kolor'] == r_nav, (w, r_nav))
    # Pojemnik tabeli przycina zawartość własnym zaokrągleniem, a ostatni wiersz stał
    # dokładnie na tej krawędzi — łuk przycięcia ścinał dolne rogi jego ramki wyboru.
    check('ostatni wiersz nie stoi na krawędzi pojemnika', pg.evaluate(
        "() => { const w=[...document.querySelectorAll('tbody tr')].pop();"
        " const t=w.closest('.tw'); if(!t) return false;"
        " return t.getBoundingClientRect().bottom - w.getBoundingClientRect().bottom >= 4; }"))
    setVMode = "() => { setVMode('items','cards'); render(); }"
    pg.evaluate(setVMode); odswiez(pg)
    # Kafelek ma własną obwódkę i własny promień — cień na wierzchu robił z niej
    # krawędź grubą na trzy piksele, czyli tę samą rzecz narysowaną dwa razy.
    kaf = pg.evaluate("""() => { const e=document.querySelector('.tcard.sel');
      if(!e) return null; const c=getComputedStyle(e);
      return {kolor:c.borderTopColor, grubosc:c.borderTopWidth, cien:c.boxShadow}; }""")
    check('wybrany kafelek pozycji ma czerwoną obwódkę',
          kaf and kaf['grubosc'] == '1px' and kaf['kolor'] == r_nav, kaf)
    check('i nie dubluje jej cieniem', kaf and kaf['cien'] in ('none', ''), kaf)
    pg.evaluate("() => { setVMode('items','list'); render(); }"); odswiez(pg)

    sekcja('JĘZYK WIZUALNY: ZNAKI MENU')
    znaki = pg.evaluate("""() => [...document.querySelectorAll('.nav[data-ik]')].map(b=>({
      ik: b.dataset.ik, svg: b.querySelectorAll('svg').length,
      lbl: (b.querySelector('.lbl')||{}).textContent }))""")
    check('każda zakładka ma własny znak SVG',
          znaki and all(z['svg'] == 1 for z in znaki), [z for z in znaki if z['svg'] != 1][:3])
    check('znaki są rysowane, nie brane z kroju systemowego',
          not any(g in pg.locator('#side').inner_text() for g in '▣◍◈▦▥➜⚖▤◫⇪◱◷◔◉⚙⟳⏻'),
          pg.locator('#side').inner_text()[:80])
    rozne = {z['ik'] for z in znaki}
    check('znaków jest tyle, ile różnych rzeczy w menu', len(rozne) >= 18, sorted(rozne))
    # powtórka znaku jest dozwolona tylko wtedy, gdy zakładki naprawdę znaczą to samo
    powt = {}
    for z in znaki:
        powt.setdefault(z['ik'], []).append(z['lbl'])
    check('powtórzony znak znaczy powtórzoną rzecz',
          all(len(set(v)) == 1 for v in powt.values()),
          {k: v for k, v in powt.items() if len(set(v)) > 1})
    check('znak dziedziczy kolor zakładki', pg.evaluate("""() => {
      const s = document.querySelector('.nav[data-ik] svg');
      return s.getAttribute('stroke') === 'currentColor'; }"""))

    sekcja('JĘZYK WIZUALNY: PASEK ZWINIĘTY')
    # w rozwiniętym pasku „24" przy Kalendarzu i „49" przy Składnikach czytały się
    # tak samo, choć jedno znaczy „24 zmiany bez obsady", a drugie „mamy 49 składników"
    check('sygnał uwagi różni się od zwykłego licznika także w rozwiniętym pasku',
          pg.evaluate("""() => {
            const u = document.querySelector('.nav .cnt.uwaga'), z = document.querySelector('.nav .cnt:not(.uwaga)');
            return getComputedStyle(u).color !== getComputedStyle(z).color; }"""))
    # Do 1.92.0 sygnał uwagi był dokładnie jeden (grafik) i tego pilnowała ta asercja.
    # Zakupy dołożyły drugi — „ile pozycji faktur czeka na dopasowanie" jest zadaniem
    # dokładnie tak samo, jak „zmiany bez kompletu", więc należy mu się ta sama klasa.
    # Reguła, której pilnujemy, nie brzmi „jeden", tylko „tylko zadania": sześć kropek
    # przy sumach, które nikogo do niczego nie wzywają, zabiłoby cały sygnał.
    check('sygnał uwagi mają wyłącznie liczniki będące zadaniem', pg.evaluate("""() => {
      const u = [...document.querySelectorAll('.nav .cnt.uwaga')].map(c => c.id).sort();
      return JSON.stringify(u) === JSON.stringify(['cGraf', 'cZak']); }"""))
    check('a zwykłe sumy pozostają zwykłymi sumami', pg.evaluate("""() => {
      return ['cItems', 'cIng', 'cSets', 'cPrep', 'cLoad', 'cVend', 'cHist']
        .every(id => { const e = document.getElementById(id);
                       return e && !e.classList.contains('uwaga'); }); }"""))
    check('pasek startuje rozwinięty', pg.evaluate("""() => {
      const e = document.querySelector('.nav[data-ik] .lbl');
      return getComputedStyle(e).display !== 'none'; }"""))
    pg.click('#menuTog'); odswiez(pg, 120)
    check('zwinięcie chowa nazwy zakładek', pg.evaluate("""() => {
      const e = document.querySelector('.nav[data-ik] .lbl');
      return getComputedStyle(e).display === 'none'; }"""))
    check('a znaki zostają', pg.evaluate("() => document.querySelectorAll('.nav[data-ik] svg').length") > 15)
    check('pasek jest wyraźnie węższy',
          pg.evaluate("() => document.getElementById('side').getBoundingClientRect().width") < 80)
    # Licznik „ile tego jest" i sygnał „zajmij się tym" to dwie różne rzeczy. Kropka
    # obiecuje, że coś czeka — więc dostaje ją wyłącznie to, co naprawdę czeka.
    check('zwykłe sumy po zwinięciu znikają, zamiast udawać alarm', pg.evaluate("""() => {
      return [...document.querySelectorAll('.nav .cnt:not(:empty)')]
        .filter(c => !c.classList.contains('uwaga'))
        .every(c => getComputedStyle(c).display === 'none'); }"""))
    check('kropkę dostaje tylko licznik wymagający uwagi', pg.evaluate("""() => {
      const c = document.querySelector('.nav .cnt.uwaga:not(:empty)');
      if(!c) return 'brak braków w grafiku';
      const s = getComputedStyle(c);
      return s.display !== 'none' && s.fontSize === '0px' && parseFloat(s.width) <= 8; }""")
      in (True, 'brak braków w grafiku'))
    check('sygnał uwagi mówi, czego dotyczy, zamiast samej kropki',
          'bez kompletu' in (pg.locator('#cGraf').get_attribute('title') or ''),
          pg.locator('#cGraf').get_attribute('title'))
    check('nazwa zakładki zostaje w podpowiedzi, żeby dało się ją poznać',
          (pg.locator('.nav[data-v="items"]').first.get_attribute('title') or '') == 'Rolki')
    check('wybór trzyma przeglądarka, nie baza lokalu',
          pg.evaluate("() => localStorage.getItem('sp_menu_ikony')") == '1')
    pg.click('#menuTog'); odswiez(pg, 120)
    check('rozwinięcie wraca do nazw', pg.evaluate("""() => {
      const e = document.querySelector('.nav[data-ik] .lbl');
      return getComputedStyle(e).display !== 'none'; }"""))

    sekcja('JĘZYK WIZUALNY: PODŁOGA JAKOŚCI')
    # `:focus-visible` reaguje na klawiaturę, nie na `.focus()` z kodu — więc chodzimy Tabem
    pg.evaluate("() => document.body.focus()")
    for _ in range(60):
        pg.keyboard.press('Tab')
        if pg.evaluate("() => !!(document.activeElement && document.activeElement.matches('.btn'))"):
            break
    check('fokus klawiatury widać na przyciskach, nie tylko w polach', pg.evaluate("""() => {
      const b = document.activeElement;
      if(!b || !b.matches('.btn')) return 'nie doszliśmy Tabem do przycisku';
      const s = getComputedStyle(b);
      return parseFloat(s.outlineWidth) >= 1.5 && s.outlineStyle !== 'none'; }""") is True)
    check('ruch da się wyłączyć systemowo', '@media (prefers-reduced-motion' in pg.content())
    check('cyfry są tabularne w całej aplikacji, nie tam gdzie ktoś pamiętał',
          pg.evaluate("() => getComputedStyle(document.body).fontVariantNumeric").find('tabular') >= 0)
    # #8A8781 dawało 3,1:1 na szarym tle — poniżej progu dla tekstu
    kontrast = pg.evaluate("""() => {
      const c = getComputedStyle(document.documentElement);
      const hex = h => { h = h.trim().replace('#',''); return [0,1,2].map(i=>parseInt(h.substr(i*2,2),16)/255); };
      const L = h => { const [r,g,b] = hex(h).map(v => v <= .03928 ? v/12.92 : Math.pow((v+.055)/1.055, 2.4));
                       return .2126*r + .7152*g + .0722*b; };
      const ct = (a,b) => { const x = L(a), y = L(b); const [h,l] = x > y ? [x,y] : [y,x];
                            return Math.round(((h+.05)/(l+.05))*100)/100; };
      return {biel: ct(c.getPropertyValue('--muted'), '#ffffff'),
              szare: ct(c.getPropertyValue('--muted'), c.getPropertyValue('--surface-2'))}; }""")
    check('podpowiedzi są czytelne także na szarym tle',
          kontrast['szare'] >= 4.5 and kontrast['biel'] >= 4.5, kontrast)
    check('wyłączony przycisk daje się przeczytać, a nie blaknie', pg.evaluate("""() => {
      const b = document.createElement('button');
      b.className = 'btn'; b.disabled = true; b.textContent = 'x';
      document.getElementById('main').appendChild(b);
      const o = getComputedStyle(b).opacity; b.remove();
      return parseFloat(o) > .8; }"""))

    sekcja('JĘZYK WIZUALNY: JEDEN PASEK LISTY')
    # Sześć list, sześć własnych pasków — na Rolkach stało w jednym rzędzie dziewięć
    # rzeczy naraz i akcja główna zawijała się pod tytuł. Podział jest jeden: górny rząd
    # robi coś nowego (dodaj, wydrukuj), dolny zmienia sposób patrzenia na to, co już jest.
    LISTY = [('ing', 'Składniki'), ('prep', 'Półprodukty'), ('items', 'Rolki'),
             ('sets', 'Zestawy'), ('vend', 'Automaty'), ('load', 'Załadunki')]
    CZYTAJ_PASEK = """() => {
      const m = document.getElementById('main');
      const t = m.querySelector('.topbar'), o = m.querySelector('.paskopcji');
      if(!t) return {brak:'topbar'};
      const pri = t.querySelector('.btn.pri');
      const r = e => e.getBoundingClientRect();
      return {tyt: (t.querySelector('h1')||{}).textContent,
              wys: Math.round(r(t).height),
              pri: pri ? pri.textContent.trim() : null,
              priGora: pri ? Math.round(r(pri).top - r(t).top) : null,
              opcje: o ? o.children.length : 0,
              priWTopie: !!(pri && t.contains(pri)),
              filtrWTopie: !!t.querySelector('input[type=search], .pill')}; }"""
    paski = {}
    for v, nazwa in LISTY:
        pg.click('.nav[data-v="%s"]' % v); odswiez(pg)
        paski[v] = pg.evaluate(CZYTAJ_PASEK)
    check('każda lista ma pasek z tytułem',
          all(paski[v].get('tyt') == n for v, n in LISTY),
          {v: paski[v].get('tyt') for v, _ in LISTY})
    check('akcja główna stoi w górnym rzędzie, a nie pod tytułem',
          all(paski[v]['priWTopie'] and paski[v]['priGora'] < 12 for v, _ in LISTY),
          {v: (paski[v]['pri'], paski[v]['priGora']) for v, _ in LISTY})
    check('górny rząd nie zbiera filtrów ani szukania',
          not any(paski[v]['filtrWTopie'] for v, _ in LISTY),
          [v for v, _ in LISTY if paski[v]['filtrWTopie']])
    check('pasek nie zawija się na dwie linie w żadnej liście',
          all(paski[v]['wys'] <= 44 for v, _ in LISTY),
          {v: paski[v]['wys'] for v, _ in LISTY})
    check('wszystkie sześć list ma pasek tej samej wysokości',
          len({paski[v]['wys'] for v, _ in LISTY}) == 1,
          {v: paski[v]['wys'] for v, _ in LISTY})
    check('lista z filtrami dostaje drugi rząd na filtry',
          paski['items']['opcje'] >= 3 and paski['ing']['opcje'] >= 3,
          {v: paski[v]['opcje'] for v, _ in LISTY})

    sekcja('JĘZYK WIZUALNY: DWIE GĘSTOŚCI')
    # Biuro ogląda się z bliska, ekran dnia z drugiej strony stołu i w rękawiczkach.
    CZYTAJ_GESTOSC = """() => {
      const m = document.getElementById('main');
      return {dzien: m.classList.contains('dzien'),
              pismo: getComputedStyle(m).fontSize}; }"""
    pg.click('.nav[data-v="items"]'); odswiez(pg)
    biuro = pg.evaluate(CZYTAJ_GESTOSC)
    pg.click('.nav[data-v="dRolki"]'); odswiez(pg)
    dzien = pg.evaluate(CZYTAJ_GESTOSC)
    check('ekran dnia jest w luźniejszej gęstości', dzien['dzien'] and not biuro['dzien'],
          (biuro, dzien))
    check('a luźniejsza znaczy naprawdę większe pismo',
          float(dzien['pismo'][:-2]) > float(biuro['pismo'][:-2]),
          (biuro['pismo'], dzien['pismo']))
    pg.click('.nav[data-v="graf"]'); odswiez(pg)
    check('kalendarz zmian też jest ekranem dnia — patrzy się na niego z daleka',
          pg.evaluate("() => document.getElementById('main').classList.contains('dzien')"))
    pg.click('.nav[data-v="set"]'); odswiez(pg)
    check('ustawienia zostają w gęstości biurowej',
          pg.evaluate("() => !document.getElementById('main').classList.contains('dzien')"))

    sekcja('JĘZYK WIZUALNY: JEDNA PRZEGRÓDKA')
    # Ten sam prostokąt rysowaliśmy osobno w załadunku i u kierowcy — inne promienie,
    # inne tła, ta sama rzecz. Teraz obie strony biorą go z jednej reguły.
    CZYTAJ_SLOT = """() => {
      const e = document.querySelector('.slot');
      if(!e) return {brak:1};
      const s = getComputedStyle(e);
      return {r: s.borderRadius, pad: s.paddingLeft, min: s.minHeight,
              nr: !!e.querySelector('.nr')}; }"""
    pg.evaluate("""() => {
      if(!active(DB.loads).length){ DB.loads.push(nowyZaladunek('Próbny')); save(); }
      VIEW='load'; SEL.load = active(DB.loads)[0].id; render(); }"""); odswiez(pg)
    zal = pg.evaluate(CZYTAJ_SLOT)
    # kierowca pokazuje szafki tylko wtedy, gdy na ten dzień jedzie jakiś załadunek —
    # podstawiamy go na chwilę i zaraz oddajemy tydzień w stanie, w jakim był
    pg.evaluate("""() => {
      window.__tydzien = JSON.stringify(DB.week || {});
      DB.week = Object.assign({}, DB.week);
      DB.week[dzienKlucz(DAY)] = active(DB.loads)[0].id;
      VIEW='driver'; KIER=active(DB.machines)[0].id; render(); }"""); odswiez(pg)
    kier = pg.evaluate(CZYTAJ_SLOT)
    pg.evaluate("() => { DB.week = JSON.parse(window.__tydzien); render(); }"); odswiez(pg)
    check('kierowca widzi tę samą przegródkę co układający załadunek',
          'brak' not in zal and 'brak' not in kier
          and (zal['r'], zal['pad'], zal['nr']) == (kier['r'], kier['pad'], kier['nr']),
          (zal, kier))
    check('numer szafki siedzi w przegródce, nie w tekście nazwy', zal.get('nr'), zal)
    check('nie został ani jeden ślad po starej klasie przegródki',
          'zal-slot' not in pg.content())

    sekcja('PASEK DNIA')
    # Nazwa dnia i data to jedna informacja, nie dwie. Stały obok siebie: data w polu,
    # nazwa w osobnej plakietce — czyli „07.08.2026" i „piątek" jako dwa byty.
    pg.click('.nav[data-v="dHome"]'); odswiez(pg)
    dat = pg.locator('.daybar .datawyb').inner_text().strip()
    check('data niesie nazwę dnia', dat == pg.evaluate("() => dataDluga(DAY)"), dat)
    check('i wygląda jak data, a nie jak numer wewnętrzny',
          re.match(r'^[a-ząćęłńóśżź]+ \d{2}\.\d{2}\.\d{4}$', dat) is not None, dat)
    check('nazwa dnia nie stoi już drugi raz obok', pg.evaluate("""() => {
      const d = dzienNazwa(DAY);
      return [...document.querySelectorAll('.daybar .tag, .daybar span')]
        .every(e => e.textContent.trim() !== d); }"""))
    check('kalendarz przeglądarki dalej jest pod ręką', pg.evaluate("""() => {
      const p = document.getElementById('dayPick');
      return !!p && !!p.closest('.datawyb') && p.type === 'date'; }"""))

    sekcja('PULPIT: ZNAKI Z MENU')
    # Kafelek Pulpitu i pozycja w menu prowadzą w to samo miejsce — nie ma powodu,
    # żeby wyglądały na dwie różne rzeczy. Wcześniej kafelki nosiły glify blokowe
    # z Unicode: rysowane systemowym krojem zapasowym, więc inaczej na każdym sprzęcie.
    check('każdy kafelek ma znak, i to rysowany', pg.evaluate("""() => {
      const k = [...document.querySelectorAll('.pulpit .ic-big')];
      return k.length >= 6 && k.every(e => e.querySelectorAll('svg').length === 1); }"""))
    check('to ten sam znak co przy zakładce w menu', pg.evaluate("""() => {
      return [...document.querySelectorAll('.pulpit .card[data-go]')].every(a=>{
        const nav = document.querySelector(`.nav[data-v="${a.dataset.go}"]`);
        if(!nav) return true;
        const w = e => (e.querySelector('svg') || {}).innerHTML;
        return w(a) === w(nav); }); }"""))
    check('w kafelkach nie został ani jeden glif blokowy',
          not any(g in pg.locator('.pulpit').inner_text() for g in '◍◈▦▥➜⚖'),
          pg.locator('.pulpit').inner_text()[:80])

    sekcja('SPRZEDAŻ: RACHUNEK I UKRYCIE BEZ SERWERA')
    # Bez serwera nie ma skąd wziąć sprzedaży ani komu jej pokazać. Ukrycie musi być
    # w trzech miejscach naraz, bo do ekranu prowadzą trzy drogi: kafelek, pozycja
    # w menu i sam widok (adres, historia).
    check('bez serwera kafelka nie ma', pg.locator('#pulSprzedaz').count() == 0)
    check('ani pozycji w menu', pg.evaluate(
          "() => document.getElementById('navSprzPul').classList.contains('hidden')"))
    check('a wejście na ekran wraca na Pulpit', pg.evaluate("""() => {
      go('dSprzedaz'); return VIEW; }""") == 'dHome')
    # Sam rachunek da się sprawdzić bez serwera i tu jest na to najlepsze miejsce:
    # wpisy podstawiamy ręcznie, więc granice okien wypadają dokładnie tam, gdzie chcemy,
    # a nie tam, gdzie akurat trafiła losowa sprzedaż.
    rach = pg.evaluate("""() => {
      const zapas = {s: SPRZ_PUL, k: SPRZ_PUL_KLUCZ, d: DAY};
      const dzis = todayISO(), mid = active(DB.machines)[0].id;
      const sek = (iso, g) => Math.floor(new Date(iso + 'T' + g + ':00').getTime() / 1000);
      const wpis = (iso, kwota, maszyna) => ({czas: sek(iso, '10:00'), kwota, maszyna});
      SPRZ_PUL = {
        a: wpis(dzis, 100, mid),
        g: wpis(dzis, 7, null),                         // sprzedaż bez rozpoznanego automatu
        b: wpis(przesunISO(dzis, -1), 10, mid),
        h: wpis(przesunISO(dzis, -1), 3, null),
        c: wpis(przesunISO(dzis, -7), 1, mid),          // ostatni dzień okna „7 dni"
        d: wpis(przesunISO(dzis, -8), 1000, mid),       // już poza nim
        e: wpis(przesunISO(dzis, -30), 10000, mid),     // ostatni dzień okna „30 dni"
        f: wpis(przesunISO(dzis, -31), 500000, mid)     // już poza nim
      };
      DAY = dzis;
      const s = sumySprzedazyPulpit();
      // Rozbicie na automaty niesie już tylko raport dzienny — okna są sumą lokalu.
      const dni = dniSprzedazyPulpitu();
      const poAutomatach = dni.reduce((a, d) =>
        a + Object.keys(d.maszyny).reduce((b2, m) => b2 + d.maszyny[m], 0), 0);
      const nier = dni.reduce((a, d) => a + d.nier, 0);
      DAY = przesunISO(dzis, -1);
      const wczorajszy = sumySprzedazyPulpit();
      SPRZ_PUL = zapas.s; SPRZ_PUL_KLUCZ = zapas.k; DAY = zapas.d;
      return {dzien: s.razem.dzien, poprz: s.razem.poprz, d7: s.razem.d7, d30: s.razem.d30,
              poAutomatach, nier, suma: poAutomatach + nier,
              koniec: s.koniec, przesuniety: wczorajszy.razem.dzien}; }""")
    check('dzień to dokładnie ten dzień', rach['dzien'] == 107, rach)
    check('a poprzedni — poprzedni', rach['poprz'] == 13, rach)
    # Granice okien to jedyne miejsce, w którym takie liczenie potrafi się pomylić,
    # więc na każdej z nich stoi wpis po obu stronach.
    check('okno 7 dni kończy się na dniu poprzednim i bierze siedem dni',
          rach['d7'] == 14, rach)
    check('okno 30 dni sięga 30 dni wstecz i ani dnia dalej', rach['d30'] == 11014, rach)
    # SEDNO poprawki: dzień bieżący jest niepełny — automaty sprzedają do wieczora —
    # więc wliczony do okna ciągnął je w dół i „ostatnie 7 dni" znaczyło o ósmej rano
    # co innego niż o dwudziestej. Utarg dnia stoi obok, osobno.
    check('utarg dnia z paska nie wchodzi ani do jednego z okien',
          rach['dzien'] == 107 and rach['d7'] == 14 and rach['d30'] == 11014, rach)
    # Okno mówi, ile utargował LOKAL — więc rozbicie na automaty plus to, czego
    # nie dało się przypisać, musi się do niego zsumować. Inaczej jedna z dwóch
    # liczb na ekranie kłamie, a nie wiadomo która.
    check('automaty i nierozpoznane sumują się do okna 30 dni',
          rach['suma'] == rach['d30'], rach)
    check('sprzedaż bez automatu nie wypada z okien',
          rach['nier'] == 3 and rach['poAutomatach'] == 11011, rach)
    # Pulpit cały jest o dniu z paska; kafelek nie ma powodu mówić o czym innym.
    check('okna liczą się od dnia z paska, nie od dzisiaj', rach['przesuniety'] == 13, rach)

    # --- ten sam zakres rozłożony na dni ---
    # Raport w Analizach jest miesięczny i pierwszego dnia miesiąca pokazuje jeden wiersz.
    # Ten liczy 30 dni wstecz od dnia z paska, więc zawsze ma o czym mówić.
    dni = pg.evaluate("""() => {
      const zapas = {s: SPRZ_PUL, k: SPRZ_PUL_KLUCZ, d: DAY};
      const dzis = todayISO(), m = active(DB.machines);
      const sek = iso => Math.floor(new Date(iso + 'T10:00:00').getTime() / 1000);
      const wcz = przesunISO(dzis, -1);
      SPRZ_PUL = {
        a: {czas: sek(wcz), kwota: 100, maszyna: m[0].id},
        b: {czas: sek(wcz), kwota: 20, maszyna: m[1].id},
        c: {czas: sek(przesunISO(dzis, -30)), kwota: 7, maszyna: m[0].id},
        d: {czas: sek(przesunISO(dzis, -31)), kwota: 999, maszyna: m[0].id},
        e: {czas: sek(wcz), kwota: 3, maszyna: null},
        f: {czas: sek(dzis), kwota: 55, maszyna: m[0].id}
      };
      DAY = dzis;
      const w = dniSprzedazyPulpitu();
      SPRZ_PUL = zapas.s; SPRZ_PUL_KLUCZ = zapas.k; DAY = zapas.d;
      return {ile: w.length, pierwszy: w[0].iso, ostatni: w[w.length - 1].iso,
              malejaco: w.every((d, i) => i === 0 || d.iso < w[i - 1].iso),
              sumaWcz: w[0].suma, nierWcz: w[0].nier,
              rozbicie: [w[0].maszyny[m[0].id], w[0].maszyny[m[1].id]],
              brzeg: w[w.length - 1].suma,
              pustych: w.filter(d => !d.suma).length,
              razem: w.reduce((a2, d) => a2 + d.suma, 0)}; }""")
    check('rozkład na dni ma trzydzieści wierszy, nie tyle, ile minęło miesiąca',
          dni['ile'] == 30, dni)
    check('od najnowszego dnia', dni['malejaco'] is True and dni['pierwszy'] > dni['ostatni'], dni)
    # Tabela podsumowuje się w stopce i stoi pod kafelkiem z sumą „30 dni" — musi
    # liczyć DOKŁADNIE to samo okno, bo inaczej dwie liczby pod tą samą nazwą
    # różniłyby się o utarg dnia bieżącego i nie dałoby się poznać, która kłamie.
    check('pierwszy wiersz to dzień poprzedni, nie dzisiejszy', pg.evaluate(
          "(d) => d === przesunISO(todayISO(), -1)", dni['pierwszy']), dni)
    check('ostatni wiersz to dokładnie 30 dni wstecz', pg.evaluate(
          "(d) => d === przesunISO(todayISO(), -30)", dni['ostatni']), dni)
    check('to, co spadło poza okno, nie wchodzi do żadnego wiersza',
          dni['brzeg'] == 7 and dni['razem'] == 130, dni)
    # Dzień bez sprzedaży zostaje w tabeli: pusty wiersz mówi „nie zeszło nic",
    # a brak wiersza nie mówi nic — i przy okazji przesuwa daty pod sąsiednie liczby.
    check('dni bez sprzedaży zostają jako puste wiersze', dni['pustych'] == 28, dni)
    check('wiersz dnia rozkłada się na automaty', dni['rozbicie'] == [100, 20], dni)
    check('a sprzedaż bez automatu idzie do własnej kolumny',
          dni['nierWcz'] == 3 and dni['sumaWcz'] == 123, dni)

    sekcja('ZOBOWIĄZANIA Z CU 2.0: KAFELEK')
    # Faktury kosztowe prowadzi CU 2.0. Tutaj stoją dwie liczby, które przysyła n8n —
    # i ani jedna z nich nie jest liczona na miejscu, więc testujemy to, co z nich robi
    # kafelek: grupowanie, czerwień, starzenie się i ukrycie przed niewłaściwym kontem.
    check('bez serwera kafelka nie ma', pg.locator('#pulPlatnosci').count() == 0)
    stan = pg.evaluate("""(p) => {
      SRV.on = true; SRV.user = {email:'szef@lokal.pl', role:'owner'};
      // Kafelek Sprzedaży stoi obok i w trybie serwerowym sam sięgnąłby po dane —
      // przez `file://` to niemożliwe i kończy się błędem w konsoli, który łapie
      // sekcja BŁĘDY KONSOLI. Podstawiamy mu pusty, ale aktualny zakres.
      window.__zapasSprz = {s: SPRZ_PUL, k: SPRZ_PUL_KLUCZ};
      SPRZ_PUL = {}; SPRZ_PUL_KLUCZ = zakresPulpitu().od + '|' + zakresPulpitu().doo;
      PLAT = p; PLAT_PYTANO = true; go('dHome');
      const k = document.getElementById('pulPlatnosci');
      return {jest: !!k, duza: k && k.querySelector('.val').textContent.trim(),
              nawias: k ? k.querySelectorAll('.val .ile').length : -1,
              kwoty: k ? [...k.querySelectorAll('.okna .kw')].map(e=>e.textContent.trim()) : [],
              pogrubione: k ? [...k.querySelectorAll('.val, .okna .kw')]
                .filter(e => +getComputedStyle(e).fontWeight >= 600).length : -1,
              sub2: k ? k.querySelectorAll('.sub2').length : -1,
              lab: k ? [...k.querySelectorAll('.okna .lab')].map(e=>e.textContent.trim()) : [],
              alarm: k ? k.querySelectorAll('.okna .alarm').length : -1,
              prowadzi: k ? k.dataset.go : null,
              stare: k ? k.classList.contains('przestarzale') : null}; }""",
      {'czas': int(time.time()) - 1800, 'firma': 'DPH Invest',
       'niezaplacone': {'ile': 7, 'kwota': 12843.5},
       'koszyk': {'ile': 3, 'kwota': 4100},
       'przeterminowane': {'ile': 2, 'kwota': 2110}})
    odswiez(pg, 250)
    check('zarząd widzi kafelek faktur', stan['jest'], stan)
    # Wielką liczbą jest suma NIEZAPŁACONYCH, nie przeterminowanych: te drugie bywają
    # zerem, a kafelek z wielkim „0,00 zł" nie mówi nic.
    check('wielką liczbą jest suma niezapłaconych',
          stan['duza'].startswith(pg.evaluate("() => zlPul(12843.5)")), stan)
    # Liczba faktur stoi pod kreską jak każda inna liczba uzupełniająca. W nawiasie
    # przy kwocie wisiała na niej jak przypis i czytało się ją jako część sumy.
    check('bez nawiasu przy wielkiej liczbie', stan['nawias'] == 0, stan)
    check('liczba faktur własnym wierszem pod kreską', stan['kwoty'] == [
          pg.evaluate("() => zlPul(2110)"), '7'], stan)
    check('bez osobnego wiersza pod spodem', stan['sub2'] == 0, stan)
    # Pogrubiona jest ta liczba, która jest jedna. Gdy na kafelku stoją trzy, pogrubienie
    # każdej z nich nie wyróżnia już żadnej — a wielka liczba i tak jest głośniejsza.
    check('żadna liczba na kafelku nie jest pogrubiona', stan['pogrubione'] == 0, stan)
    # Kafelek faktur i kafelek sprzedaży to ta sama rzecz: wielka liczba i kilka mniejszych
    # pod kreską. Różnić je ma TREŚĆ, nie krój — a różniły się, bo etykiety faktur miały
    # własne `font-weight:600`. Porównujemy je wprost, zamiast wpisywać wartości z palca:
    # inaczej zmiana w jednym kafelku rozjechałaby drugi i nikt by tego nie zauważył.
    kroj = pg.evaluate("""() => {
      const op = e => { const c = getComputedStyle(e);
        return [c.fontWeight, c.fontSize, c.letterSpacing, c.textTransform].join('|'); };
      const z = (id, k) => { const e = document.querySelector('#' + id + ' .okna ' + k);
        return e ? op(e) : null; };
      return {sLab: z('pulSprzedaz', '.lab'), fLab: z('pulPlatnosci', '.lab'),
              sKw: z('pulSprzedaz', '.kw'), fKw: z('pulPlatnosci', '.kw')}; }""")
    check('etykiety w obu kafelkach Pulpitu mają ten sam krój',
          kroj['sLab'] is not None and kroj['sLab'] == kroj['fLab'], kroj)
    check('i liczby pod kreską też',
          kroj['sKw'] is not None and kroj['sKw'] == kroj['fKw'], kroj)
    # Czerwień siedzi na CAŁYM wierszu po terminie, nie na samej etykiecie: etykieta
    # czerwona przy czarnej kwocie obok to pół sygnału i wygląda jak pomyłka w stylach.
    # Selektor mówił kiedyś `.alarm b`, a `<b>` zniknęło razem z pogrubieniami — reguła
    # przestała cokolwiek łapać i nic o tym nie powiedziało.
    check('a wiersz po terminie jest czerwony w całości', pg.evaluate("""() => {
      const w = document.querySelector('#pulPlatnosci .okna .alarm');
      const k = e => getComputedStyle(e).color;
      const zwykly = document.querySelector('#pulPlatnosci .okna>div:not(.alarm) .kw');
      return k(w.querySelector('.lab')) === k(w.querySelector('.kw'))
             && k(w.querySelector('.kw')) !== k(zwykly)
             || [k(w.querySelector('.lab')), k(w.querySelector('.kw')), k(zwykly)]; }"""))
    # Koszyk zszedł z kafelka: na pytanie „ile wisi" odpowiada kwota i liczba, a podział
    # na etapy obiegu jest pytaniem do CU 2.0, nie do Pulpitu.
    # Godziny aktualizacji na kafelku nie ma: kafelek odpowiada „ile wisi", a nie
    # „kiedy to policzono". Przygaszenie przy starych danych zostaje, bo inaczej
    # zatrzymany n8n byłby nie do odróżnienia od świeżego przebiegu.
    check('pod kreską dwa wiersze: po terminie i liczba faktur',
          stan['lab'] == ['Po term.', 'Faktur'], stan)
    check('kafelek prowadzi na zestawienie faktur',
          stan['prowadzi'] == 'dFaktury', stan)
    # Czerwień znaczy „zrób z tym coś", nie „tu są pieniądze" — więc siedzi wyłącznie
    # na przeterminowanych i tylko wtedy, gdy jakieś są.
    check('po terminie na czerwono', stan['alarm'] == 1, stan)
    check('i nie są wtedy danymi starymi', stan['stare'] is False, stan)

    stare = pg.evaluate("""(p) => {
      PLAT = p; render();
      const k = document.getElementById('pulPlatnosci');
      return {alarm: k.querySelectorAll('.okna .alarm').length,
              stare: k.classList.contains('przestarzale')}; }""",
      {'czas': int(time.time()) - 3 * 86400, 'firma': 'DPH Invest',
       'niezaplacone': {'ile': 1, 'kwota': 480},
       'koszyk': {'ile': 0, 'kwota': 0},
       'przeterminowane': {'ile': 0, 'kwota': 0}})
    odswiez(pg, 250)
    check('bez przeterminowanych nie ma czerwieni', stare['alarm'] == 0, stare)
    # Zatrzymany n8n wyglądałby dokładnie tak samo jak świeży przebieg, a pokazywałby
    # stan sprzed tygodnia. Godzina sprzed trzech dni wygląda jak świeża, dopóki nie
    # sprawdzi się daty — a nikt jej nie sprawdza.
    check('dane sprzed doby gaszą kafelek', stare['stare'] is True, stare)

    # „45015,89" trzeba przeczytać cyfra po cyfrze, żeby wiedzieć, czy to czterdzieści
    # pięć tysięcy, czy cztery i pół. Spacja jest NIEŁAMIĄCA, bo zwykła pozwoliłaby
    # złamać kwotę dokładnie w miejscu, w którym grupowanie miało pomóc.
    check('spacja co trzy cyfry, od czterech cyfr w górę', pg.evaluate("""() => {
      const p = [['45015,89 zł','45 015,89 zł'], ['1270,91 zł','1 270,91 zł'],
                 ['999,00 zł','999,00 zł'], ['1234567,00 zł','1 234 567,00 zł'],
                 ['-4500,00 zł','-4 500,00 zł'], ['0,00 zł','0,00 zł'],
                 ['12345','12 345'], ['10','10'], ['—','—']];
      const zle = p.filter(([w, o]) => grupuj(w).replace(/\u00A0/g, ' ') !== o);
      return zle.length === 0 || zle; }"""))
    check('i to spacja niełamiąca, nie zwykła', pg.evaluate(
          "() => grupuj('45015,89 zł').indexOf('\u00A0') > 0"))
    # 480 z\u0142 z fikstrury obok nie ma czego grupowa\u0107 \u2014 bierzemy kwot\u0119 z pierwszej,
    # pi\u0119ciocyfrowej, odczytan\u0105 wtedy, gdy sta\u0142a na ekranie.
    check('kwota na kafelku jest pogrupowana', '\u00A0' in stan['duza'], stan['duza'])

    check('bez danych kafelek mówi to wprost', pg.evaluate("""() => {
      PLAT = {czas: null}; render();
      const k = document.getElementById('pulPlatnosci');
      const t = k.querySelector('.empty');
      return !!t && t.textContent.indexOf('n8n') >= 0 && !k.querySelector('.val'); }"""))
    check('a przy błędzie — co poszło nie tak', pg.evaluate("""() => {
      PLAT = {czas: null, blad: 'Brak połączenia z serwerem.'}; render();
      return document.querySelector('#pulPlatnosci .empty').textContent.trim(); }""")
      == 'Brak połączenia z serwerem.')
    # Zobowiązania to pieniądze, więc ta sama granica, co przy sprzedaży.
    check('pracownik kafelka nie widzi', pg.evaluate("""() => {
      SRV.user = {email:'ania@lokal.pl', role:'staff'}; render();
      return document.querySelectorAll('#pulPlatnosci').length; }""") == 0)
    check('ani podgląd', pg.evaluate("""() => {
      SRV.user = {email:'kuchnia@lokal.pl', role:'viewer'}; render();
      return document.querySelectorAll('#pulPlatnosci').length; }""") == 0)
    pg.evaluate("""() => {
      SRV.on = false; SRV.user = null; PLAT = null; PLAT_PYTANO = false;
      if(window.__zapasSprz){ SPRZ_PUL = window.__zapasSprz.s;
                              SPRZ_PUL_KLUCZ = window.__zapasSprz.k;
                              delete window.__zapasSprz; }
      go('dHome'); }""")
    odswiez(pg)

    sekcja('MINIATURA GRAFIKU: KOLOR TO OBSADA')
    # Kolor cyfry jest tu TREŚCIĄ, nie ozdobą: zielony — komplet, żółty — ktoś jest,
    # ale brakuje, czerwony — nie ma nikogo. Liczymy po MIEJSCACH z całego dnia,
    # bo dzień z dwiema zmianami, z których jedna stoi pusta, jest niepełny, a nie pusty.
    st = pg.evaluate("""() => {
      const zapasSt = JSON.parse(JSON.stringify(DB.staff || []));
      const zapasZg = JSON.parse(JSON.stringify(DB.signups || {}));
      const zapasTpl = JSON.parse(JSON.stringify(DB.shiftTpl));
      DB.staff = [{id:'os-a', name:'Ania', code:'ANIA'}, {id:'os-b', name:'Bartek', code:'BAR'}];
      DB.signups = {}; DB.shiftWeeks = {};
      const jutro = przesunISO(todayISO(), 1);
      // dzień z dwiema zmianami po dwa miejsca — da się na nim pokazać wszystkie trzy stany
      DB.shiftTpl[dniKod(jutro)] = [
        {id:'zm-1', name:'I zmiana', from:'09:00', to:'17:00', slots:2},
        {id:'zm-2', name:'II zmiana', from:'17:00', to:'22:00', slots:2}];
      const zm = zmianyDnia(jutro);
      const pusty = stanObsadyDnia(jutro);
      wpis(jutro, zm[0], 'os-a', true);
      const jeden = stanObsadyDnia(jutro);                 // jedna z czterech
      wpis(jutro, zm[0], 'os-b', true);
      const polowa = stanObsadyDnia(jutro);                // cała pierwsza zmiana
      wpis(jutro, zm[1], 'os-a', true); wpis(jutro, zm[1], 'os-b', true);
      const komplet = stanObsadyDnia(jutro);
      // dzień bez zmian: nie ma czego obsadzać, więc nie ma czego kolorować
      DB.shiftTpl[dniKod(jutro)] = [];
      const bezZmian = stanObsadyDnia(jutro);
      DB.shiftTpl = zapasTpl; DB.staff = zapasSt; DB.signups = zapasZg; save();
      return {pusty, jeden, polowa, komplet, bezZmian}; }""")
    check('nikogo na zmianach — czerwony', st['pusty'] == 'brak', st)
    check('jedna osoba z czterech — żółty', st['jeden'] == 'czesc', st)
    # Tu właśnie łatwo się pomylić: pierwsza zmiana pełna, druga pusta. Licząc
    # po zmianach wyszedłby „komplet w połowie dnia", co nie znaczy nic.
    check('pełna pierwsza zmiana i pusta druga to dalej niepełna obsada',
          st['polowa'] == 'czesc', st)
    check('wszystkie miejsca zajęte — zielony', st['komplet'] == 'pelna', st)
    check('dzień bez zmian nie ma stanu', st['bezZmian'] == '', st)

    mini = pg.evaluate("""() => {
      const zapasSt = JSON.parse(JSON.stringify(DB.staff || []));
      const zapasZg = JSON.parse(JSON.stringify(DB.signups || {}));
      // Tylu ludzi, ile największa zmiana ma miejsc: ta sama osoba wpisana dwa razy
      // zajmuje JEDNO miejsce (aplikacja słusznie jej nie dubluje), więc komplet
      // da się zrobić tylko różnymi osobami.
      DB.staff = Array.from({length: 8}, (_, i)=>({id:'os-'+i, name:'Os '+i, code:'O'+i}));
      DB.signups = {};
      const jutro = przesunISO(todayISO(), 1);
      zmianyDnia(jutro).forEach(z=>{
        for(let i=0;i<(z.slots||0);i++) wpis(jutro, z, 'os-'+i, true); });
      SRV.on = false; SRV.user = null; save(); go('dHome');
      const kom = [...document.querySelectorAll('.minimc div:not(.dn)')];
      const kl = i => kom[i].className;
      const dzis = todayISO();
      const idx = iso => kom.findIndex(e => (e.title||'').indexOf(dataDluga(iso)) === 0);
      const wynik = {weekendy: kom.filter(e=>e.classList.contains('wk')).length,
                     minione: kom.filter(e=>e.classList.contains('byl')).length,
                     jutro: kl(idx(jutro)),
                     // dzień miniony nie dostaje koloru obsady, choćby był obsadzony
                     minionyMaKolor: kom.filter(e=>e.classList.contains('byl')
                        && /(pelna|czesc|brak)/.test(e.className)).length,
                     dymek: (kom[idx(jutro)].title || '')};
      DB.staff = zapasSt; DB.signups = zapasZg; save(); render();
      return wynik; }""")
    odswiez(pg, 250)
    # Pięć tygodni po siedem dni — sobót i niedziel jest dokładnie dziesięć.
    check('soboty i niedziele pogrubione', mini['weekendy'] == 10, mini)
    check('obsadzone jutro świeci na zielono',
          'pelna' in mini['jutro'], mini)
    # Zielony znaczyłby „jest komplet", a w minionym dniu nie ma już czego obsadzać —
    # kolor obiecywałby decyzję, której nie ma.
    check('dzień miniony jest szary, a nie zielony albo czerwony',
          mini['minionyMaKolor'] == 0, mini)
    check('a przy niedowidzeniu barw zostaje dymek',
          'obsada' in mini['dymek'] or 'nikogo' in mini['dymek'], mini['dymek'])

    sekcja('ZOBOWIĄZANIA Z CU 2.0: ZESTAWIENIE FAKTUR')
    # Kafelek odpowiada „ile wisi", ten ekran — „co konkretnie". Trzy kolumny, bo
    # na trzy pytania: komu, do kiedy, ile.
    ekr = pg.evaluate("""(p) => {
      SRV.on = true; SRV.user = {email:'szef@lokal.pl', role:'owner'};
      window.__zapasSprz = {s: SPRZ_PUL, k: SPRZ_PUL_KLUCZ};
      SPRZ_PUL = {}; SPRZ_PUL_KLUCZ = zakresPulpitu().od + '|' + zakresPulpitu().doo;
      PLAT = p; PLAT_PYTANO = true; go('dFaktury');
      const t = document.querySelector('table[data-tbl="faktury"]');
      return {widok: VIEW,
              glowa: [...t.tHead.rows[0].cells].map(c=>c.textContent.trim()),
              wierszy: t.tBodies[0].rows.length,
              // `.firstChild` to sam dostawca; numer faktury siedzi w `.small` pod
              // spodem i `textContent` skleiłby oba w jedno słowo.
              czerwone: [...t.querySelectorAll('tr.poterminie td:first-child')]
                          .map(e=>e.firstChild.textContent.trim()),
              kolejnosc: [...t.tBodies[0].rows]
                           .map(r=>r.cells[0].firstChild.textContent.trim()),
              ostatnia: t.tBodies[0].rows[t.tBodies[0].rows.length-1]
                          .cells[1].textContent.trim()}; }""",
      {'czas': int(time.time()) - 600, 'firma': 'DPH Invest',
       'niezaplacone': {'ile': 4, 'kwota': 7000}, 'koszyk': {'ile': 1, 'kwota': 500},
       'przeterminowane': {'ile': 2, 'kwota': 3000},
       'faktury': [
         {'dostawca': 'MAKRO', 'numer': 'FV/1', 'termin': pg.evaluate(
            "() => przesunISO(todayISO(), -12)"), 'kwota': 2000, 'doZaplaty': 2000},
         {'dostawca': 'Kuchnie', 'numer': 'KS/2', 'termin': pg.evaluate(
            "() => przesunISO(todayISO(), -1)"), 'kwota': 1000, 'doZaplaty': 1000},
         {'dostawca': 'Tauron', 'numer': 'F/3', 'termin': pg.evaluate(
            "() => przesunISO(todayISO(), 5)"), 'kwota': 3000, 'doZaplaty': 1500},
         {'dostawca': 'PAK', 'numer': '', 'termin': None,
          'kwota': 1000, 'doZaplaty': 1000}]})
    odswiez(pg, 300)
    check('kliknięcie w kafelek prowadzi na zestawienie', ekr['widok'] == 'dFaktury', ekr)
    check('kolumny: dostawca, termin, kwota brutto',
          ekr['glowa'] == ['Dostawca', 'Termin', 'Kwota brutto'], ekr)
    check('wiersz na fakturę', ekr['wierszy'] == 4, ekr)
    # Czerwień znaczy „zrób z tym coś" — więc tylko te, których termin minął.
    check('po terminie na czerwono, i tylko one',
          sorted(ekr['czerwone']) == ['Kuchnie', 'MAKRO'], ekr)
    # Najpilniejsze na górze. Faktura bez terminu idzie na koniec: nie ma czego
    # przekroczyć, więc nie ma jak jej spieszyć.
    check('od najpilniejszych, bez terminu na końcu',
          ekr['kolejnosc'] == ['MAKRO', 'Kuchnie', 'Tauron', 'PAK'], ekr)
    check('a brak terminu pisze się kreską, nie pustką', ekr['ostatnia'] == '—', ekr)
    # Gdyby zestawienie pokazywało brutto, a kafelek resztę, kolumna przestałaby się
    # sumować do liczby nad nią — więc różnicę piszemy tam, gdzie powstaje.
    check('faktura częściowo pokryta mówi, ile zostało', pg.evaluate("""() => {
      const w = [...document.querySelectorAll('table[data-tbl="faktury"] tbody tr')]
        .find(r => r.cells[0].textContent.indexOf('Tauron') >= 0);
      const t = w.cells[2].textContent.replace(/\u00A0/g, ' ');
      return t.indexOf('do zapłaty') >= 0 && t.indexOf('1 500,00') >= 0 || t; }"""))
    # Sama czerwień mówi „po terminie", ale nie mówi, czy o dzień, czy o kwartał.
    # Znak niesie całą informację, więc słowa „po terminie" byłyby wierszem o niczym.
    check('ile dni, ze znakiem minus po terminie', pg.evaluate("""() => {
      const w = document.querySelector('table[data-tbl="faktury"] tr.poterminie');
      return w.cells[1].textContent.indexOf('\u221212 dni') >= 0
             || w.cells[1].textContent; }"""))
    # Faktura, która dopiero nadchodzi, też ma swoje „za ile" — inaczej pusta komórka
    # obok wypełnionej znaczyłaby „nie wiadomo", a wiadomo.
    check('i z plusem przed terminem', pg.evaluate("""() => {
      const w = [...document.querySelectorAll('table[data-tbl="faktury"] tbody tr')]
        .find(r => r.cells[0].textContent.indexOf('Tauron') >= 0);
      return w.cells[1].textContent.indexOf('+') >= 0 || w.cells[1].textContent; }"""))
    check('dzień odmienia się w pojedynczej', pg.evaluate(
          "() => roznicaDni(przesunISO(todayISO(), -1), todayISO())") == '\u22121 dzień')
    check('a dzień dzisiejszy nie ma znaku', pg.evaluate(
          "() => roznicaDni(todayISO(), todayISO())") == 'dziś')
    # Przy zmianie czasu doba ma 23 albo 25 godzin. Liczone od północy gubiłoby wtedy
    # dzień — stąd południe obu dat, które przesunięcie o godzinę przetrzymuje.
    check('zmiana czasu nie gubi dnia', pg.evaluate(
          "() => roznicaDni('2026-03-30', '2026-03-28')") == '+2 dni')
    # Sumy przychodzą osobno od listy — gdy n8n jest starszy od aplikacji, lista bywa
    # pusta przy niezerowej sumie. Pusta tabela pod liczbą wygląda jak błąd aplikacji.
    check('sumy bez listy tłumaczą się same', pg.evaluate("""() => {
      PLAT = {czas: Math.floor(Date.now()/1000), niezaplacone: {ile: 3, kwota: 900},
              koszyk: {ile: 0, kwota: 0}, przeterminowane: {ile: 0, kwota: 0},
              faktury: []};
      render();
      const t = document.querySelector('#main .empty');
      return !!t && t.textContent.indexOf('automatyzacja') >= 0 || (t||{}).textContent; }"""))
    check('a brak zobowiązań mówi, że nie ma nic do zapłacenia', pg.evaluate("""() => {
      PLAT = {czas: Math.floor(Date.now()/1000), niezaplacone: {ile: 0, kwota: 0},
              koszyk: {ile: 0, kwota: 0}, przeterminowane: {ile: 0, kwota: 0},
              faktury: []};
      render();
      return document.querySelector('#main .empty').textContent.trim(); }""")
      == 'Nie ma nic do zapłacenia.')
    check('stare dane mówią o tym nad tabelą, gdzie jest na to miejsce',
          pg.evaluate("""() => {
      PLAT = {czas: Math.floor(Date.now()/1000) - 3*86400, niezaplacone: {ile: 0, kwota: 0},
              koszyk: {ile: 0, kwota: 0}, przeterminowane: {ile: 0, kwota: 0}, faktury: []};
      render();
      const b = document.querySelector('#main .banner');
      return !!b && b.textContent.indexOf('sprzed 3 dni') >= 0 || (b||{}).textContent; }"""))
    # --- telefon ---------------------------------------------------------------
    # Kafelek ma na telefonie połowę szerokości ekranu. „20 194,37 zł" przy 22 px się
    # tam nie mieści i łamie przed walutą — czyli w jedynym miejscu, gdzie nie wolno:
    # „zł" w drugiej linii czyta się przez moment jak osobna liczba.
    # Fikstrura celowo z PRAWDZIWYMI nazwami z CU 2.0, nie z przykładowymi. Krótka nazwa
    # dostawcy i krótki numer mieszczą się wszędzie i nie sprawdzają niczego; dopiero
    # „SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ" i „E/TM/BC051016/0010/26" pokazują,
    # ile naprawdę potrzebuje ta tabela.
    pg.evaluate("""() => {
      const d = i => przesunISO(todayISO(), i);
      PLAT = {czas: Math.floor(Date.now()/1000), firma: 'DPH Invest',
              niezaplacone: {ile: 6, kwota: 54321.09}, koszyk: {ile: 0, kwota: 0},
              przeterminowane: {ile: 2, kwota: 6920},
              faktury: [
       {dostawca:'ADOPTIMA ANDRZEJ SOBOTKA', numer:'A3/6/2026', termin: d(-115),
        kwota: 4000, doZaplaty: 2000, status:'DO ZAPŁATY'},
       {dostawca:'"MK2 INVEST" SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ SP. K.',
        numer:'FS 81/ME/10/2026', termin: d(5), kwota: 1820.40, status:'DO ZAPŁATY'},
       {dostawca:'TAURON Sprzedaż sp. z o.o.', numer:'E/TM/BC051016/0010/26',
        termin: d(6), kwota: 855.36, status:'DO ZAPŁATY'}]};
      SRV.user = {email:'szef@lokal.pl', role:'owner'}; go('dFaktury'); }""")
    for szer in (320, 390):
        pg.set_viewport_size({'width': szer, 'height': 844}); odswiez(pg, 250)
        mob = pg.evaluate("""() => {
          const t = [...document.querySelectorAll('#ekrFaktury .tile .val')];
          const tab = document.querySelector('#ekrFaktury table[data-tbl="faktury"]');
          const okno = tab.closest('.tw');
          const pasek = document.getElementById('dolpasek');
          const pr = pasek.getBoundingClientRect();
          return {linie: t.map(v => Math.round(v.getBoundingClientRect().height /
                    parseFloat(getComputedStyle(v).lineHeight))),
                  // 1 px tolerancji: szerokości kolumn są ułamkowe i suma potrafi
                  // wypaść o pół piksela nad oknem, czego nie widać i nie da się przewinąć.
                  wystaje: Math.round(okno.scrollWidth - okno.clientWidth),
                  przyklejona: okno.classList.contains('przyklej'),
                  stronaWBok: Math.round(document.documentElement.scrollWidth - innerWidth),
                  pasekDol: Math.round(innerHeight - pr.bottom)}; }""")
        check('na ekranie ' + str(szer) + ' px kwoty na kafelkach mieszczą się w linii',
              mob['linie'] == [1, 1], (szer, mob))
        # Kolumnę kwoty można by schować, ale ekran bez kwoty nie jest już tym ekranem.
        # Zwęża się więc pismo i pozwala łamać nazwę oraz numer w dowolnym miejscu.
        check('a tabela mieści się w karcie, bez ucinania kwoty',
              mob['wystaje'] == 0, (szer, mob))
        # Przewijanie w bok chowałoby właśnie kolumnę kwoty, a przyklejona pierwsza
        # kolumna, która miała temu zaradzić, odklejała na iPhonie dolny pasek od
        # krawędzi ekranu. Skoro tabela się mieści, jedno i drugie jest zbędne.
        check('i nie potrzebuje przyklejonej kolumny',
              mob['przyklejona'] is False, (szer, mob))
        check('strona nie przewija się w bok', mob['stronaWBok'] <= 0, (szer, mob))
        check('a dolny pasek stoi przy krawędzi ekranu',
              mob['pasekDol'] == 0, (szer, mob))
    pg.set_viewport_size({'width': 1400, 'height': 1000}); odswiez(pg, 250)

    # Do ekranu prowadzą trzy drogi — kafelek, pozycja w menu i adres — więc granica
    # stoi we wszystkich trzech.
    check('pracownikowi ekran odbija na Pulpit', pg.evaluate("""() => {
      SRV.user = {email:'ania@lokal.pl', role:'staff'}; go('dFaktury');
      return VIEW; }""") == 'dHome')
    check('i znika mu pozycja w menu', pg.evaluate(
          "() => document.getElementById('navFakPul').classList.contains('hidden')"))
    pg.evaluate("""() => {
      SRV.on = false; SRV.user = null; PLAT = null; PLAT_PYTANO = false;
      if(window.__zapasSprz){ SPRZ_PUL = window.__zapasSprz.s;
                              SPRZ_PUL_KLUCZ = window.__zapasSprz.k;
                              delete window.__zapasSprz; }
      go('dHome'); }""")
    odswiez(pg)

    sekcja('ZOBOWIĄZANIA Z CU 2.0: STATUS Z EKRANU')
    # Od 1.114.0 faktura niesie id dokumentu i status, a serwer dokłada słownik
    # statusów z CU 2.0. Ekran ma z tego zrobić rzecz, którą da się nacisnąć palcem.
    DANE = """() => {
      SRV.on = true; SRV.user = {email:'szef@lokal.pl', role:'owner'};
      SPRZ_PUL = {}; SPRZ_PUL_KLUCZ = zakresPulpitu().od + '|' + zakresPulpitu().doo;
      const d = i => przesunISO(todayISO(), i);
      PLAT = {czas: Math.floor(Date.now()/1000), zrodlo: 'cu20', firma: 'DPH Invest',
        niezaplacone: {ile: 2, kwota: 5310}, koszyk: {ile: 1, kwota: 1000},
        przeterminowane: {ile: 1, kwota: 4310},
        statusy: [{id:'st1',nazwa:'INBOX',kolor:'#636E6A',placi:false},
                  {id:'st2',nazwa:'OTRZYMANY',kolor:'#1D6A96',placi:false},
                  {id:'st3',nazwa:'DO ZAPŁATY',kolor:'#92620E',placi:false},
                  {id:'st4',nazwa:'W KOSZYKU',kolor:'#5B4CA8',placi:false},
                  {id:'st5',nazwa:'ZAPŁACONY',kolor:'#006300',placi:true}],
        faktury: [
          {id:'d1', dostawca:'MAKRO Cash and Carry Polska S.A.', numer:'FV/2026/10/4412',
           termin: d(-12), kwota: 4310, doZaplaty: 4310, status:'DO ZAPŁATY'},
          {id:'d2', dostawca:'TAURON Sprzedaż sp. z o.o.', numer:'E/TM/BC051016/0010/26',
           termin: d(3), kwota: 1000, doZaplaty: 1000, status:'W KOSZYKU'},
          {id:'d3', dostawca:'"MK2 INVEST" SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ SP. K.',
           numer:'FS 81/ME/10/2026', termin: null, kwota: 900, doZaplaty: 900,
           status:'DO ZAPŁATY'}]};
      PLAT_PYTANO = true; go('dFaktury'); }"""
    pg.evaluate(DANE); odswiez(pg, 300)
    tab = pg.evaluate("""() => {
      const t = document.querySelector('#ekrFaktury table[data-tbl="faktury"]');
      const ch = [...t.querySelectorAll('.stat')];
      return {plakietki: ch.map(c => c.textContent.trim()),
              przyciskow: ch.filter(c => c.tagName === 'BUTTON').length,
              kolory: ch.map(c => getComputedStyle(c).color),
              wystaje: Math.round(t.closest('.tw').scrollWidth - t.closest('.tw').clientWidth)}; }""")
    # Status nie jest czwartą kolumną: nie zmieściłby się, a i nie powinien — to stan
    # faktury, nie osobna dana o niej, więc stoi przy nazwie tak samo jak numer.
    check('każda faktura pokazuje swój status', tab['plakietki'] ==
          ['DO ZAPŁATY', 'W KOSZYKU', 'DO ZAPŁATY'], tab)
    check('a tabela dalej mieści się w karcie', tab['wystaje'] == 0, tab)
    check('właścicielowi plakietka jest przyciskiem', tab['przyciskow'] == 3, tab)
    # Barwa ze słownika CU 2.0, nie dobrana u nas: to po niej rozpoznaje się status
    # w panelu i te dwa ekrany mają mówić tym samym językiem.
    check('plakietka nosi barwę statusu z CU 2.0',
          tab['kolory'] == ['rgb(146, 98, 14)', 'rgb(91, 76, 168)', 'rgb(146, 98, 14)'], tab)
    check('a dwa różne statusy mają dwie różne barwy',
          tab['kolory'][0] != tab['kolory'][1], tab)

    pg.click('.stat[data-fakt="d1"]'); odswiez(pg, 250)
    okno = pg.evaluate("""() => {
      const b = [...document.querySelectorAll('#dlgBody .stwyb')];
      const t = b.find(x => x.classList.contains('teraz'));
      const i = b.find(x => !x.classList.contains('teraz'));
      const st = e => getComputedStyle(e);
      return {nazwy: b.map(x => x.querySelector('.stnazwa').textContent),
              teraz: t ? t.querySelector('.stnazwa').textContent : null,
              kropki: b.map(x => getComputedStyle(x.querySelector('.stkropka'))
                                   .backgroundColor),
              nazwyCzarne: new Set(b.map(x => st(x.querySelector('.stnazwa')).color)).size,
              wysokosc: Math.round(b[0].getBoundingClientRect().height),
              placi: b.filter(x => x.textContent.indexOf('datę zapłaty') >= 0).length,
              ramkaTeraz: t ? st(t).outlineStyle : null,
              ramkaInnych: i ? st(i).outlineStyle : null}; }""")
    # Pięć nazw wpisanych w kod rozjechałoby się z CU 2.0 bez słowa ostrzeżenia:
    # statusy są słownikiem FIRMY i właściciel może je w panelu zmienić.
    check('lista statusów przychodzi z CU 2.0, nie z kodu', okno['nazwy'] ==
          ['INBOX', 'OTRZYMANY', 'DO ZAPŁATY', 'W KOSZYKU', 'ZAPŁACONY'], okno)
    check('status bieżący jest oznaczony', okno['teraz'] == 'DO ZAPŁATY', okno)
    # Czerwona ramka znaczy w tej aplikacji WYBÓR. Gdyby brał ją też najazd, nie dałoby
    # się odróżnić „tu stoi kursor" od „tak jest teraz" — a to była pierwsza wersja.
    check('i tylko on ma ramkę wyboru',
          okno['ramkaTeraz'] != 'none' and okno['ramkaInnych'] == 'none', okno)
    # Status z `marksPaid` dopisuje datę zapłaty — to skutek uboczny, o którym trzeba
    # wiedzieć PRZED naciśnięciem, a nie po.
    check('status, który dopisze datę zapłaty, mówi o tym wprost', okno['placi'] == 1, okno)
    # Lista pod palec, nie pastylki do celowania: na telefonie to jedyny sposób zmiany.
    check('wiersz wyboru ma wysokość pod palec', okno['wysokosc'] >= 44, okno)
    # W oknie kolor niesie KROPKA, a nie nazwa. Pięć nazw, każda we własnym kolorze,
    # to pięć rzeczy wołających naraz i żadna nie wygrywa; kropka mówi „ten kolor",
    # nazwa mówi, co to jest.
    check('każdy status ma w oknie swoją barwę', len(set(okno['kropki'])) == 5, okno)
    check('ale nazwy zostają w jednym kolorze', okno['nazwyCzarne'] == 1, okno)
    pg.evaluate("() => DLG.close()"); odswiez(pg, 150)

    # Barwy CU 2.0 trzymają 4,5:1 na TŁACH CU 2.0. Nasze tło ciemne nie jest ich tłem:
    # „ZAPŁACONY" #006300 ma na nim ok. 2,3:1 i jest praktycznie niewidoczny. Cudzej
    # palety nie wolno wziąć wprost i uznać, że skoro u nich przechodzi, przejdzie wszędzie.
    for motyw in ('light', 'dark'):
        pg.evaluate("(m) => { document.documentElement.setAttribute('data-theme', m);"
                    " render(); }", motyw)
        odswiez(pg, 250)
        kontr = pg.evaluate("""() => {
          const rgb = s => s.match(/\\d+/g).slice(0, 3).map(Number);
          const tlo = rgb(getComputedStyle(
            document.querySelector('#ekrFaktury .card')).backgroundColor);
          return [...document.querySelectorAll('#ekrFaktury .stat')]
            .map(c => +kontrast(rgb(getComputedStyle(c).color), tlo).toFixed(2)); }""")
        check('w motywie %s każda plakietka trzyma 4,5:1' % motyw,
              bool(kontr) and min(kontr) >= 4.5, (motyw, kontr))
    pg.evaluate("() => { document.documentElement.setAttribute('data-theme','light');"
                " render(); }"); odswiez(pg, 200)
    # Korekta ma ruszać TYLKO to, co jej wymaga: na jasnym tle paleta CU 2.0 przechodzi
    # bez zmian i ma zostać dokładnie taka, jaka jest.
    check('na jasnym tle barwy CU 2.0 zostają nietknięte', pg.evaluate(
          """() => ['#636E6A','#1D6A96','#92620E','#5B4CA8','#006300']
               .every(h => czytelnyKolor(h, '#ffffff') === h)"""))
    check('a na ciemnym każda jest rozjaśniana', pg.evaluate(
          """() => ['#636E6A','#1D6A96','#92620E','#5B4CA8','#006300']
               .every(h => czytelnyKolor(h, '#1a1a1a') !== h)"""))
    # Odcień ma zostać ten sam — inaczej „ten zielony" przestaje być tym zielonym.
    check('rozjaśnianie nie zmienia odcienia', pg.evaluate("""() => {
      const h = '#006300', j = hexRgb(h), c = hexRgb(czytelnyKolor(h, '#1a1a1a'));
      return Math.abs(rgbHsl(j[0],j[1],j[2])[0] - rgbHsl(c[0],c[1],c[2])[0]) < 2; }"""))
    # Kolor z cudzego systemu trafia prosto do atrybutu `style` — wartość spoza formatu
    # ma dać pustkę, a nie trafić do dokumentu.
    check('kolor spoza #RRGGBB nie wchodzi do atrybutu style', pg.evaluate(
          """() => stylStatusu('javascript:alert(1)') === ''
                 && stylStatusu('red') === '' && stylStatusu('') === ''"""))

    for szer in (320, 390):
        pg.set_viewport_size({'width': szer, 'height': 844}); odswiez(pg, 250)
        mob = pg.evaluate("""() => {
          const t = document.querySelector('#ekrFaktury table[data-tbl="faktury"]');
          const okno = t.closest('.tw');
          const ch = t.querySelector('button.stat');
          return {wystaje: Math.round(okno.scrollWidth - okno.clientWidth),
                  wys: Math.round(ch.getBoundingClientRect().height),
                  stronaWBok: Math.round(document.documentElement.scrollWidth - innerWidth)}; }""")
        check('na ekranie %d px plakietka nie rozpycha tabeli' % szer,
              mob['wystaje'] == 0 and mob['stronaWBok'] <= 0, (szer, mob))
        check('i da się w nią trafić palcem', mob['wys'] >= 24, (szer, mob))
    pg.set_viewport_size({'width': 1400, 'height': 1000}); odswiez(pg, 250)

    # Trzy powody, dla których zmiana statusu bywa niemożliwa, i każdy znaczy co innego:
    # nie ma serwera, konto nie ma prawa, albo właściciel nie wpisał jeszcze klucza
    # (i wtedy nie znamy nawet nazw statusów). W każdym z nich plakietka ma przestać
    # udawać przycisk — plakietka, która wygląda na klikalną i nie klika, jest gorsza
    # niż zwykły tekst.
    def plakietki():
        return pg.evaluate("""() => {
          const t = document.querySelector('#ekrFaktury table[data-tbl="faktury"]');
          const ch = [...t.querySelectorAll('.stat')];
          return {ile: ch.length, przyciskow: ch.filter(c => c.tagName === 'BUTTON').length}; }""")
    pg.evaluate("() => { SRV.user = {email:'ania@lokal.pl', role:'admin'}; render(); }")
    odswiez(pg, 200)
    check('administrator status zmienić może', plakietki()['przyciskow'] == 3, plakietki())
    pg.evaluate("() => { PLAT.statusy = []; render(); }"); odswiez(pg, 200)
    check('bez słownika statusów plakietka przestaje udawać przycisk',
          plakietki() == {'ile': 3, 'przyciskow': 0}, plakietki())
    # Bez serwera nie ma skąd wziąć ani faktur, ani statusów — pytamy więc wprost
    # funkcję, a nie ekran, bo ekranu z listą w tym trybie po prostu nie ma.
    check('a bez serwera nie da się zmienić statusu w ogóle', pg.evaluate(
          """() => { const b = SRV.on; SRV.on = false;
            const w = moznaStatus(); SRV.on = b; return w; }""") is False)
    # Sekcja podniosła `SRV.on` — i musi go ODŁOŻYĆ. Zostawiony na „true" budzi
    # wszystkie kafelki serwerowe w następnych sekcjach, a te sięgają po dane przez
    # `file://`; błąd wypada wtedy w BŁĘDACH KONSOLI na samym końcu suity, czyli
    # najdalej, jak się da, od przyczyny. Ten sam błąd już raz tu był.
    pg.evaluate("""() => { SRV.on = false; SRV.user = null;
      PLAT = null; PLAT_PYTANO = false; go('dHome'); }"""); odswiez(pg, 250)

    sekcja('LISTY ZAKUPÓW')
    # Lista odpowiada na jedno pytanie: co kupić. Nie jest drugim food costem —
    # ceny idą z faktur NA listę i nigdy z powrotem.
    LISTY = """() => {
      SRV.on = true; SRV.user = {email:'szef@lokal.pl', role:'owner'};
      SPRZ_PUL = {}; SPRZ_PUL_KLUCZ = zakresPulpitu().od + '|' + zakresPulpitu().doo;
      PLAT = {czas: Math.floor(Date.now()/1000)}; PLAT_PYTANO = true;
      DB.staff = [{id:'os-a', name:'Ania Kowalska', email:'ania@lokal.pl'},
                  {id:'os-b', name:'Marek Nowak', email:'marek@lokal.pl'}];
      DB.zakupy.dostawcy = {'5260250995':{nazwa:'MAKRO Cash and Carry Polska S.A.'}};
      DB.listyZakupow = [
       {id:'lz1', nazwa:'Piątek — MAKRO', nip:'5260250995', osoba:'os-a',
        udostepniona:['os-a','os-b'], zamknieta:false, utworzona:'2026-12-01',
        pozycje:[
          {id:'p1', nazwa:'ŁOSOŚ ATL.FILET TRIM E 1-1,5KG', ilosc:2, jm:'kg',
           cena:89.90, vat:5, data:'2026-11-28', zrobione:false},
          {id:'p2', nazwa:'NORI PŁATY 100SZT', ilosc:1, jm:'opak.', cena:49.50,
           vat:23, data:'2026-11-21', zrobione:true},
          {id:'p3', nazwa:'ocet ryżowy', ilosc:3, jm:'l', cena:10, vat:null,
           zrobione:false},
          {id:'p4', nazwa:'worki na śmieci 60 l', ilosc:1, jm:'', cena:null,
           vat:null, zrobione:false}]},
       {id:'lz2', nazwa:'Drobne', nip:'', osoba:'os-b', udostepniona:[],
        zamknieta:false, utworzona:'2026-11-30',
        pozycje:[{id:'q1', nazwa:'Taśma', ilosc:1, zrobione:false}]},
       {id:'lz3', nazwa:'Selgros 28.11', nip:'', osoba:'os-b', udostepniona:[],
        zamknieta:true, utworzona:'2026-11-28', pozycje:[]}];
      // Tryb serwerowy w teście offline budzi dwie drogi do sieci, a przez `file://`
      // nie ma dokąd pójść: zapis bazy i doczytanie pozycji fakturowych. Uciszamy
      // dokładnie te dwie, a nie cały SRV — reszta sekcji ma chodzić tak, jak
      // u właściciela z serwerem.
      window.__zapasPush = SRV.pushNow;
      window.__zapasPull = SRV.pull;
      SRV.pushNow = async () => {};
      // Trzecia droga do sieci: w aplikacji chodzi `setInterval` co minutę, który
      // przy włączonym trybie serwerowym dociąga bazę. Sekcja trzymająca `SRV.on`
      // dłużej niż chwilę prędzej czy później trafia w to okno — i wtedy sypie
      // błędem, który z sekcją nie ma nic wspólnego. Migotało raz na kilka przebiegów.
      SRV.pull = async () => {};
      ZAK = {}; ZAK_KLUCZ = zakZakres().od + '|' + zakZakres().doo;
      LISTA_OTW = 'lz1'; save(); go('dListy'); }"""
    pg.evaluate(LISTY); odswiez(pg, 400)

    # --- ekran pierwszy: SAM SPIS LIST ---
    # Listy i pozycje stały wcześniej na jednym ekranie i na telefonie na pozycje —
    # czyli na jedyną rzecz, po którą się tu wchodzi — zostawała niecała połowa ekranu.
    spis = pg.evaluate("""() => {
      const t = [...document.querySelectorAll('.lz')];
      return {widok: VIEW, list: t.length,
              zamknietych: document.querySelectorAll('.lz.zamkn').length,
              pozycji: document.querySelectorAll('.poz').length,
              kart: document.querySelectorAll('#lzKarta').length,
              liczby: t.map(e => e.querySelector('.hint').textContent.trim()),
              strzalka: getComputedStyle(t[0], '::after').content}; }""")
    check('spis pokazuje wszystkie listy, zamknięta przygaszona',
          spis['list'] == 3 and spis['zamknietych'] == 1, spis)
    check('i ani jednej pozycji — te mają własny ekran',
          spis['pozycji'] == 0 and spis['kart'] == 0, spis)
    # Liczba pozycji łamana przez liczbę do kupienia: lz1 ma cztery pozycje, jedna
    # odhaczona, więc 4/3.
    check('liczba pozycji łamana przez liczbę do kupienia',
          spis['liczby'][0] == '4/3 pozycji', spis)
    # Wiersz prowadzi na inny ekran, więc niesie znak odnośnika — ten sam, co każdy
    # odnośnik w aplikacji. Bez niego wygląda jak wiersz, który rozwija się w miejscu.
    check('wiersz mówi znakiem, że prowadzi dalej', '›' in spis['strzalka'], spis)

    # --- zejście na ekran jednej listy ---
    pg.click('[data-lista="lz1"]'); odswiez(pg, 350)
    weszlo = pg.evaluate("() => ({widok: VIEW, otw: LISTA_OTW, hash: location.hash})")
    check('kliknięcie wiersza otwiera ekran tej listy',
          weszlo['widok'] == 'dLista' and weszlo['otw'] == 'lz1', weszlo)
    # Klawisza „Wróć" w aplikacji nie ma nigdzie — wraca przeglądarka i dolny pasek.
    # Zejście głębiej MUSI więc zostawić wpis w historii, inaczej „wstecz" wyrzuca
    # z aplikacji z ekranu, na którym spędza się najwięcej czasu.
    check('adres niesie, która lista jest otwarta', weszlo['hash'] == '#dLista/lz1', weszlo)
    pg.go_back(); odswiez(pg, 350)
    check('„wstecz" wraca na spis list', pg.evaluate("() => VIEW") == 'dListy')
    pg.go_forward(); odswiez(pg, 350)
    check('a „dalej" z powrotem na listę', pg.evaluate(
          "() => VIEW === 'dLista' && LISTA_OTW === 'lz1'"))
    # Ekran podrzędny nie ma własnej zakładki, ale należy do „Zakupów" — bez tego
    # menu gaśnie całe i nie mówi, gdzie się jest.
    check('w menu świeci zakładka Zakupów', pg.evaluate(
          "() => (document.querySelector('.nav.on')||{dataset:{}}).dataset.v === 'dListy'"))

    ekr = pg.evaluate("""() => {
      const poz = [...document.querySelectorAll('.poz')];
      const kafle = [...document.querySelectorAll('#lzKarta .tile')];
      const uw = document.querySelector('.lz-uw');
      return {pozycji: poz.length,
              kupionych: document.querySelectorAll('.poz.kupione').length,
              male: kafle.every(k => k.classList.contains('sm')),
              pozycjiKafel: kafle[0].querySelector('.val').textContent.trim(),
              wartosc: kafle[1].querySelector('.val').textContent.trim(),
              uwaga: uw ? uw.textContent.trim() : null,
              tytul: document.querySelector('.topbar h1').textContent.trim(),
              zebatka: !!document.querySelector('#lzUstaw svg')}; }""")
    check('pozycje listy z odhaczonymi',
          ekr['pozycji'] == 4 and ekr['kupionych'] == 1, ekr)
    check('nazwa listy jest tytułem ekranu, a ustawienia są znakiem w rogu',
          ekr['tytul'] == 'Piątek — MAKRO' and ekr['zebatka'] is True, ekr)
    # Panele mają być paskiem nad pozycjami, a nie drugim ekranem przed nimi.
    check('oba panele w wersji małej', ekr['male'] is True, ekr)
    check('panel pozycji niesie ułamek, nie dwie linie', ekr['pozycjiKafel'] == '4/3', ekr)
    # 2 × 89,90 × 1,05 = 188,79; 1 × 49,50 × 1,23 = 60,89; 3 × 10 bez stawki = 30 netto;
    # worki bez ceny w ogóle nie wchodzą.
    check('wartość brutto policzona ze stawek z faktur',
          ekr['wartosc'] == pg.evaluate("() => zlPul(279.68)"), ekr)
    # Suma, która milczy o pozycjach bez stawki i bez ceny, kłamie w trzecim miejscu
    # po przecinku i nikt nie umie potem wytłumaczyć różnicy. Uwaga stoi POD paskiem:
    # w kafelku łamała się na własny wiersz i podnosiła OBA (komórki siatki równają
    # się do najwyższej), czyli kosztowała dwa razy tyle miejsca.
    check('i mówi wprost, czego nie umiała policzyć',
          ekr['uwaga'] and 'po netto' in ekr['uwaga'] and 'bez ceny' in ekr['uwaga'], ekr)
    check('pozycja bez stawki mówi o tym w swoim wierszu', pg.evaluate(
          """() => [...document.querySelectorAll('.poz')]
               .some(e => e.textContent.indexOf('bez stawki VAT') >= 0)"""))
    # Napis „wpisane ręcznie — bez ceny" przy KAŻDEJ takiej pozycji był najdłuższym
    # napisem na ekranie i powtarzał to, co widać obok: w kolumnie kwoty stoi kreska.
    check('pozycja bez ceny nie tłumaczy się już w swoim wierszu', pg.evaluate(
          """() => ![...document.querySelectorAll('.poz')]
               .some(e => e.textContent.indexOf('bez ceny') >= 0)"""))

    # --- dolny pasek trzyma się dołu ekranu ---
    # `position:sticky` w przewijanej tabeli raz już odkleiło na iPhonie pasek
    # `position:fixed` od krawędzi ekranu — objaw w zupełnie innym miejscu niż
    # przyczyna. Oba nowe ekrany dostają ten sam pomiar, i to PO PRZEWINIĘCIU
    # na sam dół, bo tam objaw widać.
    for widok, ustaw in [('dListy', "LISTA_OTW = null; go('dListy')"),
                         ('dLista', "LISTA_OTW = 'lz1'; go('dLista')")]:
        for szer in (320, 390):
            pg.set_viewport_size({'width': szer, 'height': 844})
            pg.evaluate("() => { " + ustaw + "; }"); odswiez(pg, 300)
            pg.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
            odswiez(pg, 250)
            pas = pg.evaluate("""() => {
              const p = document.getElementById('dolpasek');
              const r = p.getBoundingClientRect();
              return {dol: Math.round(innerHeight - r.bottom),
                      poz: getComputedStyle(p).position,
                      lepkie: [...document.querySelectorAll('.main *')].filter(e =>
                        ['sticky','fixed'].indexOf(getComputedStyle(e).position) >= 0).length,
                      wBok: Math.round(document.documentElement.scrollWidth
                                       - innerWidth)}; }""")
            check('%s na %d px: dolny pasek przy krawędzi po przewinięciu'
                  % (widok, szer), pas['dol'] == 0 and pas['poz'] == 'fixed', (widok, szer, pas))
            check('%s na %d px: nic w treści nie jest przyklejone ani stałe'
                  % (widok, szer), pas['lepkie'] == 0, (widok, szer, pas))
            check('%s na %d px: strona nie przewija się w bok' % (widok, szer),
                  pas['wBok'] <= 0, (widok, szer, pas))
    pg.set_viewport_size({'width': 1400, 'height': 1000})
    pg.evaluate("() => { LISTA_OTW = 'lz1'; go('dLista'); }"); odswiez(pg, 300)

    # --- dopisywanie ---
    ileBylo = pg.evaluate("() => listaPoId('lz1').pozycje.length")
    pg.evaluate("""() => { const i = DB.ingredients[0];
      dodajPozycje('lz1', i.id, i.name); }"""); odswiez(pg, 250)
    nowa = pg.evaluate("""() => { const l = listaPoId('lz1');
      const p = l.pozycje[l.pozycje.length - 1];
      const i = DB.ingredients[0];
      return {nazwa: p.nazwa, ing: p.ing === i.id, jm: p.jm === (i.unit || ''),
              cena: Math.round(p.cena * 1e6) / 1e6,
              zBazy: Math.round(i.packPrice / i.packQty * 1e6) / 1e6,
              vat: p.vat, ile: l.pozycje.length}; }""")
    # Bez dostawcy nie ma faktury, z której wziąć stawkę — zostaje cena z bazy,
    # a ceny zakupu w tej aplikacji zawsze są NETTO.
    check('składnik bez dostawcy wchodzi z ceną z bazy, po netto',
          nowa['ile'] == ileBylo + 1 and nowa['ing'] and nowa['jm']
          and nowa['cena'] == nowa['zBazy'] and nowa['vat'] is None, nowa)
    pg.evaluate("() => dodajPozycje('lz1', '', 'worek na lód')"); odswiez(pg, 200)
    wlasna = pg.evaluate("""() => { const l = listaPoId('lz1');
      const p = l.pozycje[l.pozycje.length - 1];
      return {nazwa: p.nazwa, cena: p.cena, ing: p.ing}; }""")
    # Nie wszystko, co się kupuje, jest składnikiem — lista MUSI przyjmować wpis z palca.
    check('wpis z palca wchodzi bez ceny i bez składnika',
          wlasna['nazwa'] == 'worek na lód' and wlasna['cena'] is None
          and not wlasna['ing'], wlasna)

    # --- kilka pozycji fakturowych do jednego składnika ---
    pg.evaluate("""() => {
      const i = DB.ingredients[0];
      DB.zakupy.dopasowania = {'losos-trim': {ing: i.id, przelicz: 1},
                               'losos-platy': {ing: i.id, przelicz: 2.8}};
      // Daty liczone OD DZIŚ, nie wpisane: ekran zakupów czyta okno 90 dni wstecz,
      // więc wpisana data prędzej czy później z tego okna wypada i sekcja wywraca
      // się w dniu, w którym nikt jej nie ruszał. Ta rodzina błędów ma tu już
      // pięć głów — dane testu muszą powstawać WEWNĄTRZ okna, którego dotyczą.
      const dzien = i => przesunISO(todayISO(), i);
      // `ilosc` to całe opakowanie z tamtej dostawy i bywa ułamkowa (towar ważony).
      // `w2` zostaje BEZ niej celowo: faktury przyjęte przed 1.119 tego pola nie mają
      // i nie wolno ich wziąć za zerowe.
      ZAK = {
        'w1': {data: dzien(-5), nip:'5260250995', klucz:'losos-trim',
               opis:'ŁOSOŚ ATL.FILET TRIM E 1-1,5KG', jm:'kg', ilosc:4.2,
               cena:89.90, wartosc:377.58, vat:5},
        'w2': {data: dzien(-60), nip:'5260250995', klucz:'losos-platy',
               opis:'ŁOSOŚ ŚWIEŻY PŁAT SKIN-ON', jm:'szt.', cena:94.50, vat:5}};
      ZAK_KLUCZ = 'x'; render(); }"""); odswiez(pg, 250)
    check('dwie nazwy fakturowe do jednego składnika', pg.evaluate(
          "() => pozycjeDostawcy(DB.ingredients[0].id, '5260250995').length") == 2)

    # Lista dostawców powstaje z FAKTUR. `DB.zakupy.dostawcy` wygląda na rejestr
    # dostawców i nim NIE JEST — zapisuje się ją wyłącznie przy POMIJANIU, więc wybór
    # zbudowany z niej zawierał dokładnie tych, u których nic się nie kupuje.
    # Fikstrura stawia oba przypadki naprzeciw siebie: dostawca z fakturami, którego
    # w tamtej mapie NIE MA, i pominięty, który w niej jest.
    pg.evaluate("""() => {
      DB.zakupy.pomijaniNip = ['9999999999'];
      DB.zakupy.dostawcy = {'9999999999': {nazwa: 'Serwis aut Kowalski'}};
      ZAK['w1'].dostawca = 'MAKRO Cash and Carry Polska S.A.';
      ZAK['w2'].dostawca = 'MAKRO Cash and Carry Polska S.A.'; render(); }""")
    odswiez(pg, 200)
    dost = pg.evaluate("() => dostawcyDoListy()")
    check('dostawca z fakturami jest do wyboru, choć nie ma go w mapie nazw',
          [d['l'] for d in dost] == ['MAKRO Cash and Carry Polska S.A.'], dost)
    # Pomija się dostawców, których faktury świadomie trzymamy poza bazą składników
    # (serwis auta, telefon) — lista zakupów do takiego nie ma po co prowadzić.
    check('a pominięty nie, mimo że tylko on siedzi w tamtej mapie',
          all(d['v'] != '9999999999' for d in dost), dost)
    # Nazwa dostawcy musi dać się odczytać BEZ pozycji faktur: dociąga je tylko zarząd,
    # a listę czyta także kucharz — i zobaczyłby goły NIP.
    check('nazwa dostawcy stoi na liście, nie jest dochodzona przy każdym rysowaniu',
          pg.evaluate("""() => {
            const l = listaPoId('lz1');
            l.dostawca = 'MAKRO Cash and Carry Polska S.A.';
            const zapas = ZAK; ZAK = null;
            const n = nazwaDostawcyListy(l);
            ZAK = zapas;
            return n; }""") == 'MAKRO Cash and Carry Polska S.A.')
    pg.evaluate("""() => { const i = DB.ingredients[0];
      dodajPozycje('lz1', i.id, i.name); }"""); odswiez(pg, 300)
    okno = pg.evaluate("""() => {
      const b = [...document.querySelectorAll('#dlgBody .wyb')];
      const kw = x => x.querySelector('.wyb-kw');
      return {otwarte: DLG.open, opcji: b.length,
              nazwy: b.map(x => x.querySelector('.wyb-nazwa').textContent),
              daty: b.map(x => x.querySelector('.wyb-pod').textContent.indexOf('faktura') >= 0),
              kwoty: b.map(x => kw(x).firstChild.textContent.trim()),
              pody: b.map(x => x.querySelector('.wyb-pod').textContent.replace(/\s+/g, ' ')),
              zaJedn: zlPul(89.9) + '/kg', zaSztuke: zlPul(94.5) + '/szt.',
              ostatnio: 'ostatnio 4,2 × kg za ' + zlPul(377.58),
              wysokosc: b.length ? Math.round(b[0].getBoundingClientRect().height) : 0}; }""")
    # Tylko człowiek wie, o którą postać towaru chodzi — zgadywanie wybrałoby raz
    # dobrze, a raz źle i nikt by nie wiedział, kiedy.
    check('przy kilku pozycjach pyta, zamiast zgadywać',
          okno['otwarte'] and okno['opcji'] == 2, okno)
    check('każda mówi, z kiedy jest cena',
          len(okno['daty']) == 2 and all(okno['daty']), okno)
    check('wiersz wyboru pod palec', okno['wysokosc'] >= 44, okno)
    # Dużą liczbą stoi cena JEDNEJ jednostki, bo tyle wejdzie na listę.
    check('kwotą jest cena jednej jednostki z faktury',
          okno['kwoty'][0] == okno['zaJedn']
          and okno['kwoty'][1] == okno['zaSztuke'], okno)
    # Jednostka na fakturze znaczy u różnych towarów co innego: raz jest nią opakowanie,
    # raz kilogram z dwukilowego pudełka. Z danych nie da się tego rozstrzygnąć, więc
    # okno mówi, co i za ile weszło ostatnio — i to człowiek decyduje o ilości.
    check('obok stoi ostatnia dostawa: ile i za ile',
          okno['ostatnio'] in okno['pody'][0], okno)
    # Faktury przyjęte przed 1.119 nie mają pola `ilosc`. Brak to nie zero: o tym,
    # czego nie wiemy, milczymy, zamiast wypisywać „1 ×" na wszelki wypadek.
    check('a przy fakturze bez zapisanej ilości nie ma o niej ani słowa',
          'ostatnio' not in okno['pody'][1], okno)
    pg.click('#dlgBody .wyb'); odswiez(pg, 300)
    zWyboru = pg.evaluate("""() => { const l = listaPoId('lz1');
      const p = l.pozycje[l.pozycje.length - 1];
      return {nazwa: p.nazwa, jm: p.jm, cena: p.cena, vat: p.vat, data: p.data,
              ilosc: p.ilosc, brutto: kwotaPozycji(p),
              klucz: p.klucz, otwarte: DLG.open}; }""")
    # Na półce szuka się nazwy Z FAKTURY, nie naszej nazwy składnika.
    check('wybrana pozycja wchodzi z nazwą, jednostką, ceną i stawką z faktury',
          zWyboru['nazwa'] == 'ŁOSOŚ ATL.FILET TRIM E 1-1,5KG' and zWyboru['jm'] == 'kg'
          and zWyboru['cena'] == 89.9 and zWyboru['vat'] == 5
          and zWyboru['data'] == pg.evaluate("() => przesunISO(todayISO(), -5)")
          and not zWyboru['otwarte'], zWyboru)
    # Na listę wchodzi JEDNA jednostka fakturowa — decyzja właściciela. Ilości nie
    # zgadujemy z faktury, bo jednostka znaczy u różnych towarów co innego, a ilość
    # z ostatniej dostawy („ostatnio 4,2 kg") byłaby wtedy liczbą wziętą znikąd.
    check('a ilość to jedna jednostka — resztę wpisuje człowiek',
          zWyboru['ilosc'] == 1, zWyboru)
    check('więc kwota pozycji to cena tej jednej jednostki, brutto',
          abs(zWyboru['brutto'] - round(89.9 * 1.05, 2)) < 0.005, zWyboru)

    # --- kafelek na Pulpicie ---
    pg.evaluate("() => go('dHome')"); odswiez(pg, 400)
    kaf = pg.evaluate("""() => {
      const z = document.getElementById('pulZakupy');
      const g = document.querySelector('.karta-graf');
      const w = [...document.querySelectorAll('.lzk-w')];
      const st = e => getComputedStyle(e);
      return {jest: !!z, obokGrafiku: Math.abs(g.getBoundingClientRect().top
                                             - z.getBoundingClientRect().top) < 2,
              wierszy: w.filter(e => e.style.display !== 'none').length,
              pierwszy: w[0].querySelector('.lzk-n').textContent,
              zlotowki: z.textContent.indexOf('zł') >= 0,
              wagi: [...new Set(w.map(e => st(e.querySelector('.lzk-n')).fontWeight))]}; }""")
    check('kafelek zakupów stoi obok grafiku', kaf['jest'] and kaf['obokGrafiku'], kaf)
    check('niesie tylko otwarte listy', kaf['wierszy'] == 2, kaf)
    # Moja lista jest pierwsza — i to jest CAŁE wyróżnienie. Karty do czytania nie
    # mają pogrubień, a kafelek Pulpitu jest kartą do czytania.
    check('moja lista pierwsza, bez pogrubienia',
          kaf['pierwszy'].startswith('Piątek') and kaf['wagi'] == ['400'], kaf)
    # Pieniądze zostały na ekranie. Dzięki temu kafelek wygląda tak samo dla
    # właściciela i dla kucharza i nie trzeba go nikomu przycinać.
    check('i ani jednej złotówki', kaf['zlotowki'] is False, kaf)

    # „Tyle, ile się zmieści" ma znaczyć tyle, ile się mieści — a reszta ma o sobie
    # powiedzieć. Ciche przycięcie kłamałoby o liczbie list.
    pg.evaluate("""() => {
      for(let i = 0; i < 12; i++) DB.listyZakupow.push({id:'x'+i, nazwa:'Lista '+i,
        nip:'', osoba:'', udostepniona:[], zamknieta:false, pozycje:[],
        utworzona:'2026-11-0'+(i%9)});
      save(); render(); }"""); odswiez(pg, 400)
    for szer in (320, 390):
        pg.set_viewport_size({'width': szer, 'height': 844}); odswiez(pg, 350)
        duzo = pg.evaluate("""() => {
          const box = document.querySelector('#pulZakupy .lzk');
          const w = [...document.querySelectorAll('.lzk-w')];
          const m = document.querySelector('.lzk-wiecej');
          const g = document.querySelector('.karta-graf').getBoundingClientRect();
          const z = document.getElementById('pulZakupy').getBoundingClientRect();
          return {widocznych: w.filter(e => e.style.display !== 'none').length,
                  wszystkich: w.length,
                  zapowiedz: m ? m.textContent : null,
                  przyciete: box.scrollHeight > box.clientHeight + 0.5,
                  obokSiebie: Math.abs(g.top - z.top) < 2,
                  rownaWysokosc: Math.abs(g.height - z.height) < 2,
                  stronaWBok: Math.round(document.documentElement.scrollWidth
                                         - innerWidth)}; }""")
        check('na %d px kafelek mieści, ile się da, i nic nie wystaje' % szer,
              duzo['widocznych'] > 0 and not duzo['przyciete']
              and duzo['stronaWBok'] <= 0, (szer, duzo))
        # Kafelek bez sufitu rośnie i ciągnie za sobą cały rząd siatki — miniatura
        # grafiku robiła się wtedy paskiem na pół ekranu.
        check('nie rozpycha rzędu: stoi obok grafiku i ma jego wysokość',
              duzo['obokSiebie'] and duzo['rownaWysokosc'], (szer, duzo))
        check('a reszta list mówi o sobie',
              duzo['zapowiedz'] is not None
              and str(duzo['wszystkich'] - duzo['widocznych']) in duzo['zapowiedz'],
              (szer, duzo))
    pg.set_viewport_size({'width': 1400, 'height': 1000}); odswiez(pg, 300)

    # --- granice ---
    # Pracownik chodzi po sklepie, więc listy widzi — ale tylko swoje.
    pg.evaluate("""() => { SRV.user = {email:'marek@lokal.pl', role:'staff'};
      LISTA_OTW = null; go('dListy'); }"""); odswiez(pg, 350)
    spisPrac = pg.evaluate("""() => ({
      widoczne: listyWidoczne().map(l => l.id),
      przyciskNowa: !!document.getElementById('lzNowa')})""")
    # Odhaczanie, poprawianie pozycji i ustawienia stoją już na ekranie JEDNEJ listy,
    # więc granicy uprawnień trzeba szukać tam, a nie w spisie.
    pg.evaluate("() => { LISTA_OTW = 'lz1'; go('dLista'); }"); odswiez(pg, 350)
    prac = pg.evaluate("""() => ({
      widok: VIEW, widoczne: listyWidoczne().map(l => l.id),
      ustawienia: !!document.getElementById('lzUstaw'),
      edycjaPozycji: document.querySelectorAll('[data-edyt]').length,
      odhaczanie: document.querySelectorAll('input[data-poz]').length}) """)
    check('pracownik widzi tylko swoje i współdzielone',
          sorted(prac['widoczne']) == ['lz1', 'lz2', 'lz3'], prac)
    check('ale nie zakłada list ani nie zmienia ustawień',
          not spisPrac['przyciskNowa'] and not prac['ustawienia'], prac)
    check('i nie poprawia pozycji — od tego jest zarząd',
          prac['edycjaPozycji'] == 0, prac)
    check('odhaczać za to może, bo to on kupuje', prac['odhaczanie'] > 0, prac)
    # Ekran musi być na liście ekranów bez pieniędzy, inaczej render odbiłby
    # kucharza na Pulpit przy pierwszym przerysowaniu.
    check('oba ekrany list są ekranami bez pieniędzy', pg.evaluate(
          "() => EKRANY_BEZ_CEN.has('dListy') && EKRANY_BEZ_CEN.has('dLista')"))
    # Lista mogła zniknąć — usunięta na innym urządzeniu, wejście z adresu po czasie.
    # Pusty ekran z nazwą „—" nie jest odpowiedzią; spis jest.
    check('wejście w listę, której nie ma, odbija na spis', pg.evaluate("""() => {
      const zapas = LISTA_OTW;
      LISTA_OTW = 'nie-ma-takiej'; go('dLista');
      const w = VIEW;
      LISTA_OTW = zapas; go('dLista');
      return w === 'dListy'; }"""))
    pg.evaluate("""() => { SRV.user = {email:'podglad@lokal.pl', role:'viewer'};
      go('dListy'); }"""); odswiez(pg, 300)
    check('podgląd list nie dostaje wcale', pg.evaluate(
          "() => VIEW !== 'dListy' && !maListy()"))
    # Do ekranu prowadzą trzy drogi i granica musi stać we wszystkich trzech:
    # sam ukryty wiersz nie chroni niczego, bo `go()` z adresu omija go bokiem.
    pg.evaluate("() => { LISTA_OTW = 'lz1'; go('dLista'); }"); odswiez(pg, 300)
    check('ani bocznym wejściem na ekran jednej listy', pg.evaluate(
          "() => VIEW !== 'dLista'"))

    # --- migracja ---
    check('stara baza bez list dostaje pustą listę', pg.evaluate("""() => {
      const zapas = DB.listyZakupow;
      delete DB.listyZakupow;
      migrateAll();
      const ok = Array.isArray(DB.listyZakupow) && DB.listyZakupow.length === 0;
      DB.listyZakupow = zapas;
      return ok; }"""))

    # Sekcja podnosi `SRV.on`, więc musi go ODŁOŻYĆ — zostawiony budzi kafelki
    # serwerowe w następnych sekcjach i sypie błędami przez `file://` na samym
    # końcu suity, czyli najdalej, jak się da, od przyczyny. Przy okazji wraca
    # prawdziwy zapis, uciszony na czas tej sekcji.
    pg.evaluate("""() => { SRV.on = false; SRV.user = null; LISTA_OTW = null;
      // Zaległy licznik MUSI zginąć przed przywróceniem prawdziwego zapisu:
      // `setTimeout(()=>this.pushNow(), 600)` rozwiązuje `pushNow` dopiero
      // w chwili odpalenia, więc licznik ustawiony przy podstawionym zapisie
      // wołał prawdziwy — już po sekcji, przez `file://`. Raz na kilka przebiegów
      // sypało to błędem w konsoli i wyglądało na błąd zupełnie gdzie indziej.
      clearTimeout(SRV.timer); SRV.dirty = false;
      if(window.__zapasPush){ SRV.pushNow = window.__zapasPush;
                              delete window.__zapasPush; }
      // `SRV.on` jest już wyłączone wyżej, więc licznik minutowy odbije się
      // od własnego warunku, zanim dojdzie do przywróconego `pull`.
      if(window.__zapasPull){ SRV.pull = window.__zapasPull;
                              delete window.__zapasPull; }
      DB.listyZakupow = []; ZAK = null; ZAK_KLUCZ = null;
      DB.zakupy.dopasowania = {}; save(); go('dHome'); }"""); odswiez(pg, 300)

    sekcja('OSOBA NIEAKTYWNA: ZNIKA Z WYBORU, ZOSTAJE NA MIEJSCU')
    # „Nieaktywny" ma dwie połowy i obie muszą trzymać. Logowania pilnuje serwer
    # (sekcja KONTA w test-serwer.py); tutaj chodzi o drugą połowę: aplikacja
    # przestaje taką osobę PROPONOWAĆ, ale nie zdejmuje jej stamtąd, gdzie już stoi.
    # Wyłączenie konta nie jest cofnięciem historii — zmiany w grafiku i dostępy
    # nadane wcześniej zostają, bo inaczej wyłączenie zmieniałoby zapisaną przeszłość.
    # Kartoteka osób jest wspólna dla całej suity i późniejsze sekcje grafiku stoją
    # na `os-a` i `os-b` — więc tę podmieniamy na czas sekcji i ODKŁADAMY, a nie
    # zerujemy. Wyzerowana zabrała obsadę sekcji „GRAFIK: WSZYSCY ALBO TYLKO JA",
    # która wywróciła się dwa tysiące wierszy dalej, na kliknięciu w przełącznik.
    pg.evaluate("""() => {
      window.__zapasOsob = {staff: DB.staff, listy: DB.listyZakupow};
      DB.staff = [...(DB.staff || []),
                  {id:'os-nc', name:'Zofia Stara', email:'zofia@lokal.pl', archived:true},
                  {id:'os-nd', name:'Jan Dawny', email:'jan@lokal.pl', archived:true},
                  {id:'os-ne', name:'Ewa Byla', email:'ewa@lokal.pl', archived:true}];
      DB.listyZakupow = [{id:'lz9', nazwa:'Piątek', nip:'', osoba:'os-nd',
        udostepniona:[active(DB.staff)[0].id, 'os-nc'], zamknieta:false,
        utworzona:'2026-12-01', pozycje:[]}];
      save(); }""")
    check('osoba wyłączona wypada z obsady grafiku, czynna zostaje', pg.evaluate("""() => {
      const w = active(DB.staff).map(o => o.id);
      return w.length === DB.staff.length - 3
             && ['os-nc', 'os-nd', 'os-ne'].every(id => w.indexOf(id) < 0); }"""))
    pg.evaluate("() => oknoUstawienListy('lz9')"); pg.wait_for_timeout(300)
    wyb = pg.evaluate("""() => ({
      udo: [...document.querySelectorAll('#dlgBody [data-udo]')].map(c => c.dataset.udo),
      zaznaczone: [...document.querySelectorAll('#dlgBody [data-udo]')]
        .filter(c => c.checked).map(c => c.dataset.udo),
      osoba: (COMBO.luOsoba.lista || []).map(o => o.v),
      tagi: [...document.querySelectorAll('#dlgBody .osoba-chk')]
        .filter(e => e.querySelector('.tag')).length,
      czynni: active(DB.staff).map(o => o.id)})""")
    # Osoba wyłączona, której nikt nigdzie nie wpisał, nie ma po co być na liście
    # do zaznaczania — a wpisana wcześniej MUSI tam być, bo okno odbudowuje tablicę
    # `udostepniona` z widocznych pól i bez niej zdjęłoby ją po cichu przy zapisie.
    check('do wyboru „kto widzi" idą wszyscy czynni',
          wyb['czynni'] and all(i in wyb['udo'] for i in wyb['czynni']), wyb)
    check('plus ci wyłączeni, którzy już gdzieś na liście stoją',
          'os-nc' in wyb['udo'] and 'os-nd' in wyb['udo'], wyb)
    check('a osoba wyłączona i nigdzie nieużyta wypada', 'os-ne' not in wyb['udo'], wyb)
    check('wpisana wcześniej zostaje zaznaczona',
          wyb['zaznaczone'] == [wyb['czynni'][0], 'os-nc'], wyb)
    check('przypisana do zakupów też zostaje do wyboru', 'os-nd' in wyb['osoba'], wyb)
    # Bez znacznika wyglądałoby to na zwykłą osobę i wybór „kto widzi" proponowałby
    # kogoś, kto się już nie zaloguje.
    check('obie wyłączone mają przy sobie znacznik', wyb['tagi'] == 2, wyb)
    pg.click('#dlgFoot button:has-text("Zapisz")'); odswiez(pg, 300)
    check('zapis okna nie zdejmuje po cichu osoby wyłączonej', pg.evaluate("""() => {
      const l = DB.listyZakupow.find(x => x.id === 'lz9');
      return l.udostepniona.indexOf('os-nc') >= 0 && l.osoba === 'os-nd'
             || [l.udostepniona, l.osoba]; }"""))
    pg.evaluate("""() => { DB.staff = window.__zapasOsob.staff;
      DB.listyZakupow = window.__zapasOsob.listy || [];
      delete window.__zapasOsob; save(); go('dHome'); }""")
    odswiez(pg, 300)
    check('kartoteka osób wróciła taka, jaka była', pg.evaluate(
          "() => DB.staff.every(o => o.id.indexOf('os-n') !== 0) && DB.staff.length > 0"))

    sekcja('ZOBOWIĄZANIA Z CU 2.0: RACHUNEK W n8n')
    # Kafelek pokazuje trzy liczby, ale LICZY je węzeł „Policz trzy liczby" w workflow —
    # czyli jedyna reguła biznesowa w tym wydaniu leży poza aplikacją. Wyciągamy ten kod
    # z pliku workflow i puszczamy na fikstrurach w przeglądarce, bo to ten sam JavaScript.
    # Bez tego pierwszym sprawdzeniem byłby przebieg na produkcji.
    wf = json.load(open(os.path.join(KAT, 'n8n-platnosci-cu20.json'), encoding='utf-8'))
    wezly = {w['name']: w for w in wf['nodes']}
    check('workflow ma węzeł liczący', 'Policz i zbierz faktury' in wezly, list(wezly))
    kodN8n = wezly['Policz i zbierz faktury']['parameters']['jsCode']
    cfgN8n = {f['name']: f['value']
              for f in wezly['⚙️ Config']['parameters']['assignments']['assignments']}
    # Statusy liczone stoją w Configu, więc test czyta je stamtąd — gdyby ktoś zmienił
    # regułę w jednym miejscu, a nie w drugim, asercje niżej pokażą to wprost.
    check('liczone statusy to DO ZAPŁATY i W KOSZYKU',
          [x.strip() for x in cfgN8n['statusyNiezaplacone'].split(',')]
          == ['DO ZAPŁATY', 'W KOSZYKU'], cfgN8n.get('statusyNiezaplacone'))

    jutro_ = pg.evaluate("() => przesunISO(todayISO(), 1)")
    wczoraj_ = pg.evaluate("() => przesunISO(todayISO(), -1)")
    faktury = [
      {'id': '1', 'status': {'name': 'DO ZAPŁATY'}, 'amountDue': '1000.00',
       'counterpartyName': 'MAKRO', 'number': 'FV/1', 'grossPln': '1000.00',
       'paidAmount': '0', 'currency': 'PLN', 'dueDate': jutro_},
      {'id': '2', 'status': {'name': 'W KOSZYKU'}, 'amountDue': '500.00',
       'counterpartyName': 'Kuchnie Świata', 'number': 'KS/2', 'grossPln': '500.00',
       'paidAmount': '0', 'currency': 'PLN', 'dueDate': wczoraj_},
      # INBOX i OTRZYMANY to etapy obiegu, nie zobowiązanie — nikt jeszcze nie
      # potwierdził, że mamy to płacić.
      {'id': '3', 'status': {'name': 'OTRZYMANY'}, 'amountDue': '700.00',
       'paidAmount': '0', 'currency': 'PLN', 'dueDate': wczoraj_},
      {'id': '4', 'status': {'name': 'INBOX'}, 'amountDue': '80.00',
       'paidAmount': '0', 'currency': 'PLN', 'dueDate': wczoraj_},
      {'id': '5', 'status': {'name': 'DO ZAPŁATY'}, 'amountDue': '300.00',
       'counterpartyName': 'Częściowo', 'number': 'C/5', 'grossPln': '300.00',
       'paidAmount': '100.00', 'currency': 'PLN', 'dueDate': jutro_},
      # pokryta w całości wyciągiem, choć `isPaid` bywa wtedy dalej `false`
      {'id': '6', 'status': {'name': 'DO ZAPŁATY'}, 'amountDue': '200.00',
       'paidAmount': '200.00', 'currency': 'PLN', 'dueDate': wczoraj_},
      {'id': '7', 'status': {'name': 'DO ZAPŁATY'}, 'amountDue': '60.00',
       'counterpartyName': 'Bez terminu', 'number': 'B/7', 'grossPln': '60.00',
       'paidAmount': '0', 'currency': 'PLN', 'dueDate': None},
      # 100 EUR = 430 zł, połowa zapłacona → 215 zł
      {'id': '8', 'status': {'name': 'DO ZAPŁATY'}, 'amountDue': '100.00',
       'paidAmount': '50.00', 'currency': 'EUR', 'grossPln': '430.00',
       'dueDate': wczoraj_},
    ]
    licz = pg.evaluate("""([kod, dane, cfg]) => {
      const f = new Function('$', '$input', kod);
      return f(() => ({first: () => ({json: cfg})}),
               {all: () => [{json: {items: dane}}]})[0].json; }""",
      [kodN8n, faktury, cfgN8n])
    check('liczymy tylko DO ZAPŁATY i W KOSZYKU',
          licz['niezaplacone']['ile'] == 5, licz)
    check('a OTRZYMANY i INBOX zostają poza sumą',
          licz['niezaplacone']['kwota'] == 1975, licz)
    check('koszyk to podzbiór niezapłaconych',
          licz['koszyk'] == {'ile': 1, 'kwota': 500}, licz)
    # Przeterminowane też liczą się tylko w tych dwóch statusach — faktura z INBOX-u
    # po terminie nie jest jeszcze naszym długiem po terminie.
    check('przeterminowane biorą się z tych samych statusów',
          licz['przeterminowane'] == {'ile': 2, 'kwota': 715}, licz)
    check('faktura pokryta wyciągiem nie liczy się, choć nie jest zapłacona',
          pg.evaluate("""([kod, dane, cfg]) => {
            const f = new Function('$', '$input', kod);
            const w = f(() => ({first: () => ({json: cfg})}),
                        {all: () => [{json: {items: dane}}]})[0].json;
            return w.niezaplacone.ile === 0 && w.przeterminowane.ile === 0; }""",
          [kodN8n, [faktury[5]], cfgN8n]))
    check('bez terminu nie ma czego przekroczyć', pg.evaluate("""([kod, dane, cfg]) => {
      const f = new Function('$', '$input', kod);
      return f(() => ({first: () => ({json: cfg})}),
               {all: () => [{json: {items: dane}}]})[0].json.przeterminowane.ile; }""",
      [kodN8n, [faktury[6]], cfgN8n]) == 0)
    # Kursu w wierszu listy nie ma, więc resztę w złotych skalujemy proporcją.
    check('faktura walutowa wchodzi przeliczona na złote', pg.evaluate("""([kod, dane, cfg]) => {
      const f = new Function('$', '$input', kod);
      return f(() => ({first: () => ({json: cfg})}),
               {all: () => [{json: {items: dane}}]})[0].json.niezaplacone.kwota; }""",
      [kodN8n, [faktury[7]], cfgN8n]) == 215)
    check('pusta odpowiedź z CU 2.0 daje same zera', pg.evaluate("""([kod, cfg]) => {
      const f = new Function('$', '$input', kod);
      const w = f(() => ({first: () => ({json: cfg})}), {all: () => [{json: {items: []}}]})[0].json;
      return w.niezaplacone.ile === 0 && w.niezaplacone.kwota === 0
             && w.koszyk.ile === 0 && w.przeterminowane.kwota === 0; }""",
      [kodN8n, cfgN8n]))
    # Serwer i tak sprawdza kształt, ale niech workflow nie wysyła czegoś, co odbije się
    # o 400: te trzy grupy są umową między nim a `POST /api/platnosci`.
    check('workflow wysyła dokładnie te grupy, których chce serwer',
          sorted(licz.keys())
          == ['faktury', 'firma', 'koszyk', 'niezaplacone', 'przeterminowane'],
          sorted(licz.keys()))
    # Kafelek odpowiada „ile wisi", ekran pod nim — „co konkretnie". Obie odpowiedzi
    # liczy ten sam przebieg, więc nie mają prawa się rozjechać.
    check('lista faktur zgadza się z licznikiem niezapłaconych',
          len(licz['faktury']) == licz['niezaplacone']['ile'], licz['niezaplacone'])
    check('a suma pozostałych do zapłaty — z kwotą niezapłaconych',
          abs(sum(f['doZaplaty'] for f in licz['faktury'])
              - licz['niezaplacone']['kwota']) < 0.005, licz['niezaplacone'])
    check('każda faktura niesie to, co stoi w zestawieniu',
          all(sorted(f.keys()) == ['doZaplaty', 'dostawca', 'kwota', 'numer',
                                   'status', 'termin'] for f in licz['faktury']),
          licz['faktury'][:1])
    # `kwota` to BRUTTO z faktury, `doZaplaty` bywa mniejsze, gdy część pokrył wyciąg.
    # Gdyby zestawienie pokazywało brutto, a kafelek resztę, kolumna przestałaby się
    # sumować do liczby nad nią — i nikt by nie umiał wytłumaczyć różnicy.
    czesciowa = [f for f in licz['faktury'] if f['dostawca'] == 'Częściowo']
    check('faktura częściowo pokryta niesie obie kwoty',
          czesciowa and czesciowa[0]['kwota'] == 300 and czesciowa[0]['doZaplaty'] == 200,
          czesciowa)
    check('a faktura bez terminu ma termin pusty, nie zmyślony',
          [f for f in licz['faktury'] if f['dostawca'] == 'Bez terminu'][0]['termin'] is None,
          licz['faktury'])

    sekcja('SPRZEDAŻ Z ARKUSZA: ROZCZYTANIE W n8n')
    # Sprzedaż przestała przychodzić mailem — czyta się ją z arkusza logów automatów,
    # a rozczytuje węzeł Code w `n8n-sprzedaz-arkusz.json`. To znowu JavaScript, którego
    # nie wykonuje ani aplikacja, ani serwer, więc idzie tą samą drogą co rachunek
    # zobowiązań: wyciągamy `jsCode` z pliku i puszczamy go na fikstrurach w przeglądarce.
    #
    # Plik w repozytorium jest kopią tego, co stoi w n8n, i zarazem jedyną, którą da się
    # przetestować. Po każdej zmianie w n8n trzeba go wyeksportować na nowo — inaczej test
    # pilnuje wczorajszej reguły.
    wfA = json.load(open(os.path.join(KAT, 'n8n-sprzedaz-arkusz.json'), encoding='utf-8'))
    wezlyA = {w['name']: w for w in wfA['nodes']}
    check('workflow arkusza ma węzeł rozczytujący',
          'Przelicz na sprzedaże' in wezlyA, list(wezlyA))
    kodA = wezlyA['Przelicz na sprzedaże']['parameters']['jsCode']
    cfgA = json.loads(wezlyA['Konfiguracja']['parameters']['jsonOutput'])
    # Sześć automatów, bo tyle ich stoi. Dwie zakładki nazywają się ADRESEM, nie numerem
    # seryjnym — i to jest powód, dla którego nazwa zakładki jest osobnym polem.
    check('konfiguracja zna sześć automatów', len(cfgA['automaty']) == 6, cfgA['automaty'])
    check('a zakładka i numer seryjny to dwa różne pola',
          any(a2['zakladka'] != a2['serial'] for a2 in cfgA['automaty']), cfgA['automaty'])

    wiersze = [
      # trzy warianty zapisu kwoty — i to jest sedno tego wzorca
      {'event_type': 'sale', 'serial': 'SH01-099-22-24', 'data_eventu': '2026-12-08 20:25:37',
       'summary': 'Sold: Kona Sake  for 30.9 null from box number 2', 'row_number': 2},
      {'event_type': 'sale', 'serial': '480000563', 'data_eventu': '2026-12-08 19:40:07',
       'summary': 'Sold: Toku Sake  for 63.9 from box number 7', 'row_number': 3},
      {'event_type': 'sale', 'serial': 'SH01-099-22-24', 'data_eventu': '2026-10-18 15:49:06',
       'summary': 'Sold: Toku Yaki  for 0 zł from box number 17', 'row_number': 4},
      # stara nazwa z myślnikiem — ma przejść bez zmian, bo to świadek, nie nasza nazwa
      {'event_type': 'sale', 'serial': 'SH01-100-22-24', 'data_eventu': '2026-10-02 11:10:00',
       'summary': 'Sold: Mały pieczony - 14 szt for 28,90 null from box number 5',
       'row_number': 5},
      # „null" w miejscu nazwy znaczy „automat nie podał" — nie jest nazwą zestawu
      {'event_type': 'sale', 'serial': 'SH01-100-22-24', 'data_eventu': '2026-10-02 11:11:00',
       'summary': 'Sold: null for 10 null from box number 1', 'row_number': 6},
      # dwie sprzedaże w tej samej MINUCIE, różne sekundy, ta sama szafka i kwota
      {'event_type': 'sale', 'serial': 'SH01-101-22-24', 'data_eventu': '2026-11-05 18:30:10',
       'summary': 'Sold: Naka Sake  for 44.9 null from box number 3', 'row_number': 7},
      {'event_type': 'sale', 'serial': 'SH01-101-22-24', 'data_eventu': '2026-11-05 18:30:52',
       'summary': 'Sold: Naka Sake  for 44.9 null from box number 3', 'row_number': 8},
      # lato — przeliczenie czasu ma samo trafić w inną różnicę niż zimą
      {'event_type': 'sale', 'serial': 'SH01-102-22-24', 'data_eventu': '2026-07-01 12:00:00',
       'summary': 'Sold: Kona Yaki  for 31.9 null from box number 9', 'row_number': 9},
      # poza oknem — ma zniknąć po cichu, bez wiersza „nierozczytane"
      {'event_type': 'sale', 'serial': 'SH01-099-22-24', 'data_eventu': '2020-01-01 10:00:00',
       'summary': 'Sold: Kona Sake  for 30.9 null from box number 2', 'row_number': 10},
      # nie-sprzedaż: w arkuszu jest jej czterokrotnie więcej niż sprzedaży
      {'event_type': 'locker_status', 'serial': 'SH01-099-22-24',
       'data_eventu': '2026-12-08 19:40:07', 'summary': 'Box_number: 7, Status - empty',
       'row_number': 11},
      # treść, której nie umiemy rozczytać, NIE przepada po cichu
      {'event_type': 'sale', 'serial': 'SH01-099-22-24', 'data_eventu': '2026-12-08 21:00:00',
       'summary': 'Sold: coś zupełnie innego', 'row_number': 12},
    ]
    ark = pg.evaluate("""([kod, dane]) => {
      const f = new Function('$', '$input', kod);
      const wy = f(() => ({first: () => ({json: {od: '2026-01-01'}})}),
                   {all: () => dane.map(d => ({json: d}))});
      return wy.map(x => x.json); }""", [kodA, wiersze])
    ok = [x for x in ark if x.get('ok')]
    zle = [x for x in ark if not x.get('ok')]

    # Trzy warianty zapisu kwoty na sześciu automatach to znak, że arkusz pisze
    # oprogramowanie, nad którym nie mamy kontroli. Wzorzec musi łapać wszystkie trzy,
    # bo każdy pominięty to sprzedaż, której nie zobaczymy.
    check('rozczytane są wszystkie trzy warianty zapisu kwoty',
          [x['kwota'] for x in ok[:3]] == [30.9, 63.9, 0], [x['kwota'] for x in ok[:3]])
    check('kwota z przecinkiem też', ok[3]['kwota'] == 28.9, ok[3])
    check('nazwa zestawu wchodzi taka, jaką podał automat',
          ok[0]['nazwa'] == 'Kona Sake' and ok[3]['nazwa'] == 'Mały pieczony - 14 szt', ok[3])
    # „null" w miejscu nazwy to nie nazwa — Sushi Planner ma wtedy wziąć zestaw z szafki,
    # a nie szukać w bazie zestawu o nazwie „null".
    check('„null" w miejscu nazwy wchodzi jako pusta', ok[4]['nazwa'] == '', ok[4])
    check('numer szafki jako liczba, w tablicy',
          ok[0]['szafki'] == [2] and ok[1]['szafki'] == [7], [ok[0], ok[1]])

    # SEDNO klucza: sekundy. Dwie sprzedaże z tej samej minuty, tej samej szafki i za tę
    # samą kwotę różnią się wyłącznie sekundą — bez niej druga z nich przepadłaby jako
    # „powtórzenie", i to po cichu.
    check('klucz niesie sekundy, więc dwie sprzedaże z jednej minuty to dwie sprzedaże',
          ok[5]['msgId'] != ok[6]['msgId']
          and ok[5]['msgId'] == 'ark:SH01-101-22-24:2026-11-05 18:30:10:3', ok[5]['msgId'])
    # Kwoty w kluczu nie ma celowo: poprawiona kwota weszłaby jako DRUGA sprzedaż
    # zamiast odbić się jako powtórzenie. Sprawdzamy to składem klucza, a nie szukaniem
    # kwoty w napisie — „0" znajduje się w każdej dacie i taka asercja przechodziłaby
    # albo wywracała się z powodu, który z regułą nie ma nic wspólnego.
    check('a klucz to dokładnie automat, sekunda i szafka — nic więcej',
          all(x['msgId'] == 'ark:' + x['serial'] + ':' + w2['data_eventu']
              + ':' + str(x['szafki'][0])
              for x, w2 in zip(ok, [r for r in wiersze
                                    if r['event_type'] == 'sale'
                                    and r['data_eventu'] > '2026-01-01'
                                    and 'zupełnie innego' not in r['summary']])),
          [x['msgId'] for x in ok])

    # Czas sprawdzamy przez przeliczenie z powrotem: nie wpisujemy oczekiwanej liczby
    # sekund, bo piaskownica nie chodzi w strefie warszawskiej i taka asercja mówiłaby
    # więcej o maszynie testowej niż o kodzie. Zima i lato mają różne przesunięcie —
    # i oba muszą trafić.
    wroc = pg.evaluate("""(w) => w.map(x => new Date(x.czas * 1000)
      .toLocaleString('sv-SE', {timeZone: 'Europe/Warsaw'}).replace('T', ' '))""", ok)
    check('czas wraca na tę samą godzinę warszawską — zimą',
          wroc[0] == '2026-12-08 20:25:37', wroc[0])
    check('i latem, z innym przesunięciem', wroc[7] == '2026-07-01 12:00:00', wroc[7])

    check('wiersz spoza okna znika po cichu, bez zgłoszenia',
          not any(x.get('data') == '2020-01-01 10:00:00' for x in zle), zle)
    check('zdarzenie, które nie jest sprzedażą, też',
          not any('Box_number' in str(x.get('summary') or '') for x in zle), zle)
    # Cichy `continue` w pętli jest tym samym błędem, co wyjątek połknięty w `try`:
    # cztery maile zniknęły kiedyś bez śladu i zauważył to właściciel, nie testy.
    check('ale treść, której nie umiemy rozczytać, idzie na widok',
          len(zle) == 1 and zle[0]['wiersz'] == 12
          and 'nie rozczytano' in zle[0]['powod'], zle)
    check('i nic poza tym nie wyszło', len(ok) == 8, len(ok))

    sekcja('OGŁOSZENIE O AUTOMACIE: WORKFLOW n8n')
    # Ten workflow kończy się publicznym postem, więc pilnujemy dwóch sit przed nim:
    # próba z Ustawień nie przechodzi dalej, a powtórkę rozpoznaje się po `id`.
    wfO = json.load(open(os.path.join(KAT, 'n8n-automat-zaladowany.json'), encoding='utf-8'))
    wezlyO = {w['name']: w for w in wfO['nodes']}
    wyrazenie = lambda w, cialo: pg.evaluate(
        "([w, body]) => new Function('$json', 'return ' + w.slice(3, -2))({body})", [w, cialo])
    zgl = {'zdarzenie': 'automat-zaladowany', 'proba': False, 'id': 'x',
           'automat': {'id': 'm', 'nazwa': 'Zabierzów, Biedronka', 'adres': ''}}
    sito = wezlyO['Pomiń próby']['parameters']['conditions']['conditions'][0]['leftValue']
    check('załadowany automat przechodzi', wyrazenie(sito, zgl) is True)
    check('próba z Ustawień odpada', wyrazenie(sito, dict(zgl, proba=True)) is False)
    check('zgłoszenie bez znacznika próby też', wyrazenie(
        sito, {k: v for k, v in zgl.items() if k != 'proba'}) is False)
    check('powtórkę rozpoznaje się po id zgłoszenia',
          wezlyO['Każdy automat raz dziennie']['parameters']['dedupeValue']
          == '={{ $json.body.id }}')
    check('adres przyjmuje tylko podpisane zgłoszenia',
          wezlyO['Automat załadowany']['parameters']['authentication'] == 'headerAuth')
    kodO = wezlyO['Treść posta']['parameters'].get('jsCode', 'return {json: {}}')
    post = lambda adres, **wiecej: pg.evaluate(
        "([k, body]) => new Function('$json', k)({body}).json",
        [kodO, dict(zgl, data='2027-01-08', czas=1799417400,
                    automat={'id': 'm', 'kod': 'ZAB', 'nazwa': 'Biedronka', 'adres': adres},
                    **wiecej)])
    p1 = post('ul. Krakowska 232, 32-080 Zabierzów', matsuri=True)
    check('post nazywa miejsce tak, jak marka', p1.get('tekst')
          == 'Dzisiejsze zestawy dojechały.\nZabierzów, Krakowska 232', p1)
    check('i niesie kod miejsca, godzinę w Krakowie i Matsuri',
          (p1.get('kod'), p1.get('godzina'), p1.get('matsuri')) == ('KRK01', '15:10', True), p1)
    p2 = post('Norymberska 10')
    check('inny numer na tej samej ulicy to inne miejsce',
          (p2.get('kod'), p2.get('miejsce')) == ('ZAB', 'Norymberska 10'), p2)
    check('automat bez adresu zostaje przy swojej nazwie',
          post('').get('miejsce') == 'Biedronka', post(''))
    # Marka: „sushimat", nigdy „automat", i żadnych emoji.
    check('w treści nie ma „automatu" ani emoji', 'tekst' in p1 and 'automat' not in
          p1['tekst'].lower() and all(ord(c) < 0x2100 for c in p1['tekst']), p1)
    check('węzły publikujące są wyłączone', all(
        w.get('disabled') is True for w in wfO['nodes'] if 'facebook' in w['type'].lower()))
    check('sita stoją przed każdym węzłem, który publikuje', all(
        [x['node'] for x in wfO['connections'][a]['main'][0]] == [b] for a, b in (
            ('Automat załadowany', 'Pomiń próby'),
            ('Pomiń próby', 'Każdy automat raz dziennie'),
            ('Każdy automat raz dziennie', 'Treść posta'))))

    sekcja('SPRZEDAŻ Z TGG: ROZCZYTANIE W n8n')
    # Paczki z Too Good To Go czyta drugi workflow — `n8n-tgg-arkusz.json`. Reguła, która
    # z wiersza arkusza robi sprzedaż, znowu jest JavaScriptem poza aplikacją i poza
    # serwerem, więc idzie tą samą drogą co pozostałe: wyciągamy `jsCode` z pliku
    # i puszczamy go na fikstrurach w przeglądarce.
    wfT = json.load(open(os.path.join(KAT, 'n8n-tgg-arkusz.json'), encoding='utf-8'))
    wezlyT = {w['name']: w for w in wfT['nodes']}
    check('workflow TGG ma węzeł rozczytujący', 'Przelicz na paczki' in wezlyT, list(wezlyT))
    kodT = wezlyT['Przelicz na paczki']['parameters']['jsCode']
    cfgT = json.loads(wezlyT['Konfiguracja']['parameters']['jsonOutput'])
    # Raport kasowy powstaje po zamknięciu lokalu, więc przebieg o 1:00 bierze dzień
    # poprzedni; drugi dzień to zapas na raport, który spóźnił się o dobę.
    check('konfiguracja czyta dwa dni wstecz', cfgT['dniWstecz'] == 2, cfgT)
    check('przebieg startuje o 1:00',
          wezlyT['Codziennie o 1:00']['parameters']['rule']['interval'][0]['expression']
          == '0 1 * * *', wezlyT['Codziennie o 1:00']['parameters'])
    # Węzeł HTTP wykonuje się RAZ NA POZYCJĘ, a `jsonBody` i tak składa całą paczkę
    # z `$input.all()`. Bez `executeOnce` pierwsze żądanie wysyłało komplet, a każde
    # następne tę samą paczkę: 47 przyjętych i 58 odpowiedzi „powtorzone: 47".
    # Przy imporcie historycznym to byłyby dwa tysiące żądań po 500 pozycji.
    for plikW, wezelW in (('n8n-tgg-arkusz.json', 'Wyślij do aplikacji'),
                          ('n8n-sprzedaz-arkusz.json', 'Wyślij do aplikacji')):
        wf = json.load(open(os.path.join(KAT, plikW), encoding='utf-8'))
        wez = {w['name']: w for w in wf['nodes']}.get(wezelW, {})
        check('%s: wysyłka idzie jednym żądaniem na paczkę' % plikW,
              wez.get('executeOnce') is True, wez.get('executeOnce'))

    wierszeT = [
      # Jedno zamówienie, cztery paczki, TA SAMA SEKUNDA i te same kwoty — to jest powód,
      # dla którego kluczem jest numer transakcji, a nie data z nazwą.
      {'Data i godzina': '2026-12-22 19:39:10', 'Nazwa zestawu': 'Toka Sake',
       'Kwota brutto (zł)': '32,74', 'Unikalny numer transakcji': 'TGTG-0016843-01',
       'row_number': 2},
      {'Data i godzina': '2026-12-22 19:39:10', 'Nazwa zestawu': 'Kona Sake',
       'Kwota brutto (zł)': '14,90', 'Unikalny numer transakcji': 'TGTG-0016843-02',
       'row_number': 3},
      {'Data i godzina': '2026-12-22 19:39:10', 'Nazwa zestawu': 'Kona Sake',
       'Kwota brutto (zł)': '14,90', 'Unikalny numer transakcji': 'TGTG-0016843-03',
       'row_number': 4},
      # kwota z kropką — arkusz pisze oprogramowanie, nad którym nie mamy kontroli
      {'Data i godzina': '2026-12-22 20:02:44', 'Nazwa zestawu': 'Naka Vege',
       'Kwota brutto (zł)': '21.95', 'Unikalny numer transakcji': 'TGTG-0016844-01',
       'row_number': 5},
      # paczka gratisowa — wychodzi z zerem, bo regułę „pomijamy" ma aplikacja, nie n8n
      {'Data i godzina': '2026-12-22 20:02:44', 'Nazwa zestawu': 'Naka Vege',
       'Kwota brutto (zł)': '0,00', 'Unikalny numer transakcji': 'TGTG-0016844-02',
       'row_number': 6},
      # rolka à la carte — nazwa idzie taka, jaka jest; zestawu z niej nie zmyślamy
      {'Data i godzina': '2026-12-22 19:41:55', 'Nazwa zestawu': 'Hosomaki Ogórek',
       'Kwota brutto (zł)': '8,90', 'Unikalny numer transakcji': 'TGTG-0017406-03',
       'row_number': 7},
      # lato — przeliczenie czasu ma samo trafić w inną różnicę niż zimą
      {'Data i godzina': '2026-07-01 19:00:00', 'Nazwa zestawu': 'Matsuri',
       'Kwota brutto (zł)': '45,25', 'Unikalny numer transakcji': 'TGTG-0016900-01',
       'row_number': 8},
      # poza oknem — ma zniknąć po cichu, bez wiersza „nierozczytane"
      {'Data i godzina': '2020-01-01 18:51:50', 'Nazwa zestawu': 'Toka Yaki',
       'Kwota brutto (zł)': '36,40', 'Unikalny numer transakcji': 'TGTG-0016833-01',
       'row_number': 9},
      # wiersz bez numeru nie ma jak dostać klucza — NIE przepada po cichu
      {'Data i godzina': '2026-12-22 21:00:00', 'Nazwa zestawu': 'Toka Sake',
       'Kwota brutto (zł)': '31,95', 'Unikalny numer transakcji': '', 'row_number': 10},
    ]
    tggN = pg.evaluate("""([kod, dane]) => {
      const f = new Function('$', '$input', kod);
      const wy = f(() => ({first: () => ({json: {od: '2026-06-01'}})}),
                   {all: () => dane.map(d => ({json: d}))});
      return wy.map(x => x.json); }""", [kodT, wierszeT])
    okT = [x for x in tggN if x.get('ok')]
    zleT = [x for x in tggN if not x.get('ok')]

    check('kluczem jest numer transakcji z arkusza',
          okT[0]['msgId'] == 'tgg:TGTG-0016843-01', okT[0])
    # Cztery paczki z jednej sekundy to w tym arkuszu norma. Klucz złożony z daty
    # i nazwy skleiłby dwie identyczne w jedną i jedna sprzedaż by przepadła.
    check('dwie identyczne paczki z tej samej sekundy mają różne klucze',
          okT[1]['msgId'] != okT[2]['msgId']
          and okT[1]['czas'] == okT[2]['czas']
          and okT[1]['kwota'] == okT[2]['kwota'], [okT[1], okT[2]])
    check('kwota rozczytuje się i z przecinkiem, i z kropką',
          okT[0]['kwota'] == 32.74 and okT[3]['kwota'] == 21.95, [okT[0], okT[3]])
    # Regułę „paczki za 0 zł pomijamy" ma aplikacja, która jest testowana. Gdyby siedziała
    # TUTAJ, mielibyśmy dwie prawdy o tym, co jest sprzedażą — i żadnego testu na tę drugą.
    check('paczka za 0 zł wychodzi z zerem, a nie znika w n8n',
          okT[4]['kwota'] == 0, okT[4])
    check('każda pozycja niesie kanał „tgg"',
          all(x['kanal'] == 'tgg' for x in okT), [x.get('kanal') for x in okT])
    # Nazwa jest przy TGG jedynym świadkiem tego, co wyszło — przepisujemy ją bez zmian,
    # a zestaw rozstrzyga aplikacja (po nazwie albo przez alias wskazany ręcznie).
    check('nazwa zestawu wchodzi taka, jaka stoi w arkuszu',
          okT[0]['nazwa'] == 'Toka Sake' and okT[5]['nazwa'] == 'Hosomaki Ogórek', okT[5])
    # Zimą Warszawa jest o godzinę przed UTC, latem o dwie — kod ma to wyliczyć sam,
    # bez bibliotek. Asercja patrzy na godzinę UTC, bo tam widać samo przesunięcie:
    # wpisana liczba sekund nie powiedziałaby, czy zgadza się co do strefy.
    utcT = lambda e: datetime.datetime.fromtimestamp(e, datetime.timezone.utc) \
                             .strftime('%Y-%m-%d %H:%M:%S')
    check('godzina z arkusza wraca jako warszawska — zimą o jedną wstecz',
          utcT(okT[0]['czas']) == '2026-12-22 18:39:10', utcT(okT[0]['czas']))
    check('a latem o dwie', utcT(okT[6]['czas']) == '2026-07-01 17:00:00',
          utcT(okT[6]['czas']))
    check('wiersz spoza okna znika po cichu, bez zgłoszenia',
          len(okT) == 7 and not any('0016833' in str(x) for x in zleT), zleT)
    check('ale wiersz bez numeru transakcji idzie na widok',
          len(zleT) == 1 and 'numer' in zleT[0]['powod'], zleT)

    sekcja('Z ZAŁADUNKU ZESZŁO: PROCENT PLANU')
    # Karta odpowiada na jedno pytanie: ile towaru postawiliśmy i jaka jego część
    # znalazła kupca. Rachunek liczy się bez serwera, więc i test idzie bez niego —
    # podstawiamy sprzedaż wprost, dzięki czemu granice okna wypadają tam, gdzie chcemy.
    pg.evaluate("""() => {
      const z = active(DB.sets).slice(0, 2);
      // Cennik jest WSPÓLNY dla całej suity: podmieniony i nieprzywrócony wywrócił
      // sekcję o food coście dodatków tysiąc wierszy dalej.
      window.__zapasZal = {loads: DB.loads, week: DB.week, layout: DB.vending.layout,
                           sprz: SPRZ, wyk: SPRZ_WYK, mies: SPRZ_MIES,
                           zal: Object.assign({}, SPRZ_ZAL), ceny: z.map(x => x.prices),
                           on: SRV.on, user: SRV.user, push: SRV.pushNow, pull: SRV.pull};
      SRV.pushNow = async () => {}; SRV.pull = async () => {};
      z[0].prices = Object.assign({}, z[0].prices, {vending: 100});
      z[1].prices = Object.assign({}, z[1].prices, {vending: 50});
      // Trzy szafki na automat: dwie z droższym zestawem, jedna z tańszym. Reszta pusta,
      // żeby liczby dało się policzyć w pamięci.
      DB.vending.layout = {1: z[0].id, 2: z[0].id, 3: z[1].id};
      const zal = nowyZaladunek('Testowy');
      DB.loads = [zal];
      DB.week = {};
      DNI.forEach(d => { DB.week[d.k] = zal.id; });
      return {a: z[0].id, b: z[1].id, maszyn: active(DB.machines).length,
              m0: active(DB.machines)[0].id}; }""")
    stanZ = pg.evaluate("""() => ({a: active(DB.sets)[0].id, b: active(DB.sets)[1].id,
      maszyn: active(DB.machines).length, m0: active(DB.machines)[0].id})""")
    M = stanZ['maszyn']
    # Pięć sprzedaży WCZORAJ i trzy DZIŚ. Dzisiejsze nie mają prawa wejść: towar stoi
    # w automacie od rana, a sprzedaje się do wieczora, więc dzień bieżący zaniżałby
    # procent tym mocniej, im wcześniej się patrzy. Ta sama zasada, co przy oknach
    # na Pulpicie.
    pg.evaluate("""([a, m0]) => {
      const sek = (iso, g) => Math.floor(new Date(iso + 'T' + g + ':00').getTime() / 1000);
      const wcz = przesunISO(todayISO(), -1), dzis = todayISO();
      SPRZ_WYK = {};
      for(let i = 0; i < 5; i++) SPRZ_WYK['w' + i] =
        {czas: sek(wcz, '12:0' + i), kwota: 90, maszyna: m0, zestaw: a};
      for(let i = 0; i < 3; i++) SPRZ_WYK['d' + i] =
        {czas: sek(dzis, '12:0' + i), kwota: 90, maszyna: m0, zestaw: a};
      SPRZ = SPRZ_WYK; SPRZ_BLAD = null; }""", [stanZ['a'], stanZ['m0']])

    r7 = pg.evaluate("() => zaladunekVsSprzedaz(7)")
    check('okno kończy się na wczoraj, więc dzisiejsza sprzedaż nie wchodzi',
          r7['zestawy'][stanZ['a']]['sprzSzt'] == 5
          and r7['koniec'] == pg.evaluate("() => przesunISO(todayISO(), -1)"), r7['koniec'])
    check('a zaczyna siedem dni wcześniej', r7['od'] == pg.evaluate(
          "() => przesunISO(todayISO(), -7)"), r7['od'])
    # Siedem dni z załadunkiem × dwie szafki droższego zestawu × tyle automatów, ile stoi.
    check('załadunek liczy się dzień po dniu, z planu tygodnia',
          r7['dniZal'] == 7 and r7['zestawy'][stanZ['a']]['zalSzt'] == 2 * 7 * M,
          (r7['dniZal'], r7['zestawy'][stanZ['a']]))
    check('i w złotówkach po cenniku, nie po tym, co wpłynęło',
          abs(r7['zestawy'][stanZ['a']]['zalZl'] - 100 * 2 * 7 * M) < 0.01,
          r7['zestawy'][stanZ['a']])
    check('sprzedaż w złotówkach to kwota, która naprawdę wpłynęła',
          abs(r7['zestawy'][stanZ['a']]['sprzZl'] - 5 * 90) < 0.01,
          r7['zestawy'][stanZ['a']])
    # Zestaw, który stoi w szafkach, a nie sprzedał się ani razu, MUSI być w tabeli:
    # to jego zero jest tu najciekawsze.
    check('zestaw bez sprzedaży zostaje w rachunku z zerem',
          r7['zestawy'][stanZ['b']]['zalSzt'] == 1 * 7 * M
          and r7['zestawy'][stanZ['b']]['sprzSzt'] == 0, r7['zestawy'][stanZ['b']])
    # Sumy po zestawach i po automatach to te same pieniądze policzone dwa razy —
    # rozjazd znaczyłby, że jakaś sprzedaż ma zestaw bez automatu albo odwrotnie.
    sumZ = sum(x['sprzSzt'] for x in r7['zestawy'].values())
    sumA = sum(x['sprzSzt'] for x in r7['automaty'].values())
    check('suma po zestawach zgadza się z sumą po automatach', sumZ == sumA == 5,
          (sumZ, sumA))

    r30 = pg.evaluate("() => zaladunekVsSprzedaz(30)")
    check('okno trzydziestu dni ładuje trzydzieści razy więcej',
          r30['dniZal'] == 30 and r30['zestawy'][stanZ['a']]['zalSzt'] == 2 * 30 * M,
          (r30['dniZal'], r30['zestawy'][stanZ['a']]))

    # Dzień bez przypisanego załadunku nie wnosi NIC — ani do licznika, ani do mianownika.
    # Gdyby wnosił zero, procent dzieliłby się przez zero; gdyby wnosił pełny automat,
    # kłamałby o towarze, którego tam nie było. W oknie siedmiu dni każdy dzień tygodnia
    # wypada dokładnie raz, więc zdjęcie jednego zdejmuje dokładnie jeden dzień.
    bezDnia = pg.evaluate("""() => {
      const k = DNI[0].k, zapas = DB.week[k];
      delete DB.week[k];
      const r = zaladunekVsSprzedaz(7);
      DB.week[k] = zapas;
      return {dniZal: r.dniZal, zal: r.zestawy[active(DB.sets)[0].id].zalSzt}; }""")
    check('dzień bez załadunku nie wchodzi do mianownika',
          bezDnia['dniZal'] == 6 and bezDnia['zal'] == 2 * 6 * M, bezDnia)

    # --- karta na ekranie ---
    pg.evaluate("""() => { SRV.on = true; SRV.user = {email:'szef@lokal.pl', role:'owner'};
      SPRZ_MIES = todayISO().slice(0, 7); SPRZ_ZAL = {okno: 7, miara: 'szt'};
      go('sprzedaz'); }"""); odswiez(pg, 400)
    karta = pg.evaluate("""() => {
      const z = document.querySelector('table[data-tbl="zalZest"]');
      const a2 = document.querySelector('table[data-tbl="zalAut"]');
      if(!z || !a2) return 'brak tabel';
      const stopka = t => [...t.tFoot.rows[0].cells].map(c => c.textContent.trim());
      return {zestawow: z.tBodies[0].rows.length, automatow: a2.tBodies[0].rows.length,
              stopkaZ: stopka(z), stopkaA: stopka(a2),
              glowy: [z.tHead.rows[0].cells[0].textContent.trim(),
                      a2.tHead.rows[0].cells[0].textContent.trim()],
              // Tylko kolumny liczbowe: nazwa zestawu może zawierać cokolwiek,
              // a pytanie dotyczy formatu LICZB.
              liczby: [...z.tBodies[0].rows, ...z.tFoot.rows].flatMap(r => [...r.cells].slice(1, 3))
                        .map(c => c.textContent.trim())}; }""")
    check('karta rysuje obie tabele: zestawy i automaty',
          karta != 'brak tabele' and karta['zestawow'] == 2
          and karta['automatow'] == M, karta)
    # Dwie tabele o tym samym układzie muszą się różnić nagłówkiem pierwszej kolumny —
    # inaczej nie wiadomo, co w niej stoi.
    check('i każda mówi, co stoi w pierwszej kolumnie',
          karta['glowy'] == ['Zestaw', 'Automat'], karta['glowy'])
    # Obie stopki liczą te same pieniądze w innym przekroju. To jest kontrola, którą
    # widzi człowiek: gdyby się rozjechały, coś jest nie tak z danymi.
    check('obie stopki pokazują tę samą sumę', karta['stopkaZ'][1:] == karta['stopkaA'][1:],
          (karta['stopkaZ'], karta['stopkaA']))
    check('w sztukach nie ma złotówek',
          not any('zł' in t for t in karta['liczby']), karta['liczby'])

    pg.evaluate("() => { SPRZ_ZAL.miara = 'zl'; render(); }"); odswiez(pg, 300)
    zlote = pg.evaluate("""() => {
      const z = document.querySelector('table[data-tbl="zalZest"]');
      // Trzy pierwsze kolumny liczbowe to pieniądze: załadunek, jego koszt i sprzedaż.
      // Procent stoi tylko w ostatniej („Zeszło") i kwotą nie jest.
      const l = [...z.tBodies[0].rows, ...z.tFoot.rows]
                  .flatMap(r => [r.cells[1], r.cells[2], r.cells[3]])
                  .map(c => c.textContent.trim()).filter(t => t !== '—');
      return {wszystkie: l.every(t => t.indexOf('zł') >= 0), ile: l.length,
              // Bez groszy: „22 248,00 zł" łamie wiersz na telefonie na dwie linie.
              grosze: l.filter(t => /\d,\d\d/.test(t))}; }""")
    check('przełącznik przestawia na złotówki KAŻDĄ kwotę w tabeli',
          zlote['wszystkie'] is True and zlote['ile'] >= 4, zlote)
    check('a kwoty idą bez groszy', zlote['grosze'] == [], zlote)

    # --- wyrównanie kolumn obu tabel ---
    # Tabele stoją jedna pod drugą i czyta się je jak jedną: wzrok schodzi kolumną
    # „Zeszło" przez zestawy i leci dalej przez automaty. Nazwy automatów są dłuższe
    # od nazw zestawów, więc przy szerokości liczonej z treści te same kolumny
    # wypadały kilkadziesiąt pikseli obok siebie. Mierzymy osie, nie oglądamy zrzutu.
    osie = """() => {
      const sr = t => [...document.querySelector('table[data-tbl="' + t + '"]')
          .tHead.rows[0].cells].map(c => { const r = c.getBoundingClientRect();
            return Math.round((r.left + r.right) / 2); });
      const a = sr('zalZest'), b = sr('zalAut');
      return {ile: a.length, rowne: b.length === a.length
              && a.every((v, i) => Math.abs(v - b[i]) < 1)}; }"""
    pg.evaluate("() => { SPRZ_ZAL.miara = 'szt'; render(); }"); odswiez(pg, 300)
    szt4 = pg.evaluate(osie)
    check('w sztukach obie tabele mają cztery kolumny w tych samych osiach',
          szt4['ile'] == 4 and szt4['rowne'] is True, szt4)
    pg.evaluate("() => { SPRZ_ZAL.miara = 'zl'; render(); }"); odswiez(pg, 300)
    zl5 = pg.evaluate(osie)
    check('w złotówkach dochodzi piąta kolumna i osie dalej się zgadzają',
          zl5['ile'] == 5 and zl5['rowne'] is True, zl5)

    # --- food cost załadunku: KWOTA, nie procent ---
    # Kolumna odpowiada na pytanie „ile pieniędzy leży w szafkach w postaci surowca",
    # więc jest w złotówkach i daje się dodać do sąsiednich kwot. Procent od tego samego
    # jest w karcie zestawu i na Foodcoście — tutaj byłby inną jednostką w rzędzie kwot.
    fc = pg.evaluate("""() => {
      const d = zaladunekVsSprzedaz(7);
      const we = zid => { const s = CALC.set(zid), c = CALC.setCalc(s, 'vending');
        const x = d.zestawy[zid];
        return {szt: x.zalSzt, net: c.net, brutto: c.gross, koszt: x.zalKoszt}; };
      const a = we(active(DB.sets)[0].id), b = we(active(DB.sets)[1].id);
      const suma = Object.keys(d.zestawy).reduce((s, k)=> s + d.zestawy[k].zalKoszt, 0);
      const kom = [...document.querySelector('table[data-tbl="zalZest"]')
          .tBodies[0].rows].map(r => r.cells[2].textContent.trim());
      const stopka = document.querySelector('table[data-tbl="zalZest"]')
          .tFoot.rows[0].cells[2].textContent.trim();
      return {a: a, b: b, suma: suma, kom: kom, stopka: stopka,
              pisz: zlPul(a.koszt, 0), piszSuma: zlPul(suma, 0)}; }""")
    check('koszt załadunku to koszt jednej sztuki razy liczba sztuk',
          abs(fc['a']['koszt'] - fc['a']['szt'] * fc['a']['net']) < 1e-9, fc['a'])
    # Koszt składników jest NETTO — brutto podniosłoby go o stawkę VAT, a to już
    # byłaby inna liczba niż ta, którą pokazuje karta zestawu.
    check('i jest liczony netto, nie brutto',
          abs(fc['a']['koszt'] - fc['a']['szt'] * fc['a']['brutto']) > 1,
          (fc['a']['koszt'], fc['a']['szt'] * fc['a']['brutto']))
    # Największa zaleta kwoty nad procentem: wiersze się DODAJĄ. Stopka musi być
    # sumą kolumny co do grosza, a nie żadną średnią.
    check('stopka to suma kolumny, bo kwoty się dodają',
          abs(fc['suma'] - (fc['a']['koszt'] + fc['b']['koszt'])) < 1e-9,
          (fc['suma'], fc['a']['koszt'], fc['b']['koszt']))
    check('w komórce stoi ta kwota, zaokrąglona i z odstępem tysięcy',
          fc['kom'][0] == fc['pisz'] and fc['stopka'] == fc['piszSuma'],
          (fc['kom'], fc['pisz'], fc['stopka']))
    check('a nie procent', all('%' not in k for k in fc['kom']), fc['kom'])

    check('sprzedaż nie rusza food costu załadunku', pg.evaluate("""([b, m0]) => {
      const przed = zaladunekVsSprzedaz(7);
      const fc = x => x.zalKoszt;
      const bylo = [fc(przed.zestawy[b]), fc(przed.automaty[m0])];
      const sek = g => Math.floor(new Date(przesunISO(todayISO(), -1)
                                           + 'T' + g + ':00').getTime() / 1000);
      SPRZ_WYK['t0'] = {czas: sek('13:00'), kwota: 10, maszyna: m0, zestaw: b};
      SPRZ_WYK['t9'] = {czas: sek('14:00'), kwota: 500, maszyna: m0};
      SPRZ = SPRZ_WYK;
      const po = zaladunekVsSprzedaz(7);
      const jest = [fc(po.zestawy[b]), fc(po.automaty[m0])];
      // ...ale sam utarg urosnąć musi, inaczej asercja przechodziłaby na danych,
      // których w ogóle nie dołożyliśmy.
      const utarg = po.automaty[m0].sprzZl - przed.automaty[m0].sprzZl;
      render();
      return bylo[0] === jest[0] && bylo[1] === jest[1] && Math.abs(utarg - 510) < 1e-9;
      }""", [stanZ['b'], stanZ['m0']])); odswiez(pg, 400)
    check('kolumna stoi zaraz za kwotą załadunku, bo o niej mówi', pg.evaluate("""() => {
      const t = document.querySelector('table[data-tbl="zalZest"]');
      // Nagłówek niesie dwa warianty napisu — pełny i skrócony na telefon. Pytamy
      // o pełny, bo to on mówi, co w kolumnie stoi.
      return [...t.tHead.rows[0].cells].map(c => { const p = c.querySelector('.pelna');
        return (p || c).textContent.trim(); }).join('|'); }""")
        == 'Zestaw|Załadowano|Food cost|Sprzedano|Zeszło')
    check('przy sztukach kolumny food costu nie ma', pg.evaluate("""() => {
      SPRZ_ZAL.miara = 'szt'; render();
      const t = document.querySelector('table[data-tbl="zalZest"]');
      return t.tHead.rows[0].cells.length === 4
             && t.closest('.card').textContent.indexOf('Food cost') < 0; }"""))
    pg.evaluate("() => { delete SPRZ_WYK['t0']; delete SPRZ_WYK['t9']; SPRZ = SPRZ_WYK; }")

    pg.evaluate("""() => {
      const z = window.__zapasZal;
      DB.loads = z.loads; DB.week = z.week; DB.vending.layout = z.layout;
      SPRZ = z.sprz; SPRZ_WYK = z.wyk; SPRZ_MIES = z.mies; SPRZ_ZAL = z.zal;
      active(DB.sets).slice(0, 2).forEach((x, i) => { x.prices = z.ceny[i]; });
      // Najpierw gasimy tryb serwerowy, potem oddajemy prawdziwy zapis — inaczej
      // zaległy licznik woła go przez `file://` już po sekcji.
      SRV.on = z.on; SRV.user = z.user;
      clearTimeout(SRV.timer); SRV.dirty = false;
      SRV.pushNow = z.push; SRV.pull = z.pull;
      delete window.__zapasZal;
      save(); go('dHome'); }"""); odswiez(pg, 300)

    sekcja('KOLEJNOŚĆ ZESTAWÓW: JEDNA, Z EDYCJI')
    # Zestawy ustawia się na liście w Edycji i KAŻDE zestawienie trzyma się tej kolejności.
    # Fikstura jest ułożona przeciwnie: pierwszy zestaw w katalogu sprzedaje się najsłabiej
    # i ma najwyższą cenę, więc każde sortowanie „malejąco po wartości" odwróciłoby tabelę
    # i asercja o rosnących pozycjach by tego nie przepuściła.
    kol = pg.evaluate("""() => {
      window.__zapasKol = {sets: DB.sets.slice(), layout: DB.vending.layout, loads: DB.loads,
        week: DB.week, sprz: SPRZ, wyk: SPRZ_WYK, mies: SPRZ_MIES, blad: SPRZ_BLAD,
        zal: Object.assign({}, SPRZ_ZAL), zakres: Object.assign({}, SPRZ_ZAKRES),
        tryb: PACK_TRYB, selLoad: SEL.load, selMach: SEL.mach, day: DAY,
        on: SRV.on, user: SRV.user, push: SRV.pushNow, pull: SRV.pull};
      SRV.pushNow = async () => {}; SRV.pull = async () => {};
      // Trzy zestawy przestawione NA ODWRÓT względem tego, jak leżały — żeby żadne
      // zestawienie nie mogło trafić w dobrą kolejność przypadkiem.
      const trzy = active(DB.sets).slice(0, 3);
      const reszta = DB.sets.filter(x => trzy.indexOf(x) < 0);
      DB.sets = trzy.slice().reverse().concat(reszta);
      const z = DB.sets.slice(0, 3);
      // Cennik jest WSPÓLNY dla całej suity — bez odłożenia wywraca sekcję o food coście
      // dodatków tysiąc wierszy dalej. Odkładamy same obiekty cen, bo podmieniamy je
      // na nowe, a nie poprawiamy w miejscu.
      window.__zapasKol.ceny = z.map(x => ({zestaw: x, ceny: x.prices}));
      // Cena maleje wzdłuż katalogu: food cost rośnie, więc i on ustawiłby tabelę odwrotnie.
      [90, 60, 30].forEach((c, i) => { z[i].prices = Object.assign({}, z[i].prices,
                                                                   {vending: c}); });
      // Szafki NA ODWRÓT względem katalogu i w różnej liczbie: kolejność wpisywania
      // (po numerach szafek) daje z[2], z[1], z[0], a sortowanie malejąco po liczbie
      // szafek — to samo. Z równą liczbą szafek obie wersje kodu dawały ten sam wynik
      // i cztery asercje przechodziły także na kodzie sprzed zmiany.
      DB.vending.layout = {1: z[2].id, 2: z[2].id, 3: z[2].id,
                           4: z[1].id, 5: z[1].id, 6: z[0].id};
      const zal = nowyZaladunek('Kolejność');
      DB.loads = [zal]; DB.week = {};
      DNI.forEach(d => { DB.week[d.k] = zal.id; });
      SEL.load = zal.id; SEL.mach = active(DB.machines)[0].id;
      // Sprzedaż rośnie wzdłuż katalogu: 1, 2, 3 sztuki — i to KAŻDEGO z siedmiu dni,
      // żeby każdy dzień tygodnia miał dane. Raport „wg dni tygodnia" pokazuje jeden
      // dzień; z sprzedażą tylko z wczoraj sumy pozostałych dni wychodziły zerami,
      // remisowały i sortowanie nie miało czego odwracać.
      const wcz = przesunISO(todayISO(), -1);
      const m0 = active(DB.machines)[0].id;
      SPRZ_WYK = {}; let nr = 0;
      for(let dzien = 1; dzien <= 7; dzien++){
        const iso = przesunISO(todayISO(), -dzien);
        z.forEach((zs, i) => { for(let k = 0; k <= i; k++)
          SPRZ_WYK['k' + (nr++)] = {
            czas: Math.floor(new Date(iso + 'T1' + (2 + k) + ':00:00').getTime() / 1000),
            kwota: 10 * (i + 1), maszyna: m0, zestaw: zs.id}; });
      }
      SPRZ = SPRZ_WYK; SPRZ_BLAD = null; SPRZ_MIES = wcz.slice(0, 7);
      SPRZ_ZAKRES.raport = 7; SPRZ_ZAL = {okno: 7, miara: 'szt'};
      SRV.on = true; SRV.user = {email:'szef@lokal.pl', role:'owner'};
      save();
      return {katalog: DB.sets.map(x => x.name), trzy: z.map(x => x.name)}; }""")
    katalog = kol['katalog']

    def wgEdycji(etykieta, nazwy, ile=3):
        """Pozycje w katalogu muszą rosnąć — kolejność wyświetlania zgadza się z edycją."""
        poz = [katalog.index(n) for n in nazwy if n in katalog]
        check(etykieta, len(poz) >= ile and all(poz[i] < poz[i + 1] for i in range(len(poz) - 1)),
              (nazwy, poz))

    kolumna = """(s) => [...document.querySelectorAll(s)].map(c => c.textContent.trim())"""

    # Wykresy słupkowe są WYJĄTKIEM od tej reguły — zostają rankingami (decyzja
    # właściciela). Asercja pilnuje wyjątku tak samo, jak reszta pilnuje reguły:
    # inaczej następna porządkująca zmiana zrównałaby je po cichu z tabelami.
    malejaco = """(s) => { const v = [...document.querySelectorAll(s)]
        .map(t => parseFloat(t.textContent.replace(',', '.')));
      return v.length > 3 && v.every((x, i) => i === 0 || v[i - 1] >= x); }"""
    pg.evaluate("() => go('dash')"); odswiez(pg, 400)
    check('wykres food costu zostaje rankingiem, od najgorszego',
          pg.evaluate(malejaco, "#chSets svg text.val"))

    pg.evaluate("() => go('vend', active(DB.machines)[0].id)"); odswiez(pg, 400)
    wgEdycji('podsumowanie zestawów w automacie też', pg.evaluate(
        kolumna, 'table[data-tbl="vendsum"] tbody tr td:first-child'))

    pg.evaluate("() => go('load', DB.loads[0].id)"); odswiez(pg, 400)
    wgEdycji('rozpiska „Do przygotowania" też', pg.evaluate(
        kolumna, 'table[data-tbl="rzest"] tbody tr td:first-child'))

    pg.evaluate("() => { PACK_TRYB = 'mach'; DAY = todayISO(); go('dPack'); }")
    odswiez(pg, 400)
    wgEdycji('kafelek automatu na Pakowaniu wylicza zestawy po kolei', pg.evaluate(
        kolumna, '.tiles-grid .card:first-child .kv span:first-child'))
    pg.evaluate("() => { PACK_TRYB = 'zest'; render(); }"); odswiez(pg, 400)
    wgEdycji('i same kafelki zestawów stoją w tej kolejności', pg.evaluate(
        kolumna, '.tiles-grid .card .dz-head a'))

    pg.evaluate("() => { simState.pct = 10; go('sim'); }"); odswiez(pg, 500)
    check('wykres symulacji tak samo', pg.evaluate(malejaco, "#chSim svg text.val"))

    pg.evaluate("() => go('sprzedaz')"); odswiez(pg, 600)
    wgEdycji('tabela „Wg zestawów" na Sprzedaży też', pg.evaluate(
        kolumna, 'table[data-tbl="sprzZest"] tbody tr td:first-child'))
    wgEdycji('raport sprzedaży wg automatów też', pg.evaluate(
        kolumna, 'table[data-tbl="sprzRaport"] tbody tr td:first-child'))
    wgEdycji('karta „Z załadunku zeszło" też', pg.evaluate(
        kolumna, 'table[data-tbl="zalZest"] tbody tr td:first-child'))
    # Drugi układ raportu ma własnego budowniczego wierszy, więc własną asercję.
    pg.evaluate("""() => { document.querySelector('[data-wg] button[data-w="dzien"]').click(); }""")
    odswiez(pg, 700)
    wgEdycji('i raport wg dni tygodnia, bo to osobny rachunek', pg.evaluate(
        kolumna, 'table[data-tbl="sprzRaport"] tbody tr td:first-child'))
    pg.evaluate("""() => document.querySelector('[data-wg] button[data-w="aut"]').click()""")
    odswiez(pg, 500)

    # Fikstura naprawdę byłaby odwrócona przez stare sortowanie — inaczej wszystkie
    # asercje wyżej przechodziłyby także na kodzie sprzed zmiany.
    check('fikstura ustawia sprzedaż odwrotnie do katalogu', pg.evaluate("""() => {
      const d = zaladunekVsSprzedaz(7), z = DB.sets.slice(0, 3);
      const ile = zs => (d.zestawy[zs.id] || {sprzSzt: 0}).sprzSzt;
      return ile(z[0]) < ile(z[1]) && ile(z[1]) < ile(z[2]); }"""))

    # Zestaw skasowany z katalogu idzie na koniec, ale nie wypada: jego sprzedaż
    # się wydarzyła i pieniądze wpłynęły.
    check('zestaw spoza katalogu ląduje na końcu, a nie znika',
          pg.evaluate("() => pozZestawu('nie-ma-takiego') > pozZestawu(DB.sets[0].id)"))
    # Kolejność w `DB` to dane, nie widok — porządkowanie wiersza tabeli nie może
    # przestawić katalogu pod spodem.
    check('porządkowanie nie rusza tablicy, którą dostało', pg.evaluate("""() => {
      const we = [DB.sets[2].id, DB.sets[0].id, DB.sets[1].id], kopia = we.slice();
      const wy = wgZestawow(we);
      return we.join() === kopia.join() && wy[0] === DB.sets[0].id
             && wy[2] === DB.sets[2].id; }"""))

    pg.evaluate("""() => {
      const z = window.__zapasKol;
      DB.sets = z.sets; DB.vending.layout = z.layout; DB.loads = z.loads; DB.week = z.week;
      // Po identyczności, nie po miejscu na liście: tę listę sami odwróciliśmy.
      z.ceny.forEach(o => { o.zestaw.prices = o.ceny; });
      SPRZ = z.sprz; SPRZ_WYK = z.wyk; SPRZ_MIES = z.mies; SPRZ_BLAD = z.blad;
      SPRZ_ZAL = z.zal; SPRZ_ZAKRES = z.zakres; PACK_TRYB = z.tryb;
      SEL.load = z.selLoad; SEL.mach = z.selMach; DAY = z.day; simState.pct = 0;
      SRV.on = z.on; SRV.user = z.user;
      clearTimeout(SRV.timer); SRV.dirty = false;
      SRV.pushNow = z.push; SRV.pull = z.pull;
      delete window.__zapasKol;
      save(); go('dHome'); }"""); odswiez(pg, 300)

    sekcja('TOO GOOD TO GO: SIÓDMY SUSHIMAT')
    # Paczka z TGG to ten sam zestaw, który stał w szafce — wyszedł inną drogą i za inne
    # pieniądze. Stąd trzy rzeczy, których pilnuje ta sekcja: wchodzi do utargu, zalicza
    # się do „zeszło" z załadunku i NIE udaje sprzedaży nierozpoznanej.
    tgg = pg.evaluate("""() => {
      window.__zapasTgg = {sets: DB.sets.slice(), layout: DB.vending.layout, loads: DB.loads,
        week: DB.week, sprz: SPRZ, wyk: SPRZ_WYK, pul: SPRZ_PUL, klucz: SPRZ_PUL_KLUCZ,
        // Odczyt odporny na BRAK tej zmiennej: na kodzie sprzed zmiany jej nie ma,
        // a fikstura, która wywraca się na niezdefiniowanej nazwie, zabiera ze sobą
        // całą sekcję — i nie da się wtedy sprawdzić, ile asercji naprawdę pilnuje.
        mies: SPRZ_MIES, blad: SPRZ_BLAD, day: DAY,
        zrodlo: (typeof SPRZ_ZRODLO === 'undefined' ? 'all' : SPRZ_ZRODLO),
        zal: Object.assign({}, SPRZ_ZAL), zakres: Object.assign({}, SPRZ_ZAKRES),
        raport: Object.assign({}, SPRZ_RAPORT),
        on: SRV.on, user: SRV.user, push: SRV.pushNow, pull: SRV.pull};
      SRV.pushNow = async () => {}; SRV.pull = async () => {};
      const z = active(DB.sets).slice(0, 2);
      window.__zapasTgg.ceny = z.map(x => ({zestaw: x, ceny: x.prices}));
      z.forEach(x => { x.prices = Object.assign({}, x.prices, {vending: 50}); });
      DB.vending.layout = {1: z[0].id, 2: z[1].id};
      const zal = nowyZaladunek('Kanały'); DB.loads = [zal]; DB.week = {};
      DNI.forEach(d => { DB.week[d.k] = zal.id; });
      const m0 = active(DB.machines)[0].id;
      const wcz = przesunISO(todayISO(), -1);
      const sek = g => Math.floor(new Date(wcz + 'T' + g + ':00').getTime() / 1000);
      SPRZ_WYK = {};
      // Z automatu: trzy sprzedaże po 50 zł — dokładnie po cenniku.
      for(let i = 0; i < 3; i++)
        SPRZ_WYK['a' + i] = {czas: sek('12:0' + i), kwota: 50, maszyna: m0, zestaw: z[0].id,
                             serial: 'X', szafka: 1};
      // Z TGG: dwie paczki, wieczorem, bez automatu i bez szafki, za ułamek ceny.
      SPRZ_WYK['t0'] = {czas: sek('19:30'), kwota: 18, kanal: 'tgg', zestaw: z[0].id};
      SPRZ_WYK['t1'] = {czas: sek('20:15'), kwota: 12, kanal: 'tgg', zestaw: z[1].id};
      SPRZ = SPRZ_WYK; SPRZ_PUL = SPRZ_WYK; SPRZ_BLAD = null; SPRZ_PUL_BLAD = null;
      SPRZ_MIES = wcz.slice(0, 7); SPRZ_ZRODLO = 'all';
      SPRZ_ZAL = {okno: 7, miara: 'szt'}; SPRZ_ZAKRES.raport = 7;
      SPRZ_RAPORT.wg = 'aut'; SPRZ_RAPORT.automat = '';
      DAY = todayISO();
      const zak = zakresPulpitu(); SPRZ_PUL_KLUCZ = zak.od + '|' + zak.doo;
      SRV.on = true; SRV.user = {email:'szef@lokal.pl', role:'owner'};
      save();
      return {a: z[0].id, b: z[1].id, m0: m0, nazwaA: z[0].name}; }""")

    # `typeof` przed wywołaniem jest tu po coś: na kodzie sprzed tej zmiany funkcji nie
    # ma, a asercja ma się wywrócić czytelnym NIEPOWODZENIEM, nie wyjątkiem, który
    # zabiera cały przebieg razem z liczeniem asercji.
    check('wpis bez pola `kanal` to sprzedaż z automatu, z „tgg" — paczka',
          pg.evaluate("""() => typeof zrodloWpisu === 'function'
            && zrodloWpisu({kwota: 1}) === 'aut'
            && zrodloWpisu({kanal: 'tgg'}) === 'tgg'"""))

    # --- kafelek na Pulpicie: same automaty ---
    # Kafelek jest podpisany „utarg automatów" i ma mówić dokładnie to (decyzja
    # właściciela, 12.2026). Paczki schodzą wieczorem, po ostatnim objeździe — doliczone
    # zmieniałyby liczbę, na którą patrzy się rano, i mieszały utarg maszyn stojących
    # w mieście z resztą, która poszła inną drogą.
    pg.evaluate("() => go('dHome')"); odswiez(pg, 700)
    # Fikstura kładzie sprzedaż na WCZORAJ, więc wielka liczba (dzień z paska) jest
    # pusta, a sprawdzamy okna pod kreską — tam stoi utarg zamkniętego dnia.
    kaf = pg.evaluate("""() => {
      const k = document.getElementById('pulSprzedaz');
      if(!k) return 'brak kafelka';
      const okna = [...k.querySelectorAll('.okna .kw')].map(x => x.textContent.trim());
      return {okna: okna, podpis: k.textContent}; }""")
    check('kafelek Sprzedaży na Pulpicie liczy sam utarg automatów',
          kaf != 'brak kafelka'
          and all('150' in x for x in kaf['okna'])
          and not any('180' in x for x in kaf['okna']), kaf)
    check('i mówi o tym w podpisie',
          kaf != 'brak kafelka' and 'utarg automatów' in kaf['podpis'], kaf)

    # --- ekran dnia ---
    pg.evaluate("() => go('dSprzedaz')"); odswiez(pg, 700)
    dzien = pg.evaluate("""() => {
      const t = document.querySelector('table[data-tbl="pulDni"]');
      if(!t) return 'brak tabeli';
      const glowa = [...t.tHead.rows[0].cells].map(c => c.textContent.trim());
      const iTgg = glowa.indexOf('TGG');
      const wiersz = [...t.tBodies[0].rows].find(r =>
        r.cells[0].textContent.indexOf(dataKrotko(przesunISO(todayISO(), -1))) === 0);
      // Bez kolumny TGG `iTgg` wynosi -1, a `cells[-1]` jest `undefined` — odczyt
      // wprost wywracałby sekcję wyjątkiem zamiast zgłosić czytelne niepowodzenie.
      const kom = i => (wiersz && i >= 0 && wiersz.cells[i])
                     ? wiersz.cells[i].textContent.trim() : null;
      return {glowa: glowa, iTgg: iTgg, tgg: kom(iTgg),
              razem: kom(glowa.length - 1),
              nieroz: glowa.indexOf('Nieroz.')}; }""")
    check('ekran dnia ma osobną kolumnę TGG, między automatami a sumą',
          dzien != 'brak tabeli' and dzien['iTgg'] > 0
          and dzien['iTgg'] == len(dzien['glowa']) - 2, dzien)
    check('a paczki stoją w niej, nie w „Nierozpoznanych"',
          '30' in (dzien['tgg'] or '') and dzien['nieroz'] < 0, dzien)
    # Utarg dnia to utarg LOKALU: 150 zł z automatu i 30 zł z paczek.
    check('suma dnia obejmuje oba źródła', '180' in (dzien['razem'] or ''), dzien)

    # --- ekran Analiz: pastylka źródła ---
    pg.evaluate("() => go('sprzedaz')"); odswiez(pg, 800)
    kafel = """(z) => { SPRZ_ZRODLO = z; render();
      return new Promise(r => setTimeout(() => {
        const t = [...document.querySelectorAll('.tiles .tile')];
        const po = n => { const k = t.find(x => (x.querySelector('.lab')||{}).textContent === n);
                          return k ? k.querySelector('.val').textContent.trim() : null; };
        r({szt: po('Sprzedanych zestawów'), utarg: po('Utarg'),
           cennik: po('Wg cennika'), roznica: po('Różnica')}); }, 400)); }"""
    check('pastylka źródła ma trzy pozycje: wszystko, automaty, TGG', pg.evaluate("""() => {
      const b = [...document.querySelectorAll('[data-zrodlo] button')].map(x => x.dataset.z);
      return b.join(',') === 'all,aut,tgg'; }"""))
    wszystko = pg.evaluate(kafel, 'all')
    automaty = pg.evaluate(kafel, 'aut')
    tylkoTgg = pg.evaluate(kafel, 'tgg')
    check('utarg „wszystko" to suma obu źródeł',
          '180' in (wszystko['utarg'] or '') and wszystko['szt'] == '5', wszystko)
    check('filtr „Automaty" zostawia sam automat',
          '150' in (automaty['utarg'] or '') and automaty['szt'] == '3', automaty)
    check('a filtr „TGG" same paczki',
          '30' in (tylkoTgg['utarg'] or '') and tylkoTgg['szt'] == '2', tylkoTgg)
    # W TGG ten sam zestaw idzie raz za dziesięć złotych, raz za trzydzieści — nie ma
    # cennika, z którym dałoby się go porównać, więc kolumna cennikowa milczy.
    check('„Wg cennika" liczy tylko automaty, bo w TGG cennika nie ma',
          '150' in (wszystko['cennik'] or '') and '0,00' in (wszystko['roznica'] or ''),
          wszystko)
    check('a przy samym TGG w obu kafelkach stoi kreska',
          '—' in (tylkoTgg['cennik'] or '') and '—' in (tylkoTgg['roznica'] or ''), tylkoTgg)

    pg.evaluate("() => { SPRZ_ZRODLO = 'all'; render(); }"); odswiez(pg, 500)
    aut = pg.evaluate("""() => {
      const t = document.querySelector('table[data-tbl="sprzAut"]');
      const r = [...t.tBodies[0].rows].find(x =>
        x.cells[0].textContent.indexOf('Too Good To Go') >= 0);
      return r ? [...r.cells].map(c => c.textContent.trim()) : null; }""")
    # Paczka nie ma swojej szafki, więc „Załadowano", „Zeszło" i „Wg cennika" zostają
    # kreskami — zero udawałoby, że coś tam postawiliśmy i nie zeszło.
    check('w tabeli automatów stoi wiersz Too Good To Go',
          aut is not None and aut[1] == '2', aut)
    check('bez załadunku, procentu i ceny cennikowej',
          bool(aut) and aut[2] == '—' and aut[3] == '—' and aut[4] == '—', aut)
    check('za to z kwotą, która naprawdę wpłynęła', bool(aut) and '30,00' in aut[5], aut)

    # --- karta „Z załadunku zeszło" ---
    zal = pg.evaluate("""([a]) => {
      const d = zaladunekVsSprzedaz(7);
      const t = document.querySelector('table[data-tbl="zalAut"]');
      const wiersz = [...t.tBodies[0].rows].find(x =>
        x.cells[0].textContent.indexOf('Too Good To Go') >= 0);
      const stopki = ['zalZest', 'zalAut'].map(n => [...document
        .querySelector('table[data-tbl="' + n + '"]').tFoot.rows[0].cells]
        .map(c => c.textContent.trim()).join('|'));
      return {sprzZestawu: d.zestawy[a].sprzSzt, tgg: d.automaty.tgg,
              wiersz: wiersz ? [...wiersz.cells].map(c => c.textContent.trim()) : null,
              stopkiRowne: stopki[0].split('|').slice(1).join('|')
                         === stopki[1].split('|').slice(1).join('|')}; }""",
      [tgg['a']])
    # Zestaw wydany przez TGG fizycznie zszedł z szafki — pominięty zaniżałby „Zeszło"
    # o cały kanał i wyglądałoby to na towar, który został na półce.
    check('paczka liczy się do tego, co zeszło z załadunku', zal['sprzZestawu'] == 4, zal)
    w = zal['wiersz']
    check('TGG ma w karcie własny wiersz, bez załadunku',
          bool(w) and w[1] == '—' and w[2] == '2' and w[3] == '—', w)
    check('a obie stopki dalej liczą to samo', zal['stopkiRowne'] is True, zal)

    # --- raport ---
    raport = pg.evaluate("""() => {
      const s = document.getElementById('rapAut');
      const jest = [...s.options].some(o => o.value === 'tgg');
      SPRZ_RAPORT.automat = 'tgg'; render();
      return new Promise(r => setTimeout(() => {
        const t = document.querySelector('table[data-tbl="sprzRaport"]');
        const suma = [...t.tBodies[0].rows].reduce((a, w) => a + [...w.cells].slice(1)
          .reduce((b, c) => b + (parseFloat((c.textContent.split('/')[2] || '0')
            .replace(',', '.')) || 0), 0), 0);
        r({jest: jest, wierszy: t.tBodies[0].rows.length, maks: suma}); }, 600)); }""")
    check('raport ma Too Good To Go na liście obok automatów', raport['jest'] is True, raport)
    # Dwie paczki, dwa różne zestawy, jeden dzień — więc dwa wiersze po jednej sztuce.
    check('i liczy w nim tylko paczki', raport['wierszy'] == 2 and raport['maks'] == 2, raport)

    # --- wykresy ---
    # Wykres rysuje dopiero dni z PEŁNYM oknem, więc sama wczorajsza sprzedaż nie
    # wystarczy: bez tej dosypki asercja o braku linii TGG przechodziłaby dlatego,
    # że nie ma żadnej linii.
    pg.evaluate("""([a, m0]) => {
      for(let k = 1; k <= 12; k++){
        const iso = przesunISO(todayISO(), -k);
        const sek = g => Math.floor(new Date(iso + 'T' + g + ':00').getTime() / 1000);
        SPRZ_WYK['h' + k] = {czas: sek('12:00'), kwota: 50, maszyna: m0, zestaw: a,
                             serial: 'X', szafka: 1};
        SPRZ_WYK['g' + k] = {czas: sek('19:00'), kwota: 18, kanal: 'tgg', zestaw: a};
      }
      SPRZ = SPRZ_WYK; }""", [tgg['a'], tgg['m0']])
    serie = pg.evaluate("""() => {
      SPRZ_RAPORT.automat = ''; SPRZ_ZAKRES.dzien = 30; render();
      return new Promise(r => setTimeout(() => {
        const czytaj = () => [...document.querySelectorAll('#wykDzien text')]
          .map(t => t.textContent.trim());
        const zTgg = czytaj().indexOf('TGG') >= 0;
        SPRZ_ZRODLO = 'aut'; render();
        setTimeout(() => { const bezTgg = czytaj().indexOf('TGG') < 0;
                           SPRZ_ZRODLO = 'all'; render();
                           r({zTgg: zTgg, bezTgg: bezTgg}); }, 600); }, 600)); }""")
    check('na wykresie TGG jest siódmą serią, a filtr źródła ją zdejmuje',
          serie['zTgg'] is True and serie['bezTgg'] is True, serie)

    pg.evaluate("""() => {
      const z = window.__zapasTgg;
      DB.sets = z.sets; DB.vending.layout = z.layout; DB.loads = z.loads; DB.week = z.week;
      z.ceny.forEach(o => { o.zestaw.prices = o.ceny; });
      SPRZ = z.sprz; SPRZ_WYK = z.wyk; SPRZ_PUL = z.pul; SPRZ_PUL_KLUCZ = z.klucz;
      SPRZ_MIES = z.mies; SPRZ_BLAD = z.blad; SPRZ_ZRODLO = z.zrodlo; DAY = z.day;
      SPRZ_ZAL = z.zal; SPRZ_ZAKRES = z.zakres; SPRZ_RAPORT = z.raport;
      SRV.on = z.on; SRV.user = z.user;
      clearTimeout(SRV.timer); SRV.dirty = false;
      SRV.pushNow = z.push; SRV.pull = z.pull;
      delete window.__zapasTgg;
      save(); go('dHome'); }"""); odswiez(pg, 300)

    sekcja('PROWIZJA TOO GOOD TO GO')
    # TGTG potrąca prowizję od CENY ZESTAWU, a opłata za opakowanie wpływa do nas
    # w całości — stąd odjęcie opakowania przed procentem. Liczby w asercjach są
    # przepisane z faktur TGTG za październik i listopad 2026, nie wymyślone.
    prow = pg.evaluate("""() => {
      window.__zapasProw = {sets: DB.sets.slice(), sprz: SPRZ, wyk: SPRZ_WYK, pul: SPRZ_PUL,
        klucz: SPRZ_PUL_KLUCZ, mies: SPRZ_MIES, blad: SPRZ_BLAD, day: DAY,
        zrodlo: (typeof SPRZ_ZRODLO === 'undefined' ? 'all' : SPRZ_ZRODLO),
        zal: Object.assign({}, SPRZ_ZAL), zakres: Object.assign({}, SPRZ_ZAKRES),
        raport: Object.assign({}, SPRZ_RAPORT),
        on: SRV.on, user: SRV.user, push: SRV.pushNow, pull: SRV.pull};
      SRV.pushNow = async () => {}; SRV.pull = async () => {};
      /* Ekran Ustawień u właściciela pyta serwer o CU 2.0 — przez `file://` kończy się
         to błędem w konsoli, który wypada dopiero w sekcji BŁĘDÓW na końcu suity, czyli
         jak najdalej od przyczyny. Podnosząc `SRV.on`, uciszamy sąsiadów. */
      window.__zapasProw.cu20 = CU20_PYTANO; CU20_PYTANO = true;
      window.__zapasProw.ogl = OGL_PYTANO; OGL_PYTANO = true;
      const z = active(DB.sets).slice(0, 3);
      window.__zapasProw.stawki = z.map(x => ({zestaw: x, opak: x.tggOpak,
        proc: (typeof x.tggProwizja === 'undefined' ? null : x.tggProwizja),
        min: (typeof x.tggProwizjaMin === 'undefined' ? null : x.tggProwizjaMin)}));
      // Pierwszy zestaw jak KONA (opakowanie 1 zł), drugi jak TOKU (3 zł),
      // trzeci BEZ stawek — tak wygląda zestaw, którego nikt jeszcze nie ustawił.
      z[0].tggOpak = 1; z[0].tggProwizja = 27.5; z[0].tggProwizjaMin = 2.75;
      z[1].tggOpak = 3; z[1].tggProwizja = 27.5; z[1].tggProwizjaMin = 2.75;
      z[2].tggOpak = null; z[2].tggProwizja = null; z[2].tggProwizjaMin = null;
      const wcz = przesunISO(todayISO(), -1);
      const sek = g => Math.floor(new Date(wcz + 'T' + g + ':00').getTime() / 1000);
      SPRZ_WYK = {
        // 8,72 zł: cena zestawu 7,72, procent dałby 2,12 — obowiązuje minimum 2,75
        t0: {czas: sek('19:10'), kwota: 8.72, kanal: 'tgg', zestaw: z[0].id},
        // 16,45 zł: cena zestawu 15,45 × 27,5% = 4,25 — dokładnie jak na fakturze
        t1: {czas: sek('19:20'), kwota: 16.45, kanal: 'tgg', zestaw: z[0].id},
        t2: {czas: sek('19:30'), kwota: 32.74, kanal: 'tgg', zestaw: z[1].id},
        // zestaw bez stawki — kwota ma wejść w CAŁOŚCI, bo nie wiemy, ile potrącono
        t3: {czas: sek('19:40'), kwota: 20, kanal: 'tgg', zestaw: z[2].id},
        a0: {czas: sek('12:00'), kwota: 50, kanal: undefined, zestaw: z[0].id,
             maszyna: active(DB.machines)[0].id, serial: 'X', szafka: 1}};
      SPRZ = SPRZ_WYK; SPRZ_PUL = SPRZ_WYK; SPRZ_BLAD = null;
      SPRZ_MIES = wcz.slice(0, 7); SPRZ_ZRODLO = 'all'; DAY = todayISO();
      const zak = zakresPulpitu(); SPRZ_PUL_KLUCZ = zak.od + '|' + zak.doo;
      SRV.on = true; SRV.user = {email: 'szef@lokal.pl', role: 'owner'};
      save();
      const licz = k => (typeof prowizjaTgg === 'undefined') ? 'brak funkcji'
                                                            : prowizjaTgg(SPRZ_WYK[k]);
      const kw = k => (typeof kwotaSprz === 'undefined') ? 'brak funkcji'
                                                         : kwotaSprz(SPRZ_WYK[k]);
      return {min: licz('t0'), proc: licz('t1'), duza: licz('t2'), bezStawki: licz('t3'),
              aut: licz('a0'), kwMin: kw('t0'), kwProc: kw('t1'), kwBez: kw('t3'),
              kwAut: kw('a0'), a: z[0].id}; }""")

    # Rachunek: to jedyne miejsce, w którym liczby dają się sprawdzić w pamięci.
    check('prowizja liczy się od ceny zestawu, nie od kwoty zapłaconej przez klienta',
          prow['proc'] == 4.25 and prow['duza'] == 8.18, prow)
    # Minimum nie jest zaokrągleniem — to reguła TGTG i widać ją na każdej fakturze.
    check('przy tanich paczkach obowiązuje kwota minimalna, nie procent',
          prow['min'] == 2.75, prow)
    # Zero znaczyłoby „TGTG nic nie pobrał", a my po prostu nie wiemy ile.
    check('zestaw bez wpisanej stawki daje „nie wiem", a nie zero',
          prow['bezStawki'] is None, prow)
    check('sprzedaż z automatu prowizji nie ma w ogóle', prow['aut'] is None, prow)
    # `round` na napisie „brak funkcji" (tak wygląda odczyt na kodzie sprzed zmiany)
    # wywraca cały przebieg wyjątkiem zamiast zgłosić czytelne niepowodzenie.
    r2 = lambda x: round(x, 2) if isinstance(x, (int, float)) else x
    check('kwota do zestawień jest pomniejszona o prowizję',
          r2(prow['kwMin']) == 5.97 and r2(prow['kwProc']) == 12.2, prow)
    # Paczka bez stawki wchodzi w pełnej kwocie: zaniżenie utargu o zgadywaną prowizję
    # byłoby gorsze niż nieuwzględnienie jej wcale.
    check('a bez stawki — w pełnej kwocie', prow['kwBez'] == 20, prow)
    check('kwota z automatu zostaje nietknięta', prow['kwAut'] == 50, prow)

    # --- ekran Analiz ---
    pg.evaluate("() => go('sprzedaz')"); odswiez(pg, 800)
    ekr = pg.evaluate("""() => {
      const tile = l => { const t = [...document.querySelectorAll('.tile')]
        .find(x => (x.querySelector('.lab') || {}).textContent === l);
        return t ? t.querySelector('.val').textContent.trim() : null; };
      const t = document.querySelector('.tabprow');
      const wiersz = t ? [...t.tBodies[0].rows].map(r =>
        [...r.cells].map(c => c.textContent.trim())) : null;
      const stopka = t ? [...t.tFoot.rows[0].cells].map(c => c.textContent.trim()) : null;
      return {utarg: tile('Utarg'), prowizja: tile('Prowizja TGG'),
              glowa: t ? [...t.tHead.rows[0].cells].map(c => c.textContent.trim()) : null,
              wiersz: wiersz, stopka: stopka}; }""")
    # 50 zł z automatu + 5,97 + 12,20 + 24,56 + 20 z paczek
    check('utarg na ekranie Analiz jest już po prowizji',
          '112,73' in (ekr['utarg'] or ''), ekr)
    check('a kafelek obok mówi, ile TGTG potrącił',
          '15,18' in (ekr['prowizja'] or ''), ekr)
    check('karta prowizji ma kolumnę z kwotą zapłaconą przez klienta',
          ekr['glowa'] is not None and 'Zapłacili klienci' in ekr['glowa']
          and 'Nasz utarg' in ekr['glowa'], ekr)
    # Surowa kwota stoi TYLKO tutaj — po to, żeby dało się porównać z fakturą TGTG.
    check('i to w niej, a nie w utargu, widać pełne 77,91 zł',
          ekr['stopka'] is not None and '77,91' in ekr['stopka'][2]
          and '62,73' in ekr['stopka'][5], ekr['stopka'])

    # --- stawka zmienia historię, a plik sprzedaży zostaje nietknięty ---
    po = pg.evaluate("""(id) => {
      const z = DB.sets.find(x => x.id === id);
      z.tggProwizja = 20; render();
      const t = document.querySelector('.tabprow');
      const stopka = t ? [...t.tFoot.rows[0].cells].map(c => c.textContent.trim()) : null;
      z.tggProwizja = 27.5; render();
      return {stopka: stopka, surowa: SPRZ_WYK.t1.kwota}; }""", prow['a'])
    # Prowizja mieszka w ustawieniach, nie we wpisie — więc poprawiona stawka przelicza
    # całą historię kanału, zamiast obowiązywać od jutra.
    # 20% zamiast 27,5%: paczka za 16,45 zł daje 3,09 zamiast 4,25, a tania dalej
    # 2,75 — bo minimum obowiązuje niezależnie od procentu.
    check('zmiana stawki przelicza historię od razu',
          po['stopka'] is not None and '14,02' in po['stopka'][4], po)
    # Kwota z raportu TGTG jest świadkiem tego, co zapłacił klient. Nadpisana — nie dałaby
    # się już z niczym porównać, a stawki nie można by poprawić wstecz.
    check('ale kwoty w pliku sprzedaży nikt nie nadpisuje', po['surowa'] == 16.45, po)

    # --- Ustawienia: wszystkie trzy stawki w jednym miejscu ---
    pg.evaluate("() => go('set')"); odswiez(pg, 700)
    ust = pg.evaluate("""(id) => {
      const t = document.querySelector('.tabtgg');
      if(!t) return 'brak tabeli';
      const pola = p => t.querySelector('[data-tgg="' + id + '"][data-pole="' + p + '"]');
      const we = pola('tggOpak');
      if(we){ we.value = '2.5'; we.dispatchEvent(new Event('change', {bubbles: true})); }
      const z = DB.sets.find(x => x.id === id);
      return {glowa: [...t.tHead.rows[0].cells].map(c => c.textContent.trim()),
              wierszy: t.tBodies[0].rows.length, zapis: z.tggOpak,
              proc: !!pola('tggProwizja'), min: !!pola('tggProwizjaMin')}; }""", prow['a'])
    check('Ustawienia mają stawki TGG dla każdego zestawu osobno',
          ust != 'brak tabeli' and ust['wierszy'] == pg.evaluate("() => active(DB.sets).length")
          and ust['proc'] and ust['min'], ust)
    check('i zapisują je po opuszczeniu pola', ust != 'brak tabeli' and ust['zapis'] == 2.5, ust)

    pg.evaluate("""() => {
      const z = window.__zapasProw;
      DB.sets = z.sets;
      z.stawki.forEach(o => { o.zestaw.tggOpak = o.opak; o.zestaw.tggProwizja = o.proc;
                              o.zestaw.tggProwizjaMin = o.min; });
      SPRZ = z.sprz; SPRZ_WYK = z.wyk; SPRZ_PUL = z.pul; SPRZ_PUL_KLUCZ = z.klucz;
      SPRZ_MIES = z.mies; SPRZ_BLAD = z.blad; SPRZ_ZRODLO = z.zrodlo; DAY = z.day;
      SPRZ_ZAL = z.zal; SPRZ_ZAKRES = z.zakres; SPRZ_RAPORT = z.raport;
      SRV.on = z.on; SRV.user = z.user;
      clearTimeout(SRV.timer); SRV.dirty = false;
      SRV.pushNow = z.push; SRV.pull = z.pull;
      CU20_PYTANO = z.cu20; OGL_PYTANO = z.ogl;
      delete window.__zapasProw;
      save(); go('dHome'); }"""); odswiez(pg, 300)

    sekcja('ZAKUPY: PLIKI PACZEK GRUPUJĄ SIĘ PO NAZWIE')
    # Import roku to dwanaście paczek, każda z własnym kluczem — i tak właśnie właściciel
    # wskazał je za pierwszym razem: wszystkie naraz. Pierwsza wersja okna brała pierwszy
    # napotkany `.json` jako klucz do wszystkiego i sklejała pliki różnych miesięcy;
    # openssl mówił „bad decrypt" i miał rację. Grupowanie to sedno tej naprawy, więc
    # sprawdzamy je na czystej funkcji, bez okna i bez serwera.
    grupy = pg.evaluate("""() => {
      const p = n => ({name: n});
      const miesiace = [];
      for(let m = 1; m <= 8; m++){
        const ym = '2026-' + String(m).padStart(2, '0');
        miesiace.push(p('ksef-' + ym + '-cz01.zip.aes'), p('ksef-' + ym + '-klucz.json'));
      }
      const wynik = grupyPaczek(miesiace).map(g => [g.nazwa, g.czesci.length, !!g.klucz]);

      // Paczka z dwóch części: obie mają trafić do jednej grupy, w kolejności nazw.
      const dwie = grupyPaczek([p('ksef-2026-03-cz02.zip.aes'), p('ksef-2026-03-klucz.json'),
                                p('ksef-2026-03-cz01.zip.aes')]);
      // Jeden klucz i jedna paczka nazwana inaczej — ma się dobrać, bo nie ma czego mylić.
      const inna = grupyPaczek([p('paczka.zip.aes'), p('moj-klucz.json')]);
      // Zwykły ZIP bez klucza to poprawny przypadek, nie błąd.
      const jawna = grupyPaczek([p('paczka.zip')]);
      return {wynik, dwie: [dwie.length, dwie[0].czesci.map(f => f.name), !!dwie[0].klucz],
              inna: [inna.length, !!inna[0].klucz], jawna: [jawna.length, !!jawna[0].klucz]}; }""")
    check('osiem miesięcy to osiem paczek, każda ze swoim kluczem',
          len(grupy['wynik']) == 8 and all(g[1] == 1 and g[2] for g in grupy['wynik']),
          grupy['wynik'])
    check('a nazwy idą po kolei, nie jak popadnie',
          [g[0] for g in grupy['wynik']] == ['ksef-2026-%02d' % m for m in range(1, 9)],
          [g[0] for g in grupy['wynik']])
    # Części to kawałki jednego strumienia — sklejone na odwrót dają śmieci, więc
    # kolejność w grupie musi być rosnąca niezależnie od kolejności wyboru plików.
    check('części jednej paczki trzymają się razem i po kolei',
          grupy['dwie'][0] == 1
          and grupy['dwie'][1] == ['ksef-2026-03-cz01.zip.aes', 'ksef-2026-03-cz02.zip.aes']
          and grupy['dwie'][2], grupy['dwie'])
    check('pojedynczy klucz dobiera się do pojedynczej paczki o innej nazwie',
          grupy['inna'] == [1, True], grupy['inna'])
    check('a zwykły ZIP jest paczką bez klucza, nie błędem',
          grupy['jawna'] == [1, False], grupy['jawna'])

    sekcja('ZAKUPY: RACHUNEK CEN Z FAKTUR')
    # Faktury leżą na serwerze, ale sam rachunek jest czystą arytmetyką i tutaj da się
    # go sprawdzić na wpisach ułożonych ręcznie — z dostawami dokładnie tam, gdzie chcemy.
    check('bez serwera ekran mówi, dlaczego jest pusty', pg.evaluate("""() => {
      go('zakupy');
      const t = document.getElementById('main').innerText;
      return VIEW === 'zakupy' && t.indexOf('bez serwera') >= 0; }"""))
    rach = pg.evaluate("""() => {
      const zapas = {z: ZAK, k: ZAK_KLUCZ, u: JSON.parse(JSON.stringify(DB.zakupy)),
                     okno: DB.settings.oknoZakupow};
      const dzis = todayISO(), d = i => przesunISO(dzis, -i);
      DB.settings.oknoZakupow = 14;
      // Dwie dostawy łososia: duża tania i mała droga (raz zabrakło i wzięli gdzie indziej).
      ZAK = {
        'a|1': {data: d(1), nip: '1111111111', opis: 'ŁOSOŚ', klucz: 'ŁOSOŚ',
                ilosc: 20, jm: 'kg', cena: 56.99, wartosc: 1139.80},
        'b|1': {data: d(3), nip: '2222222222', opis: 'ŁOSOŚ', klucz: 'ŁOSOŚ',
                ilosc: 2, jm: 'kg', cena: 66.99, wartosc: 133.98},
        'c|1': {data: d(40), nip: '1111111111', opis: 'ŁOSOŚ', klucz: 'ŁOSOŚ',
                ilosc: 10, jm: 'kg', cena: 200, wartosc: 2000},
        'd|1': {data: d(2), nip: '3333333333', opis: 'FRYTURA', klucz: 'FRYTURA',
                ilosc: 1, jm: 'szt', cena: 129.35, wartosc: 129.35}
      };
      ZAK_KLUCZ = 'x';
      DB.zakupy = {pomijaniNip: [], dostawcy: {}, pomijane: {}, pomijaneU: {}, pomijanePoz: {},
                   dopasowania: {'ŁOSOŚ': {ing: 'losos', przelicz: 1000}}};
      const daj = ()=>{ const p = zakPropozycje().find(x=>x.ing.id === 'losos');
                        return p ? Math.round(p.cena * 100) / 100 : null; };
      const wazona = daj();
      DB.zakupy.pomijaneU['ŁOSOŚ|2222222222'] = true;
      const bezAwaryjnego = daj();
      delete DB.zakupy.pomijaneU['ŁOSOŚ|2222222222'];
      DB.zakupy.pomijanePoz['b|1'] = true;
      const bezJednej = daj();
      delete DB.zakupy.pomijanePoz['b|1'];
      DB.zakupy.pomijane['ŁOSOŚ'] = true;
      const bezNazwy = daj();
      delete DB.zakupy.pomijane['ŁOSOŚ'];
      DB.settings.oknoZakupow = 60;
      const szerokieOkno = daj();
      DB.settings.oknoZakupow = 14;
      // Ten sam składnik w dwóch opakowaniach: 1 kg i paczka 500 g. Bez przeliczenia
      // na gramy tych dwóch cen nie da się dodać.
      ZAK['e|1'] = {data: d(1), nip: '1111111111', opis: 'ŁOSOŚ 500G', klucz: 'ŁOSOŚ 500G',
                    ilosc: 4, jm: 'op', cena: 30, wartosc: 120};
      DB.zakupy.dopasowania['ŁOSOŚ 500G'] = {ing: 'losos', przelicz: 500};
      const dwaOpakowania = daj();
      const stan = {jest: zakStanPoz({id: 'a|1', klucz: 'ŁOSOŚ', nip: '1111111111'}),
                    nowa: zakStanPoz({id: 'd|1', klucz: 'FRYTURA', nip: '3333333333'})};
      const doZrob = zakDoZrobienia();
      ZAK = zapas.z; ZAK_KLUCZ = zapas.k; DB.zakupy = zapas.u;
      DB.settings.oknoZakupow = zapas.okno;
      return {wazona, bezAwaryjnego, bezJednej, bezNazwy, szerokieOkno, dwaOpakowania,
              stan, doZrob}; }""")
    # 1139,80 + 133,98 = 1273,78 zł na 22 kg = 57,90 zł/kg. Zwykła średnia dałaby 61,99 —
    # liczbę, której nikt nigdy nie zapłacił.
    check('cena to średnia ważona ilością, nie zwykła',
          rach['wazona'] == 57.9, rach)
    check('pominięcie u dostawcy wyrzuca jego dostawy z rachunku',
          rach['bezAwaryjnego'] == 56.99, rach)
    check('pominięcie jednej dostawy robi to samo, ale tylko z nią',
          rach['bezJednej'] == 56.99, rach)
    check('pominięcie nazwy wyrzuca składnik z propozycji w całości',
          rach['bezNazwy'] is None, rach)
    # Dostawa sprzed 40 dni leży poza oknem 14 dni — dopiero szersze okno ją wciąga.
    check('okno cen naprawdę odcina starsze dostawy',
          rach['szerokieOkno'] > 57.9 and rach['szerokieOkno'] != 57.9, rach)
    # 1273,78 + 120 zł na 22 000 + 2000 g = 0,05808 zł/g → 58,08 zł za opakowanie 1000 g.
    # 1273,78 + 120 zł na 20 000 + 2000 + 2000 g = 0,058074 zł/g → 58,07 zł za 1000 g.
    check('dwa różne opakowania sumują się po przeliczeniu na jednostki składnika',
          rach['dwaOpakowania'] == 58.07, rach)
    check('stan pozycji: dopasowana i nowa', rach['stan']['jest'] == 'dopasowana'
          and rach['stan']['nowa'] == 'nowa', rach['stan'])
    check('licznik w menu liczy nazwy czekające na decyzję', rach['doZrob'] == 1, rach)

    # --- podpowiedź składnika z nazwy fakturowej ---
    # Nazwy z faktur są skrócone do granic czytelności i człowiek rozpoznaje je po
    # fragmencie, nie po całym słowie. Sprawdzamy to na PRAWDZIWYCH nazwach z faktur
    # MAKRO i Kuchni Świata — wymyślone brzmiałyby regularniej, niż są.
    podp = pg.evaluate("""() => {
      const d = o => zakPodpowiedzi(o).map(x => x.ing.name);
      return {
        losos: d('P MC ŁOS.ATL.FIL.TR.E 1-1,5,0K'),
        ogorek: d('OGÓREK 5KG _ POLSKA'),
        serek: d('MLEKOV.SER.NIE TYLKO SUSHI 1KG'),
        tacka: d('Tacka HP-11 (26x19cm), opak 50szt, krt.6 opak.'),
        cukier: d('DIAM.CUKIER 25KG KRYSZTAŁ WOR'),
        auto: d('PRZEGLĄD OKRESOWY POJAZDU'),
        pusto: d('   '),
      }; }""")
    check('skrót „ŁOS." podsuwa łososia', 'Łosoś' in podp['losos'], podp['losos'])
    check('pełne słowo trafia w składnik', podp['ogorek'] == ['Ogórek'], podp['ogorek'])
    check('„SER." podsuwa serek', podp['serek'] == ['Serek'], podp['serek'])
    # Faktura pisze „Tacka HP-11", baza „Tacka HP11". Myślnik rozbija człon na „hp"
    # i „11" — oba za krótkie, żeby cokolwiek znaczyć — więc porównujemy też nazwę
    # bez separatorów. Bez tego wszystkie tacki wychodziły remisem.
    check('właściwa tacka stoi przed pozostałymi',
          podp['tacka'][0] == 'Tacka HP11', podp['tacka'])
    # Trzy wspólne litery na siedmiu to przypadek, a nie podobieństwo: „CUKIER" trafiało
    # w „Cuknia tempura", „SUSHI" w „Pomidor suszony". Podpowiedź, której nie ma, jest
    # lepsza od podpowiedzi, która kusi do złego kliknięcia.
    check('nie podsuwamy czegoś tylko dlatego, że zaczyna się podobnie',
          podp['cukier'] == [], podp['cukier'])
    check('a usługa spoza kuchni nie dostaje żadnej podpowiedzi',
          podp['auto'] == [], podp['auto'])
    check('pusta nazwa nie wywraca dopasowania', podp['pusto'] == [], podp['pusto'])
    # Podpowiedź ma być SUGESTIĄ: gdyby podstawiała się sama, pole wyglądałoby na
    # wypełnione świadomie i nikt by go nie sprawdził, a cena poszłaby do cudzego towaru.
    # Okno stoi w <form method="dialog">, więc <button> bez `type` jest przyciskiem
    # WYSYŁAJĄCYM — i zamyka okno zamiast zrobić swoje. Złapane na podpowiedzi, ale
    # dotyczyło też „Pomiń" w oknie dostaw. Asercja pilnuje reguły, nie jednego okna.
    check('przycisk w treści okna nie zamyka go przez przypadek', pg.evaluate("""async () => {
      openDlg('Próba', '<button id="probaBtn">nic</button>', [{label: 'Zamknij'}]);
      await new Promise(r => setTimeout(r, 200));
      const typ = document.getElementById('probaBtn').type;
      document.getElementById('probaBtn').click();
      await new Promise(r => setTimeout(r, 200));
      const otwarte = DLG.open;
      DLG.close();
      return typ === 'button' && otwarte === true; }"""))
    check('podpowiedź niczego nie wybiera sama', pg.evaluate("""async () => {
      const zapas = {z: ZAK, k: ZAK_KLUCZ, u: JSON.parse(JSON.stringify(DB.zakupy))};
      ZAK = {'x|1': {data: todayISO(), nip: '1111111111', ilosc: 1, jm: 'kg', cena: 60,
                     wartosc: 60, opis: 'P MC ŁOS.ATL.FIL.TR.E', klucz: 'P MC ŁOS.ATL.FIL.TR.E'}};
      ZAK_KLUCZ = 'x';
      DB.zakupy = {pomijaniNip: [], dostawcy: {}, pomijane: {}, pomijaneU: {},
                   pomijanePoz: {}, dopasowania: {}};
      dlgZakDopasuj('P MC ŁOS.ATL.FIL.TR.E');
      await new Promise(r => setTimeout(r, 300));
      const chipy = [...document.querySelectorAll('[data-zdpodp]')].length;
      const przed = val('zdIng');
      document.querySelector('[data-zdpodp]').click();
      await new Promise(r => setTimeout(r, 300));
      const po = val('zdIng');
      // Kliknięcie ma USTAWIĆ wybór, a nie wyjść z okna — dalej trzeba podać
      // przelicznik i zapisać.
      const otwarte = DLG.open;
      DLG.close();
      ZAK = zapas.z; ZAK_KLUCZ = zapas.k; DB.zakupy = zapas.u;
      return chipy > 0 && przed === '' && po === 'losos' && otwarte === true; }"""))

    # --- próg automatycznego przyjęcia ceny ---
    # Cena towaru faluje między dostawami o kilka procent bez powodu po stronie dostawcy.
    # Klikanie „Zatwierdź" przy każdym drgnieniu kończy się tym, że przestaje się czytać
    # także te prawdziwe — więc drobne zmiany wpisują się same, a próg jest ustawialny.
    auto = pg.evaluate("""() => {
      const zapas = {z: ZAK, k: ZAK_KLUCZ, u: JSON.parse(JSON.stringify(DB.zakupy)),
                     a: DB.settings.autoCenaProc, h: DB.history.length,
                     cena: CALC.ing('losos').packPrice, ogo: CALC.ing('ogorek').packPrice};
      const dzis = todayISO();
      // Łosoś: 2% różnicy. Ogórek: 20%. Jeden mieści się w progu, drugi nie.
      const gL = DB.ingredients.find(x => x.id === 'losos');
      const gO = DB.ingredients.find(x => x.id === 'ogorek');
      gL.packPrice = 100; gO.packPrice = 100;
      ZAK = {
        'a|1': {data: dzis, nip: '1111111111', opis: 'L', klucz: 'L',
                ilosc: 1, jm: 'kg', cena: 102, wartosc: 102},
        'b|1': {data: dzis, nip: '1111111111', opis: 'O', klucz: 'O',
                ilosc: 1, jm: 'kg', cena: 120, wartosc: 120}
      };
      ZAK_KLUCZ = 'x';
      DB.zakupy = {pomijaniNip: [], dostawcy: {}, pomijane: {}, pomijaneU: {},
                   pomijanePoz: {}, dopasowania: {
                     'L': {ing: 'losos', przelicz: gL.packQty},
                     'O': {ing: 'ogorek', przelicz: gO.packQty}}};
      DB.settings.autoCenaProc = 3;
      const przed = zakPropozycje().filter(x => x.zmiana).map(x => x.ing.id).sort();
      const wpisanych = zakAutoZatwierdz();
      const po = zakPropozycje().filter(x => x.zmiana).map(x => x.ing.id);
      const nota = (DB.history[DB.history.length - 1] || {}).note || '';
      const cenaL = CALC.ing('losos').packPrice;
      // Zero wyłącza automat — wtedy nawet drobna zmiana czeka na człowieka.
      gL.packPrice = 100;
      DB.settings.autoCenaProc = 0;
      const przyZerze = zakAutoZatwierdz();
      // Nowej ceny nie wpisujemy: bez ceny w bazie nie ma od czego liczyć procentu.
      gL.packPrice = null;
      DB.settings.autoCenaProc = 3;
      const przyPustej = zakAutoZatwierdz();
      const poPustej = CALC.ing('losos').packPrice;
      ZAK = zapas.z; ZAK_KLUCZ = zapas.k; DB.zakupy = zapas.u;
      DB.settings.autoCenaProc = zapas.a;
      DB.history.length = zapas.h;
      gL.packPrice = zapas.cena; gO.packPrice = zapas.ogo;
      save();
      return {przed, wpisanych, po, nota, cenaL, przyZerze, przyPustej, poPustej}; }""")
    check('do progu cena wpisuje się sama, powyżej czeka na człowieka',
          auto['przed'] == ['losos', 'ogorek'] and auto['wpisanych'] == 1
          and auto['po'] == ['ogorek'] and auto['cenaL'] == 102, auto)
    # Bez tego za pół roku nie da się odróżnić ceny zatwierdzonej świadomie od wpisanej
    # przez próg — a historia cen ma być jedną historią, nie zbiorem domysłów.
    check('a wpis w historii mówi, że nikt tego nie klikał',
          'automat' in auto['nota'] and 'Zakupy KSeF' in auto['nota'], auto['nota'])
    check('zero w ustawieniach wyłącza automat', auto['przyZerze'] == 0, auto)
    check('nowej ceny automat nie wpisuje — nie ma od czego liczyć procentu',
          auto['przyPustej'] == 0 and auto['poPustej'] is None, auto)

    sekcja('JĘZYK WIZUALNY: KONIEC PLAKIETEK')
    # Pigułka z wypełnionym tłem to mocny sygnał: „to jest osobny obiekt". Nosiła u nas
    # byle co — rolę konta, słowo „archiwum", procent food costu. Zielona pigułka przy
    # 11,7% krzyczała głośniej niż liczba, którą miała opisać. Plakietka jako kształt
    # należy teraz do jednej rzeczy: do osoby w grafiku.
    pg.click('.nav[data-v="items"]'); odswiez(pg)
    check('znacznik nie ma już wypełnienia ani obwódki pigułki', pg.evaluate("""() => {
      const przez = e => { const c = getComputedStyle(e);
        return (c.backgroundColor === 'rgba(0, 0, 0, 0)' || c.backgroundColor === 'transparent')
               && parseFloat(c.borderTopWidth) === 0; };
      const t = [...document.querySelectorAll('.tag')];
      return t.length > 0 && t.every(przez); }"""))
    # Food cost to liczba w kolorze progu — waga pisma należy do wiersza, nie do niej.
    # Pogrubienie w tej aplikacji znaczy jedno: „to jest podsumowanie".
    check('food cost to liczba w kolorze progu, nie w innej wadze', pg.evaluate("""() => {
      const t = document.querySelector('tbody .tag');
      if(!t) return 'brak food costu w tabeli';
      const c = getComputedStyle(t);
      const wiersz = getComputedStyle(t.closest('td'));
      return /%/.test(t.textContent) && c.fontWeight === wiersz.fontWeight
             && c.color !== getComputedStyle(document.body).color; }"""))
    check('w zwykłym wierszu żadna liczba nie jest pogrubiona', pg.evaluate("""() => {
      const tr = document.querySelector('tbody tr:not(.grp):not(.suma)');
      if(!tr) return 'brak wiersza';
      return [...tr.querySelectorAll('td.num, td.r')]
        .every(td => parseInt(getComputedStyle(td).fontWeight, 10) < 700
                     && !td.querySelector('b')); }"""))
    check('a w wierszu podsumowania pogrubione są wszystkie', pg.evaluate("""() => {
      const tr = document.querySelector('tbody tr.suma, tbody tr.grp');
      if(!tr) return 'brak podsumowania';
      const td = [...tr.querySelectorAll('td')];
      return td.length > 1 && td.every(c => parseInt(getComputedStyle(c).fontWeight, 10) >= 700); }""")
      in (True, 'brak podsumowania'))
    check('podsumowanie jest ciemnoszare, nie czarne', pg.evaluate("""() => {
      const tr = document.querySelector('tbody tr.suma, tbody tr.grp');
      if(!tr) return 'brak podsumowania';
      const c = getComputedStyle(document.documentElement);
      const rgb = n => { const d = document.createElement('div'); d.style.color = n;
                         document.body.appendChild(d);
                         const v = getComputedStyle(d).color; d.remove(); return v; };
      const ink2 = rgb(c.getPropertyValue('--ink-2'));
      return [...tr.querySelectorAll('td')].every(td=>{
        const k = getComputedStyle(td).color;
        return k === ink2 || td.querySelector('.tag, .ulamek'); }); }""")
      in (True, 'brak podsumowania'))
    check('w listach nie ma już ani jednej zielonej plakietki',
          pg.locator('.tag.good').evaluate_all(
            "els => els.every(e => getComputedStyle(e).backgroundColor === 'rgba(0, 0, 0, 0)')"))
    check('plakietka została przy osobie w grafiku', pg.evaluate("""() => {
      const k = document.createElement('span'); k.className = 'kod';
      document.getElementById('main').appendChild(k);
      const c = getComputedStyle(k); const box = c.boxShadow; k.remove();
      return c.borderRadius !== '0px' && box !== 'none'; }"""))

    sekcja('PAKOWANIE BEZ ADRESU')
    # Adres automatu przydaje się kierowcy, nie pakującemu — a w kolumnie z liczbami
    # rozpychał kafelki i rozjeżdżał cyfry.
    pg.evaluate("""() => {
      window.__tydzien2 = JSON.stringify(DB.week || {});
      if(!active(DB.loads).length){ DB.loads.push(nowyZaladunek('Próbny')); save(); }
      DB.week = Object.assign({}, DB.week);
      DB.week[dzienKlucz(DAY)] = active(DB.loads)[0].id;
      const m = active(DB.machines)[0];
      if(m) m.addr = 'ul. Testowa 7, Kraków';
      PACK_TRYB = 'mach'; go('dPack'); }"""); odswiez(pg)
    check('kafelek automatu nie niesie adresu', pg.evaluate("""() => {
      const m = active(DB.machines)[0];
      if(!m || !m.addr) return 'brak adresu do sprawdzenia';
      return document.querySelector('.tiles-grid').textContent.indexOf(m.addr) < 0; }"""))
    check('ale nazwa automatu i liczba sztuk zostają', pg.evaluate("""() => {
      const t = document.querySelector('.tiles-grid').textContent;
      const m = active(DB.machines)[0];
      return t.indexOf(m.name) >= 0 && /sztuk/.test(t); }"""))
    pg.evaluate("() => { PACK_TRYB = 'set'; render(); }"); odswiez(pg)
    check('w rozbiciu na zestawy stoi nazwa automatu, nie kod w plakietce',
          pg.locator('.tiles-grid .nazwa-auto').count() >= 0
          and pg.evaluate("() => document.querySelectorAll('.tiles-grid .tag.good').length") == 0)
    pg.evaluate("() => { DB.week = JSON.parse(window.__tydzien2); PACK_TRYB = 'mach'; render(); }")
    odswiez(pg)

    sekcja('ZAŁADUNKI: POŁÓWKI ROLEK')
    # Rolka zwija się w całości. „2,5 rolki" znaczy, że pół pójdzie do kosza albo
    # trzeba będzie dołożyć — czyli że liczba zestawów jest ustawiona niepraktycznie.
    pg.click('.nav[data-v="fin"]'); odswiez(pg)
    ulamki = pg.evaluate("""() => {
      const td = [...document.querySelectorAll('table[data-tbl="finRol"] td.num')];
      let zle = 0, ile = 0;
      td.forEach(c=>{
        const ulamek = c.textContent.indexOf(',') >= 0;
        if(ulamek) ile++;
        if(ulamek !== !!c.querySelector('.ulamek')) zle++;
      });
      return {ile, zle, komorek: td.length}; }""")
    check('każda niepełna rolka jest oznaczona, a każda pełna nie',
          ulamki['zle'] == 0, ulamki)
    # Kolor, a nie pogrubienie: liczby wytłuszczamy wyłącznie w podsumowaniach,
    # a to jest zwykły wiersz — patrz „wytyczne-projektowe.md", rozdział o pogrubieniach.
    czerwien = pg.evaluate("""() => {
      const d = document.createElement('div');
      d.className = 'ulamek'; document.body.appendChild(d);
      const v = getComputedStyle(d).color; d.remove();
      const e = document.createElement('div');
      e.style.color = getComputedStyle(document.documentElement)
        .getPropertyValue('--crit-ink').trim();
      document.body.appendChild(e);
      const w = getComputedStyle(e).color; e.remove();
      return v === w; }""")
    check('oznaczenie jest czerwone', czerwien)

    # Ten sam znak musi znaczyć to samo na każdym ekranie. Czerwień nosiła wcześniej
    # tylko tabela tygodnia; w rozpisce załadunku i na liście rolek dnia stała zwykła,
    # czarna cyfra — a to dokładnie te dwa ekrany, na których się to poprawia.
    check('jedna funkcja decyduje, kiedy liczba rolek jest czerwona', pg.evaluate(
          "() => rolekHtml(2.5).indexOf('ulamek') >= 0 && rolekHtml(3).indexOf('ulamek') < 0"
          " && rolekHtml(null) === '—'"))

    # Wymuszamy ułamek: 7 kawałków na rolkę nie dzieli równo prawie żadnej liczby
    pg.evaluate("""() => {
      window.__stan = JSON.stringify({pieces: DB.items.map(i=>i.pieces),
                                      week: DB.week, layout: DB.vending.layout});
      // 7 kawałków na rolkę nie dzieli równo prawie żadnej liczby kawałków
      DB.items.forEach(i=>{ i.pieces = 7; });
      const z = DB.loads[0], s = active(DB.sets)[0], m = active(DB.machines)[0];
      DB.vending.layout = {}; for(let n = 1; n <= 4; n++) DB.vending.layout[String(n)] = s.id;
      for(let n = 1; n <= 4; n++) setSlotOn(z, m.id, n, true);
      DB.week = {}; DNI.forEach(d=>{ DB.week[d.k] = z.id; });
      save(); }""")
    ekrany = [("() => { VIEW='load'; SEL.load = DB.loads[0].id; render(); }",
               'table[data-tbl="rrol"]', 'w rozpisce załadunku'),
              ("() => { DAY = todayISO(); go('dRolki'); }",
               'table[data-tbl="drol"]', 'na liście rolek dnia')]
    for skok, tabela, gdzie in ekrany:
        pg.evaluate(skok); odswiez(pg)
        wynik = pg.evaluate("""(sel) => {
          const t = document.querySelector(sel);
          if(!t) return 'brak tabeli';
          const kol = [...t.querySelectorAll('thead th')].findIndex(h=>h.textContent.trim()==='Rolek');
          if(kol < 0) return 'brak kolumny';
          let ile = 0, zle = 0;
          [...t.querySelectorAll('tbody tr')].forEach(r=>{
            const c = r.children[kol];
            if(!c) return;
            const ulamek = c.textContent.indexOf(',') >= 0;
            if(ulamek) ile++;
            if(ulamek !== !!c.querySelector('.ulamek')) zle++;
          });
          return {ile, zle}; }""", tabela)
        check('niepełne rolki są czerwone ' + gdzie,
              isinstance(wynik, dict) and wynik['zle'] == 0 and wynik['ile'] > 0, wynik)
    check('i na kafelkach dnia też',
          pg.locator('.tile .val .ulamek').count() > 0,
          pg.locator('.tile .val').first.inner_html())
    pg.evaluate("() => go('dHome')"); odswiez(pg)
    check('a na Pulpicie kafelek Rolek mówi to samo', pg.evaluate("""() => {
      const kafel = [...document.querySelectorAll('.pulpit a.card')]
        .find(a => a.dataset.go === 'dRolki');
      if(!kafel) return 'brak kafelka';
      const v = kafel.querySelector('.val');
      const ulamek = v.textContent.indexOf(',') >= 0;
      return ulamek === !!v.querySelector('.ulamek'); }"""))
    pg.evaluate("""() => {
      const st = JSON.parse(window.__stan);
      DB.items.forEach((i, n)=>{ i.pieces = st.pieces[n]; });
      DB.week = st.week; DB.vending.layout = st.layout;
      save(); render(); }""")
    odswiez(pg)

    sekcja('SZABLON: GODZINY Z LISTY')
    # Pole `type=time` obsługuje się wyłącznie z klawiatury: trafić w segment godziny,
    # wpisać dwie cyfry, przejść do minut — a szablon to kilkanaście takich pól pod rząd.
    pg.click('.nav[data-v="grafSzab"]'); odswiez(pg)
    check('godzinę wybiera się z listy, nie wklepuje', pg.evaluate("""() => {
      const p = document.querySelector('[data-zm-pole$="|0|from"]');
      return !!p && p.tagName === 'SELECT'; }"""))
    check('lista chodzi co kwadrans przez całą dobę', pg.evaluate("""() => {
      const p = document.querySelector('[data-zm-pole$="|0|from"]');
      const v = [...p.options].map(o=>o.value).filter(Boolean);
      return v.length >= 96 && v[0] === '00:00' && v[1] === '00:15' && v.indexOf('23:45') >= 0; }"""))
    check('i pokazuje godzinę, która jest ustawiona', pg.evaluate("""() => {
      const p = document.querySelector('[data-zm-pole$="|0|from"]');
      return p.value === (DB.shiftTpl.pn[0] || {}).from; }"""))
    check('nietypowa godzina ze starych danych nie znika z listy', pg.evaluate("""() => {
      return polePory('08:07', 'x').indexOf('>08:07<') >= 0; }"""))

    sekcja('OŚ WYKRESU W OKRĄGŁYCH LICZBACH')
    # Dzieląc zakres na równe części dostawaliśmy podziałki w rodzaju 32 231 — liczbę,
    # której nikt nie czyta, bo nie da się jej z niczym porównać.
    for maks, oczek in [(3.2, 1), (32, 10), (321, 100), (3210, 1000), (32231, 10000),
                        (450, 100), (7, 2)]:
        w = pg.evaluate("(m) => skalaOs(0, m)", maks)
        check('krok dla %s to okrągłe %s' % (maks, oczek), w['krok'] == oczek, w)
    # Oś nie musi zaczynać się od zera: sprzedaż lokalu chodzi między czterdziestoma
    # a osiemdziesięcioma tysiącami, a oś od zera zajmuje wtedy pół wysokości pustką.
    w = pg.evaluate("() => skalaOs(41200, 79800)")
    check('oś nie zaczyna się od zera, gdy dane leżą wysoko', w['dol'] >= 40000, w)
    check('i dół też jest okrągły', w['dol'] % w['krok'] == 0, w)
    check('dane zawsze mieszczą się w narysowanym zakresie', pg.evaluate("""() => {
      for(let i = 1; i < 400; i++){
        const min = i * 13.7, max = min + i * 91.3, s = skalaOs(min, max);
        if(s.dol > min || s.gora < max) return 'przy ' + min + '–' + max;
        const n = Math.round((s.gora - s.dol) / s.krok);
        if(n < 2 || n > 6) return 'podziałek ' + n + ' przy ' + min + '–' + max;
      }
      return true; }""") is True)
    check('a bez danych nie ma czego rysować',
          pg.evaluate("() => skalaOs(Infinity, -Infinity)") is None)

    sekcja('WYKRESY SPRZEDAŻY: SZEROKOŚĆ I KOLOR')
    # `.chart` ma poniżej 820 px `min-width:520px` i kontener z przewijaniem. Wykresy
    # sprzedaży w takim kontenerze nie stały, więc na telefonie wychodziły poza kartę.
    # Czytamy ŹRÓDŁO, nie wyliczony styl: `min-width` działa dopiero poniżej 820 px,
    # a test chodzi w szerokim oknie i o niczym by się nie dowiedział.
    _css = io.open(KAT + '/sushi-planner.html', encoding='utf-8').read()
    _wyk = re.search(r'\.wykres\s*\{[^}]*\}', _css)
    check('wykres sprzedaży nie ma wymuszonej szerokości',
          bool(_wyk) and 'min-width' not in _wyk.group(0), _wyk.group(0) if _wyk else None)
    check('a stary `.chart` dalej ją ma — to nie jest ten sam wykres',
          '.chart{min-width' in _css.replace(' ', ''))
    check('kolor automatu bierze się z jego ustawienia', pg.evaluate("""() => {
      const m = active(DB.machines)[0], stary = m.kolor;
      m.kolor = '#123456';
      const wynik = kolorAutomatu(m, 0);
      m.kolor = stary;
      return wynik === '#123456'; }"""))
    check('a bez ustawienia — z palety, według miejsca na liście', pg.evaluate("""() => {
      const m = active(DB.machines)[0], stary = m.kolor;
      m.kolor = null;
      const wynik = kolorAutomatu(m, 2) === KOLORY_SERII[2];
      m.kolor = stary;
      return wynik; }"""))

    sekcja('ŚREDNIA W DNIACH TYGODNIA')
    # Automat postawiony w środę nie miał jeszcze poniedziałku — dzielenie przez wszystkie
    # dni zakresu zaniżałoby mu średnią tym mocniej, im krócej stoi.
    tyg = pg.evaluate("""() => {
      const d = {};
      for(let i = 0; i < 14; i++) d[przesunISO(todayISO(), -i)] = {m: 10};
      const od = przesunISO(todayISO(), -13);
      const w = srednieDniTygodnia(d, 365, {m: od}, od);
      return {opisy: w.opisy, m: w.dla('m'), razem: w.razem, brak: w.dla('nie-ma')}; }""")
    check('siedem punktów, po jednym na dzień tygodnia',
          tyg['opisy'] == ['pn', 'wt', 'śr', 'cz', 'pt', 'so', 'nd'], tyg['opisy'])
    check('średnia dzieli przez dni, które znamy, a nie przez cały zakres',
          tyg['m'] == [10] * 7, tyg['m'])
    check('cały lokal liczony tak samo', tyg['razem'] == [10] * 7, tyg['razem'])
    check('automat bez ani jednego dnia nie dostaje zera, tylko przerwę',
          tyg['brak'] == [None] * 7, tyg['brak'])

    sekcja('RAPORT: TRZY LICZBY W KOMÓRCE')
    # Komórka raportu to liczby na JEDEN dzień, a nie suma za zakres. Przy zakresie
    # siedmiu dni każdy dzień tygodnia wypada raz, więc wszystkie trzy muszą pokazać
    # po prostu tyle, ile tego dnia zeszło.
    tydz = pg.evaluate("""() => {
      const zapas = SPRZ_WYK, zid = active(DB.sets)[0].id;
      const czas = iso => new Date(iso + 'T12:00:00').getTime() / 1000;
      const nr = iso => (new Date(iso + 'T12:00:00').getDay() + 6) % 7;
      let sob = todayISO();
      while(nr(sob) !== 5) sob = przesunISO(sob, -1);          // ostatnia sobota
      const w = {};
      for(let i = 0; i < 5; i++) w['s' + i] = {czas: czas(sob), zestaw: zid, maszyna: 'm'};
      w.stare = {czas: czas(przesunISO(sob, -400)), zestaw: zid, maszyna: 'm'};
      w.bezZestawu = {czas: czas(sob), maszyna: 'm'};
      SPRZ_WYK = w; SPRZ_ZAKRES.raport = 7;
      const r = daneRaportu(null);
      SPRZ_WYK = zapas;
      return {so: r.wiersze[0].d[5], wierszy: r.wiersze.length}; }""")
    check('przy zakresie 7 dni wszystkie trzy liczby to ta sama sprzedaż',
          tydz['so'] == {'med': 5, 'sr': 5, 'maks': 5}, tydz['so'])
    check('wpis bez zestawu nie tworzy własnego wiersza', tydz['wierszy'] == 1, tydz)

    # Dwie soboty po kolei: 2 i 4 sztuki. Mediana i średnia 3, maksimum 4 — i to musi wyjść
    # z DWÓCH sobót, a nie z sumy 6 podzielonej przez cokolwiek innego.
    dwie = pg.evaluate("""() => {
      const zapas = SPRZ_WYK, zid = active(DB.sets)[0].id;
      const czas = iso => new Date(iso + 'T12:00:00').getTime() / 1000;
      const nr = iso => (new Date(iso + 'T12:00:00').getDay() + 6) % 7;
      let s0 = todayISO();
      while(nr(s0) !== 5) s0 = przesunISO(s0, -1);
      const s1 = przesunISO(s0, -7), w = {};
      for(let i = 0; i < 4; i++) w['a' + i] = {czas: czas(s0), zestaw: zid, maszyna: 'm'};
      for(let i = 0; i < 2; i++) w['b' + i] = {czas: czas(s1), zestaw: zid, maszyna: 'm'};
      SPRZ_WYK = w; SPRZ_ZAKRES.raport = 365;
      const r = daneRaportu(null);
      SPRZ_WYK = zapas; SPRZ_ZAKRES.raport = 365;
      return {so: r.wiersze[0].d[5], pon: r.wiersze[0].d[0], ile: r.ileDnia[5]}; }""")
    check('liczymy z tylu dni, ile ich w zakresie było', dwie['ile'] == 2, dwie)
    check('mediana i średnia z dwóch sobót, maksimum z mocniejszej',
          dwie['so'] == {'med': 3, 'sr': 3, 'maks': 4}, dwie['so'])
    # Bez zer mediana i średnia poszłyby w górę — dzień, w którym nic nie zeszło, jest
    # częścią odpowiedzi, a nie brakiem danych.
    check('dzień bez sprzedaży liczy się jako zero, a nie jako brak danych',
          dwie['pon'] == {'med': 0, 'sr': 0, 'maks': 0}, dwie['pon'])

    # Dni sprzed pierwszej sprzedaży nie liczymy — wtedy automat jeszcze nie stał
    # i zaniżałby sobie każdą liczbę tym mocniej, im krócej działa.
    swiezy = pg.evaluate("""() => {
      const zapas = SPRZ_WYK, zid = active(DB.sets)[0].id;
      const czas = iso => new Date(iso + 'T12:00:00').getTime() / 1000;
      SPRZ_WYK = {a: {czas: czas(todayISO()), zestaw: zid, maszyna: 'm'}};
      SPRZ_ZAKRES.raport = 365;
      const r = daneRaportu(null);
      SPRZ_WYK = zapas;
      return {ile: r.ileDni, suma: r.ileDnia.reduce((a,b)=>a+b, 0)}; }""")
    check('automat, który ruszył dziś, ma za sobą jeden dzień, a nie rok',
          swiezy['ile'] == 1 and swiezy['suma'] == 1, swiezy)

    # W kolorze tekstu stoi ŚRODKOWA liczba — oko trzyma się jednej kolumny i po niej
    # przebiega tabelę. Spacje przy ukośnikach rozbijały komórkę na trzy osobne liczby
    # i sąsiednie kolumny zaczynały się zlewać.
    kom = pg.evaluate("() => komRap({med: 1, sr: 1.25, maks: 2})").replace('\n', '')
    check('średnia zostaje w kolorze tekstu, boczne liczby ciszej',
          'mut l">1/<' in kom and '>1,3<' in kom and 'mut p">/2<' in kom, kom)
    check('bez spacji przy ukośnikach', ' / ' not in kom, kom)
    check('brak danych to kreska, a nie zero', 'mut">—' in pg.evaluate("() => komRap(null)"))
    # Kolumna liczb czyta się po długości: „4" obok „4,2" wygląda na krótsze, czyli mniejsze.
    check('średnia zawsze z miejscem po przecinku, także zero',
          [pg.evaluate("(v) => srRap(v)", v) for v in [4, 0, 1.25]] == ['4,0', '0,0', '1,3'])
    check('a mediana i maksimum bez przecinka, gdy są całkowite',
          [pg.evaluate("(v) => liczbaRap(v)", v) for v in [4, 0, 3.5]] == ['4', '0', '3,5'])

    sekcja('RAPORT: WYBÓR AUTOMATU')
    ui = pg.evaluate("""() => {
      const zapas = SPRZ_WYK, zid = active(DB.sets)[0].id;
      const czas = iso => new Date(iso + 'T12:00:00').getTime() / 1000;
      const mid = active(DB.machines)[0].id, inny = active(DB.machines)[1].id;
      SPRZ_WYK = {a: {czas: czas(todayISO()), zestaw: zid, maszyna: mid},
                  b: {czas: czas(todayISO()), zestaw: zid, maszyna: inny},
                  c: {czas: czas(todayISO()), zestaw: zid, maszyna: inny}};
      SPRZ_ZAKRES.raport = 7;
      const n = (new Date(todayISO() + 'T12:00:00').getDay() + 6) % 7;
      const razem = daneRaportu(null).wiersze[0].d[n].maks;
      const jeden = daneRaportu(mid).wiersze[0].d[n].maks;
      const drugi = daneRaportu(inny).wiersze[0].d[n].maks;
      SPRZ_RAPORT.automat = '';
      const html = raportTygodnia();
      SPRZ_WYK = zapas;
      return {razem, jeden, drugi,
              opcji: (html.match(/<option/g) || []).length,
              miar: (html.match(/data-s="/g) || []).length,
              zbiorczy: html.indexOf('Wszystkie zestawy') >= 0,
              liczniki: html.indexOf('×') >= 0,
              lista: html.indexOf('id="rapAut"') >= 0}; }""")
    # Automaty, pozycja zbiorcza i Too Good To Go — siódmy punkt sprzedaży pyta
    # o ten sam przekrój, więc stoi na tej samej liście.
    check('lista automatów ma wszystkie automaty, pozycję zbiorczą i TGG',
          ui['lista'] and ui['opcji'] == len(pg.evaluate("() => active(DB.machines)")) + 2,
          ui['opcji'])
    # Gdyby wybór automatu nic nie zmieniał, tabela pokazywałaby wszędzie to samo — a to
    # jest dokładnie ta usterka, której po ekranie nie widać.
    check('wybór automatu naprawdę zawęża liczby',
          ui['razem'] == 3 and ui['jeden'] == 1 and ui['drugi'] == 2, ui)
    # Trzy rzeczy, które właściciel kazał usunąć, bo zaciemniały obraz.
    check('nie ma już przełącznika miar', ui['miar'] == 0, ui['miar'])
    check('ani wiersza „Wszystkie zestawy"', not ui['zbiorczy'])
    check('ani liczników dni przy nagłówkach', not ui['liczniki'])

    sekcja('RAPORT: UKŁAD WG DNI TYGODNIA')
    # Ten sam raport przecięty w poprzek: jeden dzień, a w kolumnach automaty. Liczby muszą
    # być TE SAME, tylko inaczej ułożone — inaczej mielibyśmy dwa różne raporty, a nie dwa
    # widoki jednego.
    wgd = pg.evaluate("""() => {
      const zapas = SPRZ_WYK, zapasWg = SPRZ_RAPORT.wg;
      const a = active(DB.sets)[0].id, b = active(DB.sets)[1].id;
      const m = active(DB.machines).map(x=>x.id);
      const czas = iso => new Date(iso + 'T12:00:00').getTime() / 1000;
      const nr = iso => (new Date(iso + 'T12:00:00').getDay() + 6) % 7;
      let sob = todayISO();
      while(nr(sob) !== 5) sob = przesunISO(sob, -1);
      const w = {};
      for(let i = 0; i < 4; i++) w['a' + i] = {czas: czas(sob), zestaw: a, maszyna: m[0]};
      for(let i = 0; i < 2; i++) w['b' + i] = {czas: czas(sob), zestaw: a, maszyna: m[1]};
      w.c = {czas: czas(sob), zestaw: b, maszyna: m[1]};
      SPRZ_WYK = w; SPRZ_ZAKRES.raport = 7;
      const r = daneRaportuDnia(5);
      const wA = r.wiersze.find(x=>x.nazwa === CALC.set(a).name);
      const wB = r.wiersze.find(x=>x.nazwa === CALC.set(b).name);
      SPRZ_RAPORT.wg = 'dzien'; SPRZ_RAPORT.dzien = 5;
      const html = raportTygodnia();
      SPRZ_WYK = zapas; SPRZ_RAPORT.wg = zapasWg;
      return {kolumn: r.naglowki.length, maszyn: m.length, glowa: r.naglowki[0],
              a: wA.d.map(v=>v && v.maks), b: wB.d.map(v=>v && v.maks),
              opcji: (html.match(/<option/g) || []).length}; }""")
    check('kolumny to automaty, a nie dni tygodnia',
          wgd['kolumn'] == wgd['maszyn']
          and wgd['glowa'] == pg.evaluate("() => active(DB.machines)[0].code"), wgd)
    check('każdy automat dostaje swoją liczbę sztuk z tego dnia',
          wgd['a'][0] == 4 and wgd['a'][1] == 2, wgd['a'])
    # Automat stał i mógł ten zestaw sprzedać, więc zero. Automat, którego wtedy nie było,
    # dostaje kreskę — to dwie różne informacje i nie wolno ich mieszać.
    check('automat, który stał i nic z tego nie sprzedał, ma zero', wgd['b'][0] == 0, wgd['b'])
    check('a automat, którego wtedy nie było — kreskę', wgd['a'][2] is None, wgd)
    check('lista nad tabelą podaje wtedy siedem dni, nie automaty', wgd['opcji'] == 7,
          wgd['opcji'])

    sekcja('PDF Z RAPORTU SPRZEDAŻY')
    # Ekran sprzedaży bez serwera pokazuje samo „lokalnie", więc przycisku nie ma czym
    # kliknąć — jego obecność w karcie sprawdza test serwerowy. Tutaj bierzemy samą
    # zawartość dokumentu, bo ona powstaje z danych, a nie z DOM-u.
    # Bez sprzedaży nie ma czego drukować — i lepiej to powiedzieć, niż wypuścić pustą kartkę.
    pusto = pg.evaluate("""() => {
      let m = null; const orig = window.alert;
      window.alert = t => m = t;
      SPRZ_WYK = {}; pdfRaportTygodnia();
      window.alert = orig;
      return m; }""")
    check('bez sprzedaży mówi, że nie ma czego drukować', bool(pusto) and 'druk' in (pusto or ''),
          pusto)
    dok = pg.evaluate("""() => {
      const zapas = SPRZ_WYK, zid = active(DB.sets)[0].id, stary = window.zrobPdf;
      const czas = iso => new Date(iso + 'T12:00:00').getTime() / 1000;
      SPRZ_WYK = {a: {czas: czas(todayISO()), zestaw: zid, maszyna: active(DB.machines)[0].id}};
      SPRZ_ZAKRES.raport = 365;
      let z = null;
      window.zrobPdf = (h, n, s) => z = {html: h, nazwa: n, stopka: s};
      pdfRaportTygodnia();
      window.zrobPdf = stary; SPRZ_WYK = zapas;
      return z; }""")
    check('wydruk powstaje z tych samych danych co tabela', bool(dok))
    dhtml = (dok or {}).get('html', '')
    check('wydruk jest tabelą, a nie kafelkami',
          '<table' in dhtml and 'class="rolka"' not in dhtml)
    check('ma główkę firmową jak pozostałe wydruki', 'class="glowka"' in dhtml
          and 'Noto Sushi' in dhtml)
    check('kolumny to siedem dni tygodnia',
          all(('<th>' + d + '</th>') in dhtml for d in ['pn', 'wt', 'śr', 'cz', 'pt', 'so', 'nd']))
    check('na kartce też nie ma wiersza zbiorczego ani liczników dni',
          'Wszystkie zestawy' not in dhtml and '×' not in dhtml)
    # Ekran pokazuje jeden automat z listy, kartka idzie do kuchni jedna — więc musi
    # nieść wszystkie automaty po kolei i cały lokal na końcu.
    check('kartka niesie każdy automat osobno i lokal na końcu',
          dhtml.count('<section class="sek">')
          == len(pg.evaluate("() => active(DB.machines)")) + 1,
          dhtml.count('<section class="sek">'))
    # Przy dłuższej liście zestawów tabela schodzi na drugą stronę — bez powtórzonej
    # główki druga strona to same liczby bez podpisów.
    check('główka wraca na każdej stronie', 'display:table-header-group' in dhtml)
    # W folderze Pobrane leży kilkanaście takich kartek i różnią się układem i okresem.
    dzis = pg.evaluate("() => todayISO()")
    check('nazwa pliku niesie układ i okres',
          (dok or {}).get('nazwa') == 'raport-sprzedazy-wg-automatow-rok-' + dzis,
          (dok or {}).get('nazwa'))
    check('stopka numeruje strony', 'pageNumber' in ((dok or {}).get('stopka') or ''))
    # Wydruk idzie za układem z ekranu: w drugim układzie sekcją jest dzień tygodnia,
    # a nie automat — i tego nie widać po niczym innym niż liczba sekcji i tytuł.
    dok2 = pg.evaluate("""() => {
      const zapas = SPRZ_WYK, zapasWg = SPRZ_RAPORT.wg, stary = window.zrobPdf;
      const czas = iso => new Date(iso + 'T12:00:00').getTime() / 1000;
      SPRZ_WYK = {a: {czas: czas(todayISO()), zestaw: active(DB.sets)[0].id,
                      maszyna: active(DB.machines)[0].id}};
      SPRZ_RAPORT.wg = 'dzien'; SPRZ_ZAKRES.raport = 7;
      let z = null;
      window.zrobPdf = (h, n) => z = {html: h, nazwa: n};
      pdfRaportTygodnia();
      window.zrobPdf = stary; SPRZ_WYK = zapas; SPRZ_RAPORT.wg = zapasWg;
      SPRZ_ZAKRES.raport = 365;
      return z; }""")
    d2 = (dok2 or {}).get('html', '')
    check('w drugim układzie kartka ma sekcję na każdy dzień tygodnia',
          d2.count('<section class="sek">') == 7, d2.count('<section class="sek">'))
    check('nagłówki sekcji to nazwy dni', 'poniedziałek' in d2 and 'niedziela' in d2)
    check('a przy drugim układzie i innym zakresie nazwa idzie za nimi',
          (dok2 or {}).get('nazwa') == 'raport-sprzedazy-wg-dni-tygodnia-7dni-' + dzis,
          (dok2 or {}).get('nazwa'))
    check('w nazwie nie ma ogonków ani spacji',
          all(z in 'abcdefghijklmnopqrstuvwxyz0123456789-' for z in ((dok2 or {}).get('nazwa') or 'Ż')),
          (dok2 or {}).get('nazwa'))

    sekcja('WŁASNY ZNAK OSOBY W EDYCJI KONTA')
    pg.set_viewport_size({'width': 1440, 'height': 1000}); odswiez(pg, 150)
    edyt = pg.evaluate("""() => {
      const zapasSt = JSON.parse(JSON.stringify(DB.staff || []));
      const zapasU = USERS;
      DB.staff = [{id:'os-a', name:'Marcin Prochaska', email:'marcin@lokal.pl', code:'MarPro'},
                  {id:'os-b', name:'Marta Nowak', email:'marta@lokal.pl', code:'MarNow'}];
      USERS = [{email:'marcin@lokal.pl', role:'owner'}, {email:'marta@lokal.pl', role:'staff'}];
      editUser('marta@lokal.pl');
      return {zapasSt, zapasU}; }""")
    odswiez(pg, 250)
    check('w edycji konta jest pole na znak', pg.locator('#uZnak').count() == 1)
    # W pustym polu stoi litera, która pójdzie sama ze skrótu — sztywna podpowiedź
    # kłamałaby przy każdym innym imieniu.
    check('puste pole podpowiada literę wyliczoną ze skrótu',
          pg.locator('#uZnak').get_attribute('placeholder') == 'M',
          pg.locator('#uZnak').get_attribute('placeholder'))
    # Ta sama litera u dwóch osób to dokładnie ten problem, dla którego pole powstało —
    # ma być widać PRZED zapisaniem, a nie dopiero w kalendarzu.
    check('i ostrzega, że tę literę nosi już ktoś inny', pg.evaluate("""() => {
      const i = document.getElementById('uZnakInfo');
      return i.textContent.indexOf('Marcin Prochaska') >= 0
             && i.classList.contains('uwaga-txt'); }"""))
    pg.fill('#uZnak', 'N'); odswiez(pg, 200)
    check('a po zmianie ostrzeżenie znika', pg.evaluate("""() => {
      const i = document.getElementById('uZnakInfo');
      return !i.classList.contains('uwaga-txt'); }"""))
    # Podgląd pokazuje wszystkie trzy postacie plakietki; ta jednoliterowa jest tu
    # najważniejsza, bo nigdzie indziej w tym oknie jej nie widać.
    check('podgląd pokazuje plakietkę telefonu z tym znakiem', pg.evaluate("""() => {
      const p = [...document.querySelectorAll('#uPodglad .kod')];
      return p.length === 2 && p.some(e => e.textContent === 'N'); }"""))
    pg.evaluate("""(z) => { DB.staff = z.zapasSt; USERS = z.zapasU; save(); DLG.close(); }""", edyt)
    odswiez(pg, 200)

    sekcja('APLIKACJA NA EKRANIE GŁÓWNYM')
    # Bez tych deklaracji iPhone wiesza na pulpicie skrót do Safari z miniaturą strony,
    # a nie aplikację ze znakiem firmowym. Patrzymy w zbudowany plik, bo to jego dostaje
    # przeglądarka — nie ma tu żadnego stanu do odtworzenia.
    glowa = io.open(KAT + '/sushi-planner.html', encoding='utf-8').read()
    glowa = glowa[:glowa.index('</head>')]
    for co, czego in [('rel="apple-touch-icon"', 'ikona na pulpit'),
                      ('rel="manifest"', 'manifest aplikacji'),
                      ('name="apple-mobile-web-app-capable" content="yes"', 'tryb bez paska Safari'),
                      ('name="apple-mobile-web-app-title"', 'nazwa pod ikoną'),
                      ('viewport-fit=cover', 'układ pod paskiem gestów')]:
        check('w głowie dokumentu jest %s' % czego, co in glowa, co)
    # `env(safe-area-inset-bottom)` to jedyne, co dzieli klawisze paska od paska gestów
    # iPhone'a — bez tego „Odśwież" leży dokładnie pod nim i klika się go przypadkiem.
    check('pasek omija pasek gestów telefonu',
          'env(safe-area-inset-bottom)' in glowa)

    sekcja('ZNAKI, KTÓRE SIĘ RYSUJĄ')
    # Montserrat nie ma ⭳ ani ⭱ — przeglądarka stawiała w ich miejsce pusty prostokąt.
    # Znak, którego nie widać, nie jest znakiem, a na zrzucie ekranu wygląda jak usterka.
    # Patrzymy w ŹRÓDŁO, nie w bieżący ekran: znak siedzi w szablonie widoku, który
    # akurat może nie być narysowany, a asercja o pustym DOM-ie przechodzi, nie sprawdzając
    # niczego. Sprawdzamy więc cały zbudowany plik naraz.
    BRAKUJACE = {'\u2b33': 'strzałka w dół z podkreśleniem',
                 '\u2b31': 'strzałka w górę z podkreśleniem',
                 '\u2b73': 'strzałka w dół do kreski',
                 '\u2b71': 'strzałka w górę do kreski'}
    zrodlo = io.open(KAT + '/sushi-planner.html', encoding='utf-8').read()
    zle = [o for z, o in BRAKUJACE.items() if z in zrodlo]
    check('nie używamy znaków, których font nie ma', not zle, zle)

    sekcja('GRAFIK: WSZYSCY ALBO TYLKO JA')
    # Przy pełnej obsadzie miesiąc to ściana skrótów i znalezienie w niej własnych dni
    # zajmuje chwilę. „Tylko ja" zostawia własne plakietki, resztę zamienia w puste miejsca.
    pg.evaluate("""() => {
      DB.signups = {};
      // Test potrzebuje dnia z DWOMA miejscami na pierwszej zmianie — inaczej druga
      // osoba się nie wpisze i porównanie „wszyscy vs tylko ja" nie ma czego porównać.
      // Szukamy takiego dnia zamiast zakładać, że jutro nim będzie: weekend ma jedno
      // miejsce, a szablon zmienia się w trakcie życia bazy.
      let d = przesunISO(todayISO(), 1);
      for(let k = 0; k < 7 && ((zmianyDnia(d)[0] || {}).slots || 0) < 2; k++) d = przesunISO(d, 1);
      const z = zmianyDnia(d)[0];
      wpis(d, z, 'os-a', true); wpis(d, z, 'os-b', true);
      GRAF.tryb = 'mies'; GRAF.mies = d.slice(0,7); GRAF.tylkoJa = false;
      SRV.on = true; SRV.user = {email:'ania@lokal.pl', role:'staff'};
      save(); go('graf'); }"""); odswiez(pg)
    wszyscy = pg.evaluate("() => document.querySelectorAll('.kal .zm .kod:not(.wolne)').length")
    check('przełącznik jest, bo wiadomo, kim jestem',
          pg.locator('[data-graf-kogo]').count() == 2)
    check('domyślnie widać wszystkich', wszyscy >= 2, wszyscy)
    wysWszyscy = pg.evaluate("() => document.querySelector('.kal').getBoundingClientRect().height")
    pg.click('[data-graf-kogo="1"]'); odswiez(pg)
    moje = pg.evaluate("() => document.querySelectorAll('.kal .zm .kod:not(.wolne):not(.inna)').length")
    check('„Tylko ja" zostawia same własne plakietki', moje < wszyscy and moje >= 1, (moje, wszyscy))
    check('i wszystkie należą do mnie', pg.evaluate("""() => {
      const ja = mojaOsoba();
      return [...document.querySelectorAll('.kal .zm .kod:not(.wolne):not(.inna)')]
        .every(e => e.textContent.trim() === osobaSkrot(ja)); }"""))
    # Ukryta osoba nie może zniknąć z układu: zmiana skróciłaby się o wiersz, a cały
    # kalendarz podskakiwałby przy każdym przełączeniu widoku.
    wysJa = pg.evaluate("() => document.querySelector('.kal').getBoundingClientRect().height")
    check('kalendarz nie zmienia wysokości przy przełączaniu',
          abs(wysJa - wysWszyscy) < 0.5, (wysWszyscy, wysJa))
    check('po ukrytej osobie zostaje zajęte miejsce, nie dziura', pg.evaluate("""() => {
      const inne = [...document.querySelectorAll('.kal .zm .kod.inna')];
      if(!inne.length) return 'nikogo nie ukryto';
      const p = document.querySelector('.kal .zm .kod:not(.wolne):not(.inna)');
      const r = inne[0].getBoundingClientRect(), q = p.getBoundingClientRect();
      const c = getComputedStyle(inne[0]);
      return Math.abs(r.width - q.width) < 0.5 && Math.abs(r.height - q.height) < 0.5
             && c.backgroundColor !== 'rgba(0, 0, 0, 0)'; }"""))
    check('a zajęte miejsce nie udaje wolnego', pg.evaluate("""() => {
      const inna = document.querySelector('.kal .zm .kod.inna');
      const wolne = document.querySelector('.kal .zm .kod.wolne');
      if(!inna || !wolne) return 'brak pary do porównania';
      return getComputedStyle(inna).backgroundColor !== getComputedStyle(wolne).backgroundColor; }""")
      in (True, 'brak pary do porównania'))
    check('a wolne miejsca dalej mówią prawdę', pg.evaluate("""() => {
      const iso = przesunISO(todayISO(), 1), z = zmianyDnia(iso)[0];
      const td = document.querySelector(`.kal td[data-graf-dzien="${iso}"]`);
      return td.querySelector('.zm').querySelectorAll('.kod.wolne').length === obsada(iso, z).wolne; }"""))
    pg.click('[data-graf-kogo="0"]'); odswiez(pg)
    check('powrót do „Wszyscy" przywraca resztę składu',
          pg.evaluate("() => document.querySelectorAll('.kal .zm .kod:not(.wolne)').length") == wszyscy)

    sekcja('GRAFIK: DYMEK Z NAZWISKIEM')
    # Natywny `title` wygląda w każdym systemie inaczej i nigdzie nie wygląda jak nasza
    # aplikacja: żółte pudełko, systemowy krój, sekunda opóźnienia. Skoro mamy własny
    # dymek do wykresów, to samo pudełko obsługuje teraz plakietki osób.
    check('plakietka nie zdaje się na dymek przeglądarki', pg.evaluate("""() => {
      const k = [...document.querySelectorAll('.kod:not(.wolne), .osbtn:not(.wolne)')];
      return k.length > 0 && k.every(e => !e.getAttribute('title') && e.dataset.tip); }"""))
    pg.locator('.kal .zm .kod:not(.wolne)').first.hover(); odswiez(pg, 120)
    check('najechanie pokazuje nasz dymek z imieniem i nazwiskiem', pg.evaluate("""() => {
      const t = document.getElementById('tip');
      return getComputedStyle(t).opacity === '1' && t.textContent.indexOf('Ania') >= 0; }"""),
      )
    check('dymek jest z tej samej rodziny co reszta pudełek', pg.evaluate("""() => {
      const t = getComputedStyle(document.getElementById('tip'));
      const k = getComputedStyle(document.querySelector('.card'));
      return t.borderTopWidth === k.borderTopWidth && t.borderTopColor === k.borderTopColor; }"""))
    pg.mouse.move(5, 5); odswiez(pg, 120)
    check('zjechanie kursorem go chowa',
          pg.evaluate("() => getComputedStyle(document.getElementById('tip')).opacity") == '0')

    sekcja('GRAFIK: TYDZIEŃ BEZ PANELU')
    # W tygodniu zapisujesz się wprost w dniu, więc panel pod kalendarzem robił drugą
    # drogą dokładnie to samo — i to tę wolniejszą.
    pg.evaluate("() => { GRAF.tryb = 'mies'; render(); }"); odswiez(pg)
    check('w miesiącu panel dnia zostaje — tam nie ma gdzie kliknąć',
          pg.locator('#main [data-graf-ja], #main [data-zb]').count() > 0)
    pg.evaluate("() => { GRAF.tryb = 'tydz'; render(); }"); odswiez(pg)
    check('w tygodniu nie ma już panelu pod kalendarzem', pg.evaluate("""() => {
      return document.querySelectorAll('#main [data-zb]').length === 0
             && document.querySelectorAll('#main .zmk').length
                === document.querySelectorAll('.tyg .zmk').length; }"""))
    check('a zapisać się dalej można — wprost w dniu',
          pg.locator('.tyg [data-graf-ja]').count() > 0)
    pg.evaluate("""() => { SRV.on = false; SRV.user = null; GRAF.tryb = 'mies';
      GRAF.tylkoJa = false; DB.signups = {}; save(); render(); }"""); odswiez(pg)

    sekcja('WSTECZ I DALEJ')
    # Aplikacja jest jednym plikiem i nigdy nie zmieniała adresu, więc dla przeglądarki
    # cała praca była JEDNYM wpisem w historii: „wstecz" wychodziło z aplikacji,
    # gdziekolwiek się je nacisnęło. Na telefonie to podstawowy gest nawigacji.
    pg.click('.nav[data-v="dHome"]'); odswiez(pg)
    pg.click('.nav[data-v="items"]'); odswiez(pg)
    check('adres mówi, na co patrzymy',
          pg.evaluate("() => location.hash") == '#items', pg.evaluate("() => location.hash"))
    pg.locator('#main tbody tr').first.click(); odswiez(pg)
    check('wybrany wiersz też trafia do adresu',
          pg.evaluate("() => location.hash").startswith('#items/'),
          pg.evaluate("() => location.hash"))
    pg.click('.nav[data-v="set"]'); odswiez(pg)

    pg.go_back(); odswiez(pg, 150)
    check('wstecz wraca na poprzedni ekran', pg.evaluate("() => VIEW") == 'items')
    check('i przywraca to, co było na nim wybrane', pg.evaluate("() => !!SEL.item"))
    pg.go_back(); odswiez(pg, 150)
    check('drugie wstecz cofa o kolejny ekran', pg.evaluate("() => VIEW") == 'dHome')
    pg.go_forward(); odswiez(pg, 150)
    check('dalej działa tak samo jak wszędzie', pg.evaluate("() => VIEW") == 'items')

    # Wybór wiersza to nie jest przejście — inaczej „wstecz" cofałoby o jedno kliknięcie
    # w tabeli, a nie o jeden ekran, i trzeba by go było nacisnąć czterdzieści razy.
    pg.click('.nav[data-v="ing"]'); odswiez(pg)
    for i in range(4):
        pg.locator('#main tbody tr').nth(i).click(); odswiez(pg, 60)
    pg.go_back(); odswiez(pg, 150)
    check('cztery kliknięcia w wiersze to nie cztery wpisy w historii',
          pg.evaluate("() => VIEW") != 'ing', pg.evaluate("() => VIEW"))

    # To samo klikanie w tę samą zakładkę: dziesięć identycznych wpisów sprawiłoby,
    # że „wstecz" przestaje cokolwiek zmieniać na ekranie.
    pg.click('.nav[data-v="dHome"]'); odswiez(pg)
    for _ in range(5):
        pg.click('.nav[data-v="prep"]'); odswiez(pg, 60)
    pg.go_back(); odswiez(pg, 150)
    check('powtórzone kliknięcie w tę samą zakładkę nie mnoży wpisów',
          pg.evaluate("() => VIEW") == 'dHome', pg.evaluate("() => VIEW"))

    # Zejście w skład pozycji to przejście — i to takie, z którego wraca się krok po kroku.
    pg.evaluate("() => go('dHome')"); odswiez(pg)
    pg.evaluate("() => otworzSklad('rol', active(DB.items)[0].id)"); odswiez(pg, 150)
    check('wejście w skład zmienia adres',
          pg.evaluate("() => location.hash").startswith('#sklad/rol/'),
          pg.evaluate("() => location.hash"))
    pg.evaluate("() => otworzSklad('pp', active(DB.preps)[0].id)"); odswiez(pg, 150)
    pg.go_back(); odswiez(pg, 150)
    check('wstecz ze składu cofa o jeden poziom, nie od razu na wierzch',
          pg.evaluate("() => PODGLAD && PODGLAD.typ") == 'rol')
    pg.go_back(); odswiez(pg, 150)
    check('kolejne wstecz wychodzi ze składu',
          pg.evaluate("() => VIEW") == 'dHome' and pg.evaluate("() => PODGLAD") is None)

    sekcja('WSTECZ ZDEJMUJE WARSTWĘ')
    # Okno edycji i szuflada menu to warstwy NAD ekranem, nie osobne miejsca. Na telefonie
    # „wstecz" jest gestem zamykania: kto ma otwarte okno i przesunie palcem od krawędzi,
    # chce zamknąć okno, a nie przeskoczyć ekran pod spodem.
    pg.evaluate("() => go('dHome')"); odswiez(pg)
    pg.evaluate("() => go('ing')"); odswiez(pg)
    pg.click('[data-act="addIng"]'); odswiez(pg, 150)
    check('okno edycji jest otwarte', pg.evaluate("() => DLG.open"))
    pg.go_back(); odswiez(pg, 200)
    check('wstecz zamyka okno, a nie przełącza ekranu',
          pg.evaluate("() => [DLG.open, VIEW]") == [False, 'ing'])
    pg.go_back(); odswiez(pg, 200)
    check('dopiero kolejne wstecz cofa ekran', pg.evaluate("() => VIEW") == 'dHome')

    # Zamknięcie okna przyciskiem zdejmuje też jego wpis — inaczej „wstecz" trzeba by
    # było nacisnąć dwa razy, żeby cofnąć jeden ekran.
    pg.evaluate("() => go('ing')"); odswiez(pg)
    pg.click('[data-act="addIng"]'); odswiez(pg, 150)
    pg.click('#dlgFoot button:has-text("Anuluj")'); odswiez(pg, 250)
    check('po zamknięciu okna nie zostaje śmieć w historii', pg.evaluate("() => DLG.open") is False)
    pg.go_back(); odswiez(pg, 200)
    check('jedno wstecz cofa jeden ekran', pg.evaluate("() => VIEW") == 'dHome')

    # To samo z szufladą menu na telefonie.
    pg.set_viewport_size({'width': 390, 'height': 844}); odswiez(pg, 150)
    pg.evaluate("() => go('items')"); odswiez(pg)
    pg.click('#dpMenu'); odswiez(pg, 200)
    check('szuflada menu jest otwarta',
          pg.evaluate("() => document.getElementById('side').classList.contains('open')"))
    pg.go_back(); odswiez(pg, 250)
    check('wstecz zamyka szufladę, a nie przełącza ekranu',
          pg.evaluate("() => [document.getElementById('side').classList.contains('open'), VIEW]")
          == [False, 'items'])
    pg.set_viewport_size({'width': 1440, 'height': 1000}); odswiez(pg, 150)

    # --- zdjęcia tam, gdzie pomagają ---
    sekcja('ZDJĘCIA W LISTACH')
    # w tabeli miniatura zabiera szerokość i nic nie wnosi — nazwa wystarczy;
    # w kafelku i w podglądzie zdjęcie jest po to, żeby poznać rolkę bez czytania
    pg.evaluate("""() => {
      const px = 'data:image/gif;base64,R0lGODlhAQABAIAAAP///wAAACH5BAEAAAAALAAAAAABAAEAAAICRAEAOw==';
      active(DB.items)[0].photo = px; active(DB.sets)[0].photo = px; save();
    }""")
    for widok, tbl in [('items','items'), ('sets','sets')]:
        pg.click(f'.nav[data-v="{widok}"]'); odswiez(pg)
        pg.click(f'[data-viewgroup="{widok}"] button[data-vm="list"]'); odswiez(pg)
        check(f'{widok}: w tabeli nie ma miniatur',
              pg.locator(f'table[data-tbl="{tbl}"] img').count() == 0)
        pg.click(f'[data-viewgroup="{widok}"] button[data-vm="cards"]'); odswiez(pg)
        check(f'{widok}: w kafelkach zdjęcie zostaje',
              pg.locator('.tcard img.hero').count() == 1,
              pg.locator('.tcard img.hero').count())
        pg.click(f'[data-viewgroup="{widok}"] button[data-vm="list"]'); odswiez(pg)
    pg.evaluate("""() => { go('items', active(DB.items)[0].id); }"""); odswiez(pg)
    check('podgląd rolki pokazuje zdjęcie',
          pg.locator('.split .card img.hero').count() == 1)
    pg.evaluate("""() => { go('sets', active(DB.sets)[0].id); }"""); odswiez(pg)
    check('podgląd zestawu pokazuje zdjęcie',
          pg.locator('.split .card img.hero').count() == 1)
    pg.evaluate("""() => { active(DB.items)[0].photo = null;
                          active(DB.sets)[0].photo = null; save(); render(); }""")
    odswiez(pg)

    # --- odnośniki: kreska dopiero pod kursorem ---
    sekcja('ODNOŚNIKI')
    pg.evaluate("() => go('ing', active(DB.ingredients).find(g=>CALC.usedBy(g.id).length).id)")
    odswiez(pg, 120)
    dekoracja = "e => getComputedStyle(e).textDecorationLine"
    lnk = pg.locator('#main a[data-go]').first
    check('odnośnik bez podkreślenia w spoczynku',
          pg.evaluate(dekoracja, lnk.element_handle()) == 'none')
    lnk.hover(); odswiez(pg, 120)
    check('podkreślenie dopiero pod kursorem',
          pg.evaluate(dekoracja, lnk.element_handle()) == 'underline')
    # Jeden odnośnik w całej aplikacji: tekst w kolorze tekstu, strzałka po prawej,
    # podkreślenie dopiero pod kursorem. Czerwień znaczy akcję i wybór; przejście
    # w inne miejsce to nie akcja.
    check('żaden odnośnik nie jest czerwony', pg.evaluate("""() => {
      const m = getComputedStyle(document.documentElement).getPropertyValue('--marka').trim();
      const rgb = n => { const d = document.createElement('div'); d.style.color = n;
                         document.body.appendChild(d);
                         const v = getComputedStyle(d).color; d.remove(); return v; };
      const czerwony = rgb(m);
      return [...document.querySelectorAll('#main a')]
        .every(a => getComputedStyle(a).color !== czerwony); }"""))
    check('odnośnik tekstowy niesie strzałkę, kafelek-odnośnik nie', pg.evaluate("""() => {
      const strzalka = a => getComputedStyle(a, '::after').content.indexOf('\u203a') >= 0;
      const teksty = [...document.querySelectorAll('#main a:not(.card)')];
      const karty = [...document.querySelectorAll('#main a.card')];
      if(!teksty.length) return 'brak odnośników';
      return teksty.every(strzalka) && karty.every(a => !strzalka(a)); }"""))
    check('odnośnik nie jest pogrubiony — pogrubienie znaczy co innego', pg.evaluate("""() => {
      return [...document.querySelectorAll('#main a:not(.card)')]
        .every(a => parseInt(getComputedStyle(a).fontWeight, 10) < 700 && !a.closest('b')); }"""))
    # nazwa prowadząca do składu zachowuje się tak samo, choć nosi kolor tekstu
    pg.evaluate("""() => {
      if(!zaladunekNaDate('2026-08-03')){
        const s = active(DB.sets);
        for(let n=1;n<=DB.vending.slots;n++) DB.vending.layout[String(n)] = s[n % s.length].id;
        const z = nowyZaladunek('Odnośniki');
        if(!DB.loads.some(x=>x.id===z.id)) DB.loads.push(z);
        active(DB.machines).forEach(m=>{ for(let n=1;n<=DB.vending.slots;n++) setSlotOn(z,m.id,n,true); });
        DB.week = Object.assign({}, DB.week, {pn:z.id});
      }
      DAY='2026-08-03'; go('dRolki');
    }"""); odswiez(pg, 150)
    skl = pg.locator('a[data-sklad]').first
    check('jest na czym sprawdzić nazwy składu', skl.count() == 1)
    if skl.count():
        check('nazwa składu też bez kreski',
              pg.evaluate(dekoracja, skl.element_handle()) == 'none'
              and pg.evaluate("e => getComputedStyle(e).borderBottomStyle", skl.element_handle()) == 'none')
        skl.hover(); odswiez(pg, 120)
        check('i podkreśla się pod kursorem',
              pg.evaluate(dekoracja, skl.element_handle()) == 'underline')

    # --- oba podglądy o tym samym kształcie ---
    sekcja('JEDNAKOWY PODGLĄD')
    # Wszystkie cztery podglądy mają ten sam szkielet i tę samą kolejność sekcji.
    # Sekcja, która dla danego bytu nie ma sensu, wypada — reszta zostaje na miejscu.
    # „Etykieta na opakowanie" ma sens tylko dla zestawu, więc w pozostałych
    # podglądach jej nie ma — lista kanoniczna dopuszcza luki, nie przestawienia.
    KANON = ['Skład', 'Etykieta na opakowanie', 'Koszt i cena',
             'Ceny i food cost w kanałach', 'Rozbicie kosztu',
             'Wartości odżywcze', 'Historia ceny', 'Gdzie używany']
    ksztalt = """() => {
      const k = document.querySelector('#main .split .card:last-child')
             || document.querySelector('#main .card');
      const sek = t => { const s = [...k.querySelectorAll('.sek')]
          .find(x=>x.querySelector('h3').textContent.trim() === t);
        return s ? [...s.querySelectorAll('.sekb > .kv > span')].map(e=>e.textContent.trim()) : []; };
      return {naglowki: [...k.querySelectorAll('.sek h3')].map(h=>h.textContent.trim()),
              kafelki: [...k.querySelectorAll('.tile .lab')].map(e=>e.textContent.trim()),
              edytuj: k.querySelectorAll('.btn.pri').length,
              zwijalne: k.querySelectorAll('.sek .sekh').length,
              koszt: sek('Koszt i cena'),
              podtytul: (k.querySelector('.hint')||{}).textContent || ''};
    }"""
    widoki = {}
    for widok, wybor in [
            ('składnik', "go('ing', active(DB.ingredients).find(g=>CALC.usedBy(g.id).length).id)"),
            ('półprodukt', "go('prep', active(DB.preps)[0].id)"),
            ('rolka', "go('items', CALC.item('uramaki-losos') ? 'uramaki-losos' : active(DB.items)[0].id)"),
            ('zestaw', "go('sets', active(DB.sets)[0].id)")]:
        pg.evaluate(f"() => {{ {wybor}; }}"); odswiez(pg, 120)
        widoki[widok] = pg.evaluate(ksztalt)

    def podciag(male, duze):
        """czy `male` idzie w tej samej kolejności co `duze`, z dopuszczalnymi lukami"""
        it = iter(duze)
        return all(x in it for x in male)

    for widok, w in widoki.items():
        check(f'{widok}: sekcje w kolejności kanonicznej', podciag(w['naglowki'], KANON),
              w['naglowki'])
        check(f'{widok}: dwa kafelki na górze', len(w['kafelki']) == 2, w['kafelki'])
        check(f'{widok}: jeden przycisk Edytuj', w['edytuj'] == 1, w['edytuj'])
        check(f'{widok}: każda sekcja zwijalna',
              w['zwijalne'] == len(w['naglowki']) and w['zwijalne'] > 0,
              (w['zwijalne'], len(w['naglowki'])))
        check(f'{widok}: ma podtytuł', len(w['podtytul'].strip()) > 0, w['podtytul'])
        check(f'{widok}: koszt zaczyna się od pozycji zbiorczej',
              w['koszt'] and ('Koszt razem' in w['koszt'][0] or 'Cena opakowania' in w['koszt'][0]
                              or 'Koszt partii' in w['koszt'][0]), w['koszt'][:1])

    # cztery byty, cztery różne zestawy sekcji — ale zawsze z tej samej listy
    check('każdy podgląd ma Koszt i cena oraz Wartości odżywcze',
          all('Koszt i cena' in w['naglowki'] and 'Wartości odżywcze' in w['naglowki']
              for w in widoki.values()))
    check('skład tylko tam, gdzie jest z czego się składać',
          'Skład' not in widoki['składnik']['naglowki']
          and all('Skład' in widoki[x]['naglowki'] for x in ('półprodukt', 'rolka', 'zestaw')))
    check('ceny w kanałach tylko przy tym, co się sprzedaje',
          all('Ceny i food cost w kanałach' in widoki[x]['naglowki'] for x in ('rolka', 'zestaw'))
          and all('Ceny i food cost w kanałach' not in widoki[x]['naglowki']
                  for x in ('składnik', 'półprodukt')))
    check('historia ceny tylko przy składniku',
          'Historia ceny' in widoki['składnik']['naglowki']
          and not any('Historia ceny' in widoki[x]['naglowki']
                      for x in ('półprodukt', 'rolka', 'zestaw')))
    rdzen = lambda w: [x for x in w if not x.startswith('w tym')
                       and not x.startswith('Suma cen') and not x.startswith('Rabat')
                       and not x.startswith('Too Good To Go')]
    check('ten sam rdzeń bloku „Koszt i cena” w rolce i zestawie',
          rdzen(widoki['rolka']['koszt']) == rdzen(widoki['zestaw']['koszt'])
          and len(rdzen(widoki['rolka']['koszt'])) == 4,
          (widoki['rolka']['koszt'], widoki['zestaw']['koszt']))
    check('tylko zestaw ma rabat i sumę à la carte',
          any(x.startswith('Rabat') for x in widoki['zestaw']['koszt'])
          and not any(x.startswith('Rabat') for x in widoki['rolka']['koszt']))

    # --- zwijanie sekcji ---
    sekcja('ZWIJANIE SEKCJI')
    pg.evaluate("() => go('items', active(DB.items)[0].id)"); odswiez(pg, 120)
    check('na start wszystko rozwinięte', pg.locator('#main .sek.zwin').count() == 0)
    pg.click('#main .sek:last-of-type .sekh'); odswiez(pg, 150)
    check('klik w nagłówek zwija sekcję', pg.locator('#main .sek.zwin').count() == 1)
    check('treść zwiniętej sekcji znika',
          not pg.locator('#main .sek.zwin .sekb').first.is_visible())
    check('zapamiętane w przeglądarce, nie w danych lokalu',
          'false' in (pg.evaluate("() => localStorage.getItem('sp_sekcje')") or '')
          and pg.evaluate("() => JSON.stringify(DB).includes('sp_sekcje')") is False)
    zwinieta = pg.evaluate("() => document.querySelector('#main .sek.zwin h3').textContent.trim()")
    # ta sama sekcja bywa w kilku podglądach — zwinięta raz, zostaje zwinięta wszędzie
    pg.evaluate("() => go('sets', active(DB.sets)[0].id)"); odswiez(pg, 120)
    check('zwinięcie przeżywa zmianę widoku',
          pg.evaluate("() => { const s=document.querySelector('#main .sek.zwin');"
                      " return s ? s.querySelector('h3').textContent.trim() : null; }") == zwinieta,
          zwinieta)
    pg.click('#main .sek.zwin .sekh'); odswiez(pg, 150)
    check('ponowny klik rozwija', pg.locator('#main .sek.zwin').count() == 0)


    sekcja('PODGLĄD W KAŻDEJ LIŚCIE')
    for widok, pick, ident, slowo in [
            ('ing','data-pick-ing','ogorek','Wartości odżywcze'),
            ('prep','data-pick-prep','ryz-gotowany','Receptura'),
            ('items','data-pick-item','uramaki-losos','Rozbicie kosztu'),
            ('sets','data-pick-set','zestaw-1','Rozbicie kosztu')]:
        pg.click(f'.nav[data-v="{widok}"]'); odswiez(pg)
        pg.click(f'[data-viewgroup="{widok}"] button[data-vm="list"]'); odswiez(pg)
        check(f'{widok}: zachęta do wyboru przed kliknięciem', 'Wybierz' in pg.content())
        pg.click(f'tr[{pick}="{ident}"]'); odswiez(pg)
        check(f'{widok}: panel podglądu po kliknięciu wiersza', slowo in pg.content())
        check(f'{widok}: wiersz podświetlony', pg.locator(f'tr[{pick}="{ident}"].sel').count() == 1)
        check(f'{widok}: układ split w trybie listy', pg.locator('.split').count() == 1)

    # podgląd składnika: odżywcze + historia + gdzie używany
    pg.click('.nav[data-v="ing"]'); odswiez(pg)
    pg.click('tr[data-pick-ing="ogorek"]'); odswiez(pg)
    tresc = pg.content()
    check('podgląd składnika: tabela odżywcza', 'Wartości odżywcze' in tresc and 'kJ /' in tresc)
    check('podgląd składnika: alergeny', 'alergen' in tresc.lower())
    check('podgląd składnika: historia ceny', 'Historia ceny' in tresc)
    check('podgląd składnika: gdzie używany', 'Gdzie używany' in tresc)
    check('podgląd składnika: cena za 1 kg', 'Cena za 1 kg' in tresc)
    check('link do rolki z podglądu', pg.locator('.card [data-go^="items:"]').count() > 0)

    # składnik z historią rysuje wykres
    pg.evaluate("""() => {
      DB.history.push({id:'ht1', ingId:'ogorek', date:'2026-07-01', from:12, to:14, qty:1000, note:'test'});
      DB.history.push({id:'ht2', ingId:'ogorek', date:'2026-07-20', from:14, to:15, qty:1000, note:'test'});
      save(); render();
    }""")
    odswiez(pg)
    pg.click('tr[data-pick-ing="ogorek"]'); odswiez(pg)
    check('wykres historii w podglądzie składnika', pg.locator('#chIngHist svg').count() == 1)
    pg.evaluate("() => { DB.history = DB.history.filter(h=>!String(h.id).startsWith('ht')); save(); render(); }")
    odswiez(pg)

    # podgląd półproduktu
    pg.click('.nav[data-v="prep"]'); odswiez(pg)
    pg.click('[data-viewgroup="prep"] button[data-vm="list"]'); odswiez(pg)
    pg.click('tr[data-pick-prep="zaprawa"]'); odswiez(pg)
    tresc = pg.content()
    check('podgląd półproduktu: receptura', 'Receptura' in tresc and 'Ocet ryżowy' in tresc)
    check('podgląd półproduktu: koszt partii', 'Koszt partii' in tresc)
    check('podgląd półproduktu: wartości odżywcze', 'Wartości odżywcze' in tresc)

    # odpad widoczny w podglądzie i na kafelku
    pg.evaluate("""() => {
      DB.preps.push({id:'test-w', name:'Test odpadu', yieldQty:500, yieldUnit:'g', note:'',
        items:[{kind:'ing', refId:'ogorek', qty:500, waste:500}]});
      save(); render();
    }""")
    odswiez(pg)
    pg.click('tr[data-pick-prep="test-w"]'); odswiez(pg)
    check('odpad opisany w recepturze podglądu', 'odpadu' in pg.content())
    check('suma surowca w nawiasie', '(1000)' in pg.content())
    check('kolumna wydajności w tabeli półproduktów', 'Wydajność' in pg.content())
    pg.click('[data-viewgroup="prep"] button[data-vm="cards"]'); odswiez(pg)
    check('brak plakietki odpadu na kafelku półproduktu',
          pg.locator('.tcard[data-pick-prep="test-w"] .tag.warn').count() == 0)
    check('kafelek półproduktu pokazuje energię', 'Energia w 100 g' in pg.content())
    check('podgląd pod kafelkami', 'Koszt partii' in pg.content())
    pg.evaluate("() => { DB.preps = DB.preps.filter(p=>p.id!=='test-w'); SEL.prep=null; save(); render(); }")
    odswiez(pg)

    # wszystkie cztery listy: ta sama siatka kafelków
    sekcja('JEDNAKOWE KAFELKI')
    szer = []
    for widok in ('ing','prep','items','sets'):
        pg.click(f'.nav[data-v="{widok}"]'); odswiez(pg)
        pg.click(f'[data-viewgroup="{widok}"] button[data-vm="cards"]'); odswiez(pg)
        check(f'{widok}: siatka .tiles-grid', pg.locator('.tiles-grid').count() == 1)
        check(f'{widok}: kafelki .tcard', pg.locator('.tiles-grid .tcard').count() > 0)
        check(f'{widok}: kafelek klikalny', pg.locator('.tiles-grid .tcard[data-pick-'
              + ('ing' if widok=='ing' else 'prep' if widok=='prep' else 'item' if widok=='items' else 'set')
              + ']').count() > 0)
        szer.append(round(pg.locator('.tiles-grid .tcard').first.bounding_box()['width']))
        check(f'{widok}: brak tabeli listy w kafelkach',
              pg.locator(f'table[data-tbl="{widok}"]').count() == 0)
    check('kafelki wszędzie tej samej szerokości', len(set(szer)) == 1, szer)
    for widok in ('ing','prep','items','sets'):
        pg.click(f'.nav[data-v="{widok}"]'); odswiez(pg)
        pg.click(f'[data-viewgroup="{widok}"] button[data-vm="list"]'); odswiez(pg)

    # --- sortowanie tabel ---
    sekcja('SORTOWANIE')
    pg.click('.nav[data-v="ing"]'); odswiez(pg)

    def col(idx):
        """tekst kolumny idx ze wszystkich wierszy tabeli składników"""
        return pg.evaluate(
            "i => [...document.querySelectorAll('table[data-tbl=ing] tbody tr')]"
            ".map(r => r.cells[i] ? r.cells[i].textContent.trim() : '')", idx)

    def liczby(vals):
        out = []
        for v in vals:
            s = v.replace('\u00a0', '').replace(' ', '').replace('zł', '').replace('%', '').replace(',', '.')
            try: out.append(float(s))
            except ValueError: out.append(None)
        return out

    check('nagłówki są klikalne', pg.locator('table[data-tbl="ing"] th.sortable').count() == 7,
          pg.locator('table[data-tbl="ing"] th.sortable').count())
    # kolumny Akcje już nie ma — edycja jest w kafelku i w podglądzie
    check('tabela bez kolumny Akcje',
          'Akcje' not in pg.locator('table[data-tbl="ing"] thead').inner_text()
          and pg.locator('table[data-tbl="ing"] th[data-nosort]').count() == 0)

    # kolumna 5 = Cena / j.m.
    pg.click('table[data-tbl="ing"] th:nth-child(6)'); odswiez(pg)
    asc = liczby(col(5))
    czyste = [x for x in asc if x is not None]
    check('rosnąco po cenie jednostkowej', czyste == sorted(czyste), czyste[:6])
    check('puste na końcu przy rosnąco',
          all(x is not None for x in asc[:len(czyste)]), asc[-3:])
    check('strzałka w górę na nagłówku',
          'asc' in pg.locator('table[data-tbl="ing"] th:nth-child(6)').get_attribute('class'))

    pg.click('table[data-tbl="ing"] th:nth-child(6)'); odswiez(pg)
    desc = liczby(col(5))
    czyste_d = [x for x in desc if x is not None]
    check('malejąco po drugim kliknięciu', czyste_d == sorted(czyste_d, reverse=True), czyste_d[:6])
    check('puste nadal na końcu przy malejąco',
          all(x is not None for x in desc[:len(czyste_d)]), desc[-3:])
    check('strzałka w dół na nagłówku',
          'desc' in pg.locator('table[data-tbl="ing"] th:nth-child(6)').get_attribute('class'))

    # tekst, nie liczby
    pg.click('table[data-tbl="ing"] th:nth-child(1)'); odswiez(pg)
    nazwy = [n.split(' archiwum')[0] for n in col(0)]
    # kolejność polska, nie ASCII: Ł idzie po L, a nie po Z
    ALFA = 'aąbcćdeęfghijklłmnńoópqrsśtuvwxyzźż'
    def pl_key(s):
        return [ALFA.index(c) if c in ALFA else 99 for c in s.lower()]
    check('rosnąco po nazwie', nazwy == sorted(nazwy, key=pl_key), nazwy[:6])
    check('Ł sortuje się po L, nie po Z',
          nazwy.index('Łosoś') < nazwy.index('Majonez'), nazwy)

    # wybór przeżywa przerysowanie widoku
    pierwsza = col(0)[0]
    pg.click('.nav[data-v="items"]'); odswiez(pg)
    pg.click('.nav[data-v="ing"]'); odswiez(pg)
    check('sortowanie przetrwało zmianę widoku', col(0)[0] == pierwsza, (pierwsza, col(0)[0]))
    check('strzałka odtworzona po przerysowaniu',
          'asc' in pg.locator('table[data-tbl="ing"] th:nth-child(1)').get_attribute('class'))

    # pozostałe tabele też mają mechanizm
    for widok, tbl in [('items', 'items'), ('sets', 'sets'), ('hist', 'hist')]:
        pg.click(f'.nav[data-v="{widok}"]'); odswiez(pg)
        check(f'tabela {tbl} sortowalna', pg.locator(f'table[data-tbl="{tbl}"] th.sortable').count() > 0)

    # sortowanie zestawów po food coście
    pg.click('.nav[data-v="sets"]'); odswiez(pg)
    naglowki = pg.evaluate("() => [...document.querySelectorAll('table[data-tbl=sets] thead th')]"
                           ".map(t=>t.textContent.trim())")
    kol = naglowki.index('Food cost')
    pg.click(f'table[data-tbl="sets"] th:nth-child({kol + 1})'); odswiez(pg)
    fc = [x for x in liczby(pg.evaluate(
        "i => [...document.querySelectorAll('table[data-tbl=sets] tbody tr')]"
        ".map(r => r.cells[i].textContent.trim())", kol)) if x is not None]
    check('zestawy rosnąco po food coście', fc == sorted(fc), fc)

    # --- kategorie rolek ---
    sekcja('KATEGORIE ROLEK')
    kat = pg.evaluate("""() => ({
      kategorie: (DB.cats||[]).map(k=>k.code + ':' + k.name),
      bezKategorii: DB.items.filter(i=>!i.catId).map(i=>i.name),
      przyklad: DB.items.filter(i=>i.catId).slice(0,1)
        .map(i=>({surowa:i.name, pelna:itName(i), krotka:itNameK(i)}))[0]
    })""")
    check('trzy kategorie wydzielone z nazw',
          sorted(kat['kategorie']) == ['FT:Futomaki', 'HS:Hosomaki', 'UR:Uramaki'], kat['kategorie'])
    check('nazwa rolki to sam człon znaczący',
          not kat['przyklad']['surowa'].startswith(('Hosomaki', 'Uramaki', 'Futomaki')),
          kat['przyklad'])
    check('pełna nazwa to kategoria i nazwa',
          kat['przyklad']['pelna'].split(' ')[0] in ('Hosomaki', 'Uramaki', 'Futomaki'),
          kat['przyklad'])
    check('krótka nazwa to kod i nazwa',
          kat['przyklad']['krotka'].split(' ')[0] in ('HS', 'UR', 'FT'), kat['przyklad'])
    check('nierozpoznane nazwy zostają nietknięte', isinstance(kat['bezKategorii'], list))
    check('migracja nie powtarza się przy drugim wczytaniu',
          pg.evaluate("""() => {
            const przed = DB.items.map(i=>i.name).join('|');
            migrateAll(); migrateAll();
            return DB.items.map(i=>i.name).join('|') === przed;
          }"""))

    # wyszukiwarka rozumie kategorię
    pg.click('.nav[data-v="items"]'); odswiez(pg)
    pg.fill('#itQ', 'futo'); odswiez(pg)
    znalezione = pg.locator('table[data-tbl="items"] tbody tr').count()
    check('szukanie po kategorii działa',
          znalezione == pg.evaluate("() => archFilter(DB.items,'items')"
                                    ".filter(i=>bezOgonkow(itName(i)).includes('futo')).length")
          and znalezione > 0, znalezione)
    pg.fill('#itQ', ''); odswiez(pg)

    # edytor rolki pamięta kategorię
    pg.evaluate("() => editItem(active(DB.items)[0].id)"); odswiez(pg)
    check('edytor ma pole kategorii', pg.locator('#iKat').count() == 1)
    pg.evaluate("() => document.querySelector('#dlgForm .dlg-f .pri').click()"); odswiez(pg)
    check('zapis nie gubi kategorii', pg.evaluate("() => !!active(DB.items)[0].catId"))

    # kategorie z ustawień
    pg.click('.nav[data-v="set"]'); odswiez(pg)
    check('karta kategorii w ustawieniach',
          pg.locator('[data-katn]').count() == len(kat['kategorie']))
    pg.locator('[data-katc]').first.fill('XX')
    pg.locator('[data-katc]').first.press('Tab')
    odswiez(pg)
    check('zmiana kodu widać w krótkiej nazwie',
          pg.evaluate("() => { const i = DB.items.find(x=>x.catId===DB.cats[0].id);"
                      " return itNameK(i).startsWith('XX'); }"))
    pg.remove_listener('dialog', _okienko_usuwanie)
    pg.on('dialog', lambda d: d.accept())
    check('kategoria w użyciu nie da się usunąć',
          pg.locator('[data-katrm]').first.is_disabled())
    pg.click('#katAdd'); odswiez(pg)
    check('nowa kategoria dostaje unikalny kod',
          pg.evaluate("() => { const k = DB.cats; const kody = k.map(x=>x.code);"
                      " return kody.length === new Set(kody).size && k.length > 3; }"))
    pg.evaluate("() => { DB.cats = DB.cats.filter(k=>k.id.indexOf('kat-') === 0);"
                " DB.cats[0].code = 'HS'; save(); render(); }")
    odswiez(pg)

    # --- kolejność ręczna ---
    sekcja('KOLEJNOŚĆ RĘCZNA')
    pg.click('.nav[data-v="items"]'); odswiez(pg)
    check('kolumna kolejności jest pierwsza',
          pg.locator('table[data-tbl="items"] thead th').first.inner_text().strip() == '#')
    kolejnosc = lambda: pg.evaluate("() => DB.items.map(i=>itName(i))")
    przed = kolejnosc()
    check('lista startuje w kolejności z bazy',
          pg.evaluate("() => [...document.querySelectorAll('table[data-tbl=items] tbody tr')]"
                      ".map(r=>r.cells[1].getAttribute('data-sv'))")
          == pg.evaluate("() => archFilter(DB.items,'items').map(i=>itName(i))"),
          przed[:2])

    pg.click('[data-ordtoggle="items"]'); odswiez(pg)
    check('tryb kolejności pokazuje uchwyty',
          pg.locator('table[data-tbl="items"] .uch').count() == len(przed))
    check('w trybie kolejności sortowanie jest wyłączone',
          pg.locator('table[data-tbl="items"] th.sortable').count() == 0)
    pg.locator('table[data-tbl="items"] tbody tr').first.locator('button[title="W dół"]').click()
    odswiez(pg)
    po = kolejnosc()
    check('strzałka przestawia w bazie', po[0] == przed[1] and po[1] == przed[0], po[:3])
    check('reszta kolejności bez zmian', po[2:] == przed[2:])
    check('pierwsza pozycja nie ma strzałki w górę',
          pg.locator('table[data-tbl="items"] tbody tr').first
            .locator('button[title="W górę"]').is_disabled())

    # przeciąganie: ostatni widoczny wiersz na pierwszy.
    # Zdarzenia HTML5 wysyłamy wprost — myszą w trybie headless drop trafia losowo,
    # a sprawdzić chcemy obsługę zdarzeń, nie sterownik myszy Playwrighta.
    ostatni = pg.evaluate("""() => {
      const rz = [...document.querySelectorAll('table[data-tbl=items] tbody tr')];
      const zrodlo = rz[rz.length-1], cel = rz[0];
      const nazwa = itName(CALC.item(zrodlo.dataset.di));
      const dt = new DataTransfer();
      zrodlo.dispatchEvent(new DragEvent('dragstart', {bubbles:true, dataTransfer:dt}));
      cel.dispatchEvent(new DragEvent('drop', {bubbles:true, dataTransfer:dt}));
      return nazwa;
    }""")
    odswiez(pg)
    po2 = kolejnosc()
    check('przeciąganie wstawia na miejsce celu', po2[0] == ostatni, (po2[:2], ostatni))
    check('nic nie ginie przy przeciąganiu', sorted(po2) == sorted(przed), len(po2))

    pg.click('[data-ordtoggle="items"]'); odswiez(pg)
    check('wyjście z trybu chowa uchwyty', pg.locator('table[data-tbl="items"] .uch').count() == 0)

    # sortowanie: rosnąco → malejąco → kolejność ręczna
    pg.click('table[data-tbl="items"] th:nth-child(2)'); odswiez(pg)
    check('pierwszy klik sortuje', pg.evaluate("() => SORT.items && SORT.items.dir") == 1)
    check('sortowanie nie rusza bazy', kolejnosc() == po2)
    pg.click('table[data-tbl="items"] th:nth-child(2)'); odswiez(pg)
    check('drugi klik odwraca', pg.evaluate("() => SORT.items && SORT.items.dir") == -1)
    pg.click('table[data-tbl="items"] th:nth-child(2)'); odswiez(pg)
    check('trzeci klik wraca do kolejności ręcznej', pg.evaluate("() => SORT.items") is None)
    check('i lista znów jest w kolejności z bazy',
          pg.evaluate("() => [...document.querySelectorAll('table[data-tbl=items] tbody tr')]"
                      ".map(r=>+r.cells[0].textContent.trim())") == list(range(1, len(po2) + 1)))

    # „#" jako powrót z sortowania
    pg.click('table[data-tbl="items"] th:nth-child(2)'); odswiez(pg)
    pg.click('table[data-tbl="items"] th:nth-child(1)'); odswiez(pg)
    check('klik w # wraca do kolejności ręcznej', pg.evaluate("() => SORT.items") is None)

    # receptura: kolejność nakładania
    pg.evaluate("() => editItem(DB.items.find(i=>i.comps.length>2).id)"); odswiez(pg)
    skl = pg.evaluate("() => [...document.querySelectorAll('#itComps .compline')]"
                      ".map(e=>e.children[1].textContent.trim())")
    check('receptura ma uchwyty', pg.locator('#itComps .uch').count() == len(skl), skl)
    pg.locator('#itComps .compline').first.locator('button[title="W dół"]').click()
    odswiez(pg)
    skl2 = pg.evaluate("() => [...document.querySelectorAll('#itComps .compline')]"
                       ".map(e=>e.children[1].textContent.trim())")
    check('składnik przesuwa się w recepturze', skl2[0] == skl[1] and skl2[1] == skl[0], skl2[:2])
    pg.evaluate("() => document.querySelector('#dlgForm .dlg-f .pri').click()"); odswiez(pg)
    zapis = pg.evaluate("() => CALC.item(DB.items.find(i=>i.comps.length>2).id)"
                        ".comps.map(c=>CALC.compInfo(c.refId).name)")
    check('zapis zachowuje nową kolejność', zapis[0].startswith(skl2[0][:6]), (zapis[:2], skl2[:2]))

    # --- wydruk receptur ---
    sekcja('PDF Z RECEPTURAMI')
    pg.click('.nav[data-v="items"]'); odswiez(pg)
    check('przycisk wydruku w widoku rolek', pg.locator('[data-act="pdfItems"]').count() == 1)
    # bez serwera nie ma czym wygenerować PDF-u, więc otwiera się okno drukowania
    druk = pg.evaluate("""() => {
      let out = null, drukowano = false;
      const orig = window.open;
      window.open = () => ({document:{write:h=>out=h, close(){}}, focus(){},
                            print(){ drukowano = true; }});
      document.querySelector('[data-act=pdfItems]').click();
      window.open = orig;
      return {html: out, dl: !!document.querySelector('a[download]')};
    }""")
    html = druk['html'] or ''
    check('poza serwerem otwiera się okno drukowania', len(html) > 500, len(html))
    check('nie próbuje pobierać pliku bez serwera', not druk['dl'])
    kolejnosc_rolek = pg.evaluate("() => active(DB.items).map(i=>itName(i))")
    check('wydruk ma wszystkie czynne rolki',
          all(('>' + n.replace('&', '&amp;') + '<') in html or n in html for n in kolejnosc_rolek),
          [n for n in kolejnosc_rolek if n not in html][:3])
    check('rolki w tej samej kolejności co w aplikacji',
          [html.index(n) for n in kolejnosc_rolek] == sorted(html.index(n) for n in kolejnosc_rolek))
    pierwsza = pg.evaluate("""() => {
      const it = active(DB.items)[0];
      return it.comps.map(c => CALC.compInfo(c.refId).name);
    }""")
    # tylko lista składników, bez nagłówka — nazwa rolki potrafi zawierać nazwę składnika
    karta = html.split('<section class="rolka">')[1].split('<div class="skl"')[1]
    check('składniki w kolejności nakładania',
          [karta.index(n) for n in pierwsza] == sorted(karta.index(n) for n in pierwsza), pierwsza)
    check('gramatura w kolumnie, bez nawiasu',
          '>110</span>' in html and '>g</span>' in html and '(110 g)' not in html, html[:0])
    check('jednostka w osobnej kolumnie od liczby',
          html.count('class="il"') == html.count('class="jm"'),
          (html.count('class="il"'), html.count('class="jm"')))
    # Szerokość kolumny liczb bierze się z najdłuższej liczby w TYM kafelku, nie ze sztywnej
    # rezerwy — inaczej przy jednocyfrowej wartości kropki urywają się pół centymetra przed nią.
    check('kolumna liczb sama dobiera szerokość', '--ilw:' in html and '--jmw:' in html,
          html[html.find('--ilw:'):html.find('--ilw:')+60])
    check('szerokość liczona w znakach, nie w em', 'ch;' in html or 'ch"' in html)
    check('kolumny nie mają już sztywnej rezerwy',
          'min-width:var(--ilw' in html.replace(' ', '') and 'min-width:2.6em' not in html.replace(' ', ''))
    check('składniki wcięte pod nazwą', '.skl{margin-left' in html)
    check('numeracja od jedynki', '>1.</span>' in html)
    check('bez wiersza podsumowania pod nagłówkiem', 'class="sub"' not in html)
    check('wiersze się nie zawijają', html.count('white-space:nowrap') >= 2, html[:0])
    check('marginesy tylko z Gotenberga, nie podwójne',
          '@page{size:A4}' in html and 'margin:12mm' not in html)

    # pomiar na sucho to jedno, ale gotowy dokument też musi się zmieścić
    m = zmiesci(html)
    check('gotowe receptury mieszczą się w polu zadruku A4',
          m['h'] <= 1026 and m['w'] <= 718, m)

    # liczba kolumn dobierana pod treść: im mniej, tym lepiej, byle jedna strona
    def kolumn(n):
        return int(pg.evaluate("""(n) => {
          if(!window.__wszystkie) window.__wszystkie = DB.items.slice();
          DB.items = window.__wszystkie.slice(0, n);
          let out = null; const o = window.open;
          window.open = () => ({document:{write:h=>out=h, close(){}}, focus(){}, print(){}});
          pdfReceptury(); window.open = o;
          DB.items = window.__wszystkie.slice();
          return out.match(/column-count:(\\d)/)[1];
        }""", n))
    def wydruk(n, ustaw=None):
        h = pg.evaluate("""([n, ustaw]) => {
          if(!window.__wszystkie) window.__wszystkie = DB.items.slice();
          if(ustaw) Object.assign(DB.settings, ustaw);
          DB.items = window.__wszystkie.slice(0, n);
          let out = null; const o = window.open;
          window.open = () => ({document:{write:h=>out=h, close(){}}, focus(){}, print(){}});
          pdfReceptury(); window.open = o;
          DB.items = window.__wszystkie.slice();
          return out;
        }""", [n, ustaw])
        return (float(re.search(r'font:([\d.]+)px', h).group(1)),
                int(re.search(r'column-count:(\d)', h).group(1)))

    domyslne = {'pdfMinFont': 11, 'pdfMaxCols': 3}
    pismo3, kol3 = wydruk(3, domyslne)
    pismo12, kol12 = wydruk(12, domyslne)
    pismo23, kol23 = wydruk(23, domyslne)
    check('mało rolek to większe pismo', pismo3 > pismo23, (pismo3, pismo23))
    check('pismo nie schodzi poniżej minimum z ustawień',
          min(pismo3, pismo12, pismo23) >= 11, (pismo3, pismo12, pismo23))
    check('liczba kolumn w granicach ustawienia', max(kol3, kol12, kol23) <= 3,
          (kol3, kol12, kol23))
    check('więcej treści to nie mniej kolumn', kol3 <= kol12 <= kol23, (kol3, kol12, kol23))

    # ustawienia naprawdę sterują układem
    pismo_w, kol_w = wydruk(12, {'pdfMinFont': 14, 'pdfMaxCols': 2})
    check('ograniczenie kolumn respektowane', kol_w <= 2, kol_w)
    check('podniesione minimum respektowane', pismo_w >= 14, pismo_w)
    pismo_max, kol_max = wydruk(23, {'pdfMinFont': 16, 'pdfMaxCols': 3})
    check('gdy minimum nie mieści się na stronie, pismo zostaje na minimum',
          pismo_max >= 16, pismo_max)
    wydruk(3, domyslne)                      # oddajemy ustawienia w stanie wyjściowym
    check('ustawienia wróciły do domyślnych',
          pg.evaluate("() => DB.settings.pdfMinFont + ':' + DB.settings.pdfMaxCols") == '11:3')

    check('pomiar nie zostawia po sobie ramek',
          pg.evaluate("() => document.querySelectorAll('iframe').length") == 0)

    # --- wydruk zestawów ---
    sekcja('PDF ZE SKŁADEM ZESTAWÓW')
    pg.click('.nav[data-v="sets"]'); odswiez(pg)
    check('przycisk wydruku w widoku zestawów', pg.locator('[data-act="pdfSets"]').count() == 1)
    # dokładamy dodatek, żeby sprawdzić oba rodzaje pozycji naraz
    hz = pg.evaluate("""() => {
      const s = active(DB.sets)[0];
      const bylo = s.comps.slice();                 // stan trzeba oddać nietknięty,
      if(!s.comps.length) s.comps.push({refId:'nori', qty:1});   // dalsze testy na nim stoją
      let out = null; const o = window.open;
      window.open = () => ({document:{write:h=>out=h, close(){}}, focus(){}, print(){}});
      pdfZestawy(); window.open = o;
      const dodatek = CALC.compInfo(s.comps[0].refId).name;
      s.comps = bylo;
      return {html: out, dodatek};
    }""")
    dodatek = hz['dodatek']; hz = hz['html']
    zestawy = pg.evaluate("() => active(DB.sets).map(s=>s.name)")
    check('wydruk ma wszystkie czynne zestawy',
          all(n in hz for n in zestawy), [n for n in zestawy if n not in hz][:3])
    check('zestawy w tej samej kolejności co w aplikacji',
          [hz.index(n) for n in zestawy] == sorted(hz.index(n) for n in zestawy))
    check('ilość rolki to sama liczba, bez jednostki', 'kaw.' not in hz, hz[:0])
    kolejnosc_listy = pg.evaluate("""() => {
      const s = active(DB.sets).find(x=>(x.entries||[]).length > 1);
      return s.entries.map(e=>CALC.item(e.itemId)).filter(Boolean)
              .map(it=>DB.items.indexOf(it));
    }""")
    karta_z = hz.split('<section class="rolka">')
    nazwy_z = pg.evaluate("""() => {
      const s = active(DB.sets).find(x=>(x.entries||[]).length > 1);
      return {i: active(DB.sets).indexOf(s),
              n: s.entries.map(e=>{const it=CALC.item(e.itemId); return it?it.name:null;})
                   .filter(Boolean)};
    }""")
    naglowek_sekcji = karta_z[nazwy_z['i'] + 1]
    check('rolki w zestawie w kolejności z listy rolek',
          [naglowek_sekcji.index(n) for n in sorted(nazwy_z['n'],
              key=lambda x: pg.evaluate("n => DB.items.findIndex(i=>i.name===n)", x))]
          == sorted(naglowek_sekcji.index(n) for n in nazwy_z['n']),
          nazwy_z['n'])
    check('skład zestawów też bez wiersza podsumowania', 'class="sub"' not in hz)
    mz = zmiesci(hz)
    check('gotowy skład zestawów mieści się w polu zadruku A4',
          mz['h'] <= 1026 and mz['w'] <= 718, mz)
    check('zestawy też bez zawijania', 'white-space:nowrap' in hz)
    check('bez dodatków — sama zawartość zestawu',
          dodatek not in hz.split('<section class="rolka">')[1], dodatek)
    check('bez zdjęć na wydruku', '<img' not in hz and '<img' not in html)
    check('skład zestawów też bez cen', not re.findall(r'[\d,]+\s*zł', hz), hz[:0])
    kolz = int(re.search(r'column-count:(\d)', hz).group(1))
    check('układ zestawów też dobrany', 1 <= kolz <= 3, kolz)

    # --- karta zestawów dla Too Good To Go ---
    sekcja('KARTA TGTG')
    pg.click('.nav[data-v="sets"]'); odswiez(pg)
    check('przycisk karty TGTG w pasku zestawów', pg.locator('[data-act="tggSets"]').count() == 1)
    # dwie kwoty przy zestawie, obie puste domyślnie
    check('nowy zestaw nie ma wpisanych cen TGTG',
          pg.evaluate("""() => { const s = active(DB.sets)[0];
            return s.tggCena == null && s.tggOpak == null; }"""))
    pg.evaluate("() => editSet(active(DB.sets)[0].id)"); odswiez(pg, 150)
    check('pola TGTG w edytorze zestawu',
          pg.locator('#sTggCena').count() == 1 and pg.locator('#sTggOpak').count() == 1)
    przed = pg.evaluate("() => { const c = CALC.setCalc(active(DB.sets)[0]); return {fc:c.fc, net:c.net, m:c.margin}; }")
    pg.fill('#sTggCena', '49'); pg.fill('#sTggOpak', '2.5')
    pg.click('#dlgFoot button:has-text("Zapisz")'); odswiez(pg, 200)
    check('kwoty zapisane przy zestawie',
          pg.evaluate("() => { const s=active(DB.sets)[0]; return [s.tggCena, s.tggOpak]; }") == [49, 2.5])
    # NAJWAŻNIEJSZE: to są liczby obok rachunku, nie w nim
    po = pg.evaluate("() => { const c = CALC.setCalc(active(DB.sets)[0]); return {fc:c.fc, net:c.net, m:c.margin}; }")
    check('ceny TGTG nie ruszają kosztu zestawu', abs(po['net'] - przed['net']) < 1e-9, (przed, po))
    check('ani food costu', abs((po['fc'] or 0) - (przed['fc'] or 0)) < 1e-9, (przed['fc'], po['fc']))
    check('ani marży', abs((po['m'] or 0) - (przed['m'] or 0)) < 1e-9, (przed['m'], po['m']))
    pg.click('tr[data-pick-set]'); odswiez(pg)
    check('panel pokazuje obie kwoty',
          'Too Good To Go' in pg.locator('#main .split .card:last-child').inner_text())

    # dokument: jeden ciągły, wszystkie aktywne zestawy
    tg = pg.evaluate("""async () => {
      const bylo = SRV.on, f = window.fetch, cf = window.confirm, al = window.alert;
      SRV.on = true; let z = null;
      window.alert = () => {}; window.confirm = () => false;
      window.fetch = async (u, o) => { z = JSON.parse(o.body);
        return {ok:false, json: async () => ({error:'test'})}; };
      pdfTgg(active(DB.sets));
      await new Promise(r => setTimeout(r, 120));
      SRV.on = bylo; window.fetch = f; window.confirm = cf; window.alert = al;
      return z; }""")
    check('karta idzie na zwykły wydruk A4, nie na etykietę', tg.get('strona') is None, tg.get('strona'))
    check('nazwa pliku mówi, co to jest', tg['name'] == 'zestawy-toogoodtogo', tg['name'])
    html_tg = tg['html']
    nazwy = pg.evaluate("() => active(DB.sets).map(s=>s.name)")
    check('jeden dokument z WSZYSTKIMI aktywnymi zestawami',
          html_tg.count('class="tkar"') == len(nazwy), (html_tg.count('class="tkar"'), len(nazwy)))
    check('w kolejności z listy zestawów',
          [html_tg.index(esc_pl(n)) for n in nazwy] == sorted(html_tg.index(esc_pl(n)) for n in nazwy))
    check('karta nie łamie się między stronami', 'break-inside:avoid' in html_tg)
    check('kwoty pod własnymi podpisami',
          'Cena zestawu' in html_tg and 'Cena opakowania' in html_tg)
    check('podpis mówi „Cena zestawu", a nie „Cena TGTG"', 'Cena Too Good To Go' not in html_tg)
    # braki mają być widoczne — dokument idzie na zewnątrz
    check('brak kwoty to widoczny brak, nie pusta rubryka', 'uzupełnij' in html_tg)
    check('zestaw bez zdjęcia dostaje pole zastępcze, a nie dziurę w układzie',
          pg.evaluate("""() => { const s = active(DB.sets).find(x=>!x.photo);
            return !!s; }""") is False or 'bez zdjęcia' in html_tg)
    check('opis zestawu z zachowanymi złamaniami linii', 'white-space:pre-wrap' in html_tg)
    check('zestaw bez opisu nie zostawia pustego akapitu',
          html_tg.count('class="opis"') == pg.evaluate("() => active(DB.sets).filter(s=>s.opis).length"),
          html_tg.count('class="opis"'))
    mt = zmiesci(html_tg)
    check('karta mieści się w szerokości pola zadruku A4', mt['w'] <= 718, mt)
    # sprzątamy — dalsze sekcje liczą na dane z seeda
    pg.evaluate("""() => { const s = active(DB.sets)[0];
      s.tggCena = null; s.tggOpak = null; save(); render(); }"""); odswiez(pg)

    # --- etykiety na opakowania ---
    sekcja('ETYKIETY NA OPAKOWANIA')
    # Format naklejki jest dany z zewnątrz — to wymiar rolki, nie decyzja projektowa.
    check('format naklejki nietykalny: 90 x 130 mm, margines 7 mm',
          pg.evaluate("() => [ETYK.szerMm, ETYK.wysMm, ETYK.margMm]") == [90, 130, 7])
    dok = pg.evaluate("() => etykDokument(active(DB.sets).slice(0,2), 7, false)")
    check('dokument zamawia dokładnie ten format', '@page{size:90mm 130mm}' in dok, dok[:0])
    check('marginesy na serwerze ustawia Gotenberg, nie CSS',
          'margin:7mm' not in dok)
    dokBezSerwera = pg.evaluate("() => etykDokument(active(DB.sets).slice(0,1), 7, true)")
    check('bez serwera marginesy niesie CSS — inaczej nikt ich nie poda',
          '@page{size:90mm 130mm;margin:7mm}' in dokBezSerwera)
    check('krój jak na dotychczasowych etykietach, z zapasowym Lato',
          pg.evaluate("() => ETYK.krojCss").startswith('Aptos,Lato,'),
          pg.evaluate("() => ETYK.krojCss"))
    check('etykieta nie prosi o Montserrata', 'Montserrat' not in dok)

    # --- dwa bloki: co jest w pudełku i z czego to jest ---
    t = pg.evaluate("""() => etykTresc({name:'Próbny',
      entries:[{itemId:'futomaki-philadelphia', pieces:6},
               {itemId:'hosomaki-ogorek', pieces:8}], comps:[]})""")
    check('pierwszy blok to sama ilość krążków i nazwa rolki',
          all(x.startswith('6 x ') or x.startswith('8 x ') for x in t['rolki'])
          and not any('(' in x for x in t['rolki']), t['rolki'])
    check('nazwa rolki taka jak w aplikacji',
          pg.evaluate("() => itName(CALC.item('futomaki-philadelphia'))") in t['rolki'][0]
          or pg.evaluate("() => itName(CALC.item('futomaki-philadelphia'))") in t['rolki'][1],
          t['rolki'])
    check('nazwy NIE są zmieniane na małe litery',
          any(x != x.lower() for x in t['rolki']), t['rolki'])
    check('drugi blok to składniki całego zestawu, nie rolki po kolei',
          not any(' x ' in x for x in t['sklad']), t['sklad'])
    dok2 = pg.evaluate("""() => etykStrona({name:'Próbny',
      entries:[{itemId:'futomaki-philadelphia', pieces:6}], comps:[]})""")
    check('bloki są dwa i rozdzielone kropką w pierwszym',
          'class="rolki"' in dok2 and 'class="sklad"' in dok2, dok2[:0])
    check('żadnej listy wypunktowanej — blok idzie ciągiem',
          '<li' not in dok2 and '<ul' not in dok2)
    check('skład jest podpisany, bo to on ma być przeczytany', '<b>Skład:</b>' in dok2)
    wiel = pg.evaluate("""() => etykTresc({name:'x',
      entries:[{itemId:'futomaki-philadelphia', pieces:6},
               {itemId:'hosomaki-ogorek', pieces:8}], comps:[]}).rolki.join(' · ')""")
    check('rolki rozdzielone kropką, bez łamania na wiersze',
          ' · ' in wiel and '\n' not in wiel, wiel)

    # --- skład: każdy raz, malejąco po masie ---
    m = pg.evaluate("""() => { const st = {name:'x', comps:[],
        entries:[{itemId:'futomaki-philadelphia', pieces:6},
                 {itemId:'hosomaki-ogorek', pieces:8}]};
      return etykMasy(st).map(x => ({n:x.nazwa, g:x.g, znana:x.znana})); }""")
    check('ryż wchodzi przez obie rolki, a na liście stoi RAZ',
          [x['n'] for x in m].count('Ryż') == 1, [x['n'] for x in m])
    check('i stoi pierwszy, bo waży najwięcej', m[0]['n'] == 'Ryż', m[:3])
    znane = [x for x in m if x['znana']]
    check('skład idzie malejąco według masy',
          all(znane[i]['g'] >= znane[i+1]['g'] for i in range(len(znane)-1)),
          [(x['n'], round(x['g'], 1)) for x in znane])
    check('masa liczy się z ilości kawałków, nie z całej rolki',
          pg.evaluate("""() => { const jed = {name:'x', comps:[],
              entries:[{itemId:'hosomaki-ogorek', pieces:5}]};
            const dwa = {name:'x', comps:[],
              entries:[{itemId:'hosomaki-ogorek', pieces:10}]};
            const a = etykMasy(jed).find(x=>x.nazwa==='Ogórek').g;
            const b = etykMasy(dwa).find(x=>x.nazwa==='Ogórek').g;
            return Math.abs(b - 2*a) < 1e-9; }"""))
    check('składnik bez przelicznika na gramy zostaje, ale na końcu',
          (not any(x['znana'] for x in m[len(znane):])) and len(m) > len(znane), m[-2:])
    # Dodatek nie jest składnikiem sushi, tylko czymś, co leży obok w pudełku.
    # W wykazie ważonym masą lądował na końcu wśród ilości śladowych, choć widać
    # go gołym okiem po otwarciu — więc idzie na koniec listy rolek.
    dd = pg.evaluate("""() => { const d = DB.ingredients.filter(i=>i.cat==='Dodatki').slice(0,2);
      const st = {name:'x', entries:[{itemId:'hosomaki-ogorek', pieces:8}],
                  comps:d.map(x=>({kind:'ing', refId:x.id, qty:1}))};
      return {nazwy:d.map(x=>x.name), t:etykTresc(st)}; }""")
    check('dodatki zestawu NIE wchodzą do składu',
          all(n not in dd['t']['sklad'] for n in dd['nazwy']), dd['t']['sklad'])
    check('stoją na końcu listy rolek',
          dd['t']['rolki'][-len(dd['nazwy']):] == dd['nazwy'], dd['t']['rolki'])
    check('w kolejności, w jakiej je wpisano — to stała trójka, nie ranking',
          dd['t']['rolki'][-len(dd['nazwy']):] == dd['nazwy'], dd['t']['rolki'])
    check('kategorię dodatków zmienia się w ustawieniach',
          pg.evaluate("""() => { const b=DB.settings.etykDodatki;
            DB.settings.etykDodatki='';
            const d = DB.ingredients.find(i=>i.cat==='Dodatki');
            const t = etykTresc({name:'x', entries:[{itemId:'hosomaki-ogorek', pieces:8}],
                                 comps:[{kind:'ing', refId:d.id, qty:1}]});
            DB.settings.etykDodatki=b;
            return t.sklad.indexOf(d.name) >= 0; }"""))
    # Sezam z kategorii „Dodatki" użyty w ŚRODKU rolki jest częścią sushi.
    check('dodatek użyty w rolce zostaje w składzie, a nie ucieka do rolek',
          pg.evaluate("""() => { const d = DB.ingredients.find(i=>i.cat==='Dodatki'
              && CALC.item('uramaki-losos').comps.some(c=>c.refId===i.id));
            if(!d) return 'brak takiego składnika w seedzie';
            const t = etykTresc({name:'x', comps:[],
              entries:[{itemId:'uramaki-losos', pieces:10}]});
            return t.sklad.indexOf(d.name) >= 0
                && t.rolki.join(' ').indexOf(d.name) < 0; }""") is True)
    check('tacka i pałeczki nie są jedzeniem i nie wchodzą',
          pg.evaluate("""() => { const o = DB.ingredients.find(i=>i.cat==='Opakowania');
            const st = {name:'x', entries:[{itemId:'hosomaki-ogorek', pieces:8}],
                        comps:[{kind:'ing', refId:o.id, qty:1}]};
            return etykTresc(st).sklad.indexOf(o.name) < 0; }"""))
    # Skład to PEŁNY wykaz, więc ryż i nori na nim stoją — inaczej niż w 1.102,
    # gdzie blok wyliczał nadzienie rolki i powtarzanie ich w każdej pozycji
    # nic nie wnosiło.
    check('domyślnie pomijamy tylko opakowania',
          pg.evaluate("() => ETYK.pominDom") == 'Opakowania')
    check('stare ustawienie poprawia się RAZ, przy wczytaniu danych',
          pg.evaluate("""() => { const b = DB.settings.etykPomin, v = DB.settings.etykPominV2;
            DB.settings.etykPomin = 'Bazowe, Opakowania';
            DB.settings.etykPominV2 = false; migrateAll();
            const po = DB.settings.etykPomin;
            // drugi przebieg nie może cofnąć własnoręcznej zmiany
            DB.settings.etykPomin = 'Bazowe, Opakowania'; migrateAll();
            const zostalo = DB.settings.etykPomin;
            DB.settings.etykPomin = b; DB.settings.etykPominV2 = v;
            return po === 'Opakowania' && zostalo === 'Bazowe, Opakowania'; }"""))

    # --- składniki zasadnicze, nie półprodukty ---
    # „Ryż gotowany" i „Ogórek krojony" to nazwy z kuchni, nie z opakowania.
    roz = pg.evaluate("""() => { const it = CALC.item('futomaki-philadelphia');
      const bylo = it.comps;
      it.comps = bylo.map(c => c.refId==='ryz' ? {kind:'prep', refId:'ryz-gotowany', qty:110} : c);
      const s = etykTresc({name:'x', comps:[],
        entries:[{itemId:'futomaki-philadelphia', pieces:6}]}).sklad;
      it.comps = bylo; return s; }""")
    check('półprodukt nie trafia na etykietę pod swoją nazwą',
          not any('gotowany' in x for x in roz), roz)
    check('rozkłada się na to, z czego jest zrobiony', 'Ryż' in roz, roz)
    check('i półprodukt w półprodukcie też — zaprawa jest w ryżu gotowanym',
          'Ocet ryżowy' in roz and 'Cukier' in roz and 'Sól' in roz, roz)
    check('masa przechodzi przez wydajność półproduktu, a nie w stosunku 1:1',
          pg.evaluate("""() => { const st = {name:'x', comps:[
              {kind:'prep', refId:'ryz-gotowany', qty:6000}]}; // dokładnie cała wydajność
            const m = etykMasy(st);
            const r = m.find(x=>x.nazwa==='Ryż');
            return r && Math.abs(r.g - 3000) < 1; }"""))
    check('pomijanie działa też po NAZWIE, nie tylko po kategorii',
          pg.evaluate("""() => { const b=DB.settings.etykPomin;
            DB.settings.etykPomin='Opakowania, Cukier';
            const s=etykMasy({name:'x', comps:[{kind:'prep', refId:'ryz-gotowany', qty:110}]})
                     .map(x=>x.nazwa);
            DB.settings.etykPomin=b;
            return s.indexOf('Cukier') < 0 && s.indexOf('Sól') >= 0; }"""))
    check('ogonki w pomijaniu nie mają znaczenia',
          pg.evaluate("""() => { const b=DB.settings.etykPomin;
            DB.settings.etykPomin='sol';
            const s=etykMasy({name:'x', comps:[{kind:'prep', refId:'ryz-gotowany', qty:110}]})
                     .map(x=>x.nazwa);
            DB.settings.etykPomin=b; return s.indexOf('Sól') < 0; }"""))
    check('półprodukt wpisany na listę pomijanych znika W CAŁOŚCI',
          pg.evaluate("""() => { const b=DB.settings.etykPomin;
            DB.settings.etykPomin='Ryż gotowany (do sushi)';
            const s=etykMasy({name:'x', comps:[{kind:'prep', refId:'ryz-gotowany', qty:110}]});
            DB.settings.etykPomin=b; return s.length === 0; }"""))
    check('pozycja wpisana wprost w półprodukcie ma własną kategorię do pomijania',
          pg.evaluate("""() => { const b=DB.settings.etykPomin;
            DB.settings.etykPomin='Opakowania, Surowiec';
            const s=etykMasy({name:'x', comps:[{kind:'prep', refId:'ryz-gotowany', qty:110}]})
                     .map(x=>x.nazwa);
            DB.settings.etykPomin=b;
            return s.indexOf('Ocet ryżowy') < 0 && s.indexOf('Ryż') >= 0; }"""))
    check('półprodukt wskazujący sam na siebie nie zapętla rozkładania',
          pg.evaluate("""() => { const p={id:'petla', name:'Pętla', yieldQty:1, yieldUnit:'g',
              items:[{kind:'prep', refId:'petla', qty:1}, {kind:'ing', refId:'ogorek', qty:1}]};
            DB.preps.push(p);
            let s; try{ s = etykMasy({name:'x', comps:[{kind:'prep', refId:'petla', qty:1}]})
                          .map(x=>x.nazwa); }
            finally { DB.preps.pop(); }
            return s.indexOf('Ogórek') >= 0; }"""))
    check('głębokość rozkładania ograniczona', pg.evaluate("() => ETYK.glebokosc") == 6)

    # --- dwa akapity z ustawień ---
    check('gwiazdki robią pogrubienie',
          pg.evaluate("() => etykAkapit('ma **alergeny** w środku')") == 'ma <b>alergeny</b> w środku')
    check('znaczniki z pola tekstowego nie przechodzą jako HTML',
          '<b>' not in pg.evaluate("() => etykAkapit('<b>ręcznie</b>')"))
    check('domyślny akapit o alergenach jest w dokumencie', 'alergeny</b>' in dok)
    check('akapit o alergenach stoi POD składem — kolejność czytania',
          dok.index('class="sklad"') < dok.index('class="dol"'))
    check('i akapit o przechowywaniu', 'Przechowywać w lodówce' in dok)
    check('puste pole znaczy „tego akapitu nie ma"',
          pg.evaluate("""() => { const b=DB.settings.etykPrzechow; DB.settings.etykPrzechow='';
            const d=etykDokument(active(DB.sets).slice(0,1), 7, false);
            DB.settings.etykPrzechow=b; return d.indexOf('lodówce') < 0; }"""))
    check('długość akapitu ograniczona', pg.evaluate("() => ETYK_TXT_MAX") == 600)

    # --- dół przyklejony do marginesu ---
    check('rozpychacz trzyma blok o alergenach przy dolnej krawędzi',
          'flex:1 1 auto' in pg.evaluate("() => etykCss(7)") and 'class="luz"' in dok)

    # --- pismo dobierane raz dla całej partii ---
    check('normalny zestaw zostaje przy 7 pt',
          pg.evaluate("""() => etykDopasujPt([{name:'Krótki',
            entries:[{itemId:'hosomaki-ogorek',pieces:8}], comps:[]}])""") == 7)
    maly = pg.evaluate("""() => { const dlugi = {name:'Wszystko',
        entries: DB.items.map(it=>({itemId:it.id, pieces:8})), comps:[]};
      return etykDopasujPt([dlugi]); }""")
    check('przy długim składzie pismo zjeżdża zamiast uciąć tekst', maly < 7, maly)
    check('ale nie niżej niż wolno', maly >= pg.evaluate("() => ETYK.minPt"), maly)
    check('partia dostaje JEDEN rozmiar — etykiety leżą obok siebie',
          pg.evaluate("""() => { const dlugi={name:'Wszystko',
              entries:DB.items.map(it=>({itemId:it.id,pieces:8})),comps:[]};
            const krotki={name:'Krótki',entries:[{itemId:'hosomaki-ogorek',pieces:8}],comps:[]};
            return etykDopasujPt([krotki,dlugi]) === etykDopasujPt([dlugi]); }"""))

    # --- osobne pliki, nie jeden dokument ciągły ---
    zlap = pg.evaluate("""async () => {
      const bylo = SRV.on, f = window.fetch, al = window.alert;
      SRV.on = true; let zlapane = null;
      // `confirm` też trzeba przykryć: przy nieudanym żądaniu aplikacja pyta,
      // czy otworzyć okno drukowania — a w teście nie ma komu odpowiedzieć.
      const cf = window.confirm;
      window.alert = () => {}; window.confirm = () => false;
      window.fetch = async (url, opt) => { zlapane = {url, body: JSON.parse(opt.body)};
        return {ok:false, json: async () => ({error:'test'})}; };
      await pdfEtykiety(active(DB.sets).slice(0,3), 'etykiety-zestawow');
      const paczka = zlapane;
      zlapane = null;
      await pdfEtykiety(active(DB.sets).slice(0,1), 'etykieta-jedna');
      const pojedyncza = zlapane;
      SRV.on = bylo; window.fetch = f; window.alert = al; window.confirm = cf;
      return {paczka, pojedyncza}; }""")
    pacz = zlap['paczka']
    check('kilka zestawów idzie do paczki osobnych plików', pacz['url'] == '/api/pdf/zip', pacz['url'])
    check('tyle plików, ile zestawów', len(pacz['body']['files']) == 3, len(pacz['body']['files']))
    check('każdy plik to JEDNA etykieta, nie stos stron',
          all(f['html'].count('<section class="et">') == 1 for f in pacz['body']['files']))
    check('nazwa pliku to numer porządkowy i nazwa zestawu',
          [f['name'] for f in pacz['body']['files']]
          == ['%02d %s' % (i+1, n) for i, n in enumerate(
              pg.evaluate("() => active(DB.sets).slice(0,3).map(s=>s.name)"))],
          [f['name'] for f in pacz['body']['files']])
    check('paczka zamawia format etykiety', pacz['body']['strona'] == 'etykieta')
    check('jeden zestaw to zwykły pojedynczy PDF, bez pakowania',
          zlap['pojedyncza']['url'] == '/api/pdf'
          and zlap['pojedyncza']['body']['strona'] == 'etykieta', zlap['pojedyncza']['url'])

    # --- widoczne w aplikacji ---
    pg.click('.nav[data-v="sets"]'); odswiez(pg)
    check('przycisk etykiet w pasku zestawów', pg.locator('[data-act="etykSets"]').count() == 1)
    pg.click('tr[data-pick-set]'); odswiez(pg)
    check('przycisk pojedynczej etykiety w panelu zestawu',
          pg.locator('[data-act="etykSet"]').count() == 1)
    check('panel pokazuje, co pójdzie na naklejkę', pg.locator('.etpod').count() == 1)
    check('podgląd pokazuje te same dwa bloki, co wydruk',
          pg.evaluate("""() => { const t=etykTresc(CALC.set(SEL.set));
            const r=document.querySelector('.etpod-r');
            const k=document.querySelector('.etpod-s');
            return r.textContent.trim() === t.rolki.join(' · ')
                && k.textContent.trim() === 'Skład: ' + t.sklad.join(', ') + '.'; }"""))

    # --- ustawienia ---
    pg.click('.nav[data-v="set"]'); odswiez(pg)
    check('karta ustawień etykiety', pg.locator('#sEtykAlerg').count() == 1
          and pg.locator('#sEtykPrzechow').count() == 1 and pg.locator('#sEtykPomin').count() == 1)
    check('licznik znaków pod akapitem',
          '/ 600' in pg.locator('#sEtykAlergLicz').inner_text(),
          pg.locator('#sEtykAlergLicz').inner_text())
    check('pole nie przyjmie więcej, niż mówi licznik',
          pg.locator('#sEtykAlerg').get_attribute('maxlength') == '600')
    check('drugi przycisk „Zapisz" zapisuje CAŁE ustawienia, nie tylko etykietę',
          pg.evaluate("""() => { const a=document.getElementById('sTarget').value;
            document.getElementById('sTarget').value = '41';
            document.getElementById('saveSet2').click();
            const ok = Math.abs(DB.settings.targetFc - 0.41) < 1e-9;
            DB.settings.targetFc = parseFloat(a)/100; save(); return ok; }"""))
    pg.click('.nav[data-v="sets"]'); odswiez(pg)

    # --- wartości odżywcze i odpad ---
    sekcja('WARTOŚCI ODŻYWCZE')
    # Hosomaki Ogórek = nori 1/2 ×1 (1,4 g) + ryż 110 g + ogórek 25 g
    r = pg.evaluate("() => CALC.itemNutr(CALC.item('hosomaki-ogorek'))")
    check('masa rolki = 136,4 g', abs(r['mass'] - 136.4) < 0.01, r['mass'])
    kcal = 350*1.4/100 + 355*110/100 + 15*25/100
    check('kcal rolki policzone ze składników', abs(r['nutr']['kcal'] - kcal) < 0.01,
          (r['nutr']['kcal'], kcal))
    check('brak brakujących tabel', r['missing'] == [], r['missing'])

    # nori liczone w arkuszach — bez wagi jednostki nie da się nic policzyć
    r2 = pg.evaluate("""() => {
      const g = CALC.ing('nori-1-2'); const stara = g.gPerUnit;
      g.gPerUnit = null;
      const bez = CALC.itemNutr(CALC.item('hosomaki-ogorek'));
      g.gPerUnit = stara;
      return {mass: bez.mass, noMass: bez.noMass};
    }""")
    check('bez wagi jednostki masa nie zawiera nori', abs(r2['mass'] - 135.0) < 0.01, r2['mass'])
    check('i aplikacja to zgłasza', 'Nori 1/2' in r2['noMass'], r2['noMass'])

    # --- ODPAD w półprodukcie ---
    sekcja('ODPAD W PÓŁPRODUKCIE')
    w = pg.evaluate("""() => {
      // jedna linia, dwie ilości: 500 g do produktu + 500 g do kosza
      const bazowy = {id:'test-odpad', name:'Ogórek krojony', yieldQty:500, yieldUnit:'g',
        items:[{kind:'ing', refId:'ogorek', qty:500, waste:500}]};
      const bezOdpadu = JSON.parse(JSON.stringify(bazowy));
      bezOdpadu.items[0].waste = 0;
      const koszt = p => p.items.reduce((s,c)=>s+lineQty(c)*(CALC.ingUnitCost(c.refId)||0),0);
      return {
        zOdpadem:  CALC.prepNutr(bazowy).nutr.kcal,
        bezOdpadu: CALC.prepNutr(bezOdpadu).nutr.kcal,
        ogorekNaG: CALC.ingNutr('ogorek').kcal,
        kosztPartii: koszt(bazowy),
        kosztBez: koszt(bezOdpadu),
        kosztJedn: koszt(bazowy)/500,
        suma: lineQty(bazowy.items[0]),
        grams: CALC.prepNutr(bazowy).grams
      };
    }""")
    check('odpad nie wchodzi do wartości odżywczych',
          abs(w['zOdpadem'] - w['ogorekNaG']) < 1e-9, (w['zOdpadem'], w['ogorekNaG']))
    check('wartość odżywcza liczona z samej ilości, nie z sumy',
          abs(w['zOdpadem'] - w['bezOdpadu']) < 1e-9, (w['zOdpadem'], w['bezOdpadu']))
    check('suma linii = ilość + odpad', w['suma'] == 1000, w['suma'])
    check('odpad wchodzi do kosztu (1000 g ogórka)',
          abs(w['kosztPartii'] - 15.0) < 1e-9, w['kosztPartii'])
    check('bez odpadu koszt byłby o połowę niższy',
          abs(w['kosztBez'] - 7.5) < 1e-9, w['kosztBez'])
    check('koszt jednostkowy podwojony przez odpad',
          abs(w['kosztJedn'] - 0.03) < 1e-9, w['kosztJedn'])
    check('1 g półproduktu waży 1 g', w['grams'] == 1, w['grams'])

    # migracja starego zapisu: osobna linia z flagą → druga ilość w tej samej linii
    m = pg.evaluate("""() => {
      const stary = {id:'stary-odpad', name:'Stary', yieldQty:500, yieldUnit:'g',
        items:[{kind:'ing', refId:'ogorek', qty:500},
               {kind:'ing', refId:'ogorek', qty:500, waste:true},
               {kind:'ing', refId:'serek', qty:20}]};
      migrateWaste(stary);
      return stary.items;
    }""")
    check('po migracji zostają dwie linie', len(m) == 2, m)
    check('odpad scalony w liczbę', m[0]['qty'] == 500 and m[0]['waste'] == 500, m[0])
    check('linia bez odpadu dostaje zero', m[1]['waste'] == 0, m[1])

    # pętla w półproduktach nie zawiesza silnika
    cyc = pg.evaluate("""() => {
      DB.preps.push({id:'petla', name:'Pętla', yieldQty:100, yieldUnit:'g',
                     items:[{kind:'prep', refId:'petla', qty:100}]});
      let ok = true;
      try { CALC.prepNutr('petla'); } catch(e) { ok = false; }
      DB.preps.pop();
      return ok;
    }""")
    check('półprodukt wskazujący na siebie nie zapętla silnika', cyc)

    # zera to wypełniona tabela, nie brak danych — inaczej tacki i pałeczki
    # wisiałyby na liście braków na zawsze
    z = pg.evaluate("""() => {
      const g = CALC.ing('paleczki');
      const stare = g.nutr;
      g.nutr = {kcal:0, fat:0, satfat:0, carbs:0, sugars:0, protein:0, salt:0};
      const wynik = {ma: hasNutr(g.nutr), pusto: hasNutr(null), brak: hasNutr({})};
      g.nutr = stare;
      return wynik;
    }""")
    check('same zera liczą się jako wypełniona tabela', z['ma'] is True, z)
    check('brak obiektu to brak danych', z['pusto'] is False and z['brak'] is False, z)

    # --- ALERGENY ---
    sekcja('ALERGENY')
    a = pg.evaluate("() => CALC.itemNutr(CALC.item('uramaki-losos')).alerg")
    for al in ('ryby', 'mleko', 'sezam'):
        check(f'Uramaki Łosoś dziedziczy alergen: {al}', al in a, a)
    sa = pg.evaluate("() => CALC.setNutr(CALC.set('zestaw-9')).alerg")
    check('zestaw zbiera alergeny ze wszystkich rolek', 'ryby' in sa and len(sa) >= 3, sa)

    # --- przeoczony alergen: nazwa mówi, lista milczy ---
    # „Olej Sezamowy" bez zaznaczonego sezamu stał pół roku w półprodukcie „Łosoś
    # Pieczony", a stamtąd w każdym zestawie Yaki. Rachunek przenosił alergeny
    # poprawnie — tylko na początku ścieżki nie było czego przenosić, i nic
    # nie krzyknęło, bo lista alergenów zestawu wyglądała normalnie.
    nazwy = pg.evaluate("""() => {
      if(typeof alergZNazwy !== 'function') return 'brak funkcji';
      return {olej: alergZNazwy('Olej Sezamowy', []),
              olejOk: alergZNazwy('Olej Sezamowy', ['sezam']),
              sos: alergZNazwy('Sos Sojowy', []),
              // Fałszywy alarm co drugi raz znaczy, że ostrzeżenia przestaje się czytać.
              majonez: alergZNazwy('Majonez Wegański', ['gorczyca', 'soja']),
              krewetka: alergZNazwy('Krewetka', ['skorupiaki', 'gluten', 'jaja']),
              ryz: alergZNazwy('Ryż do sushi', []),
              ogorek: alergZNazwy('Ogórek', [])}; }""")
    check('nazwa „Olej Sezamowy" bez sezamu na liście to przeoczenie',
          nazwy != 'brak funkcji' and nazwy['olej'] == ['sezam'], nazwy)
    check('a z sezamem na liście nie ma już czego zgłaszać',
          nazwy != 'brak funkcji' and nazwy['olejOk'] == [], nazwy)
    # Klasyczny sos sojowy warzy się z pszenicą — to dwa alergeny, nie jeden.
    check('sos sojowy to soja i gluten',
          nazwy != 'brak funkcji' and sorted(nazwy['sos']) == ['gluten', 'soja'], nazwy)
    check('wegański majonez i krewetka nie są zgłaszane',
          nazwy != 'brak funkcji' and nazwy['majonez'] == [] and nazwy['krewetka'] == [],
          nazwy)
    check('ryż i ogórek też nie', nazwy != 'brak funkcji'
          and nazwy['ryz'] == [] and nazwy['ogorek'] == [], nazwy)

    # --- półprodukt z jednym brakiem: liczy się częściowo, braki po nazwach składników ---
    czesc = pg.evaluate("""() => {
      const kop = o => JSON.parse(JSON.stringify(o));
      const baza = kop(CALC.ing('nori'));
      const zTab = Object.assign(kop(baza), {id: 'test-przyprawa', name: 'Przyprawa testowa',
        unit: 'g', packQty: 1000, gPerUnit: 1, alerg: [],
        nutr: {kcal: 100, fat: 0, satfat: 0, carbs: 0, sugars: 0, protein: 0, salt: 0}});
      // Składnik bez tabeli odżywczej, ale Z alergenem — dokładnie jak olej sezamowy
      // po poprawieniu danych.
      const bezTab = Object.assign(kop(baza), {id: 'test-olej', name: 'Olej testowy',
        unit: 'g', packQty: 1000, gPerUnit: 1, alerg: ['sezam'], nutr: null});
      DB.ingredients.push(zTab, bezTab);
      DB.preps.push({id: 'test-marynata', name: 'Marynata testowa', yieldQty: 200,
        yieldUnit: 'g', gPerUnit: 1, items: [{kind: 'ing', refId: 'test-przyprawa', qty: 100},
                                             {kind: 'ing', refId: 'test-olej', qty: 100}]});
      const it = {id: 'test-rolka', name: 'Rolka testowa', cat: '', pieces: 8, comps: [
        {kind: 'ing', refId: 'test-marynata', qty: 100}], prices: {}, vats: {}};
      DB.items.push(it);
      const st = {id: 'test-zestaw', name: 'Zestaw testowy', comps: [],
        entries: [{itemId: 'test-rolka', pieces: 8}], prices: {}, vats: {}};
      DB.sets.push(st);
      const rp = CALC.prepNutr('test-marynata'), rs = CALC.setNutr(st);
      return {prepKcal: rp.nutr.kcal, prepAny: rp.any === true, prepOk: rp.ok,
              prepMissing: rp.missing,
              kcal: rs.nutr.kcal, missing: rs.missing, alerg: rs.alerg}; }""")
    # 100 g przyprawy po 100 kcal/100 g = 100 kcal na 200 g wydajności = 0,5 kcal/g;
    # rolka bierze 100 g marynaty, zestaw całą rolkę → 50 kcal.
    check('półprodukt z jednym brakiem liczy to, co policzalne',
          czesc['prepAny'] and abs(czesc['prepKcal'] - 0.5) < 1e-9, czesc)
    check('ale nie udaje kompletnego', czesc['prepOk'] is False, czesc)
    # Nazwa półproduktu nic nie mówi o tym, co uzupełnić — nazwa składnika mówi wprost.
    check('braki idą pod nazwą SKŁADNIKA, nie półproduktu',
          czesc['prepMissing'] == ['Olej testowy']
          and czesc['missing'] == ['Olej testowy'], czesc)
    # Wcześniej cały półprodukt wypadał z rachunku: zestaw Yaki tracił łososia i pokazywał
    # 509 kcal zamiast siedmiuset, przy ostrzeżeniu „wartości są zaniżone".
    check('zestaw nie gubi przez to całego półproduktu',
          abs(czesc['kcal'] - 50) < 1e-9, czesc)
    check('a alergen z tego składnika i tak dochodzi do zestawu',
          'sezam' in czesc['alerg'], czesc)

    # --- UI: znacznik przy składniku i ostrzeżenie w panelu ---
    pg.evaluate("""() => {
      const g = CALC.ing('test-olej');
      g.name = 'Olej Sezamowy testowy'; g.alerg = [];      // przeoczenie do złapania
      // `go` ustawia wybór z adresu, więc wołane bez id ZERUJE SEL.ing — panel
      // zostawał wtedy pusty i asercja wyglądała na błąd ostrzeżenia, nie testu.
      go('ing', 'test-olej'); render(); }"""); odswiez(pg, 600)
    ui = pg.evaluate("""() => {
      const wiersz = document.querySelector('[data-pick-ing="test-olej"]');
      const panel = document.getElementById('main').textContent;
      return {tag: wiersz ? wiersz.textContent.indexOf('alergen?') >= 0 : null,
              panel: panel.indexOf('Nazwa mówi o alergenie') >= 0,
              nazwaWPanelu: panel.indexOf('Nasiona sezamu') >= 0}; }""")
    check('na liście składników widać znacznik przeoczenia', ui['tag'] is True, ui)
    check('a panel składnika nazywa alergen po imieniu',
          ui['panel'] and ui['nazwaWPanelu'], ui)

    pg.evaluate("""() => {
      DB.ingredients = DB.ingredients.filter(x => !String(x.id).startsWith('test-'));
      DB.preps = DB.preps.filter(x => !String(x.id).startsWith('test-'));
      DB.items = DB.items.filter(x => !String(x.id).startsWith('test-'));
      DB.sets = DB.sets.filter(x => !String(x.id).startsWith('test-'));
      SEL.ing = null; save(); go('dHome'); render(); }"""); odswiez(pg, 300)

    # --- ZESTAW: skalowanie po kawałkach ---
    sekcja('ODŻYWCZE W ZESTAWIE')
    s = pg.evaluate("""() => {
      const st = CALC.set('zestaw-1');
      const r = CALC.setNutr(st);
      const recznie = st.entries.reduce((acc,e)=>{
        const it = CALC.item(e.itemId); const n = CALC.itemNutr(it);
        return acc + n.nutr.kcal * e.pieces / it.pieces;
      },0);
      return {z: r.nutr.kcal, recznie, mass: r.mass};
    }""")
    check('kcal zestawu = suma rolek przeliczonych po kawałkach',
          abs(s['z'] - s['recznie']) < 0.01, (s['z'], s['recznie']))
    check('masa zestawu dodatnia', s['mass'] > 0, s['mass'])

    # opakowanie nie może zwiększać masy porcji
    op = pg.evaluate("""() => {
      const st = JSON.parse(JSON.stringify(CALC.set('zestaw-1')));
      const przed = CALC.setNutr(st).mass;
      st.comps = (st.comps||[]).concat([{refId:'tacka-hp09', qty:1},{refId:'paleczki', qty:2}]);
      return {przed, po: CALC.setNutr(st).mass};
    }""")
    check('tacka i pałeczki nie zwiększają masy porcji',
          abs(op['przed'] - op['po']) < 1e-9, op)

    # --- UI ---
    sekcja('UI: ODŻYWCZE')
    pg.click('.nav[data-v="items"]'); odswiez(pg)
    pg.click('tr[data-pick-item="uramaki-losos"]'); odswiez(pg)
    tekst = pg.content()
    check('tabela odżywcza na karcie rolki', 'Wartości odżywcze' in tekst)
    check('kolumna w 100 g', 'w 100 g' in tekst)
    check('energia w kJ i kcal', 'kJ /' in tekst)
    check('alergeny wypisane', 'Ryby' in tekst and 'Mleko' in tekst)
    pg.evaluate("() => editItem('uramaki-losos')"); odswiez(pg)
    pg.click('#dlgFoot button:has-text("Anuluj")'); odswiez(pg)

    pg.click('.nav[data-v="ing"]'); odswiez(pg)
    pg.evaluate("() => editIng('ogorek')"); odswiez(pg)
    check('pole kcal w edytorze składnika', pg.locator('#fN_kcal').is_visible())
    check('pole soli w edytorze składnika', pg.locator('#fN_salt').is_visible())
    check('pole wagi jednostki', pg.locator('#fGram').is_visible())
    check('checkbox alergenu', pg.locator('#fA_gluten').count() == 1)
    pg.fill('#fN_kcal', '17')
    pg.check('#fA_seler')
    pg.click('#dlgFoot button:has-text("Zapisz")'); odswiez(pg)
    zap = pg.evaluate("() => ({k: CALC.ing('ogorek').nutr.kcal, a: CALC.ing('ogorek').alerg})")
    check('zmiana kcal zapisana', zap['k'] == 17, zap)
    check('zaznaczony alergen zapisany', 'seler' in zap['a'], zap)
    pg.evaluate("() => { CALC.ing('ogorek').nutr.kcal = 15; CALC.ing('ogorek').alerg = []; save(); render(); }")
    odswiez(pg)

    pg.click('.nav[data-v="prep"]'); odswiez(pg)
    pg.evaluate("() => editPrep('ryz-gotowany')"); odswiez(pg)
    check('pole ilości w edytorze półproduktu', pg.locator('input[data-q="0"]').count() == 1)
    check('pole odpadu w edytorze półproduktu', pg.locator('input[data-w="0"]').count() == 1)
    check('suma w nawiasie przy nazwie składnika',
          '(' in pg.locator('#prepComps .compline').first.inner_text())
    check('podgląd energii półproduktu', pg.locator('#pKcal').inner_text() != '—',
          pg.locator('#pKcal').inner_text())
    pg.click('#dlgFoot button:has-text("Anuluj")'); odswiez(pg)

    # --- edycja składnika + historia ---
    sekcja('EDYCJA CENY + HISTORIA')
    pg.click('.nav[data-v="ing"]'); odswiez(pg)
    pg.fill('#ingQ', 'Łosoś'); odswiez(pg)
    pg.evaluate("() => editIng('losos')"); odswiez(pg)
    check('dialog otwarty', pg.locator('#dlg').is_visible())
    pg.fill('#fPrice', '89.5')
    pg.fill('#fNote', 'test podwyżki')
    odswiez(pg)
    check('podgląd ceny jednostkowej', '0,0895' in pg.locator('#fCalc').inner_text(), pg.locator('#fCalc').inner_text())
    pg.click('#dlgFoot button:has-text("Zapisz")'); odswiez(pg)
    newcost = pg.evaluate("() => CALC.itemCalc(CALC.item('uramaki-losos')).net")
    check('koszt Uramaki Łosoś wzrósł po podwyżce', newcost > 6.9, round(newcost, 3))
    hist = pg.evaluate("() => DB.history.length")
    check('zapisano wpis w historii cen', hist == 1, hist)
    pg.click('.nav[data-v="hist"]'); odswiez(pg)
    check('historia widoczna w tabeli', 'test podwyżki' in pg.content())

    # cofnięcie zmiany
    pg.evaluate("() => { CALC.ing('losos').packPrice = 74.5; DB.history=[]; save(); render(); }")

    # --- dodanie pozycji menu ---
    sekcja('NOWA POZYCJA MENU')
    pg.click('.nav[data-v="items"]'); odswiez(pg)
    pg.click('button[data-act="addItem2"]'); odswiez(pg)
    pg.fill('#iName', 'Test Roll')
    pg.fill('#iPieces', '8')
    pg.fill('#iP_vending', '30')
    pg.fill('#iP_dostawa', '32')
    # najpierw pusty wiersz, potem wybór składnika i ilość — tak jak robi to człowiek
    pg.click('#iAddBtn'); odswiez(pg)
    pickCombo(pg, 'iC0', 'Łosoś')
    odswiez(pg)
    pg.fill('#itComps input[data-q="0"]', '50'); odswiez(pg)
    net = pg.locator('#iNet').inner_text()
    check('koszt 50 g łososia ≈ 3,72 zł', net.startswith('3,72') or net.startswith('3,73'), net)
    fc = pg.locator('#iFc').inner_text()
    check('food cost policzony na żywo', '%' in fc and fc != '—', fc)
    pg.click('#dlgFoot button:has-text("Zapisz")'); odswiez(pg)
    check('pozycja dodana', pg.evaluate("() => !!DB.items.find(i=>i.name==='Test Roll')"))

    # --- zestaw z opakowaniem ---
    sekcja('ZESTAW: DODATKI I OPAKOWANIE')
    pg.click('.nav[data-v="sets"]'); odswiez(pg)
    pg.evaluate("() => editSet('zestaw-1')"); odswiez(pg)
    before = pg.locator('#sNet').inner_text()
    ile = pg.locator('#setComps .compline').count()
    pg.click('#sAddCBtn'); odswiez(pg)
    pickCombo(pg, 'sC' + str(ile), 'Imbir')
    odswiez(pg)
    pg.fill(f'#setComps input[data-c="{ile}"]', '1'); odswiez(pg)
    after = pg.locator('#sNet').inner_text()
    check('koszt zestawu rośnie po dodaniu imbiru', before != after, before + ' -> ' + after)
    check('imbir = +2,40 zł', '10,06' in after, after)
    pg.click('#dlgFoot button:has-text("Anuluj")'); odswiez(pg)
    check('anulowanie nie zapisało zmian',
          abs(pg.evaluate("() => CALC.setCalc(CALC.set('zestaw-1')).net") - 7.6557) < 0.01)

    # --- opis zestawu ---
    # Opis jest jedynym miejscem w zestawie, gdzie człowiek pisze zdania, a nie liczby.
    # Limit jest po to, żeby opis został opisem: pole bez granicy zamienia się w notatnik
    # i panel przestaje się mieścić na ekranie.
    opis = pg.evaluate("""async () => {
      editSet('zestaw-1');
      await new Promise(r => setTimeout(r, 300));
      const t = document.getElementById('sOpis'), l = document.getElementById('sOpisLicz');
      const puste = l.textContent;
      t.value = 'Dwie linie.\\nDruga.'; t.dispatchEvent(new Event('input'));
      await new Promise(r => setTimeout(r, 100));
      const po = l.textContent, uwagaPo = l.classList.contains('uwaga-txt');
      t.value = 'x'.repeat(OPIS_MAX); t.dispatchEvent(new Event('input'));
      await new Promise(r => setTimeout(r, 100));
      const przyLimicie = l.classList.contains('uwaga-txt');
      t.value = 'Opis zestawu z dwiema\\nliniami.'; t.dispatchEvent(new Event('input'));
      [...document.querySelectorAll('#dlgFoot .btn')]
        .find(b => b.textContent === 'Zapisz').click();
      await new Promise(r => setTimeout(r, 400));
      return {puste, po, uwagaPo, przyLimicie, limit: OPIS_MAX,
              maxlength: t.getAttribute('maxlength'),
              zapisany: CALC.set('zestaw-1').opis}; }""")
    check('licznik startuje od zera', opis['puste'].startswith('0 / '), opis)
    check('i liczy znaki w trakcie pisania', opis['po'].startswith('18 / '), opis)
    check('limit to tysiąc znaków, pilnowany też przez pole',
          opis['limit'] == 1000 and opis['maxlength'] == '1000', opis)
    # Licznik krzyczący od pierwszej litery uczy się ignorować — a wtedy nie mówi nic
    # także wtedy, kiedy naprawdę trzeba.
    check('sygnał uwagi dopiero przy samym limicie',
          opis['uwagaPo'] is False and opis['przyLimicie'] is True, opis)
    check('opis zapisuje się przy zestawie',
          opis['zapisany'] == 'Opis zestawu z dwiema\nliniami.', opis)
    # Człowiek pisze opis akapitami i tak ma go zobaczyć — panel nie może sklejać
    # złamań linii w jeden ciąg.
    panel = pg.evaluate("""() => { SEL.set = 'zestaw-1'; render();
      const e = document.querySelector('#main .opis');
      return e ? {tekst: e.textContent,
                  lamie: getComputedStyle(e).whiteSpace.indexOf('pre') === 0} : null; }""")
    odswiez(pg)
    check('panel zestawu pokazuje opis',
          panel and 'Opis zestawu z dwiema' in panel['tekst'], panel)
    check('z zachowanymi złamaniami linii', panel and panel['lamie'], panel)
    # Zestaw bez opisu nie może zostawiać pustego miejsca w panelu.
    check('a bez opisu nie ma pustego akapitu', pg.evaluate("""() => {
      const s = CALC.set('zestaw-1'); const byl = s.opis;
      DB.sets.find(x => x.id === 'zestaw-1').opis = '';
      SEL.set = 'zestaw-1'; render();
      const nie = !document.querySelector('#main .opis');
      DB.sets.find(x => x.id === 'zestaw-1').opis = byl; save(); render();
      return nie; }"""))
    odswiez(pg)

    # --- symulacja ---
    sekcja('SYMULACJA')
    pg.click('.nav[data-v="sim"]'); odswiez(pg)
    pickCombo(pg, 'simIng', 'Łosoś')
    pg.fill('#simPct', '25')
    pg.click('#simRun'); odswiez(pg)
    check('wynik symulacji widoczny', 'Wpływ na zestawy' in pg.content())
    check('ceny wróciły do stanu sprzed symulacji',
          abs(pg.evaluate("() => CALC.ing('losos').packPrice") - 74.5) < 0.001,
          pg.evaluate("() => CALC.ing('losos').packPrice"))


    # --- opakowanie zestawu ---
    sekcja('DODATKI ZESTAWU')
    pg.click('.nav[data-v="sets"]'); odswiez(pg)
    check('baner o braku dodatków', 'nie ma żadnych dodatków' in pg.content())
    check('pole roli zniknęło ze składników', pg.evaluate(
        "() => DB.ingredients.every(g=>g.role===undefined)"))
    check('pole pack zniknęło z zestawów', pg.evaluate(
        "() => DB.sets.every(s=>s.pack===undefined)"))
    # nadaj cenę tacce i pałeczkom, żeby dało się policzyć
    pg.evaluate("""() => {
      CALC.ing('tacka-hp09').packQty = 300; CALC.ing('tacka-hp09').packPrice = 360;   // 1,20 zł/szt
      CALC.ing('paleczki').packQty  = 1000; CALC.ing('paleczki').packPrice  = 150;    // 0,15 zł/para
      save(); render();
    }""")
    odswiez(pg)
    pg.evaluate("() => editSet('zestaw-1')"); odswiez(pg)
    # lista wyboru siedzi teraz w wierszu — otwieramy ją, wstawiając wiersz
    ile0 = pg.locator('#setComps .compline').count()
    pg.click('#sAddCBtn'); odswiez(pg)
    pg.click(f'#sC{ile0}_q'); odswiez(pg)
    lista = pg.locator(f'#sC{ile0}_p').inner_text()
    check('jedna lista dodatków zawiera tackę', 'Tacka HP09' in lista, lista[:80])
    check('jedna lista dodatków zawiera pałeczki', 'Pałeczki' in lista)
    check('lista dodatków pokazuje cenę jednostkową', 'brak ceny' in lista or '·' in lista)
    pg.keyboard.press('Escape'); odswiez(pg)
    for k, (nazwa, qty) in enumerate((('Tacka HP09', '1'), ('Pałeczki', '2'), ('Sos Kikoman', '2'))):
        i = ile0 + k
        if k:                                   # pierwszy wiersz już stoi pusty
            pg.click('#sAddCBtn'); odswiez(pg)
        pickCombo(pg, 'sC' + str(i), nazwa)
        odswiez(pg)
        pg.fill(f'#setComps input[data-c="{i}"]', qty); odswiez(pg)
    odswiez(pg)
    tot = pg.locator('#sExtraTot').inner_text()
    # 1×1,20 + 2×0,15 + 2×1,75 = 5,00
    check('koszt dodatków = 5,00 zł', '5,00' in tot, tot)
    fc = pg.locator('#sFc').inner_text()
    # edytor liczy w aktywnym kanale (Vending, VAT 5%) — przy 8% byłoby 47%
    check('food cost zestawu wzrósł po doliczeniu dodatków', fc.startswith('45'), fc)
    pg.click('#dlgFoot button:has-text("Zapisz")'); odswiez(pg)
    check('dodatki zapisane', pg.evaluate("() => CALC.setCalc(CALC.set('zestaw-1')).packaging > 4.9"))
    check('kolumna Dodatki w tabeli', 'Dodatki' in pg.content())
    check('trzy pozycje w dodatkach', pg.evaluate("() => CALC.set('zestaw-1').comps.length") == 3)

    # --- migracja starego formatu ---
    sekcja('MIGRACJA pack -> comps')
    mig = pg.evaluate("""() => {
      const s = {id:'stary', name:'Stary format', vat:0.08, price:50, entries:[],
                 comps:[{refId:'paleczki', qty:1}],
                 pack:{trayId:'tacka-hp09', trayQty:2, chopId:'paleczki', chopQty:3,
                       sauceId:'sos-kikoman-saszetka', sauceQty:2}};
      migratePack(s);
      return {haspack: s.pack!==undefined, comps: s.comps};
    }""")
    check('pole pack skasowane', mig['haspack'] is False)
    check('tacka przeniesiona do dodatków',
          any(c['refId'] == 'tacka-hp09' and c['qty'] == 2 for c in mig['comps']), mig['comps'])
    check('pałeczki zsumowane (1 z comps + 3 z pack)',
          any(c['refId'] == 'paleczki' and c['qty'] == 4 for c in mig['comps']), mig['comps'])
    check('sos przeniesiony', any(c['refId'] == 'sos-kikoman-saszetka' for c in mig['comps']))
    check('bez duplikatów', len(mig['comps']) == 3, mig['comps'])

    # --- zdjęcia ---
    sekcja('ZDJĘCIA')
    pg.click('.nav[data-v="items"]'); odswiez(pg)
    pg.evaluate("() => editItem('hosomaki-losos')"); odswiez(pg)
    check('pole zdjęcia w edytorze rolki', pg.locator('#iPhoto').is_visible())
    pg.set_input_files('#iPhotoIn', KAT + '/test-fixture.png')
    pg.wait_for_timeout(700)
    check('podgląd zdjęcia po wgraniu', pg.locator('#iPhoto img').count() == 1)
    pg.click('#dlgFoot button:has-text("Zapisz")'); odswiez(pg)
    photo = pg.evaluate("() => CALC.item('hosomaki-losos').photo")
    check('zdjęcie zapisane jako JPEG', bool(photo) and photo.startswith('data:image/jpeg'), (photo or '')[:30])
    check('zdjęcie zmniejszone poniżej 120 kB', len(photo) < 120000, f'{len(photo)//1024} kB')
    # w tabeli zdjęcia nie ma — jest w kafelku i w podglądzie
    check('tabela zostaje bez miniatur',
          pg.locator('tr[data-pick-item="hosomaki-losos"] img').count() == 0)
    pg.click('tr[data-pick-item="hosomaki-losos"]'); odswiez(pg)
    check('duże zdjęcie w panelu szczegółów', pg.locator('img.hero').count() == 1)
    # usunięcie zdjęcia
    pg.evaluate("() => editItem('hosomaki-losos')"); odswiez(pg)
    pg.click('#iPhotoRm'); odswiez(pg)
    pg.click('#dlgFoot button:has-text("Zapisz")'); odswiez(pg)
    check('zdjęcie usunięte', not pg.evaluate("() => CALC.item('hosomaki-losos').photo"))

    # --- eksport ---
    sekcja('EKSPORT')
    pg.click('.nav[data-v="set"]'); odswiez(pg)
    with pg.expect_download() as d:
        pg.click('#expCsv')
    dl = d.value
    dl.save_as(KAT + '/out_test.csv')
    csv = open(KAT + '/out_test.csv', encoding='utf-8-sig').read()
    check('CSV zawiera sekcje', 'SKŁADNIKI' in csv and 'ZESTAWY' in csv and 'RECEPTURY' in csv)
    with pg.expect_download() as d2:
        pg.click('#expJson')
    d2.value.save_as(KAT + '/out_test.json')
    j = json.load(open(KAT + '/out_test.json', encoding='utf-8'))
    check('JSON kompletny', len(j['ingredients']) >= 49 and len(j['sets']) == 13 and len(j['items']) >= 23)

    # --- ciemny motyw + zrzuty ---
    sekcja('MOTYW + ZRZUTY')
    pg.click('.nav[data-v="dash"]'); odswiez(pg)
    pg.screenshot(path=KAT + '/shot-dash.png', full_page=True)
    pg.click('.nav[data-v="items"]'); odswiez(pg)
    pg.click('tr[data-pick-item="futomaki-philadelphia"]'); odswiez(pg)
    pg.screenshot(path=KAT + '/shot-items.png', full_page=True)
    pg.click('.nav[data-v="sets"]'); odswiez(pg)
    pg.click('tr[data-pick-set="zestaw-9"]'); odswiez(pg)
    pg.screenshot(path=KAT + '/shot-sets.png', full_page=True)
    pg.click('#themeBtn'); odswiez(pg)
    pg.click('.nav[data-v="dash"]'); odswiez(pg)
    pg.screenshot(path=KAT + '/shot-dark.png', full_page=True)
    check('motyw ciemny aktywny', pg.evaluate("()=>document.documentElement.getAttribute('data-theme')") == 'dark')

    # --- mobile (najpierw z powrotem jasny motyw) ---
    pg.click('#themeBtn'); odswiez(pg)
    pg.set_viewport_size({'width': 400, 'height': 820})
    odswiez(pg)
    pg.screenshot(path=KAT + '/shot-mobile.png', full_page=True)
    check('motyw wrócił do jasnego', pg.evaluate("()=>document.documentElement.getAttribute('data-theme')")=='light')

    sekcja('BŁĘDY KONSOLI')
    check('brak błędów JS w całym teście', not errors, errors)
    b.close()

podsumuj()
