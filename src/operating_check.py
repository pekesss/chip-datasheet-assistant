"""按订购料号逐项核对用户补充的环境温度和引脚负载。"""

import json
import re

from src.config import DATASHEETS_DIR
from src.current_tables import read_current_source
from src.db import execute_readonly_query, resolve_variant_specs


FOLLOWUP_SEPARATOR = "；本轮更新（以最新条件为准）："


_VOLTAGE = r"(\d+(?:\.\d+)?)\s*V(?![A-Z])"
_RAIL_NAME = r"(VDD\s*[12]|[一二12]次侧|第[一二12]侧)"
_RAIL_UNKNOWN = re.compile(_RAIL_NAME + r"\s*(?:供电|电压)?\s*(?:[=:：]|为)?\s*(?:未知|不确定|待定|未定|未提供|不清楚|UNKNOWN)")
_RAIL_ASSIGN = re.compile(_RAIL_NAME + r"\s*(?:供电|电压|电源)?\s*(?:[=:：]|(?:恢复|改|降|升)?[为至到回]|是)?\s*" + _VOLTAGE)
_RAIL_PAIR = re.compile(r"VDD\s*1\s*[/、和与=]\s*VDD\s*2\s*(?:均|都|同)?\s*[=:：为]?\s*" + _VOLTAGE)
_RAIL_LIST = re.compile(r"(?:VDD\s*1\s*[/、和与]\s*VDD\s*2|两侧(?:供电|电压|电源)?)\s*分别(?:为|是)?\s*"
                        + _VOLTAGE + r"\s*[/、,，和与]\s*" + _VOLTAGE)


def _read_rails(turn, rails):
    """Keep a voltage on the named rail until a later turn explicitly replaces it."""
    assignments = {}
    for pattern in (_RAIL_LIST, _RAIL_PAIR, _RAIL_ASSIGN, _RAIL_UNKNOWN):
        for match in list(pattern.finditer(turn)):
            if pattern is _RAIL_LIST:
                updates = {1: float(match[1]), 2: float(match[2])}
            elif pattern is _RAIL_PAIR:
                updates = {1: float(match[1]), 2: float(match[1])}
            else:
                rail = 1 if re.search(r"[1一]", match[1]) else 2
                updates = {rail: None if pattern is _RAIL_UNKNOWN else float(match[2])}
            for side, voltage in updates.items():
                if side in assignments and assignments[side] != voltage:
                    return None
                assignments[side] = voltage
            turn = turn.replace(match[0], " ", 1)
    other = re.findall(r"(?<![\d.±+\-])" + _VOLTAGE, turn)
    if other:
        if assignments or len(set(other)) != 1 or re.search(_RAIL_NAME + r"|一侧|单侧|另一侧|某侧|输入侧|输出侧|原边|副边", turn):
            # Unassigned or ambiguous voltage literals cannot establish equal rails.
            rails.clear()
            return re.sub(_VOLTAGE, " ", turn)
        assignments = {1: float(other[0]), 2: float(other[0])}
        turn = re.sub(_VOLTAGE, " ", turn)
    for rail, value in assignments.items():
        if value is None:
            rails.pop(rail, None)
        else:
            rails[rail] = value
    return turn


def budget_point(mpn, numbers):
    parts = [mpn]
    if "V" in numbers:
        parts.append(f"双侧供电 {numbers['V']:g} V")
    else:
        parts.extend(f"{side}={numbers[side]:g} V" for side in ("VDD1", "VDD2") if side in numbers)
    parts.extend(f"{label} {numbers[unit]:g} {unit}" for unit, label in (("Mbps", "速率"), ("pF", "负载"))
                 if unit in numbers)
    return " · ".join(parts)


def current_budget_inputs(query, *, allow_missing=False):
    """Resolve one part and one operating point, applying explicit follow-up overrides."""
    mpns = set(re.findall(r"NS[IM]\d[A-Z0-9]*-[A-Z0-9]+", query.upper()))
    both = all(s in query.upper() for s in ("IDD1", "IDD2")) or re.search(
        r"两侧(?:的)?(?:供电|电源)?电流|两侧(?:的)?(?:供电|电源)预算", query)
    if len(mpns) != 1 or not both or re.search(
        r"引脚|封装|功耗|寿命|温升|裕量|[<>≤≥]|°\s*C|℃|pin|power", query, re.I
    ):
        return None
    if re.search(r"静态|静止|待机|空载|空闲|高电平|低电平|quiescent|standby|idle", query, re.I):
        return None
    mpn = mpns.pop()
    numbers = {}
    rails = {}
    for turn in query.upper().split(FOLLOWUP_SEPARATOR):
        remainder = _read_rails(turn.replace(mpn, ""), rails)
        if remainder is None:
            return None
        remainder = re.sub(r"(?:IDD|VDD)\s*[12]", "", remainder)
        for unit in ("Mbps", "pF"):
            pattern = rf"(?<![\d.±+\-])([\d]+(?:\.\d+)?)\s*{unit}(?![A-Za-z])"
            values = {float(v) for v in re.findall(pattern, remainder, re.I)}
            if len(values) > 1:
                return None
            if values:
                numbers[unit] = values.pop()
                remainder = re.sub(pattern, "", remainder, flags=re.I)
        if re.search(r"\d", remainder):
            return None
    if len(rails) == 2 and rails[1] == rails[2]:
        numbers["V"] = rails[1]
    else:
        numbers.update({f"VDD{side}": value for side, value in rails.items()})
    return (mpn, numbers) if allow_missing or {"V", "Mbps", "pF"} <= numbers.keys() else None


_CONDITIONS = {"V": ("双侧供电", "VDD1/VDD2"), "Mbps": ("速率", "data_rate"), "pF": ("负载", "CL")}


def _condition_number(value, unit):
    tolerance = r"(?:\s*±\s*\d+(?:\.\d+)?\s*%)?" if unit == "V" else ""
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*" + unit + tolerance, str(value), re.I)
    return float(match[1]) if match else None


def _source_row(row, datasheets_dir):
    """Only attest a column when the scoped physical PDF row corroborates it."""
    section = row.get("source_section") or ""
    page = row.get("source_page")
    doc = row["doc_id"]
    pdf = datasheets_dir / (doc + ".pdf")
    if not page or pdf.parent != datasheets_dir or not pdf.is_file():
        return None, None
    try:
        header, cells = read_current_source(pdf, section, page, pdf.stat().st_mtime_ns)
    except (OSError, ValueError, RuntimeError):
        return None, None
    matches = [cell for cell in cells if cell.scope_value == row.get("scope_value")
               and cell.param_symbol == row["param_symbol"] and cell.source_page == page
               and cell.raw_unit == row["raw_unit"]]
    if len(matches) != 1:
        return None, None
    source = matches[0]
    return header, source


def build_current_budget(query, db_path, target_docs, datasheets_dir=DATASHEETS_DIR):
    request = current_budget_inputs(query, allow_missing=True)
    if request is None:
        return None
    mpn, numbers = request
    budget = {"point": budget_point(mpn, numbers), "rows": [], "issues": [], "changes": [], "complete": False}
    if FOLLOWUP_SEPARATOR in query:
        prev = current_budget_inputs(query.rsplit(FOLLOWUP_SEPARATOR, 1)[0], allow_missing=True)
        if prev and prev[0] == mpn:
            budget["changes"] = [f"{label}从 {prev[1][u]:g} {u} 改为 {numbers[u]:g} {u}"
                                 for u, (label, _) in _CONDITIONS.items()
                                 if u in prev[1] and u in numbers and prev[1][u] != numbers[u]]
            if "V" not in prev[1] or "V" not in numbers:
                for side in ("VDD1", "VDD2"):
                    before = prev[1].get(side, prev[1].get("V"))
                    after = numbers.get(side, numbers.get("V"))
                    if before is not None and after is not None and before != after:
                        budget["changes"].append(f"{side} 从 {before:g} V 改为 {after:g} V")
    missing = [label for u, (label, _) in _CONDITIONS.items() if u not in numbers]
    if "VDD1" in numbers or "VDD2" in numbers:
        missing.remove("双侧供电")
        missing.extend(side + " 电压" for side in ("VDD1", "VDD2") if side not in numbers)
        if "VDD1" in numbers and "VDD2" in numbers:
            budget["issues"].append("两侧供电不同，当前预算仅支持等电压电流表，需核对分别覆盖 VDD1、VDD2 的原表工况。")
            return budget
    if "双侧供电" in missing:
        missing[missing.index("双侧供电")] = "VDD1 和 VDD2 各自的电压"
    if missing:
        budget["issues"].append("请补充 " + "、".join(missing) + "，以便匹配电流表。")
        return budget
    if len(target_docs) != 1:
        budget["issues"].append("当前未能唯一确定该订购料号的手册。")
        return budget
    matches = {"IDD1": [], "IDD2": []}
    loads = set()
    for row in resolve_variant_specs(db_path, mpn, categories=["ELECTRICAL_CHAR"]):
        symbol = re.fullmatch(r"(IDD[12])\((\d+(?:\.\d+)?)M\)", row["param_symbol"] or "", re.I)
        if (not symbol or float(symbol[2]) != numbers["Mbps"] or row["doc_id"] != target_docs[0]
                or row["raw_unit"] != "mA"):
            continue
        try:
            tc = json.loads(row["test_conditions"])
        except (TypeError, ValueError):
            continue
        if not isinstance(tc, dict) or any(_condition_number(tc.get(_CONDITIONS[u][1]), u) != numbers[u]
                                           for u in ("V", "Mbps")):
            continue
        load = _condition_number(tc.get("CL"), "pF")
        if load is not None:
            loads.add(load)
        if load == numbers["pF"]:
            matches[symbol[1].upper()].append((row, tc))
    if loads and numbers["pF"] not in loads:
        available = "、".join(f"{load:g} pF" for load in sorted(loads))
        budget["issues"].append(f"在该供电和速率下，已找到的记录对应负载 {available}；未匹配到 {numbers['pF']:g} pF 的电流行。")
        return budget
    for domain, candidates in matches.items():
        if not candidates:
            budget["issues"].append(f"{domain} 缺少与当前工况匹配的规格行。")
            continue
        if len(candidates) != 1 or candidates[0][0].get("conflict"):
            budget["issues"].append(f"{domain} 存在多条冲突记录。")
            continue
        row, tc = candidates[0]
        if not tc.get("Ta") or not tc.get("typical") or not row.get("source_page"):
            budget["issues"].append(f"{domain} 的温度条件或数据页记录不全。")
            continue
        header, source = _source_row(row, datasheets_dir)
        if source:
            original = json.loads(source.test_conditions)
            if any(tc.get(key) != original.get(key) for key in ("VDD1/VDD2", "data_rate", "CL", "Ta", "typical")):
                budget["issues"].append(f"{domain} 的规格库工况与原表不一致。")
                continue
        evidence = {"symbol": row["param_symbol"], "doc": row["doc_id"], "page": row["source_page"],
                    "header_page": header, "voltage": tc["VDD1/VDD2"], "temperature": tc["Ta"],
                    "typical_at": tc["typical"], "scope": row.get("scope_value", ""),
                    "quote": row.get("source_quote") or "", "matched": bool(source)}
        for key, label in (("typ_raw", "典型值"), ("max_raw", "最大值")):
            value = row[key]
            if value is None:
                budget["issues"].append(f"{domain} 的{label}列缺失。")
            elif source and value != getattr(source, key):
                value = None
                budget["issues"].append(f"{domain} 的{label}与原表列不一致。")
            evidence[key] = value
        if evidence["typ_raw"] is None or evidence["max_raw"] is None:
            evidence["quote"] = ""
        elif source:
            evidence["quote"] = source.source_quote
        budget["rows"].append(evidence)
    budget["complete"] = len(budget["rows"]) == 2 and not budget["issues"]
    return budget


def render_current_budget(budget):
    lines = [f"**{budget['point']}**"]
    conditions = []
    for r in budget["rows"]:
        header = f" [{r['doc']}.pdf, P.{r['header_page']}]" if r["header_page"] else ""
        note = f"供电范围 {r['voltage']}，Ta = {r['temperature']}，典型值条件为 {r['typical_at']}。{header}"
        conditions.append(note)
    if conditions:
        if len(set(conditions)) == 1:
            lines.extend(["", conditions[0]])
        else:
            lines.extend(["", *[f"- {r['symbol']}：{note}" for r, note in zip(budget["rows"], conditions)]])
        lines.extend(["", "| 电流符号 | 典型值 (mA) | 最大值 (mA) | 数据依据 |", "|---|---|---|---|"])
    for r in budget["rows"]:
        values = [f"{r[k]:g}" if r[k] is not None else "待核对" for k in ("typ_raw", "max_raw")]
        status = "规格库记录"
        if r["matched"]:
            status = "已匹配原表行列" if "待核对" not in values else "仅匹配有值的列"
            if values == ["待核对", "待核对"]:
                status = "数值待核对"
        lines.append(f"| {r['symbol']} | {values[0]} | {values[1]} | {status} [{r['doc']}.pdf, P.{r['page']}] |")
    if budget["issues"]:
        lines.extend(["", "待核对：" + " ".join(budget["issues"])])
    if budget["changes"]:
        lines.extend(["", "本轮变更：" + "，".join(budget["changes"]) + "。"])
    return "\n".join(lines)


def exact_current_budget(query, db_path, target_docs):
    """Compatibility entry point for callers requesting matching current rows."""
    budget = build_current_budget(query, db_path, target_docs)
    if not budget or not budget["rows"]:
        return None
    pages = {r["page"] for r in budget["rows"]}
    pages.update(r["header_page"] for r in budget["rows"] if r["header_page"])
    return render_current_budget(budget), pages


def check_pin_load(query, db_path, target_docs):
    """返回可复核的局部判断。多料号、歧义输入或缺少匹配规格时交回常规问答。"""
    mpns = set(re.findall(r"NS[IM]\d[A-Z0-9]*-[A-Z0-9]+", query.upper()))
    if len(mpns) != 1 or len(target_docs) != 1:
        return None
    temps = re.findall(r"(?:环境温度|Ta)\s*[为=:：]?\s*([+-]?\d+(?:\.\d+)?)\s*(?:°\s*C|℃)", query, re.I)
    loads = re.findall(r"(?:输出(?:引脚)?电流|Iout)\s*[为=:：]?\s*([+-]?\d+(?:\.\d+)?)\s*mA\b", query, re.I)
    if len(temps) != 1 or len(loads) != 1:
        return None

    mpn = mpns.pop()
    doc = target_docs[0]
    rows = resolve_variant_specs(db_path, mpn, categories=["RECOMMENDED_OPERATING", "ELECTRICAL_CHAR"])
    tempspec = [r for r in rows if r["doc_id"] == doc and r["spec_category"] == "RECOMMENDED_OPERATING"
                and r["param_name_std"] == "operating_temperature" and r["raw_unit"] in ("℃", "°C")
                and r["min_raw"] is not None and r["max_raw"] is not None]
    if len(tempspec) != 1:
        return None
    temp, current = float(temps[0]), abs(float(loads[0]))
    spec = tempspec[0]
    low, high = spec["min_raw"], spec["max_raw"]
    pages = {spec["source_page"]}
    relation = "落在" if low <= temp <= high else "超出"
    lines = [f"**{mpn} 工况核对**", f"- 环境温度 {temp:g} °C {relation}手册推荐范围 "
             f"{low:g} 至 {high:g} °C。[{doc}.pdf, P.{spec['source_page']}]"]
    for symbol, pin in (("VOH", "IOH"), ("VOL", "IOL")):
        matches = [r for r in rows if r["doc_id"] == doc and (r["param_symbol"] or "").upper() == symbol
                   and r["spec_category"] == "ELECTRICAL_CHAR"]
        if len(matches) != 1:
            return None
        row = matches[0]
        try:
            conditions = json.loads(row["test_conditions"])
        except (ValueError, TypeError):
            return None
        if not isinstance(conditions, dict):
            return None
        bound = re.fullmatch(r"(?:≤|<=)\s*(\d+(?:\.\d+)?)\s*mA", str(conditions.get(pin, "")), re.I)
        if not bound:
            return None
        limit = float(bound[1])
        relation = "满足" if current <= limit else "超出"
        page = row["source_page"]
        pages.add(page)
        lines.append(f"- {symbol} 的测试条件为 {pin} ≤ {limit:g} mA。若该输出状态的引脚电流幅值为 "
                     f"{current:g} mA，则{relation}这一电流条件。[{doc}.pdf, P.{page}]")
    lines.append("以上仅核对环境温度与输出电平的负载条件。整机长期运行仍需结合实际供电波动、"
                 "接收端逻辑电平要求及最坏功耗下的板级散热与结温确认。")
    return "\n\n".join(lines), pages

def same_voltage_bus_limits(query, db_path, target_docs):
    """Resolve a stated equal-potential fault from scoped recommended and absolute rows."""
    if (len(target_docs) != 2 or not re.search(r"同一数值|同一电位|同电位|相同电压", query)
            or not re.search(r"CAN[HL]", query, re.I) or not re.search(r"推荐.*上限", query)
            or not re.search(r"绝对最大", query) or not re.search(r"正上限|正电压", query)):
        return None
    supply = re.search(r"\b(V(?:CC|DD)\d*)\s*[-−－]\s*(V(?:EE|SS)\d*)\b", query, re.I | re.ASCII)
    if not supply:
        return None
    symbol = "".join(supply.groups()).lower()
    source, recommended, absolute = [], [], []
    for doc in target_docs:
        specs = execute_readonly_query(db_path,
            "SELECT doc_id, scope_level, scope_value, spec_category, param_symbol, param_name_std, "
            "max_raw, source_page FROM spec_parameters WHERE doc_id=? AND raw_unit='V' "
            "AND max_raw IS NOT NULL AND source_page IS NOT NULL "
            "AND spec_category IN ('RECOMMENDED_OPERATING','ABSOLUTE_MAX_RATING')",
            (doc,), max_rows=1000)
        for row in specs:
            if row["scope_level"] != "FAMILY" and not re.search(
                    r"(?<![A-Z0-9])" + re.escape(row["scope_value"] or "") + r"(?![A-Z0-9])", query, re.I):
                continue
            is_rec = row["spec_category"] == "RECOMMENDED_OPERATING"
            if is_rec and re.sub(r"[^a-z0-9]", "", (row["param_symbol"] or "").lower()) == symbol:
                source.append(row)
            if row["param_name_std"] in {"voltage_at_bus_pins", "bus_pin_voltage"}:
                (recommended if is_rec else absolute).append(row)
    if any(len(group) != 1 for group in (source, recommended, absolute)):
        return None
    a, b, c = source[0], recommended[0], absolute[0]
    if a["doc_id"] == b["doc_id"] or b["doc_id"] != c["doc_id"]:
        return None
    return [("故障源推荐上限（题设同电位）", a), ("总线引脚推荐正上限", b), ("总线引脚绝对最大正上限", c)]


def render_bus_limits(limits):
    lines = ["| 故障路径与边界 | 电压 | 规格符号 | 手册依据 |", "|---|---|---|---|"]
    for label, row in limits:
        lines.append(f"| {label} | {row['max_raw']:g} V | {row['param_symbol']} | "
                     f"[{row['doc_id']}.pdf, P.{row['source_page']}] |")
    source, recommended, absolute = [row["max_raw"] for _, row in limits]
    if source > absolute:
        conclusion = "故障电压超过绝对最大正上限。"
    elif source > recommended:
        conclusion = "故障电压超过推荐正上限，不能保证正常通信。"
    else:
        conclusion = "故障电压处于该引脚的正向电压边界内，仅凭这一项不能保证正常通信。"
    return "\n".join([*lines, "", conclusion])
