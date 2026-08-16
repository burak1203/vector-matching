# Deterministik Lokal Urun Eslestirme Deneyi

Bu prototipte benzerlik **yalnizca** normalize edilmis **URUN ADI** uzerinden hesaplanir:

- map.yaml mapping
- Turkce karakter normalization
- lowercase
- whitespace/teknik format cleanup
- unigram TF-IDF
- cosine similarity

## Kurulum

```bash
python -m pip install -r requirements.txt
```

## Calistirma

```bash
python main.py --ad "A" --threshold 0.60
```

Ornek cok sheetli workbook AD degeri:

```bash
python main.py --ad "depa-seldur-fiyat-listesi::DEPA" --threshold 0.60
```

## Parametreler

- `--ad`: Zorunlu. `AD` kolonundaki kaynak katalog adini secer.
- `--threshold`: 0-1 arasi cosine esik degeri. `similarity >= threshold` olan tum adaylar alinır.

## Onemli Notlar

- TF-IDF yalnizca **unigram** (`ngram_range=(1,1)`).
- Tek vectorizer tum corpus'a bir kez fit edilir.
- Adaylar yeni satirlara degil, ilgili source urunun **ayni satirinda saga dogru** `MATCH_01`, `MATCH_02`, ... kolonlari olarak yazilir.
- Similarity hesabinda urun kodu/fiyat vb. kullanilmaz; sadece normalize edilmis `URUN ADI` kullanilir.

## Cikti

CSV dosyalari su klasore yazilir:

- `data/output/`
- `<AD>_matches_tXXX.csv`: Ana yatay match cikti
- `<AD>_raw_compact_tXXX.csv`: RAW_URUN_ADI odakli, TF-IDF'e gore tekillestirilmis
  ve `ITEM_COUNT` + `COSINE` kolonlu compact cikti (TF-IDF kolonu yok)

Encoding: `utf-8-sig`, ayirici: `;` (Excel TR bolgesel ayarlarda kolonlar dogru acilsin diye).
