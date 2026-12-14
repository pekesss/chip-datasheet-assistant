"""按原厂手册指纹应用已核对的规格勘误，与文档入库同事务。"""
import json

DIGITAL = "1dd1a2425e99436743d19dddcc97ca3311136d10bbde8fcb5fc9df1df5a5cb8e"
SENSOR = "d50c5bb522bd19bde1cb787a3b2e31c075af7b66e04448d1f77c06fde5beb7b9"
GATE_DRIVER = "efc3e7e4c104ab458447fe0c1a89fc81250f2dc01de7e5431aa50093069f3cc6"
QUAD_ISOLATOR = "d5d7bca149a5eb6ddf2522bf50f7869a99ff782da7c352695f0450ad5aed5b7b"


def apply_reviewed_pins(conn, doc_id, digest):
    if digest != QUAD_ISOLATOR:
        return
    # 第 3 页图 1.1–1.3 确定每个子型号的方向；表 1.1 合写了 NC/EN1。
    common = {1:"VDD1", 2:"GND1", 3:"INA", 4:"INB", 8:"GND1", 9:"GND2",
              10:"EN2", 13:"OUTB", 14:"OUTA", 15:"GND2", 16:"VDD2"}
    layouts = {
        "NSI8240": ("INC", "IND", "NC", "OUTD", "OUTC"),
        "NSI8241": ("INC", "OUTD", "EN1", "IND", "OUTC"),
        "NSI8242": ("OUTC", "OUTD", "EN1", "IND", "INC"),
    }
    rows = [("ALL", n, symbol) for n, symbol in common.items()]
    for model, symbols in layouts.items():
        rows.extend((model, n, symbol) for n, symbol in zip((5,6,7,11,12), symbols))
    conn.execute("DELETE FROM pin_definitions WHERE doc_id=? AND source_page=3", (doc_id,))
    for model, number, symbol in rows:
        if symbol.startswith("EN"):
            kind, desc = "Input", f"Side {symbol[-1]} output enable: high or open enables output; low selects high impedance"
        elif symbol.startswith(("IN", "OUT")):
            kind = "Input" if symbol.startswith("IN") else "Output"
            desc = f"Logic {kind.lower()} {symbol[-1]}"
        elif symbol == "NC":
            kind, desc = "NC", "Not connected"
        else:
            kind = "Power" if symbol.startswith("VDD") else "Ground"
            desc = f"{kind} for isolator side {symbol[-1]}"
        conn.execute("""
            INSERT INTO pin_definitions
            (doc_id,sub_model,package_code,pin_number,pin_name,pin_type,description,source_page)
            VALUES (?,?,'ALL',?,?,?,?,3)
        """, (doc_id, model, str(number), symbol, kind, desc))


def _review_gate_driver_withstand(conn, doc_id):
    # 第 20 页三张认证表分别对应 LGA13、SOW16/SOW14 和 SOP16。
    conn.execute("""
        DELETE FROM spec_parameters WHERE doc_id=? AND source_page=20
        AND param_name_std IN ('withstand_isolation_voltage','isolation_voltage_rms')
        AND spec_category='INSULATION_SAFETY' AND typ_raw IN (2500,5700,3000)
    """, (doc_id,))
    for package, vrms in [("LGA13", 2500), ("SOW16", 5700), ("SOW14", 5700), ("SOP16", 3000)]:
        conn.execute("""
            INSERT INTO spec_parameters
                (doc_id,scope_level,scope_value,spec_category,param_symbol,param_name_std,
                 typ_raw,raw_unit,si_typ,si_unit,value_qualifier,source_page,source_section,source_quote)
            VALUES (?,'PACKAGE',?,'INSULATION_SAFETY','isolation_voltage','withstand_isolation_voltage',
                    ?,'Vrms',?,'V','rms',20,'7.3. Safety-Related Certifications',?)
        """, (doc_id, package, vrms, vrms, f"{vrms}Vrms Isolation voltage"))


def apply_reviewed_specs(conn, doc_id, digest):
    if digest == QUAD_ISOLATOR:
        conditions = json.dumps({"VDD1/VDD2":"5 V ±10%", "data_rate":"10 Mbps", "CL":"15 pF",
                                 "Ta":"-55 to 125 °C", "typical":"5 V, 25 °C"}, ensure_ascii=False)
        for model, side, typ, maximum in [
            ("NSI8240",1,3.56,5.34), ("NSI8240",2,4.26,6.68),
            ("NSI8241",1,3.74,5.61), ("NSI8241",2,4.09,6.135),
        ]:
            symbol = f"IDD{side}(10M)"
            parsed = conn.execute("""
                SELECT 1 FROM spec_parameters WHERE doc_id=? AND scope_value=? AND source_page=6
                AND param_symbol=? AND typ_raw=? AND max_raw=? AND source_quote LIKE '% Min=% Typ=% Max=%'
            """, (doc_id, model, symbol, typ, maximum)).fetchone()
            if parsed:
                continue
            conn.execute("""
                DELETE FROM spec_parameters WHERE doc_id=? AND scope_value=? AND source_page=6
                AND param_symbol IN (?,?)
            """, (doc_id, model, f"IDD{side}_10M", f"IDD{side}(10M)"))
            conn.execute("""
                INSERT INTO spec_parameters
                (doc_id,scope_level,scope_value,spec_category,param_symbol,param_name_std,typ_raw,max_raw,
                 raw_unit,si_typ,si_max,si_unit,test_conditions,source_page,source_section,source_quote)
                VALUES (?,'SUB_MODEL',?,'ELECTRICAL_CHAR',?,'supply_current',?,?,'mA',?,?,'A',?,6,?,?)
            """, (doc_id,model,f"IDD{side}(10M)",typ,maximum,typ/1000,maximum/1000,conditions,
                  "5.2 Supply Current Characteristics – 5V Supply", f"IDD{side}(10M) {typ} {maximum} mA"))
        return
    if digest == GATE_DRIVER:
        _review_gate_driver_withstand(conn, doc_id)
        return
    if digest == SENSOR:
        conn.execute("""
            UPDATE spec_parameters SET min_raw=0.1, si_min=0.1, max_raw=NULL, si_max=NULL,
                source_page=6, footnote_text='Max = VCC - 0.1 V；[1] Guaranteed by design；[2] Guaranteed by Bench Validation',
                test_conditions='{"TA":"25 °C","CL":"1 nF","RL":"10 kΩ to VCC or GND"}'
            WHERE doc_id=? AND param_name_std='rail_to_rail_output_voltage'
        """, (doc_id,))
    if digest != DIGITAL:
        return
    conn.execute("""
        UPDATE spec_parameters SET source_page=5, test_conditions='{}'
        WHERE doc_id=? AND spec_category='RECOMMENDED_OPERATING'
        AND param_name_std IN ('operating_temperature','data_rate')
    """, (doc_id,))
    for symbol, limit, note in [
        ("VOH", None, "Min = VDD - 0.4 V"),
        ("VOL", 0.4, None),
    ]:
        condition = {"IOH" if symbol == "VOH" else "IOL": "≤4 mA",
                     "VDD1/VDD2": "2.5–5.5 V", "Ta": "-55–125 °C"}
        conn.execute("""
            UPDATE spec_parameters SET min_raw=NULL, si_min=NULL, max_raw=?, si_max=?,
                test_conditions=?, footnote_text=?, source_page=5
            WHERE doc_id=? AND upper(param_symbol)=? AND spec_category='ELECTRICAL_CHAR'
        """, (limit, limit, json.dumps(condition, ensure_ascii=False), note, doc_id, symbol))
    mpns = conn.execute("""
        SELECT mpn FROM part_variants WHERE doc_id=? AND sub_model='NSI8220'
        AND package_code='SOP8' AND mpn LIKE '%-DSPR'
    """, (doc_id,)).fetchall()
    for side, typical, maximum in [(1, 1.87, 2.52), (2, 8.76, 11.83)]:
        symbol = f"IDD{side}(100M)"
        conn.execute("""
            DELETE FROM spec_parameters WHERE doc_id=? AND source_page=8
            AND replace(upper(scope_value),' ','')='NSI8220-DSPR'
            AND upper(replace(param_symbol,'l','I'))=?
        """, (doc_id, symbol))
        for (mpn,) in mpns:
            conn.execute("""
                DELETE FROM spec_parameters WHERE doc_id=? AND scope_level='MPN'
                AND scope_value=? AND source_page=8 AND param_symbol=?
            """, (doc_id, mpn, symbol))
            conn.execute("""
                INSERT INTO spec_parameters
                (doc_id,scope_level,scope_value,spec_category,param_symbol,param_name_std,
                 typ_raw,max_raw,raw_unit,si_typ,si_max,si_unit,test_conditions,
                 source_page,source_section,source_quote)
                VALUES (?,'MPN',?,'ELECTRICAL_CHAR',?,'supply_current',?,?,'mA',?,?,'A',?,8,?,?)
            """, (doc_id, mpn, symbol, typical, maximum, typical/1000, maximum/1000,
                  json.dumps({"VDD1/VDD2":"3.3 V ±10%", "data_rate":"100 Mbps",
                              "CL":"15 pF", "Ta":"-55 to 125 °C", "typical":"3.3 V, 25 °C"}, ensure_ascii=False),
                  "6.3 Supply Current Characteristics – 3.3V Supply",
                  f"{symbol}  {typical}  {maximum} mA"))
