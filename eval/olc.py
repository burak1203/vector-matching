#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""gold_v1.xlsx ile eslestirme ciktisini karsilastirir. Sadece terminal.

    venv\\Scripts\\python eval/olc.py --cikti data/eslestirme-gold.xlsx

Olcum kosusu (ayni 150 urun, ~150 cagri):
    venv\\Scripts\\python scripts/karsilastir.py --kodlar data/labeled/gold_v1.xlsx \\
        --limit 0 --out data/eslestirme-gold.xlsx

Iki sayi yaniltir, ucuncusu yaniltmaz:
  genel isabet - gold'un cogunda dogru cevap zaten "eslesme yok"; hicbir sey
                 yapmayan sistem bile yuksek alir.
  recall/prec. - dogru ama hatanin NEREDE oldugunu soylemez.
  yesil precision - toplu onaya giden satirlarda ne kadar yanlis var. ASIL BU.
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

PROJE_KOKU = Path(__file__).resolve().parent.parent
if str(PROJE_KOKU) not in sys.path:
    sys.path.insert(0, str(PROJE_KOKU))

from openpyxl import load_workbook

from src.normalize import norm

ESLESIR = "EŞLEŞİR"
# Insanin da karar veremedigi ciftler. FP saymak yanlis olur; metrik disi.
SUPHELI = {"EMİN DEĞİLİM", "KARARSIZ"}


def _oku(yol: Path) -> list[dict]:
    if not yol.is_file():
        raise SystemExit(f"dosya yok: {yol}")
    ws = load_workbook(yol, data_only=True).active
    basliklar = [str(h.value or "") for h in ws[1]]
    satirlar = [{b: ws.cell(r, i + 1).value for i, b in enumerate(basliklar)}
                for r in range(2, ws.max_row + 1)]
    return [s for s in satirlar if any(v is not None for v in s.values())]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Eslestirme ciktisini gold ile olcer.")
    ap.add_argument("--gold", type=Path,
                    default=PROJE_KOKU / "data/labeled/gold_v1.xlsx")
    ap.add_argument("--cikti", type=Path,
                    default=PROJE_KOKU / "data/eslestirme-gold.xlsx")
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):    # pragma: no cover
        pass

    dogru, supheli, gorulen = (defaultdict(set) for _ in range(3))
    for s in _oku(args.gold):
        kod, ad = str(s["a_urun_kodu"]), norm(s["b_urun_adi"])
        gorulen[kod].add(ad)
        (dogru if s["karar"] == ESLESIR
         else supheli if s["karar"] in SUPHELI else defaultdict(set))[kod].add(ad)

    # Dogrusu bilinmeyen urunler (sadece "emin degilim") metrik disi.
    atlanan = {k for k in gorulen if not dogru[k] and supheli[k]}
    tahmin = {str(s["A kod"]): s for s in _oku(args.cikti)
              if str(s["A kod"]) in gorulen and str(s["A kod"]) not in atlanan}

    kova: dict[str, list] = defaultdict(list)
    for kod, s in tahmin.items():
        b = norm(s["B ürün adı"]) if s["B ürün adı"] else ""
        satir = (s["A ürün adı"], s["B ürün adı"] or "(yok)", s["güven"])
        if s["güven"] == "HATA":
            kova["HATA"].append(satir)
        elif b and b in supheli[kod]:
            kova["BELIRSIZ"].append(satir)
        elif dogru[kod]:
            kova["TP" if b in dogru[kod] else "FN" if not b else "VARYANT"].append(satir)
        elif b:
            kova["FP" if b in gorulen[kod] else "FP?"].append(satir)
        else:
            kova["TN"].append(satir)

    n = lambda k: len(kova[k])                                        # noqa: E731
    yes = lambda k: sum(1 for _, _, g in kova[k] if g == "yuksek")    # noqa: E731
    pozitif = sum(1 for k in tahmin if dogru[k])
    onerilen = n("TP") + n("VARYANT") + n("FP") + n("FP?")
    olculen = len(tahmin) - n("HATA") - n("BELIRSIZ")
    eksik = len(gorulen) - len(atlanan) - len(tahmin)

    print(f"gold {len(gorulen)} urun | olculen {len(tahmin)}"
          f" | belirsiz-atlanan {len(atlanan)}"
          + (f" | ciktida YOK {eksik}" if eksik else ""))
    for k, aciklama in (("TP", "dogru eslesme"), ("TN", "dogru 'eslesme yok'"),
                        ("FN", "karsiligi vardi, bulamadi"),
                        ("FP", "gold'da ESLESMEZ olani onerdi (KESIN yanlis)"),
                        ("FP?", "gold'un gormedigi cifti onerdi (dogru olabilir)"),
                        ("VARYANT", "dogru cevap vardi, baska adayi secti"),
                        ("BELIRSIZ", "gold 'emin degilim' demis (metrik disi)"),
                        ("HATA", "cagri basarisiz (metrik disi)")):
        print(f"  {k:8s}{n(k):4d}  {aciklama}")

    if olculen:
        print(f"\ngenel isabet {n('TP') + n('TN')}/{olculen}"
              f" = {(n('TP') + n('TN')) / olculen * 100:.1f}%  <- YANILTIR")
    if pozitif and onerilen:
        print(f"POZITIFLERDE ({pozitif})  recall {n('TP')}/{pozitif}"
              f" = {n('TP') / pozitif * 100:.1f}%   precision {n('TP')}/{onerilen}"
              f" = {n('TP') / onerilen * 100:.1f}%")

    yanlis = n("FP") + n("FP?") + n("VARYANT")
    y_yanlis = yes("FP") + yes("FP?") + yes("VARYANT")
    print(f"\nYESIL (toplu onay, kullanici gormez): dogru {yes('TP')} | "
          f"YANLIS {y_yanlis}")
    print(f"SARI  (tek tek incelenir)           : dogru "
          f"{n('TP') - yes('TP')} | yanlis {yanlis - y_yanlis}")
    if yes("TP") + y_yanlis:
        print(f"yesil precision {yes('TP')}/{yes('TP') + y_yanlis}"
              f" = {yes('TP') / (yes('TP') + y_yanlis) * 100:.1f}%  <- ASIL SAYI")

    for k in ("FP", "FP?", "VARYANT", "FN"):
        if kova[k]:
            print(f"\n{k}:")
            for a, bb, g in kova[k][:5]:
                print(f"  {str(a)[:42]:42s} -> {str(bb)[:36]:36s} [{g}]")

    print("\nNot: gold sadece fuzzy top-3'unu gordu; FP? ve VARYANT satirlari")
    print("gercekte dogru olabilir - bu set onlari dogrulayamaz.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
