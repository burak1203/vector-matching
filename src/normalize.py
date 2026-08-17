# -*- coding: utf-8 -*-
"""Turkce-guvenli metin normalizasyonu, kisaltma acma ve yazim duzeltme.

Sorumluluk siniri
-----------------
Bu modul SADECE metin benzerligi (fuzzy + embedding) icin girdi uretir.
Cikti, ayni urunun iki farkli yazimini birbirine yaklastirmayi amaclar.

!! NITELIK CIKARIMI ICIN KULLANILMAZ !!

Boru hatti
----------
    normalize(ham, sozlukler)
      1. _base_norm()     - Turkce-safe, teknik format koruyucu base normalization
      2. fix_typos()      - bilinen yazim hatalari (once; kisaltmayi da bozabilir)
      3. expand_abbrev()  - kisaltma acma

Duzeltmeler sessizce yapilmaz: normalize() uygulanan her duzeltmeyi geri dondurur,
cagiran taraf bunu cikti raporuna yazar (CLAUDE.md: "Hata yutma yok").

Base Normalization Tasarimi
----------------------------
_base_norm() su gorevleri yaptirir:
  1. Turkce harfleri safe-normalize et (İ -> i, Ş -> s, vb.)
  2. Unicode Combining karakterleri at (aksan)
  3. Ondalik ayiracini (,) normalize et (. olarak tut)
  4. Teknik amper yazimini standartlas (3x16 A -> 3x16a, 3 x 16 A -> 3x16a)
  5. Teknik IP yazimini standartlas (IP-44 -> ip44, IP 44 -> ip44)
  6. RJ/CAT yazimini standartlas (RJ-45 -> rj45, CAT-6 -> cat6)
  7. Millimetr/metre yazimini standartlas
  8. Gereksiz bosluk ve noktalamayARAGI at (token sinirinda)

Sonuc: Asagidaki ciktilar bir canonical forma dusmeli:
    1,5 m           -> 1.5 m
    1.5 m           -> 1.5 m
    3x16 A          -> 3x16a
    3 x 16 A        -> 3x16a
    3x16A           -> 3x16a
    IP-44           -> ip44
    IP 44           -> ip44
    IP44            -> ip44
    RJ-45           -> rj45
    RJ 45           -> rj45
    CAT-6           -> cat6
    CAT 6           -> cat6
    45x22,5 mm      -> 45x22.5 mm
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

# Python'un .lower()'i Turkce'de bozuk: "İ".lower() iki kod noktasi dondurur,
# "IŞIK".lower() -> "ışik". Once elle esleme, sonra lower.
TR = str.maketrans("ıİşŞğĞüÜöÖçÇ", "iIsSgGuUoOcC")


# Ondalik nokta genel noktalama temizligine yakalanmasin diye gecici olarak
# bu yer tutucuya alinir. Metinde gecemez (Excel hucresi kontrol karakteri
# tasimaz), bu yuzden carpisma riski yok.
_ONDALIK = "\x00"

# Teknik yazim varyantlarini tek forma indiren kurallar. Her biri
# (desen, karsilik) ciftidir ve sirayla uygulanir; hepsi kucuk harfe ve
# aksansiz metne uygulanacagini varsayar.
_TEKNIK_KURALLAR: tuple[tuple[re.Pattern[str], str], ...] = (
    # Ondalik ayraci: Turkce virgul -> nokta. Sadece SAYI,SAYI kalibi;
    # "Anahtar (klipsli), Fildisi" gibi cumle virgulu bundan etkilenmez.
    (re.compile(r"(?<=\d),(?=\d)"), "."),
    # Akim degeri: "3 x 16 A" / "3x16 A" / "3x16A" -> "3x16a"
    (re.compile(r"(\d+)\s*x\s*(\d+)\s*a(?![a-z0-9])"), r"\1x\2a"),
    # Koruma sinifi: "IP-44" / "IP 44" / "IP44" -> "ip44"
    (re.compile(r"ip[\s\-]*(\d+)(?![a-z0-9])"), r"ip\1"),
    # Konnektor: "RJ-45" / "RJ 45" -> "rj45"
    (re.compile(r"rj[\s\-]*(\d+)(?![a-z0-9])"), r"rj\1"),
    # Kablo kategorisi: "CAT-6" / "CAT 6" -> "cat6"
    (re.compile(r"cat[\s\-]*(\d+)(?![a-z0-9])"), r"cat\1"),
)


def norm(s: Any) -> str:
    """Deterministik sadelestirme: Turkce harf esleme, aksan atma, teknik-safe.

    Urun metinleri ve config.yaml'daki mapping anahtar/degerleri AYNI bu
    fonksiyondan gecer; boylece "3 x 16 A Seyyar Priz" ile config key'i
    "3x16 A Seyyar Priz" ayni forma duser ve mapping kacmaz.

    None ve sayi gibi Excel'den gelebilecek degerleri de kabul eder.
    """
    if s is None:
        return ""

    # Turkce harfler once elle eslenir; .lower() Turkce'yi bilmiyor.
    s = str(s).translate(TR).lower()

    # Aksanlari at ("Permütatör" -> "permutator").
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))

    for desen, karsilik in _TEKNIK_KURALLAR:
        s = desen.sub(karsilik, s)

    # Ondalik noktayi koru, kisaltma noktasini ("Anah.") koruma.
    s = re.sub(r"(?<=\d)\.(?=\d)", _ONDALIK, s)
    s = re.sub(r"[^a-z0-9" + _ONDALIK + r"]+", " ", s)
    s = s.replace(_ONDALIK, ".")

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
