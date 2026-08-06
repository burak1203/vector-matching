# -*- coding: utf-8 -*-
"""Fuzzy benzerlik: iki normalize metin -> 0-100 skor.

Sorumluluk siniri
-----------------
Tek sozlesme: `score(a, b) -> float`. Karar VERMEZ, esik BILMEZ, aday
SECMEZ. CLAUDE.md "Is bolumu": fuzzy modulu `(a, b) -> float` sozlesmesiyle
takilip cikarilabilir olmali - bu dosya o sozlesmenin tamamidir.

Neden token_sort_ratio
----------------------
Onceki mimaride `token_set_ratio` kullaniliyordu; elle etiketlenmis 150
urunluk sette olculdu ve birakildi. Sebep: token_set_ratio, B'nin adi A'nin
adinin ALT KUMESI oldugunda kesisim disinda kalan tarafi hic saymiyor ve 100
donduruyor:

    "2 modul siva ustu priz kutusu"  ile "priz"                   -> 100
    "isikli light anahtar"           ile "anahtar"                -> 100
    "isikli light anahtar"           ile "isikli anahtar klipsli" ->  82.4  (DOGRU olan)

Yani tek kelimelik genel adlar ("Priz") her seyin en iyi adayi oluyordu.
Olculen sonuc (CLAUDE.md "Neden bu mimariye gecildi"): token_set_ratio ile
precision=1.0 kisiti altinda yesil bant kurulamadi (0.27); token_sort_ratio
ile kurulabildi ve ayni sette yeniden siralamada top-1 46/150 -> 54/150
yukseldi. Degistirilecekse once olculur.

Girdi normalize edilmis olmali (src/normalize.py). Bu modul normalize ETMEZ;
ham metin verilirse buyuk/kucuk harf ve Turkce karakter farki skoru bozar.
"""

from __future__ import annotations

from rapidfuzz import fuzz

__all__ = ["score"]


def score(a: str, b: str) -> float:
    """Iki normalize metnin benzerligi, 0-100.

    Bos metin her zaman 0 dondurur: rapidfuzz iki bos metne 100 verir ("ikisi
    de ayni") ama bu bizim baglamimizda "adi olmayan iki urun ayni urundur"
    demek olurdu - sessiz ve tehlikeli bir yanlis.
    """
    if not a or not b:
        return 0.0
    return float(fuzz.token_sort_ratio(a, b))
