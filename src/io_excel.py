# -*- coding: utf-8 -*-
"""Fiyat listesi okuma: .xlsx ve .csv -> tipli satir listesi + sorun raporu.

Sorumluluk siniri
-----------------
Bu modul dosyayi acar, baslik satirini bulur, sutunlari kanonik alanlara esler,
fiyati temizler. Metni YORUMLAMAZ: normalize etmez, nitelik cikarmaz, eslestirme
yapmaz. Kolon adlari config.yaml'dan gelir; kodda sabit sutun adi yoktur.

Hata politikasi (CLAUDE.md: "Hata yutma yok")
---------------------------------------------
- Bozuk satir DUSURULMEZ. Satir yine dondurulur, sorunu Issue olarak raporlanir.
- Bos hucre hata degildir.
- Dosya acilamiyorsa veya baslik satiri bulunamiyorsa KaynakDosyaHatasi firlatilir;
  bu sessizce bos liste dondurmekten iyidir.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from .normalize import norm

KURUS = Decimal("0.01")

# Fiyat metninde sayidan baska ne varsa (TL, bosluk, NBSP...) atilir.
_FIYAT_TEMIZLE = re.compile(r"[^\d.,\-]")
# "1.234.567" gibi saf binlik ayracli yazim.
_BINLIK = re.compile(r"^-?\d{1,3}(\.\d{3})+$")


class KaynakDosyaHatasi(Exception):
    """Dosya okunamadi veya kullanilabilir bir baslik satiri bulunamadi."""


# ---------------------------------------------------------------------------
# Veri tipleri
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class KolonAyarlari:
    """config.yaml -> kolonlar bolumunun tipli hali."""

    esanlamlilar: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    fiyat_deseni: re.Pattern[str] | None = None
    baslik_arama_derinligi: int = 15
    en_az_eslesen_sutun: int = 3

    @classmethod
    def from_config(cls, kolonlar: Mapping[str, Any] | None) -> "KolonAyarlari":
        kolonlar = kolonlar or {}
        ham = kolonlar.get("esanlamlilar") or {}
        # Esanlamlilar normalize edilmis halde tutulur; kaynak baslik da
        # normalize edilerek karsilastirilir.
        esanlamlilar = {
            alan: tuple(norm(a) for a in adlar if norm(a))
            for alan, adlar in ham.items()
        }
        desen = kolonlar.get("fiyat_deseni")
        return cls(
            esanlamlilar=esanlamlilar,
            fiyat_deseni=re.compile(desen) if desen else None,
            baslik_arama_derinligi=int(kolonlar.get("baslik_arama_derinligi", 15)),
            en_az_eslesen_sutun=int(kolonlar.get("en_az_eslesen_sutun", 3)),
        )


@dataclass(frozen=True)
class ColumnMapping:
    """Kaynak dosyadaki sutunlarin kanonik alanlara eslemesi."""

    alanlar: Mapping[str, int]              # kanonik alan -> sutun indeksi
    baslik_satiri: int                      # 0 tabanli
    ham_basliklar: tuple[str, ...]
    fiyat_donem: str | None = None          # "2026-1"
    eslesmeyen: tuple[str, ...] = ()        # eslenemeyen sutun basliklari

    @property
    def eslesen_sayisi(self) -> int:
        return len(self.alanlar)

    def indeks(self, alan: str) -> int | None:
        return self.alanlar.get(alan)


@dataclass(frozen=True)
class RawRow:
    """Bir kaynak satiri. Metin ham (kirpilmis) haliyle durur, normalize edilmez."""

    kaynak: str
    satir_no: int                           # dosyadaki 1 tabanli satir numarasi
    alanlar: Mapping[str, str]              # kanonik alan -> hucre metni
    fiyat: Decimal | None
    ham: tuple[str, ...]

    def get(self, alan: str, varsayilan: str = "") -> str:
        return self.alanlar.get(alan, varsayilan)


@dataclass(frozen=True)
class Issue:
    """Rapor edilen sorun. Satir yine de dondurulur."""

    kaynak: str
    satir_no: int | None
    seviye: str                             # "hata" | "uyari"
    sebep: str
    ham: str = ""


# ---------------------------------------------------------------------------
# Fiyat cozumleme
# ---------------------------------------------------------------------------

def parse_price(deger: Any) -> Decimal | None:
    """Fiyat hucresini Decimal'e cevirir. Cozulemezse None.

    Kaynaklar farkli bicimler uretiyor:
        xlsx  : 148, 2.2400000000000002  (Excel float artigi -> yuvarlanir)
        csv   : "131.80", "2995.00"
        metin : "1.465,50", "17.012,00", "1.234,50 TL"  (Turkce)

    Ayrac belirsizligi kurali:
        hem "." hem "," varsa  -> sagdaki ondalik ayracidir
        sadece ","             -> ondalik
        sadece "."             -> "1.234" kalibina (3'er haneli gruplar)
                                  uyuyorsa binlik, yoksa ondalik

    Son satir bilincli bir karardir: "1.005" iki turlu okunabilir, Turkce fiyat
    listesinde 1005 TL demektir - 1.005 TL degil. "1.23" icin belirsizlik yok
    (2 hane -> ondalik). Kilitleyen test:
    tests/test_io_excel.py::test_parse_price_uc_haneli_nokta_binlik_sayilir
    """
    if deger is None:
        return None
    if isinstance(deger, bool):             # bool, int'in alt tipi; kaza olmasin
        return None
    if isinstance(deger, Decimal):
        return deger.quantize(KURUS, rounding=ROUND_HALF_UP)
    if isinstance(deger, (int, float)):
        return Decimal(str(deger)).quantize(KURUS, rounding=ROUND_HALF_UP)

    metin = _FIYAT_TEMIZLE.sub("", str(deger).strip())
    if not metin or metin in {"-", ".", ","}:
        return None

    if "." in metin and "," in metin:
        if metin.rfind(",") > metin.rfind("."):
            metin = metin.replace(".", "").replace(",", ".")
        else:
            metin = metin.replace(",", "")
    elif "," in metin:
        metin = metin.replace(",", ".")
    elif _BINLIK.match(metin):
        metin = metin.replace(".", "")

    try:
        return Decimal(metin).quantize(KURUS, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None


def _hucre_metni(deger: Any) -> str:
    """Hucreyi kirpilmis metne cevirir.

    openpyxl sayisal gorunumlu hucreleri float dondurebiliyor; barkodun
    "8680304809671.0" olmamasi icin tam sayilar int gibi yazilir.
    """
    if deger is None:
        return ""
    if isinstance(deger, bool):
        return str(deger)
    if isinstance(deger, float) and deger.is_integer():
        return str(int(deger))
    return str(deger).strip()


# ---------------------------------------------------------------------------
# Baslik tespiti
# ---------------------------------------------------------------------------

def detect_columns(
    basliklar: Sequence[Any],
    ayarlar: KolonAyarlari,
    baslik_satiri: int = 0,
) -> ColumnMapping:
    """Bir baslik satirini kanonik alanlara esler.

    Once esanlamli listesine bakilir; fiyat sutunu orada yoksa fiyat_deseni
    denenir ("2026-1 LİSTE FİYATI" gibi donemle degisen adlar icin) ve donem
    bilgisi yakalanir.
    """
    ham = tuple(_hucre_metni(b) for b in basliklar)
    alanlar: dict[str, int] = {}
    eslesmeyen: list[str] = []
    donem: str | None = None

    for indeks, baslik in enumerate(ham):
        n = norm(baslik)
        if not n:
            continue

        bulundu: str | None = None
        for alan, adlar in ayarlar.esanlamlilar.items():
            if n in adlar:
                bulundu = alan
                break

        if bulundu is None and ayarlar.fiyat_deseni is not None:
            m = ayarlar.fiyat_deseni.match(n)
            if m:
                bulundu = "fiyat"
                if m.groups():
                    donem = "-".join(g for g in m.groups() if g)

        if bulundu is None:
            eslesmeyen.append(baslik)
        elif bulundu not in alanlar:
            # Ayni alana birden fazla sutun eslesirse ilki gecerlidir; ikincisi
            # eslesmeyen olarak raporlanir ki gozden kacmasin.
            alanlar[bulundu] = indeks
        else:
            eslesmeyen.append(baslik)

    return ColumnMapping(
        alanlar=alanlar,
        baslik_satiri=baslik_satiri,
        ham_basliklar=ham,
        fiyat_donem=donem,
        eslesmeyen=tuple(eslesmeyen),
    )


def inspect_columns(yol: Path | str, ayarlar: KolonAyarlari) -> ColumnMapping:
    """Dosyayi OKUMADAN sadece kolon eslemesini dondurur.

    Yeni bir sirketin listesi geldiginde ilk soru "hangi sutun neye eslesti"
    olur; bunu ogrenmek icin butun dosyayi isleyip LLM'e para harcamak
    gerekmemeli. scripts/karsilastir.py --basliklar bunu kullanir.

    Eslesme kurulamiyorsa KaynakDosyaHatasi firlatir (cozum onerisiyle).
    """
    return _baslik_satirini_bul(_kaynak_satirlari(Path(yol)), ayarlar)


def _baslik_satirini_bul(
    satirlar: Sequence[Sequence[Any]], ayarlar: KolonAyarlari
) -> ColumnMapping:
    """Ilk N satir icinde en cok sutunu eslesen satiri baslik kabul eder.

    Baslik her zaman ilk satir degil: bazi dosyalarda ustte logo/baslik bloklari
    oluyor. Sabit "satir 0" varsayimi yerine skorlama yapiliyor.
    """
    en_iyi: ColumnMapping | None = None
    for i, satir in enumerate(satirlar[: ayarlar.baslik_arama_derinligi]):
        aday = detect_columns(satir, ayarlar, baslik_satiri=i)
        if en_iyi is None or aday.eslesen_sayisi > en_iyi.eslesen_sayisi:
            en_iyi = aday

    if en_iyi is None or en_iyi.eslesen_sayisi < ayarlar.en_az_eslesen_sutun:
        bulunan = en_iyi.eslesen_sayisi if en_iyi else 0
        ilk = [_hucre_metni(h) for h in (satirlar[0] if satirlar else [])]
        raise KaynakDosyaHatasi(
            f"baslik satiri bulunamadi: en iyi adayda {bulunan} sutun eslesti, "
            f"en az {ayarlar.en_az_eslesen_sutun} gerekiyor. "
            f"Ilk satir: {ilk}. "
            f"Cozum: bu dosyanin sutun adlarini config.yaml -> "
            f"kolonlar.esanlamlilar listesine ekleyin; dosya gercekten "
            f"{ayarlar.en_az_eslesen_sutun} sutundan azsa "
            f"kolonlar.en_az_eslesen_sutun degerini dusurun.")
    return en_iyi


# ---------------------------------------------------------------------------
# Dosya okuma
# ---------------------------------------------------------------------------

def _xlsx_satirlari(yol: Path) -> list[list[Any]]:
    try:
        from openpyxl import load_workbook
    except ImportError as hata:  # pragma: no cover
        raise KaynakDosyaHatasi(
            "openpyxl kurulu degil -> pip install -r requirements.txt") from hata

    try:
        kitap = load_workbook(yol, read_only=True, data_only=True)
    except Exception as hata:
        raise KaynakDosyaHatasi(f"xlsx acilamadi ({yol}): {hata}") from hata

    try:
        sayfa = kitap.worksheets[0]
        return [list(satir) for satir in sayfa.iter_rows(values_only=True)]
    finally:
        kitap.close()


def _csv_satirlari(yol: Path) -> list[list[Any]]:
    # utf-8-sig: Excel'in yazdigi BOM'u yutar. Ayrac Turkce Excel'de ";" ama
    # ","  de olabiliyor; ornekten tespit edilir.
    try:
        ham = yol.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        # Eski dosyalar Windows-1254 olabiliyor.
        ham = yol.read_text(encoding="cp1254")
    except OSError as hata:
        raise KaynakDosyaHatasi(f"csv okunamadi ({yol}): {hata}") from hata

    if not ham.strip():
        raise KaynakDosyaHatasi(f"csv bos: {yol}")

    ornek = "\n".join(ham.splitlines()[:5])
    try:
        ayrac = csv.Sniffer().sniff(ornek, delimiters=";,\t").delimiter
    except csv.Error:
        ayrac = ";" if ornek.count(";") >= ornek.count(",") else ","

    return [list(satir) for satir in csv.reader(ham.splitlines(), delimiter=ayrac)]


def _kaynak_satirlari(yol: Path) -> list[list[Any]]:
    uzanti = yol.suffix.lower()
    if uzanti in {".xlsx", ".xlsm"}:
        return _xlsx_satirlari(yol)
    if uzanti == ".csv":
        return _csv_satirlari(yol)
    raise KaynakDosyaHatasi(
        f"desteklenmeyen dosya turu '{uzanti}' ({yol}). "
        f"Beklenen: .xlsx, .xlsm, .csv")


def read_price_list(
    yol: Path | str,
    ayarlar: KolonAyarlari,
    mapping: ColumnMapping | None = None,
) -> tuple[list[RawRow], list[Issue]]:
    """Fiyat listesini okur.

    Doner: (satirlar, sorunlar). Sorunlu satir da listede yer alir; cagiran
    taraf onu rapora tasir, atmaz.

    mapping verilirse baslik tespiti atlanir (ayni sirketin sonraki dosyalari
    icin elle onaylanmis esleme tekrar kullanilabilsin diye).
    """
    yol = Path(yol)
    if not yol.is_file():
        raise KaynakDosyaHatasi(f"dosya bulunamadi: {yol}")

    kaynak = yol.name
    tum_satirlar = _kaynak_satirlari(yol)
    if not tum_satirlar:
        raise KaynakDosyaHatasi(f"dosya bos: {yol}")

    if mapping is None:
        mapping = _baslik_satirini_bul(tum_satirlar, ayarlar)

    sorunlar: list[Issue] = []
    if mapping.eslesmeyen:
        sorunlar.append(Issue(
            kaynak=kaynak, satir_no=mapping.baslik_satiri + 1, seviye="uyari",
            sebep=f"eslenemeyen sutun basligi: {list(mapping.eslesmeyen)}",
            ham=str(list(mapping.ham_basliklar))))
    for zorunlu in ("urun_adi", "fiyat"):
        if zorunlu not in mapping.alanlar:
            sorunlar.append(Issue(
                kaynak=kaynak, satir_no=mapping.baslik_satiri + 1, seviye="hata",
                sebep=f"zorunlu alan bulunamadi: {zorunlu}",
                ham=str(list(mapping.ham_basliklar))))

    satirlar: list[RawRow] = []
    fiyat_indeksi = mapping.indeks("fiyat")

    for ofset, ham_satir in enumerate(tum_satirlar[mapping.baslik_satiri + 1:]):
        satir_no = mapping.baslik_satiri + 2 + ofset
        hucreler = tuple(_hucre_metni(h) for h in ham_satir)

        # Tamamen bos satir dosya dolgusudur, bozuk satir degil.
        if not any(hucreler):
            continue

        alanlar = {
            alan: (hucreler[i] if i < len(hucreler) else "")
            for alan, i in mapping.alanlar.items()
        }

        fiyat: Decimal | None = None
        if fiyat_indeksi is not None:
            ham_fiyat = ham_satir[fiyat_indeksi] if fiyat_indeksi < len(ham_satir) else None
            fiyat = parse_price(ham_fiyat)
            metin_fiyat = _hucre_metni(ham_fiyat)
            if fiyat is None and metin_fiyat:
                sorunlar.append(Issue(
                    kaynak=kaynak, satir_no=satir_no, seviye="hata",
                    sebep=f"fiyat cozulemedi: {metin_fiyat!r}",
                    ham=" | ".join(hucreler)))
            elif fiyat is None:
                sorunlar.append(Issue(
                    kaynak=kaynak, satir_no=satir_no, seviye="uyari",
                    sebep="fiyat hucresi bos",
                    ham=" | ".join(hucreler)))

        if "urun_adi" in mapping.alanlar and not alanlar.get("urun_adi"):
            sorunlar.append(Issue(
                kaynak=kaynak, satir_no=satir_no, seviye="hata",
                sebep="urun adi bos",
                ham=" | ".join(hucreler)))

        satirlar.append(RawRow(
            kaynak=kaynak, satir_no=satir_no, alanlar=alanlar,
            fiyat=fiyat, ham=hucreler))

    return satirlar, sorunlar


def sorun_ozeti(sorunlar: Sequence[Issue]) -> dict[str, int]:
    """Sebep basina sorun sayisi. Rapor yazarken kullanilir."""
    ozet: dict[str, int] = {}
    for s in sorunlar:
        anahtar = s.sebep.split(":")[0]
        ozet[anahtar] = ozet.get(anahtar, 0) + 1
    return ozet
