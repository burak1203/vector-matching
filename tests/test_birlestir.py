# -*- coding: utf-8 -*-
"""scripts/birlestir.py testleri.

API'YE CIKILMAZ; birlestirici zaten ag bilmez, sadece xlsx okur/yazar.

Kaynak dosyalar GERCEK cikti ureticisiyle (src/export.write_xlsx) yazilir ki
sutun adlari sozlesmesi iki yonden kilitlensin: export'ta bir baslik degisirse
birlestirici testi burada kirilir - sessiz uyumsuzluk olmaz.
"""

from __future__ import annotations

import importlib.util
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook

PROJE_KOKU = Path(__file__).resolve().parent.parent
if str(PROJE_KOKU) not in sys.path:
    sys.path.insert(0, str(PROJE_KOKU))

from src.export import write_xlsx
from src.pipeline import KIRMIZI, SARI, YESIL, MatchRow, Urun

_spec = importlib.util.spec_from_file_location(
    "birlestir", PROJE_KOKU / "scripts" / "birlestir.py")
assert _spec and _spec.loader
birlestir = importlib.util.module_from_spec(_spec)
sys.modules["birlestir"] = birlestir
_spec.loader.exec_module(birlestir)


# --------------------------------------------------------------------------
# Kurulum yardimcilari
# --------------------------------------------------------------------------

def _urun(kod: str, ad: str, fiyat) -> Urun:
    return Urun(kaynak="t", satir_no=1, kod=kod, ad=ad, ad_norm=ad.lower(),
                fiyat=None if fiyat is None else Decimal(str(fiyat)))


def _satir(a_kod: str, a_ad: str, a_fiyat, b_ad: str = "", b_fiyat=None,
           guven: str = "", sinif: str = KIRMIZI) -> MatchRow:
    b = _urun("B-" + b_ad, b_ad, b_fiyat) if b_ad else None
    return MatchRow(a=_urun(a_kod, a_ad, a_fiyat), b=b, sinif=sinif,
                    guven=guven, gerekce="test", cosine=0.9, fuzzy=80.0)


def _sirket_ciktisi(dizin: Path, kod: str, satirlar) -> Path:
    dizin.mkdir(parents=True, exist_ok=True)
    return write_xlsx(satirlar, dizin / f"{kod}.xlsx")


def _sirketler_yaml(tmp_path: Path, *kodlar: str) -> Path:
    satirlar = ["sirketler:", "  - kod: ana", '    ad: "Ana Şirket"',
                '    dosya: "a.xlsx"', "    capa: true"]
    for kod in kodlar:
        satirlar += [f"  - kod: {kod}", f'    ad: "{kod.title()} A.Ş."',
                     f'    dosya: "{kod}.xlsx"']
    yol = tmp_path / "sirketler.yaml"
    yol.write_text("\n".join(satirlar) + "\n", encoding="utf-8")
    return yol


@pytest.fixture
def ortam(tmp_path):
    """Iki sirketli standart duzen.

    Capa urunleri: P1 (ikisinde de var), P2 (sadece x'te), P3 (hicbirinde).
    """
    dizin = tmp_path / "output"
    _sirket_ciktisi(dizin, "x", [
        _satir("P1", "Topraklı Priz", 100, "Toprakli Priz X", 90,
               "yuksek", YESIL),
        _satir("P2", "Vavien", 50, "Vavien X", 55, "orta", SARI),
        _satir("P3", "Sigorta", 20),
    ])
    _sirket_ciktisi(dizin, "y", [
        _satir("P1", "Topraklı Priz", 100, "Toprakli Priz Y", 80,
               "yuksek", YESIL),
        _satir("P2", "Vavien", 50),
        _satir("P3", "Sigorta", 20),
    ])
    return {"dizin": dizin, "yaml": _sirketler_yaml(tmp_path, "x", "y"),
            "out": dizin / "karsilastirma.xlsx", "tmp": tmp_path}


def _kos(ortam) -> Path:
    kod = birlestir.main(["--dizin", str(ortam["dizin"]),
                          "--sirketler", str(ortam["yaml"]),
                          "--out", str(ortam["out"])])
    assert kod == 0
    return ortam["out"]


VERI_BASI = 3           # 1: sirket adlari, 2: alan adlari, 3+: veri


# --------------------------------------------------------------------------
# Birlestirme
# --------------------------------------------------------------------------

def test_genis_tablo_kurulur(ortam, capsys):
    ws = load_workbook(_kos(ortam)).active
    capsys.readouterr()

    # capa blogu 3 + iki sirket blogu 4'er = 11 sutun
    assert ws.max_column == 11
    assert ws.max_row == VERI_BASI + 2      # 3 capa urunu
    assert ws.cell(2, 1).value == "çapa ürün adı"
    # P1 satiri: iki sirketin DE kendi sonucu (kopya degil, farkli koşular)
    assert ws.cell(3, 1).value == "Topraklı Priz"
    assert ws.cell(3, 4).value == "Toprakli Priz X"
    assert ws.cell(3, 8).value == "Toprakli Priz Y"
    assert ws.cell(3, 5).value == 90 and ws.cell(3, 9).value == 80


def test_sirket_adi_ust_baslikta(ortam, capsys):
    ws = load_workbook(_kos(ortam)).active
    capsys.readouterr()

    assert ws.cell(1, 4).value == "X A.Ş."
    assert ws.cell(1, 8).value == "Y A.Ş."
    assert "Ana Şirket" in str(ws.cell(1, 1).value)


def test_hicbir_yerde_eslesmeyen_urun_yine_yazilir(ortam, capsys):
    """Bos satir "bu sirketlerde karsiligi yok" bilgisidir, gizlenmez."""
    ws = load_workbook(_kos(ortam)).active
    capsys.readouterr()

    satir = VERI_BASI + 2                   # P3
    assert ws.cell(satir, 2).value == "P3"
    assert not ws.cell(satir, 4).value and not ws.cell(satir, 8).value


def test_en_dusuk_yuksek_guvenli_fiyat_kalin(ortam, capsys):
    ws = load_workbook(_kos(ortam)).active
    capsys.readouterr()

    # P1: x=90 (yuksek), y=80 (yuksek) -> 80 kalin, 90 degil
    assert ws.cell(3, 9).font.bold
    assert not ws.cell(3, 5).font.bold


def test_orta_guvenli_fiyat_en_ucuz_olsa_da_kalin_degil(tmp_path, capsys):
    """Insan onaylamadan "en ucuz bu" denmez: sadece yuksekler yarisir."""
    dizin = tmp_path / "output"
    _sirket_ciktisi(dizin, "x", [
        _satir("P1", "Priz", 100, "Priz X", 90, "yuksek", YESIL)])
    _sirket_ciktisi(dizin, "y", [
        _satir("P1", "Priz", 100, "Priz Y", 10, "orta", SARI)])
    ortam = {"dizin": dizin, "yaml": _sirketler_yaml(tmp_path, "x", "y"),
             "out": dizin / "karsilastirma.xlsx"}

    ws = load_workbook(_kos(ortam)).active
    capsys.readouterr()

    assert ws.cell(3, 5).font.bold, "tek yuksek guvenli fiyat: 90"
    assert not ws.cell(3, 9).font.bold, "10 daha ucuz ama guveni orta"


def test_her_blok_kendi_guvenine_gore_boyanir(ortam, capsys):
    ws = load_workbook(_kos(ortam)).active
    capsys.readouterr()

    yesil = birlestir.DOLGULAR[YESIL].fgColor.rgb
    sari = birlestir.DOLGULAR[SARI].fgColor.rgb
    p2 = VERI_BASI + 1
    assert ws.cell(p2, 4).fill.fgColor.rgb == sari       # x: orta
    assert ws.cell(3, 4).fill.fgColor.rgb == yesil       # x: yuksek
    # y'de P2 eslesmedi; "eşleşme yok" hucresi kirmiziya boyanir
    kirmizi = birlestir.DOLGULAR[KIRMIZI].fgColor.rgb
    assert ws.cell(p2, 8).fill.fgColor.rgb == kirmizi


def test_sutun_sirasi_sirketler_yamldan_gelir(ortam, capsys):
    """Dosya adi alfabetik degil, tanim sirasi gecerli."""
    icerik = ortam["yaml"].read_text(encoding="utf-8")
    # y'yi one al
    blok_x = '  - kod: x\n    ad: "X A.Ş."\n    dosya: "x.xlsx"\n'
    blok_y = '  - kod: y\n    ad: "Y A.Ş."\n    dosya: "y.xlsx"\n'
    ortam["yaml"].write_text(
        icerik.replace(blok_x + blok_y, blok_y + blok_x), encoding="utf-8")

    ws = load_workbook(_kos(ortam)).active
    capsys.readouterr()

    assert ws.cell(1, 4).value == "Y A.Ş."
    assert ws.cell(1, 8).value == "X A.Ş."


def test_eksik_sirket_ciktisi_atlanir_ve_raporlanir(ortam, capsys):
    (ortam["dizin"] / "y.xlsx").unlink()

    _kos(ortam)
    cikti = capsys.readouterr().out

    assert "y: cikti dosyasi yok" in cikti
    ws = load_workbook(ortam["out"]).active
    assert ws.max_column == 7, "tek sirket blogu kalmali"


def test_tanimsiz_dosya_dusurulmez(ortam, capsys):
    """sirketler.yaml'da olmayan cikti sessizce yutulmaz, adiyla eklenir."""
    _sirket_ciktisi(ortam["dizin"], "surpriz",
                    [_satir("P1", "Topraklı Priz", 100, "S", 70,
                            "yuksek", YESIL)])

    _kos(ortam)
    cikti = capsys.readouterr().out

    assert "surpriz" in cikti and "tanimli degil" in cikti
    ws = load_workbook(ortam["out"]).active
    assert ws.max_column == 15                  # 3 + 3 sirket * 4


def test_ayni_kod_ve_ad_katlanir_farkli_ad_katlanmaz(tmp_path, capsys):
    """Anahtar kod+AD: ayni kod farkli adla iki urun olabilir (olculdu:
    150 gold kodundan 151 satir dondu)."""
    dizin = tmp_path / "output"
    _sirket_ciktisi(dizin, "x", [
        _satir("P1", "Priz", 100, "PX", 90, "yuksek", YESIL),
        _satir("P1", "Priz", 100, "PX", 90, "yuksek", YESIL),   # ayni: katlanir
        _satir("P1", "Priz Beyaz", 100, "PXB", 95, "orta", SARI),  # farkli ad
    ])
    ortam = {"dizin": dizin, "yaml": _sirketler_yaml(tmp_path, "x"),
             "out": dizin / "karsilastirma.xlsx"}

    ws = load_workbook(_kos(ortam)).active
    cikti = capsys.readouterr().out

    assert ws.max_row == VERI_BASI + 1, "P1/Priz + P1/Priz Beyaz = 2 satir"
    assert "1 tekrar eden satir katlandi" in cikti


def test_karsilastirma_xlsx_kaynak_olarak_okunmaz(ortam, capsys):
    """Ikinci calistirmada kendi ciktisini girdi sanmamali."""
    _kos(ortam)
    capsys.readouterr()

    ws = load_workbook(_kos(ortam)).active      # ikinci kez
    capsys.readouterr()

    assert ws.max_column == 11, "sutun sayisi ikinci kosuda artmamali"


def test_yanlis_dosya_yuksek_sesle_reddedilir(ortam, capsys):
    from openpyxl import Workbook

    wb = Workbook()
    wb.active.append(["alakasiz", "sutunlar"])
    wb.save(ortam["dizin"] / "x.xlsx")          # x'in ustune boz

    with pytest.raises(SystemExit) as hata:
        _kos(ortam)
    assert "beklenen sutunlar yok" in str(hata.value)


def test_bos_dizin_yuksek_sesle(tmp_path):
    dizin = tmp_path / "output"
    dizin.mkdir()

    with pytest.raises(SystemExit) as hata:
        birlestir.main(["--dizin", str(dizin),
                        "--sirketler", str(tmp_path / "yok.yaml"),
                        "--out", str(dizin / "k.xlsx")])
    assert "karsilastir.py" in str(hata.value), "cozum soylenmeli"


def test_fiyatsiz_hucre_sifir_gibi_davranmaz(tmp_path, capsys):
    """Fiyati bos olan yuksek guvenli satir "en ucuz" secilemez."""
    dizin = tmp_path / "output"
    _sirket_ciktisi(dizin, "x", [
        _satir("P1", "Priz", 100, "PX", None, "yuksek", YESIL)])
    _sirket_ciktisi(dizin, "y", [
        _satir("P1", "Priz", 100, "PY", 90, "yuksek", YESIL)])
    ortam = {"dizin": dizin, "yaml": _sirketler_yaml(tmp_path, "x", "y"),
             "out": dizin / "karsilastirma.xlsx"}

    ws = load_workbook(_kos(ortam)).active
    capsys.readouterr()

    assert ws.cell(3, 9).font.bold, "tek fiyatli yuksek: 90"
    assert not ws.cell(3, 5).font.bold
