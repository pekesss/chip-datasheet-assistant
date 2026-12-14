"""验证四层多变体 SQLite 建表、层级继承合并、绝对极限值隔离与只读 SQL 安全拦截。"""

import tempfile
import unittest
from pathlib import Path

from src.db import (
    clear_doc_records,
    execute_readonly_query,
    init_db,
    insert_spec_parameters,
    list_chips,
    replace_document_bundle,
    resolve_variant_specs,
    upsert_document,
    upsert_part_variants,
    upsert_pin_definitions,
    validate_readonly_sql,
)
from src.extractor import expand_pin_numbers
from src.reviewed_specs import DIGITAL
from src.schemas import SpecParameter


class TestDbSafety(unittest.TestCase):
    """四层数据库读写、继承合并、Abs Max 隔离与 SQL 安全测试。"""

    def test_readonly_database_path_with_uri_characters(self):
        path = self.db_path.with_name("review #1%20.db")
        self.db_path.rename(path)
        self.assertTrue(execute_readonly_query(path, "SELECT doc_id FROM documents"))

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_chips.db"
        init_db(self.db_path)

        upsert_document(
            self.db_path,
            {
                "doc_id": "NSI6602_Datasheet",
                "doc_sha256": "deadbeef1234",
                "vendor": "NOVOSENSE",
                "family_name": "NSI6602",
                "category": "Isolated Gate Driver",
                "revision": "1.8",
                "total_pages": 34,
            },
        )
        upsert_part_variants(
            self.db_path,
            [
                {
                    "mpn": "NSI6602B-DSWR",
                    "doc_id": "NSI6602_Datasheet",
                    "sub_model": "NSI6602B",
                    "package_code": "SOW16",
                    "isolation_grade": "5.7kVrms",
                },
                {
                    "mpn": "NSI6602B-DSPR",
                    "doc_id": "NSI6602_Datasheet",
                    "sub_model": "NSI6602B",
                    "package_code": "SOP16",
                    "isolation_grade": "3.0kVrms",
                },
            ],
        )
        insert_spec_parameters(
            self.db_path,
            [
                {
                    "doc_id": "NSI6602_Datasheet",
                    "scope_level": "FAMILY",
                    "scope_value": "ALL",
                    "spec_category": "RECOMMENDED_OPERATING",
                    "param_symbol": "VDDI",
                    "param_name_std": "input_supply_voltage",
                    "min_raw": 2.7,
                    "max_raw": 5.5,
                    "raw_unit": "V",
                    "si_min": 2.7,
                    "si_max": 5.5,
                    "si_unit": "V",
                    "source_page": 6,
                    "source_section": "4. Recommended Operating Conditions",
                    "source_quote": "VDDI: 2.7 to 5.5 V",
                },
                {
                    "doc_id": "NSI6602_Datasheet",
                    "scope_level": "FAMILY",
                    "scope_value": "ALL",
                    "spec_category": "ABSOLUTE_MAX_RATING",
                    "param_symbol": "VDDI_MAX",
                    "param_name_std": "input_supply_voltage",
                    "min_raw": -0.3,
                    "max_raw": 6.0,
                    "raw_unit": "V",
                    "si_min": -0.3,
                    "si_max": 6.0,
                    "si_unit": "V",
                    "source_page": 5,
                    "source_section": "2. Absolute Maximum Ratings",
                    "source_quote": "VDDI to GNDI: -0.3 to 6 V",
                },
                {
                    "doc_id": "NSI6602_Datasheet",
                    "scope_level": "FAMILY",
                    "scope_value": "ALL",
                    "spec_category": "INSULATION_SAFETY",
                    "param_symbol": "VISO",
                    "param_name_std": "withstand_isolation_voltage",
                    "min_raw": 3000.0,
                    "raw_unit": "Vrms",
                    "si_min": 3000.0,
                    "si_unit": "V",
                    "value_qualifier": "rms",
                    "source_page": 17,
                    "source_section": "7.1. Insulation Characteristics",
                    "source_quote": "VISO default",
                },
                {
                    "doc_id": "NSI6602_Datasheet",
                    "scope_level": "PACKAGE",
                    "scope_value": "SOW16",
                    "spec_category": "INSULATION_SAFETY",
                    "param_symbol": "VISO",
                    "param_name_std": "withstand_isolation_voltage",
                    "min_raw": 5700.0,
                    "raw_unit": "Vrms",
                    "si_min": 5700.0,
                    "si_unit": "V",
                    "value_qualifier": "rms",
                    "source_page": 17,
                    "source_section": "7.1. Insulation Characteristics",
                    "source_quote": "SOW16/14 VISO: 5700 Vrms",
                },
            ],
        )
        upsert_pin_definitions(
            self.db_path,
            [
                {
                    "doc_id": "NSI6602_Datasheet",
                    "sub_model": "ALL",
                    "package_code": "SOW16",
                    "pin_number": "12",
                    "pin_name": "NC",
                    "pin_type": "NC",
                    "source_page": 5,
                },
                {
                    "doc_id": "NSI6602_Datasheet",
                    "sub_model": "ALL",
                    "package_code": "SOP16",
                    "pin_number": "12",
                    "pin_name": "NRC",
                    "pin_type": "NC",
                    "source_page": 5,
                },
            ],
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_variant_resolution_and_abs_max_isolation(self) -> None:
        sow_specs = resolve_variant_specs(self.db_path, "NSI6602B-DSWR", exclude_abs_max=True)
        # PACKAGE 级的 5700 V 应覆盖 FAMILY 级的 3000 V，且不含 ABSOLUTE_MAX_RATING
        cats = {s["spec_category"] for s in sow_specs}
        self.assertNotIn("ABSOLUTE_MAX_RATING", cats)
        viso = [s for s in sow_specs if s["param_name_std"] == "withstand_isolation_voltage"]
        self.assertEqual(len(viso), 1)
        self.assertEqual(viso[0]["si_min"], 5700.0)
        self.assertEqual(viso[0]["scope_level"], "PACKAGE")

        # 显式查询安全裕量时可以查到 ABSOLUTE_MAX_RATING
        with_abs = resolve_variant_specs(self.db_path, "NSI6602B-DSWR", exclude_abs_max=False)
        self.assertIn("ABSOLUTE_MAX_RATING", {s["spec_category"] for s in with_abs})

    def test_list_chips_and_clear_doc(self) -> None:
        chips = list_chips(self.db_path)
        self.assertEqual(len(chips), 2)
        clear_doc_records(self.db_path, "NSI6602_Datasheet")
        self.assertEqual(list_chips(self.db_path), [])

    def test_blocks_destructive_and_multi_statement_sql(self) -> None:
        dangerous_queries = [
            "DROP TABLE spec_parameters",
            "DELETE FROM part_variants",
            "UPDATE spec_parameters SET si_max = 99",
            "INSERT INTO documents (doc_id, doc_sha256, vendor, family_name, category, total_pages) VALUES ('x','y','z','f','c',1)",
            "PRAGMA table_info(spec_parameters)",
            "SELECT * FROM part_variants; DROP TABLE part_variants;",
            "   ",
        ]
        for bad_sql in dangerous_queries:
            with self.subTest(bad_sql=bad_sql):
                with self.assertRaises(ValueError):
                    validate_readonly_sql(bad_sql)
                with self.assertRaises(ValueError):
                    execute_readonly_query(self.db_path, bad_sql)

    def test_atomic_replace_rollback_hash_guard_and_cross_doc_mpn(self) -> None:
        # 1. upsert_document 遇到 SHA-256 变更时应拒绝静默覆盖
        with self.assertRaises(ValueError):
            upsert_document(
                self.db_path,
                {
                    "doc_id": "NSI6602_Datasheet",
                    "doc_sha256": "newhash9999",
                    "vendor": "NOVOSENSE",
                    "family_name": "NSI6602",
                    "category": "Isolated Gate Driver",
                    "total_pages": 34,
                },
            )

        # 2. replace_document_bundle 中途失败（如外键/约束错误）应完整回滚，旧数据毫发无损
        with self.assertRaises(Exception):
            replace_document_bundle(
                self.db_path,
                {
                    "doc_id": "NSI6602_Datasheet",
                    "doc_sha256": "newhash9999",
                    "vendor": "NOVOSENSE",
                    "family_name": "NSI6602",
                    "category": "Isolated Gate Driver",
                    "total_pages": 34,
                },
                [
                    {
                        "mpn": "NSI6602B-DSWR",
                        "doc_id": "NSI6602_Datasheet",
                        "sub_model": "NSI6602B",
                        "package_code": "SOW16",
                    }
                ],
                [
                    {
                        "doc_id": "NSI6602_Datasheet",
                        "scope_level": "BAD_LEVEL",  # 故意触发 CHECK 约束失败
                        "scope_value": "ALL",
                        "spec_category": "ELECTRICAL_CHAR",
                        "param_name_std": "broken",
                        "source_page": 1,
                        "source_section": "Sec",
                        "source_quote": "q",
                    }
                ],
                [],
            )
        # 回滚后旧版哈希与 2 个变体依然完好
        docs = execute_readonly_query(self.db_path, "SELECT doc_sha256 FROM documents WHERE doc_id='NSI6602_Datasheet'")
        self.assertEqual(docs[0]["doc_sha256"], "deadbeef1234")
        self.assertEqual(len(list_chips(self.db_path)), 2)

        # 3. 跨文档 MPN 冲突拒绝
        with self.assertRaises(ValueError):
            replace_document_bundle(
                self.db_path,
                {
                    "doc_id": "OTHER_DOC",
                    "doc_sha256": "otherhash",
                    "vendor": "NOVOSENSE",
                    "family_name": "OTHER",
                    "category": "Driver",
                    "total_pages": 10,
                },
                [
                    {
                        "mpn": "NSI6602B-DSWR",  # 已属于 NSI6602_Datasheet
                        "doc_id": "OTHER_DOC",
                        "sub_model": "OTHER",
                        "package_code": "SOW16",
                    }
                ],
                [],
                [],
            )

    def test_dual_power_domains_scope_conflict_categories_and_max_rows(self) -> None:
        # 1. 同名但不同 param_symbol 的双电源域（VDD1 vs VDD2）应两条都保留
        insert_spec_parameters(
            self.db_path,
            [
                {
                    "doc_id": "NSI6602_Datasheet",
                    "scope_level": "FAMILY",
                    "scope_value": "ALL",
                    "spec_category": "RECOMMENDED_OPERATING",
                    "param_symbol": "VDD1",
                    "param_name_std": "supply_voltage",
                    "min_raw": 2.5,
                    "max_raw": 5.5,
                    "raw_unit": "V",
                    "test_conditions": '{"Ta": "25C", "VDD": "5V"}',
                    "source_page": 6,
                    "source_section": "4. Recommended",
                    "source_quote": "VDD1 2.5~5.5V",
                },
                {
                    "doc_id": "NSI6602_Datasheet",
                    "scope_level": "FAMILY",
                    "scope_value": "ALL",
                    "spec_category": "RECOMMENDED_OPERATING",
                    "param_symbol": "VDD2",
                    "param_name_std": "supply_voltage",
                    "min_raw": 3.0,
                    "max_raw": 25.0,
                    "raw_unit": "V",
                    "test_conditions": '{"VDD": "5V", "Ta": "25C"}',
                    "source_page": 6,
                    "source_section": "4. Recommended",
                    "source_quote": "VDD2 3~25V",
                },
                # 2. SUB_MODEL 与 PACKAGE 同级异值冲突：应两条保留且 conflict=True
                {
                    "doc_id": "NSI6602_Datasheet",
                    "scope_level": "SUB_MODEL",
                    "scope_value": "NSI6602B",
                    "spec_category": "ELECTRICAL_CHAR",
                    "param_symbol": "RJA_CUSTOM",
                    "param_name_std": "custom_thermal",
                    "typ_raw": 110.0,
                    "raw_unit": "°C/W",
                    "source_page": 7,
                    "source_section": "6. Electrical",
                    "source_quote": "NSI6602B 110",
                },
                {
                    "doc_id": "NSI6602_Datasheet",
                    "scope_level": "PACKAGE",
                    "scope_value": "SOW16",
                    "spec_category": "ELECTRICAL_CHAR",
                    "param_symbol": "RJA_CUSTOM",
                    "param_name_std": "custom_thermal",
                    "typ_raw": 97.0,
                    "raw_unit": "°C/W",
                    "source_page": 7,
                    "source_section": "6. Electrical",
                    "source_quote": "SOW16 97",
                },
            ],
        )
        res = resolve_variant_specs(self.db_path, "NSI6602B-DSWR", exclude_abs_max=True)
        vdds = [s for s in res if s["param_name_std"] == "supply_voltage"]
        self.assertEqual({s["param_symbol"] for s in vdds}, {"VDD1", "VDD2"})
        conflicts = [s for s in res if s["param_symbol"] == "RJA_CUSTOM"]
        self.assertEqual(len(conflicts), 2)
        self.assertTrue(all(s["conflict"] for s in conflicts))

        # 写入明确 MPN 行后应消解冲突
        insert_spec_parameters(
            self.db_path,
            [
                {
                    "doc_id": "NSI6602_Datasheet",
                    "scope_level": "MPN",
                    "scope_value": "NSI6602B-DSWR",
                    "spec_category": "ELECTRICAL_CHAR",
                    "param_symbol": "RJA_CUSTOM",
                    "param_name_std": "custom_thermal",
                    "typ_raw": 99.0,
                    "raw_unit": "°C/W",
                    "source_page": 7,
                    "source_section": "6. Electrical",
                    "source_quote": "MPN exact 99",
                }
            ],
        )
        res_after = resolve_variant_specs(self.db_path, "NSI6602B-DSWR", categories=["RECOMMENDED_OPERATING", "ELECTRICAL_CHAR"])
        resolved_custom = [s for s in res_after if s["param_symbol"] == "RJA_CUSTOM"]
        self.assertEqual(len(resolved_custom), 1)
        self.assertEqual(resolved_custom[0]["typ_raw"], 99.0)
        self.assertFalse(resolved_custom[0]["conflict"])

        # categories 精确筛选
        rec_only = resolve_variant_specs(self.db_path, "NSI6602B-DSWR", categories=["RECOMMENDED_OPERATING"])
        self.assertTrue(all(s["spec_category"] == "RECOMMENDED_OPERATING" for s in rec_only))

        # max_rows 截断上限
        limited = execute_readonly_query(self.db_path, "SELECT mpn FROM part_variants", max_rows=1)
        self.assertEqual(len(limited), 1)

    def test_expand_pin_numbers_and_schema_validators(self) -> None:
        self.assertEqual(expand_pin_numbers("7，12, 13"), ["7", "12", "13"])
        self.assertEqual(expand_pin_numbers("A1"), ["A1"])
        self.assertEqual(expand_pin_numbers("EP"), ["EP"])
        self.assertEqual(expand_pin_numbers("/"), [])

        with self.assertRaises(ValueError):
            SpecParameter(
                doc_id="D1",
                scope_level="FAMILY",
                scope_value="NSI8220",  # FAMILY 禁止非 ALL
                spec_category="RECOMMENDED_OPERATING",
                param_name_std="supply_voltage",
                source_page=1,
                source_section="4. Recommended",
                source_quote="VDD",
            )
        sp = SpecParameter(
            doc_id="D1",
            scope_level="FAMILY",
            scope_value="ALL",
            spec_category="RECOMMENDED_OPERATING",
            param_name_std="supply_voltage",
            test_conditions='{"b": 2, "a": 1}',
            source_page=1,
            source_section="4. Recommended",
            source_quote="VDD",
        )
        self.assertEqual(sp.test_conditions, '{"a": 1, "b": 2}')

    def test_replace_document_bundle_skips_manual_errata_by_default(self) -> None:
        doc_data = {
            "doc_id": "NSI822x_Datasheet",
            "doc_sha256": DIGITAL,
            "vendor": "NOVOSENSE",
            "family_name": "NSI822x",
            "category": "Digital Isolator",
            "revision": "2.0",
            "total_pages": 34,
        }
        variants = [
            {
                "mpn": "NSI8220N0-DSPR",
                "doc_id": "NSI822x_Datasheet",
                "sub_model": "NSI8220",
                "package_code": "SOP8",
            }
        ]
        specs = [
            {
                "doc_id": "NSI822x_Datasheet",
                "scope_level": "FAMILY",
                "scope_value": "ALL",
                "spec_category": "RECOMMENDED_OPERATING",
                "param_symbol": "VDD",
                "param_name_std": "supply_voltage",
                "min_raw": 2.5,
                "max_raw": 5.5,
                "raw_unit": "V",
                "si_min": 2.5,
                "si_max": 5.5,
                "si_unit": "V",
                "source_page": 5,
                "source_section": "4. Recommended",
                "source_quote": "VDD 2.5 to 5.5 V",
            }
        ]

        # 默认 apply_manual_errata=False，不应注入 reviewed_specs 硬编码勘误行
        replace_document_bundle(self.db_path, doc_data, variants, specs, [])
        auto_rows = execute_readonly_query(
            self.db_path,
            "SELECT param_symbol, typ_raw, max_raw FROM spec_parameters WHERE doc_id='NSI822x_Datasheet' AND source_page=8",
        )
        self.assertEqual(auto_rows, [])

        # 显式开启 apply_manual_errata=True 时才写入人工复核勘误
        replace_document_bundle(self.db_path, doc_data, variants, specs, [], apply_manual_errata=True)
        errata_rows = execute_readonly_query(
            self.db_path,
            "SELECT param_symbol, typ_raw, max_raw FROM spec_parameters WHERE doc_id='NSI822x_Datasheet' AND source_page=8 ORDER BY param_symbol",
        )
        self.assertEqual(len(errata_rows), 2)
        self.assertEqual(errata_rows[0]["param_symbol"], "IDD1(100M)")
        self.assertEqual((errata_rows[0]["typ_raw"], errata_rows[0]["max_raw"]), (1.87, 2.52))


if __name__ == "__main__":
    unittest.main()
