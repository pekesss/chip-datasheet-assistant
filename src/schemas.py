"""四层多变体芯片规格书 SQLite Schema 对应的 Pydantic v2 数据模型。"""

import json
from typing import Literal, Optional
from pydantic import BaseModel, Field, model_validator

ScopeLevel = Literal["FAMILY", "SUB_MODEL", "PACKAGE", "MPN"]
SpecCategory = Literal[
    "ABSOLUTE_MAX_RATING",
    "RECOMMENDED_OPERATING",
    "ELECTRICAL_CHAR",
    "SWITCHING_CHAR",
    "INSULATION_SAFETY",
    "THERMAL_INFO",
]
ConfidenceLevel = Literal["high", "medium", "low"]


class DocumentMeta(BaseModel):
    """文档元数据（含 SHA-256 防修订版混用）。"""

    doc_id: str = Field(..., description="文档唯一标识，例如 NSI822x_Datasheet")
    doc_sha256: str = Field(..., description="源 PDF 文件 SHA-256 哈希")
    vendor: str = Field(default="NOVOSENSE", description="芯片厂商")
    family_name: str = Field(..., description="器件家族名，如 NSi822x / NSi6602")
    category: str = Field(..., description="器件品类，如 Digital Isolator / Isolated Gate Driver")
    revision: Optional[str] = Field(default=None, description="规格书修订版本号，如 Rev 2.0")
    total_pages: int = Field(..., ge=1, description="PDF 总页数")


class PartVariant(BaseModel):
    """可订购料号与封装变体（显式拆解一书多芯 / 一芯多封装）。"""

    mpn: str = Field(..., description="完整可订购料号，如 NSI8220W0-DSPR / NSI6602B-DSWR")
    doc_id: str = Field(..., description="关联文档 ID")
    sub_model: str = Field(..., description="子型号，如 NSI8220 / NSI8221 / NSI6602B")
    package_code: str = Field(..., description="标准封装代码，如 SOP8 / SOW8 / SOP16 / SOW16 / LGA13")
    channel_config: Optional[str] = Field(default=None, description="通道配置，如 2/0 或 1/1 或 Dual-Ch")
    default_output: Optional[str] = Field(default=None, description="默认输出状态，如 High / Low")
    isolation_grade: Optional[str] = Field(default=None, description="标称隔离耐压，如 5kVrms / 3kVrms")
    auto_grade: Optional[str] = Field(default=None, description="车规/工业等级，如 AEC-Q100 / Industrial")


class SpecParameter(BaseModel):
    """标准化电气/热学/安规参数记录（物理隔离极限值 + 测试条件 + 页码证据）。"""

    doc_id: str
    scope_level: ScopeLevel
    scope_value: str = Field(..., description="作用域取值，如 ALL / NSI8220 / SOW16 / NSI6602B-DSWR")
    spec_category: SpecCategory
    param_symbol: Optional[str] = Field(default=None, description="参数符号，如 VDD / VISO / CMTI / RthetaJA")
    param_name_std: str = Field(..., description="标准化英文参数名，如 supply_voltage / withstand_isolation_voltage")
    min_raw: Optional[float] = None
    typ_raw: Optional[float] = None
    max_raw: Optional[float] = None
    raw_unit: Optional[str] = None
    si_min: Optional[float] = None
    si_typ: Optional[float] = None
    si_max: Optional[float] = None
    si_unit: Optional[str] = None
    value_qualifier: Optional[str] = Field(
        default=None, description="物理修饰词隔离：rms / peak / dc / pp / ac"
    )
    test_conditions: str = Field(default="{}", description="JSON 格式测试条件，如 {\"VDD\":\"5V\",\"Ta\":\"25C\"}")
    footnote_text: Optional[str] = None
    source_page: int = Field(..., ge=1)
    source_section: str
    source_quote: str = Field(..., description="原始表格行摘录，供后置核验与引用展示")
    confidence: ConfidenceLevel = "high"

    @model_validator(mode="after")
    def _validate_scope_and_conditions(self) -> "SpecParameter":
        if self.scope_level == "FAMILY" and self.scope_value != "ALL":
            raise ValueError("scope_level 为 FAMILY 时，scope_value 必须为 'ALL'")
        tc = (self.test_conditions or "{}").strip()
        try:
            parsed = json.loads(tc)
        except Exception as exc:
            raise ValueError(f"test_conditions 必须为合法 JSON 字符串: {exc}") from exc
        if isinstance(parsed, dict):
            self.test_conditions = json.dumps(parsed, ensure_ascii=False, sort_keys=True)
        return self


class PinDefinition(BaseModel):
    """封装与子型号级引脚定义（支持同封装不同子型号引脚差异）。"""

    doc_id: str
    sub_model: str = Field(default="ALL", description="适用子型号；若所有型号共用填 ALL")
    package_code: str = Field(..., description="封装代码，如 SOP16 / SOW16 / LGA13 / SOP8")
    pin_number: str = Field(..., description="引脚号，如 1 或 4,7")
    pin_name: str = Field(..., description="引脚符号，如 VDD1 / INA / NC / NRC")
    pin_type: Optional[str] = Field(default=None, description="Power / Input / Output / Ground / NC / Other")
    description: Optional[str] = None
    source_page: int = Field(..., ge=1)
