# vector-matching

Farklı şirketlerin fiyat listelerindeki **aynı fiziksel ürünü** eşleştiren karar
destek aracı. Çıktı renklendirilmiş bir Excel dosyasıdır ve **her zaman insan
onayına gider**.

Zorluk isim benzerliğinde değil, benzerliğin yanıltıcı olmasında:

| A şirketi | B şirketi | Aynı ürün mü? |
|---|---|---|
| `LIGHT ANAHTAR` | `IŞIKLI LIGHT ANAHTAR` | evet (isimler farklı) |
| `CAT 6 PATCH KABLO 15 MT` | `CAT 6 PATCH KABLO 20 MT` | **hayır** (isimler neredeyse aynı) |

Projenin bütün zorluğu bu asimetride. Mimari kararlar ve gerekçeleri
[CLAUDE.md](CLAUDE.md) dosyasındadır — burası nasıl kullanılacağını anlatır.

---

## Çapa modeli — üç cümlede

Bir şirket **çapa**dır (referans). Diğerleri çapaya karşı **ayrı ayrı** koşulur;
her şirketin kendi koşusu ve kendi çıktı dosyası olur. Sonunda
`birlestir.py` bu dosyaları çapa ürününe göre tek geniş tabloda yan yana koyar.

```
                    ┌── Günsan      → data/output/firma_b.xlsx ──┐
   ÇAPA (Ana Şirket)┤                                            ├→ karsilastirma.xlsx
                    └── Depa Seldur → data/output/firma_c.xlsx ──┘
```

Neden böyle: 5 şirketin hepsini birbiriyle karşılaştırmak 10 koşu eder, çapa
modelinde 4. Ayrıca **"A≈B ve B≈C ise A≈C" çıkarımı yapılmaz** — her sütunun
arkasında kendi LLM koşusu vardır, hiçbir sonuç başka bir sütuna kopyalanmaz.

**Çapa hangisi olmalı:** kataloğu en geniş ve en istikrarlı şirket. Çıktı
tablosunun satırları çapa ürünleridir; çapada olmayan ürün hiçbir yerde
görünmez.

---

## Nasıl çalışır

```
Çapa listesi   ─┐
                ├─→ normalizasyon → embedding → cosine top-10 → fuzzy skor
Şirket listesi ─┘                                                    │
                                                                     ▼
              renkli xlsx  ←──  sınıflandırma  ←──  LLM kararı (tek istek)
```

**LLM'e istek birimi bir ürünüdür.** 10 adayın tamamı tek prompt'ta gider, model
birini seçer ya da "hiçbiri" der. Aday başına ayrı istek atılmaz: 1341 satırlık
liste için 13410 değil **1341 çağrı**.

Sayı/birim uyuşmazlığı, adet sıfatı, montaj tipi gibi sektörel kurallar **kodda
yazılmaz** — prompt'a konur, karar modele sorulur. Kodda sadece iki deterministik
koruma vardır (aşağıda).

---

## Kurulum

Python 3.11+ gerekir.

```
python -m venv venv
venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
```

`.env` içine embedding ve LLM için API anahtarını yazın:

```
OPENAI_API_KEY=sk-...
```

Anahtar **koda veya repoya asla yazılmaz**; `.env` gitignore'dadır.

Test çalıştıracaksanız ya da PDF çevireceksenz ek olarak:

```
venv\Scripts\python -m pip install -r requirements-dev.txt
```

---

## Hızlı başlangıç

`sirketler.yaml` kuruluysa üç komut yeter:

```
venv\Scripts\python scripts/karsilastir.py --basliklar    # sütunlar tanınıyor mu (bedava)
venv\Scripts\python scripts/karsilastir.py --limit 0      # tüm şirketler, TAM KOŞU
venv\Scripts\python scripts/birlestir.py                  # tek geniş tablo
```

Sonuçlar `data/output/` altına yazılır.

---

## sirketler.yaml

Depo kökündeki bu dosya hangi şirketlerin karşılaştırılacağını söyler.

```yaml
sirketler:
  - kod: firma_a
    ad: "Ana Şirket"
    dosya: "data/raw/2026-1 FİYAT LİSTESİ (2).xlsx"
    capa: true

  - kod: firma_b
    ad: "Günsan"
    dosya: "data/raw/gunsan_2026_2.csv"
    capa: false
```

| Alan | Zorunlu | Ne işe yarar |
|---|---|---|
| `kod` | evet | **Dosya adı olur:** `data/output/<kod>.xlsx`. Sadece harf, rakam, `_`, `-` |
| `ad` | evet | **Excel'de sütun başlığı olarak görünür** — gerçek şirket adını yazın |
| `dosya` | evet | Fiyat listesi (`.xlsx` / `.xlsm` / `.csv`). Göreli yol bu dosyaya göre çözülür |
| `capa` | — | `true` / `false`. **Tam olarak bir şirkette `true` olmalı** |
| `kolonlar` | hayır | Sadece bu şirket için sütun başlığı ezmesi (aşağıda) |

> **`ad` alanına dosya adı yazmayın.** Birleştirilmiş tabloda şirket bloğunun
> üstünde bu yazı görünür; `gunsan_2026_2` değil `Günsan` okunmalı. `kod` teknik
> kimliktir (dosya adı), `ad` insanın gördüğüdür.

Yanlış kurulmuş bir dosya koşu başlamadan durur: sıfır ya da iki çapa,
tekrarlanan kod, tanınmayan anahtar (`kolonar` gibi bir yazım hatası ezmelerin
sessizce yok sayılması demek olurdu) — hepsi açık hata mesajıyla reddedilir.

---

## Yeni şirket ekleme

### 1. Dosyayı koyun

```
data/raw/yeni-firma-fiyat-listesi.xlsx
```

`data/raw/` gitignore'dadır; ham fiyat listeleri repoya girmez.

Liste PDF olarak geldiyse önce çevirin:
`venv\Scripts\python scripts/pdf_to_csv.py` (tek seferlik, `pdfplumber` ister).

### 2. `sirketler.yaml`'a kayıt ekleyin

```yaml
  - kod: firma_d
    ad: "Yeni Firma A.Ş."
    dosya: "data/raw/yeni-firma-fiyat-listesi.xlsx"
    capa: false
```

### 3. Sütunları tanıtın — asıl iş burası

Kod sütunları başlık adından tanır ve adlar şirketten şirkete değişir. Önce
**hiç para harcamadan** ne tanıdığına bakın:

```
venv\Scripts\python scripts/karsilastir.py --sirket firma_d --basliklar
```

`--basliklar` API'ye çıkmaz, çıktı dosyası yazmaz. Sadece eşlemeyi gösterir:

```
--- Yeni Firma A.Ş. [firma_d]: yeni-firma-fiyat-listesi.xlsx
    baslik satiri: 1   (3 sutun eslesti)
      fiyat            <- 'SATIS FIYATI' *
      urun_adi         <- 'MALZEME ADI' *
      urun_kodu        <- 'STOK KODU' *
    (kullanilmayan sutun: 'BIRIM')
```

Tanımadığı bir başlık varsa açıkça söyler ve çıkış kodu `1` döner:

```
    EKSIK ZORUNLU ALAN: urun_adi
    Eslesmeyen basliklar: 'Ürün Tanımı'
    Cozum: config.yaml -> kolonlar.esanlamlilar altinda ilgili
    alanin listesine bu dosyadaki basligi ekleyin (ya da
    sirketler.yaml -> ilgili sirketin 'kolonlar' bolumune).
```

İki yol var:

**a) `config.yaml`** — başlık genel olarak yaygınsa, herkes için geçerli olsun:

```yaml
kolonlar:
  esanlamlilar:
    urun_adi: ["ÜRÜN ADI", "malzeme adı", "ürün tanımı"]   # <- yeni başlık
```

**b) `sirketler.yaml` → `kolonlar`** — sadece o şirkete özelse:

```yaml
  - kod: firma_d
    ad: "Yeni Firma A.Ş."
    dosya: "data/raw/yeni-firma-fiyat-listesi.xlsx"
    kolonlar:
      urun_adi: ["Ürün Tanımı"]      # genel listeyi bu alan için EZER
```

İkinci yol genel listeyi **ezer, birleştirmez** — dosyada hem `ÜRÜN ADI` hem
`MALZEME ADI` sütunu varken hangisinin geçerli olduğunu söylemenin yolu budur.

**Üç alan yeterlidir:** `urun_adi`, `urun_kodu`, `fiyat`. Barkod, koli adedi
gibi sütunlar gerekmez. Eşleştirme büyük/küçük harf ve Türkçe karakter farkını
umursamaz (`Ürün Tanımı` ile `ÜRÜN TANIMI` aynıdır).

### 4. Küçük koşun, gözle bakın

```
venv\Scripts\python scripts/karsilastir.py --sirket firma_d --limit 50
```

`data/output/firma_d.xlsx` açılır, birkaç satıra bakılır.

### 5. Tam koşun

```
venv\Scripts\python scripts/karsilastir.py --sirket firma_d --limit 0
```

---

## Çalıştırma

```
venv\Scripts\python scripts/karsilastir.py                     # tüm şirketler, ilk 50 ürün
venv\Scripts\python scripts/karsilastir.py --sirket firma_b    # tek şirket
venv\Scripts\python scripts/karsilastir.py --limit 0           # TAM KOŞU
```

`--sirket` verilmezse çapa dışındaki **bütün** şirketler sırayla koşulur, her
biri kendi dosyasına yazar. Bir şirket patlarsa (dosyası bozuk, ağ koptu)
atlanır ve sonda `[BASARISIZ]` olarak raporlanır — diğerlerinin bitmiş işi
çöpe gitmez.

**`--limit` varsayılanı 50'dir ve bilinçlidir.** Her ürün bir LLM çağrısı demek;
yanlış bir prompt ya da yanlış model adıyla başlatılan tam koşu hem para hem
zaman yakar. Önce küçük bir örnekte çıktı gözle kontrol edilir, sonra `--limit 0`
yazılır. Tam koşu **açıkça** istenmelidir.

| Bayrak | Ne yapar |
|---|---|
| `--sirket <kod>` | Sadece o şirketi çapaya karşı koşar. Verilmezse hepsi |
| `--limit N` | İlk N çapa ürünü. `0` = tamamı |
| `--basliklar` | Sadece sütun eşlemesini göster ve çık. API'ye çıkmaz |
| `--out` | Çıktı yolu. Yalnızca `--sirket` ile birlikte kullanılabilir |
| `--sirketler` | `sirketler.yaml` yolu |
| `--config` | `config.yaml` yolu |
| `--kodlar` | Sadece bu dosyadaki ürün kodları (ölçüm koşusu için) |
| `--a` / `--b` | `sirketler.yaml` yerine iki dosyayı elle vermek (aşağıda) |

Model adı, sağlayıcı ve aday sayısı `config.yaml`'dadır, koda gömülü değil.

### Dilimleme ve ara kayıt

Çapa listesi `config.yaml` → `kosu.dilim` (varsayılan 500) boyutunda parçalar
halinde işlenir; **her parçadan sonra çıktı dosyasına ara kayıt yazılır.** Süreç
ortada ölürse (kota bitti, ağ koptu, elektrik gitti) o ana kadarki iş diskte
kalır ve cache dolu olduğu için tekrar koşu baştan para harcamaz.

Dilimleme sonucu değiştirmez: adaylar her zaman karşı listenin tamamından
çekilir, sadece çapa tarafı bölünür.

### Cache

Embedding ve LLM kararları sqlite'ta saklanır (`data/cache/`). **İkinci
çalıştırmada API çağrısı neredeyse sıfırdır.** Prompt değişince `PROMPT_SURUMU`
sabiti artırılır ve LLM cache'i kendiliğinden düşer. Çapanın embedding'leri bir
kez hesaplanır, bütün şirketler onu paylaşır.

---

## birlestir.py

```
venv\Scripts\python scripts/birlestir.py
```

`data/output/<kod>.xlsx` dosyalarını okur, çapa ürününü omurga alarak tek geniş
tablo üretir: **`data/output/karsilastirma.xlsx`**

```
çapa ürün adı | kod | fiyat ‖ Günsan: ad, fiyat, fark %, güven ‖ Depa Seldur: ...
```

**Ne yapar:** şirket sütunlarını yan yana dizer, her bloğu kendi güvenine göre
boyar, en ucuz güvenilir fiyatı kalın yazar.

**Ne yapmaz:** eşleştirme. Tek bir LLM çağrısı atmaz, hiçbir kararı değiştirmez.
Her sütunun arkasında zaten `karsilastir.py`'nin o şirket için yaptığı koşu var.
Bir şirketin sonucu başka bir şirketin sütununa taşınmaz.

Birleştirme anahtarı **çapa ürün kodu + adı**. Sadece kod yetmez: ölçülen
listede aynı ürün kodu birden fazla satırda geçiyor (150 gold kodundan 151 satır
döndü); sadece koda göre birleştirmek iki farklı ürünü tek satıra katlardı.

Çapa ürünü **hiçbir şirkette eşleşmediyse satır yine yazılır** — boş sütunlar
"bu şirkette karşılığı yok" bilgisidir, gizlenmez.

| Bayrak | Ne yapar |
|---|---|
| `--dizin` | Şirket çıktılarının bulunduğu dizin (varsayılan `data/output`) |
| `--sirketler` | Sütun sırası ve adları buradan gelir |
| `--out` | Birleştirilmiş xlsx (varsayılan `data/output/karsilastirma.xlsx`) |

---

## Çıktı nasıl okunur

### Renkler — her iki dosyada da aynı

| Renk | Anlamı | Ne yapılır |
|---|---|---|
| 🟩 **Yeşil** | LLM **yüksek** güvenle eşleşti dedi | "Tüm Yeşilleri Onayla" ile toplu geçilir |
| 🟧 **Turuncu/sarı** | **Orta** güven ya da bir koruma tetiklendi | Tek tek bakılır |
| 🟥 **Kırmızı** | Eşleşme yok, düşük güven, ya da çağrı başarısız | Gerekçe sütununda sebep yazar |

Kırmızının iki farklı anlamı vardır ve karıştırılmaz: **`eşleşme yok`** = model
baktı, karşılığı yok dedi (beklenen ve sık bir cevap). **`HATA`** = çağrı iki
denemede de başarısız oldu, yani cevap alınamadı — o satır hakkında hiçbir şey
bilmiyoruz.

### Şirket dosyası — `data/output/<kod>.xlsx`

15 sütun:

```
A ürün adı | A kod | A fiyat | B ürün adı | B kod | B fiyat | fiyat farkı %
| güven | gerekçe | fuzzy | cosine | aday 1 | aday 2 | aday 3 | KARAR
```

- **gerekçe** hiçbir satırda boş kalmaz — gerekçesiz karar kabul edilmez.
- **aday 1-3** yalnızca **yeşil olmayan** satırlarda doludur ve LLM'in gördüğü
  ilk 3 adayı gösterir (`ürün adı | fiyat`). Sebebi şu: kırmızı/sarı satırı elle
  düzeltecek kişinin düzeltecek bir şey görmesi lazım — "model neyi gördü de
  seçmedi?" sorusunun cevabı orada. Yeşil satırda düzeltilecek bir şey yok,
  doldurmak sadece gürültü olurdu.
- **KARAR** açılır liste: `ONAY / RED / EMİN DEĞİLİM`. **Yeşil satırda bile boş
  gelir** — sessizce onaylanmış hiçbir satır yoktur. Doldurup dosyayı saklayın.
- **fuzzy** ve **cosine** ayrı ayrı verilir; ikisi toplanıp ortalanmaz.

### Birleşik tablo — `data/output/karsilastirma.xlsx`

Her şirket bloğu (ad / fiyat / fark % / güven) **kendi güvenine göre** boyanır;
satırın tamamı tek renge boyanmaz. Aynı çapa ürünü bir şirkette yeşil, diğerinde
kırmızı olabilir — normaldir.

**Kalın fiyat = o satırdaki en ucuz güvenilir teklif.** Yalnızca **`yuksek`
güvenli** sonuçlar yarışır. Orta güvenli bir fiyat daha ucuz olsa bile kalın
yazılmaz: insan onaylamadan "en ucuz bu" demek karar vermek olurdu. Çapanın
kendi fiyatı yarışmaz — o referanstır, teklif değil.

### Deterministik korumalar

LLM'e sorulmayan, kodda duran iki kural:

**Fiyat oranı** — İki tarafın fiyat oranı `korumalar.fiyat_orani_max` katını
(varsayılan 3) aşıyorsa `yuksek` güven `orta`ya çekilir, gerekçeye
`[fiyat oranı X.X kat]` eklenir. Aparat/parça ile komple ürünü ayıran en ucuz
sinyal budur: `F Konnektör` (35 TL) ile `Tekli Uydu Prizi F Konnektörlü`
(378 TL) isim olarak çok benzer, fiyat olarak benzemez.

**Çakışma** — Farklı adlardaki iki çapa ürünü aynı karşı ürünü yüksek güvenle
seçtiyse ikisi birden doğru olamaz; sadece cosine'i en yüksek olan yeşil kalır.
*Aynı adlı* ürünler (aynı ürünün farklı renk/seri grupları) çakışma sayılmaz —
karşı taraf havuzu normalize ada göre tekilleştirildiği için çok→tek bu veride
normaldir.

---

## İki dosyalı akış (`--a` / `--b`)

`sirketler.yaml` kurmadan iki dosyayı doğrudan karşılaştırmak için:

```
venv\Scripts\python scripts/karsilastir.py ^
    --a "data/raw/firma1.xlsx" --b "data/raw/firma2.xlsx" --basliklar

venv\Scripts\python scripts/karsilastir.py ^
    --a "data/raw/firma1.xlsx" --b "data/raw/firma2.xlsx" --limit 0 ^
    --out "data/firma1-firma2.xlsx"
```

`--a` ya da `--b` açıkça verildiğinde `sirketler.yaml` devreye girmez. İki taraf
da `.xlsx`, `.xlsm` veya `.csv` olabilir.

**Hangisi A olmalı:** ürün sayısı fazla olan. Kod her A ürünü için B'de karşılık
arar; A'da olmayan ürün çıktıda hiç görünmez (çapa modelindeki çapa ile aynı
mantık).

Üç ve daha fazla şirkete geçildiğinde bu akış yerine `sirketler.yaml` kullanın —
çıktılar birleştirilebilir olur.

---

## Ölçüm

`data/labeled/gold_v1.xlsx` — elle etiketlenmiş 150 çapa ürünü (dondurulmuş).

Prompt, model ya da bir kural değiştiğinde iki komutla ölçülür:

```
venv\Scripts\python scripts/karsilastir.py --sirket firma_b ^
    --kodlar data/labeled/gold_v1.xlsx --limit 0 --out data/eslestirme-gold.xlsx
venv\Scripts\python eval/olc.py --cikti data/eslestirme-gold.xlsx
```

Gold ile aynı 150 ürünü işler (~150 çağrı, yarım dakika); tam koşu gerekmez.

### Son ölçüm

```
TP  43   doğru eşleşme          FP   2   gold'da EŞLEŞMEZ olanı önerdi
TN  81   doğru "eşleşme yok"    FP?  7   gold'un görmediği çifti önerdi
FN  14   karşılığı vardı, bulamadı

genel isabet     124/148 = 83.8%   <- YANILTIR
pozitiflerde     recall 74.1%   precision 81.1%
YEŞİL            32 doğru / 3 yanlış = 91.4%   <- ASIL SAYI
```

**Genel isabet oranına bakmayın.** Ölçülen 148 üründen 90'ında doğru cevap
zaten "eşleşme yok"; hiçbir şey yapmayıp her satıra "eşleşmez" diyen bir sistem
**%60.8** alır. Karşılaştırma noktası sıfır değil, 60.8.

Bakılacak sayı **yeşil precision**'dır: toplu onaya giden, kullanıcının hiç
görmeden geçeceği satırlarda ne kadar yanlış var. Fuzzy taban çizgisinde bu
bant hiç kurulamıyordu (bkz. CLAUDE.md "Neden bu mimariye geçildi").

Embedding modeli karşılaştırması (OpenAI vs iki Gemini modeli) sayılarıyla
birlikte `config.yaml` → `embedding` bölümünün yorumlarındadır.

---

## Dizin yapısı

```
├── CLAUDE.md              # projenin sözleşmesi: kararlar ve gerekçeleri
├── config.yaml            # sütun eşlemeleri, sözlükler, model adları, korumalar
├── sirketler.yaml         # şirketler + çapa seçimi
├── .env.example           # API anahtarı şablonu
├── data/
│   ├── raw/               # gelen xlsx/pdf/csv (repoya girmez)
│   ├── labeled/           # elle etiketli eval seti (repoda)
│   ├── cache/             # embedding + LLM cache (repoya girmez)
│   └── output/            # şirket çıktıları + birleşik tablo (repoya girmez)
├── src/
│   ├── config.py          # config.yaml + .env okuma
│   ├── sirketler.py       # sirketler.yaml okuma + çapa doğrulama
│   ├── io_excel.py        # xlsx/csv okuma + kolon eşleme + fiyat tespiti
│   ├── normalize.py       # Türkçe normalizasyon + kısaltma/typo sözlükleri
│   ├── embed.py           # embedding API + cache + batch + retry
│   ├── fuzzy.py           # score(a, b) -> float  (token_sort_ratio)
│   ├── llm.py             # ürün + adaylar -> seçim + güven + gerekçe
│   ├── pipeline.py        # orkestrasyon + korumalar + sınıflandırma
│   └── export.py          # renklendirilmiş xlsx
├── scripts/
│   ├── karsilastir.py     # GİRİŞ NOKTASI: şirketleri çapaya karşı koş
│   ├── birlestir.py       # çıktıları tek geniş tabloda birleştir
│   └── pdf_to_csv.py      # PDF fiyat listesi -> csv (tek seferlik)
├── eval/
│   └── olc.py             # gold ile karşılaştırma
└── tests/
    └── sahte.py           # sahte embed/LLM sağlayıcıları
```

---

## Geliştirme

```
venv\Scripts\python -m pytest tests/ -q
```

329 test, hiçbiri API'ye çıkmaz — `tests/sahte.py` içindeki sahte sağlayıcılar
kullanılır. Yeni bir test yazarken de ağa çıkmayın.

Kod konvansiyonları [CLAUDE.md](CLAUDE.md) "Kod konvansiyonları" bölümünde.
Özetle: type hint, saf fonksiyon + dataclass, hata yutma yok, yorumlar Türkçe.

---

## Bilinen sınırlar

**Gold setinin kör noktası.** Etiketleyen kişi her ürün için sadece fuzzy'nin
ürettiği 3 adayı gördü, karşı listenin tamamını taramadı. Bu yüzden `FP?`
satırları (gold'un hiç görmediği çiftler) **gerçekte doğru olabilir** — bu set
onları doğrulayamaz. Ölçülen recall gerçek recall'un alt sınırıdır.

**Renk/seri varyantı çözülmüyor.** Karşı taraf havuzu normalize ada göre
tekilleştiriliyor (3771 isimli satır → 329 benzersiz ad). "Bu ürün karşı tarafın
hangi renk varyantına karşılık geliyor" sorusu bu sürümde cevaplanmıyor; satırda
temsilci görünür. Elenen varyant sayısı özette raporlanır.

**Alias tablosu yok.** Onaylanan eşleşmeler henüz kalıcı bir tabloya
yazılmıyor, yani ikinci çalıştırmada iş yükü düşmüyor. Nihai hedef bu
(bkz. CLAUDE.md); eklenmesi zaman meselesi.

**Çapayı değiştirmek ucuz değildir.** Çıktının omurgası ve `gold_v1` eval seti
çapa ürün kodlarına bağlıdır; çapa değişirse etiketli set geçersizleşir.

**Gemini ücretsiz katmanı LLM için seçenek değil.** `gemini-3-flash-preview`
günde 20 istek sınırlı; 151 çağrılık ölçüm koşusunun 130'u 429 aldı. Ayrıntı
`config.yaml` → `llm` yorumlarında.

**`scripts/doldur.py`** tek seferlik bir yardımcıdır ve `pandas` ister;
bağımlılık listesinde yoktur.

### Açık soru — sadece sektör bilenler cevaplayabilir

`standart priz` ile `çocuk korumalı priz` fiyat karşılaştırması yapan biri için
**aynı ürün mü, farklı mı?**

Şu an "farklı" varsayılıyor ve gold set de öyle diyor. Ama `FP?` satırlarının
büyük kısmı tam bu ayrıma dayanıyor:

```
3'lü Topraklı Priz 5 Mt.       ->  Üçlü Çocuk Korumalı Topraklı Priz 5m
6'lı UPS Topraklı Priz 3 Mt.   ->  Altılı Çocuk Korumalı Topraklı Priz 3m
```

Cevap "muadil sayılır" ise prompt'taki güven kalibrasyonu maddesi değişir ve
recall birkaç puan artar. Bu cevabı ne kod ne de gold set verebilir.
