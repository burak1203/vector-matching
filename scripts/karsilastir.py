#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Iki fiyat listesini karsilastirir, renklendirilmis xlsx uretir.

    venv\\Scripts\\python scripts/karsilastir.py                 # ilk 50 A urunu
    venv\\Scripts\\python scripts/karsilastir.py --limit 200
    venv\\Scripts\\python scripts/karsilastir.py --limit 0        # TAM KOSU

--limit NEDEN VAR
-----------------
Her A urunu bir LLM cagrisi demek. Tam liste 1341 cagri; yanlis bir prompt ya
da yanlis bir model adiyla baslatilan tam kosu hem para hem zaman yakar.
Varsayilan 50: once kucuk bir ornekte cikti gozle kontrol edilir, sonra
--limit 0 ile tamami kosulur. Tam kosunun ACIKCA istenmesi gerekir; sessiz
varsayilan degildir.

Limit uygulanirken A listesi bastan kesilir (rastgele ornekleme yok): ayni
komut ayni ciktiyi versin, cache isini yapsin diye.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

PROJE_KOKU = Path(__file__).resolve().parent.parent
if str(PROJE_KOKU) not in sys.path:
    sys.path.insert(0, str(PROJE_KOKU))

from src.config import bolum, env_yukle, load_config          # noqa: E402
from src.export import write_xlsx                             # noqa: E402
from src.io_excel import (                                    # noqa: E402
    KaynakDosyaHatasi, KolonAyarlari, read_price_list, sorun_ozeti)
from src.pipeline import Ozet, run, yeniden_dene              # noqa: E402

VARSAYILAN_LIMIT = 50


def _yaz(mesaj: str = "") -> None:
    print(mesaj, flush=True)


def _a_listesini_bul(verilen: Path | None) -> Path:
    if verilen is not None:
        return verilen
    bulunan = sorted((PROJE_KOKU / "data" / "raw").glob("*.xlsx"))
    if len(bulunan) != 1:
        raise SystemExit(
            f"data/raw icinde tam olarak 1 xlsx bekleniyordu, {len(bulunan)} "
            f"bulundu. --a ile acikca belirtin.")
    return bulunan[0]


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


def _listeyi_oku(yol: Path, ayarlar: KolonAyarlari, etiket: str):
    satirlar, sorunlar = read_price_list(yol, ayarlar)
    hata = sum(1 for s in sorunlar if s.seviye == "hata")
    _yaz(f"{etiket}: {len(satirlar)} satir  ({hata} hata, "
         f"{len(sorunlar) - hata} uyari)  <- {yol.name}")
    # Sorunlar sessizce yutulmaz: hangi sebep kac kez, ozetle gorunsun.
    for sebep, adet in sorted(sorun_ozeti(sorunlar).items(),
                              key=lambda p: -p[1])[:5]:
        _yaz(f"     {adet:5d}  {sebep}")
    return satirlar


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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Iki fiyat listesini karsilastirir, renkli xlsx uretir.")
    ap.add_argument("--a", type=Path, default=None,
                    help="A listesi (.xlsx). Verilmezse data/raw'daki tek xlsx.")
    ap.add_argument("--b", type=Path,
                    default=PROJE_KOKU / "data/raw/gunsan_2026_2.csv",
                    help="B listesi (.csv veya .xlsx)")
    ap.add_argument("--out", type=Path,
                    default=PROJE_KOKU / "data/eslestirme.xlsx",
                    help="cikti xlsx")
    ap.add_argument("--limit", type=int, default=VARSAYILAN_LIMIT,
                    help=f"islenecek A urunu sayisi (varsayilan "
                         f"{VARSAYILAN_LIMIT}; TAM KOSU icin 0)")
    ap.add_argument("--kodlar", type=Path, default=None,
                    help="sadece bu dosyadaki A urun kodlarini isle "
                         "(orn. data/labeled/gold_v1.xlsx). --limit'ten once "
                         "uygulanir; olcum kosusu icin.")
    ap.add_argument("--config", type=Path, default=None, help="config.yaml yolu")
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
    ayarlar = KolonAyarlari.from_config(bolum(cfg, "kolonlar"))

    a_yolu = _a_listesini_bul(args.a)
    if not args.b.is_file():
        raise SystemExit(f"B listesi bulunamadi: {args.b}")

    try:
        a_satirlar = _listeyi_oku(a_yolu, ayarlar, "A")
        b_satirlar = _listeyi_oku(args.b, ayarlar, "B")
    except KaynakDosyaHatasi as hata:
        raise SystemExit(f"kaynak dosya okunamadi: {hata}") from hata

    if args.kodlar is not None:
        # Olcum kosusu: gold setiyle ayni A urunlerini isle ki eval/olc.py
        # dogrudan karsilastirabilsin. Yoksa prompt degisimini olcmek icin
        # her seferinde tam kosu (1341 cagri) gerekirdi.
        istenen = _kodlari_oku(args.kodlar)
        secili = [s for s in a_satirlar
                  if (s.get("urun_kodu") or s.get("uretim_kodu")) in istenen]
        _yaz(f"\n  KODLAR: {args.kodlar.name} icindeki {len(istenen)} koddan "
             f"{len(secili)} tanesi A listesinde bulundu.")
        if not secili:
            raise SystemExit("hicbir kod eslesmedi; --kodlar dosyasini kontrol edin.")
        a_satirlar = secili

    if args.limit:
        if args.limit < len(a_satirlar):
            _yaz(f"\n  ! LIMIT: A listesinin ilk {args.limit} satiri islenecek "
                 f"({len(a_satirlar)} satirin tamami degil).")
            _yaz(f"    Tam kosu icin:  --limit 0")
            a_satirlar = a_satirlar[:args.limit]
        else:
            _yaz(f"\n  (limit {args.limit}, liste zaten {len(a_satirlar)} satir "
                 f"- tamami islenecek)")
    else:
        _yaz(f"\n  TAM KOSU: {len(a_satirlar)} A urunu, "
             f"{len(a_satirlar)} LLM cagrisi.")

    _yaz()
    ozet = Ozet()
    basla = time.monotonic()
    try:
        satirlar = run(a_satirlar, b_satirlar, cfg, ozet=ozet, ilerleme=_yaz)
        # Patlayan cagri "eslesme yok" demek degil, "cevap alinamadi" demektir.
        # Basarisiz cevap cache'lenmedigi icin bu gercekten yeniden dener.
        hatali = sum(1 for s in satirlar if s.hata and s.adaylar)
        if hatali:
            _yaz(f"yeniden deneme: {hatali} basarisiz cagri")
            satirlar = yeniden_dene(satirlar, cfg, ozet=ozet)
    except RuntimeError as hata:
        # Anahtar yok, saglayici ulasilmiyor gibi kosuyu bastan bitiren durumlar.
        raise SystemExit(f"kosu baslatilamadi: {hata}") from hata
    sure = time.monotonic() - basla

    write_xlsx(satirlar, args.out)
    _ozeti_yaz(ozet, sure)
    _yaz()
    _yaz(f"[yazildi] {args.out}")
    _yaz("KARAR sutununu doldurup dosyayi saklayin.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
