# -*- coding: utf-8 -*-
"""config.yaml okuma.

Birden fazla modul ayar okudugu icin ayri bir modul; baska sorumlulugu yok.
Ayarlarin YORUMLANMASI burada degil, ilgili modulde olur (io_excel kolon
eslemesini, normalize sozlukleri kendisi kurar). Boylece testler dosya sistemine
dokunmadan sozluk verip modulleri surebilir.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

# Depo kokunu bu dosyanin konumundan bul (src/config.py -> proje koku).
PROJE_KOKU = Path(__file__).resolve().parent.parent
VARSAYILAN_CONFIG = PROJE_KOKU / "config.yaml"


class ConfigHatasi(Exception):
    """config.yaml okunamadi veya beklenen yapida degil."""


def load_config(yol: Path | str | None = None) -> dict[str, Any]:
    """config.yaml'i sozluk olarak dondurur.

    Hata yutulmaz: dosya yoksa veya YAML bozuksa ConfigHatasi firlatilir.
    """
    yol = Path(yol) if yol is not None else VARSAYILAN_CONFIG
    if not yol.is_file():
        raise ConfigHatasi(f"config dosyasi bulunamadi: {yol}")

    try:
        icerik = yaml.safe_load(yol.read_text(encoding="utf-8"))
    except yaml.YAMLError as hata:
        raise ConfigHatasi(f"config dosyasi cozumlenemedi ({yol}): {hata}") from hata

    if icerik is None:
        return {}
    if not isinstance(icerik, dict):
        raise ConfigHatasi(
            f"config dosyasinin koku sozluk olmali, {type(icerik).__name__} bulundu: {yol}")
    return icerik


def bolum(cfg: dict[str, Any], *yol: str) -> dict[str, Any]:
    """Ic ice bolumu guvenli okur: bolum(cfg, "normalizasyon", "kisaltmalar").

    Eksik bolum bos sozluk doner (ayar vermemek hata degil), ama var olan bir
    anahtarin tipi yanlissa ConfigHatasi firlatilir - sessizce yutulmaz.
    """
    dugum: Any = cfg
    gezilen: list[str] = []
    for anahtar in yol:
        gezilen.append(anahtar)
        if not isinstance(dugum, dict):
            raise ConfigHatasi(
                f"config yolu sozluk degil: {'.'.join(gezilen)}")
        dugum = dugum.get(anahtar)
        if dugum is None:
            return {}
    if not isinstance(dugum, dict):
        raise ConfigHatasi(
            f"config bolumu sozluk olmali: {'.'.join(gezilen)} "
            f"({type(dugum).__name__} bulundu)")
    return dugum
