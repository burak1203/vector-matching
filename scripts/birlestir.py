#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Sirket ciktilarini tek genis tabloda birlestirir.

    venv\\Scripts\\python scripts/birlestir.py

data/output/<kod>.xlsx dosyalarini okur ve capa urunu omurga alarak tek bir
xlsx uretir: data/output/karsilastirma.xlsx

    capa urun adi | kod | fiyat | <sirket1: ad, fiyat, fark %, guven> | <sirket2: ...>

BURADA ESLESTIRME YAPILMAZ. Bu betik yalnizca birlestirir; her sutunun
arkasinda o sirketin KENDI kosusu vardir (scripts/karsilastir.py). Bir
sirketin sonucu baska bir sirketin sutununa tasinmaz.

BIRLESTIRME ANAHTARI
--------------------
Capa urun KODU + capa urun ADI. Sadece kod yeterli degil: olculen A
listesinde ayni urun kodu birden fazla satirda geciyor (150 gold kodundan
151 satir dondu). Sadece koda gore birlestirmek iki farkli urunu tek satira
katlardi - "hata yutma yok" (CLAUDE.md). Ayni kod+ad ikilisi tekrarliyorsa
(renk varyantlari) ilk satir alinir ve kac satirin katlandigi raporlanir.

Capa urunu hicbir sirkette eslesmediyse satir YINE yazilir; bos sutunlar
"bu sirkette karsiligi yok" demektir ve bu bir bilgidir, gizlenmez.

KALIN FIYAT
-----------
Bir satirda "yuksek" guvenli sonuclar arasindaki EN DUSUK fiyat kalin
yazilir. Sadece yuksek guvenliler yarisir: orta/dusuk guvenli bir satirin
fiyati "en ucuz" diye one cikarilirsa insan onaylamadan once karar vermis
oluruz. Capa kendi fiyati yarismaz - o referanstir, teklif degil.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

PROJE_KOKU = Path(__file__).resolve().parent.parent
if str(PROJE_KOKU) not in sys.path:
    sys.path.insert(0, str(PROJE_KOKU))

from openpyxl import Workbook, load_workbook                  # noqa: E402
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side  # noqa: E402
from openpyxl.utils import get_column_letter                  # noqa: E402

from src.export import BASLIK_DOLGUSU, BASLIK_YAZISI, DOLGULAR  # noqa: E402
from src.pipeline import KIRMIZI, SARI, YESIL                 # noqa: E402
from src.sirketler import SirketHatasi, VARSAYILAN_SIRKETLER  # noqa: E402
from src.sirketler import yukle as sirketleri_yukle           # noqa: E402

CIKTI_DIZINI = PROJE_KOKU / "data" / "output"
VARSAYILAN_CIKTI = CIKTI_DIZINI / "karsilastirma.xlsx"

# Kaynak dosyalardan okunan sutunlar. Adlar src/export.py -> BASLIKLAR ile
# birebir ayni olmali; tests/test_birlestir.py bunu kilitliyor.
A_AD, A_KOD, A_FIYAT = "A ürün adı", "A kod", "A fiyat"
B_AD, B_FIYAT = "B ürün adı", "B fiyat"
FARK, GUVEN = "fiyat farkı %", "güven"
GEREKLI = (A_AD, A_KOD, A_FIYAT, B_AD, B_FIYAT, FARK, GUVEN)

CAPA_BASLIKLARI = ("çapa ürün adı", "kod", "fiyat")
SIRKET_BASLIKLARI = ("ürün adı", "fiyat", "fark %", "güven")

CAPA_GENISLIKLERI = (46, 16, 12)
SIRKET_GENISLIKLERI = (42, 12, 10, 13)

PARA_BICIMI = "#,##0.00"
YUZDE_BICIMI = "+0.0;-0.0"
INCE_CIZGI = Border(bottom=Side(style="thin", color="BFC9D4"))
GRUP_DOLGUSU = PatternFill("solid", fgColor="4E6E8E")
KALIN = Font(bold=True)


class BirlestirmeHatasi(Exception):
    """Kaynak cikti dosyasi okunamadi veya beklenen sutunlari tasimiyor."""


Anahtar = tuple[str, str]           # (capa urun kodu, capa urun adi)


@dataclass(frozen=True)
class Kaynak:
    """Birlestirilecek tek sirket dosyasi."""

    kod: str
    ad: str
    yol: Path


@dataclass(frozen=True)
class Hucre:
    """Bir capa urununun bir sirketteki karsiligi."""

    ad: str
    fiyat: float | None
    fark: float | None
    guven: str


def _yaz(mesaj: str = "") -> None:
    print(mesaj, flush=True)


# ---------------------------------------------------------------------------
# Kaynaklarin bulunmasi
# ---------------------------------------------------------------------------

def kaynaklari_bul(dizin: Path, sirketler_yolu: Path | None,
                   cikti: Path) -> tuple[list[Kaynak], str, list[str]]:
    """Birlestirilecek dosyalari sirasiyla dondurur.

    Sira sirketler.yaml'daki siradir; dosyasi olmayan sirket atlanir ve
    raporlanir. sirketler.yaml okunamazsa dizindeki xlsx'ler dosya adina
    gore kullanilir - betik tek basina da ise yarasin.

    Doner: (kaynaklar, capa_adi, notlar)
    """
    notlar: list[str] = []
    if not dizin.is_dir():
        raise BirlestirmeHatasi(
            f"cikti dizini yok: {dizin}\n"
            f"  Once scripts/karsilastir.py calistirin.")

    cikti = cikti.resolve()
    dosyalar = {y.stem: y for y in sorted(dizin.glob("*.xlsx"))
                if y.resolve() != cikti and not y.name.startswith("~$")}

    kaynaklar: list[Kaynak] = []
    capa_adi = "çapa"
    if sirketler_yolu is not None and Path(sirketler_yolu).is_file():
        try:
            sirketler = sirketleri_yukle(sirketler_yolu)
        except SirketHatasi as hata:
            notlar.append(f"sirketler.yaml okunamadi, dosya adlari kullanildi: "
                          f"{hata}")
        else:
            capa_adi = sirketler.capa.ad
            for sirket in sirketler.digerleri:
                yol = dosyalar.pop(sirket.kod, None)
                if yol is None:
                    notlar.append(
                        f"{sirket.kod}: cikti dosyasi yok, atlandi "
                        f"({dizin / (sirket.kod + '.xlsx')}) - "
                        f"karsilastir.py --sirket {sirket.kod}")
                    continue
                kaynaklar.append(Kaynak(sirket.kod, sirket.ad, yol))

    # sirketler.yaml'da tanimli olmayan dosyalar da alinir; sessizce
    # dusurulmez, sadece adi kod olarak kullanilir.
    for kod, yol in dosyalar.items():
        kaynaklar.append(Kaynak(kod, kod, yol))
        notlar.append(f"{kod}: sirketler.yaml'da tanimli degil, "
                      f"dosya adiyla eklendi")

    if not kaynaklar:
        raise BirlestirmeHatasi(
            f"{dizin} altinda birlestirilecek sirket ciktisi yok.\n"
            f"  Once scripts/karsilastir.py calistirin.")
    return kaynaklar, capa_adi, notlar


# ---------------------------------------------------------------------------
# Okuma
# ---------------------------------------------------------------------------

def _metin(deger) -> str:
    if deger is None:
        return ""
    if isinstance(deger, float) and deger.is_integer():
        return str(int(deger))
    return str(deger).strip()


def _sayi(deger) -> float | None:
    if deger is None or isinstance(deger, bool):
        return None
    if isinstance(deger, (int, float)):
        return float(deger)
    try:
        return float(str(deger).replace(",", "."))
    except ValueError:
        return None


def dosyayi_oku(yol: Path) -> tuple[list[tuple[Anahtar, float | None]],
                                    dict[Anahtar, Hucre], int]:
    """Bir sirket ciktisini okur.

    Doner: (capa sirasi [(anahtar, capa fiyati)], anahtar -> Hucre, katlanan)
    Ayni anahtar tekrarlarsa ILK satir gecerlidir; katlanan sayisi raporlanir.
    """
    try:
        kitap = load_workbook(yol, data_only=True, read_only=True)
    except Exception as hata:                                # pragma: no cover
        raise BirlestirmeHatasi(f"xlsx acilamadi ({yol}): {hata}") from hata

    try:
        ws = kitap.worksheets[0]
        satirlar = list(ws.iter_rows(values_only=True))
    finally:
        kitap.close()

    if not satirlar:
        raise BirlestirmeHatasi(f"dosya bos: {yol}")

    basliklar = [_metin(h) for h in satirlar[0]]
    eksik = [b for b in GEREKLI if b not in basliklar]
    if eksik:
        raise BirlestirmeHatasi(
            f"{yol.name}: beklenen sutunlar yok: {eksik}\n"
            f"  Bulunanlar: {basliklar}\n"
            f"  Bu dosya scripts/karsilastir.py ciktisi mi?")
    indeks = {b: basliklar.index(b) for b in GEREKLI}

    def al(satir, ad):
        i = indeks[ad]
        return satir[i] if i < len(satir) else None

    sira: list[tuple[Anahtar, float | None]] = []
    kayitlar: dict[Anahtar, Hucre] = {}
    katlanan = 0
    for satir in satirlar[1:]:
        kod, ad = _metin(al(satir, A_KOD)), _metin(al(satir, A_AD))
        if not kod and not ad:
            continue
        anahtar = (kod, ad)
        if anahtar in kayitlar:
            katlanan += 1
            continue
        sira.append((anahtar, _sayi(al(satir, A_FIYAT))))
        kayitlar[anahtar] = Hucre(
            ad=_metin(al(satir, B_AD)),
            fiyat=_sayi(al(satir, B_FIYAT)),
            fark=_sayi(al(satir, FARK)),
            guven=_metin(al(satir, GUVEN)),
        )
    return sira, kayitlar, katlanan


# ---------------------------------------------------------------------------
# Birlestirme + yazma
# ---------------------------------------------------------------------------

def _sinif(guven: str) -> str | None:
    """Guven metnini renk sinifina cevirir. Bos hucre boyanmaz."""
    g = (guven or "").strip()
    if not g:
        return None
    if g == "yuksek":
        return YESIL
    if g == "orta":
        return SARI
    return KIRMIZI          # dusuk / "eşleşme yok" / "HATA"


def _en_ucuz_yuksek(hucreler: Iterable[Hucre | None]) -> float | None:
    """Yalnizca "yuksek" guvenli sonuclarin en dusuk fiyati."""
    fiyatlar = [h.fiyat for h in hucreler
                if h is not None and h.guven == "yuksek" and h.fiyat is not None]
    return min(fiyatlar) if fiyatlar else None


def birlestir(kaynaklar: Sequence[Kaynak], capa_adi: str, cikti: Path,
              bildir=_yaz) -> Path:
    """Kaynak dosyalari tek genis xlsx'e yazar. Yazilan yolu dondurur."""
    sirali: list[Anahtar] = []
    capa_fiyat: dict[Anahtar, float | None] = {}
    sutunlar: dict[str, dict[Anahtar, Hucre]] = {}

    for kaynak in kaynaklar:
        sira, kayitlar, katlanan = dosyayi_oku(kaynak.yol)
        for anahtar, fiyat in sira:
            if anahtar not in capa_fiyat:
                capa_fiyat[anahtar] = fiyat
                sirali.append(anahtar)
        sutunlar[kaynak.kod] = kayitlar
        ek = f", {katlanan} tekrar eden satir katlandi" if katlanan else ""
        bildir(f"  {kaynak.kod:<12s} {len(kayitlar):5d} capa urunu"
               f"  <- {kaynak.yol.name}{ek}")

    wb = Workbook()
    ws = wb.active
    ws.title = "Karşılaştırma"
    _basliklari_yaz(ws, kaynaklar, capa_adi)

    for anahtar in sirali:
        _satiri_yaz(ws, anahtar, capa_fiyat[anahtar], kaynaklar, sutunlar)

    _sayfayi_duzenle(ws, len(kaynaklar), len(sirali))
    cikti.parent.mkdir(parents=True, exist_ok=True)
    wb.save(cikti)

    _kapanis_ozeti(bildir, kaynaklar, sirali, sutunlar)
    return cikti


def _basliklari_yaz(ws, kaynaklar: Sequence[Kaynak], capa_adi: str) -> None:
    """Iki satirli baslik: ustte sirket adi (birlesik), altta alan adlari."""
    ust: list[str] = [f"ÇAPA: {capa_adi}", "", ""]
    alt: list[str] = list(CAPA_BASLIKLARI)
    for kaynak in kaynaklar:
        ust.extend([kaynak.ad] + [""] * (len(SIRKET_BASLIKLARI) - 1))
        alt.extend(SIRKET_BASLIKLARI)
    ws.append(ust)
    ws.append(alt)

    ws.merge_cells(start_row=1, start_column=1, end_row=1,
                   end_column=len(CAPA_BASLIKLARI))
    sutun = len(CAPA_BASLIKLARI) + 1
    for _ in kaynaklar:
        ws.merge_cells(start_row=1, start_column=sutun, end_row=1,
                       end_column=sutun + len(SIRKET_BASLIKLARI) - 1)
        sutun += len(SIRKET_BASLIKLARI)

    for hucre in ws[1]:
        hucre.fill = GRUP_DOLGUSU
        hucre.font = BASLIK_YAZISI
        hucre.alignment = Alignment(horizontal="center", vertical="center")
    for hucre in ws[2]:
        hucre.fill = BASLIK_DOLGUSU
        hucre.font = BASLIK_YAZISI
        hucre.alignment = Alignment(vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 22
    ws.row_dimensions[2].height = 28


def _satiri_yaz(ws, anahtar: Anahtar, capa_fiyati: float | None,
                kaynaklar: Sequence[Kaynak],
                sutunlar: dict[str, dict[Anahtar, Hucre]]) -> None:
    kod, ad = anahtar
    hucreler = [sutunlar[k.kod].get(anahtar) for k in kaynaklar]

    degerler: list = [ad, kod, capa_fiyati]
    for h in hucreler:
        if h is None:
            degerler.extend(["", None, None, ""])
        else:
            degerler.extend([h.ad, h.fiyat, h.fark, h.guven])
    ws.append(degerler)
    satir = ws.max_row

    for sutun in range(1, len(degerler) + 1):
        hucre = ws.cell(satir, sutun)
        hucre.border = INCE_CIZGI
        hucre.alignment = Alignment(vertical="top", wrap_text=(sutun == 1))
    ws.cell(satir, 3).number_format = PARA_BICIMI

    en_ucuz = _en_ucuz_yuksek(hucreler)
    baslangic = len(CAPA_BASLIKLARI) + 1
    for h in hucreler:
        ad_s = baslangic
        fiyat_s, fark_s = baslangic + 1, baslangic + 2
        ws.cell(satir, fiyat_s).number_format = PARA_BICIMI
        ws.cell(satir, fark_s).number_format = YUZDE_BICIMI
        # Her sirket blogu KENDI guvenine gore boyanir; satirin tamami degil.
        dolgu = DOLGULAR.get(_sinif(h.guven)) if h is not None else None
        if dolgu is not None:
            for s in range(ad_s, baslangic + len(SIRKET_BASLIKLARI)):
                ws.cell(satir, s).fill = dolgu
        if (h is not None and en_ucuz is not None
                and h.guven == "yuksek" and h.fiyat == en_ucuz):
            ws.cell(satir, fiyat_s).font = KALIN
        baslangic += len(SIRKET_BASLIKLARI)


def _sayfayi_duzenle(ws, sirket_sayisi: int, veri_satiri: int) -> None:
    for i, genislik in enumerate(CAPA_GENISLIKLERI, start=1):
        ws.column_dimensions[get_column_letter(i)].width = genislik
    sutun = len(CAPA_BASLIKLARI) + 1
    for _ in range(sirket_sayisi):
        for genislik in SIRKET_GENISLIKLERI:
            ws.column_dimensions[get_column_letter(sutun)].width = genislik
            sutun += 1

    ws.freeze_panes = ws.cell(3, len(CAPA_BASLIKLARI) + 1)
    son = get_column_letter(len(CAPA_BASLIKLARI)
                            + sirket_sayisi * len(SIRKET_BASLIKLARI))
    ws.auto_filter.ref = f"A2:{son}{max(veri_satiri + 2, 2)}"


def _kapanis_ozeti(bildir, kaynaklar: Sequence[Kaynak],
                   sirali: Sequence[Anahtar],
                   sutunlar: dict[str, dict[Anahtar, Hucre]]) -> None:
    bildir()
    bildir(f"  capa urunu (kod+ad)  : {len(sirali)}")
    hicbiri = 0
    for anahtar in sirali:
        if not any((sutunlar[k.kod].get(anahtar) or Hucre("", None, None, "")).ad
                   for k in kaynaklar):
            hicbiri += 1
    bildir(f"  hicbir sirkette karsiligi olmayan: {hicbiri}"
           f"   (satirlari yine yazildi)")
    for kaynak in kaynaklar:
        kayitlar = sutunlar[kaynak.kod]
        yesil = sum(1 for a in sirali
                    if _sinif((kayitlar.get(a) or Hucre("", None, None, "")).guven)
                    == YESIL)
        eslesen = sum(1 for a in sirali if (kayitlar.get(a) or
                                            Hucre("", None, None, "")).ad)
        yok = len(sirali) - len(kayitlar)
        ek = f", {yok} urun bu dosyada hic yok" if yok else ""
        bildir(f"  {kaynak.kod:<12s} eslesen {eslesen:5d}  (yesil {yesil}){ek}")


# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Sirket ciktilarini capa urunune gore tek tabloda "
                    "birlestirir. Eslestirme YAPMAZ.")
    ap.add_argument("--dizin", type=Path, default=CIKTI_DIZINI,
                    help="sirket ciktilarinin bulundugu dizin "
                         "(varsayilan data/output)")
    ap.add_argument("--sirketler", type=Path, default=VARSAYILAN_SIRKETLER,
                    help="sirket tanim dosyasi; sutun sirasi ve adlari "
                         "buradan gelir")
    ap.add_argument("--out", type=Path, default=VARSAYILAN_CIKTI,
                    help="birlestirilmis xlsx (varsayilan "
                         "data/output/karsilastirma.xlsx)")
    args = ap.parse_args(argv)

    for akis in (sys.stdout, sys.stderr):
        try:
            akis.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):    # pragma: no cover
            pass

    try:
        kaynaklar, capa_adi, notlar = kaynaklari_bul(
            args.dizin, args.sirketler, args.out)
        for not_ in notlar:
            _yaz(f"  ! {not_}")
        yol = birlestir(kaynaklar, capa_adi, args.out)
    except BirlestirmeHatasi as hata:
        raise SystemExit(str(hata)) from hata

    _yaz()
    _yaz(f"[yazildi] {yol}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
