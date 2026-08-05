# -*- coding: utf-8 -*-
"""src/normalize.py testleri."""

from __future__ import annotations

import re

import pytest

from src.config import bolum, load_config
from src.normalize import (
    NormalizeSonucu,
    Sozlukler,
    expand_abbrev,
    fix_typos,
    norm,
    normalize,
    normalize_hepsi,
)


# ---------------------------------------------------------------------------
# norm() - Turkce tuzaklari
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ham, beklenen", [
    # CLAUDE.md'de acikca anilan iki tuzak:
    ("IŞIK", "isik"),           # Python'un .lower()'i "ışik" uretirdi
    ("İ", "i"),                 # "İ".lower() iki kod noktasi dondurur
    # Turkce harflerin tamami
    ("ıİşŞğĞüÜöÖçÇ", "iissgguuoocc"),
    ("İkili Data Prizi", "ikili data prizi"),
    ("Işıklı Light Anahtar", "isikli light anahtar"),
    ("ÇOCUK KORUMALI", "cocuk korumali"),
    ("Permütatör", "permutator"),
])
def test_norm_turkce_harfler(ham, beklenen):
    assert norm(ham) == beklenen


def test_norm_lower_bozuklugunu_gerceklestirmiyor():
    """Python'un .lower()'inin Turkce'de neden kullanilamadigini kilitler.

    Not: CLAUDE.md bu ornegi "IŞIK".lower() -> "ışik" diye anlatiyor; gercek
    cikti "işik". Yani hata yonu farkli ama sonuc ayni: .lower() Turkce'yi
    bilmiyor. Dogrusu "ışık" olurdu (noktasiz i), Python noktali "i" uretiyor.
    """
    assert "IŞIK".lower() == "işik"           # Python'un gercek davranisi
    assert "IŞIK".lower() != "ışık"           # Turkce'de dogrusu bu olurdu
    assert norm("IŞIK") == "isik"             # bizim istedigimiz: tek uzay

    # "İ".lower() -> "i" + U+0307 (birlesik nokta), iki kod noktasi.
    assert len("İ".lower()) == 2
    assert norm("İ") == "i"
    # Bu yuzden "İkili" ile "ikili" duz .lower() ile ayni metne inmiyor:
    assert "İkili".lower() != "ikili"
    assert norm("İkili") == norm("ikili") == "ikili"


@pytest.mark.parametrize("ham, beklenen", [
    ("Anahtar (klipsli), Fildişi Beyazı", "anahtar klipsli fildisi beyazi"),
    ("Data + Nümeris Telefon Prizi [RJ45 Cat6 + Cat3]",
     "data numeris telefon prizi rj45 cat6 cat3"),
    ("19” 1U 6 Şebeke", "19 1u 6 sebeke"),          # tipografik tirnak
    ("Ø25mm", "25mm"),                              # Ø aksan degil, atilir
    ("[45°]", "45"),
    ("  fazla   bosluk  ", "fazla bosluk"),
    ("UPS’li", "ups li"),                           # tipografik kesme
])
def test_norm_noktalama_ve_bosluk(ham, beklenen):
    assert norm(ham) == beklenen


@pytest.mark.parametrize("ham", ["", None, "   ", "!!!", "---"])
def test_norm_bos_girdiler(ham):
    assert norm(ham) == ""


def test_norm_sayi_ve_none_kabul_eder():
    """Excel hucresi str olmayabilir; norm patlamamali."""
    assert norm(148) == "148"
    assert norm(2.24) == "2 24"
    assert norm(None) == ""


def test_norm_idempotent():
    """norm(norm(x)) == norm(x) - boru hattinda iki kez cagrilirsa bozulmasin."""
    ornekler = [
        "45x22,5 mm Çiftli USB Şarj Adaptörü (A/A) (2.1 A)",
        "İkili Nümeris Telefon Prizi [RJ11+RJ11]",
        "19” 2U 12 Şeb. Prizli Şok Korumalı W Oto. Priz Blğ. + 1,5 m Kab.",
    ]
    for s in ornekler:
        assert norm(norm(s)) == norm(s)


# ---------------------------------------------------------------------------
# norm()'un BILINEN sinirlamasi - attributes.py bu ciktiya bakmamali
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ham, bozulan_sayilar", [
    ("2,5x100 mm. Plastik Kablo Bağı", ["2", "5", "100"]),   # 2.5 ve 100 olmali
    ("1,5 m Kablolu", ["1", "5"]),                            # 1.5 olmali
    ("45x22,5 mm Boş Kapak", ["45", "22", "5"]),              # 45 ve 22.5 olmali
    ("(2.1 A)", ["2", "1"]),                                  # 2.1 olmali
])
def test_norm_ondalik_ayiraci_yok_ediyor(ham, bozulan_sayilar):
    """norm() ondalik ayracini siliyor; bu BEKLENEN ama TEHLIKELI davranis.

    Veto kurallari (sayi + birim) bu ciktiya bakarsa yanlis calisir:
    "1,5 m" -> {1, 5} olur ve "1 m"/"5 m" ile karisir. attributes.py
    niteliklerini HAM metinden cikarmali. Bu test o sozlesmeyi kilitler:
    davranis degisirse burasi kirilir ve karar yeniden verilir.
    """
    assert re.findall(r"\d+", norm(ham)) == bozulan_sayilar


# ---------------------------------------------------------------------------
# Sozlukler
# ---------------------------------------------------------------------------

def test_sozlukler_anahtar_ve_degeri_normalize_eder():
    sz = Sozlukler.from_config({
        "kisaltmalar": {"Şbk": "Şebeke", "Blğ.": "Bloğu"},
        "yazim_hatalari": {"lnox": "Inox"},
    })
    assert sz.kisaltmalar == {"sbk": "sebeke", "blg": "blogu"}
    assert sz.yazim_hatalari == {"lnox": "inox"}


def test_sozlukler_olu_girdileri_atar():
    """Normalize edilince anahtari = degeri olan satir hicbir sey yapmaz."""
    sz = Sozlukler.from_config({
        "yazim_hatalari": {
            "Çoçuk": "Çocuk",      # norm sonrasi ikisi de "cocuk" -> atilir
            "lnox": "Inox",        # gercek duzeltme -> kalir
        },
        "kisaltmalar": {"!!": "Bir Sey"},   # bos anahtar -> atilir
    })
    assert sz.yazim_hatalari == {"lnox": "inox"}
    assert sz.kisaltmalar == {}


def test_sozlukler_bos_config():
    sz = Sozlukler.from_config(None)
    assert sz.kisaltmalar == {}
    assert sz.yazim_hatalari == {}
    assert normalize("Anahtar", sz).metin == "anahtar"


# ---------------------------------------------------------------------------
# expand_abbrev
# ---------------------------------------------------------------------------

@pytest.fixture
def sozlukler() -> Sozlukler:
    return Sozlukler.from_config({
        "kisaltmalar": {
            "Şbk": "Şebeke", "Şeb.": "Şebeke", "Blğ.": "Bloğu",
            "Kab.": "Kablolu", "Oto.": "Otomatlı", "Anah.": "Anahtarlı",
            "Tel.": "Telefon", "Ara S.": "Ara Sahalı",
        },
        "yazim_hatalari": {"lnox": "Inox"},
    })


def test_expand_abbrev_gercek_veri(sozlukler):
    """Ayni dosyada gecen iki yazim ayni metne inmeli."""
    kisa = normalize(
        "19” 1U 5 Şeb. Prizli Şok Korumalı W Oto. Priz Blğ. + 1,5 m Kab.",
        sozlukler).metin
    assert "sebeke" in kisa and "otomatli" in kisa
    assert "blogu" in kisa and "kablolu" in kisa
    # Kisaltilmamis yazimla ayni token kumesine dusmeli
    uzun = normalize(
        "19” 1U 5 Şebeke Prizli Şok Korumalı W Otomatlı Priz Bloğu + 1,5 m Kablolu",
        sozlukler).metin
    assert set(kisa.split()) == set(uzun.split())


def test_expand_abbrev_token_sinirinda_calisir(sozlukler):
    """'Şbk' acilirken 'Şbkxyz' gibi bir token bozulmamali."""
    assert expand_abbrev("sbkxyz sbk", sozlukler) == "sbkxyz sebeke"


def test_expand_abbrev_cok_kelimeli_deger(sozlukler):
    assert expand_abbrev("ara s bobini", sozlukler) == "ara s bobini"
    # "ara s." tek token'a inmiyor (norm bosluga ceviriyor); cok kelimeli
    # anahtarlar desteklenmez - bu bilincli sinir.


def test_expand_abbrev_bos_sozluk():
    assert expand_abbrev("sbk", Sozlukler()) == "sbk"


# ---------------------------------------------------------------------------
# fix_typos
# ---------------------------------------------------------------------------

def test_fix_typos_duzeltmeyi_raporlar(sozlukler):
    """Sessiz duzeltme yok: uygulanan duzeltme geri donmeli."""
    metin, duzeltmeler = fix_typos(norm("Priz Bloğu [lnox]"), sozlukler)
    assert "inox" in metin
    assert duzeltmeler == ["lnox -> inox"]


def test_fix_typos_dogru_yazimi_bozmaz(sozlukler):
    metin, duzeltmeler = fix_typos(norm("Priz Bloğu [Inox]"), sozlukler)
    assert "inox" in metin
    assert duzeltmeler == []


def test_lnox_ve_inox_norm_ile_ayrilmaz_kalir():
    """Typo sozlugunun neden gerektigini kilitler: norm() bu farki cozmez."""
    assert norm("lnox") != norm("Inox")


# ---------------------------------------------------------------------------
# normalize() - tam boru hatti
# ---------------------------------------------------------------------------

def test_normalize_sonucu_tipi(sozlukler):
    s = normalize("Anahtar", sozlukler)
    assert isinstance(s, NormalizeSonucu)
    assert s.metin == "anahtar"
    assert s.duzeltmeler == ()
    assert s.acilan_kisaltmalar == ()


def test_normalize_typo_ve_kisaltmayi_birlikte_uygular(sozlukler):
    s = normalize("Şbk Prizli Blğ. [lnox]", sozlukler)
    assert s.metin == "sebeke prizli blogu inox"
    assert s.duzeltmeler == ("lnox -> inox",)
    assert set(s.acilan_kisaltmalar) == {"sbk -> sebeke", "blg -> blogu"}


def test_normalize_sira_typo_sonra_kisaltma():
    """Yazim hatasi bir kisaltmanin kendisindeyse yine de acilmali."""
    sz = Sozlukler.from_config({
        "yazim_hatalari": {"Sbq": "Şbk"},
        "kisaltmalar": {"Şbk": "Şebeke"},
    })
    s = normalize("Sbq Prizli", sz)
    assert s.metin == "sebeke prizli"
    assert s.duzeltmeler == ("sbq -> sbk",)


def test_normalize_hepsi(sozlukler):
    sonuclar = normalize_hepsi(["Şbk", "lnox", None], sozlukler)
    assert [s.metin for s in sonuclar] == ["sebeke", "inox", ""]


# ---------------------------------------------------------------------------
# Gercek config.yaml ile
# ---------------------------------------------------------------------------

def test_gercek_config_yuklenebiliyor():
    sz = Sozlukler.from_config(bolum(load_config(), "normalizasyon"))
    # Olculen tutarsizliklarin en az bunlari cozulmus olmali
    assert sz.kisaltmalar.get("sbk") == "sebeke"
    assert sz.kisaltmalar.get("seb") == "sebeke"
    assert sz.yazim_hatalari.get("lnox") == "inox"


def test_gercek_config_ile_iki_yazim_ayni_token_kumesine_iner():
    sz = Sozlukler.from_config(bolum(load_config(), "normalizasyon"))
    a = normalize("19” 2U 12 Şeb. Prizli W Oto. Priz Blğ. + 1,5 m Kab.", sz)
    b = normalize("19” 2U 12 Şebeke Prizli W Otomatlı Priz Bloğu + 1,5 m Kablolu", sz)
    assert set(a.metin.split()) == set(b.metin.split())
