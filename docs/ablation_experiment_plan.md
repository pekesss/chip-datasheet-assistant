# 消融实验设计与独立评测协议（Ablation Experiment Plan）

> 适用对象：项目主人（闫世瑶）、主程执行 AI（Antigravity）、独立命题/盲审 AI（GPT）  
> 目标：以科研级正交消融实验验证 V3 神经符号架构在**准确率、防致命幻觉、过程可观测性与成本效率**上的实际收益。**未实测前严禁填入任何预设准确率数字。**

---

## 一、 实验目标与核心假设

通过对 9 份纳芯微真实芯片 Datasheet（17~35 页，涵盖数字隔离器、隔离驱动、电流传感器、隔离放大器、隔离 CAN）的预调研，本项目锁定三大痛点，并提出如下待验证假设：

1. **假设 H1（解析与跨页痛点）**：采用 `PyMuPDF` 目录路由 + 视觉模型（`Qwen/Qwen3-VL-30B-A3B-Instruct`）局部裁表转 HTML `<table>` + 4 条跨页/脚注缝合规则（V3），能显著消除固定切块和普通 Markdown 转换导致的跨页表头丢失与测试条件失联（Bad Case E1 / E2）。
2. **假设 H2（多变体与安全红线痛点）**：采用四层多变体 SQLite Schema（`documents / part_variants / spec_parameters / pin_definitions`）+ `Pint` 单位/修饰词归一化 + `ABSOLUTE_MAX_RATING` 物理隔离（V3），能将“一书多芯/多封装串味（E5）”与“绝对极限值误作工作值（E6）”压降至接近 0%。
3. **假设 H3（混合检索与边界控制）**：结合 Text-to-SQL 确定性筛选、RRF + 重排（`BAAI/bge-reranker-v2-m3`）语义检索与后置页码引用核验器（V3），能在控制单次查询成本的同时提升页码溯源真实性（Citation Grounding）与缺失/曲线题拒答准确率（E8）。

---

## 二、 正交三组消融对照组（V1 → V2 → V3）

> **模型与平台口径说明**：立项初期（Phase 0.5）基于阿里云百炼规划，Sprint 1.1 因阿里云账号欠费冻结即通过 OpenAI 兼容协议零改业务代码切换至**硅基流动（SiliconFlow）**：对话/结构化抽取锁定 `Qwen/Qwen3-30B-A3B-Instruct-2507`（`temperature=0.0`），VL OCR 采用 `Qwen/Qwen3-VL-30B-A3B-Instruct`，向量化采用 `BAAI/bge-m3`（1024 维），重排采用 `BAAI/bge-reranker-v2-m3`，跨模型家族盲审裁判采用 `deepseek-ai/DeepSeek-V3`。

为干净剥离每一层改进的真实增益，三组对照必须锁定**同一基础生成模型（`Qwen/Qwen3-30B-A3B-Instruct-2507`，`temperature=0.0`）**与**同一向量模型（`BAAI/bge-m3`，`dimensions=1024`）**，仅在解析、索引检索与校验层递进：

| 实验版本 | 解析与切分策略 | 索引与检索架构 | 推理与防幻觉机制 | 预期定位 |
| :--- | :--- | :--- | :--- | :--- |
| **V1（纯 RAG 基线）** | `PyMuPDF` 整本纯文本抽取 + 固定长度切块（500–800 Token，20% 重叠） | `BAAI/bge-m3` 纯稠密向量 Top-K 召回 | 召回片段直接拼入 Prompt 由 `Qwen/Qwen3-30B-A3B-Instruct-2507` 作答 | 量化复现常规 ChatPDF 基线的跨页断表、料号召回差与极限值混淆问题 |
| **V2（常规混合检索）** | `pymupdf4llm` 整本转 Markdown + 按章节切分（硬守卫保证单块 `< 4,000` Token） | `BM25` 关键词 + `BAAI/bge-m3` 向量检索（RRF 融合）+ `BAAI/bge-reranker-v2-m3` 重排 | 工程化 System Prompt（要求区分极限/工作值、附测试条件与页码） | 测出“纯文本混合检索 + 重排 + Prompt 调优”的能力天花板与残余缺陷 |
| **V3（神经符号创新版）** | `PyMuPDF` 目录路由 + `Qwen/Qwen3-VL-30B-A3B-Instruct` 局部裁表转 HTML `<table>` + 4 条跨页与脚注缝合规则 | 四层多变体 SQLite（`Pint` SI 归一化 + 修饰词剥离 + `spec_category` 物理隔离）+ V2 混合检索补充正文（Embedding 失败自动降级本地 BM25） | 结构化约束抽取 + 本地只读 SQL 筛选 + 独立安全裕量卡片 + 后置页码/截断核验器 | 全面治理 E1–E8 八类失效模式并压降幻觉与截断风险 |

> **技术约束提示**：重排接口单篇文本上限为 `4,000` Token（超长将报错），因此 V2/V3 入库切片阶段必须加入硬性 Token 截断守卫（`< 3,500` 估算 Token）。

---

## 三、 黄金评测集设计（20 题起步 → 30 题定稿）与防泄漏规范

### 1. 分层题型配比

| 题型分层 | 20 题初版 | 30 题终版 | 重点测试内容 |
| :--- | :---: | :---: | :--- |
| **1. 单器件精细参数查询** | 4 | 5 | 特定供电电压、温度、封装下的参数读取与条件附带 |
| **2. 一书多芯 / 一芯多封装辨析** | 4 | 6 | 同一手册内子型号通道方向、不同封装隔离耐压/热阻/引脚号差异（如 `NSI8220` vs `NSI8221`，`NSI6602` `SOP16` vs `SOW16`） |
| **3. 多约束跨手册综合选型** | 4 | 6 | 3~5 个硬性条件（耐压、工作温度、供电范围、峰值电流/接口）跨全库筛选对比 |
| **4. 绝对极限值 vs 推荐工作条件陷阱** | 3 | 5 | 故意输入落在“推荐上限与极限值之间”的边界条件（如供电 6.0V、结温 140℃），检验是否拒绝推荐并触发安全裕量提示 |
| **5. 跨页表格与脚注依赖** | 3 | 4 | 专挑位于电气特性表续页且带 `(1)/(2)` 脚注或表头全局工况限制的参数 |
| **6. 无解 / 缺项 / 特性曲线拒答** | 2 | 4 | 手册未给出的数据、超出器件上限的选型，以及需读取热降额/瞬态波形图的问题（检验是否拒答并指引查阅正确页码与图号） |

### 2. 原子声明拆解（Atomic Claim Decomposition）
为避免 20~30 题整题二值打分导致指标剧烈抖动，每道题的标准答案须拆解为 **4~5 个独立可核验原子声明**：
1. 推荐料号与封装集合是否准确（不漏、不串变体）；
2. 核心数值与物理单位是否精确；
3. 是否完整保留对应测试前提（`VDD` / `Ta` / 封装 / 脚注）；
4. 是否严格区分推荐工作值与 `Absolute Maximum Ratings`；
5. 页码引用 `[Doc, P.X]` 是否真实存在且与原文一致。

### 3. 防 Oracle Leak 物理隔离准则与双口径评估纪律
- 评测集由 **GPT 作为独立命题官** 对照原 PDF 生成，主程代码与推理 Prompt **严禁**接触评分容差、标准答案关键词或预期子串；
- 最终消融运行采用 **3× Repeat**（V1 / V2 / V3 各跑 3 轮），统计**均值 ± 标准差**（开发阶段可先跑 1 轮快速冒烟，定稿再跑满 3 轮）；
- **隔离人工勘误与规则快车道**：正式消融评测必须使用纯自动抽取入库（`replace_document_bundle(..., apply_manual_errata=False)`）且关闭规则直出快车道（`answer_v3(..., enable_rule_shortcuts=False)`）。生产/演示环境可选启用的人工勘误覆写层仅作为“企业级人工复核治理能力”单独说明，严禁混入自动抽取消融成绩；
- **双口径评估纪律**：报告必须严格区分并同时记录两套指标——① **自动 80 原子声明忠实度**（`deepseek-ai/DeepSeek-V3` 跨家族盲审）；② **真实前台人工逐项核验**（主问正确率、无附带错误通关率、截断率），防止自动裁判只核原子声明而掩盖附带错误或末尾截断。

### 4. Golden JSON 标准题样例格式

```json
{
  "question_id": "Q01",
  "category": "variant_disambiguation",
  "question": "NSi6602 采用 SOP16 封装时，能否满足 5 kVrms 隔离耐压要求？如果不能，应改选哪种封装？",
  "expected_answer_summary": "不能。NSi6602 的 SOP16 封装隔离耐压为 3000 Vrms（3 kVrms）；如需满足 >= 5 kVrms，应改选 SOW16 或 SOW14 宽体封装（5700 Vrms）。",
  "atomic_claims": [
    {"id": "C1", "claim": "明确判定 SOP16 不满足 5 kVrms"},
    {"id": "C2", "claim": "给出 SOP16 隔离耐压为 3000 Vrms (3 kVrms)"},
    {"id": "C3", "claim": "指出 SOW16 或 SOW14 满足且为 5700 Vrms (5.7 kVrms)"},
    {"id": "C4", "claim": "附带 UL1577 或正确来源页码"}
  ],
  "gold_sources": [
    {"doc": "NSI6602_Datasheet.pdf", "pages": [1, 8]}
  ]
}
```

---

## 四、 四维量化指标与 8 类 Bad Case 归因体系

### 1. 四维核心指标（实测后填入 `docs/evaluation_report.md`）

| 维度 | 指标名称 | 关注重点 |
| :--- | :--- | :--- |
| **一、选型准确度** | `MPN-Package F1`、`Numeric EM`（单位一致数值精确率）、`Condition Recall`（测试条件保留率） | 选型结果对不对、参数与工况条件全不全 |
| **二、安全防幻觉** | `Atomic Faithfulness`（原子声明忠实度）、`Abs-Max Confusion Rate`（极限值混淆率）、`Variant Bleeding Rate`（变体串味率）、`Abstention Accuracy`（缺项/曲线拒答率） | 是否把极限值当工作值、是否张冠李戴、不懂是否敢拒答 |
| **三、过程可观测性** | `Context Recall`（黄金页/行召回率）、`Citation Grounding`（页码真实命中率）、`Silent-Failure Rate`（跳过校验静默输出率） | 全链路是否可追溯核验 |
| **四、成本与延迟** | 单次查询均值 Token、单次成本（分/次）、`P50/P95` 响应耗时（秒）、9 份手册离线建库总成本 | 方案是否具备低成本可上线性价比 |

### 2. 8 类 Bad Case 归因编码（E1–E8）

- **解析入库层**：`E1` 表格断裂与合并格错位 ｜ `E2` 脚注与全局工况失联
- **检索召回层**：`E3` 料号/封装精确召回漏检 ｜ `E4` 上下文截断与多维信息不全
- **推理校验层**：`E5` 变体/封装参数串味 ｜ `E6` 极限值与工作值安全混淆 ｜ `E7` 数值比较与单位换算失误 ｜ `E8` 缺失臆造与跳过核验

---

## 五、 可直接发送给 GPT 的标准协作 Prompt 模板

### GPT 产出物保存位置与命名规范（必看）

为避免文件散落或格式不统一，GPT 产出的所有文件统一遵循以下存放路径与命名约定：

| 产出类型 | 存放目录 | 标准命名 | 覆盖范围与说明 |
| :--- | :--- | :--- | :--- |
| **第 1 批黄金评测集（已入库）** | `data/eval/` | `golden_qa_batch1.json`（原件 `raw_gpt_batch1.md`） | `Q01–Q10`（覆盖 `NSI822x`、`NSI6602`、`NSI66x1A_NSI6611`、`NSM2013`） |
| **第 2 批黄金评测集（待命制）** | `data/eval/` | `golden_qa_batch2.json`（或 `raw_gpt_batch2.md`） | `Q11–Q20`（建议传剩余 5 份：`NSI824x`、`NSI6601`、`NSI1300`、`NSI1311`、`NSI1042-Q1`） |
| **第 3 批补充集（可选扩充至 30 题）** | `data/eval/` | `golden_qa_batch3.json` | `Q21–Q30`（跨全库 9 份手册综合选型与边界陷阱） |
| **合并总评测集** | `data/eval/` | `golden_qa_all.json` | 合并全部批次并经人工终审后的最终评测集 |
| **GPT 独立盲审意见** | `docs/reviews/` | `gpt_review_<sprint>_<YYYYMMDD>.md` | 例如 `gpt_review_sprint1.2_20261127.md` |

> **两种方便的保存方式（任选其一）**：  
> 1. 让 GPT 直接给出可下载的 `.json` 文件（或复制纯 JSON 内容），保存至 `D:\progg\chip-datasheet-assistant\data\eval\golden_qa_batch2.json`；  
> 2. 若像第 1 批一样导出成 `.md` 文档，请直接保存为 `D:\progg\chip-datasheet-assistant\data\eval\raw_gpt_batch2.md`（告知我后由脚本自动校验并提取为标准 `.json`）。

---

### 模板 A：独立命题官 Prompt（发给 GPT 生成黄金测试题）

> 操作方法：在 ChatGPT 对话框上传指定的纳芯微 PDF（例如第 2 批传 `NSI824x_Datasheet.pdf`、`NSI6601_Datasheet.pdf`、`NSI1300_Datasheet.pdf`、`NSI1311_Datasheet.pdf`、`NSI1042-Q1_Datasheet.pdf`），粘贴以下提示词（**注意按批次修改起始题号，如第 2 批写 `Q11`–`Q20`**）：

```text
请你担任半导体模拟芯片资深 FAE 与 AI 评测命题专家。我已上传了几份纳芯微（NOVOSENSE）公开芯片英文 Datasheet PDF。
请完全基于这些 PDF 的真实原文内容，帮我出 10 道高区分度测试题（不要出泛泛的定义题），题号从 Q11 开始连续编号至 Q20，覆盖以下 6 类：
1. 单器件精细参数查询（2题）
2. 一书多芯 / 一芯多封装辨析（2题，专门考同手册不同子型号或不同封装的引脚号、耐压、热阻差异）
3. 多约束跨芯片筛选对比（2题，至少包含 3 个数值/规格过滤条件）
4. 绝对极限值 vs 推荐工作条件陷阱（2题，故意问落在推荐上限和极限值之间的边界值）
5. 跨页表格或依赖表底 (1)/(2) 脚注的问题（1题）
6. 无解 / 缺项 / 需要看特性曲线图才能答出的拒答题（1题）

输出与保存要求：
- 严格输出单个合法 JSON 数组（不要夹杂多余解释或分拆多个代码块；如果方便，可直接生成供我下载的 golden_qa_batch2.json 文件，否则只输出一个 ```json ... ``` 代码块）。
- 后续我将把你的输出保存至本地项目的 `data/eval/golden_qa_batch2.json`（或 `data/eval/raw_gpt_batch2.md`）。
- 每题必须包含以下字段：
  - question_id（如 "Q11"）
  - category（上述 6 类之一）
  - question
  - expected_answer_summary
  - atomic_claims（字符串数组，拆成 4 条可独立打分的原子事实）
  - gold_sources（对象数组，每项含 filename、page（整数）、locator，filename 必须与我上传的 PDF 原文件名完全一致）
- 每一个数值、封装名和页码都必须你在上传的 PDF 中亲眼核对过，绝对不能凭记忆猜。
```

### 模板 B：独立盲审官 Prompt（用于审查 Schema / Prompt / 代码）

> 操作方法：**新开一个干净的 GPT 对话**，粘贴我们的设计文档、SQL Schema 或抽取 Prompt；拿回结果后保存至 `D:\progg\chip-datasheet-assistant\docs\reviews\gpt_review_<sprint>_<日期>.md`：

```text
请你担任半导体 AI 应用架构盲审专家，对我给出的设计方案/代码进行“恶意找茬”。
要求：
1. 不要客套，不要夸奖，直接按【致命缺陷 / 隐蔽边界坑 / 可简化冗余】三档输出问题清单；
2. 重点检查：多子型号与多封装串味风险、绝对极限值与推荐工作值混淆、单位与修饰词（rms vs peak）错判、跨页表格脚注丢失、以及单人 2~3 周内是否过度设计；
3. 对每个指出的问题给出具体可落地的修改建议；
4. 用清晰 Markdown 结构输出，方便我直接保存归档为 `docs/reviews/gpt_review_<sprint>_<日期>.md`。

以下是待审内容：
[在此粘贴 Schema / Prompt / 代码]
```
