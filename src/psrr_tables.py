"""Read typical PSRR rows from a named device's electrical characteristics section."""
from functools import lru_cache
from pathlib import Path
import re

import pymupdf
import pdfplumber

from src.current_tables import _header_centres, _named_rows


@lru_cache(maxsize=32)
def _read_rows(path, model, modified):
    rows = []
    active = False
    with pymupdf.open(path) as pdf, pdfplumber.open(path) as tables_pdf:
        for page in pdf:
            blocks = page.get_text("blocks")
            headings = []
            for block in blocks:
                title = block[4].strip().split("\n")[0].strip()
                if re.match(r"^\d+(?:\.\d+)*\.\s+[A-Z]", title):
                    headings.append((block[1], bool(re.fullmatch(
                        r"\d+(?:\.\d+)*\.\s+Electrical Characteristics:\s*" + re.escape(model),
                        title, re.I))))
            events = list(headings)
            if (active or any(flag for _, flag in headings)) and "psrr" in page.get_text().lower():
                events.extend((table.bbox[1], table) for table in tables_pdf.pages[page.number].find_tables())
            for _, event in sorted(events, key=lambda item: item[0]):
                if isinstance(event, bool):
                    active = event
                    continue
                if not active:
                    continue
                required = {"Symbol", "Min", "Typ", "Max", "Unit", "Comments"}
                centres = _header_centres(event, required)
                if centres.keys() != required:
                    continue
                for fields in _named_rows(event, centres):
                    symbol = "".join(fields.get("Symbol", "").split())
                    typ = fields.get("Typ", "")
                    unit = fields.get("Unit", "")
                    comment = " ".join(fields.get("Comments", "").split())
                    rail = re.search(r"\bVDD[12]\b", comment, re.I)
                    if (not re.fullmatch(r"PSRR(?:ac|dc)", symbol, re.I) or unit != "dB"
                            or not rail or not re.fullmatch(r"[-+]?\d+(?:\.\d+)?", typ)):
                        continue
                    rows.append(f"| {model} | {rail[0]} | {symbol} | {typ} dB | {comment} | "
                                f"已匹配原表行列 [{path.name}, P.{page.number + 1}] |")
    return tuple(rows)


def psrr_evidence(query, target_docs, directory):
    if not re.search(r"PSRR|电源抑制比", query, re.I) or len(target_docs) != 1:
        return None
    models = set(re.findall(r"\bNS[IM]\d+[A-Z0-9]*(?:-[A-Z0-9]+)?\b", query.upper(), re.ASCII))
    if len(models) != 1:
        return None
    path = Path(directory) / (target_docs[0] + ".pdf")
    if path.parent != Path(directory):
        return ()
    try:
        return _read_rows(path, models.pop(), path.stat().st_mtime_ns)
    except (OSError, RuntimeError, ValueError):
        return ()


def unsupported_psrr_values(answer, rows):
    if rows is None:
        return False
    for line in answer.splitlines():
        if "PSRR_ROW_" in line:
            return True
        if line.strip() in rows:
            continue
        if re.search(r"[−+\-]?\d+(?:\.\d+)?\s*dB\b", line, re.I):
            return True
        if "|" in line and re.search(r"(?:^|\|)\s*[*`]*[−+\-]?\d+(?:\.\d+)?[*`]*\s*(?:\||$)", line):
            return True
    return False


def render_psrr_selection(answer, rows, query=""):
    """Expand selected source rows without asking the model to transcribe numbers."""
    requested = set()
    for clause in re.split(r"[。！？?；;]", query.upper()):
        rails = re.findall(r"VDD[12]", clause)
        modes = set()
        if re.search(r"交流|\bAC\b|纹波", clause):
            modes.add("PSRRAC")
        if re.search(r"直流|\bDC\b", clause):
            modes.add("PSRRDC")
        if len(modes) == 1:
            requested.update((rail, next(iter(modes))) for rail in rails)
    restrict_pairs = {rail for rail, _ in requested} == {"VDD1", "VDD2"} and len({m for _, m in requested}) == 2
    result = []
    seen = set()
    for line in answer.splitlines():
        match = re.fullmatch(r"\s*(?:[-*]\s+)?[`*]*PSRR_ROW_(\d+)[`*]*\s*", line)
        if not match or not 1 <= int(match[1]) <= len(rows):
            result.append(line)
            continue
        index = int(match[1]) - 1
        columns = [cell.strip().upper() for cell in rows[index].strip("|").split("|")]
        if restrict_pairs and (columns[1], columns[2]) not in requested:
            continue
        if not seen:
            result.extend(["", "| 型号 | 电源域 | 符号 | Typ | 原表条件 | 依据 |", "|---|---|---|---|---|---|"])
            insert_at = len(result)
        if index not in seen:
            result.insert(insert_at, rows[index])
            insert_at += 1
            seen.add(index)
    if seen:
        # The selected PDF rows are the only numerical output. Keep separate notes.
        compact = []
        for line in result:
            if line in rows or not re.search(r"\d\s*dB", line, re.I):
                compact.append(line)
            else:
                compact.extend(sentence for sentence in re.split(r"(?<=[。！？])", line)
                               if sentence.strip() and not re.search(r"\d\s*dB", sentence, re.I))
        result = compact
    return "\n".join(result)
