# -*- coding: utf-8 -*-
"""config.yaml okuma.

Birden fazla modul ayar okudugu icin ayri bir modul; baska sorumlulugu yok.
Ayarlarin YORUMLANMASI burada degil, ilgili modulde olur (io_excel kolon
eslemesini, normalize sozlukleri kendisi kurar). Boylece testler dosya sistemine
dokunmadan sozluk verip modulleri surebilir.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

# Depo kokunu bu dosyanin konumundan bul (src/config.py -> proje koku).
PROJE_KOKU = Path(__file__).resolve().parent.parent
VARSAYILAN_CONFIG = PROJE_KOKU / "config.yaml"
VARSAYILAN_ENV = PROJE_KOKU / ".env"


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


def env_yukle(yol: Path | str | None = None) -> list[str]:
    """.env dosyasindaki KEY=VALUE satirlarini ortama tasir; yuklenenleri doner.

    CLAUDE.md: "API anahtari .env'den okunur, koda veya repoya asla yazilmaz."
    embed.py ve llm.py os.environ'a bakiyor; giris noktasi bu fonksiyonu
    cagirarak koprulemis oluyor.

    Zaten tanimli degiskenin USTUNE YAZILMAZ - kabuktan verilen kazanir.
    Dosya yoksa sessizce gecer: .env olmadan da (kabuk degiskenleriyle)
    calisilabilmeli.
    """
    yol = Path(yol) if yol is not None else VARSAYILAN_ENV
    if not yol.is_file():
        return []

    yuklenen: list[str] = []
    for ham in yol.read_text(encoding="utf-8").splitlines():
        satir = ham.strip()
        if not satir or satir.startswith("#") or "=" not in satir:
            continue
        anahtar, _, deger = satir.partition("=")
        anahtar = anahtar.strip()
        deger = deger.strip().strip('"').strip("'")
        if anahtar and anahtar not in os.environ:
            os.environ[anahtar] = deger
            yuklenen.append(anahtar)
    return yuklenen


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
