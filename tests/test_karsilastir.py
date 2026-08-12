# -*- coding: utf-8 -*-
"""scripts/karsilastir.py ve src/config.env_yukle testleri.

API'YE CIKILMAZ. Giris noktasi sahte saglayicilarla uctan uca surulur.
Odak: --limit'in gercekten sinirlamasi (para harcayan bayrak) ve .env
okumanin kabuk degiskenini ezmemesi.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

PROJE_KOKU = Path(__file__).resolve().parent.parent
if str(PROJE_KOKU) not in sys.path:
    sys.path.insert(0, str(PROJE_KOKU))

from src.config import env_yukle
from tests.sahte import SahteEmbedSaglayici, SahteLlmSaglayici, cevap

# scripts/ paket degil; dosyadan yukleniyor.
_spec = importlib.util.spec_from_file_location(
    "karsilastir", PROJE_KOKU / "scripts" / "karsilastir.py")
assert _spec and _spec.loader
karsilastir = importlib.util.module_from_spec(_spec)
sys.modules["karsilastir"] = karsilastir
_spec.loader.exec_module(karsilastir)


# --------------------------------------------------------------------------
# .env okuma
# --------------------------------------------------------------------------

def test_env_yukle_kabuk_degiskenini_ezmez(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_ANAHTAR", "kabuktan")
    (tmp_path / ".env").write_text(
        "# yorum\nTEST_ANAHTAR=dosyadan\nYENI=\"deger\"\n", encoding="utf-8")

    yuklenen = env_yukle(tmp_path / ".env")

    assert os.environ["TEST_ANAHTAR"] == "kabuktan", "kabuk kazanmali"
    assert os.environ["YENI"] == "deger", "tirnak soyulmali"
    assert yuklenen == ["YENI"]
    monkeypatch.delenv("YENI", raising=False)


def test_env_yoksa_cokmez(tmp_path):
    assert env_yukle(tmp_path / "olmayan.env") == []


def test_env_bozuk_satirlari_atlar(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text(
        "\n\n# yorum\nESITLIKSIZ\nA=1\n", encoding="utf-8")

    yuklenen = env_yukle(tmp_path / ".env")

    assert yuklenen == ["A"]
    monkeypatch.delenv("A", raising=False)


# --------------------------------------------------------------------------
# Giris noktasi
# --------------------------------------------------------------------------

def _liste_yaz(yol: Path, basliklar: list[str], satirlar: list[list]) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.append(basliklar)
    for s in satirlar:
        ws.append(s)
    wb.save(yol)
    return yol


@pytest.fixture
def ortam(tmp_path, monkeypatch):
    """A ve B listesi + sahte saglayicilar hazir bir kosu ortami."""
    a_yolu = _liste_yaz(
        tmp_path / "a.xlsx",
        ["ÜRÜN GRUBU ADI", "ÜRÜN KODU", "ÜRÜN ADI", "2026-1 LİSTE FİYATI"],
        [[f"GRUP", f"A{i}", f"Ürün {i}", 100 + i] for i in range(1, 11)],
    )
    b_yolu = _liste_yaz(
        tmp_path / "b.xlsx",
        ["ÜRÜN GRUBU ADI", "ÜRÜN KODU", "ÜRÜN ADI", "2026-1 LİSTE FİYATI"],
        [["GRUP", f"B{i}", f"Ürün {i}", 90 + i] for i in range(1, 11)],
    )

    llm_saglayici = SahteLlmSaglayici(cevap_ver=lambda s, k: cevap(1, "yuksek"))
    embed_saglayici = SahteEmbedSaglayici()

    gercek_run = karsilastir.run

    def sahte_run(a, b, cfg, **kw):
        kw.setdefault("embed_saglayici", embed_saglayici)
        kw.setdefault("llm_saglayici", llm_saglayici)
        kw.setdefault("embed_cache", _embed_cache(tmp_path))
        kw.setdefault("llm_cache", _llm_cache(tmp_path))
        return gercek_run(a, b, cfg, **kw)

    monkeypatch.setattr(karsilastir, "run", sahte_run)
    return {"a": a_yolu, "b": b_yolu, "out": tmp_path / "cikti.xlsx",
            "llm": llm_saglayici, "tmp": tmp_path}


def _embed_cache(tmp_path):
    from src.embed import Cache
    return Cache(tmp_path / "e.sqlite")


def _llm_cache(tmp_path):
    from src import llm
    return llm.Cache(tmp_path / "l.sqlite")


def _kos(ortam, *ek):
    return karsilastir.main([
        "--a", str(ortam["a"]), "--b", str(ortam["b"]),
        "--out", str(ortam["out"]), *ek,
    ])


def test_varsayilan_limit_50():
    """Tam kosu kazara baslamasin diye varsayilan sinirli olmali."""
    assert karsilastir.VARSAYILAN_LIMIT == 50


def test_limit_a_listesini_kesiyor(ortam, capsys):
    kod = _kos(ortam, "--limit", "3")
    capsys.readouterr()

    assert kod == 0
    assert ortam["llm"].cagri_sayisi == 3, "limit LLM cagrisini sinirlamali"
    ws = load_workbook(ortam["out"]).active
    assert ws.max_row == 4          # 1 baslik + 3 satir


def test_limit_sifir_tam_kosu(ortam, capsys):
    kod = _kos(ortam, "--limit", "0")
    capsys.readouterr()

    assert kod == 0
    assert ortam["llm"].cagri_sayisi == 10, "0 = sinirsiz olmali"


def test_limit_uygulaninca_uyari_basilir(ortam, capsys):
    _kos(ortam, "--limit", "2")
    cikti = capsys.readouterr().out

    assert "LIMIT" in cikti
    assert "--limit 0" in cikti, "tam kosunun nasil yapilacagi yazmali"


def test_tam_kosu_bildirilir(ortam, capsys):
    _kos(ortam, "--limit", "0")
    cikti = capsys.readouterr().out

    assert "TAM KOSU" in cikti


def test_limit_listeden_buyukse_hepsi_islenir(ortam, capsys):
    kod = _kos(ortam, "--limit", "500")
    capsys.readouterr()

    assert kod == 0
    assert ortam["llm"].cagri_sayisi == 10


def test_negatif_limit_reddedilir(ortam):
    with pytest.raises(SystemExit) as hata:
        _kos(ortam, "--limit", "-1")
    assert "negatif" in str(hata.value)


def test_olmayan_b_dosyasi_reddedilir(ortam, tmp_path):
    with pytest.raises(SystemExit) as hata:
        karsilastir.main(["--a", str(ortam["a"]),
                          "--b", str(tmp_path / "yok.csv"),
                          "--out", str(ortam["out"])])
    assert "bulunamadi" in str(hata.value)


def test_ozet_basiliyor(ortam, capsys):
    _kos(ortam, "--limit", "5")
    cikti = capsys.readouterr().out

    for parca in ("OZET", "YESIL", "SARI", "KIRMIZI", "embed", "llm"):
        assert parca in cikti


def test_kodlar_a_listesini_suzuyor(ortam, capsys, tmp_path):
    """Olcum kosusu: gold ile ayni urunleri isle, tam kosu gerekmesin."""
    kod_dosyasi = _liste_yaz(tmp_path / "kodlar.xlsx", ["a_urun_kodu"],
                             [["A2"], ["A5"], ["A7"]])

    _kos(ortam, "--kodlar", str(kod_dosyasi), "--limit", "0")
    capsys.readouterr()

    assert ortam["llm"].cagri_sayisi == 3
    ws = load_workbook(ortam["out"]).active
    kodlar = {ws.cell(r, 2).value for r in range(2, ws.max_row + 1)}
    assert kodlar == {"A2", "A5", "A7"}


def test_kodlar_cikti_bicimini_de_kabul_eder(ortam, capsys, tmp_path):
    """Onceki cikti dosyasi da kod kaynagi olabilsin ('A kod' sutunu)."""
    kod_dosyasi = _liste_yaz(tmp_path / "onceki.xlsx",
                             ["A ürün adı", "A kod"], [["x", "A3"]])

    _kos(ortam, "--kodlar", str(kod_dosyasi), "--limit", "0")
    capsys.readouterr()

    assert ortam["llm"].cagri_sayisi == 1


def test_kodlar_hicbiri_eslesmezse_durur(ortam, tmp_path):
    kod_dosyasi = _liste_yaz(tmp_path / "bos.xlsx", ["a_urun_kodu"], [["YOK"]])

    with pytest.raises(SystemExit) as hata:
        _kos(ortam, "--kodlar", str(kod_dosyasi), "--limit", "0")
    assert "eslesmedi" in str(hata.value)


def test_kodlar_sutunu_yoksa_durur(ortam, tmp_path):
    kod_dosyasi = _liste_yaz(tmp_path / "yanlis.xlsx", ["baska"], [["x"]])

    with pytest.raises(SystemExit) as hata:
        _kos(ortam, "--kodlar", str(kod_dosyasi), "--limit", "0")
    assert "kod sutunu" in str(hata.value)


# --------------------------------------------------------------------------
# --basliklar: yeni bir sirket listesinde ILK calistirilan sey
# --------------------------------------------------------------------------

def test_basliklar_api_ye_cikmaz(ortam, capsys):
    kod = _kos(ortam, "--basliklar")
    capsys.readouterr()

    assert kod == 0
    assert ortam["llm"].cagri_sayisi == 0, "inceleme modu para harcamamali"
    assert not ortam["out"].exists(), "inceleme modu dosya yazmamali"


def test_basliklar_eslemeyi_gosterir(ortam, capsys):
    _kos(ortam, "--basliklar")
    cikti = capsys.readouterr().out

    for alan in ("urun_adi", "urun_kodu", "fiyat"):
        assert alan in cikti
    assert "ÜRÜN ADI" in cikti


def test_basliklar_taninmayan_dosyada_hata_verir(ortam, capsys, tmp_path):
    yabanci = _liste_yaz(tmp_path / "yabanci.xlsx",
                         ["KOLON A", "KOLON B", "KOLON C"], [["x", "y", "z"]])

    kod = karsilastir.main(["--a", str(yabanci), "--b", str(ortam["b"]),
                            "--out", str(ortam["out"]), "--basliklar"])
    cikti = capsys.readouterr().out

    assert kod == 1, "eslesme kurulamadiysa sifir donmemeli"
    assert "config.yaml" in cikti, "cozumun nerede oldugu yazmali"


def test_basliklar_eksik_zorunlu_alani_bildirir(ortam, capsys, tmp_path):
    # Ad ve kod var, FIYAT yok.
    eksik = _liste_yaz(tmp_path / "eksik.xlsx",
                       ["ÜRÜN ADI", "ÜRÜN KODU", "KOLİ ADET"],
                       [["Priz", "K1", 10]])

    kod = karsilastir.main(["--a", str(eksik), "--b", str(ortam["b"]),
                            "--out", str(ortam["out"]), "--basliklar"])
    cikti = capsys.readouterr().out

    assert kod == 1
    assert "EKSIK ZORUNLU ALAN" in cikti and "fiyat" in cikti


def test_iki_xlsx_ile_calisir(ortam, capsys):
    """A ve B'nin ikisi de xlsx olabilir; B'nin csv olma zorunlulugu yok."""
    kod = _kos(ortam, "--limit", "0")
    capsys.readouterr()

    assert kod == 0
    assert str(ortam["a"]).endswith(".xlsx")
    assert str(ortam["b"]).endswith(".xlsx")
    assert load_workbook(ortam["out"]).active.max_row == 11


def test_cikti_dosyasi_yaziliyor(ortam, capsys):
    _kos(ortam, "--limit", "5")
    capsys.readouterr()

    assert ortam["out"].is_file()
    ws = load_workbook(ortam["out"]).active
    assert ws.cell(1, 1).value == "A ürün adı"
    assert ws.max_row == 6


# --------------------------------------------------------------------------
# Sirket modu (capa modeli): sirketler.yaml -> her sirket kendi kosusu,
# kendi dosyasi. Ayni sonucun iki sutuna kopyalanmasi diye bir sey YOK.
# --------------------------------------------------------------------------

def _sirketler_yaml(ortam, *rakipler: tuple[str, str, Path]) -> Path:
    """Capasi ortam A'si olan bir sirketler.yaml kurar."""
    satirlar = [
        "sirketler:",
        "  - kod: ana",
        '    ad: "Ana"',
        f'    dosya: "{ortam["a"].as_posix()}"',
        "    capa: true",
    ]
    for kod, ad, yol in rakipler:
        satirlar += [f"  - kod: {kod}", f'    ad: "{ad}"',
                     f'    dosya: "{yol.as_posix()}"']
    yol = ortam["tmp"] / "sirketler.yaml"
    yol.write_text("\n".join(satirlar) + "\n", encoding="utf-8")
    return yol


@pytest.fixture
def sirket_ortami(ortam, monkeypatch):
    """Iki rakipli capa duzeni; ciktilar tmp/output altina gider."""
    r1 = _liste_yaz(
        ortam["tmp"] / "rakip1.xlsx",
        ["ÜRÜN GRUBU ADI", "ÜRÜN KODU", "ÜRÜN ADI", "2026-1 LİSTE FİYATI"],
        [["GRUP", f"R1-{i}", f"Rakip1 Ürün {i}", 80 + i] for i in range(1, 11)],
    )
    r2 = _liste_yaz(
        ortam["tmp"] / "rakip2.xlsx",
        ["ÜRÜN GRUBU ADI", "ÜRÜN KODU", "ÜRÜN ADI", "2026-1 LİSTE FİYATI"],
        [["GRUP", f"R2-{i}", f"Rakip2 Ürün {i}", 70 + i] for i in range(1, 11)],
    )
    yaml_yolu = _sirketler_yaml(ortam, ("rakip1", "Rakip Bir", r1),
                                ("rakip2", "Rakip İki", r2))
    cikti_dizini = ortam["tmp"] / "output"
    monkeypatch.setattr(karsilastir, "CIKTI_DIZINI", cikti_dizini)
    return {**ortam, "yaml": yaml_yolu, "cikti_dizini": cikti_dizini}


def _sirket_kos(so, *ek):
    return karsilastir.main(["--sirketler", str(so["yaml"]), *ek])


def test_tek_sirket_kosusu_kendi_dosyasina_yazar(sirket_ortami, capsys):
    kod = _sirket_kos(sirket_ortami, "--sirket", "rakip1", "--limit", "0")
    capsys.readouterr()

    assert kod == 0
    assert (sirket_ortami["cikti_dizini"] / "rakip1.xlsx").is_file()
    assert not (sirket_ortami["cikti_dizini"] / "rakip2.xlsx").exists(), \
        "--sirket verilince SADECE o sirket kosulmali"


def test_sirketsiz_cagri_hepsini_sirayla_kosar(sirket_ortami, capsys):
    kod = _sirket_kos(sirket_ortami, "--limit", "0")
    cikti = capsys.readouterr().out

    assert kod == 0
    ws1 = load_workbook(sirket_ortami["cikti_dizini"] / "rakip1.xlsx").active
    ws2 = load_workbook(sirket_ortami["cikti_dizini"] / "rakip2.xlsx").active
    assert ws1.max_row == 11 and ws2.max_row == 11
    # Her sirketin ARKASINDA KENDI kosusu var: B tarafi farkli dosyalar.
    b1 = {ws1.cell(r, 4).value for r in range(2, 12)}
    b2 = {ws2.cell(r, 4).value for r in range(2, 12)}
    assert all("Rakip1" in (ad or "") for ad in b1)
    assert all("Rakip2" in (ad or "") for ad in b2)
    assert "KOSU SONU" in cikti


def test_capa_kendisiyle_karsilastirilmaz(sirket_ortami):
    with pytest.raises(SystemExit) as hata:
        _sirket_kos(sirket_ortami, "--sirket", "ana")
    assert "capa" in str(hata.value)


def test_bilinmeyen_sirket_kodu_reddedilir(sirket_ortami):
    with pytest.raises(SystemExit) as hata:
        _sirket_kos(sirket_ortami, "--sirket", "yok")
    assert "rakip1" in str(hata.value), "taninan kodlar listelenmeli"


def test_coklu_kosuda_out_reddedilir(sirket_ortami):
    """Tek --out'a iki sirket yazilsaydi ikincisi ilkini ezerdi."""
    with pytest.raises(SystemExit) as hata:
        _sirket_kos(sirket_ortami, "--out", "x.xlsx")
    assert "--sirket" in str(hata.value)


def test_out_tek_sirketle_calisir(sirket_ortami, capsys):
    hedef = sirket_ortami["tmp"] / "ozel.xlsx"
    kod = _sirket_kos(sirket_ortami, "--sirket", "rakip1",
                      "--out", str(hedef), "--limit", "3")
    capsys.readouterr()

    assert kod == 0 and hedef.is_file()


def test_eksik_kaynak_dosya_kosudan_ONCE_yakalanir(sirket_ortami, capsys):
    """Ucuncu sirketin dosyasi yoksa ilk iki kosunun parasi harcanmamali."""
    (sirket_ortami["tmp"] / "rakip1.xlsx").unlink()

    with pytest.raises(SystemExit) as hata:
        _sirket_kos(sirket_ortami, "--limit", "0")
    assert "rakip1.xlsx" in str(hata.value)
    assert sirket_ortami["llm"].cagri_sayisi == 0, \
        "dogrulama kosudan once olmali; hicbir API cagrisi yapilmamali"


def test_sirket_modunda_basliklar_api_ye_cikmaz(sirket_ortami, capsys):
    kod = _sirket_kos(sirket_ortami, "--basliklar")
    cikti = capsys.readouterr().out

    assert kod == 0
    assert sirket_ortami["llm"].cagri_sayisi == 0
    assert "Rakip Bir" in cikti and "Rakip İki" in cikti


def test_a_b_bayraklari_sirketler_yamli_devre_disi_birakir(ortam, capsys,
                                                           tmp_path,
                                                           monkeypatch):
    """--a/--b acikca verildiyse kullanici dosyalari kendisi secmis demektir;
    depo kokundeki sirketler.yaml onu ezmemeli."""
    monkeypatch.setattr(karsilastir, "VARSAYILAN_SIRKETLER",
                        tmp_path / "bozuk-olsa-bile-okunmamali.yaml")
    kod = _kos(ortam, "--limit", "2")
    capsys.readouterr()

    assert kod == 0


# --------------------------------------------------------------------------
# Dilimleme: A listesi parcalar halinde islenir, her parcadan sonra ara kayit.
# --------------------------------------------------------------------------

def _dilim_config(tmp_path: Path, dilim: int) -> Path:
    """Depodaki config'i kucuk dilimle kopyalar; testler gercek config'e
    dokunmasin."""
    import yaml as yaml_modulu

    kaynak = yaml_modulu.safe_load(
        (PROJE_KOKU / "config.yaml").read_text(encoding="utf-8"))
    kaynak["kosu"] = {"dilim": dilim}
    yol = tmp_path / "config-dilim.yaml"
    yol.write_text(yaml_modulu.safe_dump(kaynak, allow_unicode=True),
                   encoding="utf-8")
    return yol


def test_dilimleme_sonucu_degistirmez(ortam, capsys, tmp_path):
    """10 urun 3'luk dilimlerle de tek parcayla da ayni 10 satiri vermeli."""
    cfg3 = _dilim_config(tmp_path, 3)
    kod = _kos(ortam, "--limit", "0", "--config", str(cfg3))
    cikti = capsys.readouterr().out

    assert kod == 0
    assert "DILIM" in cikti and "4 parcada" in cikti
    ws = load_workbook(ortam["out"]).active
    assert ws.max_row == 11
    kodlar = [ws.cell(r, 2).value for r in range(2, 12)]
    assert kodlar == [f"A{i}" for i in range(1, 11)], "sira korunmali"


def test_dilim_sifir_dilimlemeyi_kapatir(ortam, capsys, tmp_path):
    cfg0 = _dilim_config(tmp_path, 0)
    kod = _kos(ortam, "--limit", "0", "--config", str(cfg0))
    cikti = capsys.readouterr().out

    assert kod == 0
    assert "DILIM" not in cikti
    assert load_workbook(ortam["out"]).active.max_row == 11


def test_dilim_ortada_olurse_onceki_dilimler_diskte(ortam, capsys, tmp_path,
                                                    monkeypatch):
    """Ara kaydin butun amaci bu: surec olurse elde bir sey kalsin."""
    cfg = _dilim_config(tmp_path, 3)

    # ortam fixture'inin sardigi run'i bir kez daha sar: A7 kodlu urunu
    # tasiyan dilim (3.su) geldiginde "ag koptu" gibi patla.
    sarili_run = karsilastir.run

    def patlayan_run(a, b, cfg_, **kw):
        if any(s.get("urun_kodu") == "A7" for s in a):
            raise RuntimeError("baglanti koptu (test)")
        return sarili_run(a, b, cfg_, **kw)

    monkeypatch.setattr(karsilastir, "run", patlayan_run)
    with pytest.raises(SystemExit) as hata:
        _kos(ortam, "--limit", "0", "--config", str(cfg))
    capsys.readouterr()

    assert "koptu" in str(hata.value)
    assert ortam["out"].is_file(), "onceki dilimlerin ara kaydi diskte olmali"
    ws = load_workbook(ortam["out"]).active
    assert ws.max_row == 7, "2 dilim (6 satir) tamamlanmisti"


def test_dilimler_arasi_cakisma_korumasi(ortam, capsys, tmp_path):
    """Ayni B'yi secen iki FARKLI A urunu ayri dilimlere dusse de en fazla
    biri yesil kalmali. Dilim ici koruma bunu goremez; kosu sonu gecis
    yakalar."""
    cfg = _dilim_config(tmp_path, 1)      # her urun kendi dilimi
    a = _liste_yaz(
        ortam["tmp"] / "cakisan-a.xlsx",
        ["ÜRÜN GRUBU ADI", "ÜRÜN KODU", "ÜRÜN ADI", "2026-1 LİSTE FİYATI"],
        [["G", "A1", "Light Anahtar", 100],
         ["G", "A2", "Işıklı Light Anahtar", 110]],
    )
    b = _liste_yaz(
        ortam["tmp"] / "cakisan-b.xlsx",
        ["ÜRÜN GRUBU ADI", "ÜRÜN KODU", "ÜRÜN ADI", "2026-1 LİSTE FİYATI"],
        [["G", "B1", "Anahtar Light", 105]],
    )
    kod = karsilastir.main([
        "--a", str(a), "--b", str(b), "--out", str(ortam["out"]),
        "--limit", "0", "--config", str(cfg),
    ])
    capsys.readouterr()

    assert kod == 0
    ws = load_workbook(ortam["out"]).active
    guvenler = sorted(str(ws.cell(r, 8).value) for r in (2, 3))
    assert guvenler == ["orta", "yuksek"], \
        "ikisi birden yuksek kalamaz (ayni B'yi sectiler)"
