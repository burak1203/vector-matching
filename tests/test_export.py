# -*- coding: utf-8 -*-
"""src/export.py testleri. Yazilan dosya geri okunup dogrulanir.

Cikti Excel'de aciliyor; sutun sirasi, renk ve acilir liste kullanicinin
gordugu sozlesmedir. Sessizce degisirse kimse fark etmez, o yuzden cakili.
"""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

PROJE_KOKU = Path(__file__).resolve().parent.parent
if str(PROJE_KOKU) not in sys.path:
    sys.path.insert(0, str(PROJE_KOKU))

from src.export import BASLIKLAR, DOLGULAR, KARAR_SECENEKLERI, write_xlsx
from src.pipeline import KIRMIZI, SARI, YESIL, Aday, MatchRow, Urun


def urun(ad: str, kod: str = "K1", fiyat: str | None = "100.00",
         kaynak: str = "A") -> Urun:
    return Urun(kaynak=kaynak, satir_no=2, kod=kod, ad=ad, ad_norm=ad.lower(),
                fiyat=Decimal(fiyat) if fiyat is not None else None)


def mr(sinif: str = YESIL, guven: str = "yuksek", b: Urun | None = None,
       gerekce: str = "test gerekçesi", cosine: float | None = 0.93,
       fuzzy: float | None = 87.5, hata: str = "") -> MatchRow:
    return MatchRow(
        a=urun("Topraklı Priz", "A1", "100.00"),
        b=b if b is not None else urun("Kapaklı Topraklı Priz", "B1", "112.50",
                                       kaynak="B"),
        sinif=sinif, guven=guven, gerekce=gerekce,
        cosine=cosine, fuzzy=fuzzy, hata=hata,
    )


def oku(yol: Path):
    wb = load_workbook(yol)
    return wb, wb.active


# --------------------------------------------------------------------------
# Yapi
# --------------------------------------------------------------------------

def test_sutunlar_sozlesmeye_uygun(tmp_path):
    yol = write_xlsx([mr()], tmp_path / "c.xlsx")
    _wb, ws = oku(yol)

    basliklar = [h.value for h in ws[1]]
    assert basliklar == BASLIKLAR
    # Istenen sira: A(3) | B(3) | fiyat farki | guven | gerekce | fuzzy | cosine | KARAR
    assert basliklar[:3] == ["A ürün adı", "A kod", "A fiyat"]
    assert basliklar[3:6] == ["B ürün adı", "B kod", "B fiyat"]
    assert basliklar[6] == "fiyat farkı %"
    assert basliklar[-1] == "KARAR"


def test_satir_sayisi(tmp_path):
    yol = write_xlsx([mr(), mr(), mr()], tmp_path / "c.xlsx")
    _wb, ws = oku(yol)
    assert ws.max_row == 4       # 1 baslik + 3 veri


def test_degerler_yaziliyor(tmp_path):
    yol = write_xlsx([mr()], tmp_path / "c.xlsx")
    _wb, ws = oku(yol)

    assert ws.cell(2, 1).value == "Topraklı Priz"
    assert ws.cell(2, 2).value == "A1"
    assert ws.cell(2, 3).value == 100.0
    assert ws.cell(2, 4).value == "Kapaklı Topraklı Priz"
    assert ws.cell(2, 5).value == "B1"
    assert ws.cell(2, 6).value == 112.5
    assert ws.cell(2, 7).value == pytest.approx(12.5)
    assert ws.cell(2, 8).value == "yuksek"
    assert ws.cell(2, 9).value == "test gerekçesi"
    assert ws.cell(2, 10).value == 87.5
    assert ws.cell(2, 11).value == 93.0       # cosine 0-100'e olcekli


def test_fiyat_ve_skor_sayi_olarak_yazilir(tmp_path):
    """Metin olarak yazilirsa Excel'de siralama/filtreleme bozulur."""
    yol = write_xlsx([mr()], tmp_path / "c.xlsx")
    _wb, ws = oku(yol)

    for sutun in (3, 6, 7, 10, 11):
        assert isinstance(ws.cell(2, sutun).value, (int, float)), \
            f"{BASLIKLAR[sutun - 1]} sayi olmali"


def test_karar_sutunu_bos_gelir(tmp_path):
    """Yesil satirda bile bos: sessizce onaylanmis satir yok."""
    yol = write_xlsx([mr(sinif=YESIL)], tmp_path / "c.xlsx")
    _wb, ws = oku(yol)
    assert ws.cell(2, len(BASLIKLAR)).value is None


# --------------------------------------------------------------------------
# Renk sozlesmesi
# --------------------------------------------------------------------------

@pytest.mark.parametrize("sinif", [YESIL, SARI, KIRMIZI])
def test_satir_sinifina_gore_boyanir(tmp_path, sinif):
    yol = write_xlsx([mr(sinif=sinif)], tmp_path / f"{sinif}.xlsx")
    _wb, ws = oku(yol)

    beklenen = DOLGULAR[sinif].fgColor.rgb
    assert ws.cell(2, 1).fill.fgColor.rgb == beklenen
    assert ws.cell(2, len(BASLIKLAR)).fill.fgColor.rgb == beklenen, \
        "renk butun satira uygulanmali"


def test_uc_renk_birbirinden_farkli():
    renkler = {DOLGULAR[s].fgColor.rgb for s in (YESIL, SARI, KIRMIZI)}
    assert len(renkler) == 3


# --------------------------------------------------------------------------
# Eslesme olmayan satir
# --------------------------------------------------------------------------

def test_eslesme_yoksa_b_sutunlari_bos(tmp_path):
    satir = MatchRow(a=urun("Kablo Bağı"), b=None, sinif=KIRMIZI,
                     guven="dusuk", gerekce="adayların hiçbiri uymuyor")
    yol = write_xlsx([satir], tmp_path / "c.xlsx")
    _wb, ws = oku(yol)

    assert ws.cell(2, 4).value in (None, "")
    assert ws.cell(2, 5).value in (None, "")
    assert ws.cell(2, 6).value is None
    assert ws.cell(2, 7).value is None
    assert ws.cell(2, 8).value == "eşleşme yok"
    assert ws.cell(2, 9).value == "adayların hiçbiri uymuyor"


def test_hatali_satir_hata_yazar(tmp_path):
    satir = MatchRow(a=urun("Anahtar"), b=None, sinif=KIRMIZI, guven="",
                     gerekce="LLM cagrisi basarisiz: HTTP 500",
                     hata="HTTP 500")
    yol = write_xlsx([satir], tmp_path / "c.xlsx")
    _wb, ws = oku(yol)

    assert ws.cell(2, 8).value == "HATA"
    assert "500" in ws.cell(2, 9).value


def test_gerekce_hicbir_satirda_bos_degil(tmp_path):
    """CLAUDE.md: export.py gerekce sutununu bos birakamaz."""
    satirlar = [
        mr(sinif=YESIL, gerekce="aynı ürün"),
        MatchRow(a=urun("X"), b=None, sinif=KIRMIZI, guven="dusuk",
                 gerekce="uygun aday yok"),
    ]
    yol = write_xlsx(satirlar, tmp_path / "c.xlsx")
    _wb, ws = oku(yol)

    for r in range(2, ws.max_row + 1):
        assert ws.cell(r, 9).value, f"satir {r} gerekcesi bos"


# --------------------------------------------------------------------------
# Kullanilabilirlik
# --------------------------------------------------------------------------

def test_karar_sutununda_acilir_liste(tmp_path):
    yol = write_xlsx([mr(), mr()], tmp_path / "c.xlsx")
    _wb, ws = oku(yol)

    dogrulamalar = list(ws.data_validations.dataValidation)
    assert len(dogrulamalar) == 1
    dv = dogrulamalar[0]
    for secenek in KARAR_SECENEKLERI:
        assert secenek in dv.formula1
    # Sutun harfi BASLIKLAR'dan turetilir; sutun eklenince test kirilmasin.
    harf = get_column_letter(len(BASLIKLAR))
    assert f"{harf}2:{harf}3" in str(dv.sqref)


def test_baslik_dondurulmus_ve_filtreli(tmp_path):
    yol = write_xlsx([mr()], tmp_path / "c.xlsx")
    _wb, ws = oku(yol)

    assert ws.freeze_panes == "A2"
    assert ws.auto_filter.ref is not None


def test_bos_liste_de_yazilir(tmp_path):
    """Hicbir satir yoksa da dosya uretilir; kullanici 'calisti mi' diye
    sormasin."""
    yol = write_xlsx([], tmp_path / "bos.xlsx")
    _wb, ws = oku(yol)

    assert yol.is_file()
    assert [h.value for h in ws[1]] == BASLIKLAR
    assert ws.max_row == 1


def test_klasor_yoksa_olusturulur(tmp_path):
    yol = write_xlsx([mr()], tmp_path / "yeni" / "alt" / "c.xlsx")
    assert yol.is_file()


def test_uzun_gerekce_kirpilmaz(tmp_path):
    uzun = "Bu üründe " + "çok uzun bir gerekçe " * 20
    yol = write_xlsx([mr(gerekce=uzun)], tmp_path / "c.xlsx")
    _wb, ws = oku(yol)

    assert ws.cell(2, 9).value == uzun


# --------------------------------------------------------------------------
# Aday sutunlari - kullanici kirmizi/sari satiri elle duzeltecek
# --------------------------------------------------------------------------

def _aday(ad: str, fiyat: str | None = "50.00") -> Aday:
    return Aday(urun=urun(ad, "BX", fiyat, kaynak="B"), cosine=0.8, fuzzy=70.0)


ADAY_SUTUN = [BASLIKLAR.index(f"aday {i}") + 1 for i in (1, 2, 3)]


def test_aday_sutunlari_karar_oncesinde():
    """KARAR en son sutun kalmali; kullanici en saga yazar."""
    assert BASLIKLAR[-1] == "KARAR"
    assert BASLIKLAR[-4:-1] == ["aday 1", "aday 2", "aday 3"]


def test_yesil_satirda_aday_sutunlari_bos(tmp_path):
    satir = mr(sinif=YESIL)
    satir = MatchRow(a=satir.a, b=satir.b, sinif=YESIL, guven="yuksek",
                     gerekce="aynı ürün",
                     adaylar=(_aday("Aday A"), _aday("Aday B")))
    yol = write_xlsx([satir], tmp_path / "c.xlsx")
    _wb, ws = oku(yol)

    for s in ADAY_SUTUN:
        assert ws.cell(2, s).value in (None, ""), "yesilde gurultu olmamali"


@pytest.mark.parametrize("sinif", [SARI, KIRMIZI])
def test_yesil_olmayan_satirda_adaylar_yazilir(tmp_path, sinif):
    satir = MatchRow(
        a=urun("Topraklı Priz"), b=None, sinif=sinif, guven="dusuk",
        gerekce="uygun aday yok",
        adaylar=(_aday("Kapaklı Priz", "112.50"), _aday("Anahtar", "80.00"),
                 _aday("Vavien", "95.00"), _aday("Dördüncü", "10.00")))
    yol = write_xlsx([satir], tmp_path / f"{sinif}.xlsx")
    _wb, ws = oku(yol)

    assert ws.cell(2, ADAY_SUTUN[0]).value == "Kapaklı Priz  |  112.50"
    assert ws.cell(2, ADAY_SUTUN[1]).value == "Anahtar  |  80.00"
    assert ws.cell(2, ADAY_SUTUN[2]).value == "Vavien  |  95.00"


def test_dorduncu_aday_yazilmaz(tmp_path):
    satir = MatchRow(
        a=urun("X"), b=None, sinif=KIRMIZI, guven="dusuk", gerekce="yok",
        adaylar=tuple(_aday(f"Aday {i}") for i in range(10)))
    yol = write_xlsx([satir], tmp_path / "c.xlsx")
    _wb, ws = oku(yol)

    assert ws.cell(2, ADAY_SUTUN[2]).value.startswith("Aday 2")
    assert ws.max_column == len(BASLIKLAR)


def test_ucten_az_aday_varsa_kalan_bos(tmp_path):
    satir = MatchRow(a=urun("X"), b=None, sinif=KIRMIZI, guven="dusuk",
                     gerekce="yok", adaylar=(_aday("Tek Aday"),))
    yol = write_xlsx([satir], tmp_path / "c.xlsx")
    _wb, ws = oku(yol)

    assert ws.cell(2, ADAY_SUTUN[0]).value == "Tek Aday  |  50.00"
    assert ws.cell(2, ADAY_SUTUN[1]).value in (None, "")


def test_fiyatsiz_aday_ayrac_birakmaz(tmp_path):
    satir = MatchRow(a=urun("X"), b=None, sinif=KIRMIZI, guven="dusuk",
                     gerekce="yok", adaylar=(_aday("Fiyatsız", None),))
    yol = write_xlsx([satir], tmp_path / "c.xlsx")
    _wb, ws = oku(yol)

    assert ws.cell(2, ADAY_SUTUN[0]).value == "Fiyatsız"


def test_aday_sutunlari_da_boyanir(tmp_path):
    satir = MatchRow(a=urun("X"), b=None, sinif=KIRMIZI, guven="dusuk",
                     gerekce="yok", adaylar=(_aday("Aday"),))
    yol = write_xlsx([satir], tmp_path / "c.xlsx")
    _wb, ws = oku(yol)

    assert (ws.cell(2, ADAY_SUTUN[0]).fill.fgColor.rgb
            == DOLGULAR[KIRMIZI].fgColor.rgb)


def test_karar_acilir_listesi_dogru_sutunda(tmp_path):
    """Sutun eklendi; dogrulama KARAR sutununda kalmali."""
    yol = write_xlsx([mr()], tmp_path / "c.xlsx")
    _wb, ws = oku(yol)

    dv = list(ws.data_validations.dataValidation)[0]
    harf = get_column_letter(len(BASLIKLAR))
    assert f"{harf}2" in str(dv.sqref)
