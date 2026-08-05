# -*- coding: utf-8 -*-
"""src/embed.py testleri. API'YE CIKILMAZ - sahte saglayici kullanilir.

Odak cache: CLAUDE.md "Cache zorunlu ... Ikinci calistirmada API cagrisi
sayisi neredeyse sifir olmali". Bu bozulursa kimse fark etmez, sadece fatura
buyur. O yuzden cagri sayaci testlerde birebir cakiliyor.
"""

from __future__ import annotations

import hashlib
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

import numpy as np
import pytest

PROJE_KOKU = Path(__file__).resolve().parent.parent
if str(PROJE_KOKU) not in sys.path:
    sys.path.insert(0, str(PROJE_KOKU))

from src.embed import Cache, Sayac, embed, l2_normalize


# --------------------------------------------------------------------------
# Sahte saglayici
# --------------------------------------------------------------------------


@dataclass
class SahteSaglayici:
    """Saglayici Protocol'unu karsilar, ag baglantisi yoktur.

    Iki mod:
      - `vektorler` verilirse o metinler icin sabit vektor doner (testin
        semantigi kontrol etmesi icin: hangi ciftin yakin oldugunu secebilmek);
      - verilmezse metnin sha256'sindan deterministik vektor uretir.

    `cagrilan` her `kodla()` cagrisinda hangi metinlerin gittigini kaydeder;
    cache testleri buna bakar.
    """

    model: str = "sahte-model"
    boyut: int = 8
    vektorler: dict[str, list[float]] = field(default_factory=dict)
    cagrilan: list[list[str]] = field(default_factory=list)

    def kodla(self, metinler: Sequence[str]) -> list[list[float]]:
        self.cagrilan.append(list(metinler))
        return [self.vektorler.get(m) or self._uret(m) for m in metinler]

    def _uret(self, metin: str) -> list[float]:
        ham = hashlib.sha256(metin.encode("utf-8")).digest()
        return [(b - 128) / 128.0 for b in ham[:self.boyut]]

    @property
    def cagri_sayisi(self) -> int:
        return len(self.cagrilan)

    @property
    def giden_metin(self) -> list[str]:
        return [m for yigin in self.cagrilan for m in yigin]


@pytest.fixture
def cache(tmp_path) -> Cache:
    return Cache(tmp_path / "embedding.sqlite")


# --------------------------------------------------------------------------
# Temel sozlesme
# --------------------------------------------------------------------------


def test_cikti_bicimi_ve_sirasi(cache):
    saglayici = SahteSaglayici(boyut=8)
    metinler = ["anahtar", "topraklı priz", "vavien"]

    matris = embed(metinler, saglayici, cache=cache)

    assert matris.shape == (3, 8)
    assert saglayici.giden_metin == metinler, "sira korunmali"


def test_cikti_l2_normalize(cache):
    matris = embed(["a", "b", "c"], SahteSaglayici(), cache=cache)
    normlar = np.linalg.norm(matris, axis=1)
    assert np.allclose(normlar, 1.0), "cosine icin satirlar birim olmali"


def test_ayni_metin_tek_kez_gonderilir(cache):
    saglayici = SahteSaglayici()
    matris = embed(["priz", "anahtar", "priz", "priz"], saglayici, cache=cache)

    assert saglayici.giden_metin == ["priz", "anahtar"], "tekrar gonderilmemeli"
    assert matris.shape[0] == 4, "cikti yine 4 satir olmali"
    assert np.allclose(matris[0], matris[2]) and np.allclose(matris[0], matris[3])


# --------------------------------------------------------------------------
# Cache - projenin en pahali varsayimi
# --------------------------------------------------------------------------


def test_ikinci_kosuda_api_cagrisi_sifir(cache):
    metinler = ["anahtar", "priz", "vavien"]
    ilk = SahteSaglayici()
    embed(metinler, ilk, cache=cache)
    assert ilk.cagri_sayisi == 1

    ikinci = SahteSaglayici()
    sayac = Sayac()
    embed(metinler, ikinci, cache=cache, sayac=sayac)

    assert ikinci.cagri_sayisi == 0, "CLAUDE.md: ikinci kosuda API'ye gidilmemeli"
    assert sayac.cacheden == 3 and sayac.api_metin == 0


def test_cache_sadece_eksikleri_ister(cache):
    embed(["anahtar", "priz"], SahteSaglayici(), cache=cache)

    saglayici = SahteSaglayici()
    embed(["anahtar", "priz", "vavien"], saglayici, cache=cache)

    assert saglayici.giden_metin == ["vavien"]


def test_cache_ayni_degeri_dondurur(cache):
    metinler = ["anahtar", "priz"]
    ilk = embed(metinler, SahteSaglayici(), cache=cache)
    # Farkli bir saglayici ornegi ama AYNI model adi -> cache gecerli.
    ikinci = embed(metinler, SahteSaglayici(), cache=cache)
    assert np.allclose(ilk, ikinci)


def test_model_degisince_cache_paylasilmaz(cache):
    embed(["anahtar"], SahteSaglayici(model="model-a"), cache=cache)

    obur = SahteSaglayici(model="model-b")
    embed(["anahtar"], obur, cache=cache)

    assert obur.giden_metin == ["anahtar"], "farkli model ayri anahtar uzayi"


def test_cache_dosyaya_kalici_yazilir(tmp_path):
    yol = tmp_path / "kalici.sqlite"
    embed(["anahtar"], SahteSaglayici(), cache=Cache(yol))

    saglayici = SahteSaglayici()
    embed(["anahtar"], saglayici, cache=Cache(yol))   # yeni baglanti

    assert saglayici.cagri_sayisi == 0
    assert yol.is_file()


def test_sayac_toplamlari(cache):
    sayac = Sayac()
    embed(["a", "b"], SahteSaglayici(), cache=cache, sayac=sayac)
    embed(["a", "b", "c"], SahteSaglayici(), cache=cache, sayac=sayac)

    assert sayac.toplam == 5
    assert sayac.cacheden == 2      # ikinci kosudaki a, b
    assert sayac.api_metin == 3     # ilk kosuda a, b + ikinci kosuda c


# --------------------------------------------------------------------------
# Hata politikasi - CLAUDE.md "Hata yutma yok"
# --------------------------------------------------------------------------


def test_eksik_vektor_sessizce_gecmez(cache):
    @dataclass
    class BozukSaglayici:
        model: str = "bozuk"
        boyut: int = 8

        def kodla(self, metinler):
            return [[0.0] * 8]        # 2 metin istendi, 1 vektor donuyor

    with pytest.raises(RuntimeError, match="vektor dondurdu"):
        embed(["a", "b"], BozukSaglayici(), cache=cache)


def test_bos_liste_cokmez(cache):
    saglayici = SahteSaglayici()
    with pytest.raises(ValueError):
        # np.stack bos listede patlar; bu davranisi cakiyoruz ki sessizce
        # bos matris donup pipeline'i yaniltmasin.
        embed([], saglayici, cache=cache)
    assert saglayici.cagri_sayisi == 0


# --------------------------------------------------------------------------
# l2_normalize
# --------------------------------------------------------------------------


def test_l2_normalize_sifir_vektorde_bolmez():
    matris = np.array([[0.0, 0.0], [3.0, 4.0]], dtype=np.float32)
    sonuc = l2_normalize(matris)

    assert np.all(np.isfinite(sonuc)), "sifir vektor NaN uretmemeli"
    assert np.allclose(sonuc[1], [0.6, 0.8])


def test_l2_normalize_sonrasi_nokta_carpimi_cosine():
    a = np.array([[1.0, 0.0], [1.0, 1.0]], dtype=np.float32)
    n = l2_normalize(a)
    assert n[0] @ n[1] == pytest.approx(np.sqrt(0.5), abs=1e-6)
