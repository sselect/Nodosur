"""Excel de ofertas, compartido por la descarga autenticada y el correo."""

from collections import Counter
from datetime import datetime
from io import BytesIO
from urllib.parse import urlsplit

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.hyperlink import Hyperlink
from openpyxl.worksheet.table import Table, TableStyleInfo

from app.models import Job

XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
XLSX_FILENAME = "ofertas-nodosur.xlsx"
HEADERS = (
    "Puntaje",
    "Oferta",
    "Empresa",
    "Ubicación",
    "País",
    "Modalidad",
    "Portal",
    "Estado",
    "Publicada (UTC)",
    "Detectada (UTC)",
    "Salario mín.",
    "Salario máx.",
    "Moneda",
    "Enlace original",
)
NAVY = "10243B"
TEAL = "087F78"


def safe_url(value: str) -> str | None:
    if not value or any(c.isspace() or ord(c) < 32 for c in value):
        return None
    try:
        target = urlsplit(value)
        if (
            target.scheme.lower() in {"http", "https"}
            and target.hostname
            and not target.username
            and not target.password
        ):
            return value
    except ValueError:
        pass
    return None


def _write_row(sheet, row: int, values) -> None:
    for col, value in enumerate(values, 1):
        if isinstance(value, str):
            cell = sheet.cell(row, col, ILLEGAL_CHARACTERS_RE.sub("", value))
            # Text from portals must never be interpreted as Excel formulas.
            cell.data_type = "s"
        else:
            cell = sheet.cell(row, col, value)
        if isinstance(value, datetime):
            cell.number_format = "dd/mm/yyyy hh:mm"


def _band(sheet, row: int, start: int, end: int, color: str = NAVY) -> None:
    for col in range(start, end + 1):
        cell = sheet.cell(row, col)
        cell.fill = PatternFill("solid", fgColor=color)
        cell.font = Font(name="Aptos", color="FFFFFF", bold=True, size=11)
        cell.alignment = Alignment(vertical="center")
    sheet.row_dimensions[row].height = 24


def build_jobs_xlsx(jobs: list[Job]) -> bytes:
    workbook = Workbook()
    dashboard = workbook.active
    dashboard.title = "Dashboard"
    offers = workbook.create_sheet("Ofertas")
    for sheet in (dashboard, offers):
        sheet.sheet_view.showGridLines = False
    dashboard.merge_cells("A2:F2")
    dashboard["A2"] = "NODOSUR  |  OFERTAS DE EMPLEO"
    _band(dashboard, 2, 1, 6)
    dashboard.merge_cells("A3:F3")
    dashboard["A3"] = "Abre la pestaña Ofertas para filtrar y visitar cada anuncio original."
    offers.freeze_panes = "C4"
    offers.merge_cells("A2:N2")
    offers["A2"] = "DETALLE  |  OFERTAS DE EMPLEO"
    _band(offers, 2, 1, 14)
    _write_row(offers, 3, HEADERS)
    counts = Counter(job.source or "Sin portal" for job in jobs)
    for row, job in enumerate(jobs, 4):
        link = safe_url(job.url)
        _write_row(
            offers,
            row,
            (
                job.score,
                job.title,
                job.company,
                job.location,
                job.country,
                job.modality or ("Remoto" if job.remote else "Sin indicar"),
                job.source,
                job.status,
                job.published_at,
                job.collected_at,
                job.salary_min,
                job.salary_max,
                job.currency,
                "Abrir oferta" if link else "Sin enlace válido",
            ),
        )
        if link:
            cell = offers.cell(row, 14)
            cell.hyperlink = link
            cell.style = "Hyperlink"
    if jobs:
        table = Table(displayName="TablaOfertas", ref=f"A3:N{3 + len(jobs)}")
        table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
        offers.add_table(table)
    _band(offers, 3, 1, 14, TEAL)
    for col, width in enumerate((12, 58, 30, 26, 18, 19, 19, 17, 22, 22, 16, 16, 12, 22), 1):
        offers.column_dimensions[get_column_letter(col)].width = width
    for col, width in enumerate((24, 17, 22, 18, 24, 18), 1):
        dashboard.column_dimensions[get_column_letter(col)].width = width

    for start, label, value in (
        (1, "OFERTAS", len(jobs)),
        (3, "PORTALES", len(counts)),
        (5, "REMOTAS", sum(job.remote for job in jobs)),
    ):
        dashboard.merge_cells(start_row=5, start_column=start, end_row=5, end_column=start + 1)
        dashboard.merge_cells(start_row=6, start_column=start, end_row=6, end_column=start + 1)
        dashboard.cell(5, start, label)
        _band(dashboard, 5, start, start + 1, TEAL)
        number = dashboard.cell(6, start, value)
        number.font = Font(name="Aptos", size=20, bold=True, color=NAVY)
    dashboard.row_dimensions[6].height = 31
    dashboard["A8"] = "Ver tabla de ofertas"
    dashboard["A8"].hyperlink = Hyperlink(ref="A8", location="'Ofertas'!A3")
    dashboard["A8"].style = "Hyperlink"
    _write_row(dashboard, 10, ("Portal", "Ofertas"))
    _band(dashboard, 10, 1, 2, TEAL)
    for row, (source, count) in enumerate(counts.most_common(), 11):
        _write_row(dashboard, row, (source, count))
    if counts:
        chart = BarChart()
        chart.type = "bar"
        chart.title = "Ofertas por portal"
        chart.legend = None
        chart.add_data(Reference(dashboard, min_col=2, min_row=10, max_row=10 + len(counts)), titles_from_data=True)
        chart.set_categories(Reference(dashboard, min_col=1, min_row=11, max_row=10 + len(counts)))
        chart.width = 15
        chart.height = 8
        dashboard.add_chart(chart, "D10")

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
