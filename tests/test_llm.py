# -*- coding: utf-8 -*-
"""src/llm.py testleri. API'YE CIKILMAZ - sahte saglayici kullanilir.

Uc kritik nokta cakiliyor:
  1. Istek birimi bir A urunu (aday basina ayri cagri YOK).
  2. Cache: ikinci kosuda API cagrisi sifir; PROMPT_SURUMU degisince duser.
  3. Bozuk/sema disi cevap sessizce "eslesme yok"a donusmez, hata olur.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PROJE_KOKU = Path(__file__).resolve().parent.parent
if str(PROJE_KOKU) not in sys.path:
    sys.path.insert(0, str(PROJE_KOKU))

from src import llm
from tests.sahte import SahteLlmSaglayici, cevap


@pytest.fixture
def cache(tmp_path) -> llm.Cache:
    return llm.Cache(tmp_path / "llm.sqlite")


def istek(a_ad: str = "Tekli Çerçeve", *adaylar: str) -> llm.Istek:
    adaylar = adaylar or ("Tekli Çerçeve", "İkili Çerçeve", "Anahtar")
    return llm.Istek(
        a_ad=a_ad,
        a_kod="A1",
        a_fiyat="10.00",
        adaylar=tuple(llm.AdayGirdisi(ad=ad, kod=f"B{i}", fiyat="9.00",
                                      fuzzy=50.0 + i)
                      for i, ad in enumerate(adaylar)),
    )


# --------------------------------------------------------------------------
# Istek birimi
# --------------------------------------------------------------------------

def test_bir_a_urunu_bir_cagri(cache):
    """10 aday = 1 cagri. Aday basina cagri atilirsa maliyet 10x olur."""
    saglayici = SahteLlmSaglayici()
    istekler = [istek("Ürün A", *[f"Aday {i}" for i in range(10)])]

    kararlar = llm.kararlari_al(istekler, saglayici, cache=cache)

    assert saglayici.cagri_sayisi == 1, "aday basina ayri cagri atilmamali"
    assert len(kararlar) == 1


def test_uc_urun_uc_cagri(cache):
    saglayici = SahteLlmSaglayici()
    istekler = [istek(f"Ürün {i}") for i in range(3)]

    llm.kararlari_al(istekler, saglayici, cache=cache)

    assert saglayici.cagri_sayisi == 3


def test_paralel_calisiyor(cache):
    """Es zamanli istek sayisi 1'den buyuk olmali, yoksa 1341 cagri seri gider.

    gecikme>0 sart: aninda donen sahte cagrilar hicbir zaman cakismaz ve test
    paralellik olmasa da gecerdi.
    """
    saglayici = SahteLlmSaglayici(gecikme=0.02)
    istekler = [istek(f"Ürün {i}") for i in range(20)]

    llm.kararlari_al(istekler, saglayici, cache=cache, paralel=10)

    assert saglayici.es_zamanli_tepe > 1, "istekler seri gitmis"
    assert saglayici.es_zamanli_tepe <= 10, "paralel siniri asilmis"


def test_paralel_siniri_uygulaniyor(cache):
    """paralel=2 verilince es zamanli 2'den fazla istek acilmamali."""
    saglayici = SahteLlmSaglayici(gecikme=0.02)
    istekler = [istek(f"Ürün {i}") for i in range(10)]

    llm.kararlari_al(istekler, saglayici, cache=cache, paralel=2)

    assert saglayici.es_zamanli_tepe <= 2


def test_sira_korunur(cache):
    def cevapla(_sistem, kullanici):
        # Prompt'taki A adindan hangi istek oldugunu anla, indeksi gerekceye yaz.
        for i in range(5):
            if f"Ürün {i}\n" in kullanici or f"Ürün {i}$" in kullanici:
                return cevap(None, "dusuk", f"istek {i}")
        return cevap(None, "dusuk", "bilinmiyor")

    saglayici = SahteLlmSaglayici(cevap_ver=cevapla)
    istekler = [istek(f"Ürün {i}") for i in range(5)]

    kararlar = llm.kararlari_al(istekler, saglayici, cache=cache)

    assert [k.gerekce for k in kararlar] == [f"istek {i}" for i in range(5)]


# --------------------------------------------------------------------------
# Cevap cozumleme
# --------------------------------------------------------------------------

def test_secim_bir_tabandan_sifir_tabana_cevrilir(cache):
    """Prompt adaylari 1'den numaralandiriyor; ic temsil 0 tabanli."""
    saglayici = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(2, "yuksek"))

    karar = llm.kararlari_al([istek()], saglayici, cache=cache)[0]

    assert karar.secim == 1, "1 tabanli 2 -> 0 tabanli 1 olmali"
    assert karar.guven == "yuksek"


def test_hicbiri_cevabi(cache):
    saglayici = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(None, "dusuk"))

    karar = llm.kararlari_al([istek()], saglayici, cache=cache)[0]

    assert karar.secim is None
    assert karar.basarili, "'hicbiri' gecerli bir cevaptir, hata degil"


def test_aralik_disi_secim_hata(cache):
    """3 aday varken 7 secilirse sessizce kirpilmaz - hata olur."""
    saglayici = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(7, "yuksek"))

    karar = llm.kararlari_al([istek()], saglayici, cache=cache)[0]

    assert not karar.basarili
    assert "aralik disi" in karar.hata


def test_sifir_secim_hata(cache):
    """0, 1 tabanli listede gecersiz; 0 tabanli sanip ilk adayi secmeyiz."""
    saglayici = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(0, "yuksek"))

    karar = llm.kararlari_al([istek()], saglayici, cache=cache)[0]

    assert not karar.basarili


def test_gecersiz_guven_hata(cache):
    saglayici = SahteLlmSaglayici(
        cevap_ver=lambda s, k: cevap(1, "cok_yuksek"))

    karar = llm.kararlari_al([istek()], saglayici, cache=cache)[0]

    assert not karar.basarili
    assert "guven" in karar.hata


def test_bos_gerekce_hata(cache):
    """CLAUDE.md: gerekcesiz karar kabul edilmez."""
    saglayici = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(1, "yuksek", ""))

    karar = llm.kararlari_al([istek()], saglayici, cache=cache)[0]

    assert not karar.basarili
    assert "gerekce" in karar.hata


def test_secim_yokken_yuksek_guven_dusuge_cekilir(cache):
    """Celiskili cevap sessizce gecmez; duzeltilir ve gerekceye not dusulur."""
    saglayici = SahteLlmSaglayici(
        cevap_ver=lambda s, k: cevap(None, "yuksek", "emin degilim"))

    karar = llm.kararlari_al([istek()], saglayici, cache=cache)[0]

    assert karar.secim is None
    assert karar.guven == "dusuk"
    assert "dusuk" in karar.gerekce and "cekildi" in karar.gerekce


def test_json_disi_metin_hata(cache):
    saglayici = SahteLlmSaglayici(
        cevap_ver=lambda s, k: "Bence 1 numaralı aday doğru.")

    karar = llm.kararlari_al([istek()], saglayici, cache=cache)[0]

    assert not karar.basarili
    assert "JSON" in karar.hata


def test_fence_icindeki_json_onarilir_ama_isaretlenir(cache):
    """Kurtarilir, ama sapma sessizce gecmez: onarildi bayragi kalkar."""
    ham = "```json\n" + cevap(1, "orta") + "\n```"
    saglayici = SahteLlmSaglayici(cevap_ver=lambda s, k: ham)

    karar = llm.kararlari_al([istek()], saglayici, cache=cache)[0]

    assert karar.basarili and karar.secim == 0
    assert karar.onarildi, "onarim yapildigi raporlanmali"


def test_cagri_patlarsa_eslesme_yok_sayilmaz(cache):
    def patla(_s, _k):
        raise RuntimeError("HTTP 500")

    saglayici = SahteLlmSaglayici(cevap_ver=patla)

    karar = llm.kararlari_al([istek()], saglayici, cache=cache)[0]

    assert not karar.basarili
    assert "500" in karar.hata
    assert karar.secim is None


def test_bir_cagri_patlasa_digerleri_devam(cache):
    def bazen_patla(_s, kullanici):
        if "Ürün 2" in kullanici:
            raise RuntimeError("bu satir patladi")
        return cevap(1, "yuksek")

    saglayici = SahteLlmSaglayici(cevap_ver=bazen_patla)
    istekler = [istek(f"Ürün {i}") for i in range(5)]

    kararlar = llm.kararlari_al(istekler, saglayici, cache=cache)

    assert sum(1 for k in kararlar if k.basarili) == 4
    assert sum(1 for k in kararlar if not k.basarili) == 1


# --------------------------------------------------------------------------
# Cache
# --------------------------------------------------------------------------

def test_ikinci_kosuda_api_cagrisi_sifir(cache):
    istekler = [istek(f"Ürün {i}") for i in range(3)]
    ilk = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(1, "yuksek"))
    llm.kararlari_al(istekler, ilk, cache=cache)
    assert ilk.cagri_sayisi == 3

    ikinci = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(1, "yuksek"))
    sayac = llm.Sayac()
    kararlar = llm.kararlari_al(istekler, ikinci, cache=cache, sayac=sayac)

    assert ikinci.cagri_sayisi == 0, "ikinci kosuda API'ye gidilmemeli"
    assert sayac.cacheden == 3
    assert all(k.secim == 0 for k in kararlar)


def test_prompt_surumu_degisince_cache_duser(cache, monkeypatch):
    istekler = [istek()]
    llm.kararlari_al(istekler, SahteLlmSaglayici(), cache=cache)

    monkeypatch.setattr(llm, "PROMPT_SURUMU", "v-yeni")
    saglayici = SahteLlmSaglayici()
    llm.kararlari_al(istekler, saglayici, cache=cache)

    assert saglayici.cagri_sayisi == 1, "prompt degisince cache gecersiz olmali"


def test_model_degisince_cache_paylasilmaz(cache):
    istekler = [istek()]
    llm.kararlari_al(istekler, SahteLlmSaglayici(model="model-a"), cache=cache)

    obur = SahteLlmSaglayici(model="model-b")
    llm.kararlari_al(istekler, obur, cache=cache)

    assert obur.cagri_sayisi == 1


def test_aday_listesi_degisince_cache_duser(cache):
    llm.kararlari_al([istek("Ürün", "A", "B")], SahteLlmSaglayici(), cache=cache)

    saglayici = SahteLlmSaglayici()
    llm.kararlari_al([istek("Ürün", "A", "C")], saglayici, cache=cache)

    assert saglayici.cagri_sayisi == 1


def test_aday_sirasi_degisince_cache_duser(cache):
    """Sira degisince modelin gordugu numaralar degisir; ayni cevap baska bir
    urune isaret eder. Anahtarin siraya duyarli olmasi sart."""
    llm.kararlari_al([istek("Ürün", "A", "B")], SahteLlmSaglayici(), cache=cache)

    saglayici = SahteLlmSaglayici()
    llm.kararlari_al([istek("Ürün", "B", "A")], saglayici, cache=cache)

    assert saglayici.cagri_sayisi == 1


def test_basarisiz_cagri_cache_lenmez(cache):
    patlak = SahteLlmSaglayici(
        cevap_ver=lambda s, k: (_ for _ in ()).throw(RuntimeError("gecici")))
    llm.kararlari_al([istek()], patlak, cache=cache)

    saglayici = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(1, "yuksek"))
    karar = llm.kararlari_al([istek()], saglayici, cache=cache)[0]

    assert saglayici.cagri_sayisi == 1, "hata cache'lenmis - tekrar denenmeli"
    assert karar.basarili


def test_ayni_istek_iki_kez_gecerse_tek_cagri(cache):
    saglayici = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(1, "yuksek"))
    kararlar = llm.kararlari_al([istek(), istek(), istek()], saglayici,
                                cache=cache)

    assert saglayici.cagri_sayisi == 1
    assert len(kararlar) == 3 and all(k.secim == 0 for k in kararlar)


def test_paylasilan_istek_patlarsa_iki_satir_da_gercek_hatayi_gorur(cache):
    def patla(_s, _k):
        raise RuntimeError("ozel hata mesaji")

    kararlar = llm.kararlari_al([istek(), istek()],
                                SahteLlmSaglayici(cevap_ver=patla), cache=cache)

    assert len(kararlar) == 2
    for k in kararlar:
        assert "ozel hata mesaji" in k.hata


def test_bos_istek_listesi(cache):
    assert llm.kararlari_al([], SahteLlmSaglayici(), cache=cache) == []


# --------------------------------------------------------------------------
# Prompt icerigi - CLAUDE.md'nin sart kostugu maddeler
# --------------------------------------------------------------------------

def test_sistem_promptu_baglami_veriyor():
    p = llm.SISTEM_PROMPT.lower()
    assert "elektrik" in p and "fiyat listesi" in p
    assert "firma" in p


@pytest.mark.parametrize("parca", ["15 mt", "20 mt", "tekli", "ikili",
                                   "cat5", "cat5e"])
def test_olcu_adet_kurali_promptta(parca):
    assert parca in llm.SISTEM_PROMPT.lower()


def test_montaj_tipi_kurali_promptta():
    p = llm.SISTEM_PROMPT.lower()
    assert "montaj" in p
    assert "masa ustu" in p and "gomme" in p


def test_hicbiri_beklenen_cevap_promptta():
    p = llm.SISTEM_PROMPT.lower()
    assert "hicbiri" in p
    assert "ortusmuyor" in p
    assert "zorlama" in p


def test_aparat_parca_kurali_promptta():
    """Olculen hata: F Konnektor -> Tekli Uydu Prizi F Konnektorlu, yesilde."""
    p = llm.SISTEM_PROMPT.lower()
    assert "konnektor" in p and "aparat" in p
    assert "komple urun" in p


def test_sektor_sozlugu_promptta():
    p = llm.SISTEM_PROMPT.lower()
    assert "kutu" in p and "kasa" in p
    assert "liht" in p and "light" in p
    assert "numeris" in p


def test_sozluk_kutu_kasa_ile_priz_kuralini_celismiyor():
    """Kutu ~ Kasa esdegerligi, kutunun PRIZ ile eslesecegi anlamina gelmemeli."""
    p = llm.SISTEM_PROMPT
    assert "PRIZ ile eslesecegi anlamina GELMEZ" in p


def test_guven_kalibrasyonu_promptta():
    """471 yesile karsi 8 sari cikmisti; model neredeyse hic 'orta' demiyordu."""
    p = llm.SISTEM_PROMPT.lower()
    assert "cocuk korumali" in p and "standart" in p
    assert "isikli" in p
    assert "hicbir nitelik farki" in p
    assert "istisna" in p, "'yuksek' istisnadir denmeli"


def test_prompt_surumu_artirildi():
    """Prompt degisince surum artmali; yoksa eski cevaplar cache'ten gelir."""
    assert llm.PROMPT_SURUMU != "v1"


def test_json_semasi_promptta():
    for alan in ("secim", "guven", "gerekce"):
        assert alan in llm.SISTEM_PROMPT
    for deger in llm.GUVEN_DEGERLERI:
        assert deger in llm.SISTEM_PROMPT


def test_kullanici_promptu_adaylari_bir_tabanli_numaraliyor():
    metin = llm.kullanici_prompt(istek("Ürün X", "Aday A", "Aday B"))
    aday_satirlari = [s.strip() for s in metin.splitlines()
                      if s.strip().startswith(("1.", "2.", "0."))]

    assert aday_satirlari[0].startswith("1. Aday A")
    assert aday_satirlari[1].startswith("2. Aday B")
    assert not any(s.startswith("0.") for s in aday_satirlari), \
        "numaralandirma 1'den baslamali (secim dogrulamasi buna dayaniyor)"
    assert "Ürün X" in metin


def test_kullanici_promptu_fuzzy_skorunu_tasiyor():
    """CLAUDE.md pipeline adim 3: fuzzy skoru LLM baglaminin parcasi."""
    metin = llm.kullanici_prompt(istek())
    assert "isim benzerligi" in metin


def test_kullanici_promptu_bos_alanlari_yazmaz():
    yalin = llm.Istek(a_ad="Ürün", adaylar=(llm.AdayGirdisi(ad="Aday"),))
    metin = llm.kullanici_prompt(yalin)

    assert "Kod" not in metin and "Fiyat" not in metin
    assert "1. Aday" in metin
