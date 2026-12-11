"""Build portable Word guides from the shipped Markdown using only Python's stdlib."""
from __future__ import annotations

import re
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
ET.register_namespace("w", W)


def paragraph(parent: ET.Element, text: str, style: str | None = None) -> None:
    node = ET.SubElement(parent, f"{{{W}}}p")
    if style:
        props = ET.SubElement(node, f"{{{W}}}pPr")
        ET.SubElement(props, f"{{{W}}}pStyle", {f"{{{W}}}val": style})
    run = ET.SubElement(node, f"{{{W}}}r")
    ET.SubElement(run, f"{{{W}}}t", {"{http://www.w3.org/XML/1998/namespace}space": "preserve"}).text = text


def build_docx(files: list[Path], destination: Path, title: str) -> None:
    """Keep every source line, including URLs and code; do not silently drop diagrams."""
    document = ET.Element(f"{{{W}}}document")
    body = ET.SubElement(document, f"{{{W}}}body")
    paragraph(body, title, "Title")
    paragraph(body, "0.x preview. Windows and Azure installation remain unverified. See the release manifest for build and scan status.")
    for path in files:
        paragraph(body, path.name, "Heading1")
        in_code = False
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("```"):
                in_code = not in_code
                paragraph(body, line, "Code")
                continue
            match = re.match(r"^(#{1,6})\s+(.*)", line) if not in_code else None
            if match:
                paragraph(body, match[2], f"Heading{min(len(match[1]), 3)}")
            else:
                paragraph(body, line, "Code" if in_code else None)
    section = ET.SubElement(body, f"{{{W}}}sectPr")
    ET.SubElement(section, f"{{{W}}}pgSz", {f"{{{W}}}w": "11906", f"{{{W}}}h": "16838"})
    styles = ET.Element(f"{{{W}}}styles")
    for name, size in (("Normal", 20), ("Title", 36), ("Heading1", 30), ("Heading2", 26), ("Heading3", 23), ("Code", 18)):
        style = ET.SubElement(styles, f"{{{W}}}style", {f"{{{W}}}type": "paragraph", f"{{{W}}}styleId": name})
        ET.SubElement(style, f"{{{W}}}name", {f"{{{W}}}val": name})
        props = ET.SubElement(style, f"{{{W}}}rPr")
        ET.SubElement(props, f"{{{W}}}sz", {f"{{{W}}}val": str(size)})
        if name == "Code":
            ET.SubElement(props, f"{{{W}}}rFonts", {f"{{{W}}}ascii": "Courier New", f"{{{W}}}hAnsi": "Courier New"})
    destination.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(destination, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>')
        archive.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        archive.writestr("word/_rels/document.xml.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
        archive.writestr("word/document.xml", ET.tostring(document, encoding="utf-8", xml_declaration=True))
        archive.writestr("word/styles.xml", ET.tostring(styles, encoding="utf-8", xml_declaration=True))
