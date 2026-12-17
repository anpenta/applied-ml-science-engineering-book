#!/usr/bin/env python3
"""Build the PDF, EPUB, and HTML editions of the book."""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
MANUSCRIPT = ROOT / "manuscript"
DIST_DIR = ROOT / "dist"
BOOK = "science-and-engineering-of-applied-machine-learning"
METADATA = json.loads((ROOT / "metadata.json").read_text(encoding="utf-8"))

FRONT_MATTER = [
    ("copyright-and-license.md", "Copyright and license"),
    ("dedication.md", "Dedication"),
    ("acknowledgments.md", "Acknowledgments"),
    ("use-of-ai-tools.md", "Use of AI tools"),
]
BACK_MATTER = [
    ("about-the-author.md", "About the author"),
    ("feedback-and-support.md", "Feedback and support"),
]


class BookSection(NamedTuple):
    kind: str
    heading: str
    body: str
    chapter_number: int | None = None

    def label(self, separator: str = ":") -> str:
        """Heading as shown in contents and page titles."""
        if self.kind == "chapter":
            return f"Chapter {self.chapter_number}{separator} {self.heading}"
        return self.heading

    @property
    def html_filename(self) -> str:
        if self.kind == "chapter":
            return f"chapter-{self.chapter_number:02d}.html"
        if self.kind in ("front-matter", "back-matter"):
            return re.sub(r"[^a-z0-9]+", "-", self.heading.lower()).strip("-") + ".html"
        return f"{self.kind}.html"


def get_chapter_files() -> list[Path]:
    """Find numbered chapters in order and reject missing or repeated numbers."""
    files = sorted((MANUSCRIPT / "chapters").glob("*.md"))
    for path in files:
        if not re.fullmatch(r"\d{2}-.+\.md", path.name):
            raise ValueError(f"Chapter filename must start with NN-: {path.name}")
    if not files or [int(path.name[:2]) for path in files] != list(range(1, len(files) + 1)):
        raise ValueError(
            "Chapter files must be numbered consecutively from 01, without duplicates"
        )
    return files


def read_markdown(path: Path) -> tuple[str, str]:
    """Return a document's level-one title and its body without front matter or title."""
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"\A---\s*\n.*?\n---\s*\n", "", text, count=1, flags=re.S).strip()
    match = re.match(r"#\s+(.+)\n+", text)
    if match is None:
        return "", text
    return match.group(1).strip(), text[match.end():]


def iter_book_sections() -> Iterator[BookSection]:
    """Yield the complete book in its canonical publication order."""
    for filename, heading in FRONT_MATTER:
        yield BookSection("front-matter", heading, read_markdown(MANUSCRIPT / "front-matter" / filename)[1])
    yield BookSection("introduction", "Introduction", read_markdown(MANUSCRIPT / "introduction.md")[1])
    for path in get_chapter_files():
        heading, body = read_markdown(path)
        if not heading:
            raise ValueError("A chapter is missing its level-one title heading.")
        yield BookSection("chapter", heading, body, int(path.name[:2]))
    yield BookSection("conclusion", "Conclusion", read_markdown(MANUSCRIPT / "conclusion.md")[1])
    for filename, heading in BACK_MATTER:
        yield BookSection("back-matter", heading, read_markdown(MANUSCRIPT / "back-matter" / filename)[1])


def escape_tex(value: str) -> str:
    replacements = {
        "\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$",
        "#": r"\#", "_": r"\_", "{": r"\{", "}": r"\}",
    }
    return "".join(replacements.get(char, char) for char in value)


def build_pdf_source() -> str:
    parts = [r"\frontmatter", "", r"\tableofcontents", r"\clearpage", ""]
    previous_kind = None
    for section in iter_book_sections():
        heading = escape_tex(section.heading)
        unnumbered = [
            rf"\chapter*{{{heading}}}",
            rf"\addcontentsline{{toc}}{{chapter}}{{{heading}}}",
        ]
        toc_gap = r"\addtocontents{toc}{\protect\vspace{\baselineskip}}"
        if section.kind == "front-matter":
            parts += [*unnumbered, "", section.body, r"\clearpage", ""]
        elif section.kind == "introduction":
            parts += [
                r"\mainmatter", r"\setcounter{secnumdepth}{0}", unnumbered[0], toc_gap,
                unnumbered[1], r"\markboth{Introduction}{}", "", section.body, "",
                r"\setcounter{secnumdepth}{3}", "",
            ]
        elif section.kind == "chapter":
            parts += [rf"\chapter{{{heading}}}", "", section.body, ""]
        elif section.kind == "conclusion":
            parts += [r"\backmatter", *unnumbered, r"\setcounter{secnumdepth}{0}", "", section.body, ""]
        else:
            gap = [toc_gap] if previous_kind != "back-matter" else []
            parts += [unnumbered[0], *gap, unnumbered[1], "", section.body, ""]
        previous_kind = section.kind
    return "\n\n".join(parts) + "\n"


def build_epub_source() -> str:
    """Provide a native Pandoc title page with a parsed image and plain book text."""
    lines = ["---", f'title: "![](assets/applied-ml-mark.png) {METADATA["title"]}"', "---", ""]
    for section in iter_book_sections():
        lines += [f"# {section.label(' —')}", "", section.body, ""]
    return "\n".join(lines)


def convert_book_mark_to_pdf() -> None:
    """Convert the SVG book mark for inclusion in the PDF edition."""
    converter = shutil.which("rsvg-convert")
    if converter is None:
        raise RuntimeError("rsvg-convert is required to prepare the vector book mark for PDF.")
    output = DIST_DIR / "assets" / "applied-ml-mark.pdf"
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [converter, "--format=pdf", "--output", str(output), str(ROOT / "assets" / "applied-ml-mark.svg")],
        cwd=ROOT, check=True,
    )


def build_homepage_metadata() -> str:
    """Generate homepage metadata from the publication records."""
    fields = (
        ("citation_title", METADATA["title"]),
        ("citation_author", METADATA["author"]),
        ("citation_publication_date", METADATA["date_released"].replace("-", "/")),
    )
    tags = [f'<meta name="{name}" content="{html.escape(value)}" />' for name, value in fields]
    tags.append(f'<link rel="canonical" href="{html.escape(METADATA["url"])}" />')
    return "\n".join(tags) + "\n"


def run_pandoc(source: str, output: Path, *, edition: str, page_title: str | None = None,
               homepage: bool = False) -> None:
    pandoc = shutil.which("pandoc")
    if pandoc is None:
        raise RuntimeError("Pandoc is required. Install Pandoc before building.")
    with tempfile.TemporaryDirectory(prefix="book-") as temporary_directory:
        temporary = Path(temporary_directory)
        (temporary / "book.md").write_text(source, encoding="utf-8")
        extra = []
        if edition == "html":
            extra += ["--metadata=title:", f"--metadata=pagetitle:{page_title or METADATA['title']}"]
        if homepage:
            (temporary / "homepage-metadata.html").write_text(build_homepage_metadata(), encoding="utf-8")
            extra.append(f"--include-in-header={temporary / 'homepage-metadata.html'}")
        subprocess.run(
            [pandoc, f"--defaults={ROOT / 'defaults' / f'{edition}.yaml'}",
             f"--metadata-file={ROOT / 'metadata.json'}", *extra,
             "--output", str(output), str(temporary / "book.md")],
            cwd=ROOT, check=True,
        )


def build_html_navigation(previous: str | None, following: str | None, *,
                          on_contents: bool = False) -> str:
    """Render consistent navigation with inaccessible endpoints disabled."""
    def link(label: str, destination: str | None) -> str:
        if destination is None:
            return f'<span class="disabled" aria-disabled="true">{label}</span>'
        return f'<a href="{destination}">{label}</a>'

    return (
        '<nav class="book-navigation" aria-label="Book navigation">'
        + link("Previous", previous)
        + link("Contents", None if on_contents else "index.html")
        + link("Next", following)
        + "</nav>"
    )


def build_html() -> None:
    """Create a navigable HTML site, one document per book section."""
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(DIST_DIR / "assets", ignore_errors=True)
    shutil.copytree(src=ROOT / "assets", dst=DIST_DIR / "assets")

    sections = list(iter_book_sections())
    contents = '<ul class="book-contents">' + "\n".join(
        f'<li class="{section.kind}"><a href="{section.html_filename}">'
        f"{html.escape(section.label())}</a></li>"
        for section in sections
    ) + "</ul>"
    landing = (
        '<div class="book-landing-title">\n'
        '<p class="book-cover-mark"><img src="assets/applied-ml-mark.svg" alt="" width="265"></p>\n'
        f"<h1>{html.escape(METADATA['title'])}</h1>\n"
        f"<p class=\"book-author\">{html.escape(METADATA['author'])}</p>\n"
        "</div>\n\n## Contents\n\n"
        f"{contents}\n\n"
        f"{build_html_navigation(None, sections[0].html_filename, on_contents=True)}\n"
    )
    run_pandoc(landing, DIST_DIR / "index.html", edition="html", homepage=True)

    filenames = ["index.html", *(section.html_filename for section in sections), None]
    for index, section in enumerate(sections, start=1):
        title = section.label()
        navigation = build_html_navigation(filenames[index - 1], filenames[index + 1])
        run_pandoc(
            f"# {title}\n\n{section.body}\n\n{navigation}\n",
            DIST_DIR / section.html_filename, edition="html",
            page_title=f"{title} – {METADATA['title']}",
        )
    print(f"HTML edition written to {DIST_DIR} ({len(sections) + 1} pages)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--format", choices=("pdf", "epub", "html", "all"), default="all",
                        help="Which publication format to build.")
    selected = parser.parse_args().format
    if selected in ("pdf", "all"):
        convert_book_mark_to_pdf()
        run_pandoc(build_pdf_source(), DIST_DIR / f"{BOOK}.pdf", edition="pdf")
    if selected in ("epub", "all"):
        run_pandoc(build_epub_source(), DIST_DIR / f"{BOOK}.epub", edition="epub")
    if selected in ("html", "all"):
        build_html()
    print(f"Publication files written to {DIST_DIR}")


if __name__ == "__main__":
    main()
