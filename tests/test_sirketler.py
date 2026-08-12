# -*- coding: utf-8 -*-
"""src/sirketler.py testleri: YAML okuma + capa dogrulama + kolon ezme.

API'YE CIKILMAZ; bu modul zaten ag bilmez. Odak: yanlis kurulmus bir
sirketler.yaml'in KOSU BASLAMADAN yuksek sesle durmasi - capa yanlissa
butun ciktinin omurgasi yanlis olur.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJE_KOKU = Path(__file__).resolve().parent.parent
if str(PROJE_KOKU) not in sys.path:
    sys.path.insert(0, str(PROJE_KOKU))

from src.io_excel import KolonAyarlari
from src.sirketler import Sirket, SirketHatasi, yukle

GECERLI = """\
sirketler:
  - kod: ana
    ad: "Ana Şirket"
    dosya: "data/raw/ana.xlsx"
    capa: true
  - kod: rakip
    ad: "Rakip"
    dosya: "data/raw/rakip.csv"
"""


def _yaml(tmp_path: Path, icerik: str) -> Path:
    yol = tmp_path / "sirketler.yaml"
    yol.write_text(icerik, encoding="utf-8")
    return yol


# --------------------------------------------------------------------------
# Gecerli dosya
# --------------------------------------------------------------------------

def test_gecerli_dosya_yuklenir(tmp_path):
    sirketler = yukle(_yaml(tmp_path, GECERLI))

    assert sirketler.kodlar == ("ana", "rakip")
    assert sirketler.capa.kod == "ana"
    assert [s.kod for s in sirketler.digerleri] == ["rakip"]


def test_goreli_dosya_yolu_yaml_dizinine_gore_cozulur(tmp_path):
    """Depo baska yere kopyalansa da yollar calismali."""
    sirketler = yukle(_yaml(tmp_path, GECERLI))

    assert sirketler.capa.dosya == tmp_path / "data" / "raw" / "ana.xlsx"


def test_mutlak_dosya_yolu_dokunulmadan_kalir(tmp_path):
    mutlak = (tmp_path / "baska" / "yer.xlsx").resolve()
    icerik = GECERLI.replace('"data/raw/ana.xlsx"', f'"{mutlak.as_posix()}"')

    sirketler = yukle(_yaml(tmp_path, icerik))

    assert sirketler.capa.dosya == mutlak


def test_bul_kodla_getirir(tmp_path):
    sirketler = yukle(_yaml(tmp_path, GECERLI))

    assert sirketler.bul("rakip").ad == "Rakip"
    with pytest.raises(SirketHatasi) as hata:
        sirketler.bul("yok")
    assert "taninan kodlar" in str(hata.value).lower()


# --------------------------------------------------------------------------
# Capa dogrulama: tam olarak bir tane
# --------------------------------------------------------------------------

def test_capa_yoksa_hata(tmp_path):
    icerik = GECERLI.replace("capa: true", "capa: false")

    with pytest.raises(SirketHatasi) as hata:
        yukle(_yaml(tmp_path, icerik))
    assert "capa" in str(hata.value)


def test_iki_capa_hata(tmp_path):
    icerik = GECERLI + "    capa: true\n"

    with pytest.raises(SirketHatasi) as hata:
        yukle(_yaml(tmp_path, icerik))
    assert "2 bulundu" in str(hata.value)


def test_tek_sirket_yetmez(tmp_path):
    """Capa tek basina kaldiysa karsilastirilacak taraf yok demektir."""
    icerik = """\
sirketler:
  - kod: ana
    ad: "Ana"
    dosya: "a.xlsx"
    capa: true
"""
    with pytest.raises(SirketHatasi) as hata:
        yukle(_yaml(tmp_path, icerik))
    assert "en az bir" in str(hata.value)


# --------------------------------------------------------------------------
# Alan dogrulama
# --------------------------------------------------------------------------

def test_dosya_yoksa_yuksek_sesle(tmp_path):
    with pytest.raises(SirketHatasi) as hata:
        yukle(tmp_path / "olmayan.yaml")
    assert "bulunamadi" in str(hata.value)


def test_tekrarlanan_kod_hata(tmp_path):
    """Kod cikti dosyasinin adi olur; iki sirket ayni dosyaya yazamaz."""
    icerik = GECERLI.replace("kod: rakip", "kod: ana")

    with pytest.raises(SirketHatasi) as hata:
        yukle(_yaml(tmp_path, icerik))
    assert "iki kez" in str(hata.value)


@pytest.mark.parametrize("bozuk", ["../kacis", "iki kelime", "nokta.li", ""])
def test_gecersiz_kod_reddedilir(tmp_path, bozuk):
    """Kod dosya adina gidiyor; dizin degistiren/bosluklu kod kabul edilmez."""
    icerik = GECERLI.replace("kod: rakip", f'kod: "{bozuk}"')

    with pytest.raises(SirketHatasi):
        yukle(_yaml(tmp_path, icerik))


@pytest.mark.parametrize("eksik", ["ad", "dosya"])
def test_zorunlu_alan_eksikse_hata(tmp_path, eksik):
    satir = {"ad": '    ad: "Rakip"\n', "dosya": '    dosya: "data/raw/rakip.csv"\n'}
    icerik = GECERLI.replace(satir[eksik], "")

    with pytest.raises(SirketHatasi) as hata:
        yukle(_yaml(tmp_path, icerik))
    assert f"'{eksik}' bos" in str(hata.value)


def test_taninmayan_anahtar_sessizce_yutulmaz(tmp_path):
    """"kolonar" yazim hatasi ezmelerin hic uygulanmamasi demek olurdu."""
    icerik = GECERLI + "    kolonar:\n      urun_adi: [\"x\"]\n"

    with pytest.raises(SirketHatasi) as hata:
        yukle(_yaml(tmp_path, icerik))
    assert "kolonar" in str(hata.value)


def test_bos_dosya_hata(tmp_path):
    with pytest.raises(SirketHatasi):
        yukle(_yaml(tmp_path, ""))


def test_sirketler_anahtari_yoksa_hata(tmp_path):
    with pytest.raises(SirketHatasi) as hata:
        yukle(_yaml(tmp_path, "baska: 1\n"))
    assert "sirketler" in str(hata.value)


def test_duz_liste_de_kabul_edilir(tmp_path):
    icerik = """\
- kod: ana
  ad: "Ana"
  dosya: "a.xlsx"
  capa: true
- kod: rakip
  ad: "Rakip"
  dosya: "b.csv"
"""
    sirketler = yukle(_yaml(tmp_path, icerik))
    assert len(sirketler) == 2


def test_capa_bool_olmali(tmp_path):
    icerik = GECERLI.replace("capa: true", 'capa: "evet"')

    with pytest.raises(SirketHatasi) as hata:
        yukle(_yaml(tmp_path, icerik))
    assert "true/false" in str(hata.value)


# --------------------------------------------------------------------------
# Kolon ezmeleri
# --------------------------------------------------------------------------

GENEL = {
    "esanlamlilar": {
        "urun_adi": ["ÜRÜN ADI", "malzeme adı"],
        "urun_kodu": ["ÜRÜN KODU"],
        "fiyat": ["fiyat"],
    },
}


def test_kolon_ezmesi_sadece_yazilan_alani_ezer(tmp_path):
    icerik = GECERLI + '    kolonlar:\n      urun_adi: ["ÖZEL AD"]\n'
    sirket = yukle(_yaml(tmp_path, icerik)).bul("rakip")

    ayarlar = sirket.kolon_ayarlari(GENEL)

    # Ezilen alan: SADECE sirketin listesi gecerli (birlestirme yok).
    assert ayarlar.esanlamlilar["urun_adi"] == ("ozel ad",)
    # Dokunulmayan alan: genel liste aynen durur.
    assert "urun kodu" in ayarlar.esanlamlilar["urun_kodu"]


def test_kolon_ezmesi_olmayan_sirket_genel_ayarlari_alir(tmp_path):
    sirket = yukle(_yaml(tmp_path, GECERLI)).bul("rakip")

    ayarlar = sirket.kolon_ayarlari(GENEL)

    assert isinstance(ayarlar, KolonAyarlari)
    assert "malzeme adi" in ayarlar.esanlamlilar["urun_adi"]


def test_kolon_ezmesi_taninmayan_alan_hata(tmp_path):
    """"urun_ad" yazim hatasi sessizce yeni alan yaratmamali."""
    icerik = GECERLI + '    kolonlar:\n      urun_ad: ["X"]\n'
    sirket = yukle(_yaml(tmp_path, icerik)).bul("rakip")

    with pytest.raises(SirketHatasi) as hata:
        sirket.kolon_ayarlari(GENEL)
    assert "urun_ad" in str(hata.value)


def test_kolon_ezmesi_tek_metin_listeye_cevrilir(tmp_path):
    icerik = GECERLI + '    kolonlar:\n      fiyat: "TUTAR"\n'
    sirket = yukle(_yaml(tmp_path, icerik)).bul("rakip")

    assert sirket.kolonlar["fiyat"] == ("TUTAR",)


def test_kolon_ezmesi_bos_liste_hata(tmp_path):
    icerik = GECERLI + "    kolonlar:\n      fiyat: []\n"

    with pytest.raises(SirketHatasi):
        yukle(_yaml(tmp_path, icerik))


# --------------------------------------------------------------------------
# Depodaki gercek sirketler.yaml
# --------------------------------------------------------------------------

def test_depodaki_sirketler_yaml_gecerli():
    """Ornek dosya bozuksa kullanici ilk kosuda duvara carpar."""
    sirketler = yukle(PROJE_KOKU / "sirketler.yaml")

    assert sirketler.capa is not None
    assert len(sirketler.digerleri) >= 1
