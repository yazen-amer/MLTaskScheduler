"""Check source coverage and print bounds; visually inspect rendered pages as well."""

import argparse
import hashlib
import importlib.util
import json
import re
from pathlib import Path

import pdfplumber
from pypdf import PdfReader


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("pdf", type=Path)
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location(
        "book", Path(__file__).with_name("build_study_book.py")
    )
    book = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(book)
    normalize = lambda text: re.sub(r"\s+", "", book.clean(text))
    reader = PdfReader(args.pdf)
    # This builder paints a running header and footer before each page's body.
    body = normalize(
        "\n".join("\n".join(page.extract_text().splitlines()[2:]) for page in reader.pages)
    )
    manifest = json.loads(args.pdf.with_suffix(".manifest.json").read_text())
    checked, missing = 0, []
    for source in manifest["sources"]:
        assert hashlib.sha256(Path(source["path"]).read_bytes()).hexdigest() == source["sha256"], (
            source["label"]
        )
        for token in book.MD.parse(Path(source["path"]).read_text(encoding="utf-8-sig")):
            if token.type == "inline":
                plain = "".join(
                    child.content
                    if child.type in ("text", "code_inline", "html_inline")
                    else " "
                    if child.type in ("softbreak", "hardbreak")
                    else ""
                    for child in token.children
                )
            elif token.type in ("fence", "code_block") and token.info.strip() != "mermaid":
                plain = token.content
            elif token.type == "fence":
                for label in re.findall(r"\[([^\]]+)\]", token.content):
                    assert normalize(label) in body, f"Missing diagram label: {label}"
                continue
            else:
                continue
            checked += 1
            if normalize(plain) not in body:
                missing.append({"source": source["label"], "fragment": plain[:150]})
    bounds = []
    with pdfplumber.open(args.pdf) as pdf:
        for number, page in enumerate(pdf.pages, 1):
            for char in page.chars:
                if char["x0"] < 40 or char["x1"] > 573 or char["top"] < 14 or char["bottom"] > 776:
                    bounds.append({"page": number, "char": char["text"]})
            page.flush_cache()
    result = {
        "pages": len(reader.pages),
        "source_count": len(manifest["sources"]),
        "source_fragments_checked": checked,
        "missing": missing,
        "outside_bounds": bounds,
        "links": sum(len(page.get("/Annots", [])) for page in reader.pages),
    }
    args.pdf.with_suffix(".validation.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
    assert not missing and not bounds


if __name__ == "__main__":
    main()
