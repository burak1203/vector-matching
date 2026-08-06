# -*- coding: utf-8 -*-
"""src/pipeline.py testleri. API'YE CIKILMAZ - sahte saglayicilar kullanilir.

Boru hattinin butunu sahte embedding + sahte LLM ile ucdan uca surulur.
Odak: asamalarin dogru sirada baglandigi, siniflandirmanin sozlesmeye uydugu
ve hicbir A satirinin sessizce kaybolmadigi.
"""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

PROJE_KOKU = Path(__file__).resolve().parent.parent
if str(PROJE_KOKU) not in sys.path:
    sys.path.insert(0, str(PROJE_KOKU))

from src import llm, pipeline
from src.embed import Cache as EmbedCache
from src.io_excel import RawRow
from tests.sahte import SahteEmbedSaglayici, SahteLlmSaglayici, cevap

CFG = {
    "normalizasyon": {},
    "llm": {"aday_sayisi": 3, "paralel_istek": 4},
    "embedding": {},
}


def satir(kaynak: str, no: int, ad: str, kod: str = "",
          fiyat: str | None = None, grup: str = "", renk: str = "") -> RawRow:
    return RawRow(
        kaynak=kaynak,
        satir_no=no,
        alanlar={"urun_adi": ad, "urun_kodu": kod, "urun_grubu": grup,
                 "renk": renk},
        fiyat=Decimal(fiyat) if fiyat is not None else None,
        ham=(ad, kod),
    )


@pytest.fixture
def cacheler(tmp_path):
    return EmbedCache(tmp_path / "e.sqlite"), llm.Cache(tmp_path / "l.sqlite")


def kos(a_satirlar, b_satirlar, cacheler, *, llm_saglayici=None,
        embed_saglayici=None, cfg=None, ozet=None):
    e_cache, l_cache = cacheler
    return pipeline.run(
        a_satirlar, b_satirlar, cfg or CFG,
        embed_saglayici=embed_saglayici or SahteEmbedSaglayici(),
        llm_saglayici=llm_saglayici or SahteLlmSaglayici(),
        embed_cache=e_cache, llm_cache=l_cache, ozet=ozet,
    )


# --------------------------------------------------------------------------
# Temel akis
# --------------------------------------------------------------------------

def test_her_a_urunu_icin_bir_satir(cacheler):
    a = [satir("A", 2, "Anahtar"), satir("A", 3, "Topraklı Priz")]
    b = [satir("B", 2, "Anahtar"), satir("B", 3, "Vavien")]

    satirlar = kos(a, b, cacheler)

    assert len(satirlar) == 2
    assert [s.a.ad for s in satirlar] == ["Anahtar", "Topraklı Priz"]


def test_llm_secimi_b_urunune_baglanir(cacheler):
    """Model 1 numarali adayi secince satirdaki B o aday olmali."""
    a = [satir("A", 2, "Anahtar", "A1")]
    b = [satir("B", 2, "Anahtar", "B1"), satir("B", 3, "Vavien", "B2")]
    # "Anahtar" kendisiyle birebir ayni vektore sahip -> 1. aday olur.
    saglayici = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(1, "yuksek"))

    satirlar = kos(a, b, cacheler, llm_saglayici=saglayici)

    assert satirlar[0].b is not None
    assert satirlar[0].b.ad == "Anahtar"
    assert satirlar[0].sinif == pipeline.YESIL


def test_hicbiri_cevabi_kirmizi_ve_b_yok(cacheler):
    a = [satir("A", 2, "Anahtar")]
    b = [satir("B", 2, "Kablo Bağı")]

    satirlar = kos(a, b, cacheler)   # sahte varsayilani: secim=null

    assert satirlar[0].b is None
    assert satirlar[0].sinif == pipeline.KIRMIZI
    assert satirlar[0].gerekce, "gerekce bos birakilamaz"


def test_aday_sayisi_configten(cacheler):
    a = [satir("A", 2, "Anahtar")]
    b = [satir("B", i, f"Ürün {i}") for i in range(2, 12)]
    cfg = {**CFG, "llm": {"aday_sayisi": 4}}

    satirlar = kos(a, b, cacheler, cfg=cfg)

    assert len(satirlar[0].adaylar) == 4


def test_havuzdan_az_aday_istenirse_hepsi_gelir(cacheler):
    a = [satir("A", 2, "Anahtar")]
    b = [satir("B", 2, "X"), satir("B", 3, "Y")]

    satirlar = kos(a, b, cacheler)   # aday_sayisi 3, havuz 2

    assert len(satirlar[0].adaylar) == 2


def test_adaylar_cosine_azalan_sirada(cacheler):
    a = [satir("A", 2, "Anahtar")]
    b = [satir("B", i, ad) for i, ad in enumerate(["Priz", "Anahtar", "Kablo"], 2)]

    satirlar = kos(a, b, cacheler)
    cosineler = [c.cosine for c in satirlar[0].adaylar]

    assert cosineler == sorted(cosineler, reverse=True)


def test_adaylara_fuzzy_skoru_ekleniyor(cacheler):
    a = [satir("A", 2, "Topraklı Priz")]
    b = [satir("B", 2, "Topraklı Priz"), satir("B", 3, "Kablo Bağı")]

    satirlar = kos(a, b, cacheler)
    fuzzyler = {c.urun.ad: c.fuzzy for c in satirlar[0].adaylar}

    assert fuzzyler["Topraklı Priz"] == 100.0
    assert fuzzyler["Kablo Bağı"] < 50


# --------------------------------------------------------------------------
# Siniflandirma sozlesmesi
# --------------------------------------------------------------------------

@pytest.mark.parametrize("guven,beklenen", [
    ("yuksek", pipeline.YESIL),
    ("orta", pipeline.SARI),
    ("dusuk", pipeline.KIRMIZI),
])
def test_siniflandirma_guvene_gore(guven, beklenen):
    karar = llm.Karar(secim=0, guven=guven, gerekce="x")
    assert pipeline.siniflandir(karar) == beklenen


def test_secim_yoksa_guven_ne_olursa_olsun_kirmizi():
    karar = llm.Karar(secim=None, guven="yuksek", gerekce="x")
    assert pipeline.siniflandir(karar) == pipeline.KIRMIZI


def test_hata_varsa_kirmizi():
    assert pipeline.siniflandir(llm.Karar.basarisiz("500")) == pipeline.KIRMIZI


def test_llm_hatasi_satirda_gorunur(cacheler):
    def patla(_s, _k):
        raise RuntimeError("HTTP 500 sunucu hatasi")

    a = [satir("A", 2, "Anahtar")]
    b = [satir("B", 2, "Anahtar")]

    satirlar = kos(a, b, cacheler,
                   llm_saglayici=SahteLlmSaglayici(cevap_ver=patla))

    s = satirlar[0]
    assert s.sinif == pipeline.KIRMIZI
    assert s.b is None
    assert "500" in s.gerekce, "hata sebebi gerekcede gorunmeli"
    assert s.guven == "", "patlayan cagri 'dusuk guven' gibi gosterilmemeli"


# --------------------------------------------------------------------------
# Hata yutma yok
# --------------------------------------------------------------------------

def test_adsiz_a_satiri_dusurulmez(cacheler):
    a = [satir("A", 2, "Anahtar"), satir("A", 3, ""), satir("A", 4, "   ")]
    b = [satir("B", 2, "Anahtar")]
    ozet = pipeline.Ozet()

    satirlar = kos(a, b, cacheler, ozet=ozet)

    assert len(satirlar) == 3, "adsiz satirlar da ciktida olmali"
    adsiz = [s for s in satirlar if not s.a.ad_norm]
    assert len(adsiz) == 2
    assert all(s.sinif == pipeline.KIRMIZI for s in adsiz)
    assert all("adi bos" in s.gerekce for s in adsiz)
    assert ozet.a_adsiz == 2


def test_adsiz_b_satiri_havuza_girmez_ama_sayilir(cacheler):
    a = [satir("A", 2, "Anahtar")]
    b = [satir("B", 2, "Anahtar"), satir("B", 3, ""), satir("B", 4, "")]
    ozet = pipeline.Ozet()

    kos(a, b, cacheler, ozet=ozet)

    assert ozet.b_adsiz == 2
    assert ozet.b_havuz == 1


def test_b_havuzu_bos_ise_cokmeden_rapor(cacheler):
    a = [satir("A", 2, "Anahtar")]
    b = [satir("B", 2, "")]

    satirlar = kos(a, b, cacheler)

    assert len(satirlar) == 1
    assert satirlar[0].sinif == pipeline.KIRMIZI


def test_bos_a_listesi(cacheler):
    assert kos([], [satir("B", 2, "Anahtar")], cacheler) == []


# --------------------------------------------------------------------------
# B havuzu tekillestirme
# --------------------------------------------------------------------------

def test_b_havuzu_normalize_ada_gore_tekillestirir():
    urunler = [
        pipeline.Urun("B", 2, "K2", "Tekli Çerçeve", "tekli cerceve"),
        pipeline.Urun("B", 3, "K1", "TEKLİ ÇERÇEVE", "tekli cerceve"),
        pipeline.Urun("B", 4, "K3", "Anahtar", "anahtar"),
    ]
    havuz = pipeline.b_havuzu(urunler)

    assert set(havuz) == {"tekli cerceve", "anahtar"}
    assert havuz["tekli cerceve"].kod == "K1", "temsilci en kucuk (kod, ad)"


def test_ayni_adli_b_satirlari_tek_aday_olur(cacheler):
    """180 renk varyanti top-10'u doldurmasin diye tekillestirme sart."""
    a = [satir("A", 2, "Tekli Çerçeve")]
    b = [satir("B", i, "Tekli Çerçeve", f"B{i}") for i in range(2, 12)]
    b.append(satir("B", 20, "Anahtar", "B20"))
    ozet = pipeline.Ozet()

    satirlar = kos(a, b, cacheler, ozet=ozet)

    adlar = [c.urun.ad for c in satirlar[0].adaylar]
    assert adlar.count("Tekli Çerçeve") == 1
    assert ozet.b_havuz == 2
    assert ozet.b_varyant_ustu == 9, "elenen varyant sayisi raporlanmali"


# --------------------------------------------------------------------------
# Fiyat farki
# --------------------------------------------------------------------------

def test_fiyat_farki_yuzdesi(cacheler):
    a = [satir("A", 2, "Anahtar", "A1", "100.00")]
    b = [satir("B", 2, "Anahtar", "B1", "112.50")]
    saglayici = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(1, "yuksek"))

    satirlar = kos(a, b, cacheler, llm_saglayici=saglayici)

    assert satirlar[0].fiyat_farki_yuzde == pytest.approx(12.5)


def test_fiyat_farki_ucuz_b_negatif(cacheler):
    a = [satir("A", 2, "Anahtar", "A1", "100.00")]
    b = [satir("B", 2, "Anahtar", "B1", "80.00")]
    saglayici = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(1, "yuksek"))

    satirlar = kos(a, b, cacheler, llm_saglayici=saglayici)

    assert satirlar[0].fiyat_farki_yuzde == pytest.approx(-20.0)


@pytest.mark.parametrize("a_fiyat,b_fiyat", [
    (None, "10.00"), ("10.00", None), (None, None), ("0.00", "10.00"),
])
def test_fiyat_farki_hesaplanamayinca_none(a_fiyat, b_fiyat):
    a = pipeline.Urun("A", 2, "A1", "x", "x",
                      fiyat=Decimal(a_fiyat) if a_fiyat else None)
    b = pipeline.Urun("B", 2, "B1", "y", "y",
                      fiyat=Decimal(b_fiyat) if b_fiyat else None)
    s = pipeline.MatchRow(a=a, b=b, sinif=pipeline.YESIL, guven="yuksek",
                          gerekce="x")
    assert s.fiyat_farki_yuzde is None


def test_b_yoksa_fiyat_farki_none(cacheler):
    a = [satir("A", 2, "Anahtar", "A1", "100.00")]
    b = [satir("B", 2, "Kablo", "B1", "50.00")]

    satirlar = kos(a, b, cacheler)   # secim yok

    assert satirlar[0].fiyat_farki_yuzde is None


# --------------------------------------------------------------------------
# LLM'e giden icerik
# --------------------------------------------------------------------------

def test_bir_a_urunu_bir_llm_cagrisi(cacheler):
    a = [satir("A", i, f"Ürün {i}") for i in range(2, 7)]
    b = [satir("B", i, f"Aday {i}") for i in range(2, 12)]
    saglayici = SahteLlmSaglayici()

    kos(a, b, cacheler, llm_saglayici=saglayici)

    assert saglayici.cagri_sayisi == 5, "aday basina degil, A urunu basina cagri"


def test_llm_promptunda_a_ve_aday_adlari_var(cacheler):
    a = [satir("A", 2, "Topraklı Priz", "A1", "100.00")]
    b = [satir("B", 2, "Kapaklı Topraklı Priz", "B1", "90.00")]
    saglayici = SahteLlmSaglayici()

    kos(a, b, cacheler, llm_saglayici=saglayici)

    _sistem, kullanici = saglayici.cagrilan[0]
    assert "Topraklı Priz" in kullanici
    assert "Kapaklı Topraklı Priz" in kullanici
    assert "A1" in kullanici and "B1" in kullanici


def test_ikinci_kosuda_api_cagrisi_sifir(cacheler):
    a = [satir("A", 2, "Anahtar")]
    b = [satir("B", 2, "Anahtar")]

    e1, l1 = SahteEmbedSaglayici(), SahteLlmSaglayici()
    kos(a, b, cacheler, embed_saglayici=e1, llm_saglayici=l1)
    assert e1.cagri_sayisi == 1 and l1.cagri_sayisi == 1

    e2, l2 = SahteEmbedSaglayici(), SahteLlmSaglayici()
    ozet = pipeline.Ozet()
    kos(a, b, cacheler, embed_saglayici=e2, llm_saglayici=l2, ozet=ozet)

    assert e2.cagri_sayisi == 0 and l2.cagri_sayisi == 0
    assert ozet.embed_sayac.api_metin == 0
    assert ozet.llm_sayac.api_cagrisi == 0


# --------------------------------------------------------------------------
# Ozet
# --------------------------------------------------------------------------

def test_ozet_sayilari_tutar(cacheler):
    def guvene_gore(_s, kullanici):
        if "Yeşil" in kullanici:
            return cevap(1, "yuksek")
        if "Sarı" in kullanici:
            return cevap(1, "orta")
        return cevap(None, "dusuk")

    a = [satir("A", 2, "Yeşil"), satir("A", 3, "Sarı"), satir("A", 4, "Kırmızı")]
    b = [satir("B", 2, "Aday")]
    ozet = pipeline.Ozet()

    satirlar = kos(a, b, cacheler,
                   llm_saglayici=SahteLlmSaglayici(cevap_ver=guvene_gore),
                   ozet=ozet)

    assert (ozet.yesil, ozet.sari, ozet.kirmizi) == (1, 1, 1)
    assert ozet.yesil + ozet.sari + ozet.kirmizi == len(satirlar)
    assert ozet.secim_yok == 1


def test_determinizm(cacheler, tmp_path):
    """Ayni girdi ayni cikti: aday siralamasi kararli olmali."""
    a = [satir("A", 2, "Anahtar")]
    b = [satir("B", i, f"Ürün {i}") for i in range(2, 12)]

    ilk = kos(a, b, cacheler)
    ikinci = pipeline.run(
        a, b, CFG,
        embed_saglayici=SahteEmbedSaglayici(),
        llm_saglayici=SahteLlmSaglayici(),
        embed_cache=EmbedCache(tmp_path / "e2.sqlite"),
        llm_cache=llm.Cache(tmp_path / "l2.sqlite"),
    )

    assert ([c.urun.ad for c in ilk[0].adaylar]
            == [c.urun.ad for c in ikinci[0].adaylar])


def test_top_k_esitlikte_kararli():
    benzerlik = np.array([[0.5, 0.5, 0.5, 0.9]])
    ilk = pipeline._top_k(benzerlik, 3)
    ikinci = pipeline._top_k(benzerlik, 3)

    assert list(ilk[0]) == list(ikinci[0])
    assert ilk[0][0] == 3, "en yuksek once gelmeli"


# --------------------------------------------------------------------------
# Fiyat orani korumasi  (deterministik, LLM'e sorulmaz)
# --------------------------------------------------------------------------

def _u(fiyat: str | None) -> pipeline.Urun:
    return pipeline.Urun("K", 2, "K1", "ad", "ad",
                         fiyat=Decimal(fiyat) if fiyat else None)


def test_fiyat_orani_hesabi():
    assert pipeline.fiyat_orani(_u("100"), _u("300")) == pytest.approx(3.0)
    # Yon onemsiz: pahali olan A da olabilir B de.
    assert pipeline.fiyat_orani(_u("300"), _u("100")) == pytest.approx(3.0)


@pytest.mark.parametrize("a,b", [(None, "10"), ("10", None), ("0", "10")])
def test_fiyat_orani_eksik_veride_none(a, b):
    assert pipeline.fiyat_orani(_u(a), _u(b)) is None


def test_koruma_yuksek_guveni_ortaya_ceker():
    """Olculen vaka: F Konnektor (aparat) -> Tekli Uydu Prizi (komple urun)."""
    guven, gerekce = pipeline.fiyat_orani_korumasi(
        "yuksek", "ayni ürün", _u("35"), _u("378"), 3.0)

    assert guven == "orta"
    assert "fiyat oranı" in gerekce and "10.8 kat" in gerekce
    assert gerekce.startswith("ayni ürün"), "LLM gerekcesi korunmali"


def test_koruma_esik_altinda_dokunmaz():
    guven, gerekce = pipeline.fiyat_orani_korumasi(
        "yuksek", "ayni ürün", _u("100"), _u("250"), 3.0)

    assert guven == "yuksek" and gerekce == "ayni ürün"


def test_koruma_guveni_yukari_cekmez():
    """Koruma tek yonlu: guven asagi ceker, yukari cekmez."""
    guven, _ = pipeline.fiyat_orani_korumasi(
        "dusuk", "x", _u("10"), _u("1000"), 3.0)
    assert guven == "dusuk"


def test_koruma_orta_guvende_not_duser_ama_sinifi_degistirmez():
    guven, gerekce = pipeline.fiyat_orani_korumasi(
        "orta", "belki", _u("10"), _u("100"), 3.0)
    assert guven == "orta"
    assert "fiyat oranı" in gerekce, "insan sebebini sarida da gormeli"


def test_koruma_fiyatsiz_tarafta_uygulanmaz():
    guven, gerekce = pipeline.fiyat_orani_korumasi(
        "yuksek", "x", _u("100"), _u(None), 3.0)
    assert guven == "yuksek" and gerekce == "x"


def test_koruma_kapatilabilir():
    guven, gerekce = pipeline.fiyat_orani_korumasi(
        "yuksek", "x", _u("10"), _u("1000"), None)
    assert guven == "yuksek" and gerekce == "x"


def test_koruma_secim_yokken_uygulanmaz():
    guven, gerekce = pipeline.fiyat_orani_korumasi(
        "dusuk", "hiçbiri", _u("100"), None, 3.0)
    assert guven == "dusuk" and gerekce == "hiçbiri"


def test_koruma_boru_hattinda_yesili_sariya_ceker(cacheler):
    a = [satir("A", 2, "F Konnektör", "A1", "35.00")]
    b = [satir("B", 2, "Tekli Uydu Prizi F Konnektörlü", "B1", "378.00")]
    saglayici = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(1, "yuksek"))
    cfg = {**CFG, "korumalar": {"fiyat_orani_max": 3.0}}
    ozet = pipeline.Ozet()

    satirlar = kos(a, b, cacheler, llm_saglayici=saglayici, cfg=cfg, ozet=ozet)

    assert satirlar[0].sinif == pipeline.SARI, "yesilde kalmamali"
    assert "fiyat oranı" in satirlar[0].gerekce
    assert ozet.fiyat_orani_dusen == 1


def test_koruma_esigi_configten_okunur(cacheler):
    a = [satir("A", 2, "Anahtar", "A1", "100.00")]
    b = [satir("B", 2, "Anahtar", "B1", "250.00")]
    saglayici = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(1, "yuksek"))

    gevsek = kos(a, b, cacheler, llm_saglayici=saglayici,
                 cfg={**CFG, "korumalar": {"fiyat_orani_max": 3.0}})
    assert gevsek[0].sinif == pipeline.YESIL

    e2, l2 = cacheler
    siki = pipeline.run(a, b, {**CFG, "korumalar": {"fiyat_orani_max": 2.0}},
                        embed_saglayici=SahteEmbedSaglayici(),
                        llm_saglayici=saglayici, embed_cache=e2, llm_cache=l2)
    assert siki[0].sinif == pipeline.SARI


# --------------------------------------------------------------------------
# Cakisma korumasi  (deterministik, LLM'e sorulmaz)
# --------------------------------------------------------------------------

def _mr(a_kod: str, b_ad: str | None, guven: str, cosine: float | None = 0.9,
        a_ad: str | None = None) -> pipeline.MatchRow:
    b = (pipeline.Urun("B", 2, "B1", b_ad, b_ad.lower()) if b_ad else None)
    sinif = {"yuksek": pipeline.YESIL, "orta": pipeline.SARI}.get(
        guven, pipeline.KIRMIZI)
    ad = a_ad if a_ad is not None else f"Ürün {a_kod}"
    return pipeline.MatchRow(
        a=pipeline.Urun("A", 2, a_kod, ad, ad.lower()),
        b=b, sinif=sinif, guven=guven, gerekce="LLM gerekçesi", cosine=cosine)


def test_cakismada_en_yuksek_cosine_yesil_kalir():
    """Olculen vaka: 'Light Anahtar' ve 'Isikli Light Anahtar' ayni B'ye."""
    satirlar = [_mr("A1", "Işıklı Anahtar", "yuksek", 0.80,
                    a_ad="Light Anahtar"),
                _mr("A2", "Işıklı Anahtar", "yuksek", 0.95,
                    a_ad="Işıklı Light Anahtar")]

    yeni = pipeline.cakisma_korumasi(satirlar)

    assert yeni[1].guven == "yuksek" and yeni[1].sinif == pipeline.YESIL
    assert yeni[0].guven == "orta" and yeni[0].sinif == pipeline.SARI
    assert yeni[0].cakisma_dusen and not yeni[1].cakisma_dusen


def test_AYNI_ADLI_A_URUNLERI_CAKISMA_SAYILMAZ():
    """A'da ayni urun birden fazla renk grubunda; hepsi ayni B'ye baglanir.

    Olculdu: 12 cakisma grubunun 11'i buydu. Cakisma sayilirsa 14 DOGRU
    satir yesilden sariya duser ve tek bir yanlis bile duzelmez.
    """
    satirlar = [_mr("A1", "Vavien", "yuksek", 0.95, a_ad="Vavien"),
                _mr("A2", "Vavien", "yuksek", 0.90, a_ad="Vavien"),
                _mr("A3", "Vavien", "yuksek", 0.85, a_ad="Vavien")]

    yeni = pipeline.cakisma_korumasi(satirlar)

    assert all(s.guven == "yuksek" for s in yeni), \
        "ayni urunun renk varyantlari birbirini dusurmemeli"
    assert all(not s.cakisma_dusen for s in yeni)
    assert all("aynı B" not in s.gerekce for s in yeni)


def test_kazanan_ad_butun_renk_varyantlariyla_yesil_kalir():
    """Kazanan bir SATIR degil bir AD; o adin varyantlari birlikte kalir."""
    satirlar = [_mr("A1", "Priz", "yuksek", 0.95, a_ad="Topraklı Priz"),
                _mr("A2", "Priz", "yuksek", 0.94, a_ad="Topraklı Priz"),
                _mr("A3", "Priz", "yuksek", 0.80, a_ad="Kablo Bağı")]

    yeni = pipeline.cakisma_korumasi(satirlar)

    assert yeni[0].guven == "yuksek" and yeni[1].guven == "yuksek"
    assert yeni[2].guven == "orta" and yeni[2].cakisma_dusen


def test_cakisma_notu_butun_gruba_yazilir():
    satirlar = [_mr("A1", "Priz", "yuksek", 0.9, a_ad="Bir"),
                _mr("A2", "Priz", "yuksek", 0.8, a_ad="İki"),
                _mr("A3", "Priz", "orta", 0.7, a_ad="Üç")]

    yeni = pipeline.cakisma_korumasi(satirlar)

    for s in yeni:
        assert "3 ürün aynı B'yi seçti" in s.gerekce
        assert s.gerekce.startswith("LLM gerekçesi"), "LLM gerekcesi korunmali"
        assert s.cakisma == 3


def test_cakisma_notu_farkli_ADLARI_sayar():
    """N = farkli A urunu sayisi, satir sayisi degil."""
    satirlar = [_mr("A1", "Priz", "yuksek", 0.9, a_ad="Bir"),
                _mr("A2", "Priz", "orta", 0.8, a_ad="Bir"),
                _mr("A3", "Priz", "orta", 0.7, a_ad="İki")]

    yeni = pipeline.cakisma_korumasi(satirlar)

    assert all("2 ürün aynı B'yi seçti" in s.gerekce for s in yeni)


def test_cakisma_yoksa_dokunulmaz():
    satirlar = [_mr("A1", "Priz", "yuksek"), _mr("A2", "Anahtar", "yuksek")]

    yeni = pipeline.cakisma_korumasi(satirlar)

    assert all(s.guven == "yuksek" for s in yeni)
    assert all("aynı B" not in s.gerekce for s in yeni)
    assert all(s.cakisma == 0 for s in yeni)


def test_cakismada_tek_yuksek_varsa_dusmez():
    """Rakip yoksa yesil kalir; not yine de dusulur."""
    satirlar = [_mr("A1", "Priz", "yuksek", 0.7, a_ad="Bir"),
                _mr("A2", "Priz", "orta", 0.9, a_ad="İki")]

    yeni = pipeline.cakisma_korumasi(satirlar)

    assert yeni[0].guven == "yuksek", "tek 'yuksek' rakipsiz, dusmemeli"
    assert yeni[1].guven == "orta" and not yeni[1].cakisma_dusen
    assert "2 ürün aynı B'yi seçti" in yeni[0].gerekce


def test_cakisma_guveni_yukari_cekmez():
    satirlar = [_mr("A1", "Priz", "orta", 0.9, a_ad="Bir"),
                _mr("A2", "Priz", "orta", 0.8, a_ad="İki")]

    yeni = pipeline.cakisma_korumasi(satirlar)

    assert all(s.guven == "orta" for s in yeni)
    assert not any(s.cakisma_dusen for s in yeni)


def test_cakisma_eslesmesiz_satirlari_gruplamaz():
    """B'si olmayan satirlar birbiriyle cakismaz."""
    satirlar = [_mr("A1", None, "dusuk"), _mr("A2", None, "dusuk")]

    yeni = pipeline.cakisma_korumasi(satirlar)

    assert all(s.cakisma == 0 for s in yeni)


def test_cakisma_idempotent():
    """Iki kez cagrilirsa not tekrarlanmaz (run + yeniden_dene)."""
    satirlar = [_mr("A1", "Priz", "yuksek", 0.9, a_ad="Bir"),
                _mr("A2", "Priz", "yuksek", 0.8, a_ad="İki")]

    bir = pipeline.cakisma_korumasi(satirlar)
    iki = pipeline.cakisma_korumasi(bir)

    for s in iki:
        assert s.gerekce.count("aynı B'yi seçti") == 1
    assert [s.guven for s in iki] == [s.guven for s in bir]


def test_cakisma_esitlikte_deterministik():
    satirlar = [_mr("A2", "Priz", "yuksek", 0.9, a_ad="Bir"),
                _mr("A1", "Priz", "yuksek", 0.9, a_ad="İki")]

    ilk = pipeline.cakisma_korumasi(satirlar)
    ikinci = pipeline.cakisma_korumasi(list(satirlar))

    assert [s.guven for s in ilk] == [s.guven for s in ikinci]
    # Esitlikte A urun kodu kucuk olan kazanir.
    assert ilk[1].guven == "yuksek" and ilk[0].guven == "orta"


def test_cakisma_boru_hattinda_uygulanir(cacheler):
    a = [satir("A", 2, "Light Anahtar", "A1"),
         satir("A", 3, "Işıklı Light Anahtar", "A2")]
    b = [satir("B", 2, "Işıklı Anahtar", "B1")]
    saglayici = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(1, "yuksek"))
    ozet = pipeline.Ozet()

    satirlar = kos(a, b, cacheler, llm_saglayici=saglayici, ozet=ozet)

    yesiller = [s for s in satirlar if s.sinif == pipeline.YESIL]
    assert len(yesiller) == 1, "ikisi birden yesil kalamaz"
    assert ozet.cakisma_dusen == 1 and ozet.cakisan_b == 1


# --------------------------------------------------------------------------
# Yeniden deneme
# --------------------------------------------------------------------------

def _patla(_sistem, _kullanici):
    raise RuntimeError("HTTP 500")


def test_yeniden_deneme_basarili_olursa_satir_duzelir(cacheler):
    durum = {"patla": True}

    def bazen(_s, _k):
        if durum["patla"]:
            raise RuntimeError("HTTP 500")
        return cevap(1, "yuksek")

    a = [satir("A", 2, "Anahtar", "A1")]
    b = [satir("B", 2, "Anahtar", "B1")]
    ozet = pipeline.Ozet()
    saglayici = SahteLlmSaglayici(cevap_ver=bazen)

    satirlar = kos(a, b, cacheler, llm_saglayici=saglayici, ozet=ozet)
    assert satirlar[0].hata and satirlar[0].sinif == pipeline.KIRMIZI

    durum["patla"] = False
    yeni = pipeline.yeniden_dene(satirlar, CFG, llm_saglayici=saglayici,
                                 llm_cache=cacheler[1], ozet=ozet)

    assert not yeni[0].hata
    assert yeni[0].sinif == pipeline.YESIL and yeni[0].b is not None
    assert ozet.llm_ikinci_deneme == 1 and ozet.llm_kalici_hata == 0
    assert ozet.yesil == 1 and ozet.kirmizi == 0, "sayimlar guncellenmeli"


def test_yeniden_denemede_de_patlarsa_hata_kalir(cacheler):
    a = [satir("A", 2, "Anahtar")]
    b = [satir("B", 2, "Anahtar")]
    ozet = pipeline.Ozet()
    saglayici = SahteLlmSaglayici(cevap_ver=_patla)

    satirlar = kos(a, b, cacheler, llm_saglayici=saglayici)
    yeni = pipeline.yeniden_dene(satirlar, CFG, llm_saglayici=saglayici,
                                 llm_cache=cacheler[1], ozet=ozet)

    assert yeni[0].sinif == pipeline.KIRMIZI
    assert yeni[0].hata, "'eslesme yok' degil, HATA olarak kalmali"
    assert ozet.llm_kalici_hata == 1


def test_yeniden_deneme_sadece_hatalilari_dener(cacheler):
    def bir_tanesi_patlasin(_s, kullanici):
        if "Ürün 1" in kullanici:
            raise RuntimeError("HTTP 500")
        return cevap(1, "yuksek")

    a = [satir("A", i + 2, f"Ürün {i}") for i in range(4)]
    b = [satir("B", 2, "Aday")]
    saglayici = SahteLlmSaglayici(cevap_ver=bir_tanesi_patlasin)

    satirlar = kos(a, b, cacheler, llm_saglayici=saglayici)
    onceki = saglayici.cagri_sayisi
    pipeline.yeniden_dene(satirlar, CFG, llm_saglayici=saglayici,
                          llm_cache=cacheler[1])

    assert saglayici.cagri_sayisi - onceki == 1, "sadece hatali satir denenmeli"


def test_adsiz_satir_yeniden_denenmez(cacheler):
    a = [satir("A", 2, "")]
    b = [satir("B", 2, "Anahtar")]
    saglayici = SahteLlmSaglayici()

    satirlar = kos(a, b, cacheler, llm_saglayici=saglayici)
    onceki = saglayici.cagri_sayisi
    yeni = pipeline.yeniden_dene(satirlar, CFG, llm_saglayici=saglayici,
                                 llm_cache=cacheler[1])

    assert saglayici.cagri_sayisi == onceki, \
        "kaynak veri sorunu; tekrar denemek bir sey degistirmez"
    assert yeni[0].hata == "urun adi bos"


def test_hatasiz_kosuda_yeniden_deneme_bos_gecer(cacheler):
    a = [satir("A", 2, "Anahtar")]
    b = [satir("B", 2, "Anahtar")]
    saglayici = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(1, "yuksek"))

    satirlar = kos(a, b, cacheler, llm_saglayici=saglayici)
    onceki = saglayici.cagri_sayisi
    yeni = pipeline.yeniden_dene(satirlar, CFG, llm_saglayici=saglayici,
                                 llm_cache=cacheler[1])

    assert saglayici.cagri_sayisi == onceki
    assert [s.b.ad for s in yeni] == [s.b.ad for s in satirlar]


def test_yeniden_deneme_aday_sirasini_korur(cacheler):
    """Cache anahtari siraya duyarli; yeniden kurulan istek ayni olmali.

    Sira bozulursa donen indeks baska bir urune isaret eder - sessiz ve
    tespit edilmesi zor bir hata.
    """
    a = [satir("A", 2, "Anahtar")]
    b = [satir("B", i, f"Aday {i}", f"B{i}") for i in range(2, 6)]

    satirlar = kos(a, b, cacheler,
                   llm_saglayici=SahteLlmSaglayici(cevap_ver=_patla))
    ilk_adaylar = [c.urun.ad for c in satirlar[0].adaylar]

    tekrar = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(1, "yuksek"))
    yeni = pipeline.yeniden_dene(satirlar, CFG, llm_saglayici=tekrar,
                                 llm_cache=cacheler[1])

    # Prompt'taki numarali satirlar saklanan aday sirasiyla ayni olmali.
    _sistem, kullanici = tekrar.cagrilan[0]
    promptaki = [s.strip().split(". ", 1)[1].split("   (")[0]
                 for s in kullanici.splitlines()
                 if s.strip()[:1].isdigit() and ". " in s]
    assert promptaki == ilk_adaylar

    assert [c.urun.ad for c in yeni[0].adaylar] == ilk_adaylar
    assert yeni[0].b.ad == ilk_adaylar[0], "1. secim 1. adaya karsilik gelmeli"
