# -*- coding: utf-8 -*-
"""Orkestrasyon: normalize -> embed -> cosine top-10 -> fuzzy -> LLM -> sinif.

Sorumluluk siniri
-----------------
Asamalari sirayla cagirir ve sonucu tipli satirlara cevirir. Kendi basina
benzerlik HESAPLAMAZ, prompt YAZMAZ, dosya OKUMAZ/YAZMAZ. Streamlit'i ya da
openpyxl'i import etmez (CLAUDE.md: "Eslestirme mantigi Streamlit'ten tamamen
bagimsiz olsun").

B havuzu normalize ada gore TEKILLESTIRILIR
-------------------------------------------
Olculen durum: B listesinde 3771 isimli satir var ama benzersiz normalize ad
sadece 329 - "tekli cerceve" 180 kez geciyor (her renk/seri icin ayri satir).
Tekillestirilmezse cosine top-10 ayni urunun 10 renk varyantini dondurur ve
LLM'e sorulan soru anlamsizlasir. Temsilci en kucuk (kod, ad).

Bunun bedeli: A urunu B'deki hangi RENK varyantina karsilik geliyor sorusu
bu surumde cevaplanmiyor; satirda temsilci gorunuyor. CLAUDE.md "Blocking
anahtari" tartismasinda tespit edildigi gibi renk ayri bir eksen ve iki
katalogda ayni yerde durmuyor. Kac varyant oldugu `Ozet.b_varyant_ustu`
icinde raporlanir, sessizce yutulmaz.

Hata politikasi (CLAUDE.md: "Hata yutma yok")
---------------------------------------------
Adi bos olan A satiri DUSURULMEZ; kirmizi bir MatchRow olarak ciktida yer alir
ve gerekcesinde sebebi yazar. Adi bos B satiri aday havuzuna alinamaz (isimsiz
urunle isim karsilastirilamaz), sayisi ozette bildirilir.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from . import fuzzy as fuzzy_modulu
from . import llm as llm_modulu
from .config import bolum
from .embed import Cache as EmbedCache
from .embed import Sayac as EmbedSayac
from .embed import embed
from .io_excel import RawRow
from .normalize import Sozlukler, normalize

VARSAYILAN_ADAY_SAYISI = 10

YESIL, SARI, KIRMIZI = "yesil", "sari", "kirmizi"


# --------------------------------------------------------------------------
# Veri tipleri
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Urun:
    """Eslestirmeye giren tek urun. RawRow'un normalize edilmis hali."""

    kaynak: str
    satir_no: int
    kod: str
    ad: str
    ad_norm: str
    grup: str = ""
    renk: str = ""
    fiyat: Decimal | None = None


@dataclass(frozen=True)
class Aday:
    urun: Urun
    cosine: float
    fuzzy: float


@dataclass(frozen=True)
class MatchRow:
    """Ciktidaki tek satir. export.py bunu okur, baska bir sey bilmez."""

    a: Urun
    b: Urun | None
    sinif: str                      # yesil | sari | kirmizi
    guven: str                      # yuksek | orta | dusuk | ""
    gerekce: str
    cosine: float | None = None
    fuzzy: float | None = None
    adaylar: tuple[Aday, ...] = ()
    hata: str = ""
    # Ayni B urununu seçen A urunu sayisi (0/1 = cakisma yok). Cakisma
    # korumasi tarafindan doldurulur, export gerekce notunda gorunur.
    cakisma: int = 0
    cakisma_dusen: bool = False     # bu satir cakisma yuzunden ortaya dustu

    @property
    def fiyat_farki_yuzde(self) -> float | None:
        """B'nin A'ya gore yuzde farki. A fiyati yoksa/sifirsa None.

        Isaret anlamlidir: +12.5 = B, A'dan %12.5 pahali.
        """
        if self.b is None or self.a.fiyat is None or self.b.fiyat is None:
            return None
        if self.a.fiyat == 0:
            return None
        return float((self.b.fiyat - self.a.fiyat) / self.a.fiyat * 100)


@dataclass
class Ozet:
    """Kosunun sayilari. Sessiz kayip olmasin diye her kalem ayri tutulur."""

    a_satir: int = 0
    b_satir: int = 0
    a_adsiz: int = 0
    b_adsiz: int = 0
    b_havuz: int = 0
    b_varyant_ustu: int = 0         # tekillestirmede elenen B satir sayisi
    yesil: int = 0
    sari: int = 0
    kirmizi: int = 0
    secim_yok: int = 0
    llm_hatali: int = 0
    llm_onarilan: int = 0
    llm_ikinci_deneme: int = 0      # tekrar denenen cagri sayisi
    llm_kalici_hata: int = 0        # iki denemede de patlayan
    fiyat_orani_dusen: int = 0      # fiyat orani korumasi tetiklenen satir
    cakisma_dusen: int = 0          # cakisma yuzunden yesilden sariya dusen
    cakisan_b: int = 0              # birden fazla A'nin sectigi B urunu sayisi
    embed_sayac: EmbedSayac = field(default_factory=EmbedSayac)
    llm_sayac: llm_modulu.Sayac = field(default_factory=llm_modulu.Sayac)


# --------------------------------------------------------------------------
# Donusturme
# --------------------------------------------------------------------------

def urune_cevir(satir: RawRow, sozlukler: Sozlukler) -> Urun:
    ad = satir.get("urun_adi")
    return Urun(
        kaynak=satir.kaynak,
        satir_no=satir.satir_no,
        kod=satir.get("urun_kodu") or satir.get("uretim_kodu"),
        ad=ad,
        ad_norm=normalize(ad, sozlukler).metin,
        grup=satir.get("urun_grubu"),
        renk=satir.get("renk"),
        fiyat=satir.fiyat,
    )


def b_havuzu(urunler: Sequence[Urun]) -> dict[str, Urun]:
    """Normalize ada gore tekillestirir; temsilci en kucuk (kod, ad)."""
    temsilci: dict[str, Urun] = {}
    for u in urunler:
        mevcut = temsilci.get(u.ad_norm)
        if mevcut is None or (u.kod, u.ad) < (mevcut.kod, mevcut.ad):
            temsilci[u.ad_norm] = u
    return temsilci


def siniflandir(karar: llm_modulu.Karar) -> str:
    """yesil = yuksek guven, sari = orta, kirmizi = dusuk / secim yok / hata."""
    if karar.hata or karar.secim is None:
        return KIRMIZI
    if karar.guven == "yuksek":
        return YESIL
    if karar.guven == "orta":
        return SARI
    return KIRMIZI


def fiyat_orani(a: Urun, b: Urun | None) -> float | None:
    """max/min fiyat orani. Taraflardan biri fiyatsiz ya da sifirsa None."""
    if b is None or a.fiyat is None or b.fiyat is None:
        return None
    if a.fiyat <= 0 or b.fiyat <= 0:
        return None
    buyuk, kucuk = max(a.fiyat, b.fiyat), min(a.fiyat, b.fiyat)
    return float(buyuk / kucuk)


def fiyat_orani_korumasi(guven: str, gerekce: str, a: Urun, b: Urun | None,
                         esik: float | None) -> tuple[str, str]:
    """Fiyat orani esigi asiliyorsa "yuksek" guveni "orta"ya ceker.

    DETERMINISTIK ve LLM'e sorulmaz. Sebebi olculdu: aparat/parca ile komple
    urunun karistigi 8 vaka tam kosuda YESILDE kaldi, yani "Tum Yesilleri
    Onayla" ile kullanici hic gormeden gececekti. Ornek: "F Konnektor" ->
    "Tekli Uydu Prizi F Konnektorlu"; biri kablo ucu aparati, digeri duvar
    prizi. Isimler cok benziyor, fiyatlar benzemiyor.

    Not dusme davranisi guvenden bagimsizdir: oran asildiginda gerekceye her
    zaman yazilir (zaten sari olan satirda da insan sebebini gormeli), ama
    SADECE "yuksek" -> "orta" dusurulur. Guven asagi cekilir, yukari cekilmez.
    """
    if esik is None:
        return guven, gerekce
    oran = fiyat_orani(a, b)
    if oran is None or oran <= esik:
        return guven, gerekce
    not_metni = f"[fiyat oranı {oran:.1f} kat]"
    yeni_gerekce = f"{gerekce} {not_metni}".strip()
    return ("orta" if guven == "yuksek" else guven), yeni_gerekce


# --------------------------------------------------------------------------
# Aday cekme
# --------------------------------------------------------------------------

def _top_k(benzerlik: np.ndarray, k: int) -> np.ndarray:
    """Her satir icin en yuksek k sutun indeksi, skora gore azalan.

    kind="stable": esitlikte havuzdaki sira (alfabetik) korunur, boylece ayni
    girdi ayni ciktiyi verir. Deterministik olmayan siralama, LLM'e giden aday
    numaralarini kaydirir ve cache'i bosuna dusurur.
    """
    k = min(k, benzerlik.shape[1])
    return np.argsort(-benzerlik, axis=1, kind="stable")[:, :k]


# --------------------------------------------------------------------------
# Ana giris
# --------------------------------------------------------------------------

def run(
    a_urunleri: Sequence[RawRow],
    b_urunleri: Sequence[RawRow],
    cfg: Mapping[str, Any],
    *,
    embed_saglayici: Any = None,
    llm_saglayici: Any = None,
    embed_cache: EmbedCache | None = None,
    llm_cache: llm_modulu.Cache | None = None,
    ozet: Ozet | None = None,
    ilerleme: Callable[[str], None] | None = None,
) -> list[MatchRow]:
    """A listesindeki her urun icin bir MatchRow dondurur.

    Saglayicilar disaridan verilebilir; verilmezse config.yaml'dan kurulur.
    Testler sahte saglayici gecirerek API'ye cikmadan butun boru hattini
    surebilsin diye boyle (anahtar kelimeli parametreler, zorunlu imza degismez).
    """
    ozet = ozet if ozet is not None else Ozet()
    bildir = ilerleme if ilerleme is not None else (lambda _m: None)

    sozlukler = Sozlukler.from_config(bolum(cfg, "normalizasyon"))
    llm_ayar = bolum(cfg, "llm")
    aday_sayisi = int(llm_ayar.get("aday_sayisi", VARSAYILAN_ADAY_SAYISI))
    paralel = int(llm_ayar.get("paralel_istek", llm_modulu.PARALEL_ISTEK))

    # ---------------------------------------------------------------- 1. normalize
    a_hepsi = [urune_cevir(s, sozlukler) for s in a_urunleri]
    b_hepsi = [urune_cevir(s, sozlukler) for s in b_urunleri]
    ozet.a_satir, ozet.b_satir = len(a_hepsi), len(b_hepsi)

    a_gecerli = [u for u in a_hepsi if u.ad_norm]
    a_adsiz = [u for u in a_hepsi if not u.ad_norm]
    b_gecerli = [u for u in b_hepsi if u.ad_norm]
    ozet.a_adsiz, ozet.b_adsiz = len(a_adsiz), len(b_hepsi) - len(b_gecerli)

    havuz_haritasi = b_havuzu(b_gecerli)
    havuz_adlari = sorted(havuz_haritasi)
    ozet.b_havuz = len(havuz_adlari)
    ozet.b_varyant_ustu = len(b_gecerli) - len(havuz_adlari)

    if not a_gecerli or not havuz_adlari:
        # Aday uretilemiyor; adsiz satirlar yine de raporlanir.
        return [_adsiz_satir(u) for u in a_hepsi]

    # ---------------------------------------------------------------- 2. embed
    bildir(f"embedding: {len(a_gecerli)} A + {len(havuz_adlari)} B metni")
    saglayici = embed_saglayici if embed_saglayici is not None else _embed_kur(cfg)
    metinler = [u.ad_norm for u in a_gecerli] + havuz_adlari
    vektorler = embed(metinler, saglayici, cache=embed_cache,
                      sayac=ozet.embed_sayac)
    a_vek = vektorler[:len(a_gecerli)]
    b_vek = vektorler[len(a_gecerli):]

    # ---------------------------------------------------------------- 3. cosine + fuzzy
    # Vektorler L2-normalize; nokta carpimi dogrudan cosine (CLAUDE.md).
    benzerlik = a_vek @ b_vek.T
    en_iyiler = _top_k(benzerlik, aday_sayisi)

    aday_listeleri: list[tuple[Aday, ...]] = []
    for sira, a in enumerate(a_gecerli):
        adaylar = []
        for sutun in en_iyiler[sira]:
            b = havuz_haritasi[havuz_adlari[sutun]]
            adaylar.append(Aday(
                urun=b,
                cosine=float(benzerlik[sira, sutun]),
                fuzzy=fuzzy_modulu.score(a.ad_norm, b.ad_norm),
            ))
        aday_listeleri.append(tuple(adaylar))

    # ---------------------------------------------------------------- 4. LLM
    istekler = [
        llm_modulu.Istek(
            a_ad=a.ad,
            a_kod=a.kod,
            a_fiyat=_fiyat_metni(a.fiyat),
            adaylar=tuple(
                llm_modulu.AdayGirdisi(
                    ad=c.urun.ad,
                    kod=c.urun.kod,
                    fiyat=_fiyat_metni(c.urun.fiyat),
                    fuzzy=c.fuzzy,
                )
                for c in adaylar
            ),
        )
        for a, adaylar in zip(a_gecerli, aday_listeleri)
    ]

    bildir(f"LLM: {len(istekler)} istek ({paralel} paralel)")
    kararlar = llm_modulu.kararlari_al(
        istekler,
        llm_saglayici if llm_saglayici is not None else _llm_kur(cfg),
        cache=llm_cache,
        sayac=ozet.llm_sayac,
        paralel=paralel,
    )

    # ---------------------------------------------------------------- 5. siniflandirma
    oran_esigi = _oran_esigi(cfg)
    satirlar = [
        satiri_kur(a, adaylar, karar, oran_esigi)
        for a, adaylar, karar in zip(a_gecerli, aday_listeleri, kararlar)
    ]
    satirlar.extend(_adsiz_satir(u) for u in a_adsiz)
    satirlar = cakisma_korumasi(satirlar)

    ozet.fiyat_orani_dusen = sum(
        1 for s in satirlar if "fiyat oranı" in s.gerekce)
    sayimlari_guncelle(ozet, satirlar)
    return satirlar


def satiri_kur(a: Urun, adaylar: tuple[Aday, ...], karar: llm_modulu.Karar,
               oran_esigi: float | None) -> MatchRow:
    """Bir LLM kararini MatchRow'a cevirir; deterministik korumayi uygular."""
    secilen = adaylar[karar.secim] if karar.secim is not None else None
    if karar.hata:
        return MatchRow(
            a=a, b=None, sinif=KIRMIZI, guven="",
            gerekce=f"LLM cagrisi basarisiz: {karar.hata}",
            adaylar=adaylar, hata=karar.hata,
        )

    guven, gerekce = fiyat_orani_korumasi(
        karar.guven, karar.gerekce, a,
        secilen.urun if secilen else None, oran_esigi)

    return MatchRow(
        a=a,
        b=secilen.urun if secilen else None,
        sinif=siniflandir(llm_modulu.Karar(karar.secim, guven, gerekce)),
        guven=guven,
        gerekce=gerekce,
        cosine=secilen.cosine if secilen else None,
        fuzzy=secilen.fuzzy if secilen else None,
        adaylar=adaylar,
    )


def cakisma_korumasi(satirlar: Sequence[MatchRow]) -> list[MatchRow]:
    """Ayni B urununu birden fazla A urunu sectiyse en fazla biri yesil kalir.

    DETERMINISTIK, LLM'e sorulmaz. Grup icinde "yuksek" guvenli satirlardan
    SADECE cosine'i en yuksek olan "yuksek" kalir; digerleri "orta"ya duser.

    Gerekce: ayni B'ye "yuksek guvenle" bagli iki FARKLI A urunu mantiken
    ikisi birden dogru olamaz. Olculen ornek: A'da hem "Light Anahtar" hem
    "Isikli Light Anahtar" ayni B urunune baglandi.

    AYNI ADLI A URUNLERI CAKISMA SAYILMAZ
    -------------------------------------
    A listesinde ayni urun birden fazla renk/seri grubunda tekrarliyor
    ("Vavien" 4 farkli grupta), B havuzu ise normalize ada gore
    tekillestirilmis. Bu yuzden cok-A -> tek-B bu veride NORMALDIR, hata
    degil. Olculdu: 12 cakisma grubunun 11'i ayni A adinin renk varyantiydi
    ve kural onlari cezalandiriyordu - 14 DOGRU satir yesilden sariya dustu,
    tek bir yanlis satir bile duzelmedi (yesil precision 91.4 -> 85.7).

    Bu yuzden gruplama A URUN ADINA gore yapilir: cakisma ancak ayri
    ADLARDAKI A urunleri ayni B'yi sectiginde vardir. Kazanan bir SATIR
    degil bir ADDIR; kazanan adin butun renk varyantlari yesil kalir.

    Not butun grup uyelerine yazilir (kazanan dahil): yesil satiri onaylayan
    kisi de baska bir urunun ayni B'yi istedigini bilmeli.

    Idempotent: `cakisma` alani sayesinde iki kez cagrilirsa not tekrarlanmaz
    ve zaten dusmus satir tekrar dusurulmez.
    """
    # B adi -> A urun adi -> o adi tasiyan satir siralari
    gruplar: dict[str, dict[str, list[int]]] = defaultdict(
        lambda: defaultdict(list))
    for i, s in enumerate(satirlar):
        if s.b is not None and not s.hata:
            gruplar[s.b.ad_norm][s.a.ad_norm].append(i)

    yeni = list(satirlar)
    for ad_gruplari in gruplar.values():
        if len(ad_gruplari) < 2:
            continue        # tek bir A urunu (ve renk varyantlari) - cakisma yok
        adet = len(ad_gruplari)

        # Kazanan A ADI: en yuksek cosine'li "yuksek" satiri tasiyan ad.
        # Esitlikte A urun kodu ile deterministik bitir.
        kazanan_ad, en_iyi = None, None
        for a_ad, siralar in ad_gruplari.items():
            anahtarlar = [(-(yeni[i].cosine or -1.0), yeni[i].a.kod)
                          for i in siralar if yeni[i].guven == "yuksek"]
            if not anahtarlar:
                continue
            anahtar = min(anahtarlar)
            if en_iyi is None or anahtar < en_iyi:
                en_iyi, kazanan_ad = anahtar, a_ad

        for a_ad, siralar in ad_gruplari.items():
            for i in siralar:
                s = yeni[i]
                dusur = s.guven == "yuksek" and a_ad != kazanan_ad
                gerekce = s.gerekce
                if not s.cakisma:      # not yalnizca ilk geciste eklenir
                    gerekce = f"{gerekce} [{adet} ürün aynı B'yi seçti]".strip()
                yeni[i] = replace(
                    s,
                    guven="orta" if dusur else s.guven,
                    sinif=SARI if dusur else s.sinif,
                    gerekce=gerekce,
                    cakisma=adet,
                    cakisma_dusen=s.cakisma_dusen or dusur,
                )
    return yeni


def sayimlari_guncelle(ozet: Ozet, satirlar: Sequence[MatchRow]) -> None:
    """Renk/hata sayilarini satirlardan yeniden hesaplar.

    Yeniden deneme sonrasi da cagrilir; sayilar elle guncellenmez ki
    tekrar denenen satirlar iki kez sayilmasin.
    """
    ozet.yesil = sum(1 for s in satirlar if s.sinif == YESIL)
    ozet.sari = sum(1 for s in satirlar if s.sinif == SARI)
    ozet.kirmizi = sum(1 for s in satirlar if s.sinif == KIRMIZI)
    ozet.secim_yok = sum(1 for s in satirlar if s.b is None and not s.hata)
    ozet.llm_hatali = sum(1 for s in satirlar if s.hata)
    ozet.llm_onarilan = ozet.llm_sayac.onarilan
    ozet.cakisma_dusen = sum(1 for s in satirlar if s.cakisma_dusen)
    ozet.cakisan_b = len({s.b.ad_norm for s in satirlar
                          if s.b is not None and s.cakisma > 1})


def _oran_esigi(cfg: Mapping[str, Any]) -> float | None:
    ham = bolum(cfg, "korumalar").get("fiyat_orani_max")
    return None if ham is None else float(ham)


def yeniden_dene(
    satirlar: Sequence[MatchRow],
    cfg: Mapping[str, Any],
    *,
    llm_saglayici: Any = None,
    llm_cache: llm_modulu.Cache | None = None,
    ozet: Ozet | None = None,
) -> list[MatchRow]:
    """LLM cagrisi patlamis satirlari BIR KEZ daha dener.

    Neden ayri bir adim: patlayan cagri "eslesme yok" DEMEK DEGILDIR, "cevap
    alinamadi" demektir. Ilk kosuda 1341 cagrinin 17'si patladi ve o satirlar
    kirmiziya dustu - oysa dogru karsiligi olabilirdi. Basarisiz cevap
    cache'lenmedigi icin tekrar deneme gercekten API'ye gider.

    Ikinci denemede de patlarsa satir kirmizi KALIR ama guven alani "HATA"
    olarak gorunur (export.py), "eslesme yok" olarak degil - ikisi ayri sey.

    Adaysiz hatali satirlar (adi bos A satiri) tekrar DENENMEZ; onlarin sorunu
    cagri degil, kaynak veri.
    """
    ozet = ozet if ozet is not None else Ozet()
    denenecek = [i for i, s in enumerate(satirlar) if s.hata and s.adaylar]
    if not denenecek:
        return list(satirlar)

    istekler = [_istege_cevir(satirlar[i]) for i in denenecek]
    kararlar = llm_modulu.kararlari_al(
        istekler,
        llm_saglayici if llm_saglayici is not None else _llm_kur(cfg),
        cache=llm_cache,
        sayac=ozet.llm_sayac,
        paralel=int(bolum(cfg, "llm").get("paralel_istek",
                                          llm_modulu.PARALEL_ISTEK)),
    )

    oran_esigi = _oran_esigi(cfg)
    yeni = list(satirlar)
    for i, karar in zip(denenecek, kararlar):
        yeni[i] = satiri_kur(satirlar[i].a, satirlar[i].adaylar, karar,
                             oran_esigi)

    # Tekrar denenen satirlar yeni B secmis olabilir; cakisma tablosu degisir.
    yeni = cakisma_korumasi(yeni)

    ozet.llm_ikinci_deneme = len(denenecek)
    ozet.llm_kalici_hata = sum(1 for s in yeni if s.hata and s.adaylar)
    ozet.fiyat_orani_dusen = sum(1 for s in yeni if "fiyat oranı" in s.gerekce)
    sayimlari_guncelle(ozet, yeni)
    return yeni


def _istege_cevir(satir: MatchRow) -> llm_modulu.Istek:
    """MatchRow'daki saklanan adaylardan ayni istegi yeniden kurar.

    Aday sirasi korunur; cache anahtari siraya duyarli oldugu icin sart.
    """
    return llm_modulu.Istek(
        a_ad=satir.a.ad,
        a_kod=satir.a.kod,
        a_fiyat=_fiyat_metni(satir.a.fiyat),
        adaylar=tuple(
            llm_modulu.AdayGirdisi(ad=c.urun.ad, kod=c.urun.kod,
                                   fiyat=_fiyat_metni(c.urun.fiyat),
                                   fuzzy=c.fuzzy)
            for c in satir.adaylar
        ),
    )


def _adsiz_satir(urun: Urun) -> MatchRow:
    """Adi bos A satiri: dusurulmez, gerekcesiyle kirmizi olarak raporlanir."""
    return MatchRow(
        a=urun, b=None, sinif=KIRMIZI, guven="",
        gerekce="urun adi bos - eslestirilemedi (kaynak satir korundu)",
        hata="urun adi bos",
    )


def _fiyat_metni(fiyat: Decimal | None) -> str:
    return "" if fiyat is None else f"{fiyat:.2f}"


def _embed_kur(cfg: Mapping[str, Any]):
    from .embed import GeminiSaglayici, OpenAISaglayici

    ayar = bolum(cfg, "embedding")
    ad = str(ayar.get("saglayici", "openai")).lower()
    model = ayar.get("model")
    if ad == "openai":
        return OpenAISaglayici(model=model) if model else OpenAISaglayici()
    if ad == "gemini":
        return GeminiSaglayici(model=model) if model else GeminiSaglayici()
    raise ValueError(f"bilinmeyen embedding saglayicisi: {ad!r}")


def _llm_kur(cfg: Mapping[str, Any]):
    ayar = bolum(cfg, "llm")
    ad = str(ayar.get("saglayici", "openai")).lower()
    model = ayar.get("model")
    if ad == "openai":
        return (llm_modulu.OpenAISaglayici(model=model) if model
                else llm_modulu.OpenAISaglayici())
    if ad == "gemini":
        return (llm_modulu.GeminiSaglayici(model=model) if model
                else llm_modulu.GeminiSaglayici())
    raise ValueError(f"bilinmeyen llm saglayicisi: {ad!r}")
