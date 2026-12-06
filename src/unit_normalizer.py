"""基于 Pint 的物理单位 SI 归一化与半导体安规修饰词剥离模块。"""

import re
from typing import Optional, Tuple

import pint

_UREG = pint.UnitRegistry()
# 注册半导体常用补充单位
_UREG.define("bps = 1 / second = bit_per_second")
_UREG.define("kbps = 1000 * bps")
_UREG.define("Mbps = 1000000 * bps")
_UREG.define("Gbps = 1000000000 * bps")

_QUALIFIER_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("rms", re.compile(r"(?:_?rms\b|rms$)", re.IGNORECASE)),
    ("peak", re.compile(r"(?:_?peak\b|peak$|_?pk\b|pk$)", re.IGNORECASE)),
    ("pp", re.compile(r"(?:_?p-p\b|_?pp\b|pp$)", re.IGNORECASE)),
    ("dc", re.compile(r"(?:\bdc\b|_dc\b)", re.IGNORECASE)),
    ("ac", re.compile(r"(?:\bac\b|_ac\b)", re.IGNORECASE)),
)

# 映射到基准 SI 单位目标
_DIM_TARGET_UNIT = {
    "[electric_potential]": "V",
    "[current]": "A",
    "[time]": "s",
    "[capacitance]": "F",
    "[resistance]": "ohm",
    "[power]": "W",
    "[frequency]": "Hz",
    "1 / [time]": "bps",  # 仅当原始单位是 bps/Mbps 等时触发
    "[electric_potential] / [time]": "V/s",
}


def strip_unit_qualifier(raw_unit: Optional[str]) -> Tuple[str, Optional[str]]:
    """
    从原始单位字符串中剥离 rms / peak / pp / dc / ac 等物理修饰词。

    例如：'kVrms' -> ('kV', 'rms'), 'Vpk' -> ('V', 'peak'), 'mA' -> ('mA', None)
    """
    if not raw_unit:
        return "", None

    text = raw_unit.strip()
    qualifier: Optional[str] = None
    for q_name, q_pat in _QUALIFIER_PATTERNS:
        if q_pat.search(text):
            qualifier = q_name
            text = q_pat.sub("", text)
            break

    text = (
        text.replace("µ", "u")
        .replace("μ", "u")
        .replace("℃", "degC")
        .replace("°C", "degC")
        .replace("Ω", "ohm")
        .replace("Ohm", "ohm")
        .strip(" _-()/·")
    )
    # 常见粘连修复，如 "V " -> "V", "degC/W"；并兼容 OCR 将欧姆符号 Ω 误识别为 Q（如 kQ -> kohm）
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"^([munpckMG]?)[Qq]$", r"\1ohm", text)
    return text, qualifier


def _convert_single(val: Optional[float], unit_clean: str, target_unit: str) -> Optional[float]:
    if val is None:
        return None
    qty = val * _UREG(unit_clean)
    return float(qty.to(target_unit).magnitude)


def normalize_spec_values(
    min_raw: Optional[float],
    typ_raw: Optional[float],
    max_raw: Optional[float],
    raw_unit: Optional[str],
) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[str], Optional[str]]:
    """
    将原始 Min/Typ/Max 数值与单位归一化为基准 SI 单位，并剥离修饰词。

    返回: (si_min, si_typ, si_max, si_unit, value_qualifier)
    """
    if not raw_unit or not raw_unit.strip():
        return min_raw, typ_raw, max_raw, None, None

    cleaned, qualifier = strip_unit_qualifier(raw_unit)
    if not cleaned:
        return min_raw, typ_raw, max_raw, raw_unit.strip(), qualifier

    # 温度与热阻保留工程常用 degC / degC/W（不转为开尔文 K）
    lower = cleaned.lower()
    if lower in ("degc", "c"):
        return min_raw, typ_raw, max_raw, "degC", qualifier
    if lower in ("degc/w", "c/w", "k/w"):
        return min_raw, typ_raw, max_raw, "degC/W", qualifier

    # 无量纲比例、百分比、温漂等直接保留原值
    if cleaned in ("%", "ppm", "ppm/degC", "dB", "V/V", "A/A"):
        return min_raw, typ_raw, max_raw, cleaned, qualifier

    try:
        parsed_unit = _UREG.parse_units(cleaned)
    except Exception:
        return min_raw, typ_raw, max_raw, cleaned, qualifier

    target_unit: Optional[str] = None
    if lower.endswith("bps"):
        target_unit = "bps"
    else:
        for cand in ("V", "A", "s", "F", "ohm", "W", "Hz", "V/s"):
            if parsed_unit.is_compatible_with(cand):
                target_unit = cand
                break

    if not target_unit:
        return min_raw, typ_raw, max_raw, cleaned, qualifier

    try:
        si_min = _convert_single(min_raw, cleaned, target_unit)
        si_typ = _convert_single(typ_raw, cleaned, target_unit)
        si_max = _convert_single(max_raw, cleaned, target_unit)
        return si_min, si_typ, si_max, target_unit, qualifier
    except Exception:
        return min_raw, typ_raw, max_raw, cleaned, qualifier
