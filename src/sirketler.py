# -*- coding: utf-8 -*-
"""sirketler.yaml okuma ve dogrulama - CAPA MODELI.

Neden capa modeli
-----------------
N sirket icin tum ikili karsilastirma N*(N-1)/2 kosu eder: 5 sirkette 10,
8 sirkette 28 kosu. Capa modelinde BIR sirket referanstir ve digerleri AYRI
AYRI ona karsi kosulur - N-1 kosu. Cikti da tek bir genis tabloda birlesebilir,
cunku her satirin omurgasi capa urunudur.

Her sirketin KENDI kosusu, KENDI dosyasi vardir. Bir sirketin sonucu baska bir
sirketin sutununa kopyalanmaz: "A ile B ayni, B ile C ayni, oyleyse A ile C
ayni" cikarimi bu veride gecerli degil (esitlik degil, insan onayina giden bir
oneri uretiyoruz).

Capa hangi sirket olmali
------------------------
Cikti tablosunun satirlari capa urunleridir; capada olmayan urun hicbir yerde
gorunmez. Bu yuzden capa, kataloglarin en genisi ve en istikrarlisi olmali.
Degistirilmesi ucuz bir karar DEGILDIR: elle etiketlenmis eval seti (gold_v1)
capa urun kodlarina bagli, capa degisirse o set gecersizlesir.

Sorumluluk siniri
-----------------
Bu modul YAML okur ve dogrular. Dosya ACMAZ, eslestirme YAPMAZ, cikti YAZMAZ.
Kolon eslemesini de kendisi kurmaz; io_excel.KolonAyarlari'ni uretir.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

import yaml

from .io_excel import KolonAyarlari

PROJE_KOKU = Path(__file__).resolve().parent.parent
VARSAYILAN_SIRKETLER = PROJE_KOKU / "sirketler.yaml"

# Kod dosya adi olur (data/output/<kod>.xlsx). Ayar dosyasindan gelen bir
# degerin dizin degistirmesine ("../..") izin verilmez.
KOD_DESENI = re.compile(r"^[a-zA-Z0-9_-]+$")

# Bir sirket kaydinda kabul edilen anahtarlar. Bilinmeyen anahtar sessizce
# yutulmaz: "kolonar:" yazim hatasi ezmelerin hic uygulanmamasina yol acar ve
# bu kosu bitene kadar fark edilmez.
BILINEN_ALANLAR = {"kod", "ad", "dosya", "capa", "kolonlar"}


class SirketHatasi(Exception):
    """sirketler.yaml okunamadi veya beklenen yapida degil."""


@dataclass(frozen=True)
class Sirket:
    """Tek bir sirketin tanimi."""

    kod: str                    # dosya adi olur: data/output/<kod>.xlsx
    ad: str                     # insana gorunen ad
    dosya: Path                 # fiyat listesi (xlsx/xlsm/csv)
    capa: bool = False
    # Alan -> bu sirkete OZEL baslik listesi. config.yaml'daki genel listeyi
    # ilgili alan icin EZER (birlestirmez), boylece ayni dosyada hem
    # "ÜRÜN ADI" hem "MALZEME ADI" varken hangisinin gecerli oldugu soylenebilir.
    kolonlar: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def kolon_ayarlari(self, genel: Mapping[str, Any] | None) -> KolonAyarlari:
        """config.yaml'daki genel kolon ayarlari + bu sirketin ezmeleri."""
        genel = dict(genel or {})
        genel_esanlam = dict(genel.get("esanlamlilar") or {})
        if not self.kolonlar:
            return KolonAyarlari.from_config(genel)

        bilinmeyen = sorted(a for a in self.kolonlar if a not in genel_esanlam)
        if bilinmeyen:
            raise SirketHatasi(
                f"sirket {self.kod!r}: kolonlar altinda taninmayan alan "
                f"{bilinmeyen}. Gecerli alanlar config.yaml -> "
                f"kolonlar.esanlamlilar altindakiler: "
                f"{sorted(genel_esanlam)}")

        genel["esanlamlilar"] = {
            **genel_esanlam,
            **{alan: list(adlar) for alan, adlar in self.kolonlar.items()},
        }
        return KolonAyarlari.from_config(genel)


@dataclass(frozen=True)
class Sirketler:
    """Dogrulanmis sirket listesi. Tam olarak bir tanesi capadir."""

    hepsi: tuple[Sirket, ...]
    kaynak: Path | None = None

    @property
    def capa(self) -> Sirket:
        for s in self.hepsi:
            if s.capa:
                return s
        raise SirketHatasi("capa sirket yok")     # pragma: no cover - yukle() korur

    @property
    def digerleri(self) -> tuple[Sirket, ...]:
        """Capa disindaki sirketler; kosu sirasi budur."""
        return tuple(s for s in self.hepsi if not s.capa)

    @property
    def kodlar(self) -> tuple[str, ...]:
        return tuple(s.kod for s in self.hepsi)

    def bul(self, kod: str) -> Sirket:
        for s in self.hepsi:
            if s.kod == kod:
                return s
        raise SirketHatasi(
            f"sirket kodu bulunamadi: {kod!r}. "
            f"Taninan kodlar: {', '.join(self.kodlar)}")

    def __iter__(self) -> Iterator[Sirket]:
        return iter(self.hepsi)

    def __len__(self) -> int:
        return len(self.hepsi)


# ---------------------------------------------------------------------------
# Okuma + dogrulama
# ---------------------------------------------------------------------------

def yukle(yol: Path | str | None = None) -> Sirketler:
    """sirketler.yaml'i okur ve dogrular.

    Hata yutma yok: eksik alan, tekrarlanan kod, sifir ya da birden fazla capa
    hepsi SirketHatasi firlatir. Sessizce "ilk capayi al" gibi bir kurtarma
    yapilmaz - yanlis capa butun ciktinin omurgasini degistirir.
    """
    yol = Path(yol) if yol is not None else VARSAYILAN_SIRKETLER
    if not yol.is_file():
        raise SirketHatasi(
            f"sirket tanim dosyasi bulunamadi: {yol}\n"
            f"  Ornegi icin depo kokundeki sirketler.yaml'a bakin.")

    try:
        icerik = yaml.safe_load(yol.read_text(encoding="utf-8"))
    except yaml.YAMLError as hata:
        raise SirketHatasi(f"YAML cozumlenemedi ({yol}): {hata}") from hata

    kayitlar = _kayitlari_cikar(icerik, yol)
    taban = yol.resolve().parent

    sirketler: list[Sirket] = []
    gorulen: dict[str, int] = {}
    for sira, ham in enumerate(kayitlar, start=1):
        sirket = _kaydi_cevir(ham, sira, taban, yol)
        if sirket.kod in gorulen:
            raise SirketHatasi(
                f"{yol}: '{sirket.kod}' kodu iki kez taniml (kayit "
                f"{gorulen[sirket.kod]} ve {sira}). Kod cikti dosyasinin adi "
                f"olur; benzersiz olmali.")
        gorulen[sirket.kod] = sira
        sirketler.append(sirket)

    if not sirketler:
        raise SirketHatasi(f"{yol}: sirket listesi bos.")

    capalar = [s.kod for s in sirketler if s.capa]
    if len(capalar) != 1:
        bulunan = ", ".join(capalar) if capalar else "hicbiri"
        raise SirketHatasi(
            f"{yol}: tam olarak bir sirket 'capa: true' olmali, "
            f"{len(capalar)} bulundu ({bulunan}). "
            f"Capa referans katalogtur: cikti tablosunun satirlari onun "
            f"urunleridir, digerleri ona karsi ayri ayri kosulur.")

    if len(sirketler) < 2:
        raise SirketHatasi(
            f"{yol}: capa disinda en az bir sirket gerekiyor; "
            f"karsilastirilacak taraf yok.")

    return Sirketler(hepsi=tuple(sirketler), kaynak=yol)


def _kayitlari_cikar(icerik: Any, yol: Path) -> Sequence[Any]:
    """Kokte 'sirketler:' listesi bekler; duz liste de kabul edilir."""
    if icerik is None:
        raise SirketHatasi(f"{yol}: dosya bos.")
    if isinstance(icerik, list):
        return icerik
    if not isinstance(icerik, dict):
        raise SirketHatasi(
            f"{yol}: kok sozluk ya da liste olmali, "
            f"{type(icerik).__name__} bulundu.")
    kayitlar = icerik.get("sirketler")
    if kayitlar is None:
        raise SirketHatasi(
            f"{yol}: kokte 'sirketler:' anahtari yok. "
            f"Bulunan anahtarlar: {sorted(icerik)}")
    if not isinstance(kayitlar, list):
        raise SirketHatasi(
            f"{yol}: 'sirketler' bir liste olmali, "
            f"{type(kayitlar).__name__} bulundu.")
    return kayitlar


def _kaydi_cevir(ham: Any, sira: int, taban: Path, yol: Path) -> Sirket:
    if not isinstance(ham, dict):
        raise SirketHatasi(
            f"{yol}: {sira}. sirket kaydi sozluk olmali, "
            f"{type(ham).__name__} bulundu.")

    bilinmeyen = sorted(set(ham) - BILINEN_ALANLAR)
    if bilinmeyen:
        raise SirketHatasi(
            f"{yol}: {sira}. kayitta taninmayan anahtar {bilinmeyen}. "
            f"Kabul edilenler: {sorted(BILINEN_ALANLAR)}")

    kod = str(ham.get("kod") or "").strip()
    if not kod:
        raise SirketHatasi(f"{yol}: {sira}. kayitta 'kod' bos.")
    if not KOD_DESENI.match(kod):
        raise SirketHatasi(
            f"{yol}: gecersiz kod {kod!r}. Kod cikti dosyasinin adi olur "
            f"(data/output/<kod>.xlsx); sadece harf, rakam, '_' ve '-' "
            f"kullanilabilir.")

    ad = str(ham.get("ad") or "").strip()
    if not ad:
        raise SirketHatasi(f"{yol}: '{kod}' kaydinda 'ad' bos.")

    ham_dosya = str(ham.get("dosya") or "").strip()
    if not ham_dosya:
        raise SirketHatasi(f"{yol}: '{kod}' kaydinda 'dosya' bos.")
    dosya = Path(ham_dosya)
    if not dosya.is_absolute():
        # Goreli yollar sirketler.yaml'in bulundugu dizine gore cozulur;
        # boylece depo baska bir yere kopyalandiginda da calisir.
        dosya = taban / dosya

    capa = ham.get("capa", False)
    if not isinstance(capa, bool):
        raise SirketHatasi(
            f"{yol}: '{kod}' kaydinda 'capa' true/false olmali, "
            f"{capa!r} bulundu.")

    return Sirket(kod=kod, ad=ad, dosya=dosya, capa=capa,
                  kolonlar=_kolonlari_cevir(ham.get("kolonlar"), kod, yol))


def _kolonlari_cevir(ham: Any, kod: str, yol: Path) -> dict[str, tuple[str, ...]]:
    if ham is None:
        return {}
    if not isinstance(ham, dict):
        raise SirketHatasi(
            f"{yol}: '{kod}' kaydinda 'kolonlar' sozluk olmali, "
            f"{type(ham).__name__} bulundu.")

    sonuc: dict[str, tuple[str, ...]] = {}
    for alan, adlar in ham.items():
        if isinstance(adlar, str):
            adlar = [adlar]
        if not isinstance(adlar, list) or not adlar:
            raise SirketHatasi(
                f"{yol}: '{kod}' kaydinda kolonlar.{alan} bos olmayan bir "
                f"baslik listesi olmali.")
        temiz = [str(a).strip() for a in adlar if str(a).strip()]
        if not temiz:
            raise SirketHatasi(
                f"{yol}: '{kod}' kaydinda kolonlar.{alan} sadece bos "
                f"deger iceriyor.")
        sonuc[str(alan)] = tuple(temiz)
    return sonuc
