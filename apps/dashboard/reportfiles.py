"""
The gym's own report, as a file to keep, print or send.

Two shapes of the same thing: a PDF to read, and an Excel file to sort and
total. Both hold exactly what the filters on the page were showing, so a
download never says something different from the screen.

Nothing here touches the database: it is given the report and writes it out.
"""

import io
from dataclasses import dataclass
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

# How many rows one download may hold. A year of check-ins at a busy gym is
# large but still opens; past this the file stops being useful.
MAX_ROWS = 20000


@dataclass
class Section:
    """One table in the file: a name, its column headings, and its rows."""

    title: str
    columns: list[tuple[str, int]]
    rows: list[list[str]]


def heading(report, name: str = "") -> str:
    """The line under the gym's name that says what this covers."""
    if report.start == report.end:
        when = f"{report.start:%d %B %Y}"
    elif (report.start.year, report.start.month) == (report.end.year, report.end.month):
        when = f"{report.start:%d} to {report.end:%d %B %Y}"
    else:
        when = f"{report.start:%d %b %Y} to {report.end:%d %b %Y}"
    name = " ".join((name or "").split())
    return f"{when} · {name}" if name else when


def file_name(*, gym_name: str, start: date, end: date, suffix: str) -> str:
    """A name that says what is inside, so a folder of these stays readable."""
    parts = [gym_name, "report", f"{start:%Y-%m-%d}", f"{end:%Y-%m-%d}"]
    safe = [
        "".join(ch for ch in part if ch.isalnum() or ch in " -_").strip().replace(" ", "-")
        for part in parts
    ]
    return f"{'-'.join(safe)}.{suffix}"


def sections(report, only: str = "") -> list[Section]:
    """
    The tables this file holds.

    `only` writes a single list in full ("sales" or "visits"), which is what
    the View all screens are showing. Otherwise the file holds the summary
    and both lists.
    """
    found = []
    if not only:
        found += _summary_sections(report)
    if only in ("", "sales") and report.sales is not None:
        found.append(
            Section(
                title="Subscriptions sold",
                columns=[("Date", 16), ("Member", 30), ("Package", 26), ("RWF", 14)],
                rows=[
                    [
                        f"{line.invoice.issued_on:%d %b %Y}",
                        line.invoice.member.full_name,
                        line.membership.package_name,
                        f"{line.amount_rwf:,}",
                    ]
                    for line in report.sales[:MAX_ROWS]
                ],
            )
        )
    if only in ("", "visits") and report.visits is not None:
        found.append(
            Section(
                title="Check-ins",
                columns=[("Date", 16), ("Time", 10), ("Member", 30), ("How", 30)],
                rows=[
                    [
                        f"{visit.checked_in_on:%d %b %Y}",
                        f"{visit.checked_in_at:%H:%M}",
                        visit.member.full_name,
                        visit.get_method_display(),
                    ]
                    for visit in report.visits[:MAX_ROWS]
                ],
            )
        )
    return found


def _summary_sections(report) -> list[Section]:
    found = []
    if report.has_money:
        found.append(
            Section(
                title="Summary",
                columns=[("What", 34), ("Amount", 18)],
                rows=[
                    ["Collected", f"{report.collected_rwf:,}"],
                    ["Subscriptions sold", str(report.sales_count)],
                    ["Value of those subscriptions", f"{report.sales_value:,}"],
                ]
                + ([["Check-ins", str(report.visits_count)]] if report.has_visits else []),
            )
        )
        found.append(
            Section(
                title="Money collected, by method",
                columns=[("Method", 34), ("Payments", 12), ("RWF", 16)],
                rows=[
                    [row["label"], str(row["count"]), f"{row['amount']:,}"]
                    for row in report.by_method
                ],
            )
        )
        found.append(
            Section(
                title="Subscriptions sold, by package",
                columns=[("Package", 34), ("Sold", 12), ("RWF", 16)],
                rows=[
                    [row["label"], str(row["count"]), f"{row['amount']:,}"]
                    for row in report.by_package
                ],
            )
        )
    elif report.has_visits:
        found.append(
            Section(
                title="Summary",
                columns=[("What", 34), ("Amount", 18)],
                rows=[["Check-ins", str(report.visits_count)]],
            )
        )
    if report.has_companies and report.companies:
        found.append(
            Section(
                title="Company staff, by activity",
                columns=[("Activity", 34), ("Times used", 12), ("RWF", 16)],
                rows=[
                    [name, str(times), f"{amount:,}"] for name, times, amount in report.companies
                ],
            )
        )
    return found


def to_excel(*, gym_name: str, heading: str, sections: list[Section]) -> bytes:
    book = Workbook()
    book.remove(book.active)
    for section in sections:
        sheet = book.create_sheet(section.title[:31])
        sheet["A1"] = gym_name
        sheet["A1"].font = Font(bold=True, size=14)
        sheet["A2"] = f"{section.title} · {heading}"
        sheet.append([])

        header_row = sheet.max_row + 1
        sheet.append([name for name, _ in section.columns])
        for column in range(1, len(section.columns) + 1):
            cell = sheet.cell(row=header_row, column=column)
            cell.font = Font(bold=True)
            cell.alignment = Alignment(vertical="top")
        for row in section.rows:
            sheet.append(row)
        for index, (_, width) in enumerate(section.columns, start=1):
            sheet.column_dimensions[get_column_letter(index)].width = width
        sheet.freeze_panes = sheet.cell(row=header_row + 1, column=1)

    if not book.sheetnames:
        sheet = book.create_sheet("Report")
        sheet["A1"] = gym_name
        sheet["A2"] = heading
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def to_pdf(*, gym_name: str, heading: str, sections: list[Section]) -> bytes:
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title=heading,
        author=gym_name,
    )
    styles = getSampleStyleSheet()
    small = styles["BodyText"].clone("small")
    small.fontSize = 8
    small.leading = 10

    story = [
        Paragraph(gym_name, styles["Title"]),
        Paragraph(heading, styles["Heading2"]),
        Spacer(1, 6),
    ]
    for section in sections:
        story.append(Paragraph(section.title, styles["Heading3"]))
        if not section.rows:
            story += [Paragraph("Nothing in this stretch of days.", small), Spacer(1, 8)]
            continue
        body = [[Paragraph(name, small) for name, _ in section.columns]]
        body += [[Paragraph(value, small) for value in row] for row in section.rows]
        widths = _widths(section)
        table = Table(body, repeatRows=1, hAlign="LEFT", colWidths=widths)
        table.setStyle(_style())
        story += [table, Spacer(1, 10)]

    document.build(story)
    return buffer.getvalue()


def _widths(section: Section) -> list[float]:
    """Share the page between the columns, in proportion to the Excel widths."""
    total = sum(width for _, width in section.columns) or 1
    available = 182 * mm
    return [available * width / total for _, width in section.columns]


def _style() -> TableStyle:
    return TableStyle(
        [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4FD8")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("ALIGN", (-1, 0), (-1, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d8dce3")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f7fb")]),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]
    )
