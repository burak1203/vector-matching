#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B sirketi (Gunsan) PDF fiyat listesini CSV'ye cevirir.

Tek seferlik donusturme aracidir; src/ altina bagimli degildir ve src/ tarafindan
import edilmez.

Kullanim:
    python scripts/pdf_to_csv.py
    python scripts/pdf_to_csv.py --pdf "data/raw/....pdf" --out data/raw/gunsan.csv

--------------------------------------------------------------------------
Neden pdfplumber'in hazir extract_text()'i kullanilmiyor
--------------------------------------------------------------------------
PDF, Excel'den saga hizalanmis basilmis. Sayisal hucrelerin soluna dolgu amacli
BOSLUK karakterleri konmus ve bu bosluklarin x koordinatlari rakamlarin uzerine
BINIYOR. Karakterler x'e gore siralaninca dolgu boslugu rakamlarin arasina
dusuyor ve fiyat bolunuyor:
    "131,80"    -> "1 31,80"
    "23.848,00" -> "2 3.848,00"
Cozum: bosluk karakterlerini tamamen atmak, kalan karakterleri x mesafesine gore
kumelemek. Belge uzerinde olculen bosluk dagilimi iki tepeli:
    kelime ici   : 0.0 - 0.2 pt
    kelime arasi : 1.9 - 2.6 pt
    kolon arasi  : 10.2 pt ve uzeri
2.6 ile 10.2 arasinda HIC bosluk yok; 6.0 pt esigi kolon ayrimini kesin yapar.

--------------------------------------------------------------------------
Neden kolonlar baslik satirindan, x konumuna gore eslestiriliyor
--------------------------------------------------------------------------
Belgede en az dort farkli tablo duzeni var:
    1) Referans | Urun Adi | Koli | Kutu | Fiyat            (cogunluk)
    2) Referans | Urun Adi | Modul Olcusu | Koli | Kutu | Fiyat   (modul sayfalari)
    3) Urun Adi | <renk1> | <renk2> | <renk3> | Koli | Kutu | Fiyat
       (capraz tablo: her rengin AYRI referans numarasi var - s.8, s.12)
    4) Referans | Aciklama | ... | KUTU | KOLI | Fiyat
       (s.44 ve sonrasi: koli/kutu sirasi TERS)
Sabit pozisyona gore atama yapilsaydi 4. duzende koli ile kutu sessizce yer
degistirirdi. Hucreler baslik kolonlarinin x araliklarina gore eslestiriliyor;
bu hem sirayi hem de bos birakilmis ara hucreleri dogru ele aliyor.
"""

from __future__ import annotations

import argparse
import csv
import itertools
import re
import sys
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

try:
    import pdfplumber
except ImportError:  # pragma: no cover
    sys.exit("pdfplumber kurulu degil.  ->  python -m pip install pdfplumber")


# --------------------------------------------------------------------------
# Sabitler
# --------------------------------------------------------------------------

HUCRE_BOSLUK_ESIGI = 6.0     # ayni satirdaki karakterleri hucrelere bolen esik (pt)
# Kelime arasi bosluk yazi tipi boyutuyla oleklenir (olculen oran ~0.22 x punto:
# 9.24 pt govdede 2.04-2.13 pt, 6.84 pt baslikta 1.46-1.55 pt). Sabit esik
# kullanildiginda kucuk puntolu basliklar "KUTUPAC 220V" gibi bitisiyordu.
KELIME_BOSLUK_ORANI = 0.15
SATIR_TOLERANSI = 3.0        # ayni satira ait sayilacak dikey tolerans (pt)
BASLIK_BLOK_MESAFESI = 15.0  # baslik blogunun kac pt yukari/asagi uzanabilecegi

# Tekrar eden sayfa/bolum basliklari (sadelestirilmis, buyuk harf).
BOLUM_BASLIKLARI = (
    "ANAHTAR VE PRIZ SERILERI",
    "SIVA ALTI ANAHTAR VE PRIZ SERILERI",
    "SIVA USTU ANAHTAR VE PRIZ SERILERI",
    "IP44 ANAHTAR VE PRIZ SERILERI",
    "CERCEVE SERILERI",
    "DESIGN CERCEVE SERILERI",
    "MODULER CERCEVE SERILERI",
    "MODULER LUX CERCEVE SERILERI",
    "CERCEVELER & SIVA USTU KASA",
    "MODUL GRUBU",
    "KAPAK GRUBU",
    "KARKAS VE KASA GRUBU",
    "METALIK MODUL GRUBU",
    "METALIK KAPAK GRUBU",
    "METALIK CERCEVE GRUBU",
    "GRUP PRIZ SERILERI",
    "ZEMIN VE MASA PRIZLERI",
    "ELEKTRIK IZOLASYON BANTLARI",
    "ZAMAN SAATI",
    "OTOMATIK SIGORTALAR",
    "KOMPAKT SALTERLER",
    "KONTAKTOR",
    "MINI KONTAKTOR",
    "TERMIK ROLELER",
    "KOMPANZASYON KONTAKTORLERI",
    "KONDANSATOR",
    "MOTOR KORUMA SALTERLERI",
    "PARAFUDR",
    "AC TIP KACAK AKIM",
    "A TIP KACAK AKIM",
    "10 KA AC TIP KACAK AKIM",
    "10 KA A TIP KACAK AKIM",
    "SABIT TIP KOMPAKT SALTER AKSESUARLARI",
    "AYAR SAHALI TIP KOMPAKT SALTER AKSESUARLARI",
    "YANGIN KORUMALI KOMPAKT SALTERLER",
    "MINI KONTAKTOR AKSESUARLARI",
)

# Kolon basligi kelimeleri. Tek hucreye dusmus baslik parcalarini ("Liste Fiyati")
# seri etiketinden ayirmak icin kullanilir.
KOLON_BASLIK_KELIMELERI = {
    "koli", "kutu", "adet", "adeti", "liste", "fiyati", "tl", "modul", "olcusu",
    "referans", "no", "urun", "adi", "aciklama",
}

# Isim sonundaki ", <renk>" ekini ayirmak ve capraz tablo kolonlarini tanimak
# icin cekirdek renk sozlugu. Belgedeki "XX:" lejantlarindan bulunan renkler
# calisma aninda buna eklenir (bkz. RenkSozlugu).
RENK_SOZLUGU_CEKIRDEK = {
    "fildisi beyazi", "beyaz", "krem", "gumus", "fume", "metalik bej",
    "metalik siyah", "mocha", "antrasit", "siyah", "gri", "inox", "aluminyum",
    "kesekagidi", "sampanya", "bronz", "altin", "titanyum", "camel", "kahve",
}

# Renk bloku basliklari: urun grubu degil, altindaki satirlarin rengini belirler.
RENK_BLOK_BASLIKLARI = {"beyaz/krem", "beyaz / krem", "metalik", "metalik seri"}

# Turkce fiyat: binlik nokta, ondalik virgul.  131,80 / 1.465,50 / 17.012,00
FIYAT_DESENI = re.compile(r"^\d{1,3}(?:\.\d{3})*,\d{1,2}$")

# Referans no: 01569300-250101, 0140XX00-Y50101, OS3C1100-06, KA32-25\30, GMT100
REFERANS_DESENI = re.compile(r"^[0-9A-ZÇĞİÖŞÜ][0-9A-ZÇĞİÖŞÜ.\-\\/]{3,}$")

# Lejant:  "XX: Fildisi Beyazi (93), Beyaz (11)" / "Baglanti Tipi (Y): Vidali (1)"
# Gruplar: 1=yalin yer tutucu, 2=etiket, 3=parantezli yer tutucu, 4=govde
LEJANT_DESENI = re.compile(
    r"^\s*(?:([A-ZÇĞİÖŞÜ]{1,3})|(.*?)\s*\(([A-Z])\))\s*:\s*(.+)$")

# Baslik hucresi olarak taninan kolon adlari.
BASLIK_ANAHTARLARI = ("referans", "urun adi", "aciklama")

TR_HARITA = str.maketrans("ıİşŞğĞüÜöÖçÇ", "iIsSgGuUoOcC")


def sadelestir(s: str) -> str:
    """Karsilastirma icin Turkce-guvenli sadelestirme. Sadece bu dosyada baslik ve
    renk eslestirmek icin kullanilir; src/normalize.py'nin yerini tutmaz."""
    s = str(s).translate(TR_HARITA).lower()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(s.split())


# --------------------------------------------------------------------------
# Veri tipleri
# --------------------------------------------------------------------------

@dataclass
class Hucre:
    metin: str
    x0: float
    x1: float

    @property
    def orta(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class Satir:
    ust: float
    hucreler: list[Hucre]

    @property
    def duz_metin(self) -> str:
        return "  ".join(h.metin for h in self.hucreler)


@dataclass
class Kolon:
    etiket: str
    x0: float
    x1: float
    alan: str          # referans_no | urun_adi | koli_adet | kutu_adet | fiyat | renk_ref | ek
    renk: str = ""     # alan == "renk_ref" ise kolonun rengi


@dataclass
class Duzen:
    """Bir tablonun baslik blogundan cikarilan kolon duzeni."""
    kolonlar: list[Kolon] = field(default_factory=list)
    sinirlar: list[float] = field(default_factory=list)  # kolonlar arasi x sinirlari
    ham_baslik: str = ""
    ilk_indeks: int = -1      # baslik blogunun sayfa icindeki ilk satir indeksi
    son_indeks: int = -1      # ... ve son satir indeksi

    @property
    def gecerli(self) -> bool:
        return bool(self.kolonlar)

    @property
    def capraz_mi(self) -> bool:
        """Her rengin ayri referans kolonu oldugu capraz tablo mu?"""
        return sum(1 for k in self.kolonlar if k.alan == "renk_ref") >= 2

    def kolon_bul(self, hucre: Hucre) -> Kolon | None:
        """Hucreyi merkezine gore kolon araliklarindan birine yerlestirir."""
        if not self.kolonlar:
            return None
        merkez = hucre.orta
        for i, sinir in enumerate(self.sinirlar):
            if merkez < sinir:
                return self.kolonlar[i]
        return self.kolonlar[-1]


@dataclass
class Sorun:
    sayfa: int
    ust: float
    sebep: str
    ham: str


@dataclass
class Sayac:
    okunan_satir: int = 0
    csv_satiri: int = 0
    veri_satiri: int = 0
    baslik_atlandi: int = 0
    grup_basligi: int = 0
    lejant: int = 0
    ayristirilamadi: int = 0
    acilan_satir: int = 0            # yer tutucusu acilan sablon satiri
    acilimdan_gelen: int = 0         # bu satirlardan uretilen kayit sayisi
    cozulemeyen_yer_tutucu: int = 0


# --------------------------------------------------------------------------
# PDF -> satir / hucre
# --------------------------------------------------------------------------

def _satirlara_bol(karakterler: list[dict]) -> list[list[dict]]:
    """Karakterleri dikey YAKINLIGA gore satirlara boler.

    Sabit genislikte kova (int(top/tolerans)) kullanilamaz: ayni gorsel satirdaki
    karakterlerin 'top' degerleri yazi tipine gore ~0.6 pt oynuyor ve kova sinirina
    denk gelen satirlar ikiye bolunuyordu (s.65'te 4 urun satiri boyle bolunmustu).
    """
    karakterler.sort(key=lambda c: c["top"])
    satirlar: list[list[dict]] = []
    aktif = [karakterler[0]]
    ilk_ust = karakterler[0]["top"]

    for c in karakterler[1:]:
        if c["top"] - ilk_ust <= SATIR_TOLERANSI:
            aktif.append(c)
        else:
            satirlar.append(aktif)
            aktif = [c]
            ilk_ust = c["top"]

    satirlar.append(aktif)
    return satirlar


def sayfa_satirlari(sayfa) -> list[Satir]:
    """Sayfayi satirlara, satirlari hucrelere boler. Bosluk karakterleri atilir."""
    karakterler = [c for c in sayfa.chars if not c["text"].isspace()]
    if not karakterler:
        return []

    satirlar: list[Satir] = []
    for kume in _satirlara_bol(karakterler):
        grup = sorted(kume, key=lambda c: c["x0"])
        hucreler: list[Hucre] = []
        parcalar = [grup[0]["text"]]
        h_x0, h_x1 = grup[0]["x0"], grup[0]["x1"]

        for onceki, simdiki in zip(grup, grup[1:]):
            bosluk = simdiki["x0"] - onceki["x1"]
            if bosluk > HUCRE_BOSLUK_ESIGI:
                hucreler.append(Hucre("".join(parcalar).strip(), h_x0, h_x1))
                parcalar = [simdiki["text"]]
                h_x0, h_x1 = simdiki["x0"], simdiki["x1"]
            else:
                punto = max(onceki.get("size") or 0.0, simdiki.get("size") or 0.0)
                if bosluk >= KELIME_BOSLUK_ORANI * punto:
                    parcalar.append(" ")
                parcalar.append(simdiki["text"])
                h_x1 = max(h_x1, simdiki["x1"])

        hucreler.append(Hucre("".join(parcalar).strip(), h_x0, h_x1))
        hucreler = [h for h in hucreler if h.metin]
        if hucreler:
            satirlar.append(Satir(ust=grup[0]["top"], hucreler=hucreler))

    return satirlar


# --------------------------------------------------------------------------
# Satir siniflandirma yardimcilari
# --------------------------------------------------------------------------

def fiyat_coz(metin: str) -> Decimal | None:
    """Turkce formatli fiyati Decimal'e cevirir. Uymuyorsa None."""
    t = metin.strip()
    if not FIYAT_DESENI.match(t):
        return None
    try:
        return Decimal(t.replace(".", "").replace(",", "."))
    except InvalidOperation:
        return None


def satirda_fiyat(satir: Satir) -> Decimal | None:
    return fiyat_coz(satir.hucreler[-1].metin) if satir.hucreler else None


def referans_mi(metin: str) -> bool:
    return bool(REFERANS_DESENI.match(metin.strip()))


def bolum_basligi_mi(satir: Satir) -> bool:
    if len(satir.hucreler) != 1:
        return False
    d = sadelestir(satir.duz_metin).upper()
    return any(d.startswith(b) for b in BOLUM_BASLIKLARI)


def baslik_satiri_mi(satir: Satir) -> bool:
    """'Referans No | Urun Adi | ...' gibi tablo baslik satiri."""
    d = sadelestir(satir.duz_metin)
    return len(satir.hucreler) >= 2 and any(a in d for a in BASLIK_ANAHTARLARI)


def baslik_parcasi_mi(metin: str) -> bool:
    """Tek hucreye dusmus kolon basligi parcasi mi? ('Liste Fiyati', 'Koli Kutu')

    Bazi sayfalarda kolon basligi 'Liste Fiyati' tek basina bir satirda duruyor
    (s.46, 47, 54, 62). En az iki hucre sarti aradigi icin baslik_eki_mi bunlari
    yakalamiyor ve seri etiketi saniliyorlardi.
    """
    kelimeler = [k for k in re.split(r"[^a-z0-9]+", sadelestir(metin)) if k]
    return bool(kelimeler) and all(k in KOLON_BASLIK_KELIMELERI for k in kelimeler)


def baslik_eki_mi(satir: Satir) -> bool:
    """Baslik blogunun ust/alt satirlari: 'Koli Kutu Liste Fiyati', '(Adet) (Adet) (TL)',
    'Guc /kW  Anma Akimi', 'AC -3 380/400V  AC -3 380/400V'.

    Ayirt edici olcut: en az iki hucre (grup basliklari tek hucreye dusuyor),
    fiyat yok, ilk hucre referans desenine uymuyor.
    """
    if len(satir.hucreler) < 2:
        return False
    if satirda_fiyat(satir) is not None:
        return False
    return not referans_mi(satir.hucreler[0].metin)


def lejant_coz(metin: str) -> tuple[str, str, dict[str, str]] | None:
    """Lejant satirini cozer.

        "XX: Fildisi Beyazi (93), Beyaz (11)"
            -> ("XX", "", {"93": "Fildisi Beyazi", "11": "Beyaz"})
        "Baglanti Tipi (Y): Vidali (1), Klipsli (2)"
            -> ("Y", "Baglanti Tipi", {"1": "Vidali", "2": "Klipsli"})

    Belgede UC ayri yazim var, ucu de destekleniyor:
        ad (kod) : "XX: Fildisi Beyazi (93), Beyaz (11)"          (s.6)
        kod (ad) : "XX: 11 (Beyaz), 12 (Krem)"                    (s.13)
        ad: kod  : "XX: Ceviz: 20, Akcaagac: 23, Kiraz: 24"       (s.14, 23, 29)
    Ucuncu yazim onceden lejant sayilmiyordu; satir tek hucreye dustugu icin
    urun grubu basligi saniliyor ve o sayfalarin yer tutuculari acilamiyordu.
    """
    m = LEJANT_DESENI.match(metin)
    if not m:
        return None
    yer_tutucu = (m.group(1) or m.group(3) or "").strip()
    if not yer_tutucu:
        return None
    etiket = (m.group(2) or "").strip()
    govde = m.group(4)

    ciftler: list[tuple[str, str]] = re.findall(r"([^,()]+?)\s*\(([^)]+)\)", govde)
    if not ciftler:
        # "ad: kod, ad: kod" yazimi. Kaynakta iki noktanin unutuldugu yerler var
        # (s.37: "... Metalik Bej: 25, Mocha 35"); ayirac yoksa son sayi koddur.
        # Bu geri donus olmadan o renk sessizce dusuyordu.
        for parca in govde.split(","):
            parca = parca.strip()
            if ":" in parca:
                sol, _, sag = parca.partition(":")
                ciftler.append((sol, sag))
            elif (m2 := re.match(r"^(.+?)\s+(\d{1,3})$", parca)):
                ciftler.append((m2.group(1), m2.group(2)))

    tablo: dict[str, str] = {}
    for sol, sag in ciftler:
        sol, sag = sol.strip(), sag.strip()
        if not sol or not sag:
            continue
        if sol.isdigit() and not sag.isdigit():
            tablo[sol] = sag        # kod once
        else:
            tablo[sag] = sol        # ad once
    return (yer_tutucu, etiket, tablo) if tablo else None


def yer_tutuculari_ac(
    kayit: dict[str, str],
    lejantlar: dict[str, tuple[str, dict[str, str]]],
) -> list[dict[str, str]]:
    """Sablon referansi gercek referanslara acar.

        0140XX00-Y50101 + XX:{93,11,12} + Y:{1,2}  ->  6 kayit
        01409300-150101, 01401100-150101, ... 01401200-250101

    Referansin uzunlugu korunur: yer tutucu ile kodun karakter sayisi ayni
    (XX <-> iki haneli renk kodu, Y <-> tek haneli baglanti kodu).
    Yer tutucu icermeyen kayit oldugu gibi doner.
    """
    sablon = kayit["referans_sablon"]
    aktif = [(yt, etiket, tablo)
             for yt, (etiket, tablo) in lejantlar.items() if yt in sablon]
    if not aktif:
        return [kayit]

    sonuc: list[dict[str, str]] = []
    for kombinasyon in itertools.product(*[sorted(t.items()) for _, _, t in aktif]):
        yeni = dict(kayit)
        referans = sablon
        ekler = [kayit["ek_alanlar"]] if kayit["ek_alanlar"] else []
        for (yt, etiket, _), (kod, ad) in zip(aktif, kombinasyon):
            referans = referans.replace(yt, kod, 1)
            if yt.upper() == "XX":
                # Etiketsiz XX her zaman renk kodudur.
                yeni["renk"] = ad
            else:
                ekler.append(f"{etiket or yt}={ad}")
        yeni["referans_no"] = referans
        yeni["ek_alanlar"] = "; ".join(ekler)
        sonuc.append(yeni)
    return sonuc


# --------------------------------------------------------------------------
# Baslik blogundan kolon duzeni
# --------------------------------------------------------------------------

def _alan_belirle(etiket: str, renkler: set[str]) -> tuple[str, str]:
    d = sadelestir(etiket)
    if d in renkler:
        return "renk_ref", etiket.strip()
    if "referans" in d:
        return "referans_no", ""
    if "urun adi" in d or "aciklama" in d:
        return "urun_adi", ""
    if "koli" in d:
        return "koli_adet", ""
    if "kutu" in d:
        return "kutu_adet", ""
    if "liste fiyati" in d or d in ("tl", "(tl)"):
        return "fiyat", ""
    return "ek", ""


def duzen_cikar(blok: list[Satir], renkler: set[str]) -> Duzen:
    """Baslik blogundaki (1-3 fiziksel satir) hucreleri x'e gore birlestirip
    soldan saga kolon listesi ve kolon sinirlari uretir."""
    tum = [h for s in blok for h in s.hucreler]
    if not tum:
        return Duzen()

    tum.sort(key=lambda h: h.x0)
    kumeler: list[list[Hucre]] = [[tum[0]]]
    for h in tum[1:]:
        aktif = kumeler[-1]
        sol = min(x.x0 for x in aktif)
        sag = max(x.x1 for x in aktif)
        # Ust uste binen veya cok yakin baslik parcalari ayni kolondur.
        if h.x0 < sag + HUCRE_BOSLUK_ESIGI and h.x1 > sol - HUCRE_BOSLUK_ESIGI:
            aktif.append(h)
        else:
            kumeler.append([h])

    kolonlar: list[Kolon] = []
    for k in kumeler:
        # Baslik parcalari birden fazla satirda olabilir; ust satirdakiler once.
        etiket = " ".join(x.metin for x in sorted(k, key=lambda c: (c.x0)))
        alan, renk = _alan_belirle(etiket, renkler)
        kolonlar.append(Kolon(etiket=etiket,
                              x0=min(x.x0 for x in k),
                              x1=max(x.x1 for x in k),
                              alan=alan, renk=renk))

    sinirlar = [(a.x1 + b.x0) / 2 for a, b in zip(kolonlar, kolonlar[1:])]
    return Duzen(kolonlar=kolonlar, sinirlar=sinirlar,
                 ham_baslik=" | ".join(k.etiket for k in kolonlar))


def baslik_bloklari(satirlar: list[Satir], renkler: set[str]) -> dict[int, Duzen]:
    """Sayfadaki tum baslik bloklarini ON TARAMA ile bulur.

    On tarama sart: baslik blogu, 'Referans No ...' satirinin USTUNDEKI yardimci
    satirlari da kapsiyor ('Koli Kutu Liste Fiyati', 'Guc /kW  Anma Akimi'). Ana
    dongu satirlari sirayla gezdigi icin bu ust satirlar, baslik satirina
    varilmadan once 'tanimlanamayan satir' diye raporlaniyordu.

    Doner: {blogun ilk satir indeksi: Duzen}. Bloga ait diger indeksler ayni
    Duzen'e degil, atlanmalari icin sozlukte None'a esler.
    """
    bloklar: dict[int, Duzen] = {}
    for i, satir in enumerate(satirlar):
        if not baslik_satiri_mi(satir):
            continue

        blok = [satir]
        ilk = i

        j = i - 1
        while j >= 0 and satir.ust - satirlar[j].ust <= BASLIK_BLOK_MESAFESI:
            if baslik_eki_mi(satirlar[j]) and not bolum_basligi_mi(satirlar[j]):
                blok.append(satirlar[j])
                ilk = j
                j -= 1
            else:
                break

        k = i + 1
        son = i
        while k < len(satirlar) and satirlar[k].ust - satir.ust <= BASLIK_BLOK_MESAFESI:
            if baslik_eki_mi(satirlar[k]):
                blok.append(satirlar[k])
                son = k
                k += 1
            else:
                break

        duzen = duzen_cikar(blok, renkler)
        duzen.ilk_indeks, duzen.son_indeks = ilk, son
        bloklar[ilk] = duzen

    return bloklar


# --------------------------------------------------------------------------
# Ana donusturme
# --------------------------------------------------------------------------

CSV_BASLIKLARI = [
    # istenen sema
    "grup", "referans_no", "referans_sablon", "urun_adi", "renk",
    "koli_adet", "kutu_adet", "fiyat",
    # eslestirme ve izlenebilirlik icin eklenen alanlar
    "seri", "bolum", "sayfa", "ek_alanlar",
]


def ad_renk_ayir(ad_ham: str, renkler: set[str]) -> tuple[str, str]:
    """Isim sonundaki ', <renk>' ekini ayirir.

    Sadece bilinen bir renk adiysa ayirir; "Isikli Etiketli Zil Butonu, 12V"
    gibi satirlarda son parca renk degildir, isimde birakilir.
    """
    if "," not in ad_ham:
        return ad_ham.strip(), ""
    govde, _, son = ad_ham.rpartition(",")
    if sadelestir(son) in renkler:
        return govde.strip(), son.strip()
    return ad_ham.strip(), ""


def _bos_kayit() -> dict[str, str]:
    return {b: "" for b in CSV_BASLIKLARI}


def satiri_isle(
    satir: Satir,
    duzen: Duzen,
    baglam: dict[str, str],
    renkler: set[str],
) -> tuple[list[dict[str, str]], str | None]:
    """Bir veri satirini CSV kayitlarina cevirir.

    Capraz tabloda her renk kolonu ayri bir kayit uretir.
    Doner: (kayitlar, hata_sebebi)
    """
    fiyat = satirda_fiyat(satir)
    if fiyat is None:
        return [], "son hucre fiyat formatina uymuyor"

    govde = satir.hucreler[:-1]          # fiyat kolonu ayri ele alindi
    referans = ""
    ad_ham = ""
    koli = kutu = ""
    renk_refler: list[tuple[str, str]] = []   # (renk, referans)
    ek: list[str] = []

    for hucre in govde:
        kolon = duzen.kolon_bul(hucre)
        if kolon is None:
            ek.append(hucre.metin)
            continue
        if kolon.alan == "referans_no":
            referans = hucre.metin
        elif kolon.alan == "urun_adi":
            ad_ham = hucre.metin
        elif kolon.alan == "koli_adet":
            koli = hucre.metin
        elif kolon.alan == "kutu_adet":
            kutu = hucre.metin
        elif kolon.alan == "renk_ref":
            renk_refler.append((kolon.renk, hucre.metin))
        elif kolon.alan == "fiyat":
            # Baslikta fiyat kolonu varsa ve veri oraya dustuyse yok say;
            # fiyat zaten son hucreden alindi.
            continue
        else:
            ek.append(f"{kolon.etiket.strip()}={hucre.metin}")

    ad, ad_renk = ad_renk_ayir(ad_ham, renkler)

    ortak = _bos_kayit()
    ortak.update(baglam)
    ortak["urun_adi"] = ad
    ortak["koli_adet"] = koli
    ortak["kutu_adet"] = kutu
    ortak["fiyat"] = f"{fiyat:.2f}"
    ortak["ek_alanlar"] = "; ".join(ek)

    if duzen.capraz_mi:
        if not renk_refler:
            return [], "capraz tabloda renk referansi bulunamadi"
        kayitlar = []
        for renk, ref in renk_refler:
            if not referans_mi(ref):
                return [], f"capraz tablo hucresi referans desenine uymuyor: {ref!r}"
            kayit = dict(ortak)
            # Capraz tabloda her renk zaten kendi gercek referansini tasiyor;
            # acilacak yer tutucu yok.
            kayit["referans_no"] = ref
            kayit["referans_sablon"] = ref
            kayit["renk"] = renk
            kayitlar.append(kayit)
        return kayitlar, None

    if not referans:
        return [], "referans kolonu bos"
    if not referans_mi(referans):
        return [], "ilk hucre referans desenine uymuyor"

    # referans_no yer tutucular acilirken blogu_kapat() icinde guncellenir;
    # referans_sablon PDF'te basili haliyle kalir.
    ortak["referans_no"] = referans
    ortak["referans_sablon"] = referans
    ortak["renk"] = ad_renk or baglam.get("renk", "")
    return [ortak], None


def donustur(pdf_yolu: Path, csv_yolu: Path, rapor_yolu: Path, ayirac: str = ";") -> Sayac:
    sayac = Sayac()
    sorunlar: list[Sorun] = []
    kayitlar: list[dict[str, str]] = []
    renkler = set(RENK_SOZLUGU_CEKIRDEK)

    with pdfplumber.open(str(pdf_yolu)) as pdf:
        for sayfa_no, sayfa in enumerate(pdf.pages, start=1):
            satirlar = sayfa_satirlari(sayfa)
            sayac.okunan_satir += len(satirlar)
            if not satirlar:
                continue

            seri = bolum = grup = renk_blok = ""
            duzen = Duzen()
            bloklar = baslik_bloklari(satirlar, renkler)
            # Lejantlar KENDILERINDEN ONCEKI satirlara uygulanir; bu yuzden
            # satirlar tamponlaniyor. Ayni bloga birden fazla lejant gelebiliyor
            # (s.6: once "XX:" renk, hemen ardindan "Baglanti Tipi (Y):"), bu
            # yuzden lejant gorulunce DEGIL, blok kapanirken aciliyor.
            tampon: list[dict[str, str]] = []
            lejantlar: dict[str, tuple[str, dict[str, str]]] = {}

            def blogu_kapat() -> None:
                """Tamponu yer tutuculari acarak bosaltir, lejantlari sifirlar."""
                for kayit in tampon:
                    acilmis = yer_tutuculari_ac(kayit, lejantlar)
                    if len(acilmis) > 1:
                        sayac.acilan_satir += 1
                        sayac.acilimdan_gelen += len(acilmis)
                    for yeni in acilmis:
                        if "XX" in yeni["referans_no"]:
                            sorunlar.append(Sorun(
                                sayfa_no, 0.0,
                                "yer tutucu cozulemedi (sayfada eslesen lejant yok)",
                                yeni["referans_sablon"]))
                            sayac.cozulemeyen_yer_tutucu += 1
                    kayitlar.extend(acilmis)
                tampon.clear()
                lejantlar.clear()

            i = 0
            while i < len(satirlar):
                satir = satirlar[i]
                ham = satir.duz_metin

                # --- tablo baslik blogu (on taramadan) ---
                if i in bloklar:
                    duzen = bloklar[i]
                    sayac.baslik_atlandi += duzen.son_indeks - duzen.ilk_indeks + 1
                    i = duzen.son_indeks + 1
                    continue

                # --- bolum basligi (tekrar eden sayfa basligi) ---
                if bolum_basligi_mi(satir):
                    bolum = ham.strip()
                    sayac.baslik_atlandi += 1
                    i += 1
                    continue

                # --- lejant (XX: renk kodlari) ---
                lejant = lejant_coz(ham)
                if lejant is not None:
                    yer_tutucu, etiket, tablo = lejant
                    for ad_ in tablo.values():
                        renkler.add(sadelestir(ad_))
                    # Lejant tampondaki satirlara blok kapanirken uygulanacak.
                    # Kapsam referanstaki yer tutucuyla belirleniyor: ayni sayfada
                    # yer tutucusuz satirlar da olabiliyor (s.35'te once duz
                    # referansli Karkas/Kasa satirlari, en altta sadece Flat/Mode
                    # cercevelerini kapsayan "XX:" lejanti var).
                    lejantlar[yer_tutucu] = (etiket, tablo)
                    sayac.lejant += 1
                    i += 1
                    continue

                # --- veri satiri ---
                if satirda_fiyat(satir) is not None and len(satir.hucreler) >= 2:
                    if not duzen.gecerli:
                        sorunlar.append(Sorun(sayfa_no, satir.ust,
                                              "tablo basligi gorulmeden veri satiri", ham))
                        sayac.ayristirilamadi += 1
                        i += 1
                        continue

                    baglam = {"grup": grup, "seri": seri, "bolum": bolum,
                              "sayfa": str(sayfa_no), "renk": renk_blok}
                    yeni, hata = satiri_isle(satir, duzen, baglam, renkler)
                    if hata is not None:
                        sorunlar.append(Sorun(sayfa_no, satir.ust,
                                              f"{hata} [{duzen.ham_baslik}]", ham))
                        sayac.ayristirilamadi += 1
                    else:
                        tampon.extend(yeni)
                        sayac.veri_satiri += 1
                    i += 1
                    continue

                # --- tek hucreli baslik: seri / renk bloku / urun grubu ---
                if len(satir.hucreler) == 1:
                    metin = ham.strip()
                    if baslik_parcasi_mi(metin):
                        sayac.baslik_atlandi += 1
                        i += 1
                        continue
                    if not duzen.gecerli:
                        # Tablo baslamadan once gelen tek hucreli satir seri
                        # etiketidir (METALIK, BEYAZ / KREM, EQONA PRATIK ...).
                        # Bu kontrol renk blogu kontrolunden ONCE gelmeli: ayni
                        # metin ("Metalik") sayfa basinda seri etiketi, tablo
                        # icinde ise renk blogu basligi olarak kullaniliyor.
                        seri = metin
                    elif sadelestir(metin) in RENK_BLOK_BASLIKLARI:
                        blogu_kapat()
                        renk_blok = metin
                    else:
                        # Tampon BOSALTILMAZ: lejant sayfanin en altinda tek satir
                        # olabiliyor ve arada birden fazla grup basligi geciyor
                        # (s.6). Kapsam, referanstaki yer tutucuyla belirleniyor.
                        grup = metin
                        renk_blok = ""
                    sayac.grup_basligi += 1
                    i += 1
                    continue

                # --- buraya dusen hicbir sey sessizce atilmaz ---
                if satirda_fiyat(satir) is None:
                    sebep = ("fiyat hucresi yok - urun satiri degil "
                             "(kapak metni, teknik ozellik bloku vb.)")
                else:
                    sebep = "tanimlanamayan satir yapisi"
                sorunlar.append(Sorun(sayfa_no, satir.ust, sebep, ham))
                sayac.ayristirilamadi += 1
                i += 1

            blogu_kapat()

    # csv_satiri ancak yer tutucular acildiktan sonra kesinlesir.
    sayac.csv_satiri = len(kayitlar)
    _csv_yaz(csv_yolu, kayitlar, ayirac)
    _rapor_yaz(rapor_yolu, sorunlar, ayirac)
    _ozet_yaz(sayac, sorunlar, csv_yolu, rapor_yolu)
    return sayac


def _csv_yaz(yol: Path, kayitlar: list[dict[str, str]], ayirac: str) -> None:
    yol.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig: Turkce Excel dosyayi cift tiklayinca dogru acsin.
    with yol.open("w", encoding="utf-8-sig", newline="") as f:
        yazici = csv.DictWriter(f, fieldnames=CSV_BASLIKLARI, delimiter=ayirac)
        yazici.writeheader()
        yazici.writerows(kayitlar)


def _rapor_yaz(yol: Path, sorunlar: list[Sorun], ayirac: str) -> None:
    yol.parent.mkdir(parents=True, exist_ok=True)
    with yol.open("w", encoding="utf-8-sig", newline="") as f:
        yazici = csv.writer(f, delimiter=ayirac)
        yazici.writerow(["sayfa", "y_konum", "sebep", "ham_metin"])
        for s in sorunlar:
            yazici.writerow([s.sayfa, f"{s.ust:.1f}", s.sebep, s.ham])


def _ozet_yaz(sayac: Sayac, sorunlar: list[Sorun], csv_yolu: Path, rapor_yolu: Path) -> None:
    gruplu: dict[str, int] = defaultdict(int)
    for s in sorunlar:
        gruplu[s.sebep.split(" [")[0]] += 1

    siniflanan = (sayac.veri_satiri + sayac.baslik_atlandi + sayac.grup_basligi
                  + sayac.lejant + sayac.ayristirilamadi)

    print()
    print(f"CSV   : {csv_yolu}")
    print(f"Rapor : {rapor_yolu}")
    print()
    print(f"Okunan satir            : {sayac.okunan_satir}")
    print(f"  veri satiri           : {sayac.veri_satiri}")
    print(f"  baslik (atlandi)      : {sayac.baslik_atlandi}")
    print(f"  grup/seri basligi     : {sayac.grup_basligi}")
    print(f"  lejant satiri         : {sayac.lejant}")
    print(f"  AYRISTIRILAMADI       : {sayac.ayristirilamadi}")
    if siniflanan != sayac.okunan_satir:
        print(f"  !! siniflandirma toplami tutmuyor: {siniflanan} != {sayac.okunan_satir}")
    print()
    print(f"Yer tutucu acilimi      : {sayac.acilan_satir} sablon satiri "
          f"-> {sayac.acilimdan_gelen} kayit")
    if sayac.cozulemeyen_yer_tutucu:
        print(f"  !! lejant bulunamayan  : {sayac.cozulemeyen_yer_tutucu}")
    print(f"CSV'ye yazilan satir    : {sayac.csv_satiri}"
          f"  (capraz tablo + yer tutucu acilimi nedeniyle veri satirindan fazla)")

    if gruplu:
        print()
        print("Ayristirilamama sebepleri:")
        for sebep, adet in sorted(gruplu.items(), key=lambda x: -x[1]):
            print(f"  {adet:5d}  {sebep}")


def main() -> int:
    cozumleyici = argparse.ArgumentParser(
        description="Gunsan PDF fiyat listesini CSV'ye cevirir.")
    cozumleyici.add_argument("--pdf", type=Path, default=None,
                             help="Kaynak PDF. Verilmezse data/raw/ icindeki tek PDF kullanilir.")
    cozumleyici.add_argument("--out", type=Path, default=Path("data/raw/gunsan_2026_2.csv"))
    cozumleyici.add_argument("--report", type=Path,
                             default=Path("data/raw/gunsan_2026_2_ayristirilamayan.csv"))
    cozumleyici.add_argument("--delimiter", default=";",
                             help="CSV ayiraci (varsayilan ';', Turkce Excel icin).")
    args = cozumleyici.parse_args()

    pdf_yolu = args.pdf
    if pdf_yolu is None:
        adaylar = sorted(Path("data/raw").glob("*.pdf"))
        if len(adaylar) != 1:
            sys.exit(f"data/raw icinde tam olarak 1 PDF bekleniyordu, {len(adaylar)} bulundu. "
                     f"--pdf ile acikca belirtin.")
        pdf_yolu = adaylar[0]

    if not pdf_yolu.is_file():
        sys.exit(f"PDF bulunamadi: {pdf_yolu}")

    sayac = donustur(pdf_yolu, args.out, args.report, args.delimiter)
    return 0 if sayac.csv_satiri else 1


if __name__ == "__main__":
    raise SystemExit(main())
