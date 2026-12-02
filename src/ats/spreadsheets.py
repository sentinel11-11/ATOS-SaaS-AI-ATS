"""Read CSV/XLSX without executing formulas, extracting paths, or loading unbounded ZIP data."""

import csv
import io
import re
import zipfile
from itertools import chain
from xml.etree import ElementTree
from xml.sax.saxutils import escape, quoteattr

from ats.domain import Problem

NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def xlsx_document(sheets):
    """Plain Excel export: literal strings, frozen headers and filters on every column."""
    output = io.BytesIO()
    spreadsheet_ns = NS["s"]
    relationships = "http://schemas.openxmlformats.org/package/2006/relationships"
    office_rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

    def column(index):
        letters = ""
        while index:
            index, remainder = divmod(index - 1, 26)
            letters = chr(65 + remainder) + letters
        return letters

    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "_rels/.rels",
            f'<Relationships xmlns="{relationships}"><Relationship Id="rId1" Type="{office_rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        )
        workbook = [f'<workbook xmlns="{spreadsheet_ns}" xmlns:r="{office_rel}"><sheets>']
        rels = [f'<Relationships xmlns="{relationships}">']
        types = [
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        ]
        for index, (title, headers, rows) in enumerate(sheets, 1):
            workbook.append(
                f'<sheet name={quoteattr(title[:31])} sheetId="{index}" r:id="rId{index}"/>'
            )
            rels.append(
                f'<Relationship Id="rId{index}" Type="{office_rel}/worksheet" Target="worksheets/sheet{index}.xml"/>'
            )
            types.append(
                f'<Override PartName="/xl/worksheets/sheet{index}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            )
            with archive.open(f"xl/worksheets/sheet{index}.xml", "w") as stream:
                stream.write(
                    f'<worksheet xmlns="{spreadsheet_ns}"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><sheetData>'.encode()
                )
                last_row = 0
                for last_row, row in enumerate(chain([headers], rows), 1):
                    cells = []
                    for col, value in enumerate(row, 1):
                        ref = f"{column(col)}{last_row}"
                        if isinstance(value, (int, float)) and not isinstance(value, bool):
                            cells.append(f'<c r="{ref}"><v>{value}</v></c>')
                        else:
                            text = "" if value is None else str(value)
                            text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)[:32767]
                            cells.append(
                                f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(text)}</t></is></c>'
                            )
                    stream.write((f'<row r="{last_row}">' + "".join(cells) + "</row>").encode())
                stream.write(
                    f'</sheetData><autoFilter ref="A1:{column(len(headers))}{max(1, last_row)}"/></worksheet>'.encode()
                )
        archive.writestr("xl/workbook.xml", "".join(workbook) + "</sheets></workbook>")
        archive.writestr("xl/_rels/workbook.xml.rels", "".join(rels) + "</Relationships>")
        archive.writestr("[Content_Types].xml", "".join(types) + "</Types>")
    return output.getvalue()


def xml_part(archive, name):
    raw = archive.read(name)
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise Problem(422, "spreadsheet_entities_rejected")
    return ElementTree.fromstring(raw)


def spreadsheet_text(content, filename):
    if len(content) > 5 * 1024 * 1024:
        raise Problem(413, "import_file_too_large")
    if not filename.lower().endswith(".xlsx"):
        try:
            return content.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                return content.decode("cp1251")
            except UnicodeDecodeError:
                raise Problem(422, "unsupported_text_encoding") from None
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > 100 or sum(item.file_size for item in entries) > 10 * 1024 * 1024:
                raise Problem(413, "spreadsheet_unpacked_limit")
            names = archive.namelist()
            strings = []
            if "xl/sharedStrings.xml" in names:
                strings = [
                    "".join(node.itertext())
                    for node in xml_part(archive, "xl/sharedStrings.xml").findall("s:si", NS)
                ]
            sheets = sorted(
                name
                for name in names
                if name.startswith("xl/worksheets/sheet") and name.endswith(".xml")
            )
            if not sheets:
                raise Problem(422, "spreadsheet_sheet_missing")
            output = io.StringIO(newline="")
            writer = csv.writer(output, delimiter=";")
            rows = xml_part(archive, sheets[0]).findall("s:sheetData/s:row", NS)
            if len(rows) > 1001:
                raise Problem(422, "import_limit_1000")
            for row in rows:
                values = {}
                for cell in row.findall("s:c", NS):
                    if cell.find("s:f", NS) is not None:
                        raise Problem(422, "spreadsheet_formulas_rejected")
                    ref = cell.get("r", "A1")
                    letters = "".join(c for c in ref if c.isalpha()).upper()
                    column = 0
                    for c in letters:
                        column = column * 26 + ord(c) - ord("A") + 1
                    if not 1 <= column <= 50:
                        raise Problem(422, "spreadsheet_column_limit")
                    kind = cell.get("t")
                    raw = cell.findtext("s:v", default="", namespaces=NS)
                    value = (
                        strings[int(raw)]
                        if kind == "s"
                        else "".join(cell.find("s:is", NS).itertext())
                        if kind == "inlineStr" and cell.find("s:is", NS) is not None
                        else raw
                    )
                    values[column - 1] = value
                writer.writerow([values.get(i, "") for i in range(max(values, default=-1) + 1)])
            return output.getvalue()
    except (
        zipfile.BadZipFile,
        KeyError,
        IndexError,
        ValueError,
        ElementTree.ParseError,
        RuntimeError,
    ) as exc:
        raise Problem(422, "invalid_spreadsheet") from exc
