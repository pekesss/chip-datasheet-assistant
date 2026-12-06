# 纳芯微数据手册评测题

```json
[
  {
    "question_id": "Q01",
    "category": "单器件精细参数查询",
    "question": "给 NSI8220-DSPR 的两侧隔离电源分别做电流预算。两侧均采用 3.3 V 供电，所有输入均以 100 Mbps 翻转，CL = 15 pF。请分别给出 IDD1 和 IDD2 的典型值及最大值。",
    "expected_answer_summary": "侧 1 应按典型 1.87 mA、最大 2.52 mA 预算；侧 2 应按典型 8.76 mA、最大 11.83 mA 预算。",
    "atomic_claims": [
      "IDD1(100M) 的典型值为 1.87 mA。",
      "IDD1(100M) 的最大值为 2.52 mA。",
      "IDD2(100M) 的典型值为 8.76 mA。",
      "IDD2(100M) 的最大值为 11.83 mA。"
    ],
    "gold_sources": [
      {"filename": "NSI822x_Datasheet.pdf", "page": 8, "locator": "第 6.3 节，NSI8220-DSPR 分组的 IDD1(100M)、IDD2(100M) 行"}
    ]
  },
  {
    "question_id": "Q02",
    "category": "单器件精细参数查询",
    "question": "调试 NSI6611ASC 的欠压锁定（UVLO）恢复时序时，分别让输入侧 VCC1 和驱动侧 VCC2 越过各自的上升阈值，另一侧供电保持正常。按直流电气特性表的测试条件，从各侧 UVLO 恢复到驱动输出变高、到 RDY 变高的典型延迟分别是多少？",
    "expected_answer_summary": "VCC1 恢复时，输出和 RDY 变高的典型延迟分别为 33 µs 和 38 µs。VCC2 恢复时，两项典型延迟均为 11 µs。",
    "atomic_claims": [
      "VCC1 恢复到驱动输出变高的典型延迟为 33 µs。",
      "VCC1 恢复到 RDY 变高的典型延迟为 38 µs。",
      "VCC2 恢复到驱动输出变高的典型延迟为 11 µs。",
      "VCC2 恢复到 RDY 变高的典型延迟为 11 µs。"
    ],
    "gold_sources": [
      {"filename": "NSI66x1A_NSI6611_Datasheet.pdf", "page": 3, "locator": "表 1.1，NSI6611ASC 型号及 RDY 引脚"},
      {"filename": "NSI66x1A_NSI6611_Datasheet.pdf", "page": 6, "locator": "第 6.1 节，Input Side Supply 和 Driver Side Supply 中的 UVLO on delay 行"}
    ]
  },
  {
    "question_id": "Q03",
    "category": "一书多芯 / 一芯多封装辨析",
    "question": "NSI6602 从 SOW16 改用 SOP16，评审时有人建议沿用原来的引脚标注、热模型和隔离耐压。请核对两种封装的 12 脚各是什么，并比较它们的结到环境热阻 RJA 和输入侧到驱动侧的隔离耐压 VISO。",
    "expected_answer_summary": "SOW16 的 12 脚为 NC，SOP16 的 12 脚为内部接 GNDB 的 NRC。改用 SOP16 后，RJA 从 97.0 °C/W 升至 150.5 °C/W，VISO 从 5700 Vrms 降至 3000 Vrms。",
    "atomic_claims": [
      "SOW16 的 12 脚标为 NC。",
      "SOP16 的 12 脚标为 NRC，内部接 GNDB，手册建议外部不连接。",
      "RJA 的封装对应关系为 SOW16 取 97.0 °C/W，SOP16 取 150.5 °C/W。",
      "VISO 的封装对应关系为 SOW16 取 5700 Vrms，SOP16 取 3000 Vrms。"
    ],
    "gold_sources": [
      {"filename": "NSI6602_Datasheet.pdf", "page": 5, "locator": "表 1.1，NC 与 NRC 行"},
      {"filename": "NSI6602_Datasheet.pdf", "page": 6, "locator": "第 5 节，Junction-to-ambient thermal resistance 行"},
      {"filename": "NSI6602_Datasheet.pdf", "page": 16, "locator": "第 7.1 节，隔离特性表的封装列标题"},
      {"filename": "NSI6602_Datasheet.pdf", "page": 17, "locator": "第 7.1 节续表，Withstand Isolation Voltage 行"}
    ]
  },
  {
    "question_id": "Q04",
    "category": "一书多芯 / 一芯多封装辨析",
    "question": "NSI6611ASC-DSWR 和 NSI6651ALC-DSWR 都使用 SOW16 封装。原理图库打算把两者的 1 脚统一命名为 ASC、4 脚统一命名为 OUTH。按顶视图逐个核对，这两个订货型号的 1 脚和 4 脚实际应怎样标注？",
    "expected_answer_summary": "NSI6611ASC-DSWR 的 1 脚和 4 脚分别为 ASC、OUTH。NSI6651ALC-DSWR 的对应引脚分别为 VEE2、NC。",
    "atomic_claims": [
      "NSI6611ASC-DSWR 的 1 脚为 ASC。",
      "NSI6611ASC-DSWR 的 4 脚为 OUTH。",
      "NSI6651ALC-DSWR 的 1 脚为 VEE2。",
      "NSI6651ALC-DSWR 的 4 脚为 NC。"
    ],
    "gold_sources": [
      {"filename": "NSI66x1A_NSI6611_Datasheet.pdf", "page": 3, "locator": "Pin Configuration and Functions 顶视图及表 1.1"},
      {"filename": "NSI66x1A_NSI6611_Datasheet.pdf", "page": 31, "locator": "第 11 节，完整订货型号与 Package Type"}
    ]
  },
  {
    "question_id": "Q05",
    "category": "多约束跨芯片筛选对比",
    "question": "在 NSI6602A-DSWR、NSI6602B-DLAR、NSI6602B-DSWR 和 NSI6611ASC-DSWR 中选择栅极驱动器。要求驱动侧相对本地地的 12 V 供电落在推荐范围内，隔离耐压至少为 5.7 kVrms，且驱动侧 UVLO 上升阈值的 Min 值至少为 8.1 V。哪个订货型号满足全部条件？其余型号各给出一项足以淘汰它的参数。",
    "expected_answer_summary": "仅 NSI6602B-DSWR 合格。其驱动侧推荐供电为 9.4～25 V，隔离耐压为 5.7 kVrms，驱动侧 UVLO 上升阈值的 Min 值为 8.1 V。",
    "atomic_claims": [
      "NSI6602B-DSWR 是四个候选中唯一满足全部条件的型号。",
      "NSI6602A-DSWR 的驱动侧 UVLO 上升阈值 Min 为 5.7 V，低于要求。",
      "NSI6602B-DLAR 的隔离耐压为 2.5 kVrms，低于要求。",
      "NSI6611ASC-DSWR 的 VCC2−GND2 推荐下限为 13 V，无法覆盖 12 V。"
    ],
    "gold_sources": [
      {"filename": "NSI6602_Datasheet.pdf", "page": 6, "locator": "第 4 节，按 A、B、C 子型号列出的 Driver Side Supply Voltage"},
      {"filename": "NSI6602_Datasheet.pdf", "page": 8, "locator": "第 6.1 节，VDDA/B UVLO Rising Threshold 的 Min 列"},
      {"filename": "NSI6602_Datasheet.pdf", "page": 30, "locator": "第 11 节，各订货型号的 Isolation Rating"},
      {"filename": "NSI66x1A_NSI6611_Datasheet.pdf", "page": 4, "locator": "第 4 节，VCC2−GND2 推荐范围"},
      {"filename": "NSI66x1A_NSI6611_Datasheet.pdf", "page": 31, "locator": "第 11 节，NSI6611ASC-DSWR 订货型号"}
    ]
  },
  {
    "question_id": "Q06",
    "category": "多约束跨芯片筛选对比",
    "question": "只评估隔离栅规格。候选为 NSI822x 的 SOP8 和 SOW8 版本、NSI6602 的 SOW16 版本，以及 NSI66x1A 的 SOW16 版本。要求 VISO ≥ 5000 Vrms、交流工作隔离电压 VIOWM ≥ 1500 Vrms，且手册在 1 MHz 下列出的隔离电容 CIO ≤ 0.6 pF。哪一项可以保留？对其余每项指出至少一个未达标的参数。",
    "expected_answer_summary": "仅保留 NSI822x SOW8，其 VISO、交流 VIOWM 和 CIO 分别为 5000 Vrms、1500 Vrms 和 0.6 pF。",
    "atomic_claims": [
      "NSI822x SOW8 的三项参数均满足筛选条件。",
      "NSI822x SOP8 的 VISO 为 3750 Vrms，低于耐压门槛；其交流 VIOWM 为 400 Vrms，也可作为淘汰依据。",
      "NSI6602 SOW16 的交流 VIOWM 为 1000 Vrms，低于工作电压门槛；其 CIO 为 1.2 pF，也可作为淘汰依据。",
      "NSI66x1A SOW16 在 1 MHz 下的 CIO 为 0.8 pF，超过电容上限。"
    ],
    "gold_sources": [
      {"filename": "NSI822x_Datasheet.pdf", "page": 18, "locator": "第 7.2 节，SOP8、SOW8 的 VIOWM 交流行"},
      {"filename": "NSI822x_Datasheet.pdf", "page": 19, "locator": "第 7.2 节续表，CIO 与 VISO 行"},
      {"filename": "NSI6602_Datasheet.pdf", "page": 16, "locator": "第 7.1 节，SOW16/14 列的交流 VIOWM"},
      {"filename": "NSI6602_Datasheet.pdf", "page": 17, "locator": "第 7.1 节续表，CIO 与 VISO 行"},
      {"filename": "NSI66x1A_NSI6611_Datasheet.pdf", "page": 15, "locator": "第 7.2 节，交流 VIOWM、CIO 与 VISO 行"},
      {"filename": "NSI66x1A_NSI6611_Datasheet.pdf", "page": 31, "locator": "第 11 节，SOW16 封装信息"}
    ]
  },
  {
    "question_id": "Q07",
    "category": "绝对极限值 vs 推荐工作条件陷阱",
    "question": "NSI6611ASC-DSWR 的 ASC 接口拟采用相对驱动侧地为 5.5 V 的稳态高电平。能否按推荐工作条件放行？请指出核对该引脚电压时使用的参考节点、推荐上限和绝对最大上限。",
    "expected_answer_summary": "不能按推荐工作条件放行。ASC 以 GND2 为参考，推荐上限为 GND2 + 5 V，绝对最大上限为 GND2 + 6 V。拟用电平位于两者之间。",
    "atomic_claims": [
      "ASC 电压的参考节点为驱动侧 GND2。",
      "ASC 的推荐工作上限为 GND2 + 5 V。",
      "ASC 的绝对最大上限为 GND2 + 6 V。",
      "相对 GND2 的 5.5 V 超出 ASC 推荐范围，不能据绝对最大额定值批准稳态使用。"
    ],
    "gold_sources": [
      {"filename": "NSI66x1A_NSI6611_Datasheet.pdf", "page": 3, "locator": "表 1.1，NSI6611ASC 的 ASC 与 GND2 引脚"},
      {"filename": "NSI66x1A_NSI6611_Datasheet.pdf", "page": 4, "locator": "第 2 节与第 4 节中各自的 ASC (Driver Side) 行"},
      {"filename": "NSI66x1A_NSI6611_Datasheet.pdf", "page": 31, "locator": "第 11 节，NSI6611ASC-DSWR 的 ASC Feature"}
    ]
  },
  {
    "question_id": "Q08",
    "category": "绝对极限值 vs 推荐工作条件陷阱",
    "question": "板上已装 NSM2013 的 3.3 V 版本。有人看到同一本手册列有 5 V 供电，而且 5 V 低于 VCC 绝对最大值，便提议直接把该板改接 5 V。能否按手册规定的工作范围放行？请给出两个版本各自的供电范围和 VCC 绝对最大上限。",
    "expected_answer_summary": "不能放行。3.3 V 版本的工作范围是 3.0～3.6 V，5 V 版本的工作范围是 4.5～5.5 V。系列 VCC 的 6.5 V 绝对最大上限不能用来扩展已装版本的工作范围。",
    "atomic_claims": [
      "3.3 V 版本的 VCC 工作范围为 3.0～3.6 V。",
      "5 V 版本的 VCC 工作范围为 4.5～5.5 V。",
      "VCC 的绝对最大上限为 6.5 V。",
      "给已装的 3.3 V 版本施加 5 V 超出该版本的工作范围。"
    ],
    "gold_sources": [
      {"filename": "NSM2013_Datasheet.pdf", "page": 4, "locator": "第 2 节，Absolute Maximum Ratings 的 Vcc 行"},
      {"filename": "NSM2013_Datasheet.pdf", "page": 5, "locator": "第 5.1 节，Supply Voltage 按 3.3V version 和 5V version 分列的两行"}
    ]
  },
  {
    "question_id": "Q09",
    "category": "跨页表格或表底脚注",
    "question": "为 NSM2013-20B5F-DSWR 建立误差模型时，工程师打算把 −40～25 °C 的灵敏度误差写成逐颗保证的最大值，并把灵敏度误差与失调电压的极值叠加到同一颗器件上。请结合表底脚注 [1]、[2] 核对低温项的列名、数值和统计含义，指出量产测量总误差与灵敏度误差时的电流，并判断上述极值能否这样叠加。",
    "expected_answer_summary": "低温灵敏度误差 ±3.5% 列在 Typ 栏。脚注 [2] 将其解释为均值 ±3σ 的统计范围。脚注 [1] 给出的量产测试电流是 20 A，并明确同一颗器件不会同时出现灵敏度误差极值和失调电压极值。",
    "atomic_claims": [
      "−40～25 °C 的灵敏度误差 ±3.5% 位于 Typ 栏，未列为 Max。",
      "脚注 [2] 将该低温 Typ 项定义为均值 ±3σ 的统计范围。",
      "脚注 [1] 指定量产时在 20 A 下测量并计算总误差和灵敏度误差。",
      "脚注 [1] 排除了同一颗器件同时取得灵敏度误差极值与失调电压极值的组合。"
    ],
    "gold_sources": [
      {"filename": "NSM2013_Datasheet.pdf", "page": 7, "locator": "第 5.2 节，Sensitivity Error 行及同页表底脚注 [1]、[2]"}
    ]
  },
  {
    "question_id": "Q10",
    "category": "无解 / 缺项 / 特性曲线拒答",
    "question": "客户只提供了 NSM2013 连续通过 30 A 这一条件，要求填写其自研 PCB 上器件稳态结温的保证上限。客户未提供环境温度、铺铜或散热条件。能否直接从图 7.4 或图 7.5 填入一个摄氏度数值？请说明两张图各自表示什么，以及实验条件为何影响判断。",
    "expected_answer_summary": "无法给出客户板的保证上限。图 7.4 是演示板的结温随时间变化曲线，图 7.5 是该板的结温升高量随电流变化的估算。两图的实验条件不足以确定客户板的稳态绝对结温。",
    "atomic_claims": [
      "仅凭 30 A 连续电流，无法确定客户 PCB 上稳态结温的保证上限。",
      "图 7.4 的纵轴为结温 Tj，横轴为时间，曲线对应不同的连续电流。",
      "图 7.5 的纵轴为结温变化量 ΔTj，拟合式给出的是温升估算。",
      "热评估使用室温、无外部主动散热的演示板，结果依赖 PCB 的铺铜与散热条件。"
    ],
    "gold_sources": [
      {"filename": "NSM2013_Datasheet.pdf", "page": 25, "locator": "第 7.3 节 Thermal Evaluation 的实验条件及图 7.4"},
      {"filename": "NSM2013_Datasheet.pdf", "page": 26, "locator": "图 7.5 的纵轴、拟合曲线及图下关于演示板适用范围的说明"}
    ]
  }
]
```
