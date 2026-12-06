"""使用本地 Microsoft Edge Headless 渲染项目高清系统架构图 docs/architecture.png。"""

import subprocess
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_PNG = PROJECT_ROOT / "docs" / "architecture.png"
EDGE_PATH = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")

HTML_CONTENT = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    width: 1520px;
    height: 920px;
    background: #f8fafc;
    font-family: "Microsoft YaHei", "PingFang SC", "Segoe UI", sans-serif;
    color: #0f172a;
    padding: 26px 30px;
    overflow: hidden;
  }
  .canvas {
    width: 100%;
    height: 100%;
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 14px;
    padding: 22px 26px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
  }
  .header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    border-bottom: 2px solid #1b365d;
    padding-bottom: 12px;
  }
  .header-title {
    font-size: 23px;
    font-weight: 800;
    color: #1b365d;
    letter-spacing: 0.4px;
  }
  .header-sub {
    font-size: 13.5px;
    color: #475569;
    margin-top: 3px;
  }
  .badge-group { display: flex; gap: 8px; }
  .badge {
    font-size: 12px;
    font-weight: 700;
    padding: 5px 11px;
    border-radius: 20px;
    background: #eef4ff;
    color: #1d4ed8;
    border: 1px solid #bfdbfe;
  }
  .badge.green { background: #ecfdf5; color: #047857; border-color: #a7f3d0; }

  .main-grid {
    display: grid;
    grid-template-columns: 1fr 24px 1.28fr 24px 0.92fr;
    align-items: stretch;
    gap: 0;
    flex: 1;
    margin: 14px 0;
  }
  .panel {
    border-radius: 10px;
    padding: 14px 16px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .panel-etl { background: #f8fafc; border: 1.5px solid #94a3b8; }
  .panel-online { background: #eff6ff; border: 1.5px solid #3b82f6; }
  .panel-guard { background: #fefce8; border: 1.5px solid #eab308; }

  .panel-title {
    font-size: 15px;
    font-weight: 800;
    color: #0f172a;
    display: flex;
    align-items: center;
    gap: 7px;
    padding-bottom: 6px;
    border-bottom: 1px dashed rgba(15, 23, 42, 0.2);
  }
  .box {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    padding: 10px 12px;
  }
  .box-head {
    font-size: 13px;
    font-weight: 700;
    color: #1e293b;
    margin-bottom: 4px;
  }
  .box-body {
    font-size: 11.8px;
    color: #475569;
    line-height: 1.5;
  }
  .code-pill {
    display: inline-block;
    background: #f1f5f9;
    color: #0f172a;
    border: 1px solid #cbd5e1;
    border-radius: 4px;
    padding: 0 5px;
    font-family: Consolas, monospace;
    font-size: 11px;
    font-weight: 600;
  }
  .split-two {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
  }
  .arrow-col {
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 22px;
    font-weight: 900;
    color: #2563eb;
  }
  .down-arrow {
    text-align: center;
    font-size: 14px;
    font-weight: 800;
    color: #475569;
    margin: -4px 0;
  }
  .guard-item {
    background: #ffffff;
    border-left: 4px solid #d97706;
    border-top: 1px solid #fde68a;
    border-right: 1px solid #fde68a;
    border-bottom: 1px solid #fde68a;
    border-radius: 6px;
    padding: 8px 10px;
  }
  .guard-title {
    font-size: 12.5px;
    font-weight: 700;
    color: #92400e;
    margin-bottom: 2px;
  }
  .guard-desc {
    font-size: 11.3px;
    color: #451a03;
    line-height: 1.42;
  }

  .footer-strip {
    background: #0f172a;
    color: #f8fafc;
    border-radius: 10px;
    padding: 12px 18px;
    display: grid;
    grid-template-columns: 1.1fr repeat(4, 1fr);
    gap: 12px;
    align-items: center;
  }
  .kpi-title {
    font-size: 13px;
    font-weight: 700;
    color: #93c5fd;
    line-height: 1.4;
  }
  .kpi-sub {
    font-size: 11px;
    color: #cbd5e1;
    margin-top: 2px;
  }
  .kpi-card {
    background: rgba(255, 255, 255, 0.08);
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 8px;
    padding: 7px 10px;
  }
  .kpi-val {
    font-size: 18px;
    font-weight: 800;
    color: #34d399;
  }
  .kpi-lbl {
    font-size: 11px;
    color: #e2e8f0;
    margin-top: 2px;
  }
</style>
</head>
<body>
<div class="canvas">
  <div class="header">
    <div>
      <div class="header-title">芯片 Datasheet 智能解析与选型助手 · V3 神经符号混合检索系统架构</div>
      <div class="header-sub">面向纳芯微（NOVOSENSE）公开数据手册：离线四层结构化入库 + 在线只读 Text-to-SQL / 混合检索互补 + 五道防幻觉护栏</div>
    </div>
    <div class="badge-group">
      <span class="badge">LLM: Qwen3-30B-A3B</span>
      <span class="badge">VL-OCR: Qwen3-VL-30B</span>
      <span class="badge">Emb/Rerank: BGE-M3 / v2-m3</span>
      <span class="badge green">Blind Judge: DeepSeek-V3</span>
    </div>
  </div>

  <div class="main-grid">
    <!-- Left: Offline ETL -->
    <div class="panel panel-etl">
      <div class="panel-title">① 离线解析与双库入库管线（Offline ETL）</div>

      <div class="box">
        <div class="box-head">公开数据源（9 份纳芯微 Datasheet PDF）</div>
        <div class="box-body">涵盖数字隔离器（NSI822x / NSI824x）、隔离驱动（NSI6601 / NSI6602 / NSI6611）、隔离运放（NSI1300 / NSI1311）、隔离 CAN（NSI1042-Q1）与电流传感器（NSM2013）</div>
      </div>

      <div class="down-arrow">▼</div>

      <div class="box">
        <div class="box-head">版式感知解析 + 跨页表格拼接 + 视觉 OCR</div>
        <div class="box-body">
          • <span class="code-pill">PyMuPDF</span> TOC 路由排除纯曲线图页与机械尺寸页<br/>
          • <b>4 规则跨页表拼接</b>（表序号延续 / 重复表头去重 / 表底脚注回填）<br/>
          • <span class="code-pill">Qwen3-VL-30B</span> 复杂表转 HTML + <span class="code-pill">Pint</span> SI 单位归一化
        </div>
      </div>

      <div class="down-arrow">▼</div>

      <div class="split-two">
        <div class="box">
          <div class="box-head">SQLite 四层规格库</div>
          <div class="box-body">
            • <span class="code-pill">documents</span>: <b>9</b> 份手册<br/>
            • <span class="code-pill">part_variants</span>: <b>77</b> 料号<br/>
            • <span class="code-pill">spec_parameters</span>: <b>1,557</b> 条<br/>
            • <span class="code-pill">pin_definitions</span>: <b>223</b> 条
          </div>
        </div>
        <div class="box">
          <div class="box-head">ChromaDB 双索引向量库</div>
          <div class="box-body">
            • V1 固定切片: <b>184</b> 块<br/>
            • V2 层次切片: <b>662</b> 块<br/>
            • 分块硬守卫 &lt; 4,000 Tok<br/>
            • 页码区间精准元数据绑定
          </div>
        </div>
      </div>
    </div>

    <div class="arrow-col">➔</div>

    <!-- Center: Online V3 Engine -->
    <div class="panel panel-online">
      <div class="panel-title">② 在线 V3 神经符号双路检索引擎（Online V3 Engine）</div>

      <div class="box">
        <div class="box-head">1. 结构化意图与约束抽取（QueryPlan JSON + Pint）</div>
        <div class="box-body">识别芯片家族/封装/参数关键字/数值不等式约束并换算 SI 标准值；<span class="code-pill">_EXPLICIT_CURVE_CUE_RE</span> 精准判定纯曲线读数意图防误触发。</div>
      </div>

      <div class="down-arrow">▼</div>

      <div class="split-two">
        <div class="box">
          <div class="box-head">2A. 只读 Text-to-SQL 精确路</div>
          <div class="box-body">
            • 正则拦截写操作（<span class="code-pill">?mode=ro</span> URI）<br/>
            • 报错/零命中 <b>最多 2 次自纠错</b><br/>
            • 条件+范围打分 + <b>按 doc_id 均衡配额</b><br/>
            • 默认物理排除 <span class="code-pill">ABSOLUTE_MAX_RATING</span>
          </div>
        </div>
        <div class="box">
          <div class="box-head">2B. 全路径 V2 混合检索补充</div>
          <div class="box-body">
            • <b>BGE-M3</b> 稠密召回 + <b>BM25</b> 词法召回<br/>
            • <b>RRF (k=60)</b> 融合 + <b>bge-reranker-v2-m3</b><br/>
            • 捕获工作模式/引脚行为/表底脚注原文<br/>
            • 单文档 Top-5 / 多文档逐 doc Top-3 去重
          </div>
        </div>
      </div>

      <div class="down-arrow">▼</div>

      <div class="box">
        <div class="box-head">3. 安全裕量卡片注入 + 综合合成 + 前端交互</div>
        <div class="box-body">
          独立查询 <span class="code-pill">fetch_safety_margin_card()</span> 作为警告上下文与规范值对照注入；<span class="code-pill">Streamlit</span> 展示路由模式、只读 SQL、安全卡片、横向对比矩阵（CSV 导出）与真实页码引用。
        </div>
      </div>
    </div>

    <div class="arrow-col">➔</div>

    <!-- Right: 5 Anti-Hallucination Guardrails -->
    <div class="panel panel-guard">
      <div class="panel-title">③ 五道工业级防幻觉护栏</div>

      <div class="guard-item">
        <div class="guard-title">护栏 1：绝对极限值物理隔离</div>
        <div class="guard-desc">SQL 查询硬隔离推荐范围与 <span class="code-pill">ABSOLUTE_MAX_RATING</span>，极限值仅作风险警告卡片展示，严禁当作长期工作值。</div>
      </div>

      <div class="guard-item">
        <div class="guard-title">护栏 2：多变体层级消解优先</div>
        <div class="guard-desc">按 <span class="code-pill">MPN &gt; SUB_MODEL=PACKAGE &gt; FAMILY</span> 合并规格，同级异值显式标冲突，防同手册不同封装/后缀串行。</div>
      </div>

      <div class="guard-item">
        <div class="guard-title">护栏 3：特性曲线图主动拒答</div>
        <div class="guard-desc">命中降额曲线/典型特性图坐标读值时剥离基准值表并强拒答，直接指引查阅真实 <span class="code-pill">[文件名, P.X]</span> 与图号。</div>
      </div>

      <div class="guard-item">
        <div class="guard-title">护栏 4：只读 SQL + SI 单位防越权</div>
        <div class="guard-desc">禁写关键词拦截与单条 SELECT 强校验，kV/mV/ns/μs 自动换算 SI 基数，彻底消除量纲错配。</div>
      </div>

      <div class="guard-item">
        <div class="guard-title">护栏 5：零 Token 后置 Verifier</div>
        <div class="guard-desc">正则+库表核验占位符、越界/未召回页码与虚构料号，不通过自动触发 1 次定向自修正（实测通过率 100%）。</div>
      </div>
    </div>
  </div>

  <!-- Bottom Metrics Strip -->
  <div class="footer-strip">
    <div>
      <div class="kpi-title">20 题 / 80 原子声明 跨模型盲审实测</div>
      <div class="kpi-sub">V1 (53.8%) → V2 (71.2%) → V3.0 (72.5%) → V3.1 (85.0%)</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-val">85.0% (+31.2 pp)</div>
      <div class="kpi-lbl">Atomic Faithfulness（相对 V1 净提升）</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-val">70.0% (14/20)</div>
      <div class="kpi-lbl">Exact 4/4 全对率（V1 为 30.0%）</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-val">0.0% / 100.0%</div>
      <div class="kpi-lbl">Abs-Max 混淆率 / Verifier 通过率</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-val">89.5% / 24→10</div>
      <div class="kpi-lbl">Gold Page Recall / E1-E8 错误收敛</div>
    </div>
  </div>
</div>
</body>
</html>
"""


def build_diagram() -> Path:
    if not EDGE_PATH.exists():
        raise FileNotFoundError(f"未找到 Edge 浏览器: {EDGE_PATH}")

    OUTPUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as tmp:
        tmp.write(HTML_CONTENT)
        tmp_path = Path(tmp.name)

    try:
        cmd = [
            str(EDGE_PATH),
            "--headless",
            "--disable-gpu",
            "--hide-scrollbars",
            f"--screenshot={OUTPUT_PNG.resolve()}",
            "--window-size=1520,920",
            "--force-device-scale-factor=2",
            tmp_path.resolve().as_uri(),
        ]
        subprocess.run(cmd, check=True, timeout=60)
    finally:
        tmp_path.unlink(missing_ok=True)

    return OUTPUT_PNG


if __name__ == "__main__":
    out = build_diagram()
    print(f"架构图已生成: {out} ({out.stat().st_size / 1024:.1f} KB)")
