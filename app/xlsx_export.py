"""Small dependency-free XLSX writer for resolved Code Exam results."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from io import BytesIO
import re
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from . import code_exams, general_exams, manual_grading
from .storage import read_json


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
SHEET_NAME = "Results"
XLSX_MIME_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_WORKSHEET_ROWS = 1_048_576
ET.register_namespace("", MAIN_NS)
ET.register_namespace("r", REL_NS)


class XLSXExportError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _column_name(number: int) -> str:
    result = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _xml_text(value) -> str:
    text = "" if value is None else str(value)
    return "".join(
        char for char in text
        if char in "\t\n\r" or "\x20" <= char <= "\ud7ff"
        or "\ue000" <= char <= "\ufffd"
    )


def _cell(row: ET.Element, reference: str, value, *, numeric: bool = False) -> None:
    if numeric and value is not None:
        try:
            number = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise XLSXExportError(503, "Resolver returned a non-numeric score") from exc
        if not number.is_finite():
            raise XLSXExportError(503, "Resolver returned a non-finite score")
        cell = ET.SubElement(row, f"{{{MAIN_NS}}}c", {"r": reference})
        ET.SubElement(cell, f"{{{MAIN_NS}}}v").text = format(number, "f")
        return

    cell = ET.SubElement(row, f"{{{MAIN_NS}}}c", {"r": reference, "t": "inlineStr"})
    inline = ET.SubElement(cell, f"{{{MAIN_NS}}}is")
    text = ET.SubElement(inline, f"{{{MAIN_NS}}}t")
    text.text = _xml_text(value)
    if text.text[:1].isspace() or text.text[-1:].isspace():
        text.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def _worksheet(rows: list[list], numeric_columns: set[int]) -> bytes:
    root = ET.Element(f"{{{MAIN_NS}}}worksheet")
    sheet_data = ET.SubElement(root, f"{{{MAIN_NS}}}sheetData")
    for row_number, values in enumerate(rows, start=1):
        row = ET.SubElement(sheet_data, f"{{{MAIN_NS}}}row", {"r": str(row_number)})
        for column_number, value in enumerate(values, start=1):
            reference = f"{_column_name(column_number)}{row_number}"
            _cell(row, reference, value, numeric=row_number > 8 and column_number in numeric_columns)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _package(sheet: bytes) -> bytes:
    content_types = ET.Element(f"{{{CONTENT_NS}}}Types")
    ET.SubElement(content_types, f"{{{CONTENT_NS}}}Default", {
        "Extension": "rels", "ContentType": "application/vnd.openxmlformats-package.relationships+xml",
    })
    ET.SubElement(content_types, f"{{{CONTENT_NS}}}Default", {
        "Extension": "xml", "ContentType": "application/xml",
    })
    ET.SubElement(content_types, f"{{{CONTENT_NS}}}Override", {
        "PartName": "/xl/workbook.xml",
        "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
    })
    ET.SubElement(content_types, f"{{{CONTENT_NS}}}Override", {
        "PartName": "/xl/worksheets/sheet1.xml",
        "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml",
    })

    package_rels = ET.Element(f"{{{PKG_REL_NS}}}Relationships")
    ET.SubElement(package_rels, f"{{{PKG_REL_NS}}}Relationship", {
        "Id": "rId1",
        "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
        "Target": "xl/workbook.xml",
    })
    workbook = ET.Element(f"{{{MAIN_NS}}}workbook")
    sheets = ET.SubElement(workbook, f"{{{MAIN_NS}}}sheets")
    ET.SubElement(sheets, f"{{{MAIN_NS}}}sheet", {
        "name": SHEET_NAME, "sheetId": "1", f"{{{REL_NS}}}id": "rId1",
    })
    workbook_rels = ET.Element(f"{{{PKG_REL_NS}}}Relationships")
    ET.SubElement(workbook_rels, f"{{{PKG_REL_NS}}}Relationship", {
        "Id": "rId1",
        "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet",
        "Target": "worksheets/sheet1.xml",
    })

    parts = {
        "[Content_Types].xml": ET.tostring(content_types, encoding="utf-8", xml_declaration=True),
        "_rels/.rels": ET.tostring(package_rels, encoding="utf-8", xml_declaration=True),
        "xl/workbook.xml": ET.tostring(workbook, encoding="utf-8", xml_declaration=True),
        "xl/_rels/workbook.xml.rels": ET.tostring(workbook_rels, encoding="utf-8", xml_declaration=True),
        "xl/worksheets/sheet1.xml": sheet,
    }
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for name, payload in parts.items():
            archive.writestr(name, payload)
    return output.getvalue()


def build_exam_results_xlsx(exam_id: str) -> tuple[bytes, str]:
    """Build a workbook from the Teacher result projection and shared resolver."""
    exam = code_exams.get_code_exam(exam_id)
    if not exam:
        raise XLSXExportError(404, "Code exam was not found")

    # This is the sole score source. The roster projection supplies names and
    # participation only; its legacy score calculations are deliberately ignored.
    resolved_bundle = manual_grading.results_for_exam(exam_id)
    roster_bundle = general_exams.get_exam_results(exam_id)
    release = read_json("exam_result_releases.json").get(exam.get("release_id"), {})
    resolved_by_student = {row["student_id"]: row for row in resolved_bundle["results"]}
    questions = resolved_bundle["questions"]

    headers = [
        "Exam Name", "Exam ID", "Release ID", "Student ID", "Student Name",
        "Participation Status", "Question ID", "Question", "Submission Status",
        "Automatic Score", "Manual Score", "Final Question Score", "Question Max Score",
        "Manual Grading Status", "Final Exam Score", "Exam Max Score", "Result Release Status",
    ]
    rows = [
        ["Exam", exam.get("title", "")],
        ["Exam ID", exam_id],
        ["Release ID", exam.get("release_id", "")],
        ["Results Released", "Yes" if release.get("released_at") else "No"],
        ["Released At (UTC)", release.get("released_at", "")],
        ["Exported At (UTC)", datetime.now(timezone.utc).isoformat(timespec="seconds")],
        ["Final Score Policy", "manual_override"],
        headers,
    ]
    numeric_columns = {10, 11, 12, 13, 15, 16}
    for roster_row in roster_bundle.get("matrix", []):
        student_id = roster_row.get("student_id", "")
        resolved = resolved_by_student.get(student_id, {})
        resolved_questions = {row.get("question_id"): row for row in resolved.get("questions", [])}
        roster_cells = {row.get("question_id"): row for row in roster_row.get("cells", [])}
        for question in questions:
            question_id = question.get("question_id", "")
            answer = resolved_questions.get(question_id, {})
            roster_cell = roster_cells.get(question_id, {})
            rows.append([
                exam.get("title", ""), exam_id, exam.get("release_id", ""),
                student_id, roster_row.get("full_name", ""),
                roster_row.get("participation_status", "unknown"), question_id,
                question.get("title", ""), answer.get("grading_status") or roster_cell.get("status", "unknown"),
                answer.get("automatic_score"), answer.get("manual_score"), answer.get("final_score"),
                answer.get("total_points", question.get("total_points")),
                answer.get("manual_status", "ungraded"), resolved.get("final_score"),
                resolved.get("total_points"), "Released" if release.get("released_at") else "Not released",
            ])

    if len(rows) > MAX_WORKSHEET_ROWS:
        raise XLSXExportError(413, "Exam results exceed the XLSX worksheet row limit")
    return _package(_worksheet(rows, numeric_columns)), resolved_bundle.get("title") or exam.get("title", "Exam")


def safe_results_filename(title: str) -> str:
    stem = _xml_text(title)
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .")[:120]
    if not stem or stem.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        stem = "exam"
    return f"{stem}-results.xlsx"
