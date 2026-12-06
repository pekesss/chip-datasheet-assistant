"""从本地离线 SQLite 数据库与评测快照导出轻量真实演示数据包 sample_chips.json（无敏感/版权原文）。"""

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import PROCESSED_DIR, SQLITE_DB_PATH

EVAL_DIR = PROCESSED_DIR / "eval_runs"
LATEST_SUMMARY_PATH = EVAL_DIR / "latest_summary.json"
V30_SUMMARY_PATH = EVAL_DIR / "v3_0_baseline_summary.json"
OUTPUT_PATH = PROCESSED_DIR / "sample_chips.json"

PRESET_QIDS = ("Q03", "Q06", "Q08", "Q09", "Q10")


def _build_ablation_summary() -> Dict[str, Any]:
    v31 = json.loads(LATEST_SUMMARY_PATH.read_text(encoding="utf-8"))
    v30 = (
        json.loads(V30_SUMMARY_PATH.read_text(encoding="utf-8"))
        if V30_SUMMARY_PATH.exists()
        else None
    )
    versions: Dict[str, Any] = {
        "V1": v31["summary"]["versions"]["V1"],
        "V2": v31["summary"]["versions"]["V2"],
        "V3.1": v31["summary"]["versions"]["V3"],
    }
    if v30 and "V3" in v30.get("summary", {}).get("versions", {}):
        versions["V3.0"] = v30["summary"]["versions"]["V3"]

    by_category: Dict[str, Any] = {
        "V1": v31["summary"]["by_category"]["V1"],
        "V2": v31["summary"]["by_category"]["V2"],
        "V3.1": v31["summary"]["by_category"]["V3"],
    }
    if v30 and "V3" in v30.get("summary", {}).get("by_category", {}):
        by_category["V3.0"] = v30["summary"]["by_category"]["V3"]

    return {
        "eval_meta": {
            "question_count": 20,
            "claim_count": 80,
            "generator_model": v31.get("generator_model", "Qwen/Qwen3-30B-A3B-Instruct-2507"),
            "judge_model": v31.get("judge_model", "deepseek-ai/DeepSeek-V3"),
        },
        "versions": versions,
        "by_category": by_category,
    }


def _build_demo_presets(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    v31 = json.loads(LATEST_SUMMARY_PATH.read_text(encoding="utf-8"))
    by_qid_ver: Dict[tuple, Dict[str, Any]] = {}
    for rec in v31.get("records", []):
        by_qid_ver[(rec["question_id"], rec["version"])] = rec

    presets: List[Dict[str, Any]] = []
    for qid in PRESET_QIDS:
        r3 = by_qid_ver.get((qid, "V3"))
        if not r3:
            continue
        item: Dict[str, Any] = {
            "question_id": qid,
            "category": r3["category"],
            "question": r3["question"],
            "versions": {},
        }
        for ver in ("V1", "V2", "V3"):
            rec = by_qid_ver.get((qid, ver))
            if not rec:
                continue
            item["versions"][ver] = {
                "answer": rec["answer"],
                "sources": rec.get("sources", []),
                "gold_page_recall": rec.get("gold_page_recall", 0.0),
                "verifier_passed": rec.get("verifier_passed", True),
                "verifier_warnings": rec.get("verifier_warnings", []),
                "grounded_citations": rec.get("grounded_citations", []),
                "claim_verdicts": rec.get("claim_verdicts", []),
                "claim_accuracy": rec.get("claim_accuracy", 0.0),
                "abs_max_confusion": rec.get("abs_max_confusion", False),
                "variant_bleeding": rec.get("variant_bleeding", False),
                "abstention_correct": rec.get("abstention_correct"),
                "error_codes": rec.get("error_codes", []),
                "brief_reason": rec.get("brief_reason", ""),
                "elapsed_sec": rec.get("elapsed_sec", 0.0),
                "prompt_tokens": rec.get("prompt_tokens", 0),
                "completion_tokens": rec.get("completion_tokens", 0),
            }

        # Attach real safety margin card rows for trap preset Q08 (no fabrication)
        if qid == "Q08":
            abs_rows = conn.execute(
                """
                SELECT doc_id, scope_level, scope_value, spec_category, param_symbol,
                       param_name_std, min_raw, typ_raw, max_raw, raw_unit, source_page
                FROM spec_parameters
                WHERE doc_id = 'NSI6602_Datasheet'
                  AND spec_category IN ('ABSOLUTE_MAX_RATING', 'RECOMMENDED_OPERATING', 'INSULATION_SAFETY')
                  AND (
                      param_symbol LIKE 'VCC%' OR param_symbol LIKE 'VDD%'
                      OR param_name_std = 'rail_to_rail_output_voltage' OR param_name_std LIKE '%Supply%' OR param_name_std LIKE '%Isolation%'
                  )
                ORDER BY spec_category, source_page
                LIMIT 12
                """
            ).fetchall()
            item["safety_margin_card"] = [dict(r) for r in abs_rows]
        presets.append(item)
    return presets


def export_sample_data(
    db_path: Path = SQLITE_DB_PATH,
    output_path: Path = OUTPUT_PATH,
) -> Path:
    if not Path(db_path).exists():
        raise FileNotFoundError(f"SQLite 数据库不存在: {db_path}")
    if not LATEST_SUMMARY_PATH.exists():
        raise FileNotFoundError(f"评测汇总不存在: {LATEST_SUMMARY_PATH}")

    uri = f"file:{Path(db_path).resolve().as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        conn.row_factory = sqlite3.Row

        documents = []
        for r in conn.execute(
            "SELECT doc_id, vendor, family_name, category, revision, total_pages FROM documents ORDER BY doc_id"
        ).fetchall():
            d = dict(r)
            d["source_file"] = f"{d['doc_id']}.pdf"
            documents.append(d)

        variants = [
            dict(r)
            for r in conn.execute(
                """
                SELECT
                    v.mpn, v.doc_id, v.sub_model, v.package_code,
                    d.category, v.channel_config, v.default_output,
                    v.isolation_grade, v.auto_grade, d.family_name, d.revision
                FROM part_variants v
                JOIN documents d ON v.doc_id = d.doc_id
                ORDER BY d.doc_id, v.sub_model, v.package_code, v.mpn
                """
            ).fetchall()
        ]

        # 导出核心类别及重要电气特性供云端零库多型号对比矩阵使用（控制体积轻量化）
        key_specs = [
            dict(r)
            for r in conn.execute(
                """
                SELECT
                    doc_id, scope_level, scope_value, spec_category,
                    param_symbol, param_name_std, min_raw, typ_raw, max_raw,
                    raw_unit, value_qualifier, test_conditions, footnote_text,
                    source_page, source_section
                FROM spec_parameters
                WHERE spec_category IN (
                    'RECOMMENDED_OPERATING',
                    'ABSOLUTE_MAX_RATING',
                    'INSULATION_SAFETY',
                    'THERMAL_INFO'
                )
                   OR (
                    spec_category IN ('ELECTRICAL_CHAR', 'SWITCHING_CHAR')
                    AND confidence = 'high'
                    AND (
                        param_name_std = 'rail_to_rail_output_voltage' OR param_name_std LIKE '%Supply%'
                        OR param_name_std LIKE '%Quiescent%'
                        OR param_name_std LIKE '%Isolation%'
                        OR param_name_std LIKE '%CMTI%'
                        OR param_name_std LIKE '%Propagation Delay%'
                        OR param_name_std LIKE '%Data Rate%'
                        OR param_name_std LIKE '%Bandwidth%'
                        OR param_name_std LIKE '%Resistance%'
                        OR param_name_std LIKE '%UVLO%'
                        OR param_name_std LIKE '%Sensitivity%'
                        OR param_name_std LIKE '%Temperature%'
                    )
                )
                ORDER BY doc_id, spec_category, param_name_std, source_page
                """
            ).fetchall()
        ]

        db_stats = {
            "documents": conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
            "part_variants": conn.execute("SELECT COUNT(*) FROM part_variants").fetchone()[0],
            "spec_parameters": conn.execute("SELECT COUNT(*) FROM spec_parameters").fetchone()[0],
            "pin_definitions": conn.execute("SELECT COUNT(*) FROM pin_definitions").fetchone()[0],
        }

        payload = {
            "schema_version": "3.2",
            "db_stats": db_stats,
            "documents": documents,
            "variants": variants,
            "key_specs": key_specs,
            "pins": [dict(row) for row in conn.execute(
                "SELECT * FROM pin_definitions ORDER BY doc_id, sub_model, package_code, pin_number")],
            "ablation_summary": _build_ablation_summary(),
            "demo_qa_presets": _build_demo_presets(conn),
        }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_path


if __name__ == "__main__":
    out = export_sample_data()
    size_kb = out.stat().st_size / 1024.0
    print(f"已导出轻量演示包: {out} ({size_kb:.1f} KB)")
