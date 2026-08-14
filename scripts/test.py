sozlukler = Sozlukler.from_config(cfg["normalizasyon"])

testler = [
    "Işıklı Light Anahtar",
    "Light Anahtar",
    "Zil Anahtarı",
    "Tekli HDMI Konnektör",
    "3x32 A Seyyar Priz",
    "4,8x400 mm. Plastik Kablo Bağı (Beyaz)",
]

for x in testler:
    sonuc = normalize(x, sozlukler)
    print(x, "->", sonuc.metin)