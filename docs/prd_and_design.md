# 需求说明与技术方案设计文档（PRD & Architecture · V3 定稿版）

> 技术架构定稿依据：9 份纳芯微真实 PDF 结构解剖 + 《[芯片Datasheet智能解析与选型调研.docx](file:///D:/progg/chip-datasheet-assistant/docs/芯片Datasheet智能解析与选型调研.docx)》

---

## 一、 项目背景与真实业务痛点

- **目标用户**：模拟/混合信号芯片企业（如纳芯微、TI）的 FAE（现场应用工程师）、硬件选型工程师与技术支持人员。
- **通过 9 份纳芯微真实 PDF 定位的三大核心痛点**：
  1. **一书多芯 / 一芯多封装分化**：同一份手册常含多个子型号及多种封装（如 `NSI822x` 含 8220/8221/8222；`NSI6602` 分 LGA13/SOP16/SOW16/SOW14，隔离耐压从 2.5 kVrms 跨度至 5.7 kVrms，且引脚编号不同）。按“1 份 PDF = 1 条记录”建库必产生变体串味。
  2. **绝对极限值与推荐工作条件混淆 + 测试前提失联**：例如 `NSI822x` 极限供电达 6.5V，推荐工作上限为 5.5V；静态电流强依赖 `(VDD=5V, Ta=25℃)` 与表底脚注。普通 RAG 极易误报极限值或丢失测试前提，引发硬件选型致命幻觉。
  3. **电气特性表跨页断裂 vs 目录红利**：电气表普遍跨页且含 `rowspan/colspan` 多级合并格；同时 9 份手册开头均提供规范目录，可先定向锁定核心页再做局部高精度解析，避免全本送大模型或 CPU 跑重型解析器拖慢速度。

---

## 二、 系统整体架构（V3 神经符号混合架构）

```text
[离线双路建库管线]
公开芯片 Datasheet PDF (9 份，17~35 页)
  ├──► 1. PyMuPDF 目录路由 & 栏序文本清洗
  │       ├──► 锁定核心页（Abs Max / Rec Operating / Electrical / Thermal / Pin / Ordering）
  │       └──► 生成带 --- PAGE N --- 锚点与去页眉页脚文本 ──► 分块 + text-embedding-v4 ──► ChromaDB
  │
  └──► 2. 局部表格裁剪 + 视觉 OCR + 跨页缝合
          ├──► PyMuPDF find_tables() 定位 bbox 裁剪 PNG
          ├──► 阿里云百炼 qwen-vl-ocr 转为 HTML <table>（保留 rowspan/colspan）
          ├──► 4 条 Python 确定性缝合规则（续表拼接 / 分组横栏状态机 / 脚注绑定 / 全局工况继承）
          └──► qwen-plus (非思考模式 + strict: true JSON Schema) + Pint SI 归一化 ──► 四层 SQLite

[在线混合检索与五道防幻觉护栏]
用户自然语言提问
  └──► 意图路由器 (sql / rag / hybrid)
         ├──► [选型/对比] SQL 生成 + 只读沙箱（物理禁入 ABSOLUTE_MAX_RATING）
         │                 └──► 查出候选料号后：第二条 SQL 独立渲染「安全裕量核查卡片」
         ├──► [原理/引脚] BM25 + text-embedding-v4 (RRF) + qwen3-rerank（<4000 Token 守卫）
         └──► 合成回答 ──► 后置引用核验器（校验 MPN / 数值 / [P.X] 页码）──► 最终输出（曲线类主动拒答指图）
```

---

## 三、 四层多变体 SQLite Schema 设计

放弃单表平铺，改用四张强关联表消除“一书多芯/多封装”串味与单位混淆：

1. **`documents`**：文档元数据表（`doc_id`, `doc_sha256` 防修订版混用, `vendor`, `family_name`, `category`, `revision`, `total_pages`）。
2. **`part_variants`**：可订购料号与封装变体表（`mpn`, `doc_id`, `sub_model`, `package_code`, `channel_config`, `default_output`, `isolation_grade`, `auto_grade`）。
3. **`spec_parameters`**：核心参数表：
   - **四级覆盖继承**：`scope_level` ∈ `('FAMILY', 'SUB_MODEL', 'PACKAGE', 'MPN')`，同参数键按 `MPN > PACKAGE > SUB_MODEL > FAMILY` 覆盖合并；
   - **类别强枚举隔离**：`spec_category` ∈ `('ABSOLUTE_MAX_RATING', 'RECOMMENDED_OPERATING', 'ELECTRICAL_CHAR', 'SWITCHING_CHAR', 'INSULATION_SAFETY', 'THERMAL_INFO')`；
   - **Pint SI 归一化 + 修饰词隔离**：存 `min/typ/max_raw`、`raw_unit` 与 `si_min/typ/max`、`si_unit`，并单独设 `value_qualifier`（`'rms' | 'peak' | 'dc' | 'pp'`）防止 5 kVpk 顶替 5 kVrms；
   - **条件与证据锚定**：`test_conditions`（JSON）、`footnote_text`、`source_page`、`source_section`、`source_quote`、`confidence`。
4. **`pin_definitions`**：封装级引脚表（主键 `(doc_id, package_code, pin_number)`），隔离同系列不同封装引脚号差异。

---

## 四、 五道防幻觉护栏与工程边界声明

1. **阶段解耦**：结构化抽取使用 `qwen-plus` 非思考模式 + `strict: true` JSON Schema；工具路由轮次不绑定严格解码，防止 Tool-Bypass 静默失效。
2. **SQL 物理隔离极限值**：选型筛选 SQL 硬编码排除 `ABSOLUTE_MAX_RATING`；仅在筛出候选器件后单独展示“推荐上限 vs 绝对极限裕量卡片”。
3. **数值判定下沉代码**：所有浮点数比较、区间包含与 SI 单位换算全部交由 Python `Pint` + SQLite 执行，不让大模型心算比大小。
4. **条件绑定与低置信拒答**：输出每项核心指标强制绑定测试前提、封装与 `[Doc, P.X]`；缺失或低置信度触发拒答模板。
5. **后置引用核验器（Post-Check Verifier）**：正则抽取生成内容中的料号、关键数值与页码标记，与本次 SQL/检索上下文逐项比对拦截越界幻觉。
6. **主动边界声明（图形化曲线不盲猜）**：对于热降额曲线、瞬态响应波形等图形化曲线参数，当前行业商业选型代理仍难精准直读；MVP 明确聚焦“文本 + 跨页电气表格 + 脚注”，遇到曲线类提问主动提示用户查阅原手册对应页码与图号。
