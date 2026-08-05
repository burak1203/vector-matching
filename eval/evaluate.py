#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Etiketli set uzerinde sadece-fuzzy referans kosusu ve esik taramasi.

    venv\\Scripts\\python eval/evaluate.py
    venv\\Scripts\\python eval/evaluate.py --gold data/labeled/gold_v1.xlsx

Cikti: terminal + eval/rapor_fuzzy_baseline.txt (ikisi de ayni metin).

CLAUDE.md "Esikler": yuzdeler uydurulmaz, bu sette olculup secilir. Bu modul
o olcumu yapar; config.yaml'a deger YAZMAZ - hangi sayinin sozlesmeye
girecegine insan karar verir.

--------------------------------------------------------------------------
Dort tasarim karari
--------------------------------------------------------------------------
1) ETIKETLI DOSYA io_excel ILE OKUNMUYOR. io_excel fiyat listeleri icindir:
   sutun adlari sirketten sirkete degisir, bu yuzden kolon eslemesi yapar.
   Etiket dosyasi ise BIZIM urettigimiz sabit semali bir dosya; kolonlari
   biliniyor. Buraya io_excel sokmak, degismeyen bir seyi degisebilirmis
   gibi gostermek olurdu.

2) "INSANA GIDEN SATIRI MINIMIZE ET" TEK BASINA ANLAMSIZDIR. Kisitsiz
   optimum her zaman ayni: yesil bandi bos birak, sari bandi bos birak,
   her seyi kirmiziya at -> insana 0 satir gider, hicbir eslesme de
   bulunamaz. Bu yuzden taramaya ikinci kisit konuldu:
       (a) yesil kutuda precision = 1.0   (yanlis eslesme toplu onaylanmasin)
       (b) hicbir ESLESIR kirmiziya dusmesin  (dogru eslesme sessizce kaybolmasin)
   (b)'siz sayilar guzel gorunur ama yalan soyler. Kisit gevsetildiginde ne
   kazanildigi "kayip odunlesmesi" tablosunda ayrica gosteriliyor - kisitsiz
   satir da tabloda duruyor ki degenerasyon gorulsun.

3) ADAYLAR token_set_ratio ILE URETILDI. Bolum 4'teki olcut karsilastirmasi
   sadece SIRALAMA ve ESIK farkini olcer; top-3 recall tavanini DEGISTIRMEZ.
   Baska bir olcut daha iyi esik veriyorsa bu "olcutu degistirelim kurtulduk"
   demek degildir - aday havuzunu ureten sey hala token_set_ratio'dur ve
   havuza hic girmemis dogru eslesme hicbir esikle geri gelmez.

4) SONUC BOLUMU KODDAN URETILIYOR, elle yazilmiyor. Etiketler degisip
   sayilar degistiginde raporun yorumu da degisir; sabit metin yazilsaydi
   rapor bir sonraki kosuda yalan soylemeye baslardi.

--------------------------------------------------------------------------
Embedding kosulari ve ETIKETLEME YANLILIGI  (bolum 5)
--------------------------------------------------------------------------
Etiketli set token_set_ratio'nun top-3'unden uretildi. Embedding baska
ciftler onerir ve o ciftlerin COGUNUN ETIKETI YOKTUR. Bu yuzden iki farkli
olcum yapiliyor ve bunlar birbirine karistirilmamali:

  ADIL (bolum 4)  - ayni 448 etiketli cift, farkli olcutlerle yeniden
      puanlaniyor. Herkes ayni populasyon uzerinde, hepsinin etiketi var.
      "Bu olcut dogru olani ustte siralayabiliyor mu" sorusunu olcer.

  YANLI (bolum 5) - her yontem B havuzunun TAMAMINDAN kendi adayini uretir.
      Embedding'in bulup fuzzy'nin hic onermedigi dogru bir eslesme
      ETIKETSIZDIR ve burada ISKALAMA gibi gorunur. Yani bolum 5'teki
      embedding/hibrit top-3 recall degerleri ALT SINIRDIR ve yanlilik
      fuzzy'nin LEHINEDIR. Fuzzy orada kendi urettigi kumeyi tekrar
      uretir, %100 etiketli calisir.

Sonuc: bolum 5'te embedding fuzzy'yi geciyorsa bu guclu bir bulgudur
(yanliliga ragmen kazanmistir). Geride kaliyorsa SONUCSUZDUR - once
onerdigi etiketsiz ciftler etiketlenmelidir. Rapor bu ayrimi her tabloda
tekrar ediyor, cunku tam da burasi yanlis okunacak yerdir.
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence

PROJE_KOKU = Path(__file__).resolve().parent.parent
if str(PROJE_KOKU) not in sys.path:
    sys.path.insert(0, str(PROJE_KOKU))

try:
    from openpyxl import load_workbook
except ImportError:  # pragma: no cover
    sys.exit("openpyxl kurulu degil.  ->  pip install -r requirements-dev.txt")

try:
    from rapidfuzz import fuzz
except ImportError:  # pragma: no cover
    sys.exit("rapidfuzz kurulu degil.  ->  pip install -r requirements-dev.txt")

import numpy as np

from src.config import bolum, load_config
from src.embed import Cache, Sayac, embed
from src.io_excel import KaynakDosyaHatasi, KolonAyarlari, RawRow, read_price_list
from src.normalize import Sozlukler, norm, normalize

# --------------------------------------------------------------------------
# Sabitler
# --------------------------------------------------------------------------

VARSAYILAN_GOLD = PROJE_KOKU / "data" / "labeled" / "gold_v1.xlsx"
VARSAYILAN_RAPOR = PROJE_KOKU / "eval" / "rapor_fuzzy_baseline.txt"

ESLESIR = "EŞLEŞİR"
ESLESMEZ = "EŞLEŞMEZ"
KARARSIZ = "EMİN DEĞİLİM"

KANONIK_ETIKETLER = (ESLESIR, ESLESMEZ, KARARSIZ)

# Etiketleyen kisi acilir listedeki metni birebir kullanmayabilir (Excel'de
# elle yazmak serbest). Bilinen varyantlar burada karsilanir. ESITLENEN HER
# SATIR RAPORDA BILDIRILIR - sessizce duzeltme yok (CLAUDE.md "Hata yutma yok").
ETIKET_ES_ANLAMLILARI = {
    "eslesir": ESLESIR,
    "eslesiyor": ESLESIR,
    "evet": ESLESIR,
    "eslesmez": ESLESMEZ,
    "eslesmiyor": ESLESMEZ,
    "hayir": ESLESMEZ,
    "emin degilim": KARARSIZ,
    "kararsiz": KARARSIZ,
    "belirsiz": KARARSIZ,
    "suphel": KARARSIZ,
    "supheli": KARARSIZ,
}

BASLIKLAR_BEKLENEN = (
    "cift_id", "a_grup", "a_urun_kodu", "a_urun_adi", "a_fiyat",
    "b_referans", "b_urun_adi", "b_renk", "b_fiyat", "skor",
    "karar", "gerekce",
)

# Esik taramasinda "yesil bandi tamamen bos birak" secenegini temsil eden
# esik; gozlenen en yuksek skorun ustunde herhangi bir deger.
SONSUZ = float("inf")

GENISLIK = 76


class EtiketDosyasiHatasi(Exception):
    """Etiket dosyasi okunamadi veya beklenen semada degil."""


# --------------------------------------------------------------------------
# Veri tipleri
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class EtiketSatiri:
    """Etiketli dosyanin tek satiri: bir (A urunu, B adayi) cifti."""

    satir_no: int          # xlsx satir numarasi - uyarilarda insana gosterilir
    cift_id: str
    urun_id: str           # cift_id'nin "-" oncesi: ayni A urununun 3 satiri
    rutbe: int             # 1..N, fuzzy skoruna gore aday sirasi
    a_grup: str
    a_urun_kodu: str
    a_urun_adi: str
    b_referans: str
    b_urun_adi: str
    skor: float
    karar: str             # kanoniklestirilmis etiket ("" = doldurulmamis)
    ham_karar: str         # dosyada birebir yazan (uyarilarda gosterilir)
    gerekce: str

    @property
    def pozitif(self) -> bool:
        return self.karar == ESLESIR

    @property
    def negatif(self) -> bool:
        return self.karar == ESLESMEZ

    @property
    def olculebilir(self) -> bool:
        """Metrik hesabina giren satir: sadece ESLESIR/ESLESMEZ."""
        return self.karar in (ESLESIR, ESLESMEZ)


@dataclass(frozen=True)
class Dagilim:
    """Bir skor kumesinin bes sayilik ozeti."""

    n: int
    en_kucuk: float
    ceyrek1: float
    medyan: float
    ceyrek3: float
    en_buyuk: float

    @classmethod
    def hesapla(cls, degerler: Iterable[float]) -> "Dagilim":
        s = sorted(float(d) for d in degerler)
        if not s:
            return cls(0, 0.0, 0.0, 0.0, 0.0, 0.0)
        if len(s) == 1:
            return cls(1, s[0], s[0], s[0], s[0], s[0])
        # method="inclusive": kucuk orneklemde uc degerleri disari tasirmaz.
        q1, med, q3 = statistics.quantiles(s, n=4, method="inclusive")
        return cls(len(s), s[0], q1, med, q3, s[-1])


@dataclass(frozen=True)
class EsikSecimi:
    """Bir (sari, yesil) esik ikilisinin sonucu."""

    yesil: float | None    # None -> yesil bant kurulamadi
    sari: float | None     # None -> sari bant bos (her sey yesil ya da kirmizi)
    yesil_n: int
    sari_n: int
    kirmizi_n: int
    yesil_dogru: int       # yesildeki ESLESIR
    yesil_yanlis: int      # yesildeki ESLESMEZ - kisit geregi 0 olmali
    kacan_eslesme: int     # kirmiziya dusen ESLESIR
    toplam_pozitif: int
    # Ayni bolunmeyi veren esik araligi: (alt, ust]. config.yaml'a yazilacak
    # sayi bu araliktan secilir; tam gozlenen skora oturtmak kirilgandir.
    yesil_alt: float | None = None
    sari_alt: float | None = None

    @property
    def yesil_precision(self) -> float | None:
        return None if self.yesil_n == 0 else self.yesil_dogru / self.yesil_n

    @property
    def yakalanan(self) -> int:
        """Yesil + sari icinde kalan ESLESIR sayisi (kaybolmayanlar)."""
        return self.toplam_pozitif - self.kacan_eslesme

    @property
    def yesil_pay(self) -> float | None:
        """Yesil esik ile en yakin yanlis eslesme arasindaki mesafe."""
        if self.yesil is None or self.yesil_alt is None:
            return None
        return self.yesil - self.yesil_alt

    @property
    def yesil_onerilen(self) -> float | None:
        """Araligin ortasi: gozlenen skora tam oturmayan, biraz daha saglam esik."""
        if self.yesil is None or self.yesil_alt is None:
            return self.yesil
        return round((self.yesil + self.yesil_alt) / 2, 1)


@dataclass
class Uyari:
    """Insanin gormesi gereken tekil sorun. Satir numarasi ile gosterilir."""

    tur: str
    satir_no: int | None
    mesaj: str


@dataclass
class SaglikRaporu:
    etiket_sayilari: Counter = field(default_factory=Counter)
    ham_etiket_sayilari: Counter = field(default_factory=Counter)
    urun_sayisi: int = 0
    sifir_eslesir: int = 0
    tek_eslesir: int = 0
    coklu_eslesir: int = 0
    coklu_ornekler: list[tuple[str, str, list[str]]] = field(default_factory=list)
    sadece_kararsiz: int = 0
    bos_karar: list[int] = field(default_factory=list)
    uyarilar: list[Uyari] = field(default_factory=list)
    tekrarlanan_ad: int = 0
    tekrarlanan_ad_cesidi: int = 0
    aday_sayisi_dagilimi: Counter = field(default_factory=Counter)


# --------------------------------------------------------------------------
# Okuma
# --------------------------------------------------------------------------


def _metin(deger: object) -> str:
    return "" if deger is None else str(deger).strip()


def _kanoniklestir(ham: str) -> tuple[str, bool]:
    """(kanonik etiket, birebir_miydi) dondurur.

    Bilinmeyen deger "" doner - bos sayilir ve uyarilir, tahmin edilmez.
    """
    if not ham:
        return "", True
    if ham in KANONIK_ETIKETLER:
        return ham, True
    anahtar = norm(ham)
    return ETIKET_ES_ANLAMLILARI.get(anahtar, ""), False


def etiketleri_oku(yol: Path) -> tuple[list[EtiketSatiri], list[Uyari]]:
    """Etiketli xlsx'i okur. Bozuk satir DUSURULMEZ, uyari olarak raporlanir."""
    if not yol.is_file():
        raise EtiketDosyasiHatasi(f"etiket dosyasi bulunamadi: {yol}")

    wb = load_workbook(yol, data_only=True)
    ws = wb.active
    basliklar = [_metin(h.value) for h in ws[1]]
    eksik = [b for b in BASLIKLAR_BEKLENEN if b not in basliklar]
    if eksik:
        raise EtiketDosyasiHatasi(
            f"etiket dosyasinda beklenen sutunlar yok: {', '.join(eksik)}\n"
            f"  bulunan: {', '.join(basliklar)}\n"
            f"  dosya scripts/etiket_adaylari.py ciktisi olmali.")
    sutun = {b: i + 1 for i, b in enumerate(basliklar)}

    satirlar: list[EtiketSatiri] = []
    uyarilar: list[Uyari] = []

    for r in range(2, ws.max_row + 1):
        def hucre(ad: str) -> object:
            return ws.cell(r, sutun[ad]).value

        cift_id = _metin(hucre("cift_id"))
        if not cift_id:
            continue  # tamamen bos satir - dosya sonu dolgusu, hata degil

        # cift_id formati "0001-2": urun sirasi ve aday rutbesi.
        urun_id, _, rutbe_s = cift_id.partition("-")
        try:
            rutbe = int(rutbe_s)
        except ValueError:
            rutbe = 0
            uyarilar.append(Uyari(
                "bozuk_cift_id", r,
                f"cift_id cozumlenemedi: {cift_id!r} (beklenen bicim: 0001-2)"))

        ham_skor = hucre("skor")
        try:
            skor = float(ham_skor)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            skor = float("nan")
            uyarilar.append(Uyari(
                "bozuk_skor", r, f"skor sayiya cevrilemedi: {ham_skor!r}"))

        ham_karar = _metin(hucre("karar"))
        karar, birebir = _kanoniklestir(ham_karar)
        if ham_karar and not karar:
            uyarilar.append(Uyari(
                "taninmayan_etiket", r,
                f"karar hucresi anlasilmadi: {ham_karar!r} "
                f"(bekleniyor: {' / '.join(KANONIK_ETIKETLER)}) "
                f"-> bu satir metrik disi birakildi"))
        elif ham_karar and not birebir:
            uyarilar.append(Uyari(
                "sozluk_disi_etiket", r,
                f"{ham_karar!r} acilir liste disinda; {karar!r} sayildi"))

        satirlar.append(EtiketSatiri(
            satir_no=r,
            cift_id=cift_id,
            urun_id=urun_id,
            rutbe=rutbe,
            a_grup=_metin(hucre("a_grup")),
            a_urun_kodu=_metin(hucre("a_urun_kodu")),
            a_urun_adi=_metin(hucre("a_urun_adi")),
            b_referans=_metin(hucre("b_referans")),
            b_urun_adi=_metin(hucre("b_urun_adi")),
            skor=skor,
            karar=karar,
            ham_karar=ham_karar,
            gerekce=_metin(hucre("gerekce")),
        ))

    if not satirlar:
        raise EtiketDosyasiHatasi(f"etiket dosyasinda veri satiri yok: {yol}")
    return satirlar, uyarilar


def urunlere_grupla(satirlar: Sequence[EtiketSatiri]) -> dict[str, list[EtiketSatiri]]:
    """urun_id -> o A urununun aday satirlari (rutbeye gore sirali)."""
    gruplar: dict[str, list[EtiketSatiri]] = defaultdict(list)
    for s in satirlar:
        gruplar[s.urun_id].append(s)
    return {k: sorted(v, key=lambda s: s.rutbe) for k, v in sorted(gruplar.items())}


# --------------------------------------------------------------------------
# 1. Saglik kontrolu
# --------------------------------------------------------------------------


def saglik_kontrolu(satirlar: Sequence[EtiketSatiri],
                    okuma_uyarilari: Sequence[Uyari]) -> SaglikRaporu:
    rapor = SaglikRaporu(uyarilar=list(okuma_uyarilari))
    rapor.ham_etiket_sayilari = Counter(s.ham_karar or "(bos)" for s in satirlar)
    rapor.etiket_sayilari = Counter(s.karar or "(bos)" for s in satirlar)
    rapor.bos_karar = [s.satir_no for s in satirlar if not s.karar]

    gruplar = urunlere_grupla(satirlar)
    rapor.urun_sayisi = len(gruplar)
    rapor.aday_sayisi_dagilimi = Counter(len(v) for v in gruplar.values())

    for urun_id, adaylar in gruplar.items():
        pozitifler = [a for a in adaylar if a.pozitif]
        if len(pozitifler) == 0:
            rapor.sifir_eslesir += 1
            # Hicbir ESLESIR yok ama KARARSIZ var: karar askida, bu urun
            # "eslesme bulunamadi" hanesine kesin olarak yazilamaz.
            if any(a.karar == KARARSIZ for a in adaylar):
                rapor.sadece_kararsiz += 1
        elif len(pozitifler) == 1:
            rapor.tek_eslesir += 1
        else:
            rapor.coklu_eslesir += 1
            rapor.coklu_ornekler.append((
                urun_id,
                pozitifler[0].a_urun_adi,
                [f"{p.b_urun_adi} [{p.b_referans}] {p.skor:g}" for p in pozitifler],
            ))

    # Tabakali ornekleme ayni urun adini farkli renk gruplarindan iki kez
    # secebilir; bu ornek buyuklugunu sisirir, bilinmesi gerekir.
    adlar = Counter(adaylar[0].a_urun_adi for adaylar in gruplar.values())
    rapor.tekrarlanan_ad = sum(n for ad, n in adlar.items() if n > 1)
    rapor.tekrarlanan_ad_cesidi = sum(1 for ad, n in adlar.items() if n > 1)

    return rapor


# --------------------------------------------------------------------------
# 2. Sadece-fuzzy referans kosusu
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class BaselineRaporu:
    urun_sayisi: int
    top1_dogru: int
    top3_bulunan: int
    top3_askida: int          # sadece KARARSIZ'i olan urunler
    pozitif_dagilim: Dagilim
    negatif_dagilim: Dagilim
    rutbe_dagilimi: Counter
    cakisma_alt: float | None
    cakisma_ust: float | None
    histogram: list[tuple[float, float, int, int]]


def _histogram(pozitif: Sequence[float], negatif: Sequence[float],
               adim: float = 5.0) -> list[tuple[float, float, int, int]]:
    """[(alt, ust, pozitif_n, negatif_n)] - cakisma bolgesi goze batsin diye."""
    hepsi = list(pozitif) + list(negatif)
    if not hepsi:
        return []
    alt = (min(hepsi) // adim) * adim
    kutular: list[tuple[float, float, int, int]] = []
    sinir = alt
    while sinir < 100.0:
        ust = sinir + adim
        p = sum(1 for s in pozitif if sinir <= s < ust)
        n = sum(1 for s in negatif if sinir <= s < ust)
        kutular.append((sinir, ust, p, n))
        sinir = ust
    # 100 ayri gosterilir: token_set_ratio'nun tam-kume artefakti tam orada.
    kutular.append((100.0, 100.0,
                    sum(1 for s in pozitif if s >= 100.0),
                    sum(1 for s in negatif if s >= 100.0)))
    return kutular


def fuzzy_baseline(satirlar: Sequence[EtiketSatiri]) -> BaselineRaporu:
    gruplar = urunlere_grupla(satirlar)
    top1 = 0
    top3 = 0
    askida = 0
    for adaylar in gruplar.values():
        en_iyi = min(adaylar, key=lambda a: a.rutbe)
        if en_iyi.pozitif:
            top1 += 1
        if any(a.pozitif for a in adaylar):
            top3 += 1
        elif any(a.karar == KARARSIZ for a in adaylar):
            askida += 1

    olculebilir = [s for s in satirlar if s.olculebilir]
    poz = [s.skor for s in olculebilir if s.pozitif]
    neg = [s.skor for s in olculebilir if s.negatif]

    # Cakisma bolgesi: iki dagilimin birlikte var oldugu skor araligi.
    cakisma_alt = cakisma_ust = None
    if poz and neg:
        alt = max(min(poz), min(neg))
        ust = min(max(poz), max(neg))
        if alt <= ust:
            cakisma_alt, cakisma_ust = alt, ust

    return BaselineRaporu(
        urun_sayisi=len(gruplar),
        top1_dogru=top1,
        top3_bulunan=top3,
        top3_askida=askida,
        pozitif_dagilim=Dagilim.hesapla(poz),
        negatif_dagilim=Dagilim.hesapla(neg),
        rutbe_dagilimi=Counter(s.rutbe for s in olculebilir if s.pozitif),
        cakisma_alt=cakisma_alt,
        cakisma_ust=cakisma_ust,
        histogram=_histogram(poz, neg),
    )


# --------------------------------------------------------------------------
# 3. Esik taramasi
# --------------------------------------------------------------------------


def esik_tara(ciftler: Sequence[tuple[float, bool]],
              izin_verilen_kayip: int = 0) -> EsikSecimi:
    """Yesil precision = 1.0 kisiti altinda sari satir sayisini minimize eder.

    ciftler : (skor, pozitif_mi)
    izin_verilen_kayip : kirmiziya dusmesine razi olunan ESLESIR sayisi.
        0  -> hicbir dogru eslesme kaybedilmez (varsayilan, dogru okuma)
        -1 -> sinirsiz; kisitsiz literal optimum, degenerasyonu gostermek icin

    Tarama tuketicidir: gozlenen butun skorlar kesim noktasi olarak denenir.
    Kapali formulle de cozulebilirdi ama tarama denetlenebilir; kisit
    degistiginde formulu yeniden turetme riski olmuyor.
    """
    ciftler = [(float(s), bool(p)) for s, p in ciftler]
    toplam_pozitif = sum(1 for _, p in ciftler if p)
    if not ciftler:
        return EsikSecimi(None, None, 0, 0, 0, 0, 0, 0, 0)

    skorlar = sorted({s for s, _ in ciftler})
    # Yesil esik adaylari: her gozlenen skor + "yesil bandi hic acma" secenegi.
    yesil_adaylari: list[float] = list(skorlar) + [SONSUZ]
    # Sari esik adaylari: her gozlenen skor + "kirmizi bandi hic acma" secenegi.
    sari_adaylari: list[float] = [-SONSUZ] + list(skorlar)

    en_iyi: EsikSecimi | None = None
    en_iyi_anahtar: tuple | None = None

    for yesil in yesil_adaylari:
        yesil_dogru = sum(1 for s, p in ciftler if s >= yesil and p)
        yesil_yanlis = sum(1 for s, p in ciftler if s >= yesil and not p)
        if yesil_yanlis:
            continue  # kisit (a): yesilde tek bir yanlis bile olamaz
        yesil_n = yesil_dogru

        for sari in sari_adaylari:
            if sari > yesil:
                continue
            kirmizi_n = sum(1 for s, _ in ciftler if s < sari)
            kacan = sum(1 for s, p in ciftler if s < sari and p)
            if izin_verilen_kayip >= 0 and kacan > izin_verilen_kayip:
                continue  # kisit (b)
            sari_n = len(ciftler) - yesil_n - kirmizi_n

            # Once sari satiri azalt (istenen amac), esitlikte daha cok yesil,
            # sonra daha az kayip, sonra deterministik olsun diye esik degeri.
            anahtar = (sari_n, -yesil_n, kacan, yesil, -sari)
            if en_iyi_anahtar is None or anahtar < en_iyi_anahtar:
                en_iyi_anahtar = anahtar
                # Ayni bolunmeyi veren en dusuk esik: bir alttaki gozlenen skor.
                # Aradaki bosluk "pay"dir; pay ne kadar darsa esik o kadar
                # kirilgandir ve raporda gorulmesi gerekir.
                altlar = [s for s in skorlar if s < yesil]
                sari_altlar = [s for s in skorlar if s < sari]
                en_iyi = EsikSecimi(
                    yesil=None if yesil == SONSUZ else yesil,
                    sari=None if sari == -SONSUZ else sari,
                    yesil_n=yesil_n,
                    sari_n=sari_n,
                    kirmizi_n=kirmizi_n,
                    yesil_dogru=yesil_dogru,
                    yesil_yanlis=yesil_yanlis,
                    kacan_eslesme=kacan,
                    toplam_pozitif=toplam_pozitif,
                    yesil_alt=max(altlar) if altlar and yesil != SONSUZ else None,
                    sari_alt=max(sari_altlar) if sari_altlar else None,
                )

    assert en_iyi is not None  # yesil=SONSUZ, sari=-SONSUZ her zaman gecerli
    return en_iyi


def kayip_odunlesmesi(ciftler: Sequence[tuple[float, bool]],
                      kayiplar: Sequence[int] = (0, 1, 2, 3, 5, 10, -1),
                      ) -> list[tuple[int, EsikSecimi]]:
    """Her izin verilen kayip degeri icin optimumu dondurur."""
    return [(k, esik_tara(ciftler, k)) for k in kayiplar]


# --------------------------------------------------------------------------
# 4. Olcut karsilastirmasi (ek bolum)
# --------------------------------------------------------------------------

OLCUTLER: dict[str, Callable[[str, str], float]] = {
    "token_set_ratio": fuzz.token_set_ratio,
    "token_sort_ratio": fuzz.token_sort_ratio,
    "WRatio": fuzz.WRatio,
    "ratio": fuzz.ratio,
    "partial_ratio": fuzz.partial_ratio,
}


@dataclass(frozen=True)
class OlcutSonucu:
    ad: str
    pozitif_dagilim: Dagilim
    negatif_dagilim: Dagilim
    secim: EsikSecimi
    top1_dogru: int


def olcutleri_karsilastir(satirlar: Sequence[EtiketSatiri],
                          sozlukler: Sozlukler,
                          ek_puanlar: Mapping[str, Mapping[int, float]] | None = None,
                          ) -> list[OlcutSonucu]:
    """Ayni etiketli set uzerinde farkli fuzzy olcutlerini tekrar puanlar.

    DIKKAT: adaylar token_set_ratio ile secildi. Burasi sadece "ayni uc aday
    icinde siralama ve esik" farkini olcer; havuza hic girmemis dogru eslesme
    bu tabloda geri gelmez (bkz. modul basligindaki 3. karar).
    """
    olculebilir = [s for s in satirlar if s.olculebilir]
    metinler = {}
    for s in olculebilir:
        metinler[s.satir_no] = (
            normalize(s.a_urun_adi, sozlukler).metin,
            normalize(s.b_urun_adi, sozlukler).metin,
        )

    gruplar = urunlere_grupla(olculebilir)

    # Olcut adi -> her satirin puani. Fuzzy olcutleri burada hesaplanir;
    # embedding gibi disaridan gelen puanlar ek_puanlar ile eklenir.
    puan_tablolari: dict[str, dict[int, float]] = {
        ad: {s.satir_no: float(fonk(*metinler[s.satir_no])) for s in olculebilir}
        for ad, fonk in OLCUTLER.items()
    }
    for ad, tablo in (ek_puanlar or {}).items():
        eksik = [s.satir_no for s in olculebilir if s.satir_no not in tablo]
        if eksik:
            # Yarim tablo sessizce kabul edilmez: eksik satir baska bir
            # populasyon demektir, sayilar karsilastirilamaz hale gelir.
            raise EtiketDosyasiHatasi(
                f"{ad} puan tablosunda {len(eksik)} satir eksik "
                f"(ilk: {eksik[:3]}); karsilastirma ayni populasyonda olmali.")
        puan_tablolari[ad] = dict(tablo)

    sonuclar: list[OlcutSonucu] = []
    for ad, puan in puan_tablolari.items():
        poz = [puan[s.satir_no] for s in olculebilir if s.pozitif]
        neg = [puan[s.satir_no] for s in olculebilir if s.negatif]

        # Yeniden siralama: uc aday bu olcute gore siralanirsa 1. dogru mu?
        top1 = 0
        for adaylar in gruplar.values():
            en_iyi = max(adaylar, key=lambda a: (puan[a.satir_no], -a.rutbe))
            if en_iyi.pozitif:
                top1 += 1

        sonuclar.append(OlcutSonucu(
            ad=ad,
            pozitif_dagilim=Dagilim.hesapla(poz),
            negatif_dagilim=Dagilim.hesapla(neg),
            secim=esik_tara([(puan[s.satir_no], s.pozitif) for s in olculebilir]),
            top1_dogru=top1,
        ))
    return sonuclar


# --------------------------------------------------------------------------
# 5. Aday uretimi kosulari: fuzzy / embedding / hibrit
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Urun:
    """Aday uretimi icin gereken en az alan. io_excel'in RawRow'undan turer."""

    kod: str
    grup: str
    ad: str
    ad_norm: str


@dataclass(frozen=True)
class AdayCifti:
    a_kod: str
    b_ad_norm: str
    skor: float
    rutbe: int


@dataclass(frozen=True)
class AdayKosusu:
    """Bir aday uretim yonteminin etiketli set uzerindeki olcumu."""

    ad: str
    aciklama: str
    yanli: bool                 # etiketleme yanliligina maruz mu
    urun_sayisi: int
    top1: int
    top3: int
    # Defter: onerilen = etiketli + kararsiz + etiketsiz. Uc kalem ayri tutulur;
    # "kararsiz" ETIKETLIDIR ama metrige girmez, "etiketsiz" hic gorulmemistir.
    # Ikisi birbirine karistirilirsa kapsam yanlis raporlanir.
    onerilen_cift: int
    etiketli_cift: int
    kararsiz_cift: int
    etiketsiz_cift: int
    bilinen_poz_yakalanan: int
    bilinen_poz_toplam: int
    pozitif_dagilim: Dagilim
    negatif_dagilim: Dagilim
    secim: EsikSecimi

    @property
    def etiket_kapsami(self) -> float:
        """Onerilen ciftlerin yuzde kaci insan tarafindan gorulmus."""
        if not self.onerilen_cift:
            return 0.0
        return (self.etiketli_cift + self.kararsiz_cift) / self.onerilen_cift


def _urune_cevir(satir: RawRow, sozlukler: Sozlukler) -> Urun:
    ad = satir.get("urun_adi")
    return Urun(
        kod=satir.get("urun_kodu") or satir.get("uretim_kodu"),
        grup=satir.get("urun_grubu"),
        ad=ad,
        ad_norm=normalize(ad, sozlukler).metin,
    )


def listeyi_oku(yol: Path, ayarlar: KolonAyarlari,
                sozlukler: Sozlukler) -> list[Urun]:
    """Fiyat listesini Urun listesine cevirir. Adsiz satirlar havuza girmez."""
    satirlar, _ = read_price_list(yol, ayarlar)
    urunler = [_urune_cevir(s, sozlukler) for s in satirlar]
    return [u for u in urunler if u.ad_norm]


def b_havuzu(b_urunleri: Sequence[Urun]) -> dict[str, Urun]:
    """Normalize ada gore tekillestirir; temsilci en kucuk (kod, ad).

    scripts/etiket_adaylari.py ile AYNI kural. Farkli olsaydi bolum 5'teki
    aday havuzu etiketli setin uretildigi havuzdan sapar ve karsilastirma
    anlamini yitirirdi; test bu esitligi cakiyor.
    """
    temsilci: dict[str, Urun] = {}
    for u in b_urunleri:
        mevcut = temsilci.get(u.ad_norm)
        if mevcut is None or (u.kod, u.ad) < (mevcut.kod, mevcut.ad):
            temsilci[u.ad_norm] = u
    return temsilci


def _siralayip_kes(a_kod: str, puanlar: Sequence[tuple[str, float, float]],
                   havuz: Mapping[str, Urun], k: int) -> list[AdayCifti]:
    """(b_ad_norm, birincil, ikincil) -> en iyi k aday.

    Siralama anahtari scripts/etiket_adaylari.py ile BIREBIR AYNI olmali:
    (-birincil, -ikincil, temsilcinin kodu). Sapmasi halinde bolum 5'in
    fuzzy kosusu etiketli setten farkli ciftler onerir ve karsilastirma
    zeminini kaybeder; test bunu cakiyor.

    Ikincil anahtar (token_sort_ratio) token_set_ratio'nun alt kume
    artefaktini SADECE BERABERLIKTE duzeltir: iki aday da 100 aldiginda
    uzun olani one alir. Skorlar esit degilse (100 vs 82.4) bir sey yapmaz -
    o durumda yanlis aday yine ustte kalir. Bkz. bolum 4.
    """
    sirali = sorted(puanlar, key=lambda p: (-p[1], -p[2], havuz[p[0]].kod))
    return [AdayCifti(a_kod, ad, skor, i + 1)
            for i, (ad, skor, _) in enumerate(sirali[:k])]


def fuzzy_adaylari(a_urunleri: Sequence[Urun], havuz: Mapping[str, Urun], k: int,
                   olcut: Callable[[str, str], float] = fuzz.token_set_ratio,
                   ) -> dict[str, list[AdayCifti]]:
    adlar = sorted(havuz)
    sonuc: dict[str, list[AdayCifti]] = {}
    for a in a_urunleri:
        puanlar = [(b, float(olcut(a.ad_norm, b)),
                    float(fuzz.token_sort_ratio(a.ad_norm, b))) for b in adlar]
        sonuc[a.kod] = _siralayip_kes(a.kod, puanlar, havuz, k)
    return sonuc


def vektor_adaylari(a_urunleri: Sequence[Urun], havuz: Mapping[str, Urun],
                    k: int, a_vek: np.ndarray, b_vek: np.ndarray,
                    ) -> dict[str, list[AdayCifti]]:
    """Cosine ile top-k. Vektorler L2-normalize oldugu icin nokta carpimi
    dogrudan cosine'dir (CLAUDE.md: sims = emb_b @ emb_a.T).

    b_vek satirlari sorted(havuz) sirasinda olmali - cagiran taraf da ayni
    sirayi kullanarak embed eder.
    """
    adlar = sorted(havuz)
    benzerlik = a_vek @ b_vek.T          # (len(a), len(havuz))
    sonuc: dict[str, list[AdayCifti]] = {}
    for i, a in enumerate(a_urunleri):
        satir = benzerlik[i]
        # Skorlar 0-100'e olcekleniyor ki fuzzy tablolariyla ayni birimde okunsun.
        puanlar = [(b, float(satir[j]) * 100.0, 0.0) for j, b in enumerate(adlar)]
        sonuc[a.kod] = _siralayip_kes(a.kod, puanlar, havuz, k)
    return sonuc


def hibrit_adaylari(a_urunleri: Sequence[Urun], havuz: Mapping[str, Urun],
                    on_k: int, k: int, a_vek: np.ndarray, b_vek: np.ndarray,
                    olcut: Callable[[str, str], float] = fuzz.token_set_ratio,
                    ) -> dict[str, list[AdayCifti]]:
    """Embedding on_k aday ceker (recall), fuzzy onlari siralar (precision).

    CLAUDE.md pipeline adim 4-5'in birebir uygulanisi; tek fark on_k'nin
    config'deki 5 yerine olculebilir bir parametre olmasi.

    Kusuru: on eleme dogru cevabi atarsa fuzzy onu GERI GETIREMEZ. Bu yuzden
    bolum 5'te "bilinen dogrulari geri getirme" satiri ayrica basiliyor.
    """
    on_adaylar = vektor_adaylari(a_urunleri, havuz, on_k, a_vek, b_vek)
    sonuc: dict[str, list[AdayCifti]] = {}
    for a in a_urunleri:
        kisa_liste = [c.b_ad_norm for c in on_adaylar[a.kod]]
        puanlar = [(b, float(olcut(a.ad_norm, b)),
                    float(fuzz.token_sort_ratio(a.ad_norm, b))) for b in kisa_liste]
        sonuc[a.kod] = _siralayip_kes(a.kod, puanlar, havuz, k)
    return sonuc


def kosuyu_olc(ad: str, aciklama: str, yanli: bool,
               adaylar: Mapping[str, Sequence[AdayCifti]],
               etiketler: Mapping[tuple[str, str], str],
               bilinen_pozitifler: Sequence[tuple[str, str]]) -> AdayKosusu:
    """Onerilen adaylari etiketli sete karsi olcer.

    Etiketi olmayan cift NE dogru NE yanlis sayilir; ayrica sayilip raporlanir.
    Sessizce "yanlis" saymak embedding'i haksiz yere batirirdi.
    """
    top1 = top3 = 0
    etiketli = kararsiz = etiketsiz = onerilen = 0
    poz: list[float] = []
    neg: list[float] = []
    ciftler: list[tuple[float, bool]] = []

    for a_kod, liste in adaylar.items():
        onerilen += len(liste)
        vurus = False
        for c in liste:
            karar = etiketler.get((c.a_kod, c.b_ad_norm))
            if karar is None:
                etiketsiz += 1
                continue
            if karar not in (ESLESIR, ESLESMEZ):
                kararsiz += 1     # EMIN DEGILIM: gorulmus ama metrik disi
                continue
            etiketli += 1
            pozitif = karar == ESLESIR
            ciftler.append((c.skor, pozitif))
            (poz if pozitif else neg).append(c.skor)
            if pozitif:
                vurus = True
                if c.rutbe == 1:
                    top1 += 1
        if vurus:
            top3 += 1

    onerilen_kume = {(c.a_kod, c.b_ad_norm)
                     for liste in adaylar.values() for c in liste}
    yakalanan = sum(1 for p in bilinen_pozitifler if p in onerilen_kume)

    return AdayKosusu(
        ad=ad,
        aciklama=aciklama,
        yanli=yanli,
        urun_sayisi=len(adaylar),
        top1=top1,
        top3=top3,
        onerilen_cift=onerilen,
        etiketli_cift=etiketli,
        kararsiz_cift=kararsiz,
        etiketsiz_cift=etiketsiz,
        bilinen_poz_yakalanan=yakalanan,
        bilinen_poz_toplam=len(bilinen_pozitifler),
        pozitif_dagilim=Dagilim.hesapla(poz),
        negatif_dagilim=Dagilim.hesapla(neg),
        secim=esik_tara(ciftler, 0),
    )


@dataclass
class EmbedKurulumu:
    """Bolum 5 icin gereken her sey. Kurulamadiysa `hata` dolar, bolum atlanir."""

    kosular: list[AdayKosusu] = field(default_factory=list)
    cosine_puanlari: dict[int, float] = field(default_factory=dict)
    sayac: Sayac | None = None
    havuz_boyutu: int = 0
    on_aday: int = 0
    model: str = ""
    hata: str = ""


def embed_kosularini_hazirla(
    satirlar: Sequence[EtiketSatiri],
    a_yolu: Path,
    b_yolu: Path,
    ayarlar: KolonAyarlari,
    sozlukler: Sozlukler,
    saglayici,
    cache: Cache | None = None,
    on_aday: int = 10,
    aday_sayisi: int = 3,
) -> EmbedKurulumu:
    """Uc aday uretim kosusunu (fuzzy / embedding / hibrit) olcup dondurur.

    Ayni A urunleri, ayni B havuzu, ayni k - tek degisen aday uretim yontemi.
    Fuzzy kosusu burada YENIDEN uretiliyor (dosyadaki skor sutunundan
    okunmuyor); boylece uc yontem de birebir ayni kosullarda calisir.
    """
    kurulum = EmbedKurulumu(on_aday=on_aday,
                            model=getattr(saglayici, "model", "?"))

    a_urunleri_hepsi = listeyi_oku(a_yolu, ayarlar, sozlukler)
    b_urunleri = listeyi_oku(b_yolu, ayarlar, sozlukler)
    havuz_haritasi = b_havuzu(b_urunleri)
    havuz = sorted(havuz_haritasi)
    kurulum.havuz_boyutu = len(havuz)

    # Etiketli setteki 150 A urunu, kaynak listeden kod ile bulunur.
    gruplar = urunlere_grupla(satirlar)
    istenen = {adaylar[0].a_urun_kodu for adaylar in gruplar.values()}
    kod_haritasi = {u.kod: u for u in a_urunleri_hepsi}
    eksik = sorted(k for k in istenen if k not in kod_haritasi)
    if eksik:
        kurulum.hata = (
            f"etiketli setteki {len(eksik)} A urun kodu kaynak listede yok "
            f"(ornek: {', '.join(eksik[:3])}). A listesi degismis olabilir.")
        return kurulum
    a_urunleri = [kod_haritasi[k] for k in sorted(istenen)]

    # Etiket haritasi: (A kodu, B normalize adi) -> karar
    etiketler: dict[tuple[str, str], str] = {}
    for s in satirlar:
        etiketler[(s.a_urun_kodu, normalize(s.b_urun_adi, sozlukler).metin)] = s.karar
    bilinen_pozitifler = [c for c, k in etiketler.items() if k == ESLESIR]

    # Embedding: A adlari + B havuzu tek seferde, cache uzerinden.
    sayac = Sayac()
    metinler = [u.ad_norm for u in a_urunleri] + havuz
    vektorler = embed(metinler, saglayici, cache=cache, sayac=sayac)
    a_vek = vektorler[:len(a_urunleri)]
    b_vek = vektorler[len(a_urunleri):]
    kurulum.sayac = sayac

    # Bolum 4 icin: etiketli her satirin cosine skoru (0-100'e olcekli).
    vek_haritasi = {m: v for m, v in zip(metinler, vektorler)}
    for s in satirlar:
        an = normalize(s.a_urun_adi, sozlukler).metin
        bn = normalize(s.b_urun_adi, sozlukler).metin
        if an in vek_haritasi and bn in vek_haritasi:
            kurulum.cosine_puanlari[s.satir_no] = float(
                vek_haritasi[an] @ vek_haritasi[bn]) * 100.0

    kurulum.kosular = [
        kosuyu_olc(
            "sadece-fuzzy", f"token_set_ratio, B havuzunun tamami, top-{aday_sayisi}",
            False,
            fuzzy_adaylari(a_urunleri, havuz_haritasi, aday_sayisi),
            etiketler, bilinen_pozitifler),
        kosuyu_olc(
            "sadece-embedding", f"cosine, B havuzunun tamami, top-{aday_sayisi}",
            True,
            vektor_adaylari(a_urunleri, havuz_haritasi, aday_sayisi, a_vek, b_vek),
            etiketler, bilinen_pozitifler),
        kosuyu_olc(
            "hibrit", f"embedding top-{on_aday} -> token_set_ratio top-{aday_sayisi}",
            True,
            hibrit_adaylari(a_urunleri, havuz_haritasi, on_aday, aday_sayisi,
                            a_vek, b_vek),
            etiketler, bilinen_pozitifler),
        kosuyu_olc(
            "hibrit (token_sort)",
            f"embedding top-{on_aday} -> token_sort_ratio top-{aday_sayisi}",
            True,
            hibrit_adaylari(a_urunleri, havuz_haritasi, on_aday, aday_sayisi,
                            a_vek, b_vek, olcut=fuzz.token_sort_ratio),
            etiketler, bilinen_pozitifler),
    ]
    return kurulum


# --------------------------------------------------------------------------
# Rapor yazimi
# --------------------------------------------------------------------------


class Rapor:
    """Satirlari biriktirir; sonunda hem terminale hem dosyaya ayni metin."""

    def __init__(self) -> None:
        self.satirlar: list[str] = []

    def __call__(self, metin: str = "") -> None:
        self.satirlar.append(metin)

    def baslik(self, metin: str) -> None:
        self("")
        self("=" * GENISLIK)
        self(f"  {metin}")
        self("=" * GENISLIK)

    def altbaslik(self, metin: str) -> None:
        self("")
        self(metin)
        self("-" * GENISLIK)

    def metin(self) -> str:
        return "\n".join(self.satirlar) + "\n"


def _esik_yaz(r: Rapor, secim: EsikSecimi, toplam: int) -> None:
    yesil_s = "kurulamadi" if secim.yesil is None else f"skor >= {secim.yesil:g}"
    if secim.sari is None:
        sari_s = "kirmizi bant yok (her aday en az sariya girer)"
    elif secim.yesil is None:
        sari_s = f"skor >= {secim.sari:g}"
    else:
        sari_s = f"{secim.sari:g} <= skor < {secim.yesil:g}"

    r(f"  yesil sinir : {yesil_s}")
    r(f"  sari  sinir : {sari_s}")
    r("")
    r(f"  YESIL  {secim.yesil_n:4d} satir  "
      f"({secim.yesil_n / toplam * 100:5.1f}%)  "
      f"precision = "
      f"{'-' if secim.yesil_precision is None else f'{secim.yesil_precision:.3f}'}"
      f"  [{secim.yesil_dogru} dogru / {secim.yesil_yanlis} yanlis]")
    r(f"  SARI   {secim.sari_n:4d} satir  "
      f"({secim.sari_n / toplam * 100:5.1f}%)  <- insana giden")
    r(f"  KIRMIZI{secim.kirmizi_n:4d} satir  "
      f"({secim.kirmizi_n / toplam * 100:5.1f}%)  "
      f"[{secim.kacan_eslesme} dogru eslesme burada kayboluyor]")
    r("")
    r(f"  yakalanan eslesme: {secim.yakalanan}/{secim.toplam_pozitif}"
      f"   (yesil {secim.yesil_dogru} + sari "
      f"{secim.yakalanan - secim.yesil_dogru})")

    # config.yaml'a hangi sayinin yazilacagi: gozlenen skora tam oturan bir
    # esik kirilgandir, aralik ve pay gosterilir.
    pay = secim.yesil_pay
    if secim.yesil is not None and pay is not None:
        r("")
        r(f"  ayni bolunmeyi veren esik araligi: ({secim.yesil_alt:g},"
          f" {secim.yesil:g}]   -> onerilen: {secim.yesil_onerilen:g}")
        r(f"  pay: {pay:.2f} puan  (esigin altindaki en yakin satir yanlis"
          f" eslesme, skoru {secim.yesil_alt:g})")
        if pay < 2.0:
            r("  ! Pay dar. Bu ayrim tek bir orneklemde olculdu; yeni veride")
            r("    korunacaginin garantisi yok. Esik buraya cakili tutulmamali,")
            r("    her yeni etiketli sette yeniden olculmeli.")


def _kosulari_yaz(r: Rapor, kurulum: EmbedKurulumu, baseline: BaselineRaporu) -> None:
    """Bolum 5: aday uretim yontemleri yan yana."""
    n = baseline.urun_sayisi
    r(f"  A urunu: {n}   B havuzu: {kurulum.havuz_boyutu} benzersiz normalize ad")
    r(f"  model  : {kurulum.model}")
    if kurulum.sayac is not None:
        s = kurulum.sayac
        r(f"  embed  : {s.toplam} metin, {s.cacheden} cache'ten, "
          f"{s.api_metin} API'ye gitti ({s.api_cagrisi} istek)")
        if s.api_cagrisi == 0:
            r("           (hepsi cache'ten - CLAUDE.md'nin bekledigi davranis)")

    r("")
    r("  ! Fuzzy kosusu ETIKETLI SETI URETEN yontemdir: onerdigi her cift")
    r("    etiketlidir. Embedding ve hibrit etiketsiz cift onerir ve bunlar")
    r("    iskalama gibi gorunur. Asagidaki top-3 degerleri o iki yontem icin")
    r("    ALT SINIRDIR; karsilastirma fuzzy'nin LEHINE yanlidir.")

    r("")
    r(f"  {'kosu':>20s} {'top-1':>7s} {'top-3':>7s} {'etiketli':>9s}"
      f" {'etiketsiz':>10s} {'kapsam':>7s}")
    for k in kurulum.kosular:
        isaret = " *" if k.yanli else "  "
        r(f"  {k.ad:>20s} {k.top1:3d}/{n:<3d} {k.top3:3d}/{n:<3d}"
          f" {k.etiketli_cift:9d} {k.etiketsiz_cift:10d}"
          f" {k.etiket_kapsami * 100:6.1f}%{isaret}")
    r("")
    r("  * = etiketleme yanliligina maruz; top-1/top-3 alt sinirdir.")
    r("  etiketli  = insanin ESLESIR/ESLESMEZ dedigi, metrige giren cift")
    r("  etiketsiz = insanin HIC GORMEDIGI cift; ne dogru ne yanlis sayildi")
    r("  kapsam    = onerilen ciftlerin yuzde kaci insan tarafindan gorulmus")
    if any(k.kararsiz_cift for k in kurulum.kosular):
        r(f"  ({KARARSIZ} ciftler gorulmus sayilir ama metrige girmez.)")

    r("")
    r("  Bilinen dogru ciftleri geri getirme  (ADIL: bu ciftlerin etiketi var)")
    r("  ------------------------------------------------------------------")
    r("  Fuzzy'nin bulup insanin ESLESIR dedigi ciftler. Bir yontem bunlari")
    r("  getiremiyorsa GERCEKTEN kaybediyor demektir - bu yon yanli degil.")
    r("")
    for k in kurulum.kosular:
        oran = (0.0 if not k.bilinen_poz_toplam
                else k.bilinen_poz_yakalanan / k.bilinen_poz_toplam * 100)
        r(f"  {k.ad:>20s}  {k.bilinen_poz_yakalanan:3d}/{k.bilinen_poz_toplam:<3d}"
          f"  = {oran:5.1f}%")

    r("")
    r("  Skor dagilimlari  (her yontem kendi onerdigi ETIKETLI ciftler uzerinde)")
    r("  ---------------------------------------------------------------------")
    r(f"  {'kosu':>20s} {'sinif':>9s} {'n':>5s} {'min':>7s} {'q1':>7s}"
      f" {'medyan':>7s} {'q3':>7s} {'max':>7s}")
    for k in kurulum.kosular:
        for etiket, d in (("ESLESIR", k.pozitif_dagilim),
                          ("ESLESMEZ", k.negatif_dagilim)):
            if d.n == 0:
                continue
            r(f"  {k.ad if etiket == 'ESLESIR' else '':>20s} {etiket:>9s}"
              f" {d.n:5d} {d.en_kucuk:7.1f} {d.ceyrek1:7.1f} {d.medyan:7.1f}"
              f" {d.ceyrek3:7.1f} {d.en_buyuk:7.1f}")

    r("")
    r("  Esik taramasi  (yesil precision = 1.0, kayip = 0)")
    r("  -------------------------------------------------")
    r("  ! Her yontem KENDI onerdigi etiketli ciftler uzerinde tarandi;")
    r("    populasyonlar farkli oldugu icin sari/kirmizi sayilari birebir")
    r("    kiyaslanamaz. Kiyaslanabilir olan 'yesil bant kurulabiliyor mu'dur.")
    r("")
    r(f"  {'kosu':>20s} {'toplam':>7s} {'yesil':>6s} {'sari':>6s}"
      f" {'kirmizi':>8s} {'yesil sinir':>12s} {'pay':>6s}")
    for k in kurulum.kosular:
        sec = k.secim
        toplam = sec.yesil_n + sec.sari_n + sec.kirmizi_n
        ys = "kurulamadi" if sec.yesil is None else f"{sec.yesil_onerilen:g}"
        pay = "-" if sec.yesil_pay is None else f"{sec.yesil_pay:.2f}"
        r(f"  {k.ad:>20s} {toplam:7d} {sec.yesil_n:6d} {sec.sari_n:6d}"
          f" {sec.kirmizi_n:8d} {ys:>12s} {pay:>6s}")


def rapor_uret(gold_yolu: Path, satirlar: Sequence[EtiketSatiri],
               okuma_uyarilari: Sequence[Uyari],
               sozlukler: Sozlukler,
               kurulum: EmbedKurulumu | None = None) -> str:
    r = Rapor()
    r.baslik("FUZZY BASELINE RAPORU")
    r(f"  kaynak       : {gold_yolu}")
    r(f"  satir sayisi : {len(satirlar)}")
    r(f"  not          : bu dosyanin adaylari token_set_ratio ile uretildi;")
    r(f"                 asagidaki her sayi o aday havuzu icin gecerlidir.")

    # ---------------------------------------------------------------- 1
    saglik = saglik_kontrolu(satirlar, okuma_uyarilari)
    r.baslik("1. SAGLIK KONTROLU")

    r.altbaslik("1.1  Etiket dagilimi")
    for etiket in (*KANONIK_ETIKETLER, "(bos)"):
        n = saglik.etiket_sayilari.get(etiket, 0)
        if n or etiket in KANONIK_ETIKETLER:
            r(f"  {etiket:<16s} {n:4d}")
    taninmayan = sum(n for e, n in saglik.etiket_sayilari.items()
                     if e not in (*KANONIK_ETIKETLER, "(bos)"))
    if taninmayan:
        r(f"  {'(taninmayan)':<16s} {taninmayan:4d}")
    r("")
    r("  dosyada birebir yazan degerler:")
    for ham, n in saglik.ham_etiket_sayilari.most_common():
        isaret = "" if ham in KANONIK_ETIKETLER else "   <-- acilir liste disi"
        r(f"    {ham!r:<24s} {n:4d}{isaret}")

    r.altbaslik("1.2  A urunu bazinda")
    r(f"  A urunu sayisi                    : {saglik.urun_sayisi}")
    r(f"  aday sayisi dagilimi              : "
      f"{dict(sorted(saglik.aday_sayisi_dagilimi.items()))}")
    r(f"  hic ESLESIR'i olmayan A urunu     : {saglik.sifir_eslesir}"
      f"   <-- TOP-3 RECALL TAVANI BURADAN CIKAR")
    r(f"  tam 1 ESLESIR                     : {saglik.tek_eslesir}")
    r(f"  birden fazla ESLESIR (1:N)        : {saglik.coklu_eslesir}")
    if saglik.sadece_kararsiz:
        r(f"  ESLESIR yok ama {KARARSIZ} var : {saglik.sadece_kararsiz}"
          f"   (karar askida - kesin 'eslesme yok' sayilamaz)")
    if saglik.tekrarlanan_ad:
        r(f"  ayni A urun adini paylasan secim  : {saglik.tekrarlanan_ad} urun"
          f" / {saglik.tekrarlanan_ad_cesidi} farkli ad")
        r("     Tabakali ornekleme ayni urunu farkli renk grubundan birden cok")
        r(f"     kez secebiliyor. Bagimsiz ornek sayisi 150 degil,"
          f" {saglik.urun_sayisi - saglik.tekrarlanan_ad + saglik.tekrarlanan_ad_cesidi}.")

    if saglik.coklu_ornekler:
        r.altbaslik("1.3  1:N vakalari (bir A urunu, birden cok dogru B karsiligi)")
        for urun_id, a_ad, b_adlar in saglik.coklu_ornekler:
            r(f"  {urun_id}  {a_ad}")
            for b in b_adlar:
                r(f"          -> {b}")

    r.altbaslik("1.4  Uyarilar")
    if saglik.bos_karar:
        r(f"  DOLDURULMAMIS karar hucresi: {len(saglik.bos_karar)} satir")
        r(f"    xlsx satir no: {', '.join(str(n) for n in saglik.bos_karar)}")
    else:
        r("  doldurulmamis karar hucresi yok.")
    if saglik.uyarilar:
        r("")
        for u in saglik.uyarilar:
            yer = f"satir {u.satir_no}" if u.satir_no else "-"
            r(f"  [{u.tur}] {yer}: {u.mesaj}")
    else:
        r("  baska uyari yok.")

    # ---------------------------------------------------------------- 2
    olculebilir = [s for s in satirlar if s.olculebilir]
    disarida = len(satirlar) - len(olculebilir)
    baseline = fuzzy_baseline(satirlar)

    r.baslik("2. SADECE-FUZZY REFERANS KOSUSU")
    r(f"  metrik disi birakilan satir: {disarida}"
      f"  ({KARARSIZ} + bos + taninmayan)")
    r(f"  metrige giren satir        : {len(olculebilir)}")

    r.altbaslik("2.1  Aday bulma basarisi (payda: 150 A urununun tamami)")
    n = baseline.urun_sayisi
    r(f"  top-1 dogruluk  : {baseline.top1_dogru:3d}/{n}"
      f"  = {baseline.top1_dogru / n * 100:5.1f}%"
      f"   (en iyi aday dogru cikan A urunu)")
    r(f"  top-3 recall    : {baseline.top3_bulunan:3d}/{n}"
      f"  = {baseline.top3_bulunan / n * 100:5.1f}%"
      f"   (uc adaydan en az biri dogru)")
    if baseline.top3_askida:
        ust = baseline.top3_bulunan + baseline.top3_askida
        r(f"  top-3 ust sinir : {ust:3d}/{n}"
          f"  = {ust / n * 100:5.1f}%"
          f"   ({baseline.top3_askida} askida karar dogru sayilirsa)")
    r("")
    r("  ! Payda 150; oysa A urunlerinin bir kisminin B listesinde karsiligi")
    r("    hic olmayabilir. Etiketleyen kisi sadece uc adayi gordu, B'nin")
    r("    tamamini taramadi - dolayisiyla 'karsiligi var mi' bilinmiyor.")
    r("    Bu yuzden top-3 recall gercek recall'un ALT SINIRIDIR.")
    r("    Ama pipeline acisindan baglayici olan sayi budur: aday uretimi")
    r("    fuzzy top-3 ile sinirli kaldigi surece bu 150 urunun en fazla")
    r(f"    {baseline.top3_bulunan} tanesi eslesebilir; sonraki hicbir asama")
    r("    (embedding, veto, esik) bu tavani yukseltemez.")

    r.altbaslik("2.2  Dogru adayin kacinci sirada bulundugu")
    toplam_poz = sum(baseline.rutbe_dagilimi.values())
    for rutbe in sorted(baseline.rutbe_dagilimi):
        adet = baseline.rutbe_dagilimi[rutbe]
        r(f"  rutbe {rutbe}: {adet:3d} ESLESIR"
          f"  ({adet / toplam_poz * 100:5.1f}% of {toplam_poz})")

    r.altbaslik("2.3  Skor dagilimlari yan yana")
    r(f"  {'':10s} {'n':>5s} {'min':>8s} {'q1':>8s} {'medyan':>8s}"
      f" {'q3':>8s} {'max':>8s}")
    for ad, d in (("ESLESIR", baseline.pozitif_dagilim),
                  ("ESLESMEZ", baseline.negatif_dagilim)):
        r(f"  {ad:10s} {d.n:5d} {d.en_kucuk:8.1f} {d.ceyrek1:8.1f}"
          f" {d.medyan:8.1f} {d.ceyrek3:8.1f} {d.en_buyuk:8.1f}")
    r("")
    if baseline.cakisma_alt is not None:
        r(f"  CAKISMA BOLGESI: [{baseline.cakisma_alt:g}, "
          f"{baseline.cakisma_ust:g}]"
          f"  - iki dagilimin da icinde deger tasidigi aralik")
        pd, nd = baseline.pozitif_dagilim, baseline.negatif_dagilim
        if nd.en_buyuk >= pd.en_buyuk and nd.en_kucuk <= pd.en_kucuk:
            r("  ESLESIR dagilimi ESLESMEZ dagiliminin TAMAMEN ICINDE.")
            r("  Bu 'kismen ortusuyor' degil, 'ic ice gecmis' demektir:")
            r("  skorun tek basina ayirici gucu yok.")
    else:
        r("  Cakisma yok - dagilimlar ayrik.")

    r.altbaslik("2.4  Histogram (cakisma goze batsin diye)")
    r(f"  {'aralik':>14s}  {'ESLESIR':>8s}  {'ESLESMEZ':>9s}")
    for alt, ust, p, ne in baseline.histogram:
        if p == 0 and ne == 0:
            continue
        etiket = "= 100" if alt == ust else f"[{alt:g}, {ust:g})"
        cubuk_p = "#" * min(p, 40)
        cubuk_n = "." * min(ne, 40)
        r(f"  {etiket:>14s}  {p:8d}  {ne:9d}   {cubuk_p}{cubuk_n}")
    r("")
    r("  # = ESLESIR   . = ESLESMEZ")

    # ---------------------------------------------------------------- 3
    ciftler = [(s.skor, s.pozitif) for s in olculebilir]
    toplam = len(ciftler)

    r.baslik("3. ESIK TARAMASI  (skor = token_set_ratio, dosyadaki 'skor' sutunu)")
    r("  Kisitlar:")
    r("    (a) yesil kutuda precision = 1.0")
    r("    (b) hicbir ESLESIR kirmiziya dusmesin")
    r("  Amac: sari (insana giden) satir sayisini minimize etmek.")
    r("")
    r("  (b) olmadan problem bozuktur: kisitsiz optimum 'esigi yukari cek,")
    r("  kalani kirmiziya at' olur - insana giden satir azalir ama azalmasinin")
    r("  sebebi eslesmelerin bulunmamasidir. 3.2'deki son satir bunu gosteriyor.")

    r.altbaslik("3.1  Optimum (kayip = 0)")
    en_iyi = esik_tara(ciftler, 0)
    _esik_yaz(r, en_iyi, toplam)

    if en_iyi.yesil is None:
        r("")
        r("  >> YESIL BANT KURULAMIYOR. <<")
        neg_max = baseline.negatif_dagilim.en_buyuk
        poz_max = baseline.pozitif_dagilim.en_buyuk
        r(f"  En yuksek ESLESMEZ skoru {neg_max:g}, en yuksek ESLESIR skoru"
          f" {poz_max:g}.")
        r("  Yanlis eslesmeler olcegin en tepesine kadar cikiyor, dolayisiyla")
        r("  'su skorun ustundekiler kesin dogrudur' denebilecek bir kesim")
        r("  noktasi YOK. Toplu onay kutusu bu skorla kurulamaz.")
        yuz_poz = sum(1 for s, p in ciftler if s >= 100.0 and p)
        yuz_neg = sum(1 for s, p in ciftler if s >= 100.0 and not p)
        if yuz_poz or yuz_neg:
            r(f"  skor = 100 olan {yuz_poz + yuz_neg} satirin {yuz_poz} tanesi"
              f" dogru, {yuz_neg} tanesi yanlis"
              f"  -> precision {yuz_poz / (yuz_poz + yuz_neg):.3f}")

    r.altbaslik("3.2  Kayip odunlesmesi (kisit (b) gevsetilirse)")
    r("  'kayip' = kirmiziya dusurulmesine razi olunan dogru eslesme sayisi")
    r("")
    r(f"  {'kayip':>8s} {'yesil':>7s} {'sari':>7s} {'kirmizi':>8s}"
      f" {'kaybolan':>9s}  {'yesil sinir':>12s}  {'sari sinir':>11s}")
    odunlesme = kayip_odunlesmesi(ciftler)
    for k, secim in odunlesme:
        if k > en_iyi.toplam_pozitif:
            continue
        etiket = "sinirsiz" if k < 0 else str(k)
        ys = "-" if secim.yesil is None else f"{secim.yesil:g}"
        ss = "-" if secim.sari is None else f"{secim.sari:g}"
        r(f"  {etiket:>8s} {secim.yesil_n:7d} {secim.sari_n:7d}"
          f" {secim.kirmizi_n:8d} {secim.kacan_eslesme:9d}"
          f"  {ys:>12s}  {ss:>11s}")
    r("")
    sinirsiz = odunlesme[-1][1]
    r(f"  Son satir (sinirsiz) = istegin literal okumasi. Sari {en_iyi.sari_n}"
      f"'dan {sinirsiz.sari_n}'a iniyor")
    r(f"  ama {sinirsiz.kacan_eslesme}/{sinirsiz.toplam_pozitif} dogru eslesme"
      f" kirmiziya dusuyor - yani insana daha az")
    r("  satir gosterilmesinin tek sebebi eslesmelerin bulunmamasi. Sari sifira")
    r("  hic inmiyor cunku yesil bant kurulamadigi surece en yuksek skoru tasiyan")
    r("  satirlar sarida takili kaliyor. Birincil sonuc kayip = 0 satiridir.")

    # ---------------------------------------------------------------- 4
    r.baslik("4. OLCUT KARSILASTIRMASI  (ADIL: ayni 448 etiketli cift)")
    r("  Bolum 3 'esik yok' diyorsa siradaki soru sudur: bu fuzzy'nin")
    r("  genel kusuru mu, yoksa token_set_ratio'ya mi ozgu? Ayni etiketli")
    r("  set uzerinde ayni ad ciftleri farkli olcutlerle yeniden puanlandi.")
    r("")
    r("  Butun olcutler AYNI populasyonda ve populasyonun tamami etiketli;")
    r("  bu tablo yansiz. Embedding de (varsa) buraya dahil - 'dogru olani")
    r("  ustte siralayabiliyor mu' sorusu boyle adil sorulur.")
    r("")
    r("  DIKKAT: adaylar token_set_ratio ile secildi. Bu tablo sadece")
    r("  siralama + esik farkini olcer; top-3 recall tavanini DEGISTIRMEZ.")
    r("")

    ek = ({"embedding (cosine)": kurulum.cosine_puanlari}
          if kurulum is not None and kurulum.cosine_puanlari else None)
    olcut_sonuclari = olcutleri_karsilastir(satirlar, sozlukler, ek)
    r(f"  {'olcut':>20s} {'poz_min':>8s} {'neg_max':>8s}"
      f" {'yesil':>6s} {'sari':>6s} {'kirmizi':>8s} {'top-1':>7s}")
    for os in olcut_sonuclari:
        ys = os.secim
        r(f"  {os.ad:>20s} {os.pozitif_dagilim.en_kucuk:8.1f}"
          f" {os.negatif_dagilim.en_buyuk:8.1f}"
          f" {ys.yesil_n:6d} {ys.sari_n:6d} {ys.kirmizi_n:8d}"
          f" {os.top1_dogru:4d}/{baseline.urun_sayisi:<3d}")
    r("")
    r("  poz_min = en dusuk ESLESIR skoru   neg_max = en yuksek ESLESMEZ skoru")
    r("  neg_max >= poz dagiliminin tepesi ise yesil bant kurulamaz.")
    r("  top-1  = uc aday bu olcute gore yeniden siralanirsa 1. sirasi dogru")
    r("           cikan A urunu sayisi.")

    for os in olcut_sonuclari:
        if os.secim.yesil is not None:
            r("")
            r(f"  {os.ad} icin optimum:")
            _esik_yaz(r, os.secim, toplam)

    # ---------------------------------------------------------------- 5
    r.baslik("5. ADAY URETIMI: REFERANS KOSULARI YAN YANA")
    if kurulum is None:
        r("  ATLANDI - embedding kosusu calistirilmadi.")
        r("  Sebep: --embed-yok verildi ya da API anahtari/kaynak liste yok.")
        r("  Bu bolum olmadan CLAUDE.md'nin 'Olcum protokolu' bolumu eksik:")
        r("  'Referans kosular: sadece fuzzy / sadece embedding / hibrit'.")
    elif kurulum.hata:
        r(f"  ATLANDI - {kurulum.hata}")
    else:
        _kosulari_yaz(r, kurulum, baseline)

    # ---------------------------------------------------------------- 6
    r.baslik("6. SONUC")
    _sonuc_yaz(r, baseline, en_iyi, olcut_sonuclari, saglik, kurulum)

    return r.metin()


def _sonuc_yaz(r: Rapor, baseline: BaselineRaporu, en_iyi: EsikSecimi,
               olcutler: Sequence[OlcutSonucu], saglik: SaglikRaporu,
               kurulum: EmbedKurulumu | None = None) -> None:
    """Sonuc metni sayilardan uretilir; etiketler degisirse yorum da degisir."""
    n = baseline.urun_sayisi
    r("")
    r(f"a) ADAY URETIMI TAVANI  -  {baseline.top3_bulunan}/{n}"
      f" ({baseline.top3_bulunan / n * 100:.1f}%)")
    r(f"   Fuzzy top-3, {n} A urununun {saglik.sifir_eslesir} tanesinde tek bir")
    r("   dogru aday bile getiremedi. Bu sayi esikten once gelir ve esikle")
    r("   duzelmez; pipeline'in ust siniri budur.")

    r("")
    if en_iyi.yesil is None:
        r("b) ESIK SECILEMIYOR  -  dagilimlar ic ice.")
        r("   token_set_ratio ile yesil bant kurmak MUMKUN DEGIL: yanlis")
        r("   eslesmeler olcegin en tepesine kadar cikiyor. CLAUDE.md")
        r("   pipeline adim 5 'siralama (precision): adaylara fuzzy")
        r("   (token_set_ratio)' diyor - bu sette o olcut precision")
        r("   asamasini tasiyamiyor.")
    else:
        r(f"b) ESIK SECILEBILIYOR  -  yesil >= {en_iyi.yesil:g},"
          f" sari >= {en_iyi.sari:g}")
        r(f"   {en_iyi.yesil_n} satir toplu onaya, {en_iyi.sari_n} satir insana"
          f" gidiyor.")

    calisan = [o for o in olcutler if o.secim.yesil is not None]
    en_genis = (max(calisan, key=lambda o: (o.secim.yesil_n, o.top1_dogru))
                if calisan else None)
    r("")
    if en_genis is not None:
        secim = en_genis.secim
        r(f"c) CALISAN OLCUT VAR  -  {en_genis.ad}")
        r(f"   Yesil bant kuruluyor: skor >= {secim.yesil_onerilen:g},"
          f" {secim.yesil_n} satir, precision 1.0.")
        r(f"   En yuksek ESLESMEZ skoru {en_genis.negatif_dagilim.en_buyuk:g};"
          f" pay {secim.yesil_pay:.2f} puan.")
        r(f"   Yeniden siralamada top-1 {en_genis.top1_dogru}/{n}"
          f" (token_set_ratio: {baseline.top1_dogru}/{n}).")
        r("   Yani sorun fuzzy'nin kendisi degil, SECILEN OLCUT.")
    else:
        r("c) HICBIR OLCUT CALISMIYOR  -  denenen olcutlerin hicbirinde")
        r("   yesil bant kurulamadi. Ayrimi yapan sey isim benzerligi degil.")

    # Yesil bant kurulsa bile is yukunun ne kadar dustugu ayri bir sorudur;
    # aracin varlik sebebi bu, sayiyi soylemeden rapor bitmemeli.
    if en_genis is not None:
        secim = en_genis.secim
        toplam = secim.yesil_n + secim.sari_n + secim.kirmizi_n
        r("")
        r("c2) AMA IS YUKU DUSMUYOR")
        r(f"   En iyi olcutte bile {secim.sari_n}/{toplam}"
          f" ({secim.sari_n / toplam * 100:.0f}%) satir insana gidiyor;")
        r(f"   toplu onaya giden sadece {secim.yesil_n}"
          f" ({secim.yesil_n / toplam * 100:.0f}%). Yani fuzzy skoru tek basina")
        r("   'tum yesilleri onayla' kutusunu doldurmuyor. CLAUDE.md'nin")
        r("   'ikinci calistirmada is yuku belirgin dusmeli' hedefi bu skora")
        r("   degil ALIAS TABLOSUNA bagli - onay biriktikce dusecek, esik")
        r("   ayarlayarak degil.")

    # CLAUDE.md "Olcum protokolu": embedding'in kazanci olculemiyorsa
    # pipeline'dan cikar. Karari sayi verir, bu yuzden hukum burada basiliyor.
    if kurulum is not None and kurulum.kosular and not kurulum.hata:
        kosu = {k.ad: k for k in kurulum.kosular}
        fz, em = kosu.get("sadece-fuzzy"), kosu.get("sadece-embedding")
        hibritler = [k for k in kurulum.kosular if k.ad.startswith("hibrit")]
        en_iyi_hibrit = max(hibritler, key=lambda k: (k.top3, k.top1), default=None)
        r("")
        r("e) EMBEDDING KAZANC SAGLIYOR MU")
        if fz is None or em is None or en_iyi_hibrit is None:
            r("   Kosular eksik, hukum verilemiyor.")
        else:
            r(f"   top-3 (alt sinir):  fuzzy {fz.top3}  |  embedding {em.top3}"
              f"  |  {en_iyi_hibrit.ad} {en_iyi_hibrit.top3}")
            r(f"   bilinen dogrulari geri getirme (adil):")
            r(f"      fuzzy {fz.bilinen_poz_yakalanan}/{fz.bilinen_poz_toplam}"
              f"  |  embedding {em.bilinen_poz_yakalanan}/{em.bilinen_poz_toplam}"
              f"  |  {en_iyi_hibrit.ad}"
              f" {en_iyi_hibrit.bilinen_poz_yakalanan}/{en_iyi_hibrit.bilinen_poz_toplam}")
            r("")
            kazandi = max(em.top3, en_iyi_hibrit.top3) > fz.top3
            kaybetmedi = (en_iyi_hibrit.bilinen_poz_yakalanan
                          >= fz.bilinen_poz_yakalanan)
            if kazandi:
                r("   HUKUM: KAZANC VAR. Embedding tarafi, kendi aleyhine olan")
                r("   etiketleme yanliligina RAGMEN fuzzy'yi geciyor. Gercek")
                r("   fark olculenden buyuk olabilir, kucuk olamaz.")
            elif kaybetmedi:
                r("   HUKUM: SONUCSUZ. Embedding fuzzy'nin bulduklarini")
                r("   kaybetmiyor ama olculebilir bir kazanc da gostermiyor.")
                r(f"   Sebep olcum, yontem degil: onerdigi ciftlerin"
                  f" {em.etiketsiz_cift} tanesi ETIKETSIZ.")
                r("   Bu ciftler etiketlenmeden 'embedding ise yaramiyor'")
                r("   denemez - CLAUDE.md 'pipeline'dan cikarilir' kurali bu")
                r("   sayilarla ISLETILEMEZ.")
            else:
                r("   HUKUM: EMBEDDING KAYBETTIRIYOR. Fuzzy'nin bulup insanin")
                r(f"   onayladigi {fz.bilinen_poz_yakalanan - en_iyi_hibrit.bilinen_poz_yakalanan}"
                  f" cifti hibrit on eleme atiyor. Bu yanli")
                r("   olcumden kaynaklanmaz, dogrudan kayiptir: on aday sayisi")
                r("   yukseltilmeli ya da fuzzy adaylari havuza eklenmeli.")

    r("")
    r("d) NE YAPILMALI")
    sira = 1
    if en_iyi.yesil is None and en_genis is not None:
        r(f"   {sira}. CLAUDE.md pipeline adim 5 duzeltilmeli: precision")
        r(f"      asamasinda token_set_ratio yerine {en_genis.ad} (ya da")
        r("      olculmus baska bir olcut) kullanilmali. Sozlesme once guncellenir.")
        sira += 1
    r(f"   {sira}. Asil darbogaz esik degil ADAY URETIMI. Onceligi buraya")
    r(f"      vermek lazim: {saglik.sifir_eslesir} urunde dogru aday hic gelmedi.")
    r("      CLAUDE.md'nin embedding hipotezinin sinanacagi yer tam burasi;")
    r("      embedding'in top-3 recall'u yukseltip yukseltmedigi olculmeli.")
    sira += 1
    r(f"   {sira}. Bu setin bir eksigi var: etiketleyen kisi sadece uc adayi")
    r("      gordu. 'Dogru karsilik B'de var miydi?' sorusu cevapsiz. Gercek")
    r("      recall ancak sifir-ESLESIR cikan urunler icin B elle tarandiginda")
    r("      bilinir; o yapilmadan yukaridaki tavan bir ALT SINIRDIR.")
    sira += 1
    if saglik.coklu_eslesir:
        r(f"   {sira}. {saglik.coklu_eslesir} adet 1:N vakasi var. Pipeline 'tek")
        r("      dogru cevap' varsayimiyla yazilirsa bunlar hatali sayilir;")
        r("      export birden fazla dogru adayi tasiyabilmeli.")
        sira += 1
    r(f"   {sira}. config.yaml'daki esikler HALA BOS BIRAKILMALI. Yukaridaki")
    r("      sayilar tek bir olcumden geliyor ve aday uretimi degistiginde")
    r("      (embedding eklendiginde) hepsi degisecek. Once aday uretimi")
    r("      cozulur, sonra esik olculur.")


# --------------------------------------------------------------------------
# Giris
# --------------------------------------------------------------------------


def _env_yukle(yol: Path) -> None:
    """.env dosyasindaki KEY=VALUE satirlarini ortama tasir.

    CLAUDE.md: "API anahtari .env'den okunur". src/embed.py os.environ'a
    bakiyor; koda anahtar yazilmasin diye burada koprulenip geciliyor.
    Zaten tanimli degiskenin USTUNE YAZILMAZ - kabuktan verilen kazanir.
    """
    if not yol.is_file():
        return
    for ham in yol.read_text(encoding="utf-8").splitlines():
        satir = ham.strip()
        if not satir or satir.startswith("#") or "=" not in satir:
            continue
        anahtar, _, deger = satir.partition("=")
        anahtar = anahtar.strip()
        deger = deger.strip().strip('"').strip("'")
        if anahtar and anahtar not in os.environ:
            os.environ[anahtar] = deger


def _saglayici_kur(ad: str):
    """Saglayiciyi ada gore kurar. Anahtar yoksa RuntimeError'i cagiran yakalar."""
    from src.embed import GeminiSaglayici, OpenAISaglayici

    if ad == "openai":
        return OpenAISaglayici()
    if ad == "gemini":
        return GeminiSaglayici()
    raise ValueError(f"bilinmeyen saglayici: {ad}")


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Etiketli set uzerinde referans kosulari: "
                    "sadece-fuzzy / sadece-embedding / hibrit.")
    ap.add_argument("--gold", type=Path, default=VARSAYILAN_GOLD,
                    help=f"etiketli xlsx (varsayilan: {VARSAYILAN_GOLD})")
    ap.add_argument("--rapor", type=Path, default=VARSAYILAN_RAPOR,
                    help=f"rapor ciktisi (varsayilan: {VARSAYILAN_RAPOR})")
    ap.add_argument("--config", type=Path, default=None,
                    help="config.yaml yolu")
    ap.add_argument("--a", type=Path, default=None,
                    help="A listesi (.xlsx). Verilmezse data/raw'daki tek xlsx.")
    ap.add_argument("--b", type=Path,
                    default=PROJE_KOKU / "data/raw/gunsan_2026_2.csv",
                    help="B listesi (.csv)")
    ap.add_argument("--saglayici", default=None,
                    choices=["openai", "gemini"],
                    help="embedding saglayicisi (varsayilan: config.yaml)")
    ap.add_argument("--on-aday", type=int, default=10,
                    help="hibritte embedding'in cektigi aday sayisi (varsayilan 10)")
    ap.add_argument("--embed-yok", action="store_true",
                    help="embedding kosularini atla (API'ye cikma)")
    args = ap.parse_args(argv)

    # Windows terminalinde Turkce karakter icin; basarisiz olursa sorun degil.
    for akis in (sys.stdout, sys.stderr):
        try:
            akis.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except (AttributeError, ValueError):  # pragma: no cover
            pass

    cfg = load_config(args.config)
    sozlukler = Sozlukler.from_config(bolum(cfg, "normalizasyon"))
    satirlar, uyarilar = etiketleri_oku(args.gold)

    kurulum: EmbedKurulumu | None = None
    if not args.embed_yok:
        _env_yukle(PROJE_KOKU / ".env")
        embed_ayarlari = bolum(cfg, "embedding")
        saglayici_adi = args.saglayici or embed_ayarlari.get("saglayici", "openai")
        try:
            a_yolu = args.a
            if a_yolu is None:
                bulunan = sorted((PROJE_KOKU / "data/raw").glob("*.xlsx"))
                if len(bulunan) != 1:
                    raise FileNotFoundError(
                        f"data/raw icinde tam olarak 1 xlsx bekleniyordu, "
                        f"{len(bulunan)} bulundu. --a ile belirtin.")
                a_yolu = bulunan[0]
            if not args.b.is_file():
                raise FileNotFoundError(f"B listesi yok: {args.b}")

            ayarlar = KolonAyarlari.from_config(bolum(cfg, "kolonlar"))
            kurulum = embed_kosularini_hazirla(
                satirlar, a_yolu, args.b, ayarlar, sozlukler,
                saglayici=_saglayici_kur(saglayici_adi),
                on_aday=args.on_aday,
            )
        except (FileNotFoundError, RuntimeError, KaynakDosyaHatasi) as hata:
            # Bolum 5 atlanir ama SESSIZCE degil: hem terminale hem rapora
            # sebep yazilir, yoksa eksik rapor tam rapor sanilir.
            print(f"[bolum 5 atlandi] {hata}", file=sys.stderr)
            kurulum = EmbedKurulumu(hata=str(hata))

    metin = rapor_uret(args.gold, satirlar, uyarilar, sozlukler, kurulum)

    print(metin)
    args.rapor.parent.mkdir(parents=True, exist_ok=True)
    args.rapor.write_text(metin, encoding="utf-8")
    print(f"[rapor yazildi] {args.rapor}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
