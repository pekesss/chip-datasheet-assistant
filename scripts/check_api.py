"""OpenAI 兼容接口（默认硅基流动 SiliconFlow）Chat + Embedding 双通道连通性检测脚本。"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from openai import OpenAI  # noqa: E402
from src.config import (  # noqa: E402
    EMBEDDING_DIMENSIONS,
    EMBEDDING_MODEL,
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_MODEL,
)


def main() -> int:
    if not LLM_API_KEY or LLM_API_KEY.startswith("your_"):
        print("ERROR: 未检测到有效的 SILICONFLOW_API_KEY。")
        print(
            f"请打开 {PROJECT_ROOT / '.env'}，将 your_siliconflow_api_key_here "
            "替换为你的真实 sk-... Key 并保存。"
        )
        return 1

    print(f"Base URL : {LLM_BASE_URL}")
    print(f"Chat     : {LLM_MODEL}")
    print(f"Embedding: {EMBEDDING_MODEL} (expected dim={EMBEDDING_DIMENSIONS})")

    client = OpenAI(api_key=LLM_API_KEY, base_url=LLM_BASE_URL)

    # 1. Chat 接口连通性测试
    chat_resp = client.chat.completions.create(
        model=LLM_MODEL,
        messages=[{"role": "user", "content": "请只回复：接口连接成功"}],
        max_tokens=32,
        temperature=0,
    )
    reply = (chat_resp.choices[0].message.content or "").strip()
    usage = chat_resp.usage
    print(f"[Chat OK] 回复: {reply}")
    if usage is not None:
        print(
            f"[Chat Usage] prompt={usage.prompt_tokens}, "
            f"completion={usage.completion_tokens}, total={usage.total_tokens}"
        )

    # 2. Embedding 接口连通性测试（仅对支持自定义维度的模型传 dimensions）
    emb_kwargs = {
        "model": EMBEDDING_MODEL,
        "input": "NSi8220 dual-channel digital isolator",
    }
    if any(k in EMBEDDING_MODEL for k in ("text-embedding-", "Qwen3-Embedding")):
        emb_kwargs["dimensions"] = EMBEDDING_DIMENSIONS

    emb_resp = client.embeddings.create(**emb_kwargs)
    vec = emb_resp.data[0].embedding
    print(f"[Embedding OK] 返回向量维度: {len(vec)}")

    print("API_CHECK_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
