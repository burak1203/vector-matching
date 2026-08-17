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
    # Ondalik artik korunuyor: 2.24 tek sayi olarak kalir, "2 24" olmaz.
    assert norm(2.24) == "2.24"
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

@pytest.mark.parametrize("ham, beklenen", [
    # Ondalik virgul -> nokta dönüşümü
    ("1,5 m", "1.5 m"),
    ("2,5x100 mm", "2.5x100 mm"),
    ("45x22,5 mm", "45x22.5 mm"),
    ("(2.1 A)", "2.1 a"),
    # Ayni canonical forma dusmeli
    ("1.5 m", "1.5 m"),
    ("2.5x100 mm", "2.5x100 mm"),
])
def test_norm_ondalik_ayiracini_standartlastirir(ham, beklenen):
    """norm() ondalik ayracini normalleştirir; oluşan sayılar teknik hesaplamalarda kullanılamaz.

    Bu normalizasyon yazım standardizasyonu için geçerli.
    Teknik nitelik çıkarımı (veto kuralları) HAM metinden yapılmalı.
    """
    assert norm(ham) == beklenen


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


def test_expand_abbrev_cok_kelimeli_anahtar(sozlukler):
    """Cok kelimeli phrase anahtarlari desteklenir ("ara s" -> "ara sahali")."""
    assert expand_abbrev("ara s bobini", sozlukler) == "ara sahali bobini"


def test_expand_abbrev_uzun_phrase_once(sozlukler):
    """Longest-match-first: uzun/spesifik phrase kisa olandan once eslesir."""
    sz = Sozlukler.from_config({
        "kisaltmalar": {
            "Işıklı Light Anahtar": "Işıklı Liht",
            "Light Anahtar": "Liht",
        },
    })
    assert expand_abbrev("isikli light anahtar", sz) == "isikli liht"
    assert expand_abbrev("light anahtar", sz) == "liht"


def test_expand_abbrev_tek_gecis(sozlukler):
    """Single-pass: bir replacement'in urettigi metin ayni turda tekrar maplenmez."""
    sz = Sozlukler.from_config({
        "kisaltmalar": {"A": "B", "B": "C"},
    })
    # "a" -> "b" olur; ayni gecişte "b" -> "c" zincirlenmez.
    assert expand_abbrev("a", sz) == "b"


@pytest.mark.parametrize("ham, beklenen_parca", [
    ("3 x 16 A Seyyar Priz", "3x16a uzatma prizi"),
    ("3x16 A Seyyar Priz", "3x16a uzatma prizi"),
    ("3x32 A Seyyar Priz", "3x32a uzatma prizi"),
])
def test_gercek_config_teknik_phrase_eslesir(ham, beklenen_parca):
    """Teknik-safe base norm sayesinde config phrase'i farkli yazimlari yakalar.

    Config key'i "3x16 A Seyyar Priz"; ham metin "3 x 16 A Seyyar Priz" yazilsa
    bile ikisi de "3x16a seyyar priz" formuna dusup mapping'e takilir.
    """
    sz = Sozlukler.from_config(bolum(load_config(), "normalizasyon"))
    assert normalize(ham, sz).metin == beklenen_parca


@pytest.mark.parametrize("ham, beklenen_token", [
    ("Anah.", "anahtarli"),
    ("Top.", "toprakli"),
    ("ÇK", "cocuk korumali"),
    ("Mt", "m"),
])
def test_gercek_config_kisaltmalar(ham, beklenen_token):
    """Gercek config'teki kisaltmalar aciliyor."""
    sz = Sozlukler.from_config(bolum(load_config(), "normalizasyon"))
    assert normalize(ham, sz).metin == beklenen_token


def test_gercek_config_kisaltmali_uzun_yazimla_bulusur():
    """Kisaltmali yazim acilinca acik yazima cok yaklasir.

    Tam esitlik BEKLENMEZ: mapping single-pass'tir. "Anah." -> "Anahtarlı"
    acildiktan sonra ortaya cikan "3 lu anahtarli toprakli priz" phrase'i AYNI
    gecişte "... Grup Priz" kuralina tekrar sokulmaz. Retrieval icin bu fark
    kabul edilebilir; zincirleme replacement bilincli olarak yasak.
    """
    sz = Sozlukler.from_config(bolum(load_config(), "normalizasyon"))
    kisa = set(normalize("3’lü Anah. Top. Priz ÇK", sz).metin.split())
    uzun = set(normalize("3’lü Anahtarlı Topraklı Priz Çocuk Korumalı", sz).metin.split())
    assert {"anahtarli", "toprakli", "cocuk", "korumali"} <= kisa
    # Kisaltmali yazimin tum token'lari acik yazimda da var; tek fark phrase
    # kuralinin uzun yazimda ekledigi "grup".
    assert kisa <= uzun
    assert uzun - kisa == {"grup"}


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


# ---------------------------------------------------------------------------
# Teknik format standartlastirmasi
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ham, beklenen", [
    # Amper yazimi: 3x16 A / 3 x 16 A / 3x16A ayni hale gelmeli
    ("3x16 A", "3x16a"),
    ("3 x 16 A", "3x16a"),
    ("3x16A", "3x16a"),
    ("3x32 A", "3x32a"),
    ("5x63 A", "5x63a"),
    # Kontrol: unvan uretmemeli (A harfi token olarak kalsin)
    ("Acil A", "acil a"),
])
def test_norm_amper_yazimini_standartlastirir(ham, beklenen):
    """Teknik amper yazimi standardizasyonu.

    Retrieval içinde bu benzerleri çıkarmak önemlidir:
    'Seyyar Priz 3 x 16 A' ile 'Uzatma Prizi 3x16A' aynı hale gelir.
    """
    assert norm(ham) == beklenen


@pytest.mark.parametrize("ham, beklenen", [
    # IP sinifi: IP-44 / IP 44 / IP44 ayni hale gelmeli
    ("IP-44", "ip44"),
    ("IP 44", "ip44"),
    ("IP44", "ip44"),
    ("IP-67", "ip67"),
    ("IP 67", "ip67"),
])
def test_norm_ip_yazimini_standartlastirir(ham, beklenen):
    """Teknik IP sınıfı yazimi standardizasyonu."""
    assert norm(ham) == beklenen


@pytest.mark.parametrize("ham, beklenen", [
    # RJ yazimi: RJ-45 / RJ 45 / RJ45 ayni hale gelmeli
    ("RJ-45", "rj45"),
    ("RJ 45", "rj45"),
    ("RJ45", "rj45"),
    ("RJ-11", "rj11"),
])
def test_norm_rj_yazimini_standartlastirir(ham, beklenen):
    """Teknik RJ yazimi standardizasyonu."""
    assert norm(ham) == beklenen


@pytest.mark.parametrize("ham, beklenen", [
    # CAT yazimi: CAT-6 / CAT 6 / CAT6 ayni hale gelmeli
    ("CAT-6", "cat6"),
    ("CAT 6", "cat6"),
    ("CAT6", "cat6"),
])
def test_norm_cat_yazimini_standartlastirir(ham, beklenen):
    """Teknik CAT yazimi standardizasyonu."""
    assert norm(ham) == beklenen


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
