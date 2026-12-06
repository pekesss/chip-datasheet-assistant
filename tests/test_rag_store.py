"""纯离线单元测试：V1 固定切片页码追踪、V2 Markdown 章节切片与 <4000 Token 守卫、BM25 分词与 RRF 融合。"""

import unittest

from src.config import DATASHEETS_DIR
from src.rag_store import (
    _split_long_block,
    chunk_pdf_v1_fixed,
    chunk_pdf_v2_markdown,
    enforce_token_guard,
    estimate_tokens,
    rrf_fuse,
    tokenize_for_bm25,
)


class TestRagStoreOffline(unittest.TestCase):
    """验证 V1/V2 切片、Token 硬守卫、半导体 BM25 分词及 RRF 融合。"""

    def test_v1_fixed_chunking_tracks_pages_and_overlap(self) -> None:
        nsi1311 = DATASHEETS_DIR / "NSI1311_Datasheet.pdf"
        if not nsi1311.exists():
            self.skipTest("缺少 NSI1311_Datasheet.pdf")
        chunks = chunk_pdf_v1_fixed(nsi1311, chunk_chars=2200, overlap_chars=440)
        self.assertGreater(len(chunks), 5)
        self.assertEqual(chunks[0]["page_start"], 1)
        self.assertGreaterEqual(chunks[-1]["page_end"], 10)
        # 相邻块应存在文本重叠（440 字符窗重叠）
        tail_first = chunks[0]["text"][-120:]
        self.assertIn(tail_first[:60], chunks[1]["text"])

    def test_v2_markdown_chunking_enforces_token_guard(self) -> None:
        nsi1311 = DATASHEETS_DIR / "NSI1311_Datasheet.pdf"
        if nsi1311.exists():
            chunks = chunk_pdf_v2_markdown(nsi1311, max_chunk_tokens=1100, hard_max_tokens=3500)
            self.assertGreater(len(chunks), 5)
            for ch in chunks:
                tok = estimate_tokens(ch["text"])
                self.assertLessEqual(tok, 3500)
                self.assertIn("[Document: NSI1311_Datasheet.pdf", ch["text"])

        # 超长合成无换行与多行 Markdown 均必须被硬守卫压在 3500 Token 内
        huge_lines = "\n".join(f"| Param{i} | Sym{i} | 1.0 | 2.0 | 3.0 | mA |" for i in range(450))
        parts = _split_long_block(huge_lines, max_tokens=1000)
        self.assertGreaterEqual(len(parts), 3)
        for p in parts:
            self.assertLessEqual(estimate_tokens(p), 1000)

        no_newline_huge = "NSI6602B-DSWR 5700Vrms " * 1200
        guarded = enforce_token_guard(no_newline_huge, max_tokens=3500)
        self.assertLessEqual(estimate_tokens(guarded), 3500)
        self.assertGreater(len(guarded), 1000)

    def test_bm25_tokenizer_handles_part_numbers_and_chinese(self) -> None:
        toks = tokenize_for_bm25("NSI6602B-DSWR 的 SOP16 封装隔离耐压 5.7kVrms 热阻")
        self.assertIn("nsi6602b-dswr", toks)
        self.assertIn("nsi6602b", toks)
        self.assertIn("dswr", toks)
        self.assertIn("sop16", toks)
        self.assertIn("5.7kvrms", toks)
        self.assertIn("耐压", toks)
        self.assertIn("热阻", toks)

    def test_rrf_fusion_boosts_dual_hit_documents(self) -> None:
        dense = [
            {"id": "d1", "text": "only dense top 1", "source_file": "a.pdf", "page_start": 1, "page_end": 1},
            {"id": "d_both", "text": "both rank 2", "source_file": "b.pdf", "page_start": 2, "page_end": 2},
        ]
        bm25 = [
            {"id": "b1", "text": "only bm25 top 1", "source_file": "c.pdf", "page_start": 3, "page_end": 3},
            {"id": "d_both", "text": "both rank 2", "source_file": "b.pdf", "page_start": 2, "page_end": 2},
        ]
        fused = rrf_fuse(dense, bm25, k=60, top_n=5)
        self.assertEqual(fused[0]["id"], "d_both")
        self.assertEqual(fused[0]["dense_rank"], 2)
        self.assertEqual(fused[0]["bm25_rank"], 2)


if __name__ == "__main__":
    unittest.main()
