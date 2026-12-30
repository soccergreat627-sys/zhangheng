"""Produce editable demonstration documents from the bundled UTF-8 source."""

import argparse
from pathlib import Path
import re


SOURCE = Path(__file__).resolve().parent / "documents"
CHAPTER = re.compile(r"^第[一二三四五六七八九十百零〇0-9]+章")


def convert(source, target):
    from docx import Document

    lines = source.read_text(encoding="utf-8-sig").splitlines()
    if lines[0].strip() != source.stem:
        raise ValueError(f"{source.name} 第一行应为完整标题")
    document = Document()
    document.core_properties.title = source.stem
    document.core_properties.author = "Zhangheng demo"
    document.add_heading(lines[0], level=0)
    table = None
    for line in lines[1:]:
        if "\t" in line:
            cells = line.split("\t")
            if table is None:
                table = document.add_table(rows=0, cols=len(cells))
                table.style = "Table Grid"
            if len(cells) != len(table.columns):
                raise ValueError(f"{source.name} 表格列数不一致")
            row = table.add_row()
            for cell, value in zip(row.cells, cells):
                cell.text = value
            continue
        table = None
        if CHAPTER.match(line):
            document.add_heading(line, level=1)
        elif line.startswith("附表"):
            document.add_heading(line, level=2)
        elif line.strip():
            document.add_paragraph(line)
    # Exclusive creation prevents silently replacing a user's edited document.
    with target.open("xb") as file:
        document.save(file)


def main():
    parser = argparse.ArgumentParser(description="把随附的虚构制度转换为带标题样式和表格的 DOCX")
    parser.add_argument("--out", required=True, type=Path, help="空目录或新目录")
    target = parser.parse_args().out
    target.mkdir(parents=True, exist_ok=True)
    if any(target.iterdir()):
        parser.error("请选择空目录，避免混入已有文件")
    for source in sorted(SOURCE.glob("*.txt")):
        output = target / (source.stem + ".docx")
        convert(source, output)
        print(output.name)


if __name__ == "__main__":
    main()
