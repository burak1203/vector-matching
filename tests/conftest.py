# -*- coding: utf-8 -*-
"""Test ortak ayarlari."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJE_KOKU = Path(__file__).resolve().parent.parent
if str(PROJE_KOKU) not in sys.path:
    sys.path.insert(0, str(PROJE_KOKU))

VERI_KOKU = PROJE_KOKU / "data" / "raw"

# Gercek fiyat listeleri repoya girmiyor (CLAUDE.md). Varsa entegrasyon testleri
# kosar, yoksa atlanir - testler veri dosyalarina bagimli olmamali.
A_XLSX = VERI_KOKU / "2026-1 FİYAT LİSTESİ (2).xlsx"
B_CSV = VERI_KOKU / "gunsan_2026_2.csv"

gercek_a = pytest.mark.skipif(
    not A_XLSX.is_file(), reason=f"A listesi yok: {A_XLSX}")
gercek_b = pytest.mark.skipif(
    not B_CSV.is_file(), reason=f"B listesi yok: {B_CSV}")


@pytest.fixture
def proje_koku() -> Path:
    return PROJE_KOKU
