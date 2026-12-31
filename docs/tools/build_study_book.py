"""Build a local combined study book from this repo and an authorized sibling repo.

The output embeds private material: keep output/ ignored; never commit the PDF.
Usage: python docs/tools/build_study_book.py --inference ../MLInferenceServer
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import textwrap
from collections import defaultdict
from html import escape
from pathlib import Path
from urllib.parse import quote

import reportlab
from markdown_it import MarkdownIt
from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    HRFlowable,
    PageBreak,
    PageTemplate,
    Paragraph,
    Preformatted,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus.tableofcontents import TableOfContents

INK = colors.HexColor("#172c3d")
ACCENT = colors.HexColor("#176b72")
MUTED = colors.HexColor("#596773")
PALE = colors.HexColor("#edf3f4")
WIDTH, HEIGHT = letter
MARGIN = 52
CONTENT = WIDTH - 2 * MARGIN
MD = MarkdownIt("commonmark").enable("table")


def clean(value):
    return value.translate(
        str.maketrans(
            {
                "\u2013": "-",
                "\u2014": " - ",
                "\u201c": '"',
                "\u201d": '"',
                "\u2018": "'",
                "\u2019": "'",
                "\u00a0": " ",
            }
        )
    )


def fonts():
    directory = Path(reportlab.__file__).parent / "fonts"
    for name, filename in [
        ("Book", "Vera.ttf"),
        ("BookBold", "VeraBd.ttf"),
        ("BookItalic", "VeraIt.ttf"),
        ("BookBoldItalic", "VeraBI.ttf"),
    ]:
        pdfmetrics.registerFont(TTFont(name, str(directory / filename)))
    pdfmetrics.registerFontFamily(
        "Book", normal="Book", bold="BookBold", italic="BookItalic", boldItalic="BookBoldItalic"
    )


def styles():
    result = getSampleStyleSheet()
    result.add(
        ParagraphStyle(
            "Body",
            fontName="Book",
            fontSize=9.2,
            leading=13.1,
            textColor=INK,
            spaceAfter=6,
            splitLongWords=True,
            allowWidows=0,
            allowOrphans=0,
        )
    )
    result.add(
        ParagraphStyle("Small", parent=result["Body"], fontSize=7.6, leading=10.5, textColor=MUTED)
    )
    result.add(
        ParagraphStyle(
            "Chapter",
            parent=result["Body"],
            fontName="BookBold",
            fontSize=23,
            leading=29,
            spaceAfter=18,
            keepWithNext=True,
        )
    )
    result.add(
        ParagraphStyle(
            "Section",
            parent=result["Body"],
            fontName="BookBold",
            fontSize=13,
            leading=18,
            spaceBefore=13,
            spaceAfter=7,
            keepWithNext=True,
        )
    )
    result.add(
        ParagraphStyle(
            "Subsection", parent=result["Section"], fontSize=10.2, leading=14, spaceBefore=9
        )
    )
    result.add(
        ParagraphStyle("Cell", parent=result["Body"], fontSize=7.8, leading=11, spaceAfter=0)
    )
    result.add(ParagraphStyle("Cover", parent=result["Chapter"], fontSize=36, leading=43))
    result.add(
        ParagraphStyle(
            "BookCode",
            fontName="Courier",
            fontSize=7.2,
            leading=9.5,
            backColor=PALE,
            borderPadding=8,
            spaceBefore=4,
            spaceAfter=10,
        )
    )
    return result


class Book(BaseDocTemplate):
    def __init__(self, path, sty):
        super().__init__(
            str(path),
            pagesize=letter,
            leftMargin=MARGIN,
            rightMargin=MARGIN,
            topMargin=54,
            bottomMargin=52,
            title="ML Systems - Complete Study Guide",
            author="Yazen Amer - project learning notes",
        )
        self.running = "ML SYSTEMS / STUDY EDITION"
        frame = Frame(
            MARGIN,
            52,
            CONTENT,
            HEIGHT - 106,
            id="body",
            leftPadding=0,
            rightPadding=0,
            topPadding=0,
            bottomPadding=0,
        )
        self.addPageTemplates(PageTemplate(id="book", frames=frame, onPage=self.decorate))

    def decorate(self, canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#d5dfe2"))
        canvas.setLineWidth(0.5)
        canvas.line(MARGIN, HEIGHT - 35, WIDTH - MARGIN, HEIGHT - 35)
        canvas.setFillColor(MUTED)
        canvas.setFont("Book", 7)
        canvas.drawString(MARGIN, HEIGHT - 26, self.running)
        canvas.drawString(MARGIN, 29, "YAZEN AMER  /  DECEMBER 2026")
        canvas.drawRightString(WIDTH - MARGIN, 29, str(doc.page))
        canvas.restoreState()

    def afterFlowable(self, flowable):
        if hasattr(flowable, "bookmark"):
            key, title, level = flowable.bookmark
            self.canv.bookmarkPage(key)
            self.canv.addOutlineEntry(title, key, level=level, closed=False)
            self.notify("TOCEntry", (level, title, self.page, key))
            if level == 0:
                self.running = title.upper()[:85]


def graph(code, sty):
    """Render the small Mermaid DAGs locally as a top-down vector diagram."""
    labels, edges = {}, []
    pattern = r"([A-Za-z][A-Za-z0-9_]*)(?:\[([^\]]+)\])?"
    for line in code.splitlines():
        if "-->" not in line:
            continue
        left, right = line.split("-->", 1)
        edge_label = ""
        if right.strip().startswith("|"):
            _, edge_label, right = right.split("|", 2)
        a, b = re.search(pattern, left.strip()), re.search(pattern, right.strip())
        if not a or not b:
            raise ValueError(f"Unsupported diagram line: {line}")
        for match in (a, b):
            labels.setdefault(match[1], match[1])
            if match[2]:
                labels[match[1]] = match[2]
        edges.append((a[1], b[1], edge_label))
    levels = {key: 0 for key in labels}
    for _ in range(len(labels)):
        for a, b, _ in edges:
            levels[b] = max(levels[b], levels[a] + 1)
    rows = defaultdict(list)
    for key, level in levels.items():
        rows[level].append(key)
    step, box_h = 55, 31
    height = (max(rows) + 1) * step + 10
    drawing = Drawing(CONTENT, height)
    positions = {}
    for level, keys in rows.items():
        slot = CONTENT / len(keys)
        for index, key in enumerate(keys):
            x, y = slot * (index + 0.5), height - 25 - level * step
            positions[key] = (x, y)
    for a, b, label in edges:
        x1, y1 = positions[a]
        x2, y2 = positions[b]
        end = y2 + box_h / 2 + 2
        drawing.add(Line(x1, y1 - box_h / 2, x2, end, strokeColor=ACCENT, strokeWidth=0.8))
        drawing.add(
            Polygon(
                [x2, end, x2 - 3, end + 5, x2 + 3, end + 5], fillColor=ACCENT, strokeColor=ACCENT
            )
        )
        if label:
            drawing.add(
                String(
                    (x1 + x2) / 2 + 7,
                    (y1 + y2) / 2,
                    label,
                    fontName="Book",
                    fontSize=6.7,
                    fillColor=MUTED,
                )
            )
    for key, (x, y) in positions.items():
        width = min(290, CONTENT / len(rows[levels[key]]) - 15)
        drawing.add(
            Rect(
                x - width / 2,
                y - box_h / 2,
                width,
                box_h,
                rx=4,
                ry=4,
                fillColor=PALE,
                strokeColor=colors.HexColor("#aac2c5"),
                strokeWidth=0.6,
            )
        )
        wrapped = textwrap.wrap(clean(labels[key]), int(width / 4.1))
        for i, line in enumerate(wrapped):
            drawing.add(
                String(
                    x,
                    y + (len(wrapped) - 1) * 4 - i * 8,
                    line,
                    textAnchor="middle",
                    fontName="Book",
                    fontSize=7.3,
                    fillColor=INK,
                )
            )
    return [drawing, Spacer(1, 9)]


class Renderer:
    def __init__(self, sty, sources, roots):
        self.s = sty
        self.keys = {
            str(path.resolve()): f"source-{index}" for index, (_, path) in enumerate(sources)
        }
        self.roots = roots

    def link(self, href, source):
        if href.startswith(("https://", "http://", "mailto:")):
            return href
        target = (source.parent / href.split("#")[0]).resolve()
        if str(target) in self.keys:
            return "#" + self.keys[str(target)]
        for root, repo in self.roots:
            if target.is_relative_to(root):
                return (
                    "https://github.com/yazen-amer/"
                    + repo
                    + "/blob/main/"
                    + quote(target.relative_to(root).as_posix())
                )
        return ""

    def inline(self, token, source):
        output = []
        for child in token.children or []:
            kind = child.type
            if kind == "text":
                output.append(escape(clean(child.content)))
            elif kind in ("softbreak", "hardbreak"):
                output.append(" " if kind == "softbreak" else "<br/>")
            elif kind == "code_inline":
                output.append(
                    '<font name="Courier" size="8">' + escape(clean(child.content)) + "</font>"
                )
            elif kind == "strong_open":
                output.append("<b>")
            elif kind == "strong_close":
                output.append("</b>")
            elif kind == "em_open":
                output.append("<i>")
            elif kind == "em_close":
                output.append("</i>")
            elif kind == "link_open":
                url = self.link(child.attrGet("href"), source)
                output.append(
                    '<link href="' + escape(url, quote=True) + '" color="#176b72">'
                    if url
                    else "<span>"
                )
            elif kind == "link_close":
                output.append("</link>")
            elif kind == "html_inline":
                output.append(escape(child.content))
            elif kind == "image":
                output.append("[Image: " + escape(child.content) + "]")
            else:
                raise ValueError(f"Unsupported inline type {kind} in {source}")
        return "".join(output)

    def render(self, source, prefix):
        tokens = MD.parse(source.read_text(encoding="utf-8-sig"))
        story, lists = [], []
        i = 0
        pending_label = None
        chapter_seen = False
        while i < len(tokens):
            token = tokens[i]
            kind = token.type
            if kind == "heading_open":
                inline = tokens[i + 1]
                first = not chapter_seen
                style = (
                    self.s["Chapter"]
                    if first
                    else self.s["Section" if token.tag == "h2" else "Subsection"]
                )
                text = self.inline(inline, source)
                if first:
                    story.append(Paragraph(escape(prefix.upper()), self.s["Small"]))
                heading = Paragraph(text, style)
                if first:
                    heading.bookmark = (self.keys[str(source.resolve())], prefix, 1)
                    chapter_seen = True
                story.append(heading)
                i += 3
                continue
            if kind in ("bullet_list_open", "ordered_list_open"):
                lists.append(
                    {
                        "ordered": kind == "ordered_list_open",
                        "next": int(token.attrGet("start") or 1),
                    }
                )
            elif kind in ("bullet_list_close", "ordered_list_close"):
                lists.pop()
            elif kind == "list_item_open":
                item = lists[-1]
                pending_label = str(item["next"]) + "." if item["ordered"] else "-"
                item["next"] += 1
            elif kind == "paragraph_open":
                text = self.inline(tokens[i + 1], source)
                style = self.s["Body"]
                if lists:
                    style = ParagraphStyle(
                        "List",
                        parent=style,
                        leftIndent=13 * len(lists),
                        firstLineIndent=-9 if pending_label else 0,
                        spaceAfter=4,
                    )
                if pending_label:
                    text = "<b>" + pending_label + "</b> " + text
                    pending_label = None
                story.append(Paragraph(text, style))
                i += 3
                continue
            elif kind in ("fence", "code_block"):
                if token.info.strip() == "mermaid":
                    story.extend(graph(token.content, self.s))
                else:
                    lines = []
                    for line in clean(token.content).expandtabs(4).splitlines():
                        lines.extend(
                            textwrap.wrap(
                                line,
                                100,
                                replace_whitespace=False,
                                drop_whitespace=False,
                                subsequent_indent="    ",
                            )
                            or [""]
                        )
                    story.append(Preformatted("\n".join(lines), self.s["BookCode"]))
            elif kind == "table_open":
                rows, row = [], []
                i += 1
                while tokens[i].type != "table_close":
                    if tokens[i].type == "tr_open":
                        row = []
                    elif tokens[i].type == "inline":
                        row.append(Paragraph(self.inline(tokens[i], source), self.s["Cell"]))
                    elif tokens[i].type == "tr_close":
                        rows.append(row)
                    i += 1
                columns = len(rows[0])
                widths = [CONTENT / columns] * columns
                if columns == 2:
                    widths = [CONTENT * 0.29, CONTENT * 0.71]
                table = Table(rows, colWidths=widths, repeatRows=1, hAlign="LEFT")
                table.setStyle(
                    TableStyle(
                        [
                            ("BACKGROUND", (0, 0), (-1, 0), PALE),
                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("LINEBELOW", (0, 0), (-1, 0), 0.7, ACCENT),
                            ("LINEBELOW", (0, 1), (-1, -1), 0.3, colors.HexColor("#d5dfe2")),
                            ("LEFTPADDING", (0, 0), (-1, -1), 6),
                            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                            ("TOPPADDING", (0, 0), (-1, -1), 7),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                        ]
                    )
                )
                story.extend([table, Spacer(1, 9)])
            elif kind == "hr":
                story.append(HRFlowable(width="100%", color=ACCENT, spaceAfter=10))
            elif kind in ("list_item_close", "blockquote_open", "blockquote_close"):
                pass
            else:
                raise ValueError(f"Unsupported block type {kind} in {source}")
            i += 1
        return story


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--inference", type=Path, required=True)
    parser.add_argument(
        "--output", type=Path, default=Path("output/pdf/ml-systems-complete-study-guide.pdf")
    )
    args = parser.parse_args()
    scheduler = Path(__file__).resolve().parents[2]
    inference = args.inference.resolve()
    groups = [
        (
            "Distributed ML workload scheduler",
            [
                (f"Scheduler / Phase {n}", scheduler / f"docs/lessons/phase-{n}.md")
                for n in range(1, 8)
            ],
        ),
        (
            "C++ ML inference server",
            [
                (f"Inference / Phase {n}", inference / f"docs/lessons/phase-{n}.md")
                for n in range(1, 5)
            ],
        ),
        (
            "Interview preparation",
            [
                (label, scheduler / "docs/lessons" / name)
                for label, name in [
                    ("Interview guide", "interview-guide.md"),
                    ("Mock interview", "mock-interview.md"),
                ]
            ],
        ),
        (
            "Answer keys - attempt the questions first",
            [
                (f"Scheduler / Phase {n} answers", scheduler / f"docs/lessons/phase-{n}-answers.md")
                for n in range(1, 8)
            ]
            + [
                (f"Inference / Phase {n} answers", inference / f"docs/lessons/phase-{n}-answers.md")
                for n in range(1, 5)
            ]
            + [("Interview answers", scheduler / "docs/lessons/interview-answers.md")],
        ),
        (
            "Audit and operating reference",
            [
                ("Scheduler audit", scheduler / "docs/audit.md"),
                ("Inference lifecycle contract", inference / "docs/lifecycle.md"),
            ],
        ),
    ]
    sources = [item for _, items in groups for item in items]
    included = {path.resolve() for _, path in sources}
    expected = {
        path.resolve()
        for root in (scheduler, inference)
        for path in (root / "docs/lessons").glob("*.md")
    }
    assert expected <= included, f"Missing guides: {expected - included}"
    fonts()
    sty = styles()
    renderer = Renderer(
        sty, sources, [(scheduler, "MLTaskScheduler"), (inference, "MLInferenceServer")]
    )
    story = [
        Spacer(1, 82),
        Paragraph("ML systems", sty["Cover"]),
        Paragraph("Complete study guide", sty["Chapter"]),
        HRFlowable(width="27%", color=ACCENT, thickness=3, hAlign="LEFT"),
        Spacer(1, 22),
        Paragraph("Distributed workload scheduler<br/>C++ inference server", sty["Section"]),
        Paragraph("Scheduler phases 1-7  /  Inference phases 1-4", sty["Body"]),
        Spacer(1, 40),
        Paragraph("Prepared for Yazen Amer<br/>December 30, 2026", sty["Body"]),
        Paragraph(
            "Lessons, source traces, exercises, separate answer keys and interview practice.",
            sty["Small"],
        ),
        Spacer(1, 28),
        Paragraph(
            "Personal study copy. Includes material from a private repository; keep this combined edition local.",
            sty["Small"],
        ),
        PageBreak(),
        Paragraph("How to use this book", sty["Chapter"]),
        Paragraph(
            "This edition collects every phase study guide available in the two project repositories, including the newly implemented scheduler Phase 7 and inference Phase 4. It includes all separate answer guides. Original lesson text is retained; only print typography, code wrapping and diagram orientation are adapted.",
            sty["Body"],
        ),
        Paragraph(
            "Read a lesson, trace its named source files, then explain one request or failure aloud. Attempt questions before using the answer-key part. Study time is flexible; one or two hours is a useful session size, not a required daily schedule. Understanding matters more than finishing pages.",
            sty["Body"],
        ),
        Paragraph(
            'Earlier lessons are historical snapshots. Statements such as "not implemented yet", old test counts, defaults, dates and phase approval gates describe that phase. For current behavior use the final phase lessons and reference appendices. This book does not claim that every earlier measurement was rerun on the latest source.',
            sty["Body"],
        ),
        Paragraph(
            "Scheduler implementation and written interview preparation are complete through Phase 7. The live mock interview and learner assessment are still pending your answers. Inference is complete through Phase 4; Phase 5 deadline/shutdown behavior remains future work.",
            sty["Body"],
        ),
        Paragraph(
            "Blue links open another included chapter or the corresponding repository source. Private inference links require your GitHub access. For executable commands use the original source files; print wrapping may split long lines. Vector diagrams preserve the source flow but run from top to bottom.",
            sty["Body"],
        ),
        Paragraph("Verification limits", sty["Section"]),
        Paragraph(
            "These are local CPU systems and measured experiments, not production multi-host deployments. CPU reservations are accounting. Fenced results do not mean exactly-once computation. Buffer-capacity counters are not allocator-call counters. RSS observations and sanitizers do not prove the absence of leaks or races in uninstrumented native libraries.",
            sty["Body"],
        ),
        PageBreak(),
        Paragraph("Contents", sty["Chapter"]),
    ]
    toc = TableOfContents()
    toc.levelStyles = [
        ParagraphStyle(
            "TOCPart", fontName="BookBold", fontSize=10, leading=15, textColor=INK, spaceBefore=12
        ),
        ParagraphStyle(
            "TOCChapter", fontName="Book", fontSize=8.5, leading=13, leftIndent=12, textColor=INK
        ),
    ]
    story.extend([toc, PageBreak()])
    for index, (title, items) in enumerate(groups, 1):
        heading = Paragraph(escape(title), sty["Chapter"])
        heading.bookmark = (f"part-{index}", title, 0)
        story.extend(
            [
                Spacer(1, 120),
                Paragraph(f"PART {index:02}", sty["Small"]),
                heading,
                HRFlowable(width="27%", color=ACCENT, thickness=2, hAlign="LEFT"),
                Spacer(1, 15),
                Paragraph(
                    f"{len(items)} chapters. Use the contents or PDF bookmarks to move between lessons.",
                    sty["Body"],
                ),
                PageBreak(),
            ]
        )
        for label, path in items:
            story.extend(renderer.render(path, label))
            story.append(PageBreak())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    document = Book(args.output, sty)
    document.multiBuild(story)
    manifest = {
        "title": "ML Systems - Complete Study Guide",
        "edition": "2026-12-30",
        "pdf_sha256": hashlib.sha256(args.output.read_bytes()).hexdigest(),
        "phase_lessons": 11,
        "phase_answer_keys": 11,
        "sources": [
            {
                "label": label,
                "path": str(path.resolve()),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
            for label, path in sources
        ],
    }
    args.output.with_suffix(".manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "output": str(args.output.resolve()),
                "source_count": len(sources),
                "covered_lesson_files": len(expected),
            }
        )
    )


if __name__ == "__main__":
    main()
