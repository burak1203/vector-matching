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
2. **Aday çekme** — embedding, cosine, **top-10**. Blocking yok: her A ürünü
   B'nin tamamıyla karşılaştırılır, aday havuzu önceden daraltılmaz.
3. **Fuzzy skor** — top-10 adaya fuzzy skoru eklenir. Bu skor tek başına karar
   vermez; LLM'e giden bağlamın bir parçasıdır.
4. **LLM kararı** — **bir A ürünü + 10 adayın tamamı TEK istekte** gider. Model
   adaylar arasından birini seçer ya da "hiçbiri" der. Aday başına ayrı istek
   atılmaz: 1341 satırlık liste için 13410 değil **1341 çağrı**. Model
   adayları birbiriyle karşılaştırarak seçtiği için bu hem daha ucuz hem daha
   doğru. Sayı/birim uyuşmazlığı, adet sıfatı, seri/renk ayrımı gibi sektörel
   kurallar **kodda yazılmaz** — bu bilgi prompt'a konur, karar modele sorulur.
5. **Sınıflandırma** — LLM kararına göre yeşil / sarı / kırmızı; gerekçe
   LLM'den gelir ve satırda görünür.
6. **İnsan onayı**.

### Bu sürümde OLMAYANLAR (bilinçli karar, kalıcı değil)

- **`attributes.py` iptal.** Sayı/adet/seri çıkarımı ve "veto kuralları" ayrı
  bir modülde kural olarak yazılmıyor. Bu bilgi ham haliyle (ürün adları,
  fiyatlar, skorlar) LLM'e veriliyor, karar orada veriliyor.
- **Blocking yok.** Kademeli filtre yok: fuzzy ve embedding **her satırda**
  çalışır, aday havuzu bloğa göre önceden daraltılmaz.
- **Eşik taraması yok.** Sınıflandırma sabit bir sayısal eşiğe değil LLM
  kararına dayanır; `config.yaml`'daki `esikler` bölümü bu sürümde kullanılmıyor.
- **Alias tablosu yok bu sürümde.**

Bunların hiçbiri "asla eklenmeyecek" demek değil — sadece şu an mimarinin
parçası değiller. Eklenmeleri gerekirse önce bu dosya güncellenir.

### Neden bu mimariye geçildi (ölçülmüş bulgular)

Önceki mimari (blocking + fuzzy `token_set_ratio` + sabit eşik + kural tabanlı
veto) `eval/` altında elle etiketlenmiş 150 ürünlük sette ölçüldü. Üç bulgu bu
geçişi zorunlu kıldı:

- **`token_set_ratio` ile precision=1.0 kısıtı altında yeşil bant kurulamadı**
  (en iyi kesim noktasında precision **0.27**) — fuzzy skoru tek başına
  doğru/yanlış ayrımını taşıyamıyor, skor = 100 olan satırların çoğu yanlış
  eşleşmeydi.
- **Fuzzy top-3 aday üretiminde recall %38.7'de kaldı** (150 üründen 92'sinde
  doğru aday üç adayın hiçbirinde gelmedi) — dar aday listesi ve blocking
  darboğazdı, sonraki hiçbir aşama (skor, eşik, veto) bunu telafi edemiyordu.
- **İki kataloğun isim uzayları örtüşmüyor.** B havuzunda 3771 isimli satır
  sadece 329 benzersiz normalize ada indi; seri adları iki listede ortak bir
  uzay kurmuyor (A: `MULTİMA BEYAZ`, `3800 SERİSİ`; B: `AMBIANCE`, `EQONA
  NOBLE` — kesişim yok), aynı 56 ürün A'nın kendi içinde bile iki farklı seri
  adı altında tekrarlıyor. Sabit kurallarla (veto, eşik) yakalanamayan,
  bağlama duyarlı bir eşleştirme sorunu.

Bu üç bulgu sırasıyla: (a) aday havuzunu daraltan blocking'i kaldırma,
(b) aday sayısını top-5'ten top-10'a çıkarma, (c) sabit kural/eşik yerine
LLM muhakemesi kullanma kararlarını doğurdu.

Fuzzy taban çizgisi ölçüm araçları (`eval/evaluate.py`,
`scripts/etiket_adaylari.py`, ilgili testler) bu bulguları üretti ve görevini
tamamladı; `archive-fuzzy-1` branch'inde duruyor, `main`'den çıkarıldı.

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

### LLM kararı

- Aynı kural embedding'de olduğu gibi: sağlayıcı arkasında ince bir arayüz
  olsun, model/sağlayıcı değişebilsin. API anahtarı yine `.env`'den okunur.
- **İstek birimi = bir A ürünü.** 10 aday tek prompt'ta listelenir, model
  indeks döndürür ya da `null` ("hiçbiri").
- Ucuz/hızlı sınıf model yeter; model adı `config.yaml`'dan gelir, koda gömülmez.
- `temperature 0`, JSON dışında çıktı yasak. Dönüş şeması:
  `{"secim": int|null, "guven": "yuksek|orta|dusuk", "gerekce": str}`
- **Cache zorunlu**, embedding'deki gibi: anahtar
  `sha256(PROMPT_SURUMU + model + a_urun + aday_listesi)`. `PROMPT_SURUMU`
  kodda sabit durur; prompt değişince cache kendiliğinden düşer.
- Her karar **gerekçesiyle** gelir; gerekçesiz "eşleşir/eşleşmez" kabul
  edilmez — `export.py` gerekçe sütununu boş bırakamaz.
- "Hiçbiri" beklenen ve sık bir cevaptır. İki katalog büyük ölçüde örtüşmüyor
  (bkz. ölçülmüş bulgular); prompt zorlama eşleştirmeyi açıkça yasaklar.
- Maliyet ve model/prompt seçimi henüz ölçülmedi; "Ölçüm protokolü"
  bölümünün kapsamına girer, sayı olmadan karara bağlanmaz.

### Çok şirket: çapa modeli

İkiden fazla şirket **çapa modeliyle** karşılaştırılır: `sirketler.yaml`'da
tam olarak bir şirket `capa: true` olur, diğerleri çapaya karşı **ayrı ayrı**
koşulur. Tüm ikili karşılaştırma yok (N şirket = N-1 koşu, N·(N-1)/2 değil).

- Her şirketin **kendi koşusu, kendi çıktı dosyası** vardır
  (`data/output/<kod>.xlsx`). Bir şirketin sonucu başka şirketin sütununa
  kopyalanmaz; "A≈B ve B≈C ise A≈C" çıkarımı yapılmaz.
- `scripts/birlestir.py` şirket çıktılarını çapa ürününe göre tek geniş
  tabloda birleştirir (`data/output/karsilastirma.xlsx`). **Eşleştirme
  yapmaz**, sadece birleştirir.
- Çapa değiştirmek ucuz değildir: çıktının omurgası ve `gold_v1` eval seti
  çapa ürün kodlarına bağlıdır.
- Şirkete özel sütun başlıkları `sirketler.yaml` → `kolonlar` ile verilir;
  `config.yaml`'daki genel eşanlamlı listesini o şirket ve o alan için **ezer**.

### Dilimleme (ölçek)

A listesi `config.yaml` → `kosu.dilim` (varsayılan 500) boyutunda parçalar
halinde işlenir: her dilim için embed → cosine → aday → LLM → **ara kayıt**,
sonra sonraki dilim. Sebep: 10 bin ürünlük listede tek cosine matrisi RAM'i
şişirir ve süreç ortada ölürse hiçbir şey yazılmamış olur. Dilimleme sonucu
değiştirmez — adaylar her zaman B havuzunun tamamından çekilir; çakışma
koruması koşu sonunda tüm satırlar üzerinde bir kez daha çalışır.

### Alias tablosu — bu sürümde yok, hedef değişmedi

Kalıcı `alias → kanonik ürün` tablosu **bu sürümde yok** (bkz. "Bu sürümde
OLMAYANLAR"). Ama nihai hedef değişmedi: onaylanan her eşleşme kalıcı bir
tabloya yazılıp sonraki dönemde modele hiç gitmemeli. **İkinci çalıştırmada
iş yükü belirgin şekilde düşmüyorsa mimari yanlış kurulmuştur.** Satılabilir
olan kısım algoritma değil, biriken bu sözlüktür — eklenmesi zaman meselesi.

## Dizin yapısı

```
.
├── CLAUDE.md
├── requirements.in        # çalışma zamanı; .txt buradan üretilir
├── requirements-dev.in    # pdfplumber, pytest (src/ bunlara bağımlı değil)
├── .env.example
├── config.yaml            # sütun eşlemeleri, sözlükler, embedding/LLM model adı
├── sirketler.yaml         # şirket tanımları + çapa seçimi (çapa modeli)
├── data/
│   ├── raw/               # gelen xlsx/pdf/csv'ler (repoya girmez)
│   ├── labeled/           # elle etiketli eval seti (repoda)
│   ├── cache/             # embedding + LLM cache (sqlite)
│   └── output/            # şirket başına çıktı + birleşik tablo (repoya girmez)
├── scripts/               # src/ bunları import etmez
│   ├── pdf_to_csv.py      # B şirketi PDF fiyat listesi → csv (tek seferlik)
│   ├── karsilastir.py     # GİRİŞ NOKTASI: şirket(ler)i çapaya karşı koş → xlsx
│   └── birlestir.py       # şirket çıktılarını tek geniş tabloda birleştir
├── tests/
│   └── sahte.py           # sahte embed/LLM sağlayıcıları; test API'ye çıkmaz
├── src/
│   ├── config.py          # config.yaml + .env okuma
│   ├── sirketler.py       # sirketler.yaml okuma + çapa doğrulama
│   ├── io_excel.py        # okuma (xlsx+csv) + kolon eşleme + fiyat tespiti
│   ├── normalize.py
│   ├── embed.py           # embedding API + cache + batch
│   ├── fuzzy.py           # score(a, b) -> float   (token_sort_ratio)
│   ├── llm.py             # A ürünü + adaylar -> seçim + güven + gerekçe
│   ├── pipeline.py        # orkestrasyon: embed -> fuzzy -> LLM -> sınıflandırma
│   └── export.py          # renklendirilmiş xlsx çıktısı
├── app/
│   └── streamlit_app.py   # henüz yazılmadı
└── eval/                  # bu sürümde boş; fuzzy taban çizgisi araçları
                            # archive-fuzzy-1 branch'inde
```

`attributes.py`, `blocking.py`, `aliases.py` bu sürümde yok (bkz. "Bu sürümde
OLMAYANLAR").

### Çalıştırma

```
venv\Scripts\python scripts/karsilastir.py                    # ilk 50 A ürünü
venv\Scripts\python scripts/karsilastir.py --sirket gunsan    # tek şirket
venv\Scripts\python scripts/karsilastir.py --limit 0          # TAM KOŞU
venv\Scripts\python scripts/birlestir.py                      # birleşik tablo
```

`--sirket` verilmezse çapa dışındaki **bütün** şirketler sırayla koşulur;
her biri kendi dosyasına yazar.

`--limit` varsayılanı 50'dir ve bilinçlidir: her A ürünü bir LLM çağrısıdır,
tam liste 1341 çağrı eder. Önce küçük bir örnekte çıktı gözle kontrol edilir;
tam koşu **açıkça** istenmelidir.

## Çıktı

`export.py` renklendirilmiş `.xlsx` üretir:

- **Yeşil**: LLM yüksek güvenle eşleşti dedi, "Tüm Yeşilleri Onayla" ile toplu geçilir.
- **Sarı**: LLM şüpheli/emin değil dedi, tek tek bakılır.
- **Kırmızı**: LLM eşleşme yok dedi. Gerekçe sütununda LLM'in verdiği sebep yazar.

Her satırda: iki tarafın ürün adı, kodları, fiyatları, skorlar (fuzzy/vektör ayrı ayrı),
LLM gerekçesi, ve kullanıcının dolduracağı **KARAR** sütunu. Doldurulmuş dosya geri
yüklenir; alias tablosu eklenene kadar bu geri yükleme sadece kayıt amaçlıdır.

## Kod konvansiyonları

- Python 3.11+, `pandas`, `numpy`, `rapidfuzz`, `openpyxl`, `streamlit`.
  (`thefuzz` yerine `rapidfuzz` — aynı API, çok daha hızlı, lisansı temiz.)
- Type hint kullan. Ağır sınıf hiyerarşisi kurma; saf fonksiyon + dataclass yeterli.
- Eşleştirme mantığı Streamlit'ten tamamen bağımsız olsun; `src/` arayüzü import etmez.
- Hata yutma yok. Bozuk satır düşürülmez, gerekçesiyle raporlanır.
- Yorum satırları Türkçe.

## Ölçüm protokolü

Bir iyileştirme "işe yaradı" denmeden önce ölçülür — ideoloji değil, sayı karar
verir. Bu ilke değişmedi; `eval/` bu sürümde boş çünkü fuzzy taban çizgisi
ölçümü görevini tamamladı (yukarıdaki "Neden bu mimariye geçildi"). LLM
kararının kalitesi ölçülmeye başlandığında `eval/` yeniden doldurulur: elle
etiketlenmiş sette LLM kararı insan kararıyla karşılaştırılır, LLM maliyeti
(token/istek) ve gecikmesi de ayrıca raporlanır.

## İş bölümü

- Fuzzy matching tarafı ayrı geliştiriliyor (hazır kod var, deneyim var).
- Vektör/semantik taraf ve orkestrasyon bu repoda.
- İki tarafın arayüzü net olsun: fuzzy modülü `(a, b) -> float` sözleşmesiyle takılıp
  çıkarılabilir olmalı.