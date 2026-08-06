# -*- coding: utf-8 -*-
"""Renklendirilmis xlsx cikti.

Sorumluluk siniri
-----------------
MatchRow listesini dosyaya yazar. Karar VERMEZ, siniflandirma YAPMAZ - satirin
`sinif` alani ne diyorsa onu boyar. Eslestirme mantigi buraya sizmamali.

Renk sozlesmesi (CLAUDE.md "Cikti")
-----------------------------------
    yesil   - LLM yuksek guvenle eslesti dedi; "Tum Yesilleri Onayla" ile toplu
    sari    - LLM orta guven; tek tek bakilir
    kirmizi - secim yok, dusuk guven, ya da cagri patladi; gerekce sutununda sebep

Yesil satirlarda bile KARAR sutunu bos gelir. Kullanici doldurur; sessizce
onaylanmis hicbir satir yoktur (CLAUDE.md "Bu arac ne DEGIL").
"""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from .pipeline import KIRMIZI, SARI, YESIL, MatchRow

BASLIKLAR = [
    "A ürün adı", "A kod", "A fiyat",
    "B ürün adı", "B kod", "B fiyat",
    "fiyat farkı %",
    "güven", "gerekçe",
    "fuzzy", "cosine",
    # Yesil OLMAYAN satirlarda LLM'in gordugu ilk 3 aday. Kullanici kirmizi/
    # sari satiri elle duzeltecek; duzeltecek bir sey gormesi lazim. Yesilde
    # bos birakilir - orada duzeltilecek bir sey yok, gurultu olur.
    "aday 1", "aday 2", "aday 3",
    "KARAR",                            # her zaman EN SON sutun
]

ADAY_SUTUNU = 3         # ciktida gosterilen aday sayisi

KARAR_SECENEKLERI = ("ONAY", "RED", "EMİN DEĞİLİM")

DOLGULAR = {
    YESIL: PatternFill("solid", fgColor="D7EFD9"),
    SARI: PatternFill("solid", fgColor="FDF3D0"),
    KIRMIZI: PatternFill("solid", fgColor="F8D7D7"),
}

BASLIK_DOLGUSU = PatternFill("solid", fgColor="34495E")
BASLIK_YAZISI = Font(bold=True, color="FFFFFF")
INCE_CIZGI = Border(bottom=Side(style="thin", color="BFC9D4"))

# Sutun genislikleri: uzun ad ve gerekce okunabilsin diye elle verildi.
GENISLIKLER = [46, 16, 12, 46, 18, 12, 13, 10, 60, 8, 8, 40, 40, 40, 16]

PARA_BICIMI = "#,##0.00"
YUZDE_BICIMI = "+0.0;-0.0"
SKOR_BICIMI = "0.0"


def write_xlsx(satirlar: Sequence[MatchRow], yol: Path | str,
               sayfa_adi: str = "Eşleştirme") -> Path:
    """MatchRow listesini renklendirilmis xlsx olarak yazar. Yolu dondurur."""
    yol = Path(yol)
    yol.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    ws = wb.active
    ws.title = sayfa_adi

    ws.append(BASLIKLAR)
    for hucre in ws[1]:
        hucre.fill = BASLIK_DOLGUSU
        hucre.font = BASLIK_YAZISI
        hucre.alignment = Alignment(vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 30

    for satir in satirlar:
        ws.append(_satira_cevir(satir))
        _bicimle(ws, ws.max_row, satir)

    _sayfayi_duzenle(ws, len(satirlar))
    wb.save(yol)
    return yol


def _satira_cevir(satir: MatchRow) -> list:
    """MatchRow -> hucre degerleri. Sayilar SAYI olarak yazilir, metin degil;
    kullanici Excel'de siralayip filtreleyebilsin diye."""
    b = satir.b
    return [
        satir.a.ad,
        satir.a.kod,
        _sayi(satir.a.fiyat),
        b.ad if b else "",
        b.kod if b else "",
        _sayi(b.fiyat) if b else None,
        satir.fiyat_farki_yuzde,
        _guven_metni(satir),
        satir.gerekce,
        satir.fuzzy,
        round(satir.cosine * 100, 1) if satir.cosine is not None else None,
        *_aday_metinleri(satir),
        None,                       # KARAR - kullanici doldurur
    ]


def _aday_metinleri(satir: MatchRow) -> list[str]:
    """Yesil olmayan satirlar icin ilk N aday, "ad  |  fiyat" bicminde.

    Yesil satirlarda bos: orada elle duzeltilecek bir sey yok, sutunlari
    doldurmak gurultuden ibaret olurdu.
    """
    if satir.sinif == YESIL:
        return [""] * ADAY_SUTUNU
    hucreler = []
    for aday in satir.adaylar[:ADAY_SUTUNU]:
        fiyat = ("" if aday.urun.fiyat is None
                 else f"{float(aday.urun.fiyat):,.2f}")
        hucreler.append(f"{aday.urun.ad}  |  {fiyat}".rstrip(" |"))
    return hucreler + [""] * (ADAY_SUTUNU - len(hucreler))


def _guven_metni(satir: MatchRow) -> str:
    if satir.hata:
        return "HATA"
    if satir.b is None:
        return "eşleşme yok"
    return satir.guven


def _sayi(deger) -> float | None:
    return None if deger is None else float(deger)


def _bicimle(ws, satir_no: int, satir: MatchRow) -> None:
    dolgu = DOLGULAR.get(satir.sinif)
    for sutun in range(1, len(BASLIKLAR) + 1):
        hucre = ws.cell(satir_no, sutun)
        if dolgu is not None:
            hucre.fill = dolgu
        hucre.border = INCE_CIZGI
        # Gerekce ve aday sutunlari uzun; sadece onlar sarilir.
        hucre.alignment = Alignment(vertical="top",
                                    wrap_text=(sutun == 9 or 12 <= sutun <= 14))

    ws.cell(satir_no, 3).number_format = PARA_BICIMI
    ws.cell(satir_no, 6).number_format = PARA_BICIMI
    ws.cell(satir_no, 7).number_format = YUZDE_BICIMI
    ws.cell(satir_no, 10).number_format = SKOR_BICIMI
    ws.cell(satir_no, 11).number_format = SKOR_BICIMI


def _sayfayi_duzenle(ws, veri_satiri: int) -> None:
    for i, genislik in enumerate(GENISLIKLER, start=1):
        ws.column_dimensions[get_column_letter(i)].width = genislik

    ws.freeze_panes = "A2"
    son = get_column_letter(len(BASLIKLAR))
    ws.auto_filter.ref = f"A1:{son}{max(veri_satiri + 1, 1)}"

    if veri_satiri:
        # Excel'in acilir listesi: kullanici elle yazip yazim hatasi yapmasin.
        dogrulama = DataValidation(
            type="list",
            formula1='"' + ",".join(KARAR_SECENEKLERI) + '"',
            allow_blank=True,
            showDropDown=False,
        )
        dogrulama.error = "Listeden bir seçenek seçin."
        dogrulama.prompt = " / ".join(KARAR_SECENEKLERI)
        ws.add_data_validation(dogrulama)
        karar_sutunu = get_column_letter(len(BASLIKLAR))
        dogrulama.add(f"{karar_sutunu}2:{karar_sutunu}{veri_satiri + 1}")
