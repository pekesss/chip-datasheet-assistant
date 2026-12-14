"""Apple Human Interface Guidelines (HIG) 视觉设计系统与组件渲染器。"""

import html
from typing import Iterable, Tuple

import streamlit as st

_APPLE_CSS = """
<style>
:root {
  --apple-bg: #F5F5F7;
  --apple-surface: #FFFFFF;
  --apple-sidebar: #FBFBFD;
  --apple-ink: #1D1D1F;
  --apple-muted: #6E6E73;
  --apple-blue: #0071E3;
  --apple-blue-hover: #0077ED;
  --apple-border: rgba(0, 0, 0, 0.07);
  --apple-shadow: 0 2px 12px rgba(0, 0, 0, 0.035);
}

html, body, [class*="css"], .stApp {
  font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "PingFang SC", "Helvetica Neue", "Microsoft YaHei", sans-serif;
  color: var(--apple-ink);
  -webkit-font-smoothing: antialiased;
}

.stApp {
  background-color: var(--apple-bg);
}

[data-testid="stDecoration"] {
  display: none !important;
}

header[data-testid="stHeader"] {
  background: rgba(245, 245, 247, 0.78) !important;
  backdrop-filter: saturate(180%) blur(20px);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  border-bottom: 1px solid rgba(0, 0, 0, 0.04);
}

[data-testid="stDeployButton"] {
  display: none !important;
}

.block-container {
  max-width: 1120px !important;
  padding-top: 1.6rem !important;
  padding-bottom: 5.5rem !important;
}

section[data-testid="stSidebar"] {
  background-color: var(--apple-sidebar) !important;
  border-right: 1px solid rgba(0, 0, 0, 0.07) !important;
}

section[data-testid="stSidebar"] .block-container {
  padding-top: 1.5rem !important;
}

/* 苹果分段药丸式 Tabs */
[data-baseweb="tab-list"] {
  background: rgba(118, 118, 128, 0.10) !important;
  border-radius: 13px !important;
  padding: 4px !important;
  gap: 4px !important;
  border-bottom: none !important;
  width: fit-content;
  margin-bottom: 1rem !important;
}

[data-baseweb="tab"] {
  border-radius: 9px !important;
  padding: 7px 18px !important;
  color: var(--apple-muted) !important;
  font-weight: 500 !important;
  font-size: 0.92rem !important;
  background: transparent !important;
  border: none !important;
  transition: all 0.18s ease !important;
}

[data-baseweb="tab"][aria-selected="true"] {
  background: var(--apple-surface) !important;
  color: var(--apple-ink) !important;
  font-weight: 600 !important;
  box-shadow: 0 2px 6px rgba(0, 0, 0, 0.08), 0 0 1px rgba(0, 0, 0, 0.06) !important;
}

[data-baseweb="tab-highlight"] {
  display: none !important;
}

[data-baseweb="tab-border"] {
  display: none !important;
}

/* 卡片化容器 (st.container(border=True)) */
[data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"]) {
  background: var(--apple-surface);
  border-radius: 18px !important;
  border: 1px solid var(--apple-border) !important;
  box-shadow: var(--apple-shadow);
  padding: 18px 22px !important;
  margin-bottom: 12px;
}

/* 指标卡 (st.metric) */
[data-testid="stMetric"] {
  background: var(--apple-surface);
  border: 1px solid var(--apple-border);
  border-radius: 16px;
  padding: 14px 18px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.025);
}

[data-testid="stMetricLabel"] p {
  font-size: 0.80rem !important;
  font-weight: 500 !important;
  color: var(--apple-muted) !important;
  letter-spacing: 0.01em;
}

[data-testid="stMetricValue"] {
  font-size: 1.48rem !important;
  font-weight: 700 !important;
  color: var(--apple-ink) !important;
  font-variant-numeric: tabular-nums;
}

/* 按钮体系 */
.stButton > button[kind="primary"],
.stDownloadButton > button[kind="primary"] {
  background-color: var(--apple-blue) !important;
  color: #FFFFFF !important;
  border: none !important;
  border-radius: 980px !important;
  font-weight: 500 !important;
  padding: 0.50rem 1.25rem !important;
  box-shadow: 0 2px 8px rgba(0, 113, 227, 0.22);
  transition: all 0.18s ease !important;
}

.stButton > button[kind="primary"]:hover {
  background-color: var(--apple-blue-hover) !important;
  box-shadow: 0 4px 14px rgba(0, 113, 227, 0.30) !important;
  transform: translateY(-0.5px);
}

.stButton > button:not([kind="primary"]),
.stDownloadButton > button {
  background-color: #FFFFFF !important;
  color: var(--apple-ink) !important;
  border: 1px solid rgba(0, 0, 0, 0.11) !important;
  border-radius: 12px !important;
  font-weight: 500 !important;
  transition: all 0.16s ease !important;
}

.stButton > button:not([kind="primary"]):hover,
.stDownloadButton > button:hover {
  background-color: #F5F5F7 !important;
  border-color: rgba(0, 0, 0, 0.24) !important;
}

/* 输入框与下拉框圆角及聚焦蓝环 */
.stTextArea textarea,
.stTextInput input,
[data-baseweb="select"] > div {
  background-color: #FFFFFF !important;
  border-radius: 12px !important;
  border: 1px solid rgba(0, 0, 0, 0.12) !important;
  color: var(--apple-ink) !important;
}

.stTextArea textarea:focus,
.stTextInput input:focus {
  border-color: var(--apple-blue) !important;
  box-shadow: 0 0 0 3px rgba(0, 113, 227, 0.15) !important;
}

/* 折叠面板与表格 */
[data-testid="stExpander"] {
  background: var(--apple-surface) !important;
  border: 1px solid var(--apple-border) !important;
  border-radius: 14px !important;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.02);
}

[data-testid="stDataFrame"] {
  border-radius: 14px !important;
  overflow: hidden;
  border: 1px solid var(--apple-border);
}

/* PDF 原页渲染预览框 */
[data-testid="stImage"] img {
  border-radius: 12px;
  border: 1px solid rgba(0, 0, 0, 0.10);
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.08);
}

/* 自定义 Apple Hero 与 Pills */
.apple-hero {
  border-radius: 20px;
  padding: 22px 26px;
  margin-bottom: 18px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
}

.apple-hero-light {
  background: linear-gradient(135deg, #FFFFFF 0%, #F9FAFC 100%);
  border: 1px solid rgba(0, 0, 0, 0.07);
  box-shadow: 0 4px 20px rgba(0, 0, 0, 0.035);
  color: #1D1D1F;
}

.apple-hero-dark {
  background: linear-gradient(135deg, #1D1D1F 0%, #2C2C2E 100%);
  border: 1px solid rgba(255, 255, 255, 0.10);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.14);
  color: #F5F5F7;
}

.apple-eyebrow {
  font-size: 0.72rem;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  margin-bottom: 4px;
}

.apple-hero-light .apple-eyebrow { color: #0071E3; }
.apple-hero-dark .apple-eyebrow { color: #60A5FA; }

.apple-hero-title {
  font-size: 1.55rem;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.25;
  margin: 0 0 5px 0;
}

.apple-hero-sub {
  font-size: 0.90rem;
  line-height: 1.5;
  margin: 0;
}

.apple-hero-light .apple-hero-sub { color: #6E6E73; }
.apple-hero-dark .apple-hero-sub { color: #A1A1A6; }

.apple-status-chip {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 6px 14px;
  border-radius: 980px;
  font-size: 0.78rem;
  font-weight: 600;
  white-space: nowrap;
}

.apple-chip-green {
  background: rgba(52, 199, 89, 0.12);
  color: #15803D;
  border: 1px solid rgba(52, 199, 89, 0.26);
}

.apple-chip-blue {
  background: rgba(0, 113, 227, 0.10);
  color: #0071E3;
  border: 1px solid rgba(0, 113, 227, 0.22);
}

.apple-chip-dark {
  background: rgba(255, 255, 255, 0.10);
  color: #F5F5F7;
  border: 1px solid rgba(255, 255, 255, 0.16);
}

.apple-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  display: inline-block;
}

.apple-dot-green { background: #22C55E; }
.apple-dot-blue { background: #0071E3; }

.apple-pill-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 4px 0 14px 0;
}

.apple-pill {
  display: inline-flex;
  align-items: center;
  padding: 4px 12px;
  border-radius: 980px;
  font-size: 0.78rem;
  font-weight: 600;
  letter-spacing: 0.01em;
}

.pill-green { background: #ECFDF5; color: #047857; border: 1px solid #A7F3D0; }
.pill-amber { background: #FFFBEB; color: #B45309; border: 1px solid #FDE68A; }
.pill-blue { background: #EFF6FF; color: #1D4ED8; border: 1px solid #BFDBFE; }
.pill-gray { background: #F4F4F5; color: #3F3F46; border: 1px solid #E4E4E7; }

.apple-sidebar-card {
  background: #FFFFFF;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 14px;
  padding: 14px 15px;
  margin-bottom: 12px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.025);
}

.apple-sidebar-brand {
  font-size: 0.98rem;
  font-weight: 700;
  color: #1D1D1F;
  letter-spacing: -0.01em;
  margin-bottom: 6px;
}

.apple-section-head {
  margin: 4px 0 10px 0;
}

.apple-section-title {
  font-size: 1.08rem;
  font-weight: 700;
  color: #1D1D1F;
  letter-spacing: -0.01em;
  margin: 0;
}

.apple-section-desc {
  font-size: 0.84rem;
  color: #6E6E73;
  margin: 3px 0 0 0;
}

.apple-safety-callout {
  background: #FFF9EE;
  border-left: 3.5px solid #D97706;
  border-top: 1px solid #FDE68A;
  border-right: 1px solid #FDE68A;
  border-bottom: 1px solid #FDE68A;
  border-radius: 12px;
  padding: 12px 16px;
  margin: 14px 0 10px 0;
}

.apple-safety-title {
  font-size: 0.88rem;
  font-weight: 700;
  color: #92400E;
  margin-bottom: 2px;
}

.apple-safety-desc {
  font-size: 0.80rem;
  color: #78350F;
}

/* 现代 AI 对话消息流与吸底输入框 */
[data-testid="stChatMessage"] {
  border-radius: 18px !important;
  padding: 14px 18px !important;
  margin-bottom: 10px !important;
  line-height: 1.65 !important;
  background: var(--apple-surface) !important;
  border: 1px solid var(--apple-border) !important;
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.03) !important;
}

[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {
  background: #EAF3FF !important;
  border: 1px solid rgba(0, 113, 227, 0.14) !important;
  box-shadow: none !important;
}

[data-testid="stChatInput"] {
  border-radius: 24px !important;
  border: 1px solid rgba(0, 0, 0, 0.12) !important;
  box-shadow: 0 4px 20px rgba(0, 0, 0, 0.08) !important;
  background: #FFFFFF !important;
}

[data-testid="stChatInput"]:focus-within {
  border-color: rgba(0, 113, 227, 0.45) !important;
  box-shadow: 0 4px 22px rgba(0, 113, 227, 0.16) !important;
}

.ai-welcome-box {
  max-width: 720px;
  margin: 1.2rem auto 1.4rem auto;
  padding: 26px 28px 22px 28px;
  text-align: center;
  background: linear-gradient(135deg, #FFFFFF 0%, #F7FAFF 100%);
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 22px;
  box-shadow: 0 6px 24px rgba(0, 0, 0, 0.035);
}

.ai-welcome-title {
  font-size: 1.62rem;
  font-weight: 700;
  color: #1D1D1F;
  letter-spacing: -0.02em;
  margin: 6px 0 8px 0;
}

.ai-welcome-sub {
  font-size: 0.92rem;
  color: #6E6E73;
  line-height: 1.55;
  margin: 0 0 14px 0;
}
</style>
"""


def inject_apple_css() -> None:
    """注入 Apple HIG 风格全局样式。"""
    st.markdown(_APPLE_CSS, unsafe_allow_html=True)


def _flat_html(snippet: str) -> str:
    return "\n".join(line.lstrip() for line in snippet.splitlines() if line.strip())


def render_portal_hero(
    eyebrow: str,
    title: str,
    subtitle: str,
    status_text: str,
    status_tone: str = "green",
    dark: bool = False,
) -> None:
    theme_cls = "apple-hero-dark" if dark else "apple-hero-light"
    if dark:
        chip_cls = "apple-chip-dark"
    elif status_tone == "green":
        chip_cls = "apple-chip-green"
    else:
        chip_cls = "apple-chip-blue"
    dot_cls = "apple-dot-green" if status_tone == "green" else "apple-dot-blue"

    snippet = f"""
    <div class="apple-hero {theme_cls}">
      <div>
        <div class="apple-eyebrow">{html.escape(eyebrow)}</div>
        <div class="apple-hero-title">{html.escape(title)}</div>
        <p class="apple-hero-sub">{html.escape(subtitle)}</p>
      </div>
      <div class="apple-status-chip {chip_cls}">
        <span class="apple-dot {dot_cls}"></span>
        <span>{html.escape(status_text)}</span>
      </div>
    </div>
    """
    st.markdown(_flat_html(snippet), unsafe_allow_html=True)


def render_sidebar_brand(
    brand_title: str,
    role_text: str,
    live_text: str,
    live_ready: bool,
) -> None:
    chip_cls = "apple-chip-green" if live_ready else "apple-chip-blue"
    dot_cls = "apple-dot-green" if live_ready else "apple-dot-blue"
    snippet = f"""
    <div class="apple-sidebar-card">
      <div class="apple-sidebar-brand">{html.escape(brand_title)}</div>
      <div style="font-size:0.80rem;color:#6E6E73;margin-bottom:8px;">{html.escape(role_text)}</div>
      <span class="apple-status-chip {chip_cls}">
        <span class="apple-dot {dot_cls}"></span>
        <span>{html.escape(live_text)}</span>
      </span>
    </div>
    """
    st.markdown(_flat_html(snippet), unsafe_allow_html=True)


def render_section_header(eyebrow: str, title: str, desc: str = "") -> None:
    desc_html = f'<p class="apple-section-desc">{html.escape(desc)}</p>' if desc else ""
    snippet = f"""
    <div class="apple-section-head">
      <div class="apple-eyebrow" style="color:#0071E3;">{html.escape(eyebrow)}</div>
      <div class="apple-section-title">{html.escape(title)}</div>
      {desc_html}
    </div>
    """
    st.markdown(_flat_html(snippet), unsafe_allow_html=True)


def render_status_pills(items: Iterable[Tuple[str, str]]) -> None:
    tone_map = {
        "green": "pill-green",
        "amber": "pill-amber",
        "blue": "pill-blue",
        "gray": "pill-gray",
    }
    pills_html = "".join(
        f'<span class="apple-pill {tone_map.get(tone, "pill-gray")}">{html.escape(label)}</span>'
        for label, tone in items
    )
    st.markdown(f'<div class="apple-pill-row">{pills_html}</div>', unsafe_allow_html=True)


def render_safety_margin_notice() -> None:
    snippet = """
    <div class="apple-safety-callout">
      <div class="apple-safety-title">设计安全裕量告警 · ABSOLUTE_MAX_RATING 物理隔离</div>
      <div class="apple-safety-desc">以下参数属于绝对最大额定耐受边界，严禁当作芯片长期稳定推荐工作条件使用。</div>
    </div>
    """
    st.markdown(_flat_html(snippet), unsafe_allow_html=True)


def render_chat_welcome(live_ready: bool) -> None:
    """渲染居中 AI 对话欢迎区。"""
    chip_cls = "apple-chip-green" if live_ready else "apple-chip-blue"
    dot_cls = "apple-dot-green" if live_ready else "apple-dot-blue"
    status_text = "实时 V3 引擎在线 · 支持流式多轮问答" if live_ready else "云端免密演示 · 可点击下方示例体验"
    snippet = f"""
    <div class="ai-welcome-box">
      <div class="apple-eyebrow" style="color:#0071E3;">NOVOSENSE AI STUDIO</div>
      <div class="ai-welcome-title">芯片 Datasheet 智能选型助手</div>
      <p class="ai-welcome-sub">直接输入芯片型号、选型约束或继续追问，支持多轮上下文与原版 PDF 页码核验</p>
      <div class="apple-status-chip {chip_cls}">
        <span class="apple-dot {dot_cls}"></span>
        <span>{html.escape(status_text)}</span>
      </div>
    </div>
    """
    st.markdown(_flat_html(snippet), unsafe_allow_html=True)
