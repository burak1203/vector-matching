# -*- coding: utf-8 -*-
"""Testlerde kullanilan sahte saglayicilar. AG BAGLANTISI YOKTUR.

Butun testler bunlari kullanir; hicbir test gercek API'ye cikmaz. Ayri dosyada
durmalarinin sebebi birden fazla test modulunun (test_llm, test_pipeline,
test_export) ayni sahteleri paylasmasi.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Sequence


@dataclass
class SahteEmbedSaglayici:
    """src.embed.Saglayici sozlesmesini karsilar.

    Iki mod:
      - `vektorler` verilirse o metinler icin sabit vektor doner; test hangi
        ciftin yakin oldugunu tam olarak secebilir.
      - verilmezse metnin sha256'sindan deterministik vektor uretir. Ayni
        metin -> ayni vektor, farkli metin -> ilgisiz vektor.
    """

    model: str = "sahte-embed"
    boyut: int = 16
    vektorler: dict[str, list[float]] = field(default_factory=dict)
    cagrilan: list[list[str]] = field(default_factory=list)

    def kodla(self, metinler: Sequence[str]) -> list[list[float]]:
        self.cagrilan.append(list(metinler))
        return [self.vektorler.get(m) or self._uret(m) for m in metinler]

    def _uret(self, metin: str) -> list[float]:
        ham = hashlib.sha256(metin.encode("utf-8")).digest()
        return [(b - 128) / 128.0 for b in ham[:self.boyut]]

    @property
    def cagri_sayisi(self) -> int:
        return len(self.cagrilan)

    @property
    def giden_metin(self) -> list[str]:
        return [m for yigin in self.cagrilan for m in yigin]


@dataclass
class SahteLlmSaglayici:
    """src.llm.Saglayici sozlesmesini karsilar.

    `cevap_ver` verilmezse her istege "hicbiri" (secim=null) doner - iki
    katalogun buyuk kismi ortusmedigi icin gercekci varsayilan budur.
    `cevap_ver(sistem, kullanici) -> str` ile test istedigi ham cevabi
    (bozuk JSON dahil) verebilir.

    `cagrilan` her cagriyi kaydeder; prompt icerigini ve paralellik davranisini
    test etmek icin. Liste kilitle korunuyor cunku gercekten paralel cagriliyor.
    """

    model: str = "sahte-llm"
    cevap_ver: Callable[[str, str], str] | None = None
    # Gercek bir HTTP cagrisinin suresini taklit eder. 0 iken cagrilar
    # mikrosaniyede biter ve HICBIR ZAMAN cakismazlar - paralellik olculemez.
    # Paralellik testi bunu >0 verir.
    gecikme: float = 0.0
    cagrilan: list[tuple[str, str]] = field(default_factory=list)
    es_zamanli_tepe: int = 0
    _aktif: int = 0
    _kilit: threading.Lock = field(default_factory=threading.Lock)

    def sor(self, sistem: str, kullanici: str) -> str:
        with self._kilit:
            self.cagrilan.append((sistem, kullanici))
            self._aktif += 1
            self.es_zamanli_tepe = max(self.es_zamanli_tepe, self._aktif)
        try:
            if self.gecikme:
                time.sleep(self.gecikme)
            if self.cevap_ver is not None:
                return self.cevap_ver(sistem, kullanici)
            return json.dumps({
                "secim": None,
                "guven": "dusuk",
                "gerekce": "adaylarin hicbiri ayni urun degil",
            }, ensure_ascii=False)
        finally:
            with self._kilit:
                self._aktif -= 1

    @property
    def cagri_sayisi(self) -> int:
        return len(self.cagrilan)


def cevap(secim: int | None, guven: str = "yuksek",
          gerekce: str = "test gerekcesi") -> str:
    """Gecerli bir LLM cevabi uretir. secim 1 TABANLI verilir (prompt gibi)."""
    return json.dumps({"secim": secim, "guven": guven, "gerekce": gerekce},
                      ensure_ascii=False)
