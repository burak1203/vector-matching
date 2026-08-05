# -*- coding: utf-8 -*-
"""Embedding uretimi: API cagrisi + kalici cache + batch + retry.

Sorumluluk siniri
-----------------
Bu modul metin listesini vektor matrisine cevirir. Benzerlik HESAPLAMAZ
(o pipeline.py'de: emb_b @ emb_a.T), esik bilmez, karar vermez.

Cache
-----
Ayni metin ikinci kez API'ye gitmez. Anahtar: sha256(model + metin).
Ikinci kosuda API cagrisi sayisi loglanir; sifira yakin degilse cache bozuktur.

Kullanim:
    from src.embed import embed, OpenAISaglayici

    saglayici = OpenAISaglayici(model="text-embedding-3-small")
    matris = embed(["anahtar", "topraklı priz"], saglayici)   # (2, 1536), L2=1
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, Sequence

import numpy as np
import requests

VARSAYILAN_CACHE = Path("data/cache/embedding.sqlite")
YIGIN_BOYUTU = 100          # tek istekte gonderilecek metin sayisi
DENEME_SAYISI = 5
BEKLEME_TABANI = 1.5        # saniye; ustel geri cekilme


# --------------------------------------------------------------------------
# Saglayici sozlesmesi
# --------------------------------------------------------------------------

class Saglayici(Protocol):
    """Bir embedding saglayicisinin tasimasi gereken tek sozlesme."""

    model: str
    boyut: int

    def kodla(self, metinler: Sequence[str]) -> list[list[float]]:
        """Metin listesini ayni sirada vektor listesine cevirir."""
        ...


@dataclass
class OpenAISaglayici:
    model: str = "text-embedding-3-small"
    boyut: int = 1536
    anahtar: str = field(default_factory=lambda: os.environ.get("OPENAI_API_KEY", ""))
    adres: str = "https://api.openai.com/v1/embeddings"

    def kodla(self, metinler: Sequence[str]) -> list[list[float]]:
        if not self.anahtar:
            raise RuntimeError("OPENAI_API_KEY tanimli degil (.env)")
        cevap = _istek(
            self.adres,
            basliklar={"Authorization": f"Bearer {self.anahtar}",
                       "Content-Type": "application/json"},
            govde={"model": self.model, "input": list(metinler)},
        )
        veri = sorted(cevap["data"], key=lambda d: d["index"])
        return [d["embedding"] for d in veri]


@dataclass
class GeminiSaglayici:
    model: str = "gemini-embedding-001"
    boyut: int = 768
    anahtar: str = field(default_factory=lambda: os.environ.get("GEMINI_API_KEY", ""))
    taban: str = "https://generativelanguage.googleapis.com/v1beta"

    def kodla(self, metinler: Sequence[str]) -> list[list[float]]:
        if not self.anahtar:
            raise RuntimeError("GEMINI_API_KEY tanimli degil (.env)")
        adres = f"{self.taban}/models/{self.model}:batchEmbedContents"
        govde = {
            "requests": [
                {"model": f"models/{self.model}",
                 "content": {"parts": [{"text": m}]},
                 "outputDimensionality": self.boyut}
                for m in metinler
            ]
        }
        cevap = _istek(
            adres,
            basliklar={"x-goog-api-key": self.anahtar,
                       "Content-Type": "application/json"},
            govde=govde,
        )
        return [e["values"] for e in cevap["embeddings"]]


def _istek(adres: str, basliklar: dict, govde: dict) -> dict:
    """POST + ustel geri cekilme. 429 ve 5xx'te tekrar dener, 4xx'te atar."""
    son_hata: Exception | None = None
    for deneme in range(DENEME_SAYISI):
        try:
            c = requests.post(adres, headers=basliklar, json=govde, timeout=60)
            if c.status_code == 200:
                return c.json()
            if c.status_code == 429 or c.status_code >= 500:
                son_hata = RuntimeError(f"HTTP {c.status_code}: {c.text[:300]}")
            else:
                raise RuntimeError(f"HTTP {c.status_code}: {c.text[:300]}")
        except requests.RequestException as e:
            son_hata = e
        time.sleep(BEKLEME_TABANI ** deneme)
    raise RuntimeError(f"{DENEME_SAYISI} denemede basarisiz: {son_hata}")


# --------------------------------------------------------------------------
# Cache
# --------------------------------------------------------------------------

def _anahtar(model: str, metin: str) -> str:
    return hashlib.sha256(f"{model}\x00{metin}".encode("utf-8")).hexdigest()


class Cache:
    """sha256(model+metin) -> float32 vektor. Kalici, dosya tabanli."""

    def __init__(self, yol: Path = VARSAYILAN_CACHE) -> None:
        yol.parent.mkdir(parents=True, exist_ok=True)
        self.baglanti = sqlite3.connect(str(yol))
        self.baglanti.execute(
            "CREATE TABLE IF NOT EXISTS vektor ("
            "  anahtar TEXT PRIMARY KEY, boyut INTEGER, veri BLOB)"
        )
        self.baglanti.commit()

    def getir(self, anahtarlar: Sequence[str]) -> dict[str, np.ndarray]:
        sonuc: dict[str, np.ndarray] = {}
        for i in range(0, len(anahtarlar), 500):
            parca = anahtarlar[i:i + 500]
            isaret = ",".join("?" * len(parca))
            for a, boyut, veri in self.baglanti.execute(
                f"SELECT anahtar, boyut, veri FROM vektor WHERE anahtar IN ({isaret})",
                parca,
            ):
                sonuc[a] = np.frombuffer(veri, dtype=np.float32, count=boyut)
        return sonuc

    def yaz(self, kayitlar: dict[str, np.ndarray]) -> None:
        self.baglanti.executemany(
            "INSERT OR REPLACE INTO vektor (anahtar, boyut, veri) VALUES (?,?,?)",
            [(a, len(v), v.astype(np.float32).tobytes()) for a, v in kayitlar.items()],
        )
        self.baglanti.commit()


# --------------------------------------------------------------------------
# Ana giris
# --------------------------------------------------------------------------

@dataclass
class Sayac:
    toplam: int = 0
    cacheden: int = 0
    api_cagrisi: int = 0      # kac ISTEK atildi (kac metin degil)
    api_metin: int = 0


def embed(
    metinler: Sequence[str],
    saglayici: Saglayici,
    cache: Cache | None = None,
    sayac: Sayac | None = None,
) -> np.ndarray:
    """Metin listesini (n, d) L2-normalize matrise cevirir.

    Ayni metin listede birden cok geciyorsa API'ye bir kez gider.
    Cikti sirasi girdi sirasiyla birebir aynidir.
    """
    cache = cache if cache is not None else Cache()
    sayac = sayac if sayac is not None else Sayac()
    sayac.toplam += len(metinler)

    anahtarlar = [_anahtar(saglayici.model, m) for m in metinler]
    bulunan = cache.getir(list(dict.fromkeys(anahtarlar)))
    sayac.cacheden += sum(1 for a in anahtarlar if a in bulunan)

    # Eksikler: sirasi korunmus, tekrarsiz
    eksik_metin: list[str] = []
    gorulen: set[str] = set()
    for metin, a in zip(metinler, anahtarlar):
        if a not in bulunan and a not in gorulen:
            gorulen.add(a)
            eksik_metin.append(metin)

    yeni: dict[str, np.ndarray] = {}
    for i in range(0, len(eksik_metin), YIGIN_BOYUTU):
        yigin = eksik_metin[i:i + YIGIN_BOYUTU]
        vektorler = saglayici.kodla(yigin)
        sayac.api_cagrisi += 1
        sayac.api_metin += len(yigin)
        if len(vektorler) != len(yigin):
            raise RuntimeError(
                f"saglayici {len(yigin)} metne {len(vektorler)} vektor dondurdu")
        for metin, v in zip(yigin, vektorler):
            yeni[_anahtar(saglayici.model, metin)] = np.asarray(v, dtype=np.float32)

    if yeni:
        cache.yaz(yeni)
    bulunan.update(yeni)

    matris = np.stack([bulunan[a] for a in anahtarlar]).astype(np.float32)
    return l2_normalize(matris)


def l2_normalize(matris: np.ndarray) -> np.ndarray:
    """Satirlari birim uzunluga getirir; boylece nokta carpimi = cosine."""
    norm = np.linalg.norm(matris, axis=1, keepdims=True)
    norm[norm == 0] = 1.0
    return matris / norm