#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Elle etiketlenecek eval seti icin aday ciftler uretir.

Tek seferlik betiktir; src/ altina girmez, src/ bunu import etmez. Ama src/'yi
KULLANIR (io_excel, normalize) - boylece etiketlenecek metin, pipeline'in
gordugu metinle birebir ayni olur.

    venv\\Scripts\\python scripts/etiket_adaylari.py

Cikti: data/labeled/etiket_adaylari.xlsx
Insan "karar" sutununu doldurur, dosya geri okunup eval seti olur. Esikler
(CLAUDE.md "Esikler") ancak bu set olustuktan sonra olculebilir.

--------------------------------------------------------------------------
Uc tasarim karari
--------------------------------------------------------------------------
1) BLOCKING UYGULANMIYOR. Her A urunu B'nin TAMAMI ile karsilastiriliyor.
   Blocking'i once uygulasaydik etiketli set blocking'in buldugu seylere
   dogru yanlanirdi ve sonradan blocking'in recall'unu bu setle olcemezdik.
   Yavas ama dogru olan bu.

2) B ADAYLARI NORMALIZE ADA GORE TEKILLESTIRILIYOR. B'de 3771 isimli satir
   var ama benzersiz normalize ad sadece ~329: "tekli cerceve" 180 kez
   geciyor (her renk/seri icin ayri satir). token_set_ratio sadece isme
   baktigi icin bu 180 satirin skoru AYNI; tekillestirmeseydik "en iyi 3
   aday" ayni urunun uc rengi olurdu ve etiketleyen kisiye hicbir sey
   ogretmezdi. Temsilci olarak en kucuk referansli satir aliniyor.
   Sonuc: renk/seri bu dosyada ayirt edici degil - etiketlenen soru
   "ayni fiziksel urun mu", renk ayri bir eksen (CLAUDE.md "Blocking
   anahtari": seri bilgi olarak tasinir, veto renge ayrica bakar).

3) ORNEKLEME TABAKALI. Ilk 150 satir alinsaydi sadece MULTIMA/ARAS
   anahtar-priz gruplari gelirdi; kablo baglari, buat kutulari, gruplar
   prizleri hic gorulmezdi. Her gruba en az 1, kalani orantili
   (en buyuk artik yontemi). Tohum sabit - tekrar calistirinca ayni set.
"""

from __future__ import annotations

import argparse
import random
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

PROJE_KOKU = Path(__file__).resolve().parent.parent
if str(PROJE_KOKU) not in sys.path:
    sys.path.insert(0, str(PROJE_KOKU))

try:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
except ImportError:  # pragma: no cover
    sys.exit("openpyxl kurulu degil.  ->  pip install -r requirements-dev.txt")

try:
    from rapidfuzz import fuzz, process
except ImportError:  # pragma: no cover
    sys.exit("rapidfuzz kurulu degil.  ->  pip install -r requirements-dev.txt")

from src.config import bolum, load_config
from src.io_excel import KolonAyarlari, RawRow, read_price_list
from src.normalize import Sozlukler, normalize

# --------------------------------------------------------------------------
# Sabitler
# --------------------------------------------------------------------------

HEDEF_ORNEK = 150            # etiketlenecek A urunu sayisi
ADAY_SAYISI = 3              # her A urunu icin B aday sayisi
TOHUM = 20260805             # sabit tohum: betik tekrar kosunca ayni set

KARAR_SECENEKLERI = ("EŞLEŞİR", "EŞLEŞMEZ", "EMİN DEĞİLİM")

BASLIKLAR = [
    "cift_id", "a_grup", "a_urun_kodu", "a_urun_adi", "a_fiyat",
    "b_referans", "b_urun_adi", "b_renk", "b_fiyat", "skor",
    "karar", "gerekce",
]

# Genislikler baslik sirasiyla.
SUTUN_GENISLIKLERI = [10, 30, 16, 46, 11, 18, 46, 20, 11, 8, 16, 34]

BASLIK_DOLGU = PatternFill("solid", fgColor="D9E2F3")
GRUP_DOLGU = PatternFill("solid", fgColor="F2F7FB")   # A urununun ilk satiri
INCE_UST = Border(top=Side(style="thin", color="9BB7D4"))


# --------------------------------------------------------------------------
# Veri tipleri
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Urun:
    grup: str
    kod: str
    ad: str
    ad_norm: str
    renk: str
    fiyat: Decimal | None


@dataclass(frozen=True)
class Aday:
    urun: Urun
    skor: float


@dataclass(frozen=True)
class Cift:
    cift_id: str
    a: Urun
    b: Urun | None
    skor: float
    ilk_mi: bool          # A urununun ilk aday satiri mi (gorsel ayrim icin)


# --------------------------------------------------------------------------
# Okuma
# --------------------------------------------------------------------------

def _urune_cevir(satir: RawRow, sozlukler: Sozlukler) -> Urun:
    ad = satir.get("urun_adi")
    return Urun(
        grup=satir.get("urun_grubu"),
        kod=satir.get("urun_kodu") or satir.get("uretim_kodu"),
        ad=ad,
        ad_norm=normalize(ad, sozlukler).metin,
        renk=satir.get("renk"),
        fiyat=satir.fiyat,
    )


def listeyi_oku(
    yol: Path, ayarlar: KolonAyarlari, sozlukler: Sozlukler, etiket: str
) -> list[Urun]:
    satirlar, sorunlar = read_price_list(yol, ayarlar)
    hatalar = [s for s in sorunlar if s.seviye == "hata"]
    print(f"{etiket}: {len(satirlar)} satir okundu"
          f"  ({len(hatalar)} hata, {len(sorunlar) - len(hatalar)} uyari)")

    urunler = [_urune_cevir(s, sozlukler) for s in satirlar]
    adsiz = [u for u in urunler if not u.ad_norm]
    if adsiz:
        print(f"{etiket}: {len(adsiz)} satirin adi bos - aday havuzuna alinmadi")
    return [u for u in urunler if u.ad_norm]


# --------------------------------------------------------------------------
# Tabakali ornekleme
# --------------------------------------------------------------------------

def tabakali_dagit(grup_buyuklukleri: dict[str, int], hedef: int) -> dict[str, int]:
    """Hedefi gruplara orantili dagitir; her gruba en az 1 pay verir.

    En buyuk artik (Hare) yontemi: once orantili kotanin tam kismi, kalan
    kontenjan en buyuk ondalik artigi olan gruplara birer birer verilir.
    Boylece toplam TAM OLARAK hedefe esit olur; duz round() ile olmazdi.

    Her gruba en az 1 verilmesinin sebebi: kucuk gruplar (2 satirlik
    TERMOPLASTIK BUAT KUTULARI gibi) saf oranti ile 0 pay alip eval setinden
    tamamen duserdi. Kucuk gruplar tam da eslestirmenin zorlandigi yerler.
    """
    toplam = sum(grup_buyuklukleri.values())
    if toplam == 0:
        return {}

    gruplar = sorted(grup_buyuklukleri)          # deterministik sira
    hedef = min(hedef, toplam)                   # havuzdan fazlasi istenemez

    if hedef < len(gruplar):
        # Her gruba 1 bile dusmuyor: saf oranti, en buyuk artiga gore.
        pay = {g: 0 for g in gruplar}
    else:
        pay = {g: min(1, grup_buyuklukleri[g]) for g in gruplar}

    kota = {g: hedef * grup_buyuklukleri[g] / toplam for g in gruplar}

    # Kotanin tam kismina kadar doldur (kapasiteyi asmadan).
    for g in gruplar:
        ek = int(kota[g]) - pay[g]
        if ek > 0:
            pay[g] = min(grup_buyuklukleri[g], pay[g] + ek)

    # Artiklara gore ince ayar: toplam tam hedefe otursun.
    while sum(pay.values()) < hedef:
        adaylar = [g for g in gruplar if pay[g] < grup_buyuklukleri[g]]
        if not adaylar:
            break
        pay[max(adaylar, key=lambda g: (kota[g] - pay[g], g))] += 1

    while sum(pay.values()) > hedef:
        adaylar = [g for g in gruplar if pay[g] > 1]
        if not adaylar:
            adaylar = [g for g in gruplar if pay[g] > 0]
        if not adaylar:
            break
        pay[min(adaylar, key=lambda g: (kota[g] - pay[g], g))] -= 1

    return pay


def tabakali_sec(urunler: list[Urun], hedef: int, tohum: int) -> list[Urun]:
    """Urun grubuna gore tabakali ornekleme. Sonuc (grup, kod) ile sirali."""
    gruplar: dict[str, list[Urun]] = defaultdict(list)
    for u in urunler:
        gruplar[u.grup].append(u)

    pay = tabakali_dagit({g: len(v) for g, v in gruplar.items()}, hedef)
    rastgele = random.Random(tohum)

    secilen: list[Urun] = []
    for grup in sorted(gruplar):
        adet = pay.get(grup, 0)
        if adet <= 0:
            continue
        havuz = sorted(gruplar[grup], key=lambda u: (u.kod, u.ad))
        secilen.extend(rastgele.sample(havuz, adet))

    return sorted(secilen, key=lambda u: (u.grup, u.kod, u.ad))


# --------------------------------------------------------------------------
# Aday bulma
# --------------------------------------------------------------------------

def b_temsilcileri(urunler: list[Urun]) -> dict[str, Urun]:
    """Normalize ada gore tekillestirir; temsilci en kucuk referansli satir.

    token_set_ratio sadece isme baktigi icin ayni normalize ada sahip butun
    B satirlari ayni skoru alir. Tekillestirilmezse "en iyi 3 aday" ayni
    urunun uc renk varyanti olur.
    """
    temsilci: dict[str, Urun] = {}
    for u in urunler:
        mevcut = temsilci.get(u.ad_norm)
        if mevcut is None or (u.kod, u.ad) < (mevcut.kod, mevcut.ad):
            temsilci[u.ad_norm] = u
    return temsilci


def adaylari_bul(
    a_urunleri: list[Urun], b_urunleri: list[Urun], aday_sayisi: int
) -> list[Cift]:
    temsilci = b_temsilcileri(b_urunleri)
    secenekler = sorted(temsilci)                # deterministik sira
    print(f"B aday havuzu: {len(b_urunleri)} satir -> "
          f"{len(secenekler)} benzersiz normalize ad")

    ciftler: list[Cift] = []
    for sira, a in enumerate(a_urunleri, start=1):
        # skor = token_set_ratio (CLAUDE.md pipeline adim 5).
        # SIRALAMA ise (token_set_ratio, token_sort_ratio) ikilisiyle yapiliyor.
        # Gerekcesi: token_set_ratio, B'nin adi A'nin adinin ALT KUMESI oldugunda
        # 100 veriyor - kesisim disinda kalan taraf hesaba katilmiyor:
        #     "2 modul siva ustu priz kutusu" ile "priz"      -> 100
        #     "isikli light anahtar"          ile "anahtar"   -> 100
        #     "isikli light anahtar" ile "isikli anahtar klipsli" -> 82.4  (DOGRU olan)
        # Yani tek basina birakilirsa yanlis adayi one koyuyor ve "Priz" gibi
        # tek kelimelik genel adlar her seyin ilk adayi oluyor. token_sort_ratio
        # uzunlugu hesaba kattigi icin bu berabereligi dogru yone bozuyor.
        # skor sutunu yine token_set_ratio; sadece siralama duzeltiliyor.
        puanlar = [
            (secenek,
             float(fuzz.token_set_ratio(a.ad_norm, secenek)),
             float(fuzz.token_sort_ratio(a.ad_norm, secenek)))
            for secenek in secenekler
        ]
        puanlar.sort(key=lambda p: (-p[1], -p[2], temsilci[p[0]].kod))

        adaylar = [Aday(urun=temsilci[secenek], skor=skor)
                   for secenek, skor, _ in puanlar[:aday_sayisi]]

        for rutbe in range(aday_sayisi):
            aday = adaylar[rutbe] if rutbe < len(adaylar) else None
            ciftler.append(Cift(
                cift_id=f"{sira:04d}-{rutbe + 1}",
                a=a,
                b=aday.urun if aday else None,
                skor=aday.skor if aday else 0.0,
                ilk_mi=(rutbe == 0),
            ))
    return ciftler


# --------------------------------------------------------------------------
# Excel yazma
# --------------------------------------------------------------------------

def _sayi(deger: Decimal | None) -> float | None:
    return float(deger) if deger is not None else None


def xlsx_yaz(ciftler: list[Cift], yol: Path) -> None:
    yol.parent.mkdir(parents=True, exist_ok=True)

    kitap = Workbook()
    sayfa = kitap.active
    sayfa.title = "Etiket Adaylari"

    sayfa.append(BASLIKLAR)
    for hucre in sayfa[1]:
        hucre.font = Font(bold=True)
        hucre.fill = BASLIK_DOLGU
        hucre.alignment = Alignment(vertical="center", wrap_text=True)

    for cift in ciftler:
        sayfa.append([
            cift.cift_id,
            cift.a.grup,
            cift.a.kod,
            cift.a.ad,
            _sayi(cift.a.fiyat),
            cift.b.kod if cift.b else "",
            cift.b.ad if cift.b else "",
            cift.b.renk if cift.b else "",
            _sayi(cift.b.fiyat) if cift.b else None,
            round(cift.skor, 1),
            "",     # karar - insan dolduracak
            "",     # gerekce - insan dolduracak
        ])

    son_satir = sayfa.max_row

    # Bicimlendirme
    for i, genislik in enumerate(SUTUN_GENISLIKLERI, start=1):
        sayfa.column_dimensions[get_column_letter(i)].width = genislik

    fiyat_sutunlari = (BASLIKLAR.index("a_fiyat") + 1, BASLIKLAR.index("b_fiyat") + 1)
    skor_sutunu = BASLIKLAR.index("skor") + 1

    for satir_no, cift in enumerate(ciftler, start=2):
        for sutun in fiyat_sutunlari:
            sayfa.cell(satir_no, sutun).number_format = "#,##0.00"
        sayfa.cell(satir_no, skor_sutunu).number_format = "0.0"
        sayfa.cell(satir_no, BASLIKLAR.index("a_urun_adi") + 1).alignment = \
            Alignment(wrap_text=True, vertical="top")
        sayfa.cell(satir_no, BASLIKLAR.index("b_urun_adi") + 1).alignment = \
            Alignment(wrap_text=True, vertical="top")

        # A urununun ilk aday satiri hafif renkli + ust cizgi: uclu bloklar
        # gozle ayrilsin.
        if cift.ilk_mi:
            for sutun in range(1, len(BASLIKLAR) + 1):
                hucre = sayfa.cell(satir_no, sutun)
                hucre.fill = GRUP_DOLGU
                hucre.border = INCE_UST

    # "karar" sutununa acilir liste
    karar_harfi = get_column_letter(BASLIKLAR.index("karar") + 1)
    dogrulama = DataValidation(
        type="list",
        formula1='"' + ",".join(KARAR_SECENEKLERI) + '"',
        allow_blank=True,
    )
    dogrulama.promptTitle = "Karar"
    dogrulama.prompt = "Listeden secin: " + " / ".join(KARAR_SECENEKLERI)
    dogrulama.errorTitle = "Gecersiz karar"
    dogrulama.error = "Sadece su degerler girilebilir: " + ", ".join(KARAR_SECENEKLERI)
    sayfa.add_data_validation(dogrulama)
    dogrulama.add(f"{karar_harfi}2:{karar_harfi}{son_satir}")

    sayfa.freeze_panes = "A2"
    sayfa.auto_filter.ref = f"A1:{get_column_letter(len(BASLIKLAR))}{son_satir}"

    kitap.save(yol)


# --------------------------------------------------------------------------
# Ozet
# --------------------------------------------------------------------------

def ozet_yaz(
    a_secilen: list[Urun], ciftler: list[Cift], pay: dict[str, int], yol: Path
) -> None:
    ilkler = [c for c in ciftler if c.ilk_mi]
    skorlar = sorted((c.skor for c in ilkler), reverse=True)

    def kac(alt: float, ust: float) -> int:
        return sum(1 for s in skorlar if alt <= s < ust)

    print()
    print(f"Cikti : {yol}")
    print()
    print(f"Secilen A urunu     : {len(a_secilen)}")
    print(f"Uretilen aday cift  : {len(ciftler)}")
    print(f"Temsil edilen grup  : {len([g for g, p in pay.items() if p > 0])}"
          f" / {len(pay)}")
    print()
    print("En iyi adayin skor dagilimi:")
    for alt, ust, etiket in [(90, 101, "90-100"), (70, 90, "70-89"),
                             (50, 70, "50-69"), (0, 50, "0-49")]:
        adet = kac(alt, ust)
        cubuk = "#" * round(40 * adet / max(1, len(ilkler)))
        print(f"  {etiket:>7} : {adet:4d}  {cubuk}")
    if skorlar:
        orta = skorlar[len(skorlar) // 2]
        print(f"  medyan  : {orta:.1f}")
    print()
    print("Grup basina pay (ilk 10):")
    for grup, adet in sorted(pay.items(), key=lambda x: -x[1])[:10]:
        print(f"  {adet:3d}  {grup}")

    # Etiketleyene ve sonraki asamaya dair iki uyari - sessiz kalmasi yanlis olur.
    altkume = sum(
        1 for c in ilkler
        if c.b and set(c.b.ad_norm.split()) < set(c.a.ad_norm.split()))
    tekrar = len(a_secilen) - len({u.ad_norm for u in a_secilen})
    print()
    print("Dikkat:")
    print(f"  - Ilk adayi, adi A'nin ALT KUMESI olan cift: {altkume}/{len(ilkler)}. "
          f"token_set_ratio bu durumda 100 veriyor; skor 100 'ayni urun' demek "
          f"DEGIL. Siralama token_sort_ratio ile duzeltildi ama skor sutunu "
          f"CLAUDE.md'deki gibi token_set_ratio.")
    print(f"  - Secilen 150 A urununun {tekrar} tanesi baska bir secilenle ayni "
          f"ada sahip (ayni urun, farkli renk grubu). Tabakali ornekleme grup "
          f"bazli oldugu icin beklenen; etiketleyen ayni adi birkac kez gorecek.")
    print()
    print("Simdi: 'karar' sutununu doldurun (acilir liste), dosyayi kaydedin.")
    print("Etiketli set data/labeled/ altinda kalir; esikler bundan olculecek.")


# --------------------------------------------------------------------------

def main() -> int:
    cozumleyici = argparse.ArgumentParser(
        description="Eval seti icin elle etiketlenecek aday ciftleri uretir.")
    cozumleyici.add_argument("--a", type=Path, default=None,
                             help="A listesi (.xlsx). Verilmezse data/raw'daki tek xlsx.")
    cozumleyici.add_argument("--b", type=Path,
                             default=PROJE_KOKU / "data/raw/gunsan_2026_2.csv",
                             help="B listesi (.csv)")
    cozumleyici.add_argument("--out", type=Path,
                             default=PROJE_KOKU / "data/labeled/etiket_adaylari.xlsx")
    cozumleyici.add_argument("--adet", type=int, default=HEDEF_ORNEK,
                             help=f"Secilecek A urunu sayisi (varsayilan {HEDEF_ORNEK})")
    cozumleyici.add_argument("--aday", type=int, default=ADAY_SAYISI,
                             help=f"A basina aday sayisi (varsayilan {ADAY_SAYISI})")
    cozumleyici.add_argument("--tohum", type=int, default=TOHUM)
    args = cozumleyici.parse_args()

    a_yolu = args.a
    if a_yolu is None:
        adaylar = sorted((PROJE_KOKU / "data/raw").glob("*.xlsx"))
        if len(adaylar) != 1:
            sys.exit(f"data/raw icinde tam olarak 1 xlsx bekleniyordu, "
                     f"{len(adaylar)} bulundu. --a ile acikca belirtin.")
        a_yolu = adaylar[0]

    if args.out.exists():
        sys.exit(f"{args.out} zaten var. Elle doldurulmus etiketleri ezmemek icin "
                 f"duruyorum; tasiyin ya da --out ile baska ad verin.")

    cfg = load_config()
    ayarlar = KolonAyarlari.from_config(bolum(cfg, "kolonlar"))
    sozlukler = Sozlukler.from_config(bolum(cfg, "normalizasyon"))

    a_urunleri = listeyi_oku(a_yolu, ayarlar, sozlukler, "A")
    b_urunleri = listeyi_oku(args.b, ayarlar, sozlukler, "B")
    if not a_urunleri or not b_urunleri:
        sys.exit("Listelerden biri bos; aday uretilemez.")

    grup_buyuklukleri = Counter(u.grup for u in a_urunleri)
    pay = tabakali_dagit(dict(grup_buyuklukleri), args.adet)
    a_secilen = tabakali_sec(a_urunleri, args.adet, args.tohum)

    ciftler = adaylari_bul(a_secilen, b_urunleri, args.aday)
    xlsx_yaz(ciftler, args.out)
    ozet_yaz(a_secilen, ciftler, pay, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
