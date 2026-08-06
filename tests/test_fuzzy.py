# -*- coding: utf-8 -*-
"""src/fuzzy.py testleri.

Modulun tamami tek fonksiyon; testler sozlesmeyi ve token_sort_ratio secimini
cakiyor. Olcut degistirilirse bu testler duser - kasitli, cunku degisim
CLAUDE.md "Olcum protokolu"ne gore olculmeden yapilmamali.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJE_KOKU = Path(__file__).resolve().parent.parent
if str(PROJE_KOKU) not in sys.path:
    sys.path.insert(0, str(PROJE_KOKU))

from src.fuzzy import score


def test_ayni_metin_100():
    assert score("topraklı priz", "topraklı priz") == 100.0


def test_kelime_sirasi_onemsiz():
    """token_sort_ratio'nun varlik sebebi: sira farki cezalandirilmamali."""
    assert score("cocuk korumali kapakli toprakli priz",
                 "cocuk korumali toprakli priz kapakli") == 100.0


def test_alt_kume_100_DONDURMEZ():
    """token_set_ratio'nun birakilma sebebi burada cakili.

    "priz" A'nin alt kumesi; token_set_ratio bu cifte 100 verirdi ve tek
    kelimelik genel adlar her seyin en iyi adayi olurdu. token_sort_ratio
    kesisim disinda kalan tarafi da sayiyor.
    """
    puan = score("2 modul siva ustu priz kutusu", "priz")
    assert puan < 60, f"alt kume yuksek skor almamali, alindi: {puan}"


def test_dogru_aday_yanlis_adayi_geciyor():
    a = "isikli light anahtar"
    dogru = score(a, "isikli anahtar klipsli")
    yanlis = score(a, "anahtar")
    assert dogru > yanlis, (
        f"dogru aday ustte olmali: dogru={dogru} yanlis={yanlis}")


def test_ilgisiz_metinler_dusuk():
    assert score("kablo bagi", "toprakli priz") < 50


@pytest.mark.parametrize("a,b", [
    ("", "priz"),
    ("priz", ""),
    ("", ""),
])
def test_bos_metin_sifir(a, b):
    """rapidfuzz iki bos metne 100 verir; bizim baglamda bu 'adi olmayan iki
    urun aynidir' demek olurdu. Sessiz ve tehlikeli, o yuzden 0'a cakiliyor."""
    assert score(a, b) == 0.0


def test_simetrik():
    a, b = "tekli cerceve", "tekli beyaz cerceve"
    assert score(a, b) == score(b, a)


def test_deger_araligi():
    puan = score("anahtar", "komutator")
    assert 0.0 <= puan <= 100.0
    assert isinstance(puan, float)
