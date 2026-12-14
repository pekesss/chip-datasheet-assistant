"""Read ruled electrical characteristics tables from PDF cell boundaries, including empty cells."""

import json
import re
from functools import lru_cache
from types import SimpleNamespace

import pdfplumber
import pymupdf

from src.schemas import SpecParameter
from src.unit_normalizer import normalize_spec_values


def _header_centres(table, required):
    return {
        text.strip(): (box[0] + box[2]) / 2
        for text, box in zip(table.extract()[0], table.rows[0].cells)
        if box and text and text.strip() in required
    }


def _named_rows(table, centres, header=True):
    """Map each column to its physical cell, including vertically merged cells."""
    start = int(header)
    previous = {}
    for row, texts in zip(table.rows[start:], table.extract()[start:]):
        values = {}
        y = row.bbox[1] + 0.01
        for name, x in centres.items():
            for box, text in zip(row.cells, texts):
                if box and box[0] <= x < box[2]:
                    previous[name] = (box, (text or "").strip())
                    break
            if name in previous:
                box, text = previous[name]
                if box[1] <= y < box[3]:
                    values[name] = text
        yield values


def read_supply_current_table(pdf_path, logical_table):
    """Return records only when every physical data row is accounted for."""
    title = logical_table.section_title
    if not re.search(r"supply current characteristics", title, re.I) or not logical_table.pages:
        return []
    section = re.match(r"\d+(?:\.\d+)+", title)
    if not section:
        return []
    records = []
    active_models = []
    with pdfplumber.open(pdf_path) as pdf:
        for index, page_no in enumerate(logical_table.pages):
            page = pdf.pages[page_no - 1]
            tables = page.find_tables()
            selected = None
            for table_index, table in enumerate(tables):
                top = tables[table_index - 1].bbox[3] if table_index else 0
                if table.bbox[1] <= top:
                    continue
                lead = page.crop((0, top, page.width, table.bbox[1])).extract_text() or ""
                if index:
                    if table_index == 0 and not re.search(r"(?m)^\s*\d+\.\d+\.?\s+[A-Z]", lead):
                        selected = table
                    break
                heading = re.search(r"(?im)^\s*" + re.escape(section[0]) + r"\.?\s+Supply Current Characteristics", lead)
                if not heading:
                    continue
                conditions = " ".join(lead[heading.start():].split())
                rails = re.search(r"VDD1\s*=\s*([\d.]+)\s*V\s*(±\s*[\d.]+\s*%)?\s*,\s*VDD2\s*=\s*([\d.]+)\s*V\s*(±\s*[\d.]+\s*%)?", conditions, re.I)
                temp = re.search(r"Ta\s*=\s*([+-]?\d+)\s*(?:℃|°\s*C)\s*to\s*([+-]?\d+)", conditions, re.I)
                typical = re.search(r"Typical values are at (.+?)\)", conditions, re.I)
                if not rails or rails[1] != rails[3] or rails[2] != rails[4] or not temp or not typical:
                    return []
                tolerance = re.sub(r"\s+", "", rails[2] or "")
                common = {"VDD1/VDD2": (rails[1] + " V " + tolerance).strip(),
                          "Ta": f"{temp[1]} to {temp[2]} °C", "typical": typical[1]}
                selected = table
                break
            if selected is None:
                return []
            required = {"Symbol", "Min", "Typ", "Max", "Unit", "Comments"}
            centres = _header_centres(selected, required)
            if centres.keys() != required:
                return []
            rows = list(_named_rows(selected, centres))
            if not rows:
                return []
            for row in rows:
                symbol = re.sub(r"\s+", "", row.get("Symbol", "")).upper()
                banner_parts = [p for p in symbol.split("/") if p]
                if banner_parts and all(re.fullmatch(r"NS[IM]\d[A-Z0-9-]+", p) for p in banner_parts):
                    active_models = banner_parts
                    continue
                match = re.fullmatch(r"IDD[12]\((Q[01]|[\d.]+M)\)", symbol)
                if not active_models or not match or row.get("Unit") != "mA":
                    return []
                values = [row.get(field, "") for field in ("Min", "Typ", "Max")]
                if not any(values) or any(v and not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", v) for v in values):
                    return []
                low, typ, high = (float(v) if v else None for v in values)
                si_min, si_typ, si_max, si_unit, qualifier = normalize_spec_values(low, typ, high, "mA")
                tc = dict(common)
                note = " ".join(row.get("Comments", "").split())
                if match[1].endswith("M"):
                    tc["data_rate"] = match[1][:-1] + " Mbps"
                    load = re.search(r"C\s*L\s*=\s*([\d.]+)\s*pF", note, re.I)
                    if load:
                        tc["CL"] = load[1] + " pF"
                if not re.fullmatch(r"All Inputs? with [\d.]+\s*Mbps,?\s*C\s*L\s*=\s*[\d.]+\s*pF", note, re.I):
                    tc["comment"] = note
                for model in active_models:
                    records.append(SpecParameter(
                        doc_id=pdf_path.stem, scope_level="SUB_MODEL", scope_value=model,
                        spec_category="ELECTRICAL_CHAR", param_symbol=symbol, param_name_std="supply_current",
                        min_raw=low, typ_raw=typ, max_raw=high, raw_unit="mA",
                        si_min=si_min, si_typ=si_typ, si_max=si_max, si_unit=si_unit, value_qualifier=qualifier,
                        source_page=page_no, source_section=title, test_conditions=json.dumps(tc, ensure_ascii=False),
                        source_quote=f"{model} {symbol} Min={values[0]} Typ={values[1]} Max={values[2]} mA; {note}",
                    ))
    return records

@lru_cache(maxsize=32)
def read_current_source(pdf_path, section, row_page, file_version):
    """Locate the real section heading and reread its cells, including continuation pages."""
    heading = re.match(r"\d+(?:\.\d+)+", section)
    if not heading:
        return None, []
    pattern = re.compile(r"^\s*" + re.escape(heading[0]) + r"\.?\s+Supply Current Characteristics", re.I | re.M)
    with pymupdf.open(pdf_path) as pdf:
        if not 1 <= row_page <= len(pdf):
            return None, []
        for page in range(row_page, 0, -1):
            if pattern.search(pdf[page - 1].get_text()):
                table = SimpleNamespace(section_title=section, pages=range(page, row_page + 1))
                records = read_supply_current_table(pdf_path, table)
                return page, records
    return None, []


_SWITCH_COLUMNS = {"Parameters", "Symbol", "Min", "Typ", "Max", "Unit", "Comments"}
_SECTION_HEADING = re.compile(r"(?m)^\s*\d+(?:\.\d+)+\.?\s+[A-Z]")


def _switch_records(table, centres, header, page_no, title, doc_id, conditions):
    records = []
    for row in _named_rows(table, centres, header):
        if row.keys() != _SWITCH_COLUMNS:
            return []
        symbol = "".join(row["Symbol"].split())
        name = row["Parameters"].split("|")[0].strip()
        values = [row[field] for field in ("Min", "Typ", "Max")]
        unit = row["Unit"]
        if (not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9()-]*", symbol)
                or not re.fullmatch(r"[a-zA-Z][a-zA-Z\s-]+", name)
                or unit not in {"ns", "ps", "Mbps"} or not any(values)
                or any(v and not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", v) for v in values)):
            return []
        low, typ, high = (float(v) if v else None for v in values)
        si_min, si_typ, si_max, si_unit, qualifier = normalize_spec_values(low, typ, high, unit)
        note = " ".join(row["Comments"].split())
        tc = {"default": conditions}
        if note:
            tc["comment"] = note
        records.append(SpecParameter(
            doc_id=doc_id, scope_level="FAMILY", scope_value="ALL", spec_category="SWITCHING_CHAR",
            param_symbol=symbol, param_name_std=re.sub(r"[\s-]+", "_", name.lower()),
            min_raw=low, typ_raw=typ, max_raw=high, raw_unit=unit,
            si_min=si_min, si_typ=si_typ, si_max=si_max, si_unit=si_unit, value_qualifier=qualifier,
            test_conditions=json.dumps(tc, ensure_ascii=False), source_page=page_no, source_section=title,
            source_quote=f"{name} {symbol} Min={values[0]} Typ={values[1]} Max={values[2]} {unit}; {note}",
        ))
    return records


def read_switching_table(pdf_path, logical_table):
    """Read a numbered, family-wide switching table and its ruled continuation."""
    title = logical_table.section_title
    heading = re.fullmatch(r"(\d+(?:\.\d+)+)\.?\s+Switching Characteristics\s*[-–]\s*[\d.]+\s*V Supply", title, re.I)
    if not heading or not logical_table.pages or getattr(logical_table, "footnotes_map", None):
        return []
    pages = list(logical_table.pages)
    if pages != list(range(pages[0], pages[-1] + 1)):
        return []
    records = []
    centres = {}
    with pdfplumber.open(pdf_path) as pdf:
        for page_no in range(pages[0], min(pages[-1] + 1, len(pdf.pages)) + 1):
            page = pdf.pages[page_no - 1]
            tables = page.find_tables()
            matched = False
            for i, table in enumerate(tables):
                top = tables[i - 1].bbox[3] if i else 0
                if top >= table.bbox[1]:
                    continue
                lead = page.crop((0, top, page.width, table.bbox[1])).extract_text() or ""
                if not records:
                    found = re.search(r"(?im)^\s*" + re.escape(title.strip()), lead)
                    if not found:
                        continue
                    conditions = " ".join(lead[found.end():].split())
                    if not conditions.startswith("(VDD1=") or not conditions.endswith(")"):
                        return []
                    centres = _header_centres(table, _SWITCH_COLUMNS)
                    if centres.keys() != _SWITCH_COLUMNS:
                        return []
                    header = True
                else:
                    if i or _SECTION_HEADING.search(lead):
                        break
                    local_centres = _header_centres(table, _SWITCH_COLUMNS)
                    header = bool(local_centres)
                    if header and page_no > pages[-1]:
                        break
                    if header and local_centres.keys() != _SWITCH_COLUMNS:
                        return []
                    if header:
                        centres = local_centres
                part = _switch_records(table, centres, header, page_no, title, pdf_path.stem, conditions)
                if not part:
                    if page_no <= pages[-1]:
                        return []
                    break
                symbols = [r.param_symbol for r in [*records, *part]]
                if len(set(symbols)) != len(symbols):
                    return []
                records.extend(part)
                matched = True
                # Another section/table on this page ends the continuation.
                if i + 1 < len(tables):
                    return records if page_no >= pages[-1] else []
                break
            if not matched and page_no <= pages[-1]:
                return []
    return records
