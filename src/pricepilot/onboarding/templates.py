"""An Excel workbook to fill in: one worksheet per file, with every column explained."""

from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from pricepilot.onboarding.schema import FILES

_NAVY, _OPTIONAL = "1F3A5F", "6B7C93"


def template_workbook() -> bytes:
    """Worksheets with headings only, after a guide. Filled in, it can be imported as it is."""
    book = Workbook()
    guide = book.active
    guide.title = "Guide"
    guide["A1"] = "Company data for PricePilot"
    guide["A1"].font = Font(size=16, bold=True, color=_NAVY)
    guide["A2"] = (
        "Paste your data below the headings of each worksheet. Only sales and products are "
        "required. Leave out customer names: codes are enough. Your own headings also work."
    )
    headings = ("Worksheet", "Column", "Required", "Meaning", "Example")
    for column, title in enumerate(headings, start=1):
        cell = guide.cell(4, column, title)
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor=_NAVY)
    row = 5
    for spec in FILES:
        for field in spec.fields:
            required = "yes" if field.required else "no"
            values = (spec.name, field.name, required, field.help, field.example)
            for column, value in enumerate(values, start=1):
                guide.cell(row, column, value).alignment = Alignment(
                    wrap_text=column == 4, vertical="top"
                )
            row += 1
        sheet = book.create_sheet(spec.name)
        for column, field in enumerate(spec.fields, start=1):
            cell = sheet.cell(1, column, field.name)
            cell.font = Font(bold=True, color="FFFFFF")
            color = _NAVY if field.required else _OPTIONAL
            cell.fill = PatternFill("solid", fgColor=color)
            letter = get_column_letter(column)
            sheet.column_dimensions[letter].width = max(14, len(field.name) + 4)
            if field.name == "sku":  # text format keeps leading zeros
                sheet.column_dimensions[letter].number_format = "@"
        sheet.freeze_panes = "A2"
    guide.freeze_panes = "A5"
    for letter, width in zip("ABCDE", (20, 18, 10, 70, 32), strict=True):
        guide.column_dimensions[letter].width = width
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
