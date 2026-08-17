# -*- coding: utf-8 -*-
"""LLM karari: bir A urunu + 10 aday -> secim + guven + gerekce.

Sorumluluk siniri
-----------------
Bu modul TEK bir soru sorar: "su A urununun karsiligi bu adaylardan hangisi,
yoksa hicbiri mi?". Aday URETMEZ (embed.py), skor HESAPLAMAZ (fuzzy.py),
renklendirme YAPMAZ (pipeline.py + export.py).

Istek birimi = BIR A URUNU
--------------------------
10 adayin tamami TEK prompt'ta gider, model indeks dondurur ya da null.
Aday basina ayri istek atilsaydi 1341 satirlik liste 13410 cagri ederdi;
boyle 1341 cagri. Ucuz olmasinin yani sira daha DOGRU: model adaylari
birbiriyle karsilastirarak seciyor, "en iyisi hangisi" sorusu "bu ikisi ayni
mi" sorusundan kolay.

Cache
-----
Anahtar: sha256(PROMPT_SURUMU + model + a_urun + aday_listesi).
PROMPT_SURUMU asagida sabit; prompt metni degisince ELLE artirilir ve butun
cache kendiliginden duser. Prompt'ta fuzzy skorlari da geciyor ama anahtara
girmiyorlar - skorlar zaten anahtardaki ADLARIN deterministik bir fonksiyonu.
Fuzzy OLCUTU degisirse (token_sort_ratio -> baska bir sey) skorlar degisir
ama adlar ayni kalir; o durumda PROMPT_SURUMU artirilmali.

Hata politikasi (CLAUDE.md: "Hata yutma yok")
---------------------------------------------
Basarisiz cagri sessizce "eslesme yok"a donusmez. Karar.hata dolar, satir
gerekcesiyle birlikte kirmiziya duser ve ozet raporunda ayrica sayilir.
"dusuk guven" ile "cagri patladi" ayri seylerdir, karistirilmaz.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, Sequence

import requests

# Prompt metni her degistiginde ARTIR. Cache anahtarinin parcasidir; artirilmazsa
# eski prompt'un cevaplari yeni prompt'un cevabi gibi kullanilir.
#   v1 -> v2: sektor sozlugu (Kutu/Kasa, Liht/Light, Numeris/Numeris),
#             aparat-parca ile komple urun ayrimi, guven kalibrasyonu.
#             Sebep: 1341 satirlik kosuda 471 "yuksek" karsi 8 "orta" cikti
#             (model neredeyse hic "orta" demiyor) ve 8 aparat/komple urun
#             karismasi yesilde kaldi.
#   v2 -> v3: UC AYRI SEBEP, hepsi cache'i dusurmeyi gerektiriyordu:
#             1) v2 etiketi BAYATTI. Prompt bir ara tamamen yeniden yazilip
#                "HAM AD / NORMALIZE AD" anlatimi eklenmisti ama surum
#                artirilmamisti; eski v2 cevaplari yeni prompt'un cevabi gibi
#                servis ediliyordu. Iki farkli prompt'un kararlari karisikti.
#             2) NORMALIZE AD anlatimi KALDIRILDI. Pipeline LLM'e ham adlari
#                gonderiyor (pipeline.py: a_ad=a.ad, ad=c.urun.ad); normalize
#                ad prompt'a hic girmiyordu. Model sahip olmadigi bir veriye
#                gore talimat aliyordu. Normalize ad artik SADECE retrieval
#                icin kullanilir (embed + fuzzy + havuz tekillestirme).
#             3) Ham ad gonderildigi icin kisaltmalar ("Anah.", "Top.", "CK")
#                ve katalog terminolojisi modele SOZLUK olarak verilmek
#                zorunda; normalizasyon bunu artik model adina cozmuyor.
#             Ayrica normalize.py teknik-safe hale geldi -> ad_norm degisti ->
#             fuzzy skorlari degisti. Skorlar prompt'ta geciyor ama cache
#             anahtarinda yok (asagidaki "Cache" notu); o degisiklik de bu
#             surum artisiyla kapaniyor.
PROMPT_SURUMU = "v3"

VARSAYILAN_CACHE = Path("data/cache/llm.sqlite")
PARALEL_ISTEK = 10
DENEME_SAYISI = 5
BEKLEME_TABANI = 1.5        # saniye; ustel geri cekilme
ZAMAN_ASIMI = 90

GUVEN_DEGERLERI = ("yuksek", "orta", "dusuk")


class LlmHatasi(Exception):
    """Saglayici cagrisi ya da cevap cozumleme basarisiz."""


# --------------------------------------------------------------------------
# Veri tipleri
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class AdayGirdisi:
    """Prompt'ta listelenecek tek aday."""

    ad: str
    kod: str = ""
    fiyat: str = ""
    fuzzy: float | None = None


@dataclass(frozen=True)
class Istek:
    """Bir A urunu ve onun adaylari - tek LLM cagrisina karsilik gelir."""

    a_ad: str
    adaylar: tuple[AdayGirdisi, ...]
    a_kod: str = ""
    a_fiyat: str = ""


@dataclass(frozen=True)
class Karar:
    """LLM cevabi. `hata` doluysa secim/guven guvenilir degildir."""

    secim: int | None           # 0 tabanli aday indeksi; None = "hicbiri"
    guven: str                  # "yuksek" | "orta" | "dusuk"
    gerekce: str
    hata: str = ""
    onarildi: bool = False      # JSON fence gibi bir sey temizlenmek zorunda kaldiysa

    @property
    def basarili(self) -> bool:
        return not self.hata

    @classmethod
    def basarisiz(cls, mesaj: str) -> "Karar":
        return cls(secim=None, guven="dusuk", gerekce="", hata=mesaj)


@dataclass
class Sayac:
    toplam: int = 0
    cacheden: int = 0
    api_cagrisi: int = 0
    hatali: int = 0
    onarilan: int = 0


# --------------------------------------------------------------------------
# Saglayici sozlesmesi  (embed.py ile ayni desen)
# --------------------------------------------------------------------------

class Saglayici(Protocol):
    """Bir LLM saglayicisinin tasimasi gereken tek sozlesme."""

    model: str

    def sor(self, sistem: str, kullanici: str) -> str:
        """Sistem + kullanici mesajini gonderir, HAM metin cevabi dondurur."""
        ...


@dataclass
class OpenAISaglayici:
    model: str = "gpt-4o-mini"
    anahtar: str = field(default_factory=lambda: os.environ.get("OPENAI_API_KEY", ""))
    adres: str = "https://api.openai.com/v1/chat/completions"

    def sor(self, sistem: str, kullanici: str) -> str:
        if not self.anahtar:
            raise LlmHatasi("OPENAI_API_KEY tanimli degil (.env)")
        cevap = _istek(
            self.adres,
            basliklar={"Authorization": f"Bearer {self.anahtar}",
                       "Content-Type": "application/json"},
            govde={
                "model": self.model,
                "temperature": 0,
                # JSON disinda bir sey donmesi API seviyesinde yasaklaniyor;
                # prompt'taki talimat tek basina yeterli degil.
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": sistem},
                    {"role": "user", "content": kullanici},
                ],
            },
        )
        try:
            return cevap["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as hata:
            raise LlmHatasi(f"beklenmeyen cevap yapisi: {str(cevap)[:300]}") from hata


@dataclass
class GeminiSaglayici:
    model: str = "gemini-3.1-flash-lite"
    anahtar: str = field(default_factory=lambda: os.environ.get("GEMINI_API_KEY", ""))
    taban: str = "https://generativelanguage.googleapis.com/v1beta"

    def sor(self, sistem: str, kullanici: str) -> str:
        if not self.anahtar:
            raise LlmHatasi("GEMINI_API_KEY tanimli degil (.env)")
        cevap = _istek(
            f"{self.taban}/models/{self.model}:generateContent",
            basliklar={"x-goog-api-key": self.anahtar,
                       "Content-Type": "application/json"},
            govde={
                "systemInstruction": {"parts": [{"text": sistem}]},
                "contents": [{"role": "user", "parts": [{"text": kullanici}]}],
                "generationConfig": {
                    "temperature": 0,
                    "responseMimeType": "application/json",
                },
            },
        )
        try:
            return cevap["candidates"][0]["content"]["parts"][0]["text"] or ""
        except (KeyError, IndexError, TypeError) as hata:
            raise LlmHatasi(f"beklenmeyen cevap yapisi: {str(cevap)[:300]}") from hata


def _istek(adres: str, basliklar: dict, govde: dict) -> dict:
    """POST + ustel geri cekilme. 429 ve 5xx'te tekrar dener, 4xx'te atar."""
    son_hata: Exception | None = None
    for deneme in range(DENEME_SAYISI):
        try:
            c = requests.post(adres, headers=basliklar, json=govde,
                              timeout=ZAMAN_ASIMI)
            if c.status_code == 200:
                return c.json()
            if c.status_code == 429 or c.status_code >= 500:
                son_hata = LlmHatasi(f"HTTP {c.status_code}: {c.text[:300]}")
            else:
                raise LlmHatasi(f"HTTP {c.status_code}: {c.text[:300]}")
        except requests.RequestException as e:
            son_hata = e
        time.sleep(BEKLEME_TABANI ** deneme)
    raise LlmHatasi(f"{DENEME_SAYISI} denemede basarisiz: {son_hata}")


# --------------------------------------------------------------------------
# Prompt
# --------------------------------------------------------------------------
SISTEM_PROMPT = """\
Iki FARKLI firmanin elektrik malzemesi fiyat listesi karsilastiriliyor.
Sana A firmasinin bir urunu ve B firmasindan aday urunler veriliyor.

GOREV
A urununun B listesindeki karsiligini, yani AYNI FIZIKSEL URUNU bulmak.
Benzer isimli urunu degil, ayni urunu. Adlar her firmanin KENDI KATALOG
YAZIMIYLA verilir: kisaltmalar, farkli terminoloji ve farkli kelime sirasi
beklenen durumdur.


MALIYET ASIMETRISI  - bu, diger butun kurallarin onunde gelir

Yanlis eslestirme, eslestirmemekten COK DAHA PAHALIDIR.
Sectigin urun tedarikci fiyat guncellemesine kadar gidiyor; yanlissa zarar
dogurur. Bulamadigin eslesmeyi ise insan elle duzeltir, maliyeti dusuktur.
Ikisi arasinda kaldiginda HER ZAMAN secim=null dondur.


TABAN ORAN

Bu iki katalog buyuk olcude ORTUSMUYOR. A urunlerinin dortte ucunden
fazlasinin B listesinde karsiligi YOKTUR. Adaylar sana yalnizca isim
benzerligiyle secilerek geldi; aralarinda dogru cevap OLMAMASI beklenen ve
sik bir durumdur. ZORLAMA ESLESTIRME YAPMA.

Adaylarin tamamini degerlendir; listenin basindaki adaya oncelik verme.


KATALOG SOZLUGU  - bu farklar TEK BASINA reddetme sebebi DEGILDIR

Kisaltmalar (adlar katalogda yazdigi gibi geliyor, acilmis degil):
  Anah. = Anahtarli     Top. = Toprakli      CK = Cocuk Korumali
  Kap.  = Kapakli       Klm  = Klemensli     Blg. = Blogu
  Oto.  = Otomatli      Kab. = Kablolu       Mod. = Modul
  Tel.  = Telefon       Sbk / Seb. = Sebeke  Ara S. = Ara Sahali
  Komb. = Kombinasyon   Std = Standart       M.Bej = Metalik Bej
  Mt / Metre = m        MF = Monofaze        TF = Trifaze
  S/U = Siva Ustu       Amp = Amper          Rd = Radyo

Terminoloji (ayni urunun iki katalogdaki farkli adi):
  Seyyar Priz      = Uzatma Prizi
  Light Anahtar    = Liht
  HDMI Konnektor   = HDMI Prizi
  USB Konnektor    = USB Data Prizi
  Zil Anahtari     = Zil Butonu
  Kor Kapak        = Bosluk Kapagi
  Kapi Otomatigi Anahtari = Kapi Otomatigi
  Data Priz        = Data Prizi
  Uydu Sat Priz    = Uydu Prizi
  TV Anten Prizi   = TV Prizi
  Kutu             = Kasa   (siva ustu montaj kasasi anlaminda)
  Numeris / Nümeris ayni kelimedir
  "3'lu Toprakli Priz" ile "3'lu Toprakli Grup Priz" ayni urundur
  (grup priz = coklu priz; "grup" kelimesinin yoklugu fark degildir)

Yazim, buyuk/kucuk harf ve Turkce karakter farklari onemsizdir.
DIKKAT: Kutu ile Kasa esdegerligi, kutunun
PRIZ ile eslesecegi anlamina GELMEZ (bkz. kural 2).


KURALLAR

1. ACIK TEKNIK CATISMA VARSA ESLESTIRME.

Asagidaki niteliklerden biri IKI TARAFTA DA yaziyorsa ve FARKLIYSA bu farkli
bir urundur, secim=null dondur:

  adet / kutup      "Tekli" ile "Ikili" ayni degil; "3'lu" ile "4'lu" ayni
                    degil (tekli/ikili/uclu/dortlu/besli/altili hepsi ayri urun)
  kablo uzunlugu    "15 Mt" ile "20 Mt" ayni degil; "1.5 m" ile "5 m" ayni degil
  amper / gerilim   "3x16A" ile "3x32A" ayni degil; "16 A" ile "20 A" ayni
                    degil; "500 VA" ile "800 W" ayni degil
  kesit             "2x1.5" ile "3x1.5" ayni degil
  Cat seviyesi      "Cat5" ile "Cat5E" ayni degil; "Cat5E" ile "Cat6" ayni degil
  IP seviyesi       "IP44" ile "IP67" ayni degil
  modul sayisi      "2 Modul" ile "6 Modul" ayni degil
  olcu / ebat       "45x22.5 mm" ile "45x45 mm" ayni degil
  ayrica: toprakli/topraksiz, anahtarli/anahtarsiz, isikli/isiksiz,
  cocuk korumali/standart, sok korumali/standart, UPS/sebeke

Bir nitelik SADECE BIR tarafta yaziyorsa bu CATISMA DEGILDIR; belirsizliktir.
Tek basina reddetme sebebi olmaz ama guveni dusurur (bkz. CIKTI).


2. FARKLI MONTAJ TIPI VEYA URUN TIPI = FARKLI URUN.

"Siva ustu" ile "siva alti" ayni degildir.
"Masa ustu priz kutusu" ile "gomme priz" ayni degildir.
"Makine prizi" ile "duvar prizi" ayni degildir.
"Priz kutusu" ile "priz" ayni degildir - kutu, icine takilan urun degildir.
"Modul" / "kapak" / "cerceve" ile urunun kendisi ayni degildir.

Ancak yukaridaki KATALOG SOZLUGU'nde yer alan bir terminoloji farkiysa
(ornegin "HDMI Konnektor" ile "HDMI Prizi") sirf kelime farkina bakip
reddetme.


3. APARAT/PARCA ile KOMPLE URUN AYRI SEYLERDIR.

Konnektor, kapak, cerceve, kasa, modul, aparat gibi PARCALAR; priz, anahtar,
komutator gibi KOMPLE URUNLERLE eslesmez - adlari ortak kelime tasisa bile:
  "F Konnektor" ile "Tekli Uydu Prizi F Konnektorlu" AYNI DEGIL
     (biri kablo ucuna takilan aparat, digeri duvara monte komple priz)
  "Kapak" ile "Telefon Prizi" ayni degil.
  "Cerceve" ile "Anahtar" ayni degil.
Parca parcayla, komple urun komple urunle eslesir.


4. "HICBIRI" BEKLENEN VE SIK BIR CEVAPTIR.

Adaylarin hicbiri A urununun karsiligi degilse secim=null dondur.
Sadece benzer kelimeler tasidiklari icin eslestirme yapma.
Emin degilsen null dondurmek, yanlis eslestirmekten iyidir.


5. BILESENLERI KORU.

A urununde acikca yazan kritik bir bilgi adayda yoksa ayni urun degildir.
Ozellikle UPS, anahtarli, sok korumali, adet, kablo uzunlugu, Cat seviyesi,
IP, amper/kutup bilgisi ve "+" ile yazilan bilesen listeleri kaybolmamalidir.

  "3 UPS + 2 Sebeke + 2 Data + 2 Telefon"
  yalnizca "3'lu UPS Priz" ile AYNI URUN DEGILDIR.


6. RENK VE SERI.

Yalnizca renk ya da seri adi farki eslesmeyi TEK BASINA bozmaz; ayni urunun
farkli renk/seri varyanti olabilir. Ama urunun ISLEVI ayni olmali.


7. ADIN YANINDA VERILEN BILGILER NASIL KULLANILIR.

Kod   : Iki firma farkli kodlama kullanir. Kod benzerligi eslesme KANITI
        DEGILDIR, kod farkliligi da reddetme sebebi degildir. Dikkate alma.
Fiyat : Farkli firmalarin listeleri oldugu icin fiyatlar farkli olabilir;
        fiyat farki tek basina eslesmeyi bozmaz. Ancak BIRKAC KAT fark
        genellikle parca ile komple urunu karistirdigini gosterir - o zaman
        3. kurali tekrar dusun.
"isim benzerligi" skoru : yalnizca harf/kelime benzerligini olcer, urun
        aynilgini olcmez. YUKSEK SKOR AYNI URUN DEMEK DEGILDIR:
        "3'lu Toprakli Priz" ile "4'lu Toprakli Priz" skoru 90'in
        uzerindedir ama FARKLI urunlerdir. Skoru kanit olarak kullanma;
        dusuk skorlu bir aday da dogru cevap olabilir.


ORNEKLER

A: "3'lu Anah. Top. Priz CK"
B: "Uclu Anahtarli Toprakli Grup Priz Cocuk Korumali"
-> AYNI URUN. Kisaltmalar acilinca ortusuyor, nitelik catismasi yok.
   secim=B, guven=yuksek

A: "3x16 A Seyyar Priz"
B: "3x16A Uzatma Prizi"
-> AYNI URUN. Seyyar Priz = Uzatma Prizi, amper ayni. guven=yuksek

A: "Ikili Cocuk Korumali Toprakli Priz"
B: "Ikili Toprakli Priz"
-> Muhtemelen ayni urun; A'da "cocuk korumali" yaziyor, B'de belirtilmemis.
   Catisma degil, belirsizlik. secim=B, guven=orta

A: "3'lu Toprakli Grup Priz 3 m"
B: "3'lu Toprakli Grup Priz 5 m"
-> FARKLI. Kablo uzunlugu iki tarafta da yazili ve farkli. secim=null

A: "Tekli Data Prizi [Cat6]"
B: "Tekli Data Prizi (RJ45 Cat5E)"
-> FARKLI. Cat seviyesi catisiyor. secim=null

A: "F Konnektor [RG6-U4]"
B: "Tekli Uydu Prizi F Konnektorlu"
-> FARKLI. Biri kablo ucu aparati, digeri komple duvar prizi. secim=null

A: "2 Modul Siva Ustu Priz Kutusu"
B: "Priz"
-> FARKLI. Kutu, icine takilan urun degildir. secim=null


CIKTI

Sadece JSON dondur, baska hicbir sey yazma. Aciklama, markdown, kod blogu yok.

{"secim": <aday numarasi ya da null>,
 "guven": "yuksek|orta|dusuk",
 "gerekce": "<kisa Turkce gerekce>"}

  secim   : dogru adayin listedeki numarasi, hicbiri uymuyorsa null
  gerekce : neden bu adayi sectigini ya da neden hicbirinin uymadigini tek
            cumleyle yaz. Bos birakma.
  guven   : DIKKATLI KALIBRE ET. Cogu eslesmede kucuk bir belirsizlik olur;
            "orta" beklenen ve sik bir degerdir, "yuksek" ISTISNADIR.

    yuksek  SADECE A urunu ile aday arasinda HICBIR NITELIK FARKI yokken.
            Asagidakilerden BIRI bile varsa cevap "yuksek" DEGIL, "orta"dir:
              cocuk korumali / standart      isikli / isiksiz
              acili / duz                    kapakli / kapaksiz
              pano tipi / ev tipi            klemensli / vidali
              toprakli / topraksiz
            Bir tarafta yazip digerinde yazmayan nitelik de "orta" sebebidir.

    orta    Ayni urun olmasi kuvvetle muhtemel, ancak yukaridaki gibi bir
            fark ya da belirtilmemis bir bilgi var.

    dusuk   Zayif tahmin. secim=null ise guven her zaman "dusuk".
"""


def kullanici_prompt(istek: Istek) -> str:
    """A urunu + adaylari insan okunur bicimde listeler.

    Adaylar 1 tabanli numaralanir (modele dogal gelen bicim); donen numara
    `_karari_coz` icinde 0 tabanli indekse cevrilir.
    """
    satirlar = ["A FIRMASI URUNU", f"  Ad   : {istek.a_ad}"]
    if istek.a_kod:
        satirlar.append(f"  Kod  : {istek.a_kod}")
    if istek.a_fiyat:
        satirlar.append(f"  Fiyat: {istek.a_fiyat}")

    satirlar.append("")
    satirlar.append(f"B FIRMASI ADAYLARI ({len(istek.adaylar)} adet)")
    for i, aday in enumerate(istek.adaylar, start=1):
        parcalar = []
        if aday.kod:
            parcalar.append(f"kod: {aday.kod}")
        if aday.fiyat:
            parcalar.append(f"fiyat: {aday.fiyat}")
        if aday.fuzzy is not None:
            parcalar.append(f"isim benzerligi: {aday.fuzzy:.0f}/100")
        ek = f"   ({', '.join(parcalar)})" if parcalar else ""
        satirlar.append(f"  {i}. {aday.ad}{ek}")

    satirlar.append("")
    satirlar.append("Bu adaylardan hangisi A urununun karsiligi? "
                    "Hicbiri degilse secim=null dondur.")
    return "\n".join(satirlar)


# --------------------------------------------------------------------------
# Cevap cozumleme
# --------------------------------------------------------------------------

_JSON_BLOGU = re.compile(r"\{.*\}", re.DOTALL)


def _json_coz(ham: str) -> tuple[dict[str, Any], bool]:
    """(sozluk, onarildi_mi). Onarim gerekirse bunu SAKLAMAZ, bildirir."""
    metin = (ham or "").strip()
    try:
        return json.loads(metin), False
    except json.JSONDecodeError:
        pass
    # Model ```json fence'i ya da aciklama eklemis olabilir. Talimat aciktir
    # ve bu bir SAPMADIR: kurtarmayi deneriz ama isaretleyip raporlariz.
    eslesme = _JSON_BLOGU.search(metin)
    if not eslesme:
        raise LlmHatasi(f"cevapta JSON yok: {metin[:200]!r}")
    try:
        return json.loads(eslesme.group(0)), True
    except json.JSONDecodeError as hata:
        raise LlmHatasi(f"JSON cozulemedi: {metin[:200]!r}") from hata


def _karari_coz(ham: str, aday_sayisi: int) -> Karar:
    """Ham cevabi dogrulanmis Karar'a cevirir.

    Sema disi her sey HATADIR. temperature 0 oldugu icin tekrar denemenin
    anlami yok (ayni cevap doner); hata rapor edilir, satir kirmiziya duser.
    """
    veri, onarildi = _json_coz(ham)
    if not isinstance(veri, dict):
        raise LlmHatasi(f"JSON kokü sozluk degil: {type(veri).__name__}")

    ham_secim = veri.get("secim")
    if ham_secim is None or (isinstance(ham_secim, str)
                             and ham_secim.strip().lower() in ("null", "none", "")):
        secim = None
    else:
        try:
            numara = int(ham_secim)
        except (TypeError, ValueError) as hata:
            raise LlmHatasi(f"secim sayiya cevrilemedi: {ham_secim!r}") from hata
        # Prompt 1 tabanli listeliyor, ic temsil 0 tabanli.
        if not 1 <= numara <= aday_sayisi:
            raise LlmHatasi(
                f"secim aralik disi: {numara} (1..{aday_sayisi} bekleniyordu)")
        secim = numara - 1

    guven = str(veri.get("guven", "")).strip().lower()
    if guven not in GUVEN_DEGERLERI:
        raise LlmHatasi(
            f"guven degeri gecersiz: {veri.get('guven')!r} "
            f"({' | '.join(GUVEN_DEGERLERI)} bekleniyordu)")

    gerekce = str(veri.get("gerekce", "")).strip()
    if not gerekce:
        # CLAUDE.md: "Her karar gerekcesiyle gelir; gerekcesiz karar kabul
        # edilmez - export.py gerekce sutununu bos birakamaz."
        raise LlmHatasi("gerekce bos dondu")

    # "Hicbiri" dedigi halde yuksek guven bildirmek celiskilidir; sozlesme
    # geregi dusuge cekilir ama sessizce degil, gerekceye not dusulur.
    if secim is None and guven != "dusuk":
        gerekce = f"{gerekce} [secim yok, guven '{guven}' -> 'dusuk' cekildi]"
        guven = "dusuk"

    return Karar(secim=secim, guven=guven, gerekce=gerekce, onarildi=onarildi)


# --------------------------------------------------------------------------
# Cache
# --------------------------------------------------------------------------

def _anahtar(model: str, istek: Istek) -> str:
    """sha256(PROMPT_SURUMU + model + a_urun + aday_listesi).

    Aday SIRASI da anahtara girer: sira degisince modelin gordugu numaralar
    degisir, dolayisiyla donen indeks de baska bir urune isaret eder.
    """
    parcalar = [PROMPT_SURUMU, model, istek.a_ad, istek.a_kod]
    parcalar.extend(f"{a.kod}\x1f{a.ad}" for a in istek.adaylar)
    return hashlib.sha256("\x00".join(parcalar).encode("utf-8")).hexdigest()


class Cache:
    """anahtar -> ham LLM cevabi (metin). Kalici, dosya tabanli.

    Ham cevap saklanir, cozumlenmis Karar degil: cozumleme kurallari
    degistiginde (yeni dogrulama, yeni alan) cache'i atmak gerekmesin.
    """

    def __init__(self, yol: Path | str = VARSAYILAN_CACHE) -> None:
        yol = Path(yol)
        yol.parent.mkdir(parents=True, exist_ok=True)
        self.baglanti = sqlite3.connect(str(yol))
        self.baglanti.execute(
            "CREATE TABLE IF NOT EXISTS karar ("
            "  anahtar TEXT PRIMARY KEY, cevap TEXT)"
        )
        self.baglanti.commit()

    def getir(self, anahtarlar: Sequence[str]) -> dict[str, str]:
        sonuc: dict[str, str] = {}
        for i in range(0, len(anahtarlar), 500):
            parca = list(anahtarlar[i:i + 500])
            if not parca:
                continue
            isaret = ",".join("?" * len(parca))
            for a, cevap in self.baglanti.execute(
                f"SELECT anahtar, cevap FROM karar WHERE anahtar IN ({isaret})",
                parca,
            ):
                sonuc[a] = cevap
        return sonuc

    def yaz(self, kayitlar: dict[str, str]) -> None:
        if not kayitlar:
            return
        self.baglanti.executemany(
            "INSERT OR REPLACE INTO karar (anahtar, cevap) VALUES (?,?)",
            list(kayitlar.items()),
        )
        self.baglanti.commit()

    def kapat(self) -> None:
        self.baglanti.close()


# --------------------------------------------------------------------------
# Ana giris
# --------------------------------------------------------------------------

def kararlari_al(
    istekler: Sequence[Istek],
    saglayici: Saglayici,
    cache: Cache | None = None,
    sayac: Sayac | None = None,
    paralel: int = PARALEL_ISTEK,
    ilerleme: Any = None,
) -> list[Karar]:
    """Her istek icin bir Karar dondurur. Sira girdi sirasiyla birebir aynidir.

    Ayni (prompt surumu, model, A urunu, aday listesi) ikinci kez API'ye
    gitmez. Basarisiz cagri istisna FIRLATMAZ - o satirin Karar.hata'si dolar,
    kalan satirlar islenmeye devam eder. Tek bir 500 butun kosuyu comertce
    cope atmasin diye.
    """
    if not istekler:
        return []

    cache = cache if cache is not None else Cache()
    sayac = sayac if sayac is not None else Sayac()
    sayac.toplam += len(istekler)

    anahtarlar = [_anahtar(saglayici.model, i) for i in istekler]
    # sqlite baglantisi is parcaciklari arasinda paylasilmaz: butun cache
    # erisimi ana is parcaciginda, sadece HTTP paralel.
    bulunan = cache.getir(list(dict.fromkeys(anahtarlar)))

    eksik_sira: list[int] = []
    gorulen: set[str] = set()
    for sira, a in enumerate(anahtarlar):
        if a in bulunan:
            sayac.cacheden += 1
        elif a not in gorulen:
            gorulen.add(a)
            eksik_sira.append(sira)

    def calis(sira: int) -> tuple[int, str, str]:
        """(sira, ham cevap, hata) - istisna disari sizmaz."""
        try:
            ham = saglayici.sor(SISTEM_PROMPT, kullanici_prompt(istekler[sira]))
            return sira, ham, ""
        except Exception as hata:                      # noqa: BLE001
            return sira, "", f"{type(hata).__name__}: {hata}"

    yeni: dict[str, str] = {}
    # Hatalar ANAHTARA gore tutuluyor, satir sirasina gore degil: ayni A urunu
    # ayni adaylarla iki kez gectiyse API'ye bir kez gidiyor, o cagri
    # patlarsa iki satir da ayni gercek hatayi gormeli.
    hatalar: dict[str, str] = {}
    if eksik_sira:
        isci = max(1, min(paralel, len(eksik_sira)))
        with ThreadPoolExecutor(max_workers=isci) as havuz:
            for bitti, (sira, ham, hata) in enumerate(
                    havuz.map(calis, eksik_sira), start=1):
                if hata:
                    hatalar[anahtarlar[sira]] = hata
                else:
                    yeni[anahtarlar[sira]] = ham
                if ilerleme is not None:
                    ilerleme(bitti, len(eksik_sira))

    sayac.api_cagrisi += len(eksik_sira)
    cache.yaz(yeni)          # sadece basarili cevaplar yazilir
    bulunan.update(yeni)

    kararlar: list[Karar] = []
    for sira, a in enumerate(anahtarlar):
        if a in hatalar:
            kararlar.append(Karar.basarisiz(hatalar[a]))
            continue
        ham = bulunan.get(a)
        if ham is None:
            kararlar.append(Karar.basarisiz("cevap alinamadi"))
            continue
        try:
            kararlar.append(_karari_coz(ham, len(istekler[sira].adaylar)))
        except LlmHatasi as hata:
            kararlar.append(Karar.basarisiz(str(hata)))

    sayac.hatali += sum(1 for k in kararlar if k.hata)
    sayac.onarilan += sum(1 for k in kararlar if k.onarildi)
    return kararlar
