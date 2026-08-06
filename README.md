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

## Nasıl çalışır

```
A listesi (xlsx)  ─┐
                   ├─→ normalizasyon → embedding → cosine top-10 → fuzzy skor
B listesi (csv)   ─┘                                                    │
                                                                        ▼
              renkli xlsx  ←──  sınıflandırma  ←──  LLM kararı (tek istek)
```

**LLM'e istek birimi bir A ürünüdür.** 10 adayın tamamı tek prompt'ta gider,
model birini seçer ya da "hiçbiri" der. Aday başına ayrı istek atılmaz:
1341 satırlık liste için 13410 değil **1341 çağrı**.

Sayı/birim uyuşmazlığı, adet sıfatı, montaj tipi gibi sektörel kurallar
**kodda yazılmaz** — prompt'a konur, karar modele sorulur. Kodda sadece iki
deterministik koruma vardır (aşağıda).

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

Geliştirme (test + PDF dönüştürme) için ek olarak, test veya pdf dönüştürülme yapılmayacaksa yapmaya gerek yok:

```
venv\Scripts\python -m pip install -r requirements-dev.txt
```

---

## İki Excel'i karşılaştırma

**Excel'leri birleştirmiyorsunuz.** Araç iki ayrı dosya alır, tek karşılaştırma
tablosu üretir. Elle birleştirme ya da ara adım yok.

İki taraf da `.xlsx`, `.xlsm` veya `.csv` olabilir — B'nin csv olma zorunluluğu
yoktur.

### 1. Dosyaları koyun

```
data/raw/firma1.xlsx
data/raw/firma2.xlsx
```

`data/raw/` gitignore'dadır; ham fiyat listeleri repoya girmez.

Liste PDF olarak geldiyse önce çevirin:
`venv\Scripts\python scripts/pdf_to_csv.py` (tek seferlik, `pdfplumber` ister).

### 2. Sütunları tanıtın — asıl iş burası

Kod sütunları başlık adından tanır ve adlar şirketten şirkete değişir. Önce
**hiç para harcamadan** ne tanıdığına bakın:

```
venv\Scripts\python scripts/karsilastir.py ^
    --a "data/raw/firma1.xlsx" --b "data/raw/firma2.xlsx" --basliklar
```

`--basliklar` dosyaları okumaz, API'ye çıkmaz, çıktı yazmaz. Sadece eşlemeyi
gösterir:

```
--- A: firma1.xlsx
    baslik satiri: 1   (3 sutun eslesti)
      fiyat            <- 'SATIS FIYATI' *
      urun_adi         <- 'MALZEME ADI' *
      urun_kodu        <- 'STOK KODU' *
    (kullanilmayan sutun: 'BIRIM')
```

Tanımadığı bir başlık varsa açıkça söyler:

```
    EKSIK ZORUNLU ALAN: urun_adi
    Eslesmeyen basliklar: 'Ürün Tanımı'
    Cozum: config.yaml -> kolonlar.esanlamlilar altinda ilgili
    alanin listesine bu dosyadaki basligi ekleyin.
```

O zaman `config.yaml`'a ekleyip tekrar çalıştırın:

```yaml
kolonlar:
  esanlamlilar:
    urun_adi: ["ÜRÜN ADI", "malzeme adı", "ürün tanımı"]   # <- yeni başlık
```

**Üç alan yeterlidir:** `urun_adi`, `urun_kodu`, `fiyat`. Barkod, koli adedi
gibi sütunlar gerekmez. Eşleştirme büyük/küçük harf ve Türkçe karakter farkını
umursamaz (`Ürün Tanımı` ile `ÜRÜN TANIMI` aynıdır).

İkisi de hazır olunca komut bunu söyler ve sonraki adımı yazar.

### 3. Küçük koşun, gözle bakın

```
venv\Scripts\python scripts/karsilastir.py ^
    --a "data/raw/firma1.xlsx" --b "data/raw/firma2.xlsx" --limit 50
```

### 4. Tam koşun

```
venv\Scripts\python scripts/karsilastir.py ^
    --a "data/raw/firma1.xlsx" --b "data/raw/firma2.xlsx" --limit 0 ^
    --out "data/firma1-firma2.xlsx"
```

### Hangisi A olmalı

**Ürün sayısı fazla olan A olsun.** Kod her A ürünü için B'de karşılık arar;
A'da olmayan bir ürün çıktıda hiç görünmez. Geniş katalog A tarafına konur.

### Parametre verilmezse

`--a` verilmezse `data/raw/` içindeki **tek** xlsx alınır, `--b` verilmezse
`data/raw/gunsan_2026_2.csv` denenir. Klasörde birden fazla xlsx varsa kod
hangisinin A hangisinin B olduğunu bilemez ve durur:

```
data/raw icinde tam olarak 1 xlsx bekleniyordu, 2 bulundu:
    firma1.xlsx
    firma2.xlsx
  Hangisinin A hangisinin B oldugunu kod bilemez; ikisini de
  acikca verin:  --a "..." --b "..."
```

İki yeni dosyayla çalışırken **her zaman `--a` ve `--b` verin.**

---

## Çalıştırma

```
venv\Scripts\python scripts/karsilastir.py             # ilk 50 A ürünü
venv\Scripts\python scripts/karsilastir.py --limit 200
venv\Scripts\python scripts/karsilastir.py --limit 0   # TAM KOŞU
```

**`--limit` varsayılanı 50'dir ve bilinçlidir.** Her A ürünü bir LLM çağrısı
demek; yanlış bir prompt ya da yanlış model adıyla başlatılan tam koşu hem para
hem zaman yakar. Önce küçük bir örnekte çıktı gözle kontrol edilir, sonra
`--limit 0` yazılır. Tam koşu **açıkça** istenmelidir.

| Bayrak | Ne yapar |
|---|---|
| `--a` | A listesi (xlsx/xlsm/csv). Verilmezse `data/raw/` içindeki tek xlsx |
| `--b` | B listesi (xlsx/xlsm/csv). Varsayılan `data/raw/gunsan_2026_2.csv` |
| `--out` | Çıktı xlsx (varsayılan `data/eslestirme.xlsx`) |
| `--limit N` | İlk N A ürünü. `0` = tamamı |
| `--basliklar` | Sadece sütun eşlemesini göster ve çık. API'ye çıkmaz |
| `--kodlar` | Sadece bu dosyadaki A ürün kodları (ölçüm koşusu için) |
| `--config` | `config.yaml` yolu |

Model adı, sağlayıcı ve aday sayısı `config.yaml`'dadır, koda gömülü değil.

### Cache

Embedding ve LLM kararları sqlite'ta saklanır (`data/cache/`). **İkinci
çalıştırmada API çağrısı neredeyse sıfırdır.** Prompt değişince `PROMPT_SURUMU`
sabiti artırılır ve LLM cache'i kendiliğinden düşer.

---

## Çıktı

`data/eslestirme.xlsx` — 15 sütun, satır bazında renklendirilmiş:

| Renk | Anlamı | Ne yapılır |
|---|---|---|
| 🟩 **Yeşil** | LLM yüksek güvenle eşleşti dedi | "Tüm Yeşilleri Onayla" ile toplu geçilir |
| 🟨 **Sarı** | Orta güven ya da bir koruma tetiklendi | Tek tek bakılır |
| 🟥 **Kırmızı** | Eşleşme yok, düşük güven, ya da çağrı başarısız | Gerekçe sütununda sebep yazar |

Sütunlar:

```
A ürün adı | A kod | A fiyat | B ürün adı | B kod | B fiyat | fiyat farkı %
| güven | gerekçe | fuzzy | cosine | aday 1 | aday 2 | aday 3 | KARAR
```

- **gerekçe** hiçbir satırda boş kalmaz — gerekçesiz karar kabul edilmez.
- **aday 1-3** yeşil olmayan satırlarda LLM'in gördüğü ilk 3 adayı gösterir
  (`ürün adı | fiyat`). Kullanıcı kırmızı/sarı satırı elle düzeltirken
  düzeltecek bir şey görsün diye. Yeşilde boş bırakılır.
- **KARAR** açılır liste: `ONAY / RED / EMİN DEĞİLİM`. Yeşil satırda bile boş
  gelir — sessizce onaylanmış hiçbir satır yoktur.

### Deterministik korumalar

LLM'e sorulmayan, kodda duran iki kural:

**Fiyat oranı** — İki tarafın fiyat oranı `korumalar.fiyat_orani_max` katını
(varsayılan 3) aşıyorsa `yuksek` güven `orta`ya çekilir, gerekçeye
`[fiyat oranı X.X kat]` eklenir. Aparat/parça ile komple ürünü ayıran en ucuz
sinyal budur: `F Konnektör` (35 TL) ile `Tekli Uydu Prizi F Konnektörlü`
(378 TL) isim olarak çok benzer, fiyat olarak benzemez.

**Çakışma** — Farklı adlardaki iki A ürünü aynı B ürününü yüksek güvenle
seçtiyse ikisi birden doğru olamaz; sadece cosine'i en yüksek olan yeşil kalır.
*Aynı adlı* A ürünleri (aynı ürünün farklı renk/seri grupları) çakışma
sayılmaz — B havuzu normalize ada göre tekilleştirildiği için çok-A → tek-B bu
veride normaldir.

---

## Ölçüm

`data/labeled/gold_v1.xlsx` — elle etiketlenmiş 150 A ürünü (dondurulmuş).

Prompt ya da bir kural değiştiğinde iki komutla ölçülür:

```
venv\Scripts\python scripts/karsilastir.py --kodlar data/labeled/gold_v1.xlsx ^
    --limit 0 --out data/eslestirme-gold.xlsx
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

---

## Dizin yapısı

```
├── CLAUDE.md              # projenin sözleşmesi: kararlar ve gerekçeleri
├── config.yaml            # sütun eşlemeleri, sözlükler, model adları, korumalar
├── .env.example           # API anahtarı şablonu
├── data/
│   ├── raw/               # gelen xlsx/pdf/csv (repoya girmez)
│   ├── labeled/           # elle etiketli eval seti (repoda)
│   └── cache/             # embedding + LLM cache (repoya girmez)
├── src/
│   ├── config.py          # config.yaml + .env okuma
│   ├── io_excel.py        # xlsx/csv okuma + kolon eşleme + fiyat tespiti
│   ├── normalize.py       # Türkçe normalizasyon + kısaltma/typo sözlükleri
│   ├── embed.py           # embedding API + cache + batch + retry
│   ├── fuzzy.py           # score(a, b) -> float  (token_sort_ratio)
│   ├── llm.py             # A ürünü + adaylar -> seçim + güven + gerekçe
│   ├── pipeline.py        # orkestrasyon + korumalar + sınıflandırma
│   └── export.py          # renklendirilmiş xlsx
├── scripts/
│   ├── karsilastir.py     # GİRİŞ NOKTASI
│   └── pdf_to_csv.py      # B şirketi PDF fiyat listesi -> csv (tek seferlik)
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

276 test, hiçbiri API'ye çıkmaz — `tests/sahte.py` içindeki sahte sağlayıcılar
kullanılır. Yeni bir test yazarken de ağa çıkmayın.

Kod konvansiyonları [CLAUDE.md](CLAUDE.md) "Kod konvansiyonları" bölümünde.
Özetle: type hint, saf fonksiyon + dataclass, hata yutma yok, yorumlar Türkçe.

---

## Bilinen sınırlar

**Gold setinin kör noktası.** Etiketleyen kişi her A ürünü için sadece fuzzy'nin
ürettiği 3 adayı gördü, B'nin tamamını taramadı. Bu yüzden `FP?` satırları
(gold'un hiç görmediği çiftler) **gerçekte doğru olabilir** — bu set onları
doğrulayamaz. Ölçülen recall gerçek recall'un alt sınırıdır.

**Renk/seri varyantı çözülmüyor.** B havuzu normalize ada göre tekilleştiriliyor
(3771 isimli satır → 329 benzersiz ad). "A ürünü B'nin hangi renk varyantına
karşılık geliyor" sorusu bu sürümde cevaplanmıyor; satırda temsilci görünür.
Elenen varyant sayısı özette raporlanır.

**Alias tablosu yok.** Onaylanan eşleşmeler henüz kalıcı bir tabloya
yazılmıyor, yani ikinci çalıştırmada iş yükü düşmüyor. Nihai hedef bu
(bkz. CLAUDE.md); eklenmesi zaman meselesi.

**`scripts/doldur.py`** tek seferlik bir yardımcıdır ve `pandas` ister; bağımlılık
listesinde yoktur.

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
