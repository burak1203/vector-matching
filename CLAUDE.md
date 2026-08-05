# CLAUDE.md

Bu dosya projenin sözleşmesidir. Buradaki kararlar tartışmaya açık değil; değişecekse
kod yazılmadan önce bu dosya güncellenir.

## Proje

Farklı şirketlerin fiyat listelerindeki **aynı fiziksel ürünü** eşleştiren karar destek
aracı. Klasik record linkage / entity resolution problemi.

Örnek problem: A şirketi `LIGHT ANAHTAR` yazmış, B şirketi `IŞIKLI LIGHT ANAHTAR` yazmış.
Aynı ürün. Ama `CAT 6 PATCH KABLO 15 MT` ile `CAT 6 PATCH KABLO 20 MT` aynı ürün **değil**,
buna rağmen isimleri çok daha benzer. Projenin bütün zorluğu bu asimetride.

### Bu araç ne DEĞİL

Tam otomatik eşleştirici değil. Çıktı her zaman insan onayına gider. "Tüm işi yapar,
sen arkana yat" iddiası edilmez — hangi kirli verinin geleceği belli değil. Kod ve arayüz
bu duruşu bozacak şekilde yazılmaz (sessizce otomatik birleştirme yok, insana
gösterilmeyen karar yok).

### Hedef kullanıcı

Windows kullanan, sistem yönetiminden anlamayan, günün çoğunu Excel'de geçiren kişiler.
Kurulum gerektiren, terminal isteyen, servis ayağa kaldırtan hiçbir çözüm kabul edilmez.
Teslim formatı Excel'dir; Streamlit geliştirici/iç kullanım içindir.

## Veri

Kaynak: fiyat listesi `.xlsx`. Sütunlar:

```
ÜRÜN GRUBU ADI ; ÜRETİM KODU ; ÜRÜN KODU ; ADET BARKODU ; POŞET BARKODU ;
KUTU BARKODU ; KOLİ BARKODU ; ÜRÜN ADI ; POŞET ADET ; KUTU ADET ; KOLİ ADET ;
<YIL>-<DÖNEM> LİSTE FİYATI
```

Notlar:
- Sütun adları ve sayısı şirketten şirkete değişir. Sabit isimle sütun okuma yapma;
  bir kolon-eşleme katmanı olsun.
- Boş hücre normaldir, hata değildir.
- Fiyat sütununun adı dönemle değişir (`2026-1 LİSTE FİYATI`). Regex ile bul.
- Barkodlar şirket içi GS1 prefix'i taşır, farklı şirketler arasında eşleşmez.
  Yine de aynı üreticinin kodu iki listede de varsa **önce ona bak** — bedava ve kesin.

## Pipeline

Sıra bu. Aşamaların rolleri farklıdır, skorları toplayıp ortalama alınmaz.

1. **Normalizasyon** — deterministik, her şeyden önce.
2. **Blocking** — aşağıdaki anahtara göre blokla, sadece aynı blok içinde ürün
   karşılaştır. Çapraz tüm-tüm karşılaştırma yasak.
3. **Alias lookup** — kalıcı `alias → kanonik ürün` tablosuna bak. Bulunan satır
   modele hiç gitmez.
4. **Aday çekme (recall)** — embedding, blok içinden top-5.
5. **Sıralama (precision)** — adaylara fuzzy (`token_set_ratio`).
6. **Veto** — aşağıdaki nitelik kuralları. Skor ne olursa olsun kesip atar.
7. **Sınıflandırma** — yeşil / sarı / kırmızı.
8. **İnsan onayı** → onaylanan her eşleşme alias tablosuna yazılır.

### Normalizasyon (zorunlu)

Python'un `.lower()`'ı Türkçe'de bozuktur: `"İ".lower()` iki kod noktası döner
(`i` + U+0307), `"IŞIK".lower()` → `işik` (doğrusu `ışık` olurdu). Elle map şart:

```python
import re, unicodedata
TR = str.maketrans("ıİşŞğĞüÜöÖçÇ", "iIsSgGuUoOcC")

def norm(s: str) -> str:
    s = str(s).translate(TR).lower()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())
```

Hem fuzzy hem embedding **normalize edilmiş** metinle çalışır. "Embedding zaten
ışıklı/isikli farkını yutar" varsayımına güvenilmez.

### Blocking anahtarı

Blocking anahtarı **seri adı değildir**. Anahtar, her iki taraftan da çıkarılan
**(işlev, renk)** çiftidir. Seri adı eşleştirmeye girmez, satırda yalnızca bilgi
olarak taşınır ve insana gösterilir.

Gerekçe — seri adları iki listede ortak bir uzay oluşturmuyor:

- A'da seri, grup adında ve üretim kodunda: `MULTİMA BEYAZ`, `ARAS METALİK MOCHA`,
  `3800 SERİSİ`. B'de sayfa etiketinde: `AMBIANCE`, `AMAZON`, `NEMLİYER`, `EQONA NOBLE`.
  Kesişim yok. `3800 SERİSİ` şirket içi bir numaradır; karşılığı hiçbir listede yok.
- Aynı seri iki listede farklı adlandırılıyor, hatta A'nın kendi içinde bile aynı
  ürün seti iki seri adı altında tekrarlıyor (`ARAS BEYAZ` ile `MULTİMA BEYAZ`
  aynı 56 ürün adını taşıyor). Seriye göre bloklamak bu ikisini birbirinden
  ayırır — oysa karşı taraftaki tek bir beyaz seriyle ikisi de eşleşmeli.
- Renk seriden ayrı bir eksen. A'da 580 satırda grup adında, 357 satırda ürün
  adının içinde, 404 satırda hiç yok. B'de ürün adında neredeyse hiç yok; referans
  numarasındaki renk kodundan (`XX`) geliyor.

**İşlev** = ürün adından seri, renk ve nitelik sıfatları ayrıldıktan sonra kalan
çekirdek (`anahtar`, `komütatör`, `vavien`, `topraklı priz`, `tekli çerçeve`).
**Renk** = addan ve gruptan/koddan çıkarılıp tek alanda birleştirilen değer.

İki taraftan biri rengi belirtmiyorsa bu **çelişki değil eksik bilgidir**; blok
dışı bırakmaz, sarıya çeker (bkz. veto kuralları).

Blocking'in çıktısı yine insana onaylatılır; ama onaylanan şey seri eşlemesi
değil, (işlev, renk) bloklarının kapsamıdır.

### Veto kuralları (skoru ezer)

Embedding semantik yakınlık ölçer, kimlik değil. Ayrımı yapan şey tam da onun
önemsizleştirdiği şeydir:

- **Sayı + birim**: iki taraftan çıkarılan sayı kümesi farklıysa → eşleşme yok.
  (`15 mt` ≠ `20 mt`, `16 a` ≠ `20 a`, `2x1.5` ≠ `3x1.5`)
- **Adet sıfatı**: tekli/ikili/üçlü/dörtlü/beşli → 1/2/3/4/5'e çevrilir, farklıysa → eşleşme yok.
- **Seri + renk** (`MULTİMA BEYAZ`) ayrı alan olarak taşınır, isim metnine karıştırılmaz.

Veto tetiklendiğinde satır sessizce silinmez; "veto: sayı uyuşmazlığı" gerekçesiyle
kırmızıya düşer.

### Eşikler

`%90 / %70` gibi sayılar **uydurulmaz**. `data/labeled/` içindeki elle etiketlenmiş
sette precision/recall ölçülüp oradan seçilir. Eşikler config'de durur, koda gömülmez.

## Mimari kararlar

### Şu an YAPILMAYACAKLAR

- pgvector / PostgreSQL yok. Birkaç bin satır için `numpy` yeter:
  `sims = emb_b @ emb_a.T` (ikisi de normalize ise cosine). Milisaniye sürer.
- FastAPI / servis katmanı yok. Çok kiracılı SaaS'a dönerse konuşulur.
- Docker yok, kuyruk yok, ORM yok.
- Yerel embedding modeli yok. Kullanıcının donanımına yük bindirmiyoruz.

Gereksiz altyapı önerme. Bir bileşen ekleniyorsa gerekçesi ölçülmüş bir darboğaz olmalı.

### Embedding

- API üzerinden: `text-embedding-3-small` (varsayılan) veya Gemini embedding.
  Sağlayıcı arkasında ince bir arayüz olsun, değiştirilebilsin.
- **Cache zorunlu**: `sha256(norm(ad)) → vektör`, sqlite'ta. Aynı metin ikinci kez
  embed edilmez. İkinci çalıştırmada API çağrısı sayısı neredeyse sıfır olmalı.
- Batch halinde çağır, tek tek değil. Rate limit ve hata durumunda retry + backoff.
- API anahtarı `.env`'den okunur, koda veya repoya asla yazılmaz.

### Alias tablosu — ürünün asıl değeri

Onaylanan her eşleşme kalıcı `alias → kanonik ürün` tablosuna yazılır. Sonraki dönem
listesi geldiğinde çoğu satır bu tablodan eşleşir, insan sadece yeni ürünlere bakar.
**İkinci çalıştırmada iş yükü belirgin şekilde düşmüyorsa mimari yanlış kurulmuştur.**
Satılabilir olan kısım algoritma değil, biriken bu sözlüktür.

## Dizin yapısı

```
.
├── CLAUDE.md
├── requirements.in        # çalışma zamanı; .txt buradan üretilir
├── requirements-dev.in    # pdfplumber, pytest (src/ bunlara bağımlı değil)
├── .env.example
├── config.yaml            # eşikler, model adı, sütun eşlemeleri, sözlükler
├── data/
│   ├── raw/               # gelen xlsx/pdf/csv'ler (repoya girmez)
│   ├── labeled/           # elle etiketli eval seti
│   └── cache/             # embedding cache + alias db (sqlite)
├── scripts/               # tek seferlik dönüştürmeler; src/ bunları import etmez
│   └── pdf_to_csv.py      # B şirketi PDF fiyat listesi → csv
├── tests/
├── src/
│   ├── config.py          # config.yaml okuma (birden fazla modül kullanıyor)
│   ├── io_excel.py        # okuma (xlsx+csv) + kolon eşleme + fiyat tespiti
│   ├── normalize.py
│   ├── attributes.py      # sayı/adet/seri çıkarımı + veto
│   ├── blocking.py        # ürün grubu eşleme
│   ├── embed.py           # API + cache + batch
│   ├── fuzzy.py
│   ├── aliases.py         # kalıcı alias tablosu
│   ├── pipeline.py        # orkestrasyon + sınıflandırma
│   └── export.py          # renklendirilmiş xlsx çıktısı
├── app/
│   └── streamlit_app.py
└── eval/
    └── evaluate.py        # precision/recall, eşik seçimi
```

## Çıktı

`export.py` renklendirilmiş `.xlsx` üretir:

- **Yeşil**: yüksek güven, "Tüm Yeşilleri Onayla" ile toplu geçilir.
- **Sarı**: şüpheli, tek tek bakılır.
- **Kırmızı**: eşleşme yok veya veto yedi. Gerekçe sütununda sebep yazar.

Her satırda: iki tarafın ürün adı, kodları, fiyatları, skorlar (fuzzy/vektör ayrı ayrı),
gerekçe, ve kullanıcının dolduracağı **KARAR** sütunu. Doldurulmuş dosya geri yüklenip
alias tablosuna işlenir.

## Kod konvansiyonları

- Python 3.11+, `pandas`, `numpy`, `rapidfuzz`, `openpyxl`, `streamlit`.
  (`thefuzz` yerine `rapidfuzz` — aynı API, çok daha hızlı, lisansı temiz.)
- Type hint kullan. Ağır sınıf hiyerarşisi kurma; saf fonksiyon + dataclass yeterli.
- Eşleştirme mantığı Streamlit'ten tamamen bağımsız olsun; `src/` arayüzü import etmez.
- Hata yutma yok. Bozuk satır düşürülmez, gerekçesiyle raporlanır.
- Yorum satırları Türkçe.

## Ölçüm protokolü

Bir iyileştirme "işe yaradı" denmeden önce `eval/evaluate.py` üzerinde ölçülür.
Referans koşular: sadece fuzzy / sadece embedding / hibrit. Embedding'in getirdiği
kazanç ölçülemiyorsa pipeline'dan çıkarılır — ideoloji değil, sayı karar verir.

## İş bölümü

- Fuzzy matching tarafı ayrı geliştiriliyor (hazır kod var, deneyim var).
- Vektör/semantik taraf ve orkestrasyon bu repoda.
- İki tarafın arayüzü net olsun: fuzzy modülü `(a, b) -> float` sözleşmesiyle takılıp
  çıkarılabilir olmalı.