import argparse
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from text_normalizer import load_mapping, normalize_product_name, normalize_turkish_text


SUPPORTED_EXTENSIONS = {".xlsx", ".xlsm", ".xls", ".csv"}


def _log(tag: str, message: str) -> None:
    print(f"[{tag}] {message}")


def _round_cosine(value: float) -> float:
    return round(float(value), 2)


def _normalize_header_name(header: str) -> str:
    value = normalize_turkish_text(str(header or ""))
    value = re.sub(r"\s+", " ", value).strip()
    return value


def _resolve_required_columns(columns: Sequence[str]) -> Optional[Tuple[str, str]]:
    normalized_to_original: Dict[str, str] = {}
    for original in columns:
        normalized = _normalize_header_name(original)
        normalized_to_original[normalized] = original

    product_code_aliases = {"urun kodu", "urunkodu"}
    product_name_aliases = {"urun adi", "urunadi"}

    code_col: Optional[str] = None
    name_col: Optional[str] = None

    for alias in product_code_aliases:
        if alias in normalized_to_original:
            code_col = normalized_to_original[alias]
            break
    for alias in product_name_aliases:
        if alias in normalized_to_original:
            name_col = normalized_to_original[alias]
            break

    if code_col is None or name_col is None:
        return None
    return code_col, name_col


def _read_csv_safely(file_path: Path) -> pd.DataFrame:
    last_error: Optional[Exception] = None
    candidates = [
        {"encoding": "utf-8-sig", "sep": None},
        {"encoding": "cp1254", "sep": None},
        {"encoding": "latin-1", "sep": None},
        {"encoding": "utf-8-sig", "sep": ";"},
        {"encoding": "cp1254", "sep": ";"},
        {"encoding": "latin-1", "sep": ";"},
    ]
    for candidate in candidates:
        try:
            return pd.read_csv(
                file_path,
                encoding=candidate["encoding"],
                sep=candidate["sep"],
                engine="python",
            )
        except Exception as exc:  # noqa: PERF203
            last_error = exc
    raise ValueError(f"CSV okunamadı: {file_path.name} ({last_error})")


def _build_catalog_dataframe(
    data_frame: pd.DataFrame,
    ad_value: str,
) -> Optional[pd.DataFrame]:
    resolved = _resolve_required_columns(data_frame.columns.tolist())
    if resolved is None:
        return None
    code_col, name_col = resolved

    selected = data_frame[[code_col, name_col]].copy()
    selected.rename(columns={code_col: "ÜRÜN KODU", name_col: "ÜRÜN ADI"}, inplace=True)
    selected["ÜRÜN KODU"] = selected["ÜRÜN KODU"].astype(str).str.strip()
    selected["RAW_ÜRÜN_ADI"] = selected["ÜRÜN ADI"].fillna("").astype(str)
    selected["AD"] = ad_value
    return selected[["ÜRÜN KODU", "ÜRÜN ADI", "AD", "RAW_ÜRÜN_ADI"]]


def _discover_catalog_frames(raw_dir: Path) -> List[pd.DataFrame]:
    files = sorted(raw_dir.iterdir(), key=lambda p: p.name.lower())
    catalog_frames: List[pd.DataFrame] = []

    for file_path in files:
        if not file_path.is_file():
            continue
        if file_path.name.startswith("~$"):
            continue
        if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue

        suffix = file_path.suffix.lower()
        stem = file_path.stem

        if suffix in {".xlsx", ".xlsm", ".xls"}:
            try:
                workbook = pd.ExcelFile(file_path)
            except Exception as exc:
                _log("WARN", f"{file_path.name} açılamadı, atlandı: {exc}")
                continue

            total_sheets = len(workbook.sheet_names)
            for sheet_name in workbook.sheet_names:
                try:
                    sheet_df = pd.read_excel(file_path, sheet_name=sheet_name)
                except Exception as exc:
                    _log(
                        "WARN",
                        f"{file_path.name}::{sheet_name} okunamadı, atlandı: {exc}",
                    )
                    continue

                ad_value = stem if total_sheets == 1 else f"{stem}::{sheet_name}"
                catalog_df = _build_catalog_dataframe(sheet_df, ad_value)
                if catalog_df is None:
                    _log(
                        "WARN",
                        f"{file_path.name}::{sheet_name} gerekli kolonlar yok, atlandı.",
                    )
                    continue
                _log("LOAD", f"{file_path.name}::{sheet_name}: {len(catalog_df)} rows")
                catalog_frames.append(catalog_df)
        else:
            try:
                csv_df = _read_csv_safely(file_path)
            except Exception as exc:
                _log("WARN", f"{file_path.name} okunamadı, atlandı: {exc}")
                continue

            catalog_df = _build_catalog_dataframe(csv_df, stem)
            if catalog_df is None:
                _log("WARN", f"{file_path.name} gerekli kolonlar yok, atlandı.")
                continue
            _log("LOAD", f"{file_path.name}: {len(catalog_df)} rows")
            catalog_frames.append(catalog_df)

    return catalog_frames


def _serialize_sparse_row(matrix: csr_matrix, row_index: int) -> str:
    start = matrix.indptr[row_index]
    end = matrix.indptr[row_index + 1]
    indices = matrix.indices[start:end]
    values = matrix.data[start:end]
    return "|".join(f"{int(idx)}:{float(val):.6f}" for idx, val in zip(indices, values))


def _build_output(
    df_a: pd.DataFrame,
    df_remaining: pd.DataFrame,
    similarities: np.ndarray,
    threshold: float,
) -> pd.DataFrame:
    output_rows: List[Dict[str, object]] = []
    candidate_counts: List[int] = []

    remaining_records = df_remaining.reset_index(drop=True)

    for source_pos, source_row in df_a.reset_index(drop=True).iterrows():
        row_data: Dict[str, object] = {
            "ÜRÜN KODU": source_row["ÜRÜN KODU"],
            "ÜRÜN ADI": source_row["ÜRÜN ADI"],
            "AD": source_row["AD"],
            "RAW_ÜRÜN_ADI": source_row["RAW_ÜRÜN_ADI"],
            "GLOBAL_INDEX": int(source_row["GLOBAL_INDEX"]),
            "TF_IDF": source_row["TF_IDF"],
        }

        row_similarities = similarities[source_pos]
        candidate_positions = np.where(row_similarities >= threshold)[0]
        sorted_positions = candidate_positions[np.argsort(row_similarities[candidate_positions])[::-1]]

        deduped_candidates: List[Dict[str, object]] = []
        dedup_index: Dict[Tuple[str, str], int] = {}
        for candidate_pos in sorted_positions:
            candidate = remaining_records.iloc[int(candidate_pos)]
            dedup_key = (str(candidate["AD"]), str(candidate["ÜRÜN ADI"]))
            candidate_code = str(candidate["ÜRÜN KODU"])
            if dedup_key not in dedup_index:
                dedup_index[dedup_key] = len(deduped_candidates)
                deduped_candidates.append(
                    {
                        "COSINE": _round_cosine(row_similarities[candidate_pos]),
                        "ÜRÜN KODU": candidate_code,
                        "ÜRÜN KODLARI": [candidate_code],
                        "ÜRÜN ADI": candidate["ÜRÜN ADI"],
                        "AD": candidate["AD"],
                        "RAW_ÜRÜN_ADI": candidate["RAW_ÜRÜN_ADI"],
                        "GLOBAL_INDEX": int(candidate["GLOBAL_INDEX"]),
                        "TF_IDF": candidate["TF_IDF"],
                    }
                )
                continue

            existing = deduped_candidates[dedup_index[dedup_key]]
            existing_codes = existing["ÜRÜN KODLARI"]
            if isinstance(existing_codes, list) and candidate_code not in existing_codes:
                existing_codes.append(candidate_code)

        candidate_counts.append(int(len(deduped_candidates)))

        for rank, candidate in enumerate(deduped_candidates, start=1):
            prefix = f"MATCH_{rank:02d}__"
            row_data[f"{prefix}COSINE"] = candidate["COSINE"]
            row_data[f"{prefix}ÜRÜN KODU"] = candidate["ÜRÜN KODU"]
            row_data[f"{prefix}ÜRÜN KODLARI"] = "|".join(candidate["ÜRÜN KODLARI"])
            row_data[f"{prefix}ÜRÜN ADI"] = candidate["ÜRÜN ADI"]
            row_data[f"{prefix}AD"] = candidate["AD"]
            row_data[f"{prefix}RAW_ÜRÜN_ADI"] = candidate["RAW_ÜRÜN_ADI"]
            row_data[f"{prefix}GLOBAL_INDEX"] = int(candidate["GLOBAL_INDEX"])
            row_data[f"{prefix}TF_IDF"] = candidate["TF_IDF"]

        output_rows.append(row_data)

    if candidate_counts:
        avg_candidates = float(np.mean(candidate_counts))
        max_candidates = int(np.max(candidate_counts))
        no_candidate = int(np.sum(np.array(candidate_counts) == 0))
    else:
        avg_candidates = 0.0
        max_candidates = 0
        no_candidate = 0

    _log("COSINE", f"Threshold: {threshold:.4f}")
    _log("COSINE", f"Average candidates: {avg_candidates:.2f}")
    _log("COSINE", f"Max candidates: {max_candidates}")
    _log("COSINE", f"Products with no candidate: {no_candidate}")
    return pd.DataFrame(output_rows)


def _build_raw_name_compact_output(df_output: pd.DataFrame) -> pd.DataFrame:
    rank_pairs: List[Tuple[int, str, str, str, str]] = []
    for column in df_output.columns:
        match = re.fullmatch(r"MATCH_(\d+)__RAW_ÜRÜN_ADI", column)
        if not match:
            continue
        rank = int(match.group(1))
        tfidf_column = f"MATCH_{rank:02d}__TF_IDF"
        cosine_column = f"MATCH_{rank:02d}__COSINE"
        normalized_name_column = f"MATCH_{rank:02d}__ÜRÜN ADI"
        if (
            tfidf_column in df_output.columns
            and cosine_column in df_output.columns
            and normalized_name_column in df_output.columns
        ):
            rank_pairs.append((rank, column, normalized_name_column, tfidf_column, cosine_column))
    rank_pairs.sort(key=lambda x: x[0])

    compact_rows: List[Dict[str, object]] = []
    for _, row in df_output.iterrows():
        row_dict: Dict[str, object] = {
            "SOURCE__ÜRÜN KODU": row.get("ÜRÜN KODU"),
            "SOURCE__ÜRÜN ADI": row.get("ÜRÜN ADI"),
            "SOURCE__RAW_ÜRÜN_ADI": row.get("RAW_ÜRÜN_ADI"),
            "SOURCE__AD": row.get("AD"),
        }

        groups: List[Dict[str, object]] = []
        group_index_by_tfidf: Dict[str, int] = {}

        for _, raw_column, normalized_name_column, tfidf_column, cosine_column in rank_pairs:
            raw_value = row.get(raw_column)
            normalized_name_value = row.get(normalized_name_column)
            tfidf_value = row.get(tfidf_column)
            cosine_value = row.get(cosine_column)
            if pd.isna(raw_value) or str(raw_value).strip() == "":
                continue

            tfidf_key = "" if pd.isna(tfidf_value) else str(tfidf_value)
            cosine_number = _round_cosine(cosine_value) if pd.notna(cosine_value) else np.nan
            if tfidf_key in group_index_by_tfidf:
                group_index = group_index_by_tfidf[tfidf_key]
                groups[group_index]["ITEM_COUNT"] = int(groups[group_index]["ITEM_COUNT"]) + 1
                current_cosine = groups[group_index]["COSINE"]
                if pd.notna(cosine_number) and (pd.isna(current_cosine) or cosine_number > float(current_cosine)):
                    groups[group_index]["COSINE"] = cosine_number
                continue

            group_index_by_tfidf[tfidf_key] = len(groups)
            groups.append(
                {
                    "RAW_ÜRÜN_ADI": str(raw_value),
                    "ÜRÜN ADI": "" if pd.isna(normalized_name_value) else str(normalized_name_value),
                    "COSINE": cosine_number,
                    "ITEM_COUNT": 1,
                }
            )

        for idx, group in enumerate(groups, start=1):
            prefix = f"RAW_MATCH_{idx:02d}"
            row_dict[prefix] = group["ÜRÜN ADI"]
            row_dict[f"{prefix}__RAW_ÜRÜN_ADI"] = group["RAW_ÜRÜN_ADI"]
            row_dict[f"{prefix}__COSINE"] = group["COSINE"]
            row_dict[f"{prefix}__ITEM_COUNT"] = group["ITEM_COUNT"]

        compact_rows.append(row_dict)

    return pd.DataFrame(compact_rows)


def _append_compact_max_row(df_compact: pd.DataFrame) -> pd.DataFrame:
    if df_compact.empty:
        return df_compact

    max_row: Dict[str, object] = {}
    for column in df_compact.columns:
        if column in {"SOURCE__ÜRÜN KODU", "SOURCE__RAW_ÜRÜN_ADI", "SOURCE__AD"}:
            max_row[column] = "__MAX__"
            continue
        numeric_series = pd.to_numeric(df_compact[column], errors="coerce")
        max_value = numeric_series.max(skipna=True)
        max_row[column] = "" if pd.isna(max_value) else max_value

    return pd.concat([df_compact, pd.DataFrame([max_row])], ignore_index=True)


def _safe_output_filename(ad_value: str) -> str:
    return re.sub(r'[<>:\"/\\\\|?*]+', "_", ad_value).strip("_") or "output"


def run(selected_ad: str, threshold: float) -> Tuple[Path, Path]:
    root_dir = Path(__file__).resolve().parent
    raw_dir = root_dir / "data" / "raw"
    output_dir = root_dir / "data" / "output"
    map_path = root_dir / "map.yaml"

    if not raw_dir.exists():
        raise FileNotFoundError(f"data/raw bulunamadı: {raw_dir}")
    if not map_path.exists():
        raise FileNotFoundError(f"map.yaml bulunamadı: {map_path}")

    mapping = load_mapping(map_path)
    _log("NORMALIZATION", f"Mapping loaded: {len(mapping)} rules")

    catalog_frames = _discover_catalog_frames(raw_dir)
    if not catalog_frames:
        raise RuntimeError("Hiç kullanılabilir katalog bulunamadı.")

    df_all = pd.concat(catalog_frames, ignore_index=True)
    if "ÜRÜN KODU" not in df_all.columns:
        raise RuntimeError("Hiçbir katalogda ÜRÜN KODU kolonu bulunamadı.")
    if "ÜRÜN ADI" not in df_all.columns:
        raise RuntimeError("Hiçbir katalogda ÜRÜN ADI kolonu bulunamadı.")

    _log("LOAD", f"Total rows: {len(df_all)}")
    df_all["RAW_ÜRÜN_ADI"] = df_all["RAW_ÜRÜN_ADI"].fillna("").astype(str)
    df_all["ÜRÜN ADI"] = df_all["RAW_ÜRÜN_ADI"].apply(lambda x: normalize_product_name(x, mapping))
    df_all["GLOBAL_INDEX"] = np.arange(len(df_all), dtype=np.int64)

    vectorizer = TfidfVectorizer(
        analyzer="word",
        ngram_range=(1, 1),
        lowercase=False,
        token_pattern=r"(?u)\b[\w\.\+]+\b",
        norm="l2",
    )

    tfidf_matrix = vectorizer.fit_transform(df_all["ÜRÜN ADI"])
    if not isinstance(tfidf_matrix, csr_matrix):
        tfidf_matrix = tfidf_matrix.tocsr()

    _log("TF-IDF", f"Corpus rows: {tfidf_matrix.shape[0]}")
    _log("TF-IDF", f"Vocabulary size: {len(vectorizer.vocabulary_)}")
    _log("TF-IDF", "N-gram: unigram only")

    df_all["TF_IDF"] = [_serialize_sparse_row(tfidf_matrix, idx) for idx in range(tfidf_matrix.shape[0])]

    mask_a = df_all["AD"] == selected_ad
    df_a = df_all.loc[mask_a].copy()
    df_remaining = df_all.loc[~mask_a].copy()

    if df_a.empty:
        available_ads = ", ".join(sorted(df_all["AD"].unique().tolist()))
        raise ValueError(f"--ad eşleşmedi: {selected_ad}. Kullanılabilir AD değerleri: {available_ads}")
    if df_remaining.empty:
        raise RuntimeError("Seçilen AD dışındaki kataloglarda karşılaştırılacak satır kalmadı.")

    _log("SOURCE", f"AD: {selected_ad}")
    _log("SOURCE", f"A rows: {len(df_a)}")
    _log("SOURCE", f"Remaining rows: {len(df_remaining)}")

    a_indices = df_a["GLOBAL_INDEX"].to_numpy(dtype=np.int64)
    remaining_indices = df_remaining["GLOBAL_INDEX"].to_numpy(dtype=np.int64)

    a_matrix = tfidf_matrix[a_indices]
    remaining_matrix = tfidf_matrix[remaining_indices]
    similarities = cosine_similarity(a_matrix, remaining_matrix)

    df_output = _build_output(df_a, df_remaining, similarities, threshold)

    output_dir.mkdir(parents=True, exist_ok=True)
    threshold_token = f"t{int(round(threshold * 100)):03d}"
    output_name = f"{_safe_output_filename(selected_ad)}_matches_{threshold_token}.csv"
    output_path = output_dir / output_name

    compact_output_name = f"{_safe_output_filename(selected_ad)}_raw_compact_{threshold_token}.csv"
    compact_output_path = output_dir / compact_output_name
    df_compact = _build_raw_name_compact_output(df_output)
    df_compact = _append_compact_max_row(df_compact)

    try:
        df_output.to_csv(output_path, index=False, encoding="utf-8-sig", sep=";")
        df_compact.to_csv(compact_output_path, index=False, encoding="utf-8-sig", sep=";")
    except Exception as exc:
        raise OSError(f"CSV yazılamadı: {output_path} / {compact_output_path} ({exc})") from exc

    _log("OUTPUT", str(output_path))
    _log("OUTPUT", str(compact_output_path))
    return output_path, compact_output_path


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Deterministik lokal ürün eşleştirme deneme sistemi")
    parser.add_argument("--ad", required=True, help="Kaynak katalog AD değeri")
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.60,
        help="Cosine similarity threshold (0-1)",
    )
    args = parser.parse_args(argv)
    if not 0.0 <= args.threshold <= 1.0:
        raise ValueError("--threshold 0 ile 1 arasında olmalıdır.")
    return args


def main(argv: Sequence[str]) -> int:
    try:
        args = parse_args(argv)
        run(selected_ad=args.ad, threshold=args.threshold)
        return 0
    except Exception as exc:
        _log("ERROR", str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
