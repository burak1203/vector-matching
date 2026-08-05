# -*- coding: utf-8 -*-
"""eval/evaluate.py testleri.

Odak esik taramasi: bu fonksiyonun urettigi sayi config.yaml'a esik olarak
girmeye aday. Sessizce yanlis olursa kimse fark etmez - "yesil precision 1.0"
diye rapor edilen bir esik yanlis eslesmeleri toplu onaya sokar. Bu yuzden
kisitlar sentetik veriyle tek tek cakiliyor.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

PROJE_KOKU = Path(__file__).resolve().parent.parent

# eval/ paket degil (icinde __init__.py yok, CLAUDE.md dizin yapisi oyle);
# calistirilabilir betik olarak yazildi. Testte dosyadan yukluyoruz.
_spec = importlib.util.spec_from_file_location(
    "evaluate", PROJE_KOKU / "eval" / "evaluate.py")
assert _spec and _spec.loader
evaluate = importlib.util.module_from_spec(_spec)
sys.modules["evaluate"] = evaluate
_spec.loader.exec_module(evaluate)

ESLESIR = evaluate.ESLESIR
ESLESMEZ = evaluate.ESLESMEZ
KARARSIZ = evaluate.KARARSIZ


# --------------------------------------------------------------------------
# esik_tara - kisitlar
# --------------------------------------------------------------------------


def test_ayrik_dagilimda_temiz_esik_bulunur():
    # Pozitifler 90+, negatifler 60-, arada bosluk var.
    ciftler = [(95.0, True), (92.0, True), (90.0, True),
               (60.0, False), (55.0, False), (40.0, False)]
    secim = evaluate.esik_tara(ciftler, 0)

    assert secim.yesil == 90.0
    assert secim.yesil_n == 3
    assert secim.yesil_yanlis == 0
    assert secim.yesil_precision == 1.0
    assert secim.sari_n == 0          # arada hicbir sey yok
    assert secim.kirmizi_n == 3
    assert secim.kacan_eslesme == 0


def test_ic_ice_dagilimda_yesil_bant_kurulamaz():
    # En yuksek skor bir NEGATIFTE - gercek veride olan tam olarak bu.
    ciftler = [(100.0, False), (100.0, True), (80.0, True), (50.0, False)]
    secim = evaluate.esik_tara(ciftler, 0)

    assert secim.yesil is None, "yanlis eslesme tepede iken yesil bant olmamali"
    assert secim.yesil_n == 0
    assert secim.kacan_eslesme == 0


def test_yesilde_tek_yanlis_bile_kabul_edilmez():
    # 90'da bir negatif var; 95'te sadece pozitif. Esik 95 olmali, 90 degil.
    ciftler = [(95.0, True), (90.0, False), (90.0, True), (10.0, False)]
    secim = evaluate.esik_tara(ciftler, 0)

    assert secim.yesil == 95.0
    assert secim.yesil_n == 1
    assert secim.yesil_yanlis == 0


def test_hicbir_eslesir_kirmiziya_dusmez():
    ciftler = [(95.0, True), (30.0, True), (20.0, False), (10.0, False)]
    secim = evaluate.esik_tara(ciftler, 0)

    assert secim.kacan_eslesme == 0
    assert secim.sari is not None and secim.sari <= 30.0
    assert secim.yakalanan == secim.toplam_pozitif


def test_kayip_izni_pozitif_ile_negatif_ic_iceyken_ise_yarar():
    # Pozitif (40) iki negatifin (50, 30) ARASINDA; kayba izin verilmeden
    # sari bant o pozitifi tasimak zorunda.
    ciftler = [(95.0, True), (50.0, False), (40.0, True), (30.0, False)]
    sifir = evaluate.esik_tara(ciftler, 0)
    birer = evaluate.esik_tara(ciftler, 1)

    assert sifir.kacan_eslesme == 0
    assert birer.kacan_eslesme == 1
    assert birer.kirmizi_n > sifir.kirmizi_n
    assert birer.sari_n < sifir.sari_n


def test_kayip_izni_gereksizse_kullanilmaz():
    # Kayip izni VAR ama kaybetmeye gerek yok: optimizer bedava kayip almamali.
    ciftler = [(95.0, True), (30.0, True), (20.0, False), (10.0, False)]
    secim = evaluate.esik_tara(ciftler, 1)

    assert secim.sari_n == 0
    assert secim.kacan_eslesme == 0, "kaybetmeden sifir sari mumkunken kaybetme"


def test_sinirsiz_kayip_degenerasyonu_gosterir():
    # Kullanicinin literal istegi ("sari satiri minimize et") kisitsiz
    # birakilirsa: yesil bant kurulamayan bir sette butun eslesmeler
    # kirmiziya dusuruluyor ve insana neredeyse hicbir sey gitmiyor.
    ciftler = [(100.0, False), (95.0, True), (80.0, True), (10.0, False)]
    sifir = evaluate.esik_tara(ciftler, 0)
    sinirsiz = evaluate.esik_tara(ciftler, -1)

    assert sifir.yesil is None, "tepedeki negatif yesil bandi engellemeli"
    assert sinirsiz.sari_n < sifir.sari_n
    assert sinirsiz.kacan_eslesme == sinirsiz.toplam_pozitif


def test_sari_bandi_her_zaman_sifira_inmez():
    """Yesil kurulamiyorsa en yuksek skorlu satir(lar) sariya takili kalir.

    Rapordaki 'sinirsiz' satiri bunu soyluyor; 'sari 0'a iner' demek yanlis
    olurdu, en yuksek skoru tasiyan satirlar hep sarida kalir.
    """
    ciftler = [(100.0, False), (100.0, False), (95.0, True)]
    secim = evaluate.esik_tara(ciftler, -1)

    assert secim.yesil is None
    assert secim.sari_n == 2, "100'de takili iki satir sariya kaliyor"


def test_bos_girdi_cokmez():
    secim = evaluate.esik_tara([], 0)
    assert secim.yesil is None and secim.yesil_n == 0 == secim.sari_n


def test_sadece_pozitif_ise_hepsi_yesil():
    secim = evaluate.esik_tara([(90.0, True), (70.0, True)], 0)
    assert secim.yesil == 70.0
    assert secim.yesil_n == 2
    assert secim.sari_n == 0 and secim.kirmizi_n == 0


def test_sadece_negatif_ise_yesil_yok():
    secim = evaluate.esik_tara([(90.0, False), (70.0, False)], 0)
    assert secim.yesil is None
    assert secim.yesil_n == 0


def test_pay_ve_onerilen_esik_araligin_ortasi():
    ciftler = [(95.0, True), (90.0, True), (80.0, False)]
    secim = evaluate.esik_tara(ciftler, 0)

    assert secim.yesil == 90.0
    assert secim.yesil_alt == 80.0
    assert secim.yesil_pay == pytest.approx(10.0)
    # Esigi gozlenen skora cakmak kirilgan; aralik ortasi oneriliyor.
    assert secim.yesil_onerilen == pytest.approx(85.0)


def test_esik_araligi_ayni_bolunmeyi_verir():
    """Onerilen esik ile bulunan esik ayni satirlari yesile koymali."""
    ciftler = [(95.0, True), (90.0, True), (80.0, False), (20.0, False)]
    secim = evaluate.esik_tara(ciftler, 0)
    onerilen = secim.yesil_onerilen

    assert (sum(1 for s, _ in ciftler if s >= onerilen) == secim.yesil_n)


# --------------------------------------------------------------------------
# Etiket kanoniklestirme
# --------------------------------------------------------------------------


@pytest.mark.parametrize("ham,beklenen", [
    ("EŞLEŞİR", ESLESIR),
    ("EŞLEŞMEZ", ESLESMEZ),
    ("EMİN DEĞİLİM", KARARSIZ),
    ("KARARSIZ", KARARSIZ),          # dosyada gercekten boyle yazilmis
    ("kararsız", KARARSIZ),
    ("eşleşir", ESLESIR),
    ("", ""),
])
def test_etiket_kanoniklestirme(ham, beklenen):
    assert evaluate._kanoniklestir(ham)[0] == beklenen


def test_kanonik_olmayan_yazim_isaretlenir():
    _, birebir = evaluate._kanoniklestir("KARARSIZ")
    assert birebir is False, "acilir liste disi yazim sessizce gecmemeli"

    _, birebir = evaluate._kanoniklestir("EŞLEŞİR")
    assert birebir is True


def test_taninmayan_etiket_tahmin_edilmez():
    kanonik, _ = evaluate._kanoniklestir("belki olabilir")
    assert kanonik == "", "anlasilmayan etiket bir sinifa atanmamali"


# --------------------------------------------------------------------------
# Dagilim
# --------------------------------------------------------------------------


def test_dagilim_bos_ve_tekil():
    assert evaluate.Dagilim.hesapla([]).n == 0
    tek = evaluate.Dagilim.hesapla([42.0])
    assert (tek.n, tek.en_kucuk, tek.medyan, tek.en_buyuk) == (1, 42.0, 42.0, 42.0)


def test_dagilim_siralar():
    d = evaluate.Dagilim.hesapla([100, 0, 50, 25, 75])
    assert d.en_kucuk == 0 and d.en_buyuk == 100 and d.medyan == 50


# --------------------------------------------------------------------------
# Saglik kontrolu - EtiketSatiri uzerinden
# --------------------------------------------------------------------------


def _satir(urun: str, rutbe: int, karar: str, skor: float = 90.0,
           a_ad: str = "urun", satir_no: int = 2) -> "evaluate.EtiketSatiri":
    return evaluate.EtiketSatiri(
        satir_no=satir_no, cift_id=f"{urun}-{rutbe}", urun_id=urun, rutbe=rutbe,
        a_grup="G", a_urun_kodu="K", a_urun_adi=a_ad, b_referans="R",
        b_urun_adi="b", skor=skor, karar=karar, ham_karar=karar, gerekce="")


def test_saglik_sifir_ve_coklu_eslesir_sayar():
    satirlar = [
        _satir("0001", 1, ESLESMEZ), _satir("0001", 2, ESLESMEZ),
        _satir("0002", 1, ESLESIR), _satir("0002", 2, ESLESMEZ),
        _satir("0003", 1, ESLESIR), _satir("0003", 2, ESLESIR),
    ]
    rapor = evaluate.saglik_kontrolu(satirlar, [])

    assert rapor.urun_sayisi == 3
    assert rapor.sifir_eslesir == 1
    assert rapor.tek_eslesir == 1
    assert rapor.coklu_eslesir == 1


def test_saglik_sadece_kararsiz_ayri_sayilir():
    satirlar = [_satir("0001", 1, KARARSIZ), _satir("0001", 2, ESLESMEZ)]
    rapor = evaluate.saglik_kontrolu(satirlar, [])

    assert rapor.sifir_eslesir == 1
    assert rapor.sadece_kararsiz == 1, "karar askida olan urun ayri gorulmeli"


def test_saglik_bos_karar_satir_numarasiyla_bildirilir():
    satirlar = [_satir("0001", 1, ESLESIR, satir_no=7),
                _satir("0001", 2, "", satir_no=8)]
    rapor = evaluate.saglik_kontrolu(satirlar, [])

    assert rapor.bos_karar == [8]


def test_saglik_tekrarlanan_ad_sayar():
    satirlar = [_satir("0001", 1, ESLESMEZ, a_ad="Priz"),
                _satir("0002", 1, ESLESMEZ, a_ad="Priz"),
                _satir("0003", 1, ESLESMEZ, a_ad="Anahtar")]
    rapor = evaluate.saglik_kontrolu(satirlar, [])

    assert rapor.tekrarlanan_ad == 2      # ayni ada dusen urun sayisi
    assert rapor.tekrarlanan_ad_cesidi == 1   # kac farkli ad


# --------------------------------------------------------------------------
# Baseline
# --------------------------------------------------------------------------


def test_baseline_top1_ve_top3():
    satirlar = [
        # rutbe 1 dogru -> hem top1 hem top3
        _satir("0001", 1, ESLESIR), _satir("0001", 2, ESLESMEZ),
        # rutbe 3 dogru -> sadece top3
        _satir("0002", 1, ESLESMEZ), _satir("0002", 3, ESLESIR),
        # hic dogru yok
        _satir("0003", 1, ESLESMEZ), _satir("0003", 2, ESLESMEZ),
    ]
    b = evaluate.fuzzy_baseline(satirlar)

    assert b.urun_sayisi == 3
    assert b.top1_dogru == 1
    assert b.top3_bulunan == 2
    assert b.rutbe_dagilimi == {1: 1, 3: 1}


def test_baseline_kararsiz_metrikten_cikar_ama_askida_sayilir():
    satirlar = [_satir("0001", 1, KARARSIZ), _satir("0001", 2, ESLESMEZ)]
    b = evaluate.fuzzy_baseline(satirlar)

    assert b.top1_dogru == 0
    assert b.top3_bulunan == 0
    assert b.top3_askida == 1
    # KARARSIZ satiri skor dagilimlarina girmemeli
    assert b.pozitif_dagilim.n == 0
    assert b.negatif_dagilim.n == 1


# --------------------------------------------------------------------------
# Gercek dosya - varsa uctan uca
# --------------------------------------------------------------------------

GOLD = PROJE_KOKU / "data" / "labeled" / "gold_v1.xlsx"
gercek_gold = pytest.mark.skipif(
    not GOLD.is_file(), reason=f"etiketli set yok: {GOLD}")


@gercek_gold
def test_gercek_set_okunur_ve_rapor_uretilir():
    from src.config import bolum, load_config
    from src.normalize import Sozlukler

    satirlar, uyarilar = evaluate.etiketleri_oku(GOLD)
    assert satirlar

    sozlukler = Sozlukler.from_config(bolum(load_config(), "normalizasyon"))
    metin = evaluate.rapor_uret(GOLD, satirlar, uyarilar, sozlukler)

    for bolum_basligi in ("1. SAGLIK KONTROLU", "2. SADECE-FUZZY",
                          "3. ESIK TARAMASI", "4. OLCUT KARSILASTIRMASI",
                          "5. ADAY URETIMI", "6. SONUC"):
        assert bolum_basligi in metin


@gercek_gold
def test_gercek_sette_her_urunun_aday_sayisi_esit():
    satirlar, _ = evaluate.etiketleri_oku(GOLD)
    gruplar = evaluate.urunlere_grupla(satirlar)
    adet = {len(v) for v in gruplar.values()}
    assert len(adet) == 1, f"A urunleri farkli sayida aday tasiyor: {adet}"


def test_eksik_sutunlu_dosya_reddedilir(tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    wb.active.append(["cift_id", "karar"])   # digerleri yok
    yol = tmp_path / "bozuk.xlsx"
    wb.save(yol)

    with pytest.raises(evaluate.EtiketDosyasiHatasi) as hata:
        evaluate.etiketleri_oku(yol)
    assert "a_urun_adi" in str(hata.value)


def test_olmayan_dosya_sessizce_bos_donmez(tmp_path):
    with pytest.raises(evaluate.EtiketDosyasiHatasi):
        evaluate.etiketleri_oku(tmp_path / "yok.xlsx")


# --------------------------------------------------------------------------
# Bolum 5: aday uretimi  (API'ye cikilmaz - vektorler elle veriliyor)
# --------------------------------------------------------------------------

import numpy as np  # noqa: E402  (yukaridaki importlar sys.path'i kuruyor)


def _u(kod: str, ad_norm: str, grup: str = "G") -> "evaluate.Urun":
    return evaluate.Urun(kod=kod, grup=grup, ad=ad_norm, ad_norm=ad_norm)


def test_b_havuzu_normalize_ada_gore_tekillestirir():
    urunler = [_u("K2", "tekli cerceve"), _u("K1", "tekli cerceve"),
               _u("K3", "anahtar")]
    havuz = evaluate.b_havuzu(urunler)

    assert set(havuz) == {"tekli cerceve", "anahtar"}
    assert havuz["tekli cerceve"].kod == "K1", "temsilci en kucuk (kod, ad)"


def _havuz(*adlar: str) -> dict:
    """Ad -> temsilci Urun. Kodlar ada gore uretilir (deterministik siralama)."""
    return {ad: _u(f"K{i:02d}", ad) for i, ad in enumerate(sorted(adlar))}


def test_fuzzy_siralamasi_beraberligi_token_sort_ile_bozar():
    """Alt kume artefakti SADECE beraberlikte duzelir.

    "priz" ve "topraklı priz" ikisi de A'nin alt kumesi -> token_set 100.
    Beraberligi token_sort_ratio bozar ve uzun/dogru olani one alir.
    """
    a = [_u("A1", "topraklı priz")]
    havuz = _havuz("priz", "topraklı priz")

    adaylar = evaluate.fuzzy_adaylari(a, havuz, 2)["A1"]

    assert adaylar[0].b_ad_norm == "topraklı priz"
    assert adaylar[0].skor == 100 and adaylar[1].skor == 100


def test_alt_kume_artefakti_beraberlik_yoksa_DUZELMEZ():
    """Bilinen sinir: skorlar esit degilse yanlis aday ustte kalir.

    "isikli light anahtar" vs "anahtar"                -> token_set 100
    "isikli light anahtar" vs "isikli anahtar klipsli" -> token_set  82.4
    100 > 82.4 oldugu icin ikincil anahtar hic devreye girmiyor. Bu testin
    varlik sebebi: kod yorumunda bu sinirin fazla iyimser anlatilmamasi.
    """
    a = [_u("A1", "isikli light anahtar")]
    havuz = _havuz("anahtar", "isikli anahtar klipsli")

    adaylar = evaluate.fuzzy_adaylari(a, havuz, 2)["A1"]

    assert adaylar[0].b_ad_norm == "anahtar", "yanlis aday ustte - bilinen kusur"
    assert adaylar[1].b_ad_norm == "isikli anahtar klipsli"


def test_vektor_adaylari_cosine_ile_siralar():
    a = [_u("A1", "x")]
    havuz = _havuz("uzak", "yakin")        # sorted -> ["uzak", "yakin"]
    a_vek = np.array([[1.0, 0.0]], dtype=np.float32)
    b_vek = np.array([[0.0, 1.0], [0.99, 0.14]], dtype=np.float32)
    b_vek /= np.linalg.norm(b_vek, axis=1, keepdims=True)

    adaylar = evaluate.vektor_adaylari(a, havuz, 2, a_vek, b_vek)["A1"]

    assert [c.b_ad_norm for c in adaylar] == ["yakin", "uzak"]
    # Skorlar 0-100'e olcekleniyor ki fuzzy tablolariyla ayni birimde okunsun.
    assert adaylar[0].skor > 90 and adaylar[1].skor < 10


def test_hibrit_embedding_havuzunun_disina_cikamaz():
    """Hibrit'in butun riski bu: on eleme atarsa fuzzy geri getiremez."""
    a = [_u("A1", "topraklı priz")]
    havuz = _havuz("anahtar", "cerceve", "topraklı priz")   # sorted sira
    # Embedding "topraklı priz"i EN UZAK gosteriyor (kasten bozuk).
    a_vek = np.array([[1.0, 0.0]], dtype=np.float32)
    b_vek = np.array([[1.0, 0.0], [0.9, 0.1], [0.0, 1.0]], dtype=np.float32)
    b_vek /= np.linalg.norm(b_vek, axis=1, keepdims=True)

    adaylar = evaluate.hibrit_adaylari(a, havuz, on_k=2, k=2,
                                       a_vek=a_vek, b_vek=b_vek)["A1"]

    secilen = {c.b_ad_norm for c in adaylar}
    assert "topraklı priz" not in secilen, (
        "on eleme dogru cevabi attiysa fuzzy onu geri getiremez - "
        "hibritin bilinmesi gereken kusuru budur")


def test_hibrit_on_aday_yeterliyse_dogruyu_bulur():
    a = [_u("A1", "topraklı priz")]
    havuz = _havuz("anahtar", "cerceve", "topraklı priz")
    a_vek = np.array([[1.0, 0.0]], dtype=np.float32)
    b_vek = np.array([[1.0, 0.0], [0.9, 0.1], [0.0, 1.0]], dtype=np.float32)
    b_vek /= np.linalg.norm(b_vek, axis=1, keepdims=True)

    # on_k = havuzun tamami -> fuzzy dogru olani basa alir
    adaylar = evaluate.hibrit_adaylari(a, havuz, on_k=3, k=1,
                                       a_vek=a_vek, b_vek=b_vek)["A1"]
    assert adaylar[0].b_ad_norm == "topraklı priz"


# --------------------------------------------------------------------------
# kosuyu_olc - etiketsiz cift yanlis sayilmamali
# --------------------------------------------------------------------------


def _aday(a_kod: str, b: str, skor: float, rutbe: int):
    return evaluate.AdayCifti(a_kod=a_kod, b_ad_norm=b, skor=skor, rutbe=rutbe)


def test_etiketsiz_cift_yanlis_sayilmaz():
    adaylar = {"A1": [_aday("A1", "dogru", 90, 1), _aday("A1", "bilinmeyen", 80, 2)]}
    etiketler = {("A1", "dogru"): ESLESIR}

    kosu = evaluate.kosuyu_olc("t", "", True, adaylar, etiketler, [("A1", "dogru")])

    assert kosu.top1 == 1 and kosu.top3 == 1
    assert kosu.etiketli_cift == 1
    assert kosu.etiketsiz_cift == 1
    assert kosu.negatif_dagilim.n == 0, "etiketsiz cift ESLESMEZ sayilmamali"


def test_etiket_kapsami_raporlanir():
    adaylar = {"A1": [_aday("A1", "a", 90, 1), _aday("A1", "b", 80, 2),
                      _aday("A1", "c", 70, 3)]}
    kosu = evaluate.kosuyu_olc("t", "", True, adaylar, {("A1", "a"): ESLESMEZ}, [])

    assert kosu.onerilen_cift == 3
    assert kosu.etiket_kapsami == pytest.approx(1 / 3)


def test_bilinen_pozitifleri_kaybetmek_gorunur_olur():
    """Bir yontem bilinen dogru cifti hic onermiyorsa bu ADIL bir kayiptir."""
    adaylar = {"A1": [_aday("A1", "baska", 90, 1)]}
    bilinen = [("A1", "dogru")]

    kosu = evaluate.kosuyu_olc("t", "", True, adaylar, {}, bilinen)

    assert kosu.bilinen_poz_yakalanan == 0
    assert kosu.bilinen_poz_toplam == 1


def test_top1_sadece_rutbe_1_sayar():
    adaylar = {"A1": [_aday("A1", "yanlis", 90, 1), _aday("A1", "dogru", 80, 2)]}
    etiketler = {("A1", "yanlis"): ESLESMEZ, ("A1", "dogru"): ESLESIR}

    kosu = evaluate.kosuyu_olc("t", "", True, adaylar, etiketler, [])

    assert kosu.top1 == 0 and kosu.top3 == 1


def test_kararsiz_aday_metrige_girmez():
    adaylar = {"A1": [_aday("A1", "a", 90, 1)]}
    kosu = evaluate.kosuyu_olc("t", "", True, adaylar, {("A1", "a"): KARARSIZ}, [])

    assert kosu.top1 == 0 and kosu.etiketli_cift == 0
    assert kosu.pozitif_dagilim.n == 0 and kosu.negatif_dagilim.n == 0
    # Gorulmus ama olculemez: etiketsiz DEGIL, kapsamdan dusmez.
    assert kosu.kararsiz_cift == 1 and kosu.etiketsiz_cift == 0
    assert kosu.etiket_kapsami == 1.0


# --------------------------------------------------------------------------
# Bolum 4'e disaridan puan ekleme
# --------------------------------------------------------------------------


def test_eksik_ek_puan_tablosu_reddedilir():
    from src.normalize import Sozlukler

    satirlar = [_satir("0001", 1, ESLESIR, satir_no=2),
                _satir("0001", 2, ESLESMEZ, satir_no=3)]
    # Ikinci satirin puani yok -> populasyonlar farklilasir, sessizce gecmemeli.
    with pytest.raises(evaluate.EtiketDosyasiHatasi, match="eksik"):
        evaluate.olcutleri_karsilastir(
            satirlar, Sozlukler(), {"embedding": {2: 90.0}})


def test_ek_puan_tablosu_olcut_olarak_eklenir():
    from src.normalize import Sozlukler

    satirlar = [_satir("0001", 1, ESLESIR, satir_no=2),
                _satir("0001", 2, ESLESMEZ, satir_no=3)]
    sonuclar = evaluate.olcutleri_karsilastir(
        satirlar, Sozlukler(), {"embedding": {2: 99.0, 3: 10.0}})

    emb = [s for s in sonuclar if s.ad == "embedding"]
    assert len(emb) == 1
    assert emb[0].top1_dogru == 1
    assert emb[0].secim.yesil_n == 1, "ayrik dagilimda yesil bant kurulmali"


# --------------------------------------------------------------------------
# .env okuma - anahtar koda yazilmasin diye
# --------------------------------------------------------------------------


def test_env_yukle_mevcut_degiskeni_ezmez(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_ANAHTAR", "kabuktan")
    (tmp_path / ".env").write_text(
        "# yorum\nTEST_ANAHTAR=dosyadan\nYENI_ANAHTAR='deger'\n", encoding="utf-8")

    evaluate._env_yukle(tmp_path / ".env")

    import os
    assert os.environ["TEST_ANAHTAR"] == "kabuktan", "kabuk kazanmali"
    assert os.environ["YENI_ANAHTAR"] == "deger", "tirnak soyulmali"
    monkeypatch.delenv("YENI_ANAHTAR", raising=False)


def test_env_yoksa_cokmez(tmp_path):
    evaluate._env_yukle(tmp_path / "olmayan.env")   # sessizce gecmeli


# --------------------------------------------------------------------------
# Uctan uca: sahte saglayici ile bolum 5  (API'YE CIKILMAZ)
# --------------------------------------------------------------------------

A_XLSX_VAR = sorted((PROJE_KOKU / "data" / "raw").glob("*.xlsx"))
B_CSV = PROJE_KOKU / "data" / "raw" / "gunsan_2026_2.csv"
gercek_veri = pytest.mark.skipif(
    not (GOLD.is_file() and A_XLSX_VAR and B_CSV.is_file()),
    reason="gold / A / B dosyalarindan biri yok")


@gercek_veri
def test_bolum5_sahte_saglayici_ile_ucdan_uca(tmp_path):
    from src.config import bolum, load_config
    from src.embed import Cache
    from src.io_excel import KolonAyarlari
    from src.normalize import Sozlukler
    from tests.test_embed import SahteSaglayici

    cfg = load_config()
    ayarlar = KolonAyarlari.from_config(bolum(cfg, "kolonlar"))
    sozlukler = Sozlukler.from_config(bolum(cfg, "normalizasyon"))
    satirlar, uyarilar = evaluate.etiketleri_oku(GOLD)

    saglayici = SahteSaglayici(boyut=16)
    kurulum = evaluate.embed_kosularini_hazirla(
        satirlar, A_XLSX_VAR[0], B_CSV, ayarlar, sozlukler,
        saglayici=saglayici, cache=Cache(tmp_path / "c.sqlite"), on_aday=10)

    assert not kurulum.hata, kurulum.hata
    assert {k.ad for k in kurulum.kosular} >= {
        "sadece-fuzzy", "sadece-embedding", "hibrit"}

    fuzzy = next(k for k in kurulum.kosular if k.ad == "sadece-fuzzy")
    # Fuzzy kosusu etiketli seti URETEN yontem; onerdigi her cift etiketli
    # olmali. Olmuyorsa havuz kurallari etiket_adaylari.py'den sapmis demektir.
    assert fuzzy.etiketsiz_cift == 0, (
        f"fuzzy kosusu {fuzzy.etiketsiz_cift} etiketsiz cift onerdi; "
        f"B havuzu kurallari scripts/etiket_adaylari.py ile ayni degil")
    assert fuzzy.bilinen_poz_yakalanan == fuzzy.bilinen_poz_toplam
    assert fuzzy.etiket_kapsami == 1.0, "etiketli seti ureten kosu %100 kapsamli"

    # Sahte vektorler rastgele; embedding'in iyi olmasi BEKLENMEZ. Beklenen
    # tek sey boru hattinin uctan uca calismasi ve defterin tutmasi.
    for kosu in kurulum.kosular:
        assert kosu.onerilen_cift == (
            kosu.etiketli_cift + kosu.kararsiz_cift + kosu.etiketsiz_cift), (
            f"{kosu.ad}: cift defteri tutmuyor")

    metin = evaluate.rapor_uret(GOLD, satirlar, uyarilar, sozlukler, kurulum)
    assert "5. ADAY URETIMI" in metin and "6. SONUC" in metin


@gercek_veri
def test_rapor_embed_olmadan_da_uretilir():
    from src.config import bolum, load_config
    from src.normalize import Sozlukler

    satirlar, uyarilar = evaluate.etiketleri_oku(GOLD)
    sozlukler = Sozlukler.from_config(bolum(load_config(), "normalizasyon"))

    metin = evaluate.rapor_uret(GOLD, satirlar, uyarilar, sozlukler, None)
    assert "ATLANDI" in metin, "atlanan bolum sessizce yok sayilmamali"
