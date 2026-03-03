from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from pypdf import PdfReader
from pypdf.generic import ArrayObject, ByteStringObject, ContentStream, TextStringObject

HEADER_PATTERNS = (
    re.compile(r"^\d+\s*\|\s*2025-2026 Membership & Business Directory"),
    re.compile(r"^\d+2025-2026 Membership & Business Directory$"),
)


@dataclass
class ParsedCompany:
    name: str
    category: str | None
    employee_count: int | None
    contact_name: str | None
    contact_title: str | None
    address: str | None
    city: str | None
    province: str | None
    postal_code: str | None
    phone: str | None
    fax: str | None
    website: str | None
    email: str | None
    company_info: str


EMPLOYEE_RE = re.compile(r"^\((\d+)\s+employees?\)$", re.I)
CITY_RE = re.compile(r"^(.+?),\s*([A-Z]{2})\s+([A-Z]\d[A-Z]\s?\d[A-Z]\d)$")
TEL_RE = re.compile(r"Tel:\s*\(([^\)]+)\)\s*([0-9-]+)")
FAX_RE = re.compile(r"Fax:\s*\(([^\)]+)\)\s*([0-9-]+)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
WEBSITE_RE = re.compile(r"^(?:https?://)?(?:www\.)?[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?:/\S*)?$")
BLUE_RGB = (0.051, 0.707, 0.909)
WHITE_RGB = (1.0, 1.0, 1.0)
BAD_NAME_RE = re.compile(r"^(Inc\.?|Ltd\.?|LLP|Corporation|Company)$", re.I)


def _to_float_tuple(values: list[str]) -> tuple[float, ...]:
    out = []
    for v in values:
        try:
            out.append(float(v))
        except Exception:
            return tuple()
    return tuple(out)


def _decode_text_operand(oprnd: object) -> str:
    if isinstance(oprnd, TextStringObject):
        return str(oprnd)
    if isinstance(oprnd, ByteStringObject):
        try:
            return oprnd.decode("latin1")
        except Exception:
            return ""
    return str(oprnd)


def _extract_text_from_tj(operands: list[object], op: bytes) -> str:
    if op == b"Tj":
        return _decode_text_operand(operands[0])
    arr = operands[0]
    if not isinstance(arr, ArrayObject):
        return ""
    parts = []
    for x in arr:
        if isinstance(x, (TextStringObject, ByteStringObject)):
            parts.append(_decode_text_operand(x))
    return "".join(parts)


def _clean_text(text: str) -> str:
    return " ".join(text.split()).strip()


def _looks_printable(text: str) -> bool:
    if not text:
        return False
    printable = sum(ch.isprintable() and ch not in "\x0b\x0c" for ch in text)
    return (printable / len(text)) >= 0.9


def _is_color_close(color: tuple[float, ...], target: tuple[float, ...], tol: float = 0.04) -> bool:
    if len(color) < 3:
        return False
    return all(abs(color[i] - target[i]) <= tol for i in range(3))


def extract_colored_text_lines(reader: PdfReader, page_index: int) -> list[tuple[str, tuple[float, ...]]]:
    page = reader.pages[page_index]
    stream = ContentStream(page.get_contents(), reader)
    current_fill = (0.0, 0.0, 0.0)
    out: list[tuple[str, tuple[float, ...]]] = []

    for operands, op in stream.operations:
        if op in {b"rg", b"sc", b"scn"}:
            vals = _to_float_tuple([str(x) for x in operands])
            if len(vals) >= 3:
                current_fill = (vals[0], vals[1], vals[2])
        elif op == b"g":
            vals = _to_float_tuple([str(x) for x in operands])
            if len(vals) == 1:
                current_fill = (vals[0], vals[0], vals[0])
        elif op in {b"Tj", b"TJ"}:
            txt = _clean_text(_extract_text_from_tj(operands, op))
            if not txt or not _looks_printable(txt):
                continue
            out.append((txt, current_fill))
    return out


def _extract_content_text_with_color(reader: PdfReader, page_index: int) -> list[tuple[str, tuple[float, ...]]]:
    page = reader.pages[page_index]
    stream = ContentStream(page.get_contents(), reader)
    current_fill = (0.0, 0.0, 0.0)
    out: list[tuple[str, tuple[float, ...]]] = []
    for operands, op in stream.operations:
        if op in {b"rg", b"sc", b"scn"}:
            vals = _to_float_tuple([str(x) for x in operands])
            if len(vals) >= 3:
                current_fill = (vals[0], vals[1], vals[2])
        elif op == b"g":
            vals = _to_float_tuple([str(x) for x in operands])
            if len(vals) == 1:
                current_fill = (vals[0], vals[0], vals[0])
        elif op in {b"Tj", b"TJ"}:
            txt = _clean_text(_extract_text_from_tj(operands, op))
            if not txt or not _looks_printable(txt):
                continue
            out.append((txt, current_fill))
    return out


def _extract_text_with_xy(page) -> list[tuple[str, float, float]]:
    out: list[tuple[str, float, float]] = []

    def visitor(text, cm, tm, font_dict, font_size):
        t = _clean_text(text or "")
        if not t or not _looks_printable(t):
            return
        out.append((t, float(tm[4]), float(tm[5])))

    page.extract_text(visitor_text=visitor)
    return out


def extract_page_items_with_color_xy(reader: PdfReader, page_index: int) -> list[tuple[str, tuple[float, ...], float, float]]:
    color_seq = _extract_content_text_with_color(reader, page_index)
    xy_seq = _extract_text_with_xy(reader.pages[page_index])
    out: list[tuple[str, tuple[float, ...], float, float]] = []
    if not xy_seq:
        return out
    if not color_seq:
        return [(t, (0.0, 0.0, 0.0), x, y) for t, x, y in xy_seq]

    j = 0
    default_color = (0.0, 0.0, 0.0)
    for t, x, y in xy_seq:
        chosen_color = default_color
        found = False
        for k in range(j, min(j + 14, len(color_seq))):
            if color_seq[k][0] == t:
                chosen_color = color_seq[k][1]
                j = k + 1
                found = True
                break
        if not found and j < len(color_seq):
            chosen_color = color_seq[j][1]
        out.append((t, chosen_color, x, y))
    return out


def _is_category_line(text: str) -> bool:
    if text in {"Corporate Directory", "greaterkwchamber.com"}:
        return False
    if text.startswith("2025-2026"):
        return False
    if any(ch.isdigit() for ch in text):
        return False
    if any(tok in text for tok in ["Inc", "Ltd", "LLP", "Corporation", "Company", ".com", "@"]):
        return False
    if len(text) < 3 or len(text) > 60:
        return False
    return True


def _is_company_name_line(text: str) -> bool:
    if text in {"Corporate Directory", "greaterkwchamber.com"}:
        return False
    if text.startswith("2025-2026"):
        return False
    if text.isdigit():
        return False
    if not any(ch.isalpha() for ch in text):
        return False
    if len(text) > 120:
        return False
    return True


def normalize_lines(lines: Iterable[str]) -> list[str]:
    out: list[str] = []
    for raw in lines:
        line = " ".join(raw.split()).strip()
        if not line:
            continue
        if line in {"Corporate Directory", "greaterkwchamber.com"}:
            continue
        if line.startswith("2025-2026 Membership & Business Directory"):
            continue
        if any(p.match(line) for p in HEADER_PATTERNS):
            continue
        out.append(line)
    return out


def extract_page_lines_column_major(page) -> list[str]:
    chunks: list[tuple[float, float, str]] = []

    def visitor(text, cm, tm, font_dict, font_size):
        t = _clean_text(text or "")
        if not t or not _looks_printable(t):
            return
        x = float(tm[4])
        y = float(tm[5])
        chunks.append((x, y, t))

    page.extract_text(visitor_text=visitor)
    if not chunks:
        return []

    # Directory pages use a stable 4-column layout.
    page_width = float(page.mediabox.width)
    left_margin = 36.0
    col_step = (page_width - 2 * left_margin) / 4.0
    columns = [left_margin + i * col_step for i in range(4)]

    buckets: dict[int, list[tuple[float, float, str]]] = {i: [] for i in range(4)}
    for x, y, t in chunks:
        # Drop obvious right-rail/sidebar text outside the 4 data columns.
        if x > (columns[-1] + 70):
            continue
        col_idx = min(range(4), key=lambda i: abs(x - columns[i]))
        buckets[col_idx].append((x, y, t))

    ordered: list[str] = []
    for col_idx in range(4):
        for _, _, t in sorted(buckets[col_idx], key=lambda item: (-item[1], item[0])):
            ordered.append(t)

    return normalize_lines(ordered)


def is_contact_like(line: str) -> bool:
    if line.startswith("Tel:"):
        return True
    if EMAIL_RE.search(line):
        return True
    if WEBSITE_RE.match(line):
        return True
    if CITY_RE.match(line):
        return True
    if any(ch.isdigit() for ch in line) and any(token in line for token in ["Street", "Road", "Ave", "Drive", "Unit"]):
        return True
    return False


def is_category_heading(line: str, lookahead: list[str]) -> bool:
    if is_contact_like(line):
        return False
    if len(line) < 3 or len(line) > 48:
        return False
    if line.count(",") > 0:
        return False
    if "." in line:
        return False
    if any(tok in line for tok in ["Inc", "Ltd", "LLP", "Corp", "Company", "Group", "Solutions"]):
        return False
    # Category is usually followed by a company and employee count soon after.
    for offset in range(1, min(5, len(lookahead) + 1)):
        if EMPLOYEE_RE.match(lookahead[offset - 1]):
            return True
    return False


def parse_entry_details(lines: list[str]) -> dict[str, str | int | None]:
    contact_name = None
    contact_title = None
    address_parts: list[str] = []
    city = None
    province = None
    postal_code = None
    phone = None
    fax = None
    website = None
    email = None

    if lines:
        # Usually "Name, Title".
        first = lines[0]
        if "," in first and not first.startswith("Tel:"):
            name_part, title_part = first.split(",", 1)
            contact_name = name_part.strip() or None
            contact_title = title_part.strip() or None
            lines = lines[1:]

    for line in lines:
        m_tel = TEL_RE.search(line)
        if m_tel:
            phone = f"{m_tel.group(1).strip()}-{m_tel.group(2).strip()}"
        m_fax = FAX_RE.search(line)
        if m_fax:
            fax = f"{m_fax.group(1).strip()}-{m_fax.group(2).strip()}"

        if EMAIL_RE.search(line):
            email = EMAIL_RE.search(line).group(0)
            continue
        if WEBSITE_RE.match(line) and not line.startswith("Tel:"):
            website = line
            continue

        city_match = CITY_RE.match(line)
        if city_match:
            city, province, postal_code = city_match.groups()
            continue

        if line.startswith("Tel:"):
            continue
        address_parts.append(line)

    address = ", ".join(address_parts).strip() or None

    return {
        "contact_name": contact_name,
        "contact_title": contact_title,
        "address": address,
        "city": city,
        "province": province,
        "postal_code": postal_code,
        "phone": phone,
        "fax": fax,
        "website": website,
        "email": email,
    }


def parse_corporate_directory_pdf(pdf_path: str, start_page: int = 40) -> list[ParsedCompany]:
    reader = PdfReader(pdf_path)
    entries: list[ParsedCompany] = []
    current_category: str | None = None

    for page_index in range(start_page, len(reader.pages)):
        items = extract_page_items_with_color_xy(reader, page_index)
        if not items:
            continue

        page = reader.pages[page_index]
        page_width = float(page.mediabox.width)
        left_margin = 36.0
        col_step = (page_width - 2 * left_margin) / 4.0
        col_centers = [left_margin + i * col_step for i in range(4)]
        cols: dict[int, list[tuple[str, tuple[float, ...], float, float]]] = {i: [] for i in range(4)}
        for t, color, x, y in items:
            if t in {"Corporate Directory", "greaterkwchamber.com"}:
                continue
            if t.startswith("2025-2026 Membership & Business Directory"):
                continue
            if t.isdigit():
                continue
            # Ignore right-side ad rail.
            if x > (col_centers[-1] + 70):
                continue
            col_idx = min(range(4), key=lambda i: abs(x - col_centers[i]))
            cols[col_idx].append((t, color, x, y))

        for col_idx in range(4):
            col_items = sorted(cols[col_idx], key=lambda it: (-it[3], it[2]))
            i = 0
            while i < len(col_items):
                line, color, _, _ = col_items[i]

                # Category: grey bar text (white color), persists across pages/columns.
                if _is_color_close(color, WHITE_RGB) and _is_category_line(line):
                    cat_parts = [line]
                    j = i + 1
                    while j < len(col_items):
                        nxt_line, nxt_color, _, _ = col_items[j]
                        if _is_color_close(nxt_color, WHITE_RGB) and _is_category_line(nxt_line) and len(cat_parts) < 3:
                            cat_parts.append(nxt_line)
                            j += 1
                            continue
                        break
                    look = col_items[j : min(j + 10, len(col_items))]
                    first_blue = next((k for k, it in enumerate(look) if _is_color_close(it[1], BLUE_RGB)), None)
                    first_emp = next((k for k, it in enumerate(look) if EMPLOYEE_RE.match(it[0])), None)
                    if first_blue is not None and first_emp is not None and first_blue < first_emp:
                        current_category = " ".join(cat_parts).strip()
                        i = j
                        continue

                # Company start: blue text line(s).
                if _is_color_close(color, BLUE_RGB) and _is_company_name_line(line):
                    name_parts = [line]
                    j = i + 1
                    while j < len(col_items) and _is_color_close(col_items[j][1], BLUE_RGB):
                        nxt = col_items[j][0]
                        if _is_company_name_line(nxt):
                            name_parts.append(nxt)
                        j += 1

                    # Directory structure requires employee line directly after the blue name block.
                    if j >= len(col_items) or not EMPLOYEE_RE.match(col_items[j][0]):
                        i += 1
                        continue

                    employee_count = int(EMPLOYEE_RE.match(col_items[j][0]).group(1))
                    name = " ".join(name_parts).strip()
                    if not name or is_contact_like(name):
                        i = j + 1
                        continue

                    detail_lines: list[str] = []
                    k = j + 1
                    while k < len(col_items):
                        next_line, next_color, _, _ = col_items[k]
                        if _is_color_close(next_color, WHITE_RGB) and _is_category_line(next_line):
                            break
                        if _is_color_close(next_color, BLUE_RGB) and _is_company_name_line(next_line):
                            break
                        detail_lines.append(next_line)
                        k += 1

                    details = parse_entry_details(detail_lines)
                    company_info = " | ".join([name, f"({employee_count} employees)", *detail_lines])
                    entries.append(
                        ParsedCompany(
                            name=name,
                            category=current_category,
                            employee_count=employee_count,
                            contact_name=details["contact_name"],
                            contact_title=details["contact_title"],
                            address=details["address"],
                            city=details["city"],
                            province=details["province"],
                            postal_code=details["postal_code"],
                            phone=details["phone"],
                            fax=details["fax"],
                            website=details["website"],
                            email=details["email"],
                            company_info=company_info,
                        )
                    )
                    i = k
                    continue
                i += 1

    return [
        e
        for e in entries
        if len(e.name) > 2
        and "Membership & Business Directory" not in e.name
        and "Tel:" not in e.name
        and "@" not in e.name
        and not BAD_NAME_RE.match(e.name)
    ]
