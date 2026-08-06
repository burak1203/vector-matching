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
