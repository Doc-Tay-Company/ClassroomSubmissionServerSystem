import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from io import BytesIO

from app import http, xlsx_export


class XLSXExportTests(unittest.TestCase):
    def setUp(self):
        self.exam = {
            "id": "exam-1", "release_id": "release-1", "title": "Kỳ thi cuối kỳ",
            "questions": [{"question_id": "q1", "title": "Câu hỏi 1", "total_points": 10}],
        }
        self.resolved = {
            "exam_id": "exam-1", "release_id": "release-1", "title": "Kỳ thi cuối kỳ",
            "questions": [{"question_id": "q1", "title": "Câu hỏi 1", "total_points": 10}],
            "results": [{
                "student_id": "s1", "complete": True, "final_score": 0,
                "total_points": 10, "questions": [{
                    "question_id": "q1", "grading_status": "graded", "automatic_score": 8.25,
                    "manual_score": 0, "final_score": 0, "total_points": 10,
                    "manual_status": "graded",
                }],
            }],
        }
        self.roster = {"matrix": [
            {"student_id": "s1", "full_name": "=HYPERLINK(\"https://bad\")", "participation_status": "submitted",
             "cells": [{"question_id": "q1", "status": "graded"}]},
            {"student_id": "s2", "full_name": "Nguyễn An", "participation_status": "not_started",
             "cells": [{"question_id": "q1", "status": "none"}]},
        ]}

    def build(self, release=None):
        with patch.object(xlsx_export.code_exams, "get_code_exam", return_value=self.exam), \
             patch.object(xlsx_export.manual_grading, "results_for_exam", return_value=self.resolved), \
             patch.object(xlsx_export.general_exams, "get_exam_results", return_value=self.roster), \
             patch.object(xlsx_export, "read_json", return_value={"release-1": release or {}}):
            return xlsx_export.build_exam_results_xlsx("exam-1")

    @staticmethod
    def _cell_text(sheet, reference):
        cell = sheet.find(f".//{{{xlsx_export.MAIN_NS}}}c[@r='{reference}']")
        if cell is None:
            return None
        value = cell.find(f"{{{xlsx_export.MAIN_NS}}}v")
        if value is not None:
            return value.text
        text = cell.find(f".//{{{xlsx_export.MAIN_NS}}}t")
        return text.text if text is not None else ""

    def test_xlsx_package_contains_unicode_resolved_scores_and_safe_text(self):
        payload, title = self.build({"released_at": "2026-12-01T10:00:00+00:00"})
        self.assertEqual(title, "Kỳ thi cuối kỳ")
        with ZipFile(BytesIO(payload)) as archive:
            self.assertEqual(archive.testzip(), None)
            names = set(archive.namelist())
            self.assertEqual(names, {
                "[Content_Types].xml", "_rels/.rels", "xl/workbook.xml",
                "xl/_rels/workbook.xml.rels", "xl/worksheets/sheet1.xml",
            })
            for name in names:
                ET.fromstring(archive.read(name))
            sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            self.assertEqual(self._cell_text(sheet, "A8"), "Exam Name")
            self.assertEqual(self._cell_text(sheet, "A9"), "Kỳ thi cuối kỳ")
            self.assertEqual(self._cell_text(sheet, "E9"), self.roster["matrix"][0]["full_name"])
            self.assertEqual(self._cell_text(sheet, "J9"), "8.25")
            self.assertEqual(self._cell_text(sheet, "K9"), "0")
            self.assertEqual(self._cell_text(sheet, "L9"), "0")
            self.assertEqual(self._cell_text(sheet, "N9"), "graded")
            self.assertEqual(self._cell_text(sheet, "O9"), "0")
            self.assertEqual(self._cell_text(sheet, "Q9"), "Released")
            self.assertEqual(self._cell_text(sheet, "F10"), "not_started")
            self.assertIsNone(self._cell_text(sheet, "J10"))
            self.assertIsNone(sheet.find(f".//{{{xlsx_export.MAIN_NS}}}f"))

    def test_unreleased_status_and_safe_unicode_filename_headers(self):
        payload, title = self.build()
        self.assertEqual(title, "Kỳ thi cuối kỳ")
        with ZipFile(BytesIO(payload)) as archive:
            sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            self.assertEqual(self._cell_text(sheet, "B4"), "No")
        filename = xlsx_export.safe_results_filename(title)
        self.assertEqual(filename, "Kỳ thi cuối kỳ-results.xlsx")
        header = http.attachment_filename_header(filename)
        self.assertTrue(header.startswith('attachment; filename="K thi cui k-results.xlsx"; filename*=UTF-8\'\''))
        self.assertNotIn("\r", http.attachment_filename_header("bad\r\nname.xlsx"))
        self.assertEqual(xlsx_export.safe_results_filename("CON"), "exam-results.xlsx")

    def test_nonexistent_exam_is_rejected_without_reading_roster(self):
        with patch.object(xlsx_export.code_exams, "get_code_exam", return_value=None), \
             patch.object(xlsx_export.manual_grading, "results_for_exam") as resolver:
            with self.assertRaises(xlsx_export.XLSXExportError) as raised:
                xlsx_export.build_exam_results_xlsx("missing")
        self.assertEqual(raised.exception.status, 404)
        resolver.assert_not_called()


if __name__ == "__main__":
    unittest.main()
