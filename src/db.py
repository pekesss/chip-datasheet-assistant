"""四层多变体 SQLite 数据库建表、写入、层级合并与只读安全查询封装（仅依赖 Python 标准库）。"""

import json
import re
import sqlite3
from src.reviewed_specs import apply_reviewed_specs, apply_reviewed_pins
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    doc_sha256 TEXT NOT NULL UNIQUE,
    vendor TEXT NOT NULL,
    family_name TEXT NOT NULL,
    category TEXT NOT NULL,
    revision TEXT,
    total_pages INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS part_variants (
    mpn TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    sub_model TEXT NOT NULL,
    package_code TEXT NOT NULL,
    channel_config TEXT,
    default_output TEXT,
    isolation_grade TEXT,
    auto_grade TEXT
);

CREATE TABLE IF NOT EXISTS spec_parameters (
    param_id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    scope_level TEXT NOT NULL CHECK(scope_level IN ('FAMILY', 'SUB_MODEL', 'PACKAGE', 'MPN')),
    scope_value TEXT NOT NULL,
    spec_category TEXT NOT NULL CHECK(spec_category IN (
        'ABSOLUTE_MAX_RATING',
        'RECOMMENDED_OPERATING',
        'ELECTRICAL_CHAR',
        'SWITCHING_CHAR',
        'INSULATION_SAFETY',
        'THERMAL_INFO'
    )),
    param_symbol TEXT,
    param_name_std TEXT NOT NULL,
    min_raw REAL,
    typ_raw REAL,
    max_raw REAL,
    raw_unit TEXT,
    si_min REAL,
    si_typ REAL,
    si_max REAL,
    si_unit TEXT,
    value_qualifier TEXT,
    test_conditions TEXT NOT NULL DEFAULT '{}',
    footnote_text TEXT,
    source_page INTEGER NOT NULL,
    source_section TEXT NOT NULL,
    source_quote TEXT NOT NULL,
    confidence TEXT NOT NULL DEFAULT 'high' CHECK(confidence IN ('high', 'medium', 'low'))
);

CREATE TABLE IF NOT EXISTS pin_definitions (
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    sub_model TEXT NOT NULL DEFAULT 'ALL',
    package_code TEXT NOT NULL,
    pin_number TEXT NOT NULL,
    pin_name TEXT NOT NULL,
    pin_type TEXT,
    description TEXT,
    source_page INTEGER NOT NULL,
    PRIMARY KEY (doc_id, sub_model, package_code, pin_number)
);

CREATE INDEX IF NOT EXISTS idx_variants_doc ON part_variants(doc_id);
CREATE INDEX IF NOT EXISTS idx_variants_sub_pkg ON part_variants(sub_model, package_code);
CREATE INDEX IF NOT EXISTS idx_specs_doc_cat ON spec_parameters(doc_id, spec_category);
CREATE INDEX IF NOT EXISTS idx_specs_name ON spec_parameters(param_name_std);
CREATE INDEX IF NOT EXISTS idx_pins_doc_pkg ON pin_definitions(doc_id, package_code);
"""

_FORBIDDEN_SQL_KEYWORDS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|ATTACH|DETACH|PRAGMA|VACUUM|REINDEX)\b",
    re.IGNORECASE,
)

_SCOPE_PRIORITY = {
    "FAMILY": 1,
    "SUB_MODEL": 2,
    "PACKAGE": 2,
    "MPN": 3,
}


def init_db(db_path: Path) -> None:
    """初始化四层 SQLite 数据库结构与索引。"""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.executescript(SCHEMA_SQL)
        conn.commit()


def clear_doc_records(db_path: Path, doc_id: str) -> None:
    """幂等清理某份文档关联的全部四层记录，便于重跑入库。"""
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("DELETE FROM pin_definitions WHERE doc_id = ?", (doc_id,))
        conn.execute("DELETE FROM spec_parameters WHERE doc_id = ?", (doc_id,))
        conn.execute("DELETE FROM part_variants WHERE doc_id = ?", (doc_id,))
        conn.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
        conn.commit()


def _canonical_tc_key(tc_raw: Optional[str]) -> str:
    txt = (tc_raw or "{}").strip()
    try:
        obj = json.loads(txt)
        if isinstance(obj, dict):
            return json.dumps(obj, ensure_ascii=False, sort_keys=True)
    except Exception:
        pass
    return txt


def _upsert_document_conn(conn: sqlite3.Connection, doc_data: Mapping[str, Any]) -> None:
    doc_id = doc_data["doc_id"]
    new_sha = doc_data["doc_sha256"]
    existing = conn.execute(
        "SELECT doc_sha256 FROM documents WHERE doc_id = ?", (doc_id,)
    ).fetchone()
    if existing is not None and existing[0] != new_sha:
        raise ValueError(
            f"doc_id='{doc_id}' 的哈希已由 {existing[0][:8]} 变更为 {new_sha[:8]}，请使用 replace_document_bundle 原子重建。"
        )
    sql = """
    INSERT INTO documents (doc_id, doc_sha256, vendor, family_name, category, revision, total_pages)
    VALUES (:doc_id, :doc_sha256, :vendor, :family_name, :category, :revision, :total_pages)
    ON CONFLICT(doc_id) DO UPDATE SET
        doc_sha256 = excluded.doc_sha256,
        vendor = excluded.vendor,
        family_name = excluded.family_name,
        category = excluded.category,
        revision = excluded.revision,
        total_pages = excluded.total_pages;
    """
    payload = {
        "doc_id": doc_id,
        "doc_sha256": new_sha,
        "vendor": doc_data.get("vendor", "NOVOSENSE"),
        "family_name": doc_data["family_name"],
        "category": doc_data["category"],
        "revision": doc_data.get("revision"),
        "total_pages": int(doc_data["total_pages"]),
    }
    conn.execute(sql, payload)


def _upsert_part_variants_conn(
    conn: sqlite3.Connection, items: List[Mapping[str, Any]]
) -> int:
    if not items:
        return 0
    for v in items:
        owner = conn.execute(
            "SELECT doc_id FROM part_variants WHERE mpn = ?", (v["mpn"],)
        ).fetchone()
        if owner is not None and owner[0] != v["doc_id"]:
            raise ValueError(
                f"跨文档 MPN 冲突: 料号 '{v['mpn']}' 已归属文档 '{owner[0]}'，拒绝被 '{v['doc_id']}' 覆盖。"
            )
    sql = """
    INSERT INTO part_variants (
        mpn, doc_id, sub_model, package_code, channel_config,
        default_output, isolation_grade, auto_grade
    ) VALUES (
        :mpn, :doc_id, :sub_model, :package_code, :channel_config,
        :default_output, :isolation_grade, :auto_grade
    )
    ON CONFLICT(mpn) DO UPDATE SET
        doc_id = excluded.doc_id,
        sub_model = excluded.sub_model,
        package_code = excluded.package_code,
        channel_config = excluded.channel_config,
        default_output = excluded.default_output,
        isolation_grade = excluded.isolation_grade,
        auto_grade = excluded.auto_grade;
    """
    conn.executemany(
        sql,
        [
            {
                "mpn": v["mpn"],
                "doc_id": v["doc_id"],
                "sub_model": v["sub_model"],
                "package_code": v["package_code"],
                "channel_config": v.get("channel_config"),
                "default_output": v.get("default_output"),
                "isolation_grade": v.get("isolation_grade"),
                "auto_grade": v.get("auto_grade"),
            }
            for v in items
        ],
    )
    return len(items)


def _insert_spec_parameters_conn(
    conn: sqlite3.Connection, items: List[Mapping[str, Any]]
) -> int:
    if not items:
        return 0
    sql = """
    INSERT INTO spec_parameters (
        doc_id, scope_level, scope_value, spec_category, param_symbol, param_name_std,
        min_raw, typ_raw, max_raw, raw_unit, si_min, si_typ, si_max, si_unit,
        value_qualifier, test_conditions, footnote_text, source_page, source_section,
        source_quote, confidence
    ) VALUES (
        :doc_id, :scope_level, :scope_value, :spec_category, :param_symbol, :param_name_std,
        :min_raw, :typ_raw, :max_raw, :raw_unit, :si_min, :si_typ, :si_max, :si_unit,
        :value_qualifier, :test_conditions, :footnote_text, :source_page, :source_section,
        :source_quote, :confidence
    );
    """
    conn.executemany(
        sql,
        [
            {
                "doc_id": s["doc_id"],
                "scope_level": s["scope_level"],
                "scope_value": s["scope_value"],
                "spec_category": s["spec_category"],
                "param_symbol": s.get("param_symbol"),
                "param_name_std": s["param_name_std"],
                "min_raw": s.get("min_raw"),
                "typ_raw": s.get("typ_raw"),
                "max_raw": s.get("max_raw"),
                "raw_unit": s.get("raw_unit"),
                "si_min": s.get("si_min"),
                "si_typ": s.get("si_typ"),
                "si_max": s.get("si_max"),
                "si_unit": s.get("si_unit"),
                "value_qualifier": s.get("value_qualifier"),
                "test_conditions": _canonical_tc_key(s.get("test_conditions")),
                "footnote_text": s.get("footnote_text"),
                "source_page": int(s["source_page"]),
                "source_section": s["source_section"],
                "source_quote": s["source_quote"],
                "confidence": s.get("confidence", "high"),
            }
            for s in items
        ],
    )
    return len(items)


def _upsert_pin_definitions_conn(
    conn: sqlite3.Connection, items: List[Mapping[str, Any]]
) -> int:
    if not items:
        return 0
    sql = """
    INSERT INTO pin_definitions (
        doc_id, sub_model, package_code, pin_number, pin_name, pin_type, description, source_page
    ) VALUES (
        :doc_id, :sub_model, :package_code, :pin_number, :pin_name, :pin_type, :description, :source_page
    )
    ON CONFLICT(doc_id, sub_model, package_code, pin_number) DO UPDATE SET
        pin_name = excluded.pin_name,
        pin_type = excluded.pin_type,
        description = excluded.description,
        source_page = excluded.source_page;
    """
    conn.executemany(
        sql,
        [
            {
                "doc_id": p["doc_id"],
                "sub_model": p.get("sub_model") or "ALL",
                "package_code": p["package_code"],
                "pin_number": str(p["pin_number"]),
                "pin_name": p["pin_name"],
                "pin_type": p.get("pin_type"),
                "description": p.get("description"),
                "source_page": int(p["source_page"]),
            }
            for p in items
        ],
    )
    return len(items)


def replace_document_bundle(
    db_path: Path,
    doc_data: Mapping[str, Any],
    variants: Iterable[Mapping[str, Any]],
    specs: Iterable[Mapping[str, Any]],
    pins: Iterable[Mapping[str, Any]],
    apply_manual_errata: bool = False,
) -> Dict[str, int]:
    """在单连接单事务内原子级联替换整份文档的四层数据，任意步骤失败自动回滚。"""
    init_db(db_path)
    doc_id = doc_data["doc_id"]
    variant_list = list(variants)
    spec_list = list(specs)
    pin_list = list(pins)

    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        for v in variant_list:
            owner = conn.execute(
                "SELECT doc_id FROM part_variants WHERE mpn = ?", (v["mpn"],)
            ).fetchone()
            if owner is not None and owner[0] != doc_id:
                raise ValueError(
                    f"跨文档 MPN 冲突: 料号 '{v['mpn']}' 已归属文档 '{owner[0]}'，拒绝被 '{doc_id}' 覆盖。"
                )

        conn.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
        _upsert_document_conn(conn, doc_data)
        n_var = _upsert_part_variants_conn(conn, variant_list)
        n_spec = _insert_spec_parameters_conn(conn, spec_list)
        n_pin = _upsert_pin_definitions_conn(conn, pin_list)
        if apply_manual_errata:
            apply_reviewed_specs(conn, doc_id, doc_data["doc_sha256"])
            n_spec = conn.execute("SELECT COUNT(*) FROM spec_parameters WHERE doc_id=?", (doc_id,)).fetchone()[0]
            apply_reviewed_pins(conn, doc_id, doc_data["doc_sha256"])
            n_pin = conn.execute("SELECT COUNT(*) FROM pin_definitions WHERE doc_id=?", (doc_id,)).fetchone()[0]
        conn.commit()
    return {"variants": n_var, "specs": n_spec, "pins": n_pin}


def upsert_document(db_path: Path, doc_data: Mapping[str, Any]) -> None:
    """写入或更新 documents 元数据记录（哈希变更时拒绝静默覆盖）。"""
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        _upsert_document_conn(conn, doc_data)
        conn.commit()


def upsert_part_variants(db_path: Path, variants: Iterable[Mapping[str, Any]]) -> int:
    """批量写入或更新 part_variants 变体表（拦截跨文档 MPN 冲突）。"""
    items = list(variants)
    if not items:
        return 0
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        count = _upsert_part_variants_conn(conn, items)
        conn.commit()
    return count


def insert_spec_parameters(db_path: Path, specs: Iterable[Mapping[str, Any]]) -> int:
    """批量写入 spec_parameters 参数表。"""
    items = list(specs)
    if not items:
        return 0
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        count = _insert_spec_parameters_conn(conn, items)
        conn.commit()
    return count


def upsert_pin_definitions(db_path: Path, pins: Iterable[Mapping[str, Any]]) -> int:
    """批量写入或更新 pin_definitions 引脚表。"""
    items = list(pins)
    if not items:
        return 0
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        count = _upsert_pin_definitions_conn(conn, items)
        conn.commit()
    return count


def validate_readonly_sql(sql: str) -> str:
    """校验 SQL 必须为单条只读 SELECT / WITH 查询，禁止任何写操作或分号多语句。"""
    cleaned = sql.strip()
    if not cleaned:
        raise ValueError("SQL 语句不能为空。")

    without_trailing_semicolon = cleaned.rstrip(";").strip()
    if ";" in without_trailing_semicolon:
        raise ValueError("安全拦截：禁止一次执行多条 SQL 语句。")

    stripped_comments = re.sub(
        r"--.*?$|/\*.*?\*/", " ", without_trailing_semicolon, flags=re.S | re.M
    )
    upper_sql = stripped_comments.lstrip().upper()
    if not (upper_sql.startswith("SELECT") or upper_sql.startswith("WITH")):
        raise ValueError("安全拦截：仅允许执行 SELECT / WITH 只读查询语句。")

    match = _FORBIDDEN_SQL_KEYWORDS.search(stripped_comments)
    if match:
        raise ValueError(f"安全拦截：检测到禁止的 SQL 关键字 `{match.group(1)}`。")

    return without_trailing_semicolon


def execute_readonly_query(
    db_path: Path,
    sql: str,
    params: Optional[tuple] = None,
    max_rows: int = 500,
) -> List[Dict[str, Any]]:
    """以 SQLite 只读模式执行已校验的 SELECT 查询，带行数上限防内存膨胀。"""
    safe_sql = validate_readonly_sql(sql)
    db_path = Path(db_path)
    if not db_path.exists():
        raise FileNotFoundError(f"数据库文件不存在: {db_path}")

    safe_limit = max(1, int(max_rows))
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.execute(safe_sql, params or ())
        return [dict(row) for row in cursor.fetchmany(safe_limit)]


def resolve_variant_specs(
    db_path: Path,
    mpn: str,
    exclude_abs_max: bool = True,
    categories: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """
    按 MPN > (SUB_MODEL = PACKAGE) > FAMILY 合并可订购料号规格视图：
    - 合并键包含 param_symbol（防 VDD1/VDD2 同名互相覆盖）；
    - SUB_MODEL 与 PACKAGE 同级异值时不互相覆盖，保留两条并标记 conflict=True，仅 MPN 行可消解；
    - 默认物理排除 ABSOLUTE_MAX_RATING，支持 categories 精确筛选。
    """
    if not Path(db_path).exists():
        return []

    uri = f"file:{Path(db_path).resolve().as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        conn.row_factory = sqlite3.Row
        var_row = conn.execute(
            "SELECT doc_id, sub_model, package_code FROM part_variants WHERE mpn = ?",
            (mpn,),
        ).fetchone()
        if var_row is None:
            return []

        doc_id = var_row["doc_id"]
        sub_model = var_row["sub_model"]
        package_code = var_row["package_code"]

        clauses: List[str] = [
            "doc_id = ?",
            """(
                scope_level = 'FAMILY'
                OR (scope_level = 'SUB_MODEL' AND scope_value = ?)
                OR (scope_level = 'PACKAGE' AND scope_value = ?)
                OR (scope_level = 'MPN' AND scope_value = ?)
            )""",
        ]
        sql_params: List[Any] = [doc_id, sub_model, package_code, mpn]
        if exclude_abs_max:
            clauses.append("spec_category != 'ABSOLUTE_MAX_RATING'")
        if categories:
            cat_list = list(categories)
            placeholders = ", ".join("?" for _ in cat_list)
            clauses.append(f"spec_category IN ({placeholders})")
            sql_params.extend(cat_list)

        rows = conn.execute(
            f"SELECT * FROM spec_parameters WHERE {' AND '.join(clauses)}",
            tuple(sql_params),
        ).fetchall()

    grouped: Dict[tuple, List[Dict[str, Any]]] = {}
    for row in rows:
        item = dict(row)
        sym_key = (item.get("param_symbol") or "").strip().lower()
        key = (
            item["param_name_std"],
            sym_key,
            item["spec_category"],
            _canonical_tc_key(item.get("test_conditions")),
            item.get("value_qualifier") or "",
        )
        grouped.setdefault(key, []).append(item)

    resolved: List[Dict[str, Any]] = []
    for candidates in grouped.values():
        max_prio = max(_SCOPE_PRIORITY.get(c["scope_level"], 0) for c in candidates)
        top_rows = [c for c in candidates if _SCOPE_PRIORITY.get(c["scope_level"], 0) == max_prio]
        unique_by_val: Dict[tuple, Dict[str, Any]] = {}
        for row_item in top_rows:
            val_sig = (
                row_item.get("min_raw"),
                row_item.get("typ_raw"),
                row_item.get("max_raw"),
                (row_item.get("raw_unit") or "").strip(),
            )
            if val_sig not in unique_by_val:
                unique_by_val[val_sig] = row_item
        is_conflict = len(unique_by_val) > 1
        for chosen in unique_by_val.values():
            chosen["conflict"] = is_conflict
            resolved.append(chosen)

    return sorted(
        resolved,
        key=lambda x: (
            x["spec_category"],
            x["param_name_std"],
            x.get("param_symbol") or "",
            x["source_page"],
        ),
    )


def variant_pin_rows(variant, db_path=None, sample_pins=()):
    """匹配手册、子型号和封装，同一脚号优先保留更具体的定义。"""
    doc, model, package = (variant[k] for k in ("doc_id", "sub_model", "package_code"))
    rows = sample_pins
    if db_path is not None:
        rows = execute_readonly_query(db_path, """
            SELECT * FROM pin_definitions WHERE doc_id=?
            AND sub_model IN ('ALL', ?) AND package_code IN ('ALL', ?)
        """, (doc, model, package), max_rows=10000)
    groups = {}
    for row in rows:
        if row["doc_id"] != doc or row["sub_model"] not in ("ALL", model) or row["package_code"] not in ("ALL", package):
            continue
        rank = int(row["sub_model"] == model) + int(row["package_code"] == package)
        groups.setdefault(row["pin_number"], []).append((rank, row))
    result = []
    for number in sorted(groups, key=lambda n: (not n.isdigit(), int(n) if n.isdigit() else n)):
        matches = groups[number]
        priority = max(rank for rank, _ in matches)
        result.extend(row for rank, row in matches if rank == priority)
    return result


def list_chips(db_path: Path, limit: int = 200) -> List[Dict[str, Any]]:
    """列出已入库的可订购料号变体摘要，供前端预览。"""
    if not Path(db_path).exists():
        return []
    safe_limit = max(1, min(int(limit), 500))
    return execute_readonly_query(
        db_path,
        f"""
        SELECT
            v.mpn,
            v.sub_model,
            v.package_code,
            d.category,
            v.channel_config,
            v.isolation_grade,
            v.auto_grade,
            d.family_name,
            d.revision,
            d.doc_id
        FROM part_variants v
        JOIN documents d ON v.doc_id = d.doc_id
        ORDER BY d.doc_id, v.sub_model, v.package_code, v.mpn
        LIMIT {safe_limit}
        """,
    )
