"""按订购料号逐项核对用户补充的环境温度和引脚负载。"""

import json
import re

from src.db import resolve_variant_specs


def exact_current_budget(query, db_path, target_docs):
    """仅使用同一料号、同一工况下完整且无冲突的两个供电电流规格。"""
    mpns = set(re.findall(r"NS[IM]\d[A-Z0-9]*-[A-Z0-9]+", query.upper()))
    if len(mpns) != 1 or len(target_docs) != 1 or not all(s in query.upper() for s in ("IDD1", "IDD2")):
        return None
    if re.search(r"引脚|封装|功耗|寿命|温升|裕量|[<>≤≥]|°\s*C|℃|pin|power", query, re.I):
        return None
    numbers = {}
    remainder = query.upper().replace(next(iter(mpns)), "").replace("IDD1", "").replace("IDD2", "")
    for unit in ("V", "Mbps", "pF"):
        pattern = rf"(?<![\d.±+\-])([\d]+(?:\.\d+)?)\s*{unit}(?![A-Za-z])"
        matches = set(re.findall(pattern, remainder, re.I))
        if len(matches) != 1:
            return None
        numbers[unit] = float(matches.pop())
        remainder = re.sub(pattern, "", remainder, flags=re.I)
    if re.search(r"\d", remainder):
        return None
    mpn = mpns.pop()
    matches = {}
    for row in resolve_variant_specs(db_path, mpn, categories=["ELECTRICAL_CHAR"]):
        symbol = re.fullmatch(r"(IDD[12])\(\d+(?:\.\d+)?M\)", row["param_symbol"] or "", re.I)
        if not symbol or row["doc_id"] != target_docs[0] or row["raw_unit"] != "mA":
            continue
        if row["typ_raw"] is None or row["max_raw"] is None or row.get("conflict"):
            continue
        try:
            tc = json.loads(row["test_conditions"])
        except (TypeError, ValueError):
            continue
        if not isinstance(tc, dict):
            continue
        required = {"VDD1/VDD2": ("V", r"(?:\s*±\s*\d+(?:\.\d+)?%)?"),
                    "data_rate": ("Mbps", ""), "CL": ("pF", "")}
        for key, (unit, suffix) in required.items():
            value = re.fullmatch(r"(\d+(?:\.\d+)?)\s*" + unit + suffix, str(tc.get(key, "")), re.I)
            if not value or float(value[1]) != numbers[unit]:
                break
        else:
            domain = symbol[1].upper()
            if domain in matches or not tc.get("typical") or not tc.get("Ta"):
                return None
            matches[domain] = (row, tc)
    if set(matches) != {"IDD1", "IDD2"}:
        return None
    lines = [f"**{mpn} 两侧电源预算**"]
    pages = set()
    for domain in ("IDD1", "IDD2"):
        row, tc = matches[domain]
        pages.add(row["source_page"])
        lines.append(f"- {domain}：典型 {row['typ_raw']:g} mA，最大 {row['max_raw']:g} mA。"
                     f"两侧供电 {tc['VDD1/VDD2']}，{tc['data_rate']}，CL = {tc['CL']}，"
                     f"Ta = {tc['Ta']}；典型值条件为 {tc['typical']}。"
                     f"[{row['doc_id']}.pdf, P.{row['source_page']}]")
    return "\n\n".join(lines), pages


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
