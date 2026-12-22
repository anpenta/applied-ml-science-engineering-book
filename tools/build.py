#!/usr/bin/env python3
"""Build the PDF, EPUB, and HTML editions of the book."""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
MANUSCRIPT = ROOT / "manuscript"
DIST_DIR = ROOT / "dist"
BOOK = "science-and-engineering-of-applied-machine-learning"
# Shown when the site is shared. Must match the sentence in README.md.
DESCRIPTION = "An opinionated book about technical decisions in applied machine learning."
METADATA = json.loads((ROOT / "metadata.json").read_text(encoding="utf-8"))

FRONT_MATTER = ["copyright-and-license", "dedication", "acknowledgments", "use-of-ai-tools"]
BACK_MATTER = ["about-the-author", "feedback-and-support"]


class BookSection(NamedTuple):
    kind: str
    heading: str
    body: str
    slug: str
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
        return f"{self.slug}.html"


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


def read_section(kind: str, path: Path, chapter_number: int | None = None) -> BookSection:
    """Read a manuscript file, taking its heading from its level-one title.

    The introduction and conclusion have no title of their own and are named after their file.
    """
    text = path.read_text(encoding="utf-8").strip()
    match = re.match(r"#\s+(.+)\n+", text)
    if match:
        heading, text = match.group(1).strip(), text[match.end():]
    elif kind in ("introduction", "conclusion"):
        heading = path.stem.capitalize()
    else:
        raise ValueError(f"{path.relative_to(ROOT)} is missing its level-one title heading.")
    return BookSection(kind, heading, text, path.stem, chapter_number)


def iter_book_sections() -> Iterator[BookSection]:
    """Yield the complete book in its canonical publication order."""
    for name in FRONT_MATTER:
        yield read_section("front-matter", MANUSCRIPT / "front-matter" / f"{name}.md")
    yield read_section("introduction", MANUSCRIPT / "introduction.md")
    for path in get_chapter_files():
        yield read_section("chapter", path, int(path.name[:2]))
    yield read_section("conclusion", MANUSCRIPT / "conclusion.md")
    for name in BACK_MATTER:
        yield read_section("back-matter", MANUSCRIPT / "back-matter" / f"{name}.md")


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
        chapter = rf"\chapter*{{{heading}}}"
        toc_entry = rf"\addcontentsline{{toc}}{{chapter}}{{{heading}}}"
        toc_gap = r"\addtocontents{toc}{\protect\vspace{\baselineskip}}"
        if section.kind == "front-matter":
            parts += [chapter, toc_entry, "", section.body, r"\clearpage", ""]
        elif section.kind == "introduction":
            parts += [
                r"\mainmatter", r"\setcounter{secnumdepth}{0}", chapter, toc_gap, toc_entry,
                r"\markboth{Introduction}{}", "", section.body, "", r"\setcounter{secnumdepth}{3}", "",
            ]
        elif section.kind == "chapter":
            parts += [rf"\chapter{{{heading}}}", "", section.body, ""]
        elif section.kind == "conclusion":
            parts += [r"\backmatter", chapter, toc_entry, r"\setcounter{secnumdepth}{0}", "", section.body, ""]
        else:
            gap = [toc_gap] if previous_kind != "back-matter" else []
            parts += [chapter, *gap, toc_entry, "", section.body, ""]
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


def build_link_preview(title: str, filename: str = "") -> str:
    """Generate the title, text, and image shown when a page is shared."""
    fields = (
        ("og:type", "book"),
        ("og:title", title),
        ("og:description", DESCRIPTION),
        ("og:url", METADATA["url"] + filename),
        ("og:image", METADATA["url"] + "assets/link-preview.png"),
        ("og:image:width", "1200"),
        ("og:image:height", "630"),
    )
    tags = [f'<meta property="{name}" content="{html.escape(value)}" />' for name, value in fields]
    tags.append('<meta name="twitter:card" content="summary_large_image" />')
    return "\n".join(tags) + "\n"


def run_pandoc(source: str, output: Path, *, edition: str, page_title: str | None = None,
               head: str = "") -> None:
    pandoc = shutil.which("pandoc")
    if pandoc is None:
        raise RuntimeError("Pandoc is required. Install Pandoc before building.")
    extra = []
    if edition == "html":
        extra += ["--metadata=title:", f"--metadata=pagetitle:{page_title or METADATA['title']}"]
    if head:
        extra.append(f"--variable=header-includes:{head}")
    subprocess.run(
        [pandoc, f"--defaults={ROOT / 'defaults' / f'{edition}.yaml'}",
         f"--metadata-file={ROOT / 'metadata.json'}", *extra, "--output", str(output)],
        input=source, text=True, encoding="utf-8", cwd=ROOT, check=True,
    )


def build_html_navigation(previous: str | None, following: str | None,
                          contents: str | None = "index.html") -> str:
    """Render consistent navigation with inaccessible endpoints disabled."""
    def link(label: str, destination: str | None) -> str:
        if destination is None:
            return f'<span class="disabled" aria-disabled="true">{label}</span>'
        return f'<a href="{destination}">{label}</a>'

    return (
        '<nav class="book-navigation" aria-label="Book navigation">'
        + link("Previous", previous)
        + link("Contents", contents)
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
        f"{build_html_navigation(None, sections[0].html_filename, contents=None)}\n"
    )
    run_pandoc(landing, DIST_DIR / "index.html", edition="html",
               head=build_homepage_metadata() + build_link_preview(METADATA["title"]))

    filenames = ["index.html", *(section.html_filename for section in sections), None]
    for index, section in enumerate(sections, start=1):
        title = section.label()
        navigation = build_html_navigation(filenames[index - 1], filenames[index + 1])
        run_pandoc(
            f"# {title}\n\n{section.body}\n\n{navigation}\n",
            DIST_DIR / section.html_filename, edition="html",
            page_title=f"{title} – {METADATA['title']}",
            head=build_link_preview(title, section.html_filename),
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
