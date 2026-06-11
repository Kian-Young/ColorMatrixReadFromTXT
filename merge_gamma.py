#!/usr/bin/env python3
"""
============================================================================
 ColorMatrixData & EEPGammaTbl File Merge Script
============================================================================
 Function:
   1. Read ColorMatrixData_*.txt and EEPGammaTbl_*.txt files from the folder
   2. Reformat data according to the structure defined in "格式.txt"
   3. Merge output into a single new file: merged_output.txt

 Conversion Rules:
   - ColorMatrixData: 18 x 0xNN (2-digit hex) -> 9 x 0xNNNN (4-digit hex)
     Pair bytes in little-endian order: (low, high) -> 0x{high:02X}{low:02X}
     Var name: ColorMatrixTable_HW -> DefsRGBMatrixTbl / DefDCIP3MatrixTbl
   - EEPGammaTbl: Keep original hex values unchanged
     Var name: tNormal_GammaR/G/B -> tblGammasRGB_R/G/B / tblGammaDCIP3_R/G/B
     Remove trailing {PostGammaCheckSum[...]} checksum
============================================================================
"""

import os
import re
import glob
from collections import defaultdict


# ---------------------------------------------------------------------------
# Parse Functions
# ---------------------------------------------------------------------------

def parse_color_matrix_file(filepath: str) -> list[str]:
    """
    Parse a ColorMatrixData_*.txt file, extract all 0xNN hex values.
    Returns: list of 18 hex strings, e.g. ['40', '03', 'A5', ...]
    """
    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()
    hex_values = re.findall(r'0x([0-9A-Fa-f]{2})', content)
    return hex_values


def parse_gamma_file(filepath: str) -> dict[str, list[str]]:
    """
    Parse an EEPGammaTbl_*.txt file, extract R, G, B gamma arrays.
    Returns: {'R': [...], 'G': [...], 'B': [...]}
             each value is a hex string without 0x prefix
    """
    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()

    result = {}
    for channel in ['R', 'G', 'B']:
        # Match: code byte tNormal_Gamma{R|G|B}[] = { ... };
        pattern = rf'code\s+byte\s+tNormal_Gamma{channel}\[\]\s*=\s*\{{(.*?)\}};'
        match = re.search(pattern, content, re.DOTALL)
        if match:
            hex_values = re.findall(r'0x([0-9A-Fa-f]{2})', match.group(1))
            result[channel] = hex_values
    return result


# ---------------------------------------------------------------------------
# Data Conversion Functions
# ---------------------------------------------------------------------------

def matrix_18bytes_to_9shorts(values_18: list[str]) -> list[str]:
    """
    Convert 18 two-digit hex values to 9 four-digit hex values
    (little-endian pairing).

    Input:  ['40', '03', 'A5', '00', '19', '00', ...]  (18 items)
    Output: ['0x0340', '0x00A5', '0x0019', ...]         (9 items)

    Pairing rule: each adjacent pair -> (low, high) -> 0x{high:02X}{low:02X}
    i.e. values[0] is low byte, values[1] is high byte
    """
    if len(values_18) != 18:
        print(f"  [!] Warning: expected 18 values, got {len(values_18)}, processing anyway")

    result = []
    for i in range(0, len(values_18) - 1, 2):
        low = int(values_18[i], 16)
        high = int(values_18[i + 1], 16)
        combined = (high << 8) | low
        result.append(f"0x{combined:04X}")
    return result


# ---------------------------------------------------------------------------
# Output Formatting Functions
# ---------------------------------------------------------------------------

def format_matrix_section(var_name: str, values_9: list[str]) -> str:
    """
    Format 9 four-digit hex values as a matrix declaration block,
    matching the style of "格式.txt".

    Example output:
        short DefsRGBMatrixTbl[9]=
        {
            0x0340, 0x00A5, 0x0019,
            0x0020, 0x03DA, 0x0005,
            0x000C, 0x002E, 0x03C4,
        };
    """
    lines = [f"short {var_name}[9]=", "{"]
    for row in range(3):
        vals = values_9[row * 3:(row + 1) * 3]
        lines.append(f"\t{', '.join(vals)},")
    lines.append("};")
    return "\n".join(lines)


def format_gamma_section(var_name: str, hex_values: list[str]) -> str:
    """
    Format hex values as a gamma array declaration block,
    matching the style of "格式.txt".
    5 values per line, each with 0x prefix.

    Example output:
        code BYTE tblGammasRGB_R[] =
        {
        0x00, 0x00, 0x16, 0x1C, 0x22,
        0x00, 0x18, 0x1E, 0x24, 0x1A,
        ...
        };
    """
    lines = [f"code BYTE {var_name}[] =", "{"]
    for i in range(0, len(hex_values), 5):
        row_vals = hex_values[i:i + 5]
        formatted = ", ".join(f"0x{v.upper()}" for v in row_vals)
        lines.append(f"\t{formatted}, ")
    lines.append("};")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main Logic
# ---------------------------------------------------------------------------

def main():
    # Working directory: the folder where this script is located
    script_dir = os.path.dirname(os.path.abspath(__file__))
    os.chdir(script_dir)
    print(f"[*] Working Dir: {script_dir}\n")

    # ------------------------------------------------------------------
    # Step 1: Scan and classify input files
    # ------------------------------------------------------------------
    matrix_files = glob.glob("ColorMatrixData_*.txt")
    gamma_files = glob.glob("EEPGammaTbl_*.txt")

    # Group by color space: { panel: { 'sRGB': {matrix_file, gamma_file}, 'DCIP3': {...} } }
    # File name format:
    #   ColorMatrixData_{Panel}_{ColorSpace}.txt
    #   EEPGammaTbl_{Panel}_{ColorSpace}.txt

    panels = defaultdict(lambda: defaultdict(dict))

    for f in matrix_files:
        m = re.match(r'ColorMatrixData_(.+?)_(sRGB\d+|DCIP3\d+)\.txt', os.path.basename(f))
        if m:
            panel, cs = m.groups()
            cs_key = 'sRGB' if cs.startswith('sRGB') else 'DCIP3'
            panels[panel][cs_key]['matrix_file'] = f
            panels[panel][cs_key]['matrix_cs_raw'] = cs

    for f in gamma_files:
        m = re.match(r'EEPGammaTbl_(.+?)_(sRGB\d+|DCIP3\d+)\.txt', os.path.basename(f))
        if m:
            panel, cs = m.groups()
            cs_key = 'sRGB' if cs.startswith('sRGB') else 'DCIP3'
            panels[panel][cs_key]['gamma_file'] = f
            panels[panel][cs_key]['gamma_cs_raw'] = cs

    if not panels:
        print("[ERROR] No ColorMatrixData_* or EEPGammaTbl_* files found!")
        print("        Please place this script in the folder containing these files.")
        return

    print(f"[*] Found {len(panels)} panel(s), "
          f"{sum(len(cs) for cs in panels.values())} color space group(s)\n")

    # ------------------------------------------------------------------
    # Step 2: Process each panel's color spaces
    # ------------------------------------------------------------------
    all_sections = []  # ordered list of (section_key, section_text)

    # Ensure sRGB before DCIP3 (matching "格式.txt" order)
    cs_order = ['sRGB', 'DCIP3']

    for panel_name in sorted(panels.keys()):
        cs_dict = panels[panel_name]
        print(f"[Panel] {panel_name}")

        for cs_key in cs_order:
            if cs_key not in cs_dict:
                continue

            info = cs_dict[cs_key]
            print(f"  +-- ColorSpace: {cs_key}")

            # --- Process Matrix data ---
            if 'matrix_file' in info:
                mf = info['matrix_file']
                print(f"  |   +-- Matrix: {mf}")
                raw_values = parse_color_matrix_file(mf)
                if len(raw_values) >= 18:
                    shorts = matrix_18bytes_to_9shorts(raw_values[:18])
                    var_name = f"Def{cs_key}MatrixTbl"
                    section = format_matrix_section(var_name, shorts)
                    all_sections.append((f"{panel_name}_{cs_key}_matrix", section))
                    print(f"  |   +-- [OK] Converted {len(raw_values)} bytes -> {len(shorts)} shorts")
                else:
                    print(f"  |   +-- [SKIP] Insufficient data ({len(raw_values)} bytes)")

            # --- Process Gamma data ---
            if 'gamma_file' in info:
                gf = info['gamma_file']
                print(f"  |   +-- Gamma: {gf}")
                gamma_dict = parse_gamma_file(gf)
                for channel in ['R', 'G', 'B']:
                    if channel in gamma_dict and gamma_dict[channel]:
                        var_name = f"tblGamma{cs_key}_{channel}"
                        section = format_gamma_section(var_name, gamma_dict[channel])
                        all_sections.append((f"{panel_name}_{cs_key}_gamma{channel}", section))
                        print(f"  |       +-- [OK] {channel}: {len(gamma_dict[channel])} values")
                    else:
                        print(f"  |       +-- [SKIP] {channel}: no data found")
        print()

    # ------------------------------------------------------------------
    # Step 3: Write merged output file
    # ------------------------------------------------------------------
    output_path = os.path.join(script_dir, "merged_output.txt")
    with open(output_path, 'w', encoding='utf-8', newline='\r\n') as f:
        for i, (_, section) in enumerate(all_sections):
            f.write(section)
            f.write("\n")
            if i < len(all_sections) - 1:
                f.write("\n")

    print(f"{'='*60}")
    print(f"[DONE] Merge complete!")
    print(f"       Output: {output_path}")
    print(f"       Total: {len(all_sections)} data section(s)")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
