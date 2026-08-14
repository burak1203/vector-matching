# -*- coding: utf-8 -*-
"""Turkce-guvenli metin normalizasyonu, kisaltma acma ve yazim duzeltme.

Sorumluluk siniri
-----------------
Bu modul SADECE metin benzerligi (fuzzy + embedding) icin girdi uretir.
Cikti, ayni urunun iki farkli yazimini birbirine yaklastirmayi amaclar.

!! NITELIK CIKARIMI ICIN KULLANILMAZ !!
norm() noktalama isaretlerini bosluga cevirir; bu, sayilardaki ondalik ayiracini
da yok eder:

    "2,5x100 mm Kablo Bagi"  -> "2 5x100 mm kablo bagi"   -> sayilar: 2, 5, 100
    "1,5 m Kablolu"          -> "1 5 m kablolu"           -> sayilar: 1, 5
    "45x22,5 mm"             -> "45x22 5 mm"              -> sayilar: 45, 22, 5

Veto kurallari (sayi + birim karsilastirmasi) bu ciktiya bakarsa yanlis calisir.
attributes.py niteliklerini HAM metinden cikarmalidir. Ayrimi test eden vaka:
tests/test_normalize.py::test_norm_ondalik_ayiraci_yok_ediyor

Boru hatti
----------
    normalize(ham, sozlukler)
      1. norm()           - deterministik sadelestirme
      2. fix_typos()      - bilinen yazim hatalari (once; kisaltmayi da bozabilir)
      3. expand_abbrev()  - kisaltma acma

Duzeltmeler sessizce yapilmaz: normalize() uygulanan her duzeltmeyi geri dondurur,
cagiran taraf bunu cikti raporuna yazar (CLAUDE.md: "Hata yutma yok").
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

# Python'un .lower()'i Turkce'de bozuk: "İ".lower() iki kod noktasi dondurur,
# "IŞIK".lower() -> "ışik". Once elle esleme, sonra lower.
TR = str.maketrans("ıİşŞğĞüÜöÖçÇ", "iIsSgGuUoOcC")


def norm(s: Any) -> str:
    """Deterministik sadelestirme: Turkce harf esleme, aksan atma, sadece a-z0-9.

    CLAUDE.md'de tanimlanan sozlesmedir; degistirilmeden uygulanir.
    None ve sayi gibi Excel'den gelebilecek degerleri de kabul eder.
    """
    if s is None:
        return ""
    s = str(s).translate(TR).lower()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


@dataclass(frozen=True)
class Sozlukler:
    """Normalize edilmis arama tablolari.

    Anahtarlar da degerler de norm()'dan gecirilmis halde tutulur; config.yaml'a
    dogal Turkce yazilir ("Şbk: Şebeke"), burada "sbk" -> "sebeke" olur.
    """

    kisaltmalar: Mapping[str, str] = field(default_factory=dict)
    yazim_hatalari: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def from_config(cls, normalizasyon: Mapping[str, Any] | None) -> "Sozlukler":
        normalizasyon = normalizasyon or {}
        return cls(
            kisaltmalar=_tabloyu_normalize_et(normalizasyon.get("kisaltmalar")),
            yazim_hatalari=_tabloyu_normalize_et(normalizasyon.get("yazim_hatalari")),
        )


def _tabloyu_normalize_et(tablo: Mapping[str, str] | None) -> dict[str, str]:
    """config.yaml'daki dogal yazimi normalize edilmis aramaya cevirir.

    Atilan girdiler:
      - bos anahtara dusenler ("!", "??"): her token'a eslesirdi;
      - normalize edildiginde anahtari ve degeri AYNI olanlar: norm() zaten
        bu farki yutuyor demektir ("Çoçuk"/"Çocuk" -> ikisi de "cocuk").
        Birakilirsa config'de is yapiyormus gibi gorunen olu satir olur.
    """
    if not tablo:
        return {}
    sonuc: dict[str, str] = {}
    for anahtar, deger in tablo.items():
        a, d = norm(anahtar), norm(deger)
        if a and a != d:
            sonuc[a] = d
    return sonuc


@dataclass(frozen=True)
class NormalizeSonucu:
    """normalize() ciktisi."""

    metin: str
    duzeltmeler: tuple[str, ...] = ()      # "lnox -> inox"
    acilan_kisaltmalar: tuple[str, ...] = ()   # "sbk -> sebeke"


def _token_esle(
    s: str, tablo: Mapping[str, str]
) -> tuple[str, tuple[str, ...]]:
    """Token veya cok kelimeli phrase esleme.

    Mapping key'leri en uzun / en spesifik olandan en kisaya siralanir.
    Boylece:

        "isikli light anahtar"
        "light anahtar"

    birlikte varsa once uzun olan yakalanir.

    Esleme token sinirlarinda yapilir; kelime icindeki parcalara dokunulmaz.
    Tum replacement tek regex gecisinde yapildigi icin yeni uretilen metin
    ayni turda tekrar map'e sokulmaz.
    """
    if not tablo or not s:
        return s, ()

    # En uzun / en spesifik phrase once.
    anahtarlar = sorted(
        tablo.keys(),
        key=lambda k: (len(k.split()), len(k)),
        reverse=True,
    )

    if not anahtarlar:
        return s, ()

    # Tek regex -> replacement'lar birbirini zincirleme tetiklemez.
    desen = re.compile(
        r"(?<![a-z0-9])("
        + "|".join(re.escape(k) for k in anahtarlar)
        + r")(?![a-z0-9])"
    )

    degisiklikler: list[str] = []

    def degistir(eslesme: re.Match[str]) -> str:
        eski = eslesme.group(1)
        yeni = tablo[eski]
        degisiklikler.append(f"{eski} -> {yeni}")
        return yeni

    sonuc = desen.sub(degistir, s)
    sonuc = " ".join(sonuc.split())

    return sonuc, tuple(degisiklikler)


def expand_abbrev(s: str, sozlukler: Sozlukler) -> str:
    """Kisaltmalari acar. Girdi normalize edilmis olmali.

    Ayni dosyada hem "Şbk" hem "Şebeke" geciyor; acilmazsa token_set_ratio bu
    ikisini eslestiremez.
    """
    return _token_esle(s, sozlukler.kisaltmalar)[0]


def fix_typos(s: str, sozlukler: Sozlukler) -> tuple[str, list[str]]:
    """Bilinen yazim hatalarini duzeltir. Girdi normalize edilmis olmali.

    Doner: (duzeltilmis metin, uygulanan duzeltmeler). Duzeltme listesi cagirana
    verilir ki cikti raporunda gosterilebilsin - sessizce degistirme yok.
    """
    yeni, degisiklikler = _token_esle(s, sozlukler.yazim_hatalari)
    return yeni, list(degisiklikler)


def normalize(s: Any, sozlukler: Sozlukler | None = None) -> NormalizeSonucu:
    """Tam boru hatti: norm -> yazim duzeltme -> kisaltma acma.

    Sira onemli: yazim hatasi bir kisaltmanin icinde olabilir ("Şbk" yerine
    "Sbk"), once duzeltilirse kisaltma yine de acilir.
    """
    sozlukler = sozlukler or Sozlukler()
    metin = norm(s)
    metin, duzeltmeler = fix_typos(metin, sozlukler)
    metin, acilanlar = _token_esle(metin, sozlukler.kisaltmalar)
    return NormalizeSonucu(
        metin=metin,
        duzeltmeler=tuple(duzeltmeler),
        acilan_kisaltmalar=acilanlar,
    )


def normalize_hepsi(
    metinler: Iterable[Any], sozlukler: Sozlukler | None = None
) -> list[NormalizeSonucu]:
    """Toplu normalize. Sadece kolaylik; durum tutmaz."""
    sozlukler = sozlukler or Sozlukler()
    return [normalize(m, sozlukler) for m in metinler]
