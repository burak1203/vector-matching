# -*- coding: utf-8 -*-
"""src/io_excel.py testleri."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook

from src.config import bolum, load_config
from src.io_excel import (
    ColumnMapping,
    Issue,
    KaynakDosyaHatasi,
    KolonAyarlari,
    RawRow,
    detect_columns,
    parse_price,
    read_price_list,
    sorun_ozeti,
)
from tests.conftest import A_XLSX, B_CSV, gercek_a, gercek_b


# ---------------------------------------------------------------------------
# parse_price
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ham, beklenen", [
    # xlsx'ten gelen sayisal degerler
    (148, "148.00"),
    (131.8, "131.80"),
    (Decimal("42"), "42.00"),
    # Excel float artigi - CLAUDE.md'de anilan gercek deger
    (2.2400000000000002, "2.24"),
    (0.36, "0.36"),
    # csv'den gelen metinler (nokta ondalik)
    ("131.80", "131.80"),
    ("2995.00", "2995.00"),
    # Turkce yazim: binlik nokta, ondalik virgul
    ("1.465,50", "1465.50"),
    ("17.012,00", "17012.00"),
    ("131,80", "131.80"),
    ("207.440,00", "207440.00"),
    # birim ve bosluk temizligi
    ("1.234,50 TL", "1234.50"),
    ("  99,90  ", "99.90"),
    # sadece binlik ayraci
    ("1.234", "1234.00"),
    ("1.234.567", "1234567.00"),
    # negatif
    ("-12,50", "-12.50"),
])
def test_parse_price_bicimler(ham, beklenen):
    assert parse_price(ham) == Decimal(beklenen)


@pytest.mark.parametrize("ham", [None, "", "   ", "-", "fiyat yok", "abc", True, False])
def test_parse_price_cozulemeyenler(ham):
    assert parse_price(ham) is None


def test_parse_price_ayrac_belirsizligi():
    """Hem '.' hem ',' varsa sagdaki ondalik ayracidir."""
    assert parse_price("1.234,56") == Decimal("1234.56")   # tr
    assert parse_price("1,234.56") == Decimal("1234.56")   # en
    # Tek nokta: 3 haneli grup binliktir, degilse ondalik
    assert parse_price("1.234") == Decimal("1234.00")
    assert parse_price("1.23") == Decimal("1.23")
    assert parse_price("12.5") == Decimal("12.50")


def test_parse_price_yuvarlama_half_up():
    """Virgullu yazim tek anlamlidir; yuvarlama HALF_UP."""
    assert parse_price("1,004") == Decimal("1.00")
    assert parse_price("1,005") == Decimal("1.01")     # yukari
    assert parse_price("2,675") == Decimal("2.68")


def test_parse_price_float_ikili_gosterim_tuzagina_dusmez():
    """float once str()'e ceviriliyor; Decimal(float) ikili artigi getirirdi.

    Decimal(1.005)      -> 1.00499999999999989...  -> asagi yuvarlanirdi
    Decimal(str(1.005)) -> 1.005                   -> kullanicinin gordugu sayi
    """
    assert Decimal(1.005) < Decimal("1.005")           # ikili gosterim tuzagi
    assert parse_price(1.005) == Decimal("1.01")
    # Gercek veriden: A listesinde bu deger boyle duruyordu
    assert parse_price(2.2400000000000002) == Decimal("2.24")


def test_parse_price_uc_haneli_nokta_binlik_sayilir():
    """'1.005' iki turlu okunabilir; Turkce fiyat listesinde binliktir.

    Bu bilincli bir karar: "1.005" bir fiyat listesinde 1005 TL demektir,
    1.005 TL degil. Ayni belirsizlik "1.23" icin YOK (2 hane -> ondalik).
    Karar degisirse bu test kirilir.
    """
    assert parse_price("1.005") == Decimal("1005.00")
    assert parse_price("1.004") == Decimal("1004.00")
    assert parse_price("1.234") == Decimal("1234.00")
    # 3 haneli olmayan gruplar ondalik sayilir
    assert parse_price("1.23") == Decimal("1.23")
    assert parse_price("1.2") == Decimal("1.20")
    # Virgul varsa belirsizlik yok
    assert parse_price("1,005") == Decimal("1.01")


# ---------------------------------------------------------------------------
# detect_columns
# ---------------------------------------------------------------------------

@pytest.fixture
def ayarlar() -> KolonAyarlari:
    return KolonAyarlari.from_config(bolum(load_config(), "kolonlar"))


def test_detect_columns_a_listesi(ayarlar):
    """A sirketinin xlsx basligi; fiyat sutunu donemle degisiyor."""
    basliklar = [
        "ÜRÜN GRUBU ADI", "ÜRETİM KODU", "ÜRÜN KODU", "ADET BARKODU",
        "POŞET BARKODU", "KUTU BARKODU", "KOLİ BARKODU", "ÜRÜN ADI",
        "POŞET ADET", "KUTU ADET", "KOLİ ADET", "2026-1 LİSTE FİYATI",
    ]
    m = detect_columns(basliklar, ayarlar)
    assert m.alanlar["urun_adi"] == 7
    assert m.alanlar["fiyat"] == 11
    assert m.fiyat_donem == "2026-1"
    assert m.eslesmeyen == ()
    assert m.eslesen_sayisi == 12


def test_detect_columns_fiyat_donemi_degisince(ayarlar):
    """Sabit isimle sutun okunmuyor: sonraki donem de bulunmali."""
    for baslik, donem in [("2026-2 LİSTE FİYATI", "2026-2"),
                          ("2027-1 LİSTE FİYATI", "2027-1"),
                          ("2030-12 LİSTE FİYATI", "2030-12")]:
        m = detect_columns(["ÜRÜN ADI", baslik], ayarlar)
        assert m.alanlar.get("fiyat") == 1, baslik
        assert m.fiyat_donem == donem


def test_detect_columns_b_listesi(ayarlar):
    """B sirketinin csv basligi - tamamen farkli sutun adlari."""
    basliklar = ["grup", "referans_no", "referans_sablon", "urun_adi", "renk",
                 "koli_adet", "kutu_adet", "fiyat", "seri", "bolum", "sayfa",
                 "ek_alanlar"]
    m = detect_columns(basliklar, ayarlar)
    assert m.alanlar["urun_adi"] == 3
    assert m.alanlar["fiyat"] == 7
    assert m.alanlar["urun_kodu"] == 1
    assert m.alanlar["referans_sablon"] == 2
    assert m.alanlar["renk"] == 4
    assert m.eslesmeyen == ()


def test_detect_columns_buyuk_kucuk_ve_bosluk_farki_onemsiz(ayarlar):
    m = detect_columns(["  ürün   adı ", "FIYAT"], ayarlar)
    assert m.alanlar["urun_adi"] == 0
    assert m.alanlar["fiyat"] == 1


def test_detect_columns_bilinmeyen_sutun_raporlanir(ayarlar):
    m = detect_columns(["ÜRÜN ADI", "fiyat", "KDV ORANI"], ayarlar)
    assert m.eslesmeyen == ("KDV ORANI",)


def test_detect_columns_ayni_alana_iki_sutun(ayarlar):
    """Ilki gecerli, ikincisi eslesmeyen olarak raporlanir - sessizce ezilmez."""
    m = detect_columns(["ÜRÜN ADI", "ürün adı", "fiyat"], ayarlar)
    assert m.alanlar["urun_adi"] == 0
    assert "ürün adı" in m.eslesmeyen


def test_detect_columns_bos_basliklar(ayarlar):
    m = detect_columns(["ÜRÜN ADI", None, "", "fiyat"], ayarlar)
    assert m.alanlar == {"urun_adi": 0, "fiyat": 3}


# ---------------------------------------------------------------------------
# xlsx okuma
# ---------------------------------------------------------------------------

def _xlsx_yaz(yol: Path, satirlar: list[list]) -> Path:
    kitap = Workbook()
    sayfa = kitap.active
    for satir in satirlar:
        sayfa.append(satir)
    kitap.save(yol)
    return yol


def test_read_xlsx_temel(tmp_path, ayarlar):
    yol = _xlsx_yaz(tmp_path / "liste.xlsx", [
        ["ÜRÜN GRUBU ADI", "ÜRÜN KODU", "ÜRÜN ADI", "KUTU ADET", "2026-1 LİSTE FİYATI"],
        ["MULTİMA BEYAZ", "92-51-01", "Anahtar", 12, 148],
        ["MULTİMA BEYAZ", "92-51-33", "Üçlü Anahtar", 12, 243],
    ])
    satirlar, sorunlar = read_price_list(yol, ayarlar)

    assert len(satirlar) == 2
    assert satirlar[0].get("urun_adi") == "Anahtar"
    assert satirlar[0].fiyat == Decimal("148.00")
    assert satirlar[0].satir_no == 2
    assert satirlar[1].get("urun_grubu") == "MULTİMA BEYAZ"
    assert sorunlar == []


def test_read_xlsx_baslik_ilk_satirda_degil(tmp_path, ayarlar):
    """Ustte baslik/logo bloklari olabilir; sabit 'satir 0' varsayimi yok."""
    yol = _xlsx_yaz(tmp_path / "liste.xlsx", [
        ["FİRMA A.Ş.", None, None],
        ["2026 Yılı Fiyat Listesi", None, None],
        [None, None, None],
        ["ÜRÜN KODU", "ÜRÜN ADI", "2026-1 LİSTE FİYATI"],
        ["92-51-01", "Anahtar", 148],
    ])
    satirlar, _ = read_price_list(yol, ayarlar)
    assert len(satirlar) == 1
    assert satirlar[0].get("urun_adi") == "Anahtar"
    assert satirlar[0].satir_no == 5


def test_read_xlsx_bos_hucre_hata_degil(tmp_path, ayarlar):
    """CLAUDE.md: bos hucre normaldir."""
    yol = _xlsx_yaz(tmp_path / "liste.xlsx", [
        ["ÜRÜN KODU", "POŞET BARKODU", "ÜRÜN ADI", "2026-1 LİSTE FİYATI"],
        ["92-51-01", None, "Anahtar", 148],
    ])
    satirlar, sorunlar = read_price_list(yol, ayarlar)
    assert satirlar[0].get("poset_barkodu") == ""
    assert [s for s in sorunlar if s.seviye == "hata"] == []


def test_read_xlsx_bozuk_satir_dusurulmez(tmp_path, ayarlar):
    """CLAUDE.md: bozuk satir dusurulmez, gerekcesiyle raporlanir."""
    yol = _xlsx_yaz(tmp_path / "liste.xlsx", [
        ["ÜRÜN KODU", "ÜRÜN ADI", "2026-1 LİSTE FİYATI"],
        ["92-51-01", "Anahtar", 148],
        ["92-51-02", "Komütatör", "fiyat sorulacak"],   # cozulemez fiyat
        ["92-51-03", None, 197],                        # urun adi bos
    ])
    satirlar, sorunlar = read_price_list(yol, ayarlar)

    assert len(satirlar) == 3                    # hicbiri dusurulmedi
    assert satirlar[1].fiyat is None
    assert satirlar[1].get("urun_adi") == "Komütatör"
    assert satirlar[2].fiyat == Decimal("197.00")

    sebepler = [s.sebep for s in sorunlar]
    assert any("fiyat cozulemedi" in s for s in sebepler)
    assert any("urun adi bos" in s for s in sebepler)
    assert all(s.satir_no in (3, 4) for s in sorunlar)


def test_read_xlsx_tamamen_bos_satir_atlanir(tmp_path, ayarlar):
    yol = _xlsx_yaz(tmp_path / "liste.xlsx", [
        ["ÜRÜN KODU", "ÜRÜN ADI", "2026-1 LİSTE FİYATI"],
        ["92-51-01", "Anahtar", 148],
        [None, None, None],
        ["92-51-02", "Vavien", 219],
    ])
    satirlar, sorunlar = read_price_list(yol, ayarlar)
    assert len(satirlar) == 2
    assert [s.satir_no for s in satirlar] == [2, 4]
    assert sorunlar == []


def test_read_xlsx_barkod_ondalik_olmaz(tmp_path, ayarlar):
    """openpyxl sayisal hucreyi float dondurebiliyor; barkod bozulmamali."""
    yol = _xlsx_yaz(tmp_path / "liste.xlsx", [
        ["ADET BARKODU", "ÜRÜN ADI", "2026-1 LİSTE FİYATI"],
        [8680304809671, "Anahtar", 148],
    ])
    satirlar, _ = read_price_list(yol, ayarlar)
    assert satirlar[0].get("adet_barkodu") == "8680304809671"


def test_read_xlsx_bosluk_kirpilir(tmp_path, ayarlar):
    """A listesinde sonda bosluklu kodlar var: 'M55 000 13 16 '."""
    yol = _xlsx_yaz(tmp_path / "liste.xlsx", [
        ["ÜRETİM KODU", "ÜRÜN ADI", "2026-1 LİSTE FİYATI"],
        ["M55 000 13 16 ", "  3x16 A Düz Fiş ", 148],
    ])
    satirlar, _ = read_price_list(yol, ayarlar)
    assert satirlar[0].get("uretim_kodu") == "M55 000 13 16"
    assert satirlar[0].get("urun_adi") == "3x16 A Düz Fiş"


# ---------------------------------------------------------------------------
# csv okuma
# ---------------------------------------------------------------------------

def test_read_csv_noktali_virgul(tmp_path, ayarlar):
    yol = tmp_path / "liste.csv"
    yol.write_text(
        "grup;referans_no;urun_adi;renk;koli_adet;kutu_adet;fiyat\n"
        "Anahtar Grubu;01569300-250101;Anahtar (klipsli);Fildişi Beyazı;120;12;131.80\n",
        encoding="utf-8-sig")
    satirlar, sorunlar = read_price_list(yol, ayarlar)
    assert len(satirlar) == 1
    assert satirlar[0].get("urun_adi") == "Anahtar (klipsli)"
    assert satirlar[0].get("renk") == "Fildişi Beyazı"
    assert satirlar[0].fiyat == Decimal("131.80")
    assert sorunlar == []


def test_read_csv_virgul_ayracli(tmp_path, ayarlar):
    yol = tmp_path / "liste.csv"
    yol.write_text(
        "urun_adi,koli_adet,fiyat\n"
        "Anahtar,120,131.80\n",
        encoding="utf-8")
    satirlar, _ = read_price_list(yol, ayarlar)
    assert satirlar[0].get("urun_adi") == "Anahtar"
    assert satirlar[0].fiyat == Decimal("131.80")


def test_read_csv_bom_ile_ilk_baslik_bozulmaz(tmp_path, ayarlar):
    """utf-8-sig BOM ilk basligin onune yapisirsa 'urun_adi' eslesmezdi."""
    yol = tmp_path / "liste.csv"
    yol.write_text("urun_adi;renk;fiyat\nAnahtar;Beyaz;131,80\n", encoding="utf-8-sig")
    satirlar, _ = read_price_list(yol, ayarlar)
    assert satirlar[0].get("urun_adi") == "Anahtar"
    assert satirlar[0].fiyat == Decimal("131.80")


def test_az_sutunlu_dosya_esigi_gecemez(tmp_path, ayarlar):
    """en_az_eslesen_sutun=3 iken 2 sutunlu dosya kabul edilmez.

    Bu bilincli: esik, veri satirinin yanlislikla baslik secilmesini engelliyor.
    Gercekten 2 sutunlu bir kaynak gelirse config'den esik dusurulur - hata
    mesaji bu yolu gosteriyor.
    """
    yol = tmp_path / "liste.csv"
    yol.write_text("urun_adi;fiyat\nAnahtar;131,80\n", encoding="utf-8")
    with pytest.raises(KaynakDosyaHatasi, match="en_az_eslesen_sutun"):
        read_price_list(yol, ayarlar)


def test_az_sutunlu_dosya_esik_dusurulunce_okunur(tmp_path, ayarlar):
    from dataclasses import replace
    yol = tmp_path / "liste.csv"
    yol.write_text("urun_adi;fiyat\nAnahtar;131,80\n", encoding="utf-8")
    satirlar, _ = read_price_list(yol, replace(ayarlar, en_az_eslesen_sutun=2))
    assert satirlar[0].get("urun_adi") == "Anahtar"


# ---------------------------------------------------------------------------
# Hata durumlari - sessizce bos liste donmez
# ---------------------------------------------------------------------------

def test_dosya_yoksa_hata(tmp_path, ayarlar):
    with pytest.raises(KaynakDosyaHatasi, match="bulunamadi"):
        read_price_list(tmp_path / "yok.xlsx", ayarlar)


def test_desteklenmeyen_uzanti(tmp_path, ayarlar):
    yol = tmp_path / "liste.pdf"
    yol.write_bytes(b"%PDF-1.4")
    with pytest.raises(KaynakDosyaHatasi, match="desteklenmeyen"):
        read_price_list(yol, ayarlar)


def test_baslik_bulunamazsa_hata_ve_yol_gosterir(tmp_path, ayarlar):
    """Sessizce bos donmek yerine ne yapilacagini soyleyen hata."""
    yol = tmp_path / "liste.csv"
    yol.write_text("alfa;beta;gama\n1;2;3\n", encoding="utf-8")
    with pytest.raises(KaynakDosyaHatasi) as e:
        read_price_list(yol, ayarlar)
    assert "baslik satiri bulunamadi" in str(e.value)
    assert "esanlamlilar" in str(e.value)      # cozum yolunu gosteriyor


def test_bos_csv(tmp_path, ayarlar):
    yol = tmp_path / "liste.csv"
    yol.write_text("", encoding="utf-8")
    with pytest.raises(KaynakDosyaHatasi, match="bos"):
        read_price_list(yol, ayarlar)


def test_zorunlu_alan_eksikse_raporlanir(tmp_path, ayarlar):
    """Fiyat sutunu olmayan dosya okunur ama 'hata' seviyesinde raporlanir."""
    yol = tmp_path / "liste.csv"
    yol.write_text("urun_adi;koli_adet;kutu_adet\nAnahtar;120;12\n", encoding="utf-8")
    satirlar, sorunlar = read_price_list(yol, ayarlar)
    assert len(satirlar) == 1
    assert satirlar[0].fiyat is None
    assert any("zorunlu alan bulunamadi: fiyat" in s.sebep for s in sorunlar)


def test_hazir_mapping_ile_baslik_tespiti_atlanir(tmp_path, ayarlar):
    """Ayni sirketin sonraki dosyasi icin onaylanmis esleme yeniden kullanilir."""
    yol = tmp_path / "liste.csv"
    yol.write_text("alfa;beta\nAnahtar;131,80\n", encoding="utf-8")
    mapping = ColumnMapping(
        alanlar={"urun_adi": 0, "fiyat": 1},
        baslik_satiri=0,
        ham_basliklar=("alfa", "beta"))
    satirlar, _ = read_price_list(yol, ayarlar, mapping=mapping)
    assert satirlar[0].get("urun_adi") == "Anahtar"
    assert satirlar[0].fiyat == Decimal("131.80")


def test_sorun_ozeti():
    sorunlar = [
        Issue("a.xlsx", 2, "hata", "fiyat cozulemedi: 'x'"),
        Issue("a.xlsx", 3, "hata", "fiyat cozulemedi: 'y'"),
        Issue("a.xlsx", 4, "hata", "urun adi bos"),
    ]
    assert sorun_ozeti(sorunlar) == {"fiyat cozulemedi": 2, "urun adi bos": 1}


# ---------------------------------------------------------------------------
# Gercek dosyalarla entegrasyon (dosya yoksa atlanir)
# ---------------------------------------------------------------------------

@gercek_a
def test_gercek_a_listesi(ayarlar):
    satirlar, sorunlar = read_price_list(A_XLSX, ayarlar)
    assert len(satirlar) == 1341
    assert [s for s in sorunlar if s.seviye == "hata"] == []
    assert all(s.fiyat is not None for s in satirlar)
    ilk = satirlar[0]
    assert ilk.get("urun_grubu") == "MULTİMA BEYAZ"
    assert ilk.get("urun_adi") == "Anahtar"
    assert ilk.fiyat == Decimal("148.00")
    # Excel float artigi temizlenmis olmali
    assert all(-s.fiyat.as_tuple().exponent <= 2 for s in satirlar)


@gercek_b
def test_gercek_b_listesi(ayarlar):
    satirlar, sorunlar = read_price_list(B_CSV, ayarlar)
    assert len(satirlar) > 4000
    assert all(s.fiyat is not None for s in satirlar)
    ilk = satirlar[0]
    assert ilk.get("urun_adi") == "Anahtar (klipsli)"
    assert ilk.get("renk") == "Fildişi Beyazı"
    assert ilk.fiyat == Decimal("131.80")
    # B'nin ekipman sayfalarinda urun adi gercekten yok; uydurulmuyor,
    # 'hata' olarak raporlaniyor.
    ozet = sorun_ozeti(sorunlar)
    assert ozet.get("urun adi bos", 0) > 0


@gercek_a
@gercek_b
def test_iki_liste_ayni_alan_adlarina_iniyor(ayarlar):
    """Kolon eslemesinin asil isi: iki farkli sema tek soz dagarcigina insin."""
    a, _ = read_price_list(A_XLSX, ayarlar)
    b, _ = read_price_list(B_CSV, ayarlar)
    ortak = {"urun_adi", "fiyat", "kutu_adet", "koli_adet"}
    assert ortak <= set(a[0].alanlar)
    assert ortak <= set(b[0].alanlar)
