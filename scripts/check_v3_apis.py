"""V3 三项核心接口冒烟测试脚本（默认适配硅基流动 SiliconFlow，严禁打印真实 API Key）。"""

import base64
import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pymupdf  # noqa: E402
import requests  # noqa: E402
from bs4 import BeautifulSoup  # noqa: E402
from openai import OpenAI  # noqa: E402

from src.config import (  # noqa: E402
    DATASHEETS_DIR,
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_MODEL,
    OCR_MODEL,
    RERANK_MODEL,
    RERANK_URL,
)


def test_structured_json_schema(client: OpenAI) -> bool:
    """Test 1: 结构化 JSON 抽取（优先 json_schema strict，不支持时回退 json_object）。"""
    print(f"\n=== Test 1: {LLM_MODEL} (Structured JSON) ===")
    t0 = time.perf_counter()
    schema = {
        "type": "object",
        "properties": {
            "part_number": {"type": "string"},
            "rec_vdd_min_v": {"type": "number"},
            "rec_vdd_max_v": {"type": "number"},
            "abs_max_vdd_v": {"type": "number"},
        },
        "required": ["part_number", "rec_vdd_min_v", "rec_vdd_max_v", "abs_max_vdd_v"],
        "additionalProperties": False,
    }
    messages = [
        {
            "role": "system",
            "content": (
                "Extract chip power supply limits strictly as JSON with keys: "
                "part_number, rec_vdd_min_v, rec_vdd_max_v, abs_max_vdd_v."
            ),
        },
        {
            "role": "user",
            "content": "NSI8220 recommended VDD is 2.5V to 5.5V, absolute max is 6.5V.",
        },
    ]

    extra_kwargs = {}
    if "dashscope" in LLM_BASE_URL.lower():
        extra_kwargs["extra_body"] = {"enable_thinking": False}

    mode_used = "json_schema(strict=True)"
    try:
        resp = client.chat.completions.create(
            model=LLM_MODEL,
            temperature=0,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "chip_probe",
                    "strict": True,
                    "schema": schema,
                },
            },
            messages=messages,
            **extra_kwargs,
        )
    except Exception as exc:
        print(f"json_schema fallback triggered ({exc})")
        mode_used = "json_object"
        resp = client.chat.completions.create(
            model=LLM_MODEL,
            temperature=0,
            response_format={"type": "json_object"},
            messages=messages,
            **extra_kwargs,
        )

    elapsed = time.perf_counter() - t0
    raw = resp.choices[0].message.content or ""
    data = json.loads(raw)
    ok = (
        data.get("part_number") == "NSI8220"
        and data.get("rec_vdd_min_v") == 2.5
        and data.get("rec_vdd_max_v") == 5.5
        and data.get("abs_max_vdd_v") == 6.5
    )
    usage = resp.usage
    usage_str = (
        f"prompt={usage.prompt_tokens}, completion={usage.completion_tokens}, total={usage.total_tokens}"
        if usage
        else "N/A"
    )
    print(f"Mode   : {mode_used} | Elapsed: {elapsed:.2f}s | Usage: {usage_str}")
    print(f"Output : {json.dumps(data, ensure_ascii=False)}")
    print(f"Result : {'PASS' if ok else 'FAIL'}")
    return ok


def test_vl_ocr_table(client: OpenAI) -> bool:
    """Test 2: 视觉 OCR 模型裁剪 NSI822x 第 4 页真实表格转 HTML <table>。"""
    print(f"\n=== Test 2: {OCR_MODEL} (NSI822x P.4 table crop -> HTML) ===")
    pdf_path = DATASHEETS_DIR / "NSI822x_Datasheet.pdf"
    if not pdf_path.exists():
        print(f"FAIL: missing {pdf_path}")
        return False

    with pymupdf.open(str(pdf_path)) as doc:
        page = doc[3]  # Page 4: Absolute Maximum Ratings
        rect = page.rect
        clip = pymupdf.Rect(
            rect.x0,
            rect.y0 + rect.height * 0.08,
            rect.x1,
            rect.y0 + rect.height * 0.78,
        )
        try:
            tables = page.find_tables()
            if tables and tables.tables:
                tb = tables.tables[0].bbox
                clip = pymupdf.Rect(
                    max(rect.x0, tb[0] - 12),
                    max(rect.y0, tb[1] - 28),
                    min(rect.x1, tb[2] + 12),
                    min(rect.y1, tb[3] + 12),
                )
        except Exception:
            pass
        pix = page.get_pixmap(dpi=200, clip=clip)
        png_bytes = pix.tobytes("png")

    b64 = base64.b64encode(png_bytes).decode("ascii")
    data_url = f"data:image/png;base64,{b64}"
    print(f"Cropped PNG: {pix.width}x{pix.height} px ({len(png_bytes)} bytes)")

    t0 = time.perf_counter()
    resp = client.chat.completions.create(
        model=OCR_MODEL,
        max_tokens=2048,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": data_url}},
                    {
                        "type": "text",
                        "text": (
                            "请精确识别图中的表格，严格使用标准 HTML <table>、<thead>、<tbody>、"
                            "<tr>、<th>、<td> 标签输出完整表格（保留合并单元格 rowspan/colspan）。"
                            "不要输出多余解释文字。"
                        ),
                    },
                ],
            }
        ],
    )
    elapsed = time.perf_counter() - t0
    html_text = resp.choices[0].message.content or ""
    soup = BeautifulSoup(html_text, "lxml")
    table = soup.find("table")
    rows = table.find_all("tr") if table else []
    max_cols = max((len(r.find_all(["th", "td"])) for r in rows), default=0)
    has_key_nums = ("6.5" in html_text) and ("125" in html_text)
    ok = table is not None and len(rows) >= 4 and has_key_nums

    usage = resp.usage
    usage_str = (
        f"prompt={usage.prompt_tokens}, completion={usage.completion_tokens}, total={usage.total_tokens}"
        if usage
        else "N/A"
    )
    print(f"Elapsed: {elapsed:.2f}s | Usage: {usage_str}")
    print(f"Parsed HTML Table: rows={len(rows)}, max_cols={max_cols}, key_nums(6.5 & 125)={has_key_nums}")
    print(f"Result : {'PASS' if ok else 'FAIL'}")
    return ok


def test_rerank() -> bool:
    """Test 3: Rerank 重排接口连通性与排序验证。"""
    print(f"\n=== Test 3: {RERANK_MODEL} ===")
    query = "NSi6602 SOP16 封装隔离耐压是多少？"
    docs = [
        "NSi8220 is a dual-channel digital isolator supporting 2.5V to 5.5V supply voltage.",
        "NSi6602 provides 3000 Vrms isolation in SOP16 package and up to 5700 Vrms in SOW16/SOW14 packages.",
        "NSM2013 integrates a 0.85 mOhm primary conductor for Hall-effect current sensing.",
    ]
    headers = {
        "Authorization": f"Bearer {LLM_API_KEY}",
        "Content-Type": "application/json",
    }

    t0 = time.perf_counter()
    payload = {
        "model": RERANK_MODEL,
        "query": query,
        "documents": docs,
        "top_n": 2,
        "return_documents": True,
    }
    resp = requests.post(RERANK_URL, headers=headers, json=payload, timeout=20)
    elapsed = time.perf_counter() - t0
    if resp.status_code == 200:
        body = resp.json()
        results = body.get("results", [])
        top_idx = results[0].get("index") if results else None
        top_score = results[0].get("relevance_score") if results else None
        usage = body.get("meta") or body.get("usage")
        print(f"Endpoint: {RERANK_URL}")
        print(f"Elapsed : {elapsed:.2f}s | Usage: {usage}")
        print(f"Top-1   : index={top_idx}, score={top_score}")
        ok = top_idx == 1
        print(f"Result  : {'PASS' if ok else 'FAIL'}")
        return ok

    print(f"Endpoint returned HTTP {resp.status_code}: {resp.text[:300]}")
    print("Result  : FAIL")
    return False


def main() -> int:
    if not LLM_API_KEY or LLM_API_KEY.startswith("your_"):
        print("ERROR: 未检测到有效的 SILICONFLOW_API_KEY。")
        print(
            f"请打开 {PROJECT_ROOT / '.env'}，将 your_siliconflow_api_key_here "
            "替换为你的真实 sk-... Key 并保存。"
        )
        return 1

    client = OpenAI(api_key=LLM_API_KEY, base_url=LLM_BASE_URL)
    r1 = test_structured_json_schema(client)
    r2 = test_vl_ocr_table(client)
    r3 = test_rerank()

    print("\n=== Summary ===")
    print(f"Structured JSON ({LLM_MODEL}): {'PASS' if r1 else 'FAIL'}")
    print(f"VL OCR Table    ({OCR_MODEL}): {'PASS' if r2 else 'FAIL'}")
    print(f"Rerank          ({RERANK_MODEL}): {'PASS' if r3 else 'FAIL'}")
    if r1 and r2 and r3:
        print("V3_APIS_ALL_PASSED")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
