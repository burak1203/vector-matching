#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Fiyat listelerini capaya karsi karsilastirir, renklendirilmis xlsx uretir.

    venv\\Scripts\\python scripts/karsilastir.py                      # ilk 50 urun
    venv\\Scripts\\python scripts/karsilastir.py --sirket gunsan       # tek sirket
    venv\\Scripts\\python scripts/karsilastir.py --limit 0             # TAM KOSU
    venv\\Scripts\\python scripts/karsilastir.py --basliklar           # API'ye cikmaz

CAPA MODELI
-----------
sirketler.yaml varsa kosu ona gore kurulur: bir sirket capadir, digerleri
capaya karsi AYRI AYRI kosulur ve her biri KENDI dosyasina yazar
(data/output/<kod>.xlsx). Tum ikili karsilastirma yapilmaz.

--sirket verilmezse capa disindaki butun sirketler SIRAYLA kosulur. Bir
sirketin sonucu baska bir sirketin sutununa kopyalanmaz; her sutunun arkasinda
kendi LLM kosusu vardir.

Iki dosyayi elle vermek (--a / --b) hala calisir; sirketler.yaml yoksa ya da
--a/--b acikca verildiyse eski davranis gecerlidir.

--limit NEDEN VAR
-----------------
Her A urunu bir LLM cagrisi demek. Tam liste 1341 cagri; yanlis bir prompt ya
da yanlis bir model adiyla baslatilan tam kosu hem para hem zaman yakar.
Varsayilan 50: once kucuk bir ornekte cikti gozle kontrol edilir, sonra
--limit 0 ile tamami kosulur. Tam kosunun ACIKCA istenmesi gerekir; sessiz
varsayilan degildir.

Limit uygulanirken A listesi bastan kesilir (rastgele ornekleme yok): ayni
komut ayni ciktiyi versin, cache isini yapsin diye.

DILIMLEME
---------
A listesi config.yaml -> kosu.dilim boyutunda parcalar halinde islenir; her
parcadan sonra cikti dosyasina ARA KAYIT yazilir. Surec ortada olurse o ana
kadarki is kaybolmaz. Dilimleme sonucu degistirmez: adaylar her zaman B
havuzunun tamamindan cekilir, sadece A tarafi bolunur.
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

PROJE_KOKU = Path(__file__).resolve().parent.parent
if str(PROJE_KOKU) not in sys.path:
    sys.path.insert(0, str(PROJE_KOKU))

from src.config import bolum, env_yukle, load_config          # noqa: E402
from src.export import write_xlsx                             # noqa: E402
from src.io_excel import (                                    # noqa: E402
    KaynakDosyaHatasi, KolonAyarlari, RawRow, inspect_columns, read_price_list,
    sorun_ozeti)
from src.pipeline import (                                    # noqa: E402
    MatchRow, Ozet, cakisma_korumasi, run, sayimlari_guncelle, yeniden_dene)
from src.sirketler import SirketHatasi                        # noqa: E402
from src.sirketler import VARSAYILAN_SIRKETLER                # noqa: E402
from src.sirketler import yukle as sirketleri_yukle           # noqa: E402

VARSAYILAN_LIMIT = 50
VARSAYILAN_DILIM = 500
CIKTI_DIZINI = PROJE_KOKU / "data" / "output"
VARSAYILAN_B = PROJE_KOKU / "data" / "raw" / "gunsan_2026_2.csv"
VARSAYILAN_CIKTI = PROJE_KOKU / "data" / "eslestirme.xlsx"

ZORUNLU_ALANLAR = ("urun_adi", "urun_kodu", "fiyat")


def _yaz(mesaj: str = "") -> None:
    print(mesaj, flush=True)


def _girintili(mesaj: str) -> None:
    _yaz(f"    {mesaj}")


# ---------------------------------------------------------------------------
# Kosu plani
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Is:
    """Tek bir kosu: A (capa) x B (karsi taraf) -> tek cikti dosyasi.

    Her sirket icin ayri bir Is uretilir. Ayni sonucun iki sutuna
    kopyalanmasi diye bir sey yok: her Is kendi embed/LLM kosusunu yapar,
    kendi dosyasini yazar.
    """

    a_etiket: str
    b_etiket: str
    a_yolu: Path
    b_yolu: Path
    a_ayarlar: KolonAyarlari
    b_ayarlar: KolonAyarlari
    cikti: Path

    @property
    def etiket(self) -> str:
        return f"{self.a_etiket}  x  {self.b_etiket}"


def _sirket_modu(args) -> bool:
    """sirketler.yaml'a gore mi kosulacak, iki dosya eliyle mi?

    --sirket verildiyse sirket modu zorunlu. --a/--b acikca verildiyse
    kullanici iki dosyayi kendisi secmis demektir. Ikisi de yoksa
    sirketler.yaml varsa o kullanilir.
    """
    if args.sirket is not None:
        return True
    if args.a is not None or args.b is not None:
        return False
    return Path(args.sirketler).is_file()


def _isleri_kur(args, kolon_cfg) -> list[Is]:
    isler = (_sirket_isleri(args, kolon_cfg) if _sirket_modu(args)
             else [_ikili_is(args, kolon_cfg)])
    _dosyalari_dogrula(isler)
    return isler


def _sirket_isleri(args, kolon_cfg) -> list[Is]:
    try:
        sirketler = sirketleri_yukle(args.sirketler)
    except SirketHatasi as hata:
        raise SystemExit(str(hata)) from hata

    capa = sirketler.capa
    if args.sirket is not None:
        try:
            hedef = sirketler.bul(args.sirket)
        except SirketHatasi as hata:
            raise SystemExit(str(hata)) from hata
        if hedef.capa:
            digerleri = ", ".join(s.kod for s in sirketler.digerleri)
            raise SystemExit(
                f"'{hedef.kod}' capa sirketin kendisi; capa kendisiyle "
                f"karsilastirilmaz.\n  Capa disi kodlar: {digerleri}")
        hedefler = [hedef]
    else:
        hedefler = list(sirketler.digerleri)

    if args.out is not None and len(hedefler) != 1:
        raise SystemExit(
            "--out yalnizca tek bir sirket kosulurken kullanilabilir "
            "(--sirket <kod> ile birlikte).\n"
            "  Butun sirketler kosulurken her sirket KENDI dosyasina yazar "
            "(data/output/<kod>.xlsx);\n"
            "  tek bir dosya verilseydi sonuclar birbirinin ustune yazardi.")

    try:
        a_ayarlar = capa.kolon_ayarlari(kolon_cfg)
        isler = []
        for hedef in hedefler:
            cikti = (args.out if args.out is not None
                     else CIKTI_DIZINI / f"{hedef.kod}.xlsx")
            isler.append(Is(
                a_etiket=f"{capa.ad} [capa]",
                b_etiket=f"{hedef.ad} [{hedef.kod}]",
                a_yolu=capa.dosya,
                b_yolu=hedef.dosya,
                a_ayarlar=a_ayarlar,
                b_ayarlar=hedef.kolon_ayarlari(kolon_cfg),
                cikti=cikti,
            ))
    except SirketHatasi as hata:
        raise SystemExit(str(hata)) from hata
    return isler


def _ikili_is(args, kolon_cfg) -> Is:
    ayarlar = KolonAyarlari.from_config(kolon_cfg)
    b_yolu = args.b if args.b is not None else VARSAYILAN_B
    return Is(
        a_etiket="A",
        b_etiket="B",
        a_yolu=_a_listesini_bul(args.a),
        b_yolu=b_yolu,
        a_ayarlar=ayarlar,
        b_ayarlar=ayarlar,
        cikti=args.out if args.out is not None else VARSAYILAN_CIKTI,
    )


def _dosyalari_dogrula(isler: Sequence[Is]) -> None:
    """Hicbir kosu baslamadan once butun kaynak dosyalar yerinde mi.

    Sirali kosuda ucuncu sirketin dosyasi yoksa bunu ilk iki kosunun
    parasini harcadiktan sonra ogrenmek istemeyiz.
    """
    eksik: list[str] = []
    for is_ in isler:
        for etiket, yol in ((is_.a_etiket, is_.a_yolu),
                            (is_.b_etiket, is_.b_yolu)):
            if not Path(yol).is_file() and str(yol) not in eksik:
                eksik.append(str(yol))
    if eksik:
        satirlar = "\n".join(f"    {y}" for y in eksik)
        raise SystemExit(
            f"kaynak dosya bulunamadi:\n{satirlar}\n"
            f"  Yollari sirketler.yaml icinde duzeltin ya da --a/--b ile "
            f"acikca verin.")


def _a_listesini_bul(verilen: Path | None) -> Path:
    if verilen is not None:
        return verilen
    bulunan = sorted((PROJE_KOKU / "data" / "raw").glob("*.xlsx"))
    if len(bulunan) != 1:
        adlar = "\n".join(f"    {y.name}" for y in bulunan) or "    (hic yok)"
        raise SystemExit(
            f"data/raw icinde tam olarak 1 xlsx bekleniyordu, {len(bulunan)} "
            f"bulundu:\n{adlar}\n"
            f"  Hangisinin A hangisinin B oldugunu kod bilemez; ikisini de\n"
            f"  acikca verin:  --a \"...\" --b \"...\"\n"
            f"  (Urun sayisi FAZLA olan A olmali: her A urunu icin B'de\n"
            f"   karsilik aranir, A'da olmayan urun ciktida hic gorunmez.)\n"
            f"  Ikiden fazla sirket varsa sirketler.yaml kurun ve\n"
            f"  --sirket <kod> kullanin.")
    return bulunan[0]


# ---------------------------------------------------------------------------
# Kolon eslemesi (API'ye cikmayan inceleme modu)
# ---------------------------------------------------------------------------

def _basliklari_goster(yol: Path, ayarlar: KolonAyarlari, etiket: str) -> bool:
    """Hangi sutunun neye eslestigini basar. API'ye CIKMAZ, para harcamaz.

    Yeni bir sirketin listesi geldiginde ilk is budur: config.yaml'daki
    esanlamli listesi (ve sirketler.yaml'daki ezmeler) bu dosyanin basliklarini
    taniyor mu? Tanimiyorsa kosmadan once burada gorulur.

    Doner: zorunlu alanlarin hepsi eslesti mi.
    """
    _yaz(f"--- {etiket}: {Path(yol).name}")
    try:
        esleme = inspect_columns(yol, ayarlar)
    except KaynakDosyaHatasi as hata:
        _yaz(f"    HATA: {hata}")
        return False

    _yaz(f"    baslik satiri: {esleme.baslik_satiri + 1}"
         f"   ({esleme.eslesen_sayisi} sutun eslesti)")
    if esleme.fiyat_donem:
        _yaz(f"    fiyat donemi : {esleme.fiyat_donem}")

    for alan in sorted(esleme.alanlar):
        indeks = esleme.alanlar[alan]
        isaret = " *" if alan in ZORUNLU_ALANLAR else ""
        _yaz(f"      {alan:<16s} <- {esleme.ham_basliklar[indeks]!r}{isaret}")

    eksik = [a for a in ZORUNLU_ALANLAR if a not in esleme.alanlar]
    if eksik:
        _yaz(f"    EKSIK ZORUNLU ALAN: {', '.join(eksik)}")
        if esleme.eslesmeyen:
            _yaz(f"    Eslesmeyen basliklar: "
                 f"{', '.join(repr(b) for b in esleme.eslesmeyen)}")
        _yaz(f"    Cozum: config.yaml -> kolonlar.esanlamlilar altinda ilgili")
        _yaz(f"    alanin listesine bu dosyadaki basligi ekleyin (ya da")
        _yaz(f"    sirketler.yaml -> ilgili sirketin 'kolonlar' bolumune).")
    elif esleme.eslesmeyen:
        _yaz(f"    (kullanilmayan sutun: "
             f"{', '.join(repr(b) for b in esleme.eslesmeyen)})")
    return not eksik


def _basliklar_modu(isler: Sequence[Is]) -> int:
    _yaz("Kolon eslemesi (dosyalar okunmuyor, API'ye cikilmiyor):\n")
    ilk = isler[0]
    # Capa butun islerde ayni dosya; bir kez gosterilir.
    tamam = _basliklari_goster(ilk.a_yolu, ilk.a_ayarlar, ilk.a_etiket)
    for is_ in isler:
        _yaz()
        tamam = _basliklari_goster(is_.b_yolu, is_.b_ayarlar, is_.b_etiket) and tamam
    _yaz()
    if tamam:
        _yaz("Butun taraflar hazir. Simdi kucuk bir kosu deneyin:")
        _yaz("  scripts/karsilastir.py --limit 50")
        return 0
    _yaz("config.yaml (ya da sirketler.yaml -> kolonlar) duzeltilmeden "
         "kosu yapilamaz.")
    return 1


# ---------------------------------------------------------------------------
# Okuma / suzme
# ---------------------------------------------------------------------------

def _listeyi_oku(yol: Path, ayarlar: KolonAyarlari, etiket: str):
    satirlar, sorunlar = read_price_list(yol, ayarlar)
    hata = sum(1 for s in sorunlar if s.seviye == "hata")
    _yaz(f"{etiket}: {len(satirlar)} satir  ({hata} hata, "
         f"{len(sorunlar) - hata} uyari)  <- {Path(yol).name}")
    # Sorunlar sessizce yutulmaz: hangi sebep kac kez, ozetle gorunsun.
    for sebep, adet in sorted(sorun_ozeti(sorunlar).items(),
                              key=lambda p: -p[1])[:5]:
        _yaz(f"     {adet:5d}  {sebep}")
    return satirlar


def _kodlari_oku(yol: Path) -> set[str]:
    """Bir xlsx'ten A urun kodlarini toplar (gold seti ya da onceki cikti)."""
    from openpyxl import load_workbook

    if not yol.is_file():
        raise SystemExit(f"--kodlar dosyasi yok: {yol}")
    ws = load_workbook(yol, data_only=True).active
    basliklar = [str(h.value or "").strip() for h in ws[1]]
    for aday in ("a_urun_kodu", "A kod", "ÜRÜN KODU", "urun_kodu"):
        if aday in basliklar:
            sutun = basliklar.index(aday) + 1
            break
    else:
        raise SystemExit(
            f"--kodlar dosyasinda kod sutunu bulunamadi: {basliklar}")
    return {str(ws.cell(r, sutun).value) for r in range(2, ws.max_row + 1)
            if ws.cell(r, sutun).value is not None}


def _kodlarla_suz(a_satirlar: list[RawRow], kodlar: Path | None) -> list[RawRow]:
    if kodlar is None:
        return a_satirlar
    # Olcum kosusu: gold setiyle ayni A urunlerini isle ki eval/olc.py
    # dogrudan karsilastirabilsin. Yoksa prompt degisimini olcmek icin
    # her seferinde tam kosu (1341 cagri) gerekirdi.
    istenen = _kodlari_oku(kodlar)
    secili = [s for s in a_satirlar
              if (s.get("urun_kodu") or s.get("uretim_kodu")) in istenen]
    _yaz(f"\n  KODLAR: {kodlar.name} icindeki {len(istenen)} koddan "
         f"{len(secili)} tanesi A listesinde bulundu.")
    if not secili:
        raise SystemExit("hicbir kod eslesmedi; --kodlar dosyasini kontrol edin.")
    return secili


def _limit_uygula(a_satirlar: list[RawRow], limit: int) -> list[RawRow]:
    if limit:
        if limit < len(a_satirlar):
            _yaz(f"\n  ! LIMIT: A listesinin ilk {limit} satiri islenecek "
                 f"({len(a_satirlar)} satirin tamami degil).")
            _yaz(f"    Tam kosu icin:  --limit 0")
            return a_satirlar[:limit]
        _yaz(f"\n  (limit {limit}, liste zaten {len(a_satirlar)} satir "
             f"- tamami islenecek)")
        return a_satirlar
    _yaz(f"\n  TAM KOSU: {len(a_satirlar)} A urunu, "
         f"{len(a_satirlar)} LLM cagrisi.")
    return a_satirlar


# ---------------------------------------------------------------------------
# Dilimli kosu
# ---------------------------------------------------------------------------

def _dilim_boyu(cfg) -> int:
    ham = bolum(cfg, "kosu").get("dilim", VARSAYILAN_DILIM)
    try:
        deger = int(ham)
    except (TypeError, ValueError) as hata:
        raise SystemExit(
            f"config.yaml -> kosu.dilim tam sayi olmali: {ham!r}") from hata
    if deger < 0:
        raise SystemExit(
            "config.yaml -> kosu.dilim negatif olamaz (0 = dilimleme yok).")
    return deger


def _dilimle(satirlar: Sequence[RawRow], dilim: int) -> list[list[RawRow]]:
    if dilim <= 0 or dilim >= len(satirlar):
        return [list(satirlar)]
    return [list(satirlar[i:i + dilim])
            for i in range(0, len(satirlar), dilim)]


def _ara_kayit(satirlar: Sequence[MatchRow], cikti: Path) -> None:
    """Dilim sonu kaydi: surec olurse elde bir sey kalsin.

    Once gecici dosyaya yazilip sonra yerine tasinir; yarim yazilmis bir xlsx
    birakip "dosya var ama acilmiyor" durumuna dusulmesin.
    """
    gecici = cikti.with_name(cikti.name + ".yaziliyor")
    write_xlsx(satirlar, gecici)
    gecici.replace(cikti)
    _yaz(f"    ara kayit: {len(satirlar)} satir -> {cikti.name}")


def _dilimli_kos(a_satirlar, b_satirlar, cfg, cikti: Path,
                 dilim: int) -> tuple[list[MatchRow], Ozet]:
    """A listesini dilim dilim isler, her dilimden sonra ara kayit yazar.

    Ozet dilimler boyunca PAYLASILIR: embed/llm sayaclari kendiliginden
    birikir (+= ile yazilirlar). Ama bazi alanlar run()/yeniden_dene()
    tarafindan ATANIR - onlari dilim basinda sifirlayip toplamlarini burada
    biriktiriyoruz, yoksa son dilimin degeri butun kosunun degeri gibi
    gorunurdu.
    """
    ozet = Ozet()
    satirlar: list[MatchRow] = []
    toplam_adsiz = toplam_fiyat = toplam_ikinci = toplam_kalici = 0

    parcalar = _dilimle(a_satirlar, dilim)
    cok = len(parcalar) > 1
    if cok:
        _yaz(f"  DILIM: {len(a_satirlar)} A urunu {len(parcalar)} parcada "
             f"islenecek (parca boyu {dilim}); her parca sonunda ara kayit.")

    for sira, parca in enumerate(parcalar, start=1):
        if cok:
            _yaz(f"\n  --- dilim {sira}/{len(parcalar)}  ({len(parca)} urun)")
        ozet.a_adsiz = 0
        ozet.fiyat_orani_dusen = 0
        ozet.llm_ikinci_deneme = 0
        ozet.llm_kalici_hata = 0

        yeni = run(parca, b_satirlar, cfg, ozet=ozet, ilerleme=_girintili)
        # Patlayan cagri "eslesme yok" demek degil, "cevap alinamadi" demektir.
        # Basarisiz cevap cache'lenmedigi icin bu gercekten yeniden dener.
        hatali = sum(1 for s in yeni if s.hata and s.adaylar)
        if hatali:
            _yaz(f"    yeniden deneme: {hatali} basarisiz cagri")
            yeni = yeniden_dene(yeni, cfg, ozet=ozet)

        toplam_adsiz += ozet.a_adsiz
        toplam_fiyat += ozet.fiyat_orani_dusen
        toplam_ikinci += ozet.llm_ikinci_deneme
        toplam_kalici += ozet.llm_kalici_hata
        satirlar.extend(yeni)
        if cok:
            _ara_kayit(satirlar, cikti)

    ozet.a_satir = len(a_satirlar)
    ozet.a_adsiz = toplam_adsiz
    ozet.fiyat_orani_dusen = toplam_fiyat
    ozet.llm_ikinci_deneme = toplam_ikinci
    ozet.llm_kalici_hata = toplam_kalici

    if cok:
        # Dilim ICINDE calisan cakisma korumasi dilimler ARASI cakismayi
        # goremez; tum satirlar elde olunca bir kez daha calistiriyoruz.
        # Fonksiyon idempotent: dusmus satir tekrar dusmez, not tekrarlanmaz.
        # (Bilinen sinir: bir grup dilimlere yayilmissa gerekcedeki "[N urun
        # ayni B'yi secti]" sayisi ilk gecisin sayisi olarak kalir; dusurme
        # karari yine tum satirlar uzerinden verilir.)
        satirlar = cakisma_korumasi(satirlar)

    sayimlari_guncelle(ozet, satirlar)
    return satirlar, ozet


# ---------------------------------------------------------------------------
# Ozet
# ---------------------------------------------------------------------------

def _ozeti_yaz(ozet: Ozet, sure: float) -> None:
    _yaz()
    _yaz("=" * 66)
    _yaz("  OZET")
    _yaz("=" * 66)
    toplam = ozet.yesil + ozet.sari + ozet.kirmizi
    if toplam:
        _yaz(f"  YESIL  {ozet.yesil:5d}  ({ozet.yesil / toplam * 100:5.1f}%)"
             f"  yuksek guven, toplu onaylanabilir")
        _yaz(f"  SARI   {ozet.sari:5d}  ({ozet.sari / toplam * 100:5.1f}%)"
             f"  orta guven, tek tek bakilir")
        _yaz(f"  KIRMIZI{ozet.kirmizi:5d}  ({ozet.kirmizi / toplam * 100:5.1f}%)"
             f"  eslesme yok / dusuk guven / hata")
    _yaz()
    _yaz(f"  eslesme onerilmeyen satir : {ozet.secim_yok}"
         f"   ('hicbiri' beklenen bir cevaptir)")
    if ozet.a_adsiz:
        _yaz(f"  adi bos A satiri          : {ozet.a_adsiz}"
             f"   (dusurulmedi, kirmizi olarak ciktida)")
    if ozet.b_adsiz:
        _yaz(f"  adi bos B satiri          : {ozet.b_adsiz}"
             f"   (aday havuzuna alinamadi)")
    _yaz(f"  B aday havuzu             : {ozet.b_havuz} benzersiz normalize ad")
    if ozet.b_varyant_ustu:
        _yaz(f"  tekillestirilen B satiri  : {ozet.b_varyant_ustu}"
             f"   (ayni ada sahip renk/seri varyantlari)")

    if ozet.fiyat_orani_dusen:
        _yaz(f"  fiyat orani korumasi      : {ozet.fiyat_orani_dusen} satir"
             f"   (yuksek guven ortaya cekildi, gerekcede not var)")
    if ozet.cakisan_b:
        _yaz(f"  cakisma korumasi          : {ozet.cakisma_dusen} satir dustu"
             f"   ({ozet.cakisan_b} B urununu birden fazla A urunu sectti)")

    _yaz()
    e, l = ozet.embed_sayac, ozet.llm_sayac
    _yaz(f"  embed : {e.toplam} metin, {e.cacheden} cache'ten, "
         f"{e.api_metin} API'ye ({e.api_cagrisi} istek)")
    _yaz(f"  llm   : {l.toplam} istek, {l.cacheden} cache'ten, "
         f"{l.api_cagrisi} API'ye")
    if ozet.llm_ikinci_deneme:
        _yaz(f"          {ozet.llm_ikinci_deneme} cagri yeniden denendi")
    if ozet.llm_kalici_hata:
        _yaz(f"          {ozet.llm_kalici_hata} cagri IKI DENEMEDE DE "
             f"BASARISIZ - satirlar kirmizi, guven alani 'HATA' "
             f"('eslesme yok' DEGIL)")
    elif ozet.llm_ikinci_deneme:
        _yaz(f"          hepsi ikinci denemede basarili")
    if l.onarilan:
        _yaz(f"          {l.onarilan} cevap JSON disi icerikle geldi ve "
             f"onarildi (prompt'a bakilmali)")
    _yaz(f"  sure  : {sure:.1f} sn")


# ---------------------------------------------------------------------------
# Tek isin kosulmasi
# ---------------------------------------------------------------------------

def _isi_kos(is_: Is, args, cfg, dilim: int) -> None:
    a_satirlar = _listeyi_oku(is_.a_yolu, is_.a_ayarlar, f"A  {is_.a_etiket}")
    b_satirlar = _listeyi_oku(is_.b_yolu, is_.b_ayarlar, f"B  {is_.b_etiket}")

    a_satirlar = _kodlarla_suz(a_satirlar, args.kodlar)
    a_satirlar = _limit_uygula(a_satirlar, args.limit)

    _yaz()
    basla = time.monotonic()
    satirlar, ozet = _dilimli_kos(a_satirlar, b_satirlar, cfg, is_.cikti, dilim)
    sure = time.monotonic() - basla

    write_xlsx(satirlar, is_.cikti)
    _ozeti_yaz(ozet, sure)
    _yaz()
    _yaz(f"[yazildi] {is_.cikti}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Fiyat listelerini capaya karsi karsilastirir, "
                    "renkli xlsx uretir.")
    ap.add_argument("--sirket", default=None,
                    help="sirketler.yaml'daki kod; sadece o sirketi capaya "
                         "karsi kosar. Verilmezse capa disindaki BUTUN "
                         "sirketler sirayla kosulur.")
    ap.add_argument("--sirketler", type=Path, default=VARSAYILAN_SIRKETLER,
                    help="sirket tanim dosyasi (varsayilan sirketler.yaml)")
    ap.add_argument("--a", type=Path, default=None,
                    help="A listesi (.xlsx). sirketler.yaml yerine iki dosyayi "
                         "elle vermek icin.")
    ap.add_argument("--b", type=Path, default=None,
                    help="B listesi (.csv veya .xlsx)")
    ap.add_argument("--out", type=Path, default=None,
                    help="cikti xlsx. Sirket modunda yalnizca --sirket ile "
                         "birlikte kullanilabilir.")
    ap.add_argument("--limit", type=int, default=VARSAYILAN_LIMIT,
                    help=f"islenecek A urunu sayisi (varsayilan "
                         f"{VARSAYILAN_LIMIT}; TAM KOSU icin 0)")
    ap.add_argument("--kodlar", type=Path, default=None,
                    help="sadece bu dosyadaki A urun kodlarini isle "
                         "(orn. data/labeled/gold_v1.xlsx). --limit'ten once "
                         "uygulanir; olcum kosusu icin.")
    ap.add_argument("--config", type=Path, default=None, help="config.yaml yolu")
    ap.add_argument("--basliklar", action="store_true",
                    help="sadece sutun eslemesini goster ve cik. API'ye "
                         "cikmaz, para harcamaz. Yeni bir sirket listesinde "
                         "ONCE bunu calistirin.")
    args = ap.parse_args(argv)

    for akis in (sys.stdout, sys.stderr):
        try:
            akis.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):    # pragma: no cover
            pass

    if args.limit < 0:
        raise SystemExit("--limit negatif olamaz (tam kosu icin 0 verin).")

    env_yukle()
    cfg = load_config(args.config)
    kolon_cfg = bolum(cfg, "kolonlar")

    isler = _isleri_kur(args, kolon_cfg)
    if args.basliklar:
        return _basliklar_modu(isler)

    dilim = _dilim_boyu(cfg)
    tek = len(isler) == 1
    yazilan: list[Path] = []
    basarisiz: list[str] = []

    for sira, is_ in enumerate(isler, start=1):
        if not tek:
            _yaz()
            _yaz("#" * 66)
            _yaz(f"#  {sira}/{len(isler)}   {is_.etiket}")
            _yaz("#" * 66)
        try:
            _isi_kos(is_, args, cfg, dilim)
        except (KaynakDosyaHatasi, RuntimeError) as hata:
            if tek:
                # Devam edilecek baska is yok; eski davranis: yuksek sesle bit.
                raise SystemExit(f"kosu baslatilamadi: {hata}") from hata
            # Sirali kosuda bir sirketin patlamasi digerlerinin bitmis isini
            # cope atmamali. Sessizce gecilmez: burada ve sonda raporlanir.
            _yaz()
            _yaz(f"  !! ATLANDI - {is_.etiket}: {hata}")
            basarisiz.append(is_.etiket)
            continue
        yazilan.append(is_.cikti)

    if not tek:
        _yaz()
        _yaz("=" * 66)
        _yaz("  KOSU SONU")
        _yaz("=" * 66)
        for yol in yazilan:
            _yaz(f"  [yazildi] {yol}")
        for etiket in basarisiz:
            _yaz(f"  [BASARISIZ] {etiket}")
        if yazilan:
            _yaz()
            _yaz("  Tek tabloda gormek icin:  scripts/birlestir.py")

    _yaz()
    _yaz("KARAR sutununu doldurup dosyayi saklayin.")
    return 1 if basarisiz else 0


if __name__ == "__main__":
    raise SystemExit(main())
