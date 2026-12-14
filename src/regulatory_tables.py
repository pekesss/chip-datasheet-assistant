"""Read numeric ratings from ruled regulatory matrices with an explicit part-number mask."""

import json
import re

import pdfplumber
from bs4 import BeautifulSoup

from src.schemas import SpecParameter
from src.unit_normalizer import normalize_spec_values


def _matrix_records(rows, lead, variants, pdf_path, page_no, section):
    caption = re.search(r"The ([A-Z0-9x-]+) are approved or pending approval by the organizations listed in table\.", lead)
    if not caption:
        return []
    mask = caption[1]
    pattern = re.escape(mask).replace("x", "[A-Z0-9]")
    matches = [v for v in variants if re.fullmatch(pattern, v.mpn)]
    if not matches:
        return []
    packages = {v.package_code for v in matches}
    if len(packages) == 1 and all(v in matches for v in variants if v.package_code in packages):
        scopes = [("PACKAGE", matches[0].package_code)]
    else:
        scopes = [("MPN", v.mpn) for v in matches]
    standards, ratings, ids = rows[1:]
    # The first printed header spans UL and CSA. The five body cells identify each column.
    if not all(word in label for word, label in zip(("UL 1577", "CSA", "VDE", "GB4943", "62368"), standards)):
        return []
    ul = re.search(r"(\d+)\s*Vrms\s+Isolation voltage", ratings[0], re.I)
    withstand = re.fullmatch(r"(\d+)\s*Vrms for (\d+\s*min)", ratings[4], re.I)
    peaks = re.findall(r"\b(VIORM|VIOTM|VIOSM)\s*=\s*(\d+)\s*Vpeak\b", ratings[2], re.I)
    if not ul or ratings[0] != ratings[1] or not withstand or {s for s, _ in peaks} != {"VIORM", "VIOTM", "VIOSM"}:
        return []
    fields = [(0, "UL isolation voltage", "isolation_voltage_rms", ul[1], "Vrms"),
              (1, "CSA isolation voltage", "isolation_voltage_rms", ul[1], "Vrms"),
              (4, "test voltage", "withstand_isolation_voltage", withstand[1], "Vrms")]
    for symbol, value in peaks:
        fields.append((2, symbol, "peak_isolation_voltage", value, "Vpeak"))
    records = []
    for col, symbol, name, value, unit in fields:
        _, si, _, si_unit, qualifier = normalize_spec_values(None, float(value), None, unit)
        conditions = {"model_pattern": mask, "standard": standards[col], "reference": ids[col],
                      "source_status": caption[0], "value_kind": "listed rating",
                      "CQC": f"{standards[3]} / {ratings[3]} / {ids[3]}"}
        if col == 4:
            conditions["duration"] = withstand[2]
        for level, scope in scopes:
            records.append(SpecParameter(
                doc_id=pdf_path.stem, scope_level=level, scope_value=scope, spec_category="INSULATION_SAFETY",
                param_symbol=symbol, param_name_std=name, typ_raw=float(value), raw_unit=unit,
                si_typ=si, si_unit=si_unit, value_qualifier=qualifier, source_page=page_no, source_section=section,
                test_conditions=json.dumps(conditions, ensure_ascii=False),
                source_quote=f"{mask}: {standards[col]} / {ratings[col]} / {ids[col]}",
            ))
    return records


def read_regulatory_matrix(pdf_path, logical_table, variants):
    section = logical_table.section_title
    if not variants or not section.endswith("Regulatory Information"):
        return []
    if len(logical_table.pages) != len(logical_table.html_fragments):
        return []
    records = []
    with pdfplumber.open(pdf_path) as pdf:
        for page_no, fragment in zip(logical_table.pages, logical_table.html_fragments):
            fragment_text = BeautifulSoup(fragment, "lxml").get_text(" ", strip=True)
            page = pdf.pages[page_no - 1]
            matches = []
            bottom = 0
            for table in page.find_tables():
                top = bottom
                bottom = table.bbox[3]
                if top >= table.bbox[1]:
                    continue
                rows = [[" ".join(v.split()) for v in row if v and v.strip()] for row in table.extract()]
                if (len(rows) != 4 or rows[0] != ["UL", "VDE", "CQC", "TUV"]
                        or not all(len(row) == 5 for row in rows[1:]) or not all(i in fragment_text for i in rows[-1])):
                    continue
                lead = page.crop((0, top, page.width, table.bbox[1])).extract_text() or ""
                matches.append(_matrix_records(rows, lead, variants, pdf_path, page_no, section))
            if len(matches) != 1 or not matches[0]:
                return []
            records.extend(matches[0])
    return records
