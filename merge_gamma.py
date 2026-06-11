#!/usr/bin/env python3
"""
================================================================================
  Dynamic Template-Driven ColorMatrixData & EEPGammaTbl Merge Script  (v2.0)
================================================================================
  Core design change from v1.x:
    OLD: regex-extract colorspace from variable name → fragile, broke on every
         separator change (underscore / camelCase / suffix)
    NEW: scan input files FIRST to learn known colorspace strings, then match
         each template variable name AGAINST those known strings via substring
         search.  Naming conventions no longer matter.

  How it works:
    1. Scan input files → build set of known CS keys (e.g. "srgb0", "dcip30")
    2. Parse "格式.txt" → for each section:
         a. Extract full variable name from declaration line
         b. Type detection: "MatrixTbl" → matrix, "Gamma" → gamma
         c. CS matching: find which known CS key appears as substring in var name
         d. Channel detection: last R/G/B before "[]" (gamma only)
         e. Format inference: indent / values-per-line / trailing style
    3. Process: convert & reformat input data per section
    4. Write merged_output.txt
================================================================================
"""

import os
import re
import glob
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional


# ==============================================================================
# Data structures
# ==============================================================================

@dataclass
class FormatStyle:
    """Inferred formatting parameters from a template section's data lines."""
    indent: str = ""            # leading whitespace (e.g. "\t" or "")
    values_per_line: int = 5    # how many hex values per data row
    trailing: str = ", "        # what follows each row's last value


@dataclass
class SectionDef:
    """One section parsed from the template file."""
    var_name: str               # e.g. "DefsRGBMatrixTbl[9]" or "tblGamma_sRGB_R[]"
    type: str                   # "matrix" or "gamma"
    cs_key: str                 # matching key in file_index, e.g. "srgb0"
    channel: Optional[str]      # "R", "G", "B" (None for matrix)
    decl_line: str              # original declaration line
    fmt: FormatStyle = field(default_factory=FormatStyle)


# ==============================================================================
# 1. Input File Discovery  (MUST run before template parsing!)
# ==============================================================================

def index_input_files(search_dir: str) -> dict[str, dict]:
    """
    Scan for ColorMatrixData_*.txt and EEPGammaTbl_*.txt files.
    Returns: { "srgb0": {"matrix": path, "gamma": path}, ... }
    Keys are lowercased CS suffix from filenames.
    """
    index = defaultdict(dict)

    for f in glob.glob(os.path.join(search_dir, "ColorMatrixData_*.txt")):
        m = re.match(r'ColorMatrixData_.+?_(.+)\.txt', os.path.basename(f), re.IGNORECASE)
        if m:
            index[m.group(1).lower()]['matrix'] = f

    for f in glob.glob(os.path.join(search_dir, "EEPGammaTbl_*.txt")):
        m = re.match(r'EEPGammaTbl_.+?_(.+)\.txt', os.path.basename(f), re.IGNORECASE)
        if m:
            index[m.group(1).lower()]['gamma'] = f

    return dict(index)


# ==============================================================================
# 2. Template Parsing  (driven by known CS keys from step 1)
# ==============================================================================

def parse_template(template_path: str, known_cs_keys: list[str]) -> list[SectionDef]:
    """
    Parse "格式.txt" into an ordered list of SectionDef.
    Uses `known_cs_keys` (from input files) to match colorspace by
    substring search — no hardcoded naming conventions needed.
    """
    with open(template_path, 'r', encoding='utf-8') as f:
        lines = f.readlines()

    sections = []
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()

        # A section starts with:  type_keyword  VarName... =
        if re.match(r'(short|code\s+BYTE)\s+\S', stripped) and '=' in stripped:
            decl_start = i

            # Find the closing "};" line
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith('};'):
                j += 1
            if j >= len(lines):
                i += 1
                continue

            section_lines = lines[decl_start:j + 1]
            sec_def = _analyze_section(section_lines, known_cs_keys)
            if sec_def:
                sections.append(sec_def)
            i = j + 1
        else:
            i += 1

    return sections


def _analyze_section(section_lines: list[str],
                     known_cs_keys: list[str]) -> Optional[SectionDef]:
    """
    Analyze one template section.

    Strategy (no regex parsing of naming conventions!):
      1. Extract the full variable name: everything between type keyword and '='
      2. Type:  "MatrixTbl" in name → matrix;  "Gamma" in name → gamma
      3. CS:    find which known_cs_key is a case-insensitive substring
                of the variable name (longest match wins)
      4. Chan:  last [RGB] before "[]" (gamma only)
      5. Format: infer from data lines
    """
    decl_line = section_lines[0].rstrip('\n')

    # --- Step 1: extract full variable name ---
    # Pattern:  <type> <var_name> =
    #   "short DefsRGBMatrixTbl_1[9]="
    #   "code BYTE tblGamma_sRGB_R[] ="
    m = re.match(r'(?:short|code\s+BYTE)\s+(\S+)\s*=', decl_line)
    if not m:
        return None
    var_name = m.group(1)

    # --- Step 2: determine type ---
    if 'MatrixTbl' in var_name:
        sec_type = 'matrix'
    elif 'Gamma' in var_name:
        sec_type = 'gamma'
    else:
        return None  # unrecognized

    # --- Step 3: match colorspace against known input-file CS keys ---
    # If no match, cs_key stays None — section will be reported as [SKIP] later
    cs_key = _match_var_to_cs(var_name, known_cs_keys)

    # --- Step 4: extract channel (gamma only) ---
    channel = None
    if sec_type == 'gamma':
        ch_m = re.search(r'([RGB])\[\]', var_name)
        if ch_m:
            channel = ch_m.group(1)
        # If no channel found, still keep the section (will be skipped later)

    # --- Step 5: infer formatting ---
    fmt = _infer_format(section_lines)

    return SectionDef(
        var_name=var_name,
        type=sec_type,
        cs_key=cs_key,
        channel=channel,
        decl_line=decl_line,
        fmt=fmt,
    )


def _match_var_to_cs(var_name: str, known_cs_keys: list[str]) -> Optional[str]:
    """
    Find which known CS key (from input filenames) is referenced by var_name.

    Approach: case-insensitive substring search.
      - "DefsRGBMatrixTbl_1"  contains "srgb" (base of "srgb0")  → match
      - "tblGamma_sRGB_R"     contains "srgb" (base of "srgb0")  → match
      - "tblGammaDCIP3_R"     contains "dcip3" (base of "dcip30") → match

    For each known key, we also try a "base" form (trailing digits stripped,
    e.g. "srgb0" → "srgb") to allow flexible matching.

    Longest match wins to avoid ambiguity (e.g. "sRGB" vs "sRGB2").
    """
    var_lower = var_name.lower()
    best_key = None
    best_len = 0

    for key in known_cs_keys:
        key_lower = key.lower()

        # Candidate substrings to search for in var_name:
        candidates = [key_lower]

        # Also try without trailing digits: "srgb0" → "srgb"
        base = re.sub(r'\d+$', '', key_lower)
        if base and len(base) >= 3 and base != key_lower:
            candidates.append(base)

        for cand in candidates:
            if cand in var_lower and len(cand) > best_len:
                best_key = key
                best_len = len(cand)

    return best_key


def _infer_format(section_lines: list[str]) -> FormatStyle:
    """
    Infer formatting style from data lines between '{' and '};'.
    """
    data_lines = []
    in_data = False
    for line in section_lines:
        stripped = line.strip()
        if stripped == '{' or stripped.startswith('{'):
            in_data = True
            continue
        if stripped.startswith('};'):
            break
        if in_data and stripped:
            data_lines.append(line)

    if not data_lines:
        return FormatStyle()

    # Indentation
    first = data_lines[0]
    indent_match = re.match(r'^(\s*)', first)
    indent = indent_match.group(1) if indent_match else ''

    # Values per line (most common count)
    hex_counts = []
    for dl in data_lines:
        n = len(re.findall(r'0x[0-9A-Fa-f]+', dl))
        if n > 0:
            hex_counts.append(n)
    values_per_line = max(set(hex_counts), key=hex_counts.count) if hex_counts else 5

    # Trailing style
    stripped_first = data_lines[0].rstrip('\n').rstrip()
    if stripped_first.endswith(', '):
        trailing = ', '
    elif stripped_first.endswith(','):
        trailing = ','
    else:
        trailing = ', '

    return FormatStyle(indent=indent, values_per_line=values_per_line, trailing=trailing)


# ==============================================================================
# 3. Data Extraction & Conversion
# ==============================================================================

def extract_matrix_values(filepath: str) -> list[str]:
    """Read a ColorMatrixData file, return raw hex bytes (no 0x prefix)."""
    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()
    return re.findall(r'0x([0-9A-Fa-f]{2})', content)


def matrix_bytes_to_shorts(raw_bytes: list[str]) -> list[str]:
    """
    Convert 18 x 2-digit hex → 9 x 4-digit hex (little-endian pairing).
    (low, high) → 0x{high:02X}{low:02X}
    """
    if len(raw_bytes) < 18:
        print(f"    [!] Warning: expected >=18 bytes, got {len(raw_bytes)}")
    shorts = []
    limit = (len(raw_bytes) // 2) * 2
    for i in range(0, limit, 2):
        low = int(raw_bytes[i], 16)
        high = int(raw_bytes[i + 1], 16)
        shorts.append(f"0x{((high << 8) | low):04X}")
    return shorts


def extract_gamma_channels(filepath: str) -> dict[str, list[str]]:
    """
    Read an EEPGammaTbl file, return {'R': [...], 'G': [...], 'B': [...]}.
    Values are hex strings without '0x' prefix.
    """
    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()

    result = {}
    for ch in ['R', 'G', 'B']:
        pattern = rf'code\s+byte\s+tNormal_Gamma{ch}\[\]\s*=\s*\{{(.*?)\}};'
        m = re.search(pattern, content, re.DOTALL)
        if m:
            result[ch] = re.findall(r'0x([0-9A-Fa-f]{2})', m.group(1))
    return result


# ==============================================================================
# 4. Output Formatting
# ==============================================================================

def format_section_output(sec: SectionDef, values: list[str]) -> str:
    """Render a section using template formatting style + new data."""
    lines = [sec.decl_line, "{"]

    vpl = max(1, sec.fmt.values_per_line)
    indent = sec.fmt.indent
    trailing = sec.fmt.trailing

    for row_start in range(0, len(values), vpl):
        row_vals = values[row_start:row_start + vpl]
        lines.append(indent + ", ".join(row_vals) + trailing)

    lines.append("};")
    return "\n".join(lines)


# ==============================================================================
# 5. Main
# ==============================================================================

def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    os.chdir(script_dir)

    # ---- Step A: Index input files FIRST ----
    print(f"[*] Scanning input files in: {script_dir}")
    file_index = index_input_files(script_dir)
    if not file_index:
        print("[ERROR] No ColorMatrixData_* or EEPGammaTbl_* files found!")
        return

    known_cs_keys = list(file_index.keys())
    print(f"    Found {len(known_cs_keys)} colorspace group(s):")
    for k, v in file_index.items():
        parts = []
        if 'matrix' in v:
            parts.append(f"matrix={os.path.basename(v['matrix'])}")
        if 'gamma' in v:
            parts.append(f"gamma={os.path.basename(v['gamma'])}")
        print(f"      {k}: {', '.join(parts)}")

    # ---- Step B: Parse template using known CS keys ----
    template_path = os.path.join(script_dir, "格式.txt")
    if not os.path.exists(template_path):
        print("[ERROR] Template file '格式.txt' not found!")
        return

    print(f"\n[*] Parsing template: {template_path}")
    sections = parse_template(template_path, known_cs_keys)
    if not sections:
        print("[ERROR] No valid sections found in template!")
        return

    print(f"    Found {len(sections)} section(s):")
    for s in sections:
        ch_info = f", CH={s.channel}" if s.channel else ""
        cs_info = s.cs_key if s.cs_key else "NO-MATCH"
        print(f"      - [{s.type}] {s.var_name}  (-> {cs_info}{ch_info}, "
              f"{s.fmt.values_per_line} vals/row)")

    # ---- Step C: Process each section ----
    print(f"\n[*] Processing sections...")
    output_sections = []
    stats = {"ok": 0, "skipped": 0}

    for sec in sections:
        if sec.cs_key is None:
            print(f"    [SKIP] {sec.var_name}: no matching input CS found "
                  f"(known: {', '.join(known_cs_keys)})")
            stats["skipped"] += 1
            continue

        files = file_index[sec.cs_key]

        if sec.type == 'matrix':
            if 'matrix' not in files:
                print(f"    [SKIP] {sec.var_name}: no matrix file for '{sec.cs_key}'")
                stats["skipped"] += 1
                continue

            raw = extract_matrix_values(files['matrix'])
            if len(raw) < 18:
                print(f"    [SKIP] {sec.var_name}: only {len(raw)} bytes in matrix file")
                stats["skipped"] += 1
                continue

            shorts = matrix_bytes_to_shorts(raw[:18])
            output_sections.append(format_section_output(sec, shorts))
            print(f"    [OK] {sec.var_name} <- {os.path.basename(files['matrix'])} "
                  f"({len(raw)} bytes -> {len(shorts)} shorts)")

        elif sec.type == 'gamma':
            if not sec.channel:
                print(f"    [SKIP] {sec.var_name}: no channel detected")
                stats["skipped"] += 1
                continue
            if 'gamma' not in files:
                print(f"    [SKIP] {sec.var_name}: no gamma file for '{sec.cs_key}'")
                stats["skipped"] += 1
                continue

            gamma_data = extract_gamma_channels(files['gamma'])
            if sec.channel not in gamma_data:
                print(f"    [SKIP] {sec.var_name}: channel '{sec.channel}' not found "
                      f"in {os.path.basename(files['gamma'])}")
                stats["skipped"] += 1
                continue

            hex_vals = gamma_data[sec.channel]
            hex_with_prefix = [f"0x{v.upper()}" for v in hex_vals]
            output_sections.append(format_section_output(sec, hex_with_prefix))
            print(f"    [OK] {sec.var_name} <- {os.path.basename(files['gamma'])} "
                  f"({len(hex_vals)} values)")

        stats["ok"] += 1

    # ---- Step D: Write output ----
    output_path = os.path.join(script_dir, "merged_output.txt")
    with open(output_path, 'w', encoding='utf-8', newline='\r\n') as f:
        for i, section_text in enumerate(output_sections):
            f.write(section_text)
            f.write("\n")
            if i < len(output_sections) - 1:
                f.write("\n")

    print(f"\n{'='*60}")
    print(f"[DONE] {stats['ok']} section(s) written, {stats['skipped']} skipped")
    print(f"       Output: {output_path}")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
