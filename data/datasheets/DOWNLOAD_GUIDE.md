# 纳芯微公开芯片 Datasheet 清单与获取指南

本项目选取纳芯微电子（NOVOSENSE）公开产品线中的 **9 份典型芯片数据手册**，覆盖**数字隔离器、隔离栅极驱动器、电流传感器、隔离采样放大器、隔离 CAN 收发器**五大品类，用于构建多维度参数对比与技术问答评测集。

---

## 一、9 份目标芯片手册清单

| 序号 | 建议文件名 | 覆盖芯片型号 | 品类 | 关键选型与问答特点 |
| :---: | :--- | :--- | :--- | :--- |
| 1 | `NSI822x_Datasheet.pdf` | NSi8220 / NSi8221 等 | 双通道数字隔离器 | 2/0 与 1/1 通道配置、2.5V–5.5V、3.75/5kVrms |
| 2 | `NSI824x_Datasheet.pdf` | NSi8240 / NSi8241 等 | 四通道数字隔离器 | 4/0 与 3/1 通道、150Mbps、多封装耐压对比 |
| 3 | `NSI6601_Datasheet.pdf` | NSi6601 | 单通道隔离栅极驱动器 | 5A 峰值电流、IGBT/MOSFET/SiC 驱动 |
| 4 | `NSI6602_Datasheet.pdf` | NSi6602 | 双通道隔离栅极驱动器 | 4A/6A 峰值电流、驱动侧最高 25V、UVLO |
| 5 | `NSI66x1A_NSI6611_Datasheet.pdf` | NSi6611 / NSi6651 等 | 智能单通道隔离驱动器 | 10A 峰值电流、DESAT 退饱和保护、米勒钳位、软关断 |
| 6 | `NSM2013_Datasheet.pdf` | NSM2013 | 集成式霍尔电流传感器 | 5kVrms 隔离、10kV 浪涌防护、多电流档位 |
| 7 | `NSI1300_Datasheet.pdf` | NSi1300 | 隔离电流采样放大器 | ±50mV / ±250mV 线性输入、5kVrms、分流采样 |
| 8 | `NSI1311_Datasheet.pdf` | NSi1311 | 隔离电压采样放大器 | 高阻输入电压采样、增强型隔离 |
| 9 | `NSI1042-Q1_Datasheet.pdf` | NSi1042-Q1 | 隔离 CAN 收发器 | 车规级 CAN/CAN-FD 通信接口隔离 |

---

## 二、若个别 PDF 需手动补齐的方法

如因网络原因有部分手册未自动下载成功，请直接访问纳芯微官网：
1. 打开 [https://www.novosns.com](https://www.novosns.com)；
2. 在页面右上角搜索框输入上方料号（如 `NSi8220`、`NSM2013`、`NSi6611`）；
3. 进入对应产品详情页，在“技术文档 / Datasheet”栏目下载英文或中文最新版 PDF，放入本目录（`data/datasheets/`）并按上表命名。
