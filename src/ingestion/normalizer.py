"""Convert article HTML to Markdown without changing code or link targets."""

import html
import re
from typing import Any, Dict, Optional
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

import yaml
from bs4 import BeautifulSoup, Comment, NavigableString, Tag


class HtmlNormalizer:
    """Keep article structure and explicit anchors while removing page chrome."""

    def __init__(self, base_page_url: str = "https://support.optisigns.com") -> None:
        self.base_page_url = base_page_url.rstrip("/")

    @staticmethod
    def article_slug(article: Dict[str, Any]) -> str:
        title = str(article.get("title") or "Untitled")
        return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:100] or "untitled"

    @classmethod
    def article_filename(cls, article: Dict[str, Any]) -> str:
        article_id = str(article.get("id", ""))
        if not re.fullmatch(r"[0-9]+", article_id):
            raise ValueError("A numeric article ID is required for a Markdown filename.")
        return f"article-{article_id}-{cls.article_slug(article)}.md"

    def normalize(self, article: Dict[str, Any]) -> str:
        title = str(article.get("title") or "Untitled").strip() or "Untitled"
        source_url = str(article.get("html_url") or "")
        metadata = {
            "id": article.get("id"), "title": title, "source_url": source_url,
            "updated_at": article.get("updated_at") or "",
            "slug": article.get("slug") or self.article_slug(article),
        }
        body = self.html_to_markdown(article.get("body") or "", source_url)
        header = yaml.safe_dump(metadata, sort_keys=False, allow_unicode=True).strip()
        return f"---\n{header}\n---\n\n# {title}\n\nArticle URL: {source_url}\n\n{body}\n"

    def html_to_markdown(
        self, html_content: str, article_url: Optional[str] = None
    ) -> str:
        if not html_content.strip():
            return ""
        soup = BeautifulSoup(html_content, "html.parser")
        for element in soup.select(
            "script, style, nav, footer, aside, .advertisement, .ads, .breadcrumbs"
        ):
            element.decompose()
        base_url = article_url or self.base_page_url + "/"
        # Shield whole code blocks before whitespace cleanup; restore unchanged.
        protected: Dict[str, str] = {}
        for pre in list(soup.find_all("pre")):
            key = f"DOCSTREAM_CODE_{uuid4().hex}"
            protected[key] = self._anchor(pre) + self._code_block(pre)
            pre.replace_with(NavigableString("\n\n" + key + "\n\n"))
        markdown = self._parse_node(soup, base_url)
        markdown = re.sub(r"\n{3,}", "\n\n", markdown).strip()
        for key, block in protected.items():
            pattern = r"(?m)^([ \t]*(?:[-*+] |\d+\. )?)" + re.escape(key) + r"[ \t]*$"

            def restore(match: re.Match) -> str:
                prefix = match.group(1)
                return prefix + block.replace("\n", "\n" + " " * len(prefix))

            markdown = re.sub(pattern, restore, markdown)
            markdown = markdown.replace(key, block)
        return markdown

    @staticmethod
    def _anchor(node: Tag) -> str:
        anchor_id = node.get("id") or (node.get("name") if node.name == "a" else None)
        if not anchor_id:
            return ""
        return f'<a id="{html.escape(str(anchor_id), quote=True)}"></a>\n'

    @staticmethod
    def _code_block(pre: Tag) -> str:
        code = pre.find("code")
        text = (code if code is not None else pre).get_text()
        language = ""
        if code is not None:
            for class_name in code.get("class", []):
                if re.fullmatch(r"language-[a-zA-Z0-9_+-]+", class_name):
                    language = class_name[len("language-"):]
                    break
        longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
        fence = "`" * max(3, longest + 1)
        end = "" if text.endswith("\n") else "\n"
        return f"{fence}{language}\n{text}{end}{fence}"

    @staticmethod
    def _link_url(value: str, base_url: str) -> str:
        value = value.strip()
        if not value:
            return ""
        if value.startswith("#"):
            return value
        resolved = urljoin(base_url, value)
        if urlsplit(resolved).scheme.lower() not in ("https", "http", "mailto", "tel"):
            return ""
        return resolved.replace(" ", "%20").replace("(", "%28").replace(")", "%29")

    def _parse_node(self, node: Any, base_url: str) -> str:
        if isinstance(node, Comment):
            return ""
        if isinstance(node, NavigableString):
            return str(node)
        if not isinstance(node, Tag):
            return ""
        name = node.name.lower()
        anchor = self._anchor(node)
        if name == "table":
            return "\n\n" + anchor + self._parse_table(node, base_url) + "\n\n"
        if name in ("ul", "ol"):
            lines = []
            try:
                start = int(node.get("start", 1))
            except (ValueError, TypeError):
                start = 1
            for index, item in enumerate(node.find_all("li", recursive=False), start):
                content = "".join(self._parse_node(c, base_url) for c in item.children)
                marker = f"{index}. " if name == "ol" else "- "
                item_lines = (self._anchor(item) + content).strip().splitlines()
                if item_lines:
                    lines.append(marker + item_lines[0])
                    lines.extend(" " * len(marker) + line if line else "" for line in item_lines[1:])
            return "\n\n" + anchor + "\n".join(lines) + "\n\n"
        if name == "code":
            text = node.get_text()
            longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
            fence = "`" * max(1, longest + 1)
            padding = " " if text.startswith("`") or text.endswith("`") else ""
            return anchor + f"{fence}{padding}{text}{padding}{fence}"
        content = "".join(self._parse_node(child, base_url) for child in node.children)
        if re.fullmatch(r"h[1-6]", name):
            return f"\n\n{anchor}{'#' * int(name[1])} {content.strip()}\n\n"
        if name in ("p", "div", "section", "article"):
            return f"\n\n{anchor}{content.strip()}\n\n" if content.strip() or anchor else ""
        if name == "br":
            return "\n"
        if name == "hr":
            return "\n\n---\n\n"
        if name == "blockquote":
            return "\n\n" + anchor + "\n".join(
                "> " + line if line else ">" for line in content.strip().splitlines()
            ) + "\n\n"
        if name in ("strong", "b", "em", "i"):
            marker = "**" if name in ("strong", "b") else "*"
            stripped = content.strip()
            if not stripped:
                return content
            leading = content[:len(content) - len(content.lstrip())]
            trailing = content[len(content.rstrip()):]
            return anchor + leading + marker + stripped + marker + trailing
        if name == "a":
            href = self._link_url(str(node.get("href") or ""), base_url)
            return anchor + f"[{content.strip() or href}]({href})" if href else anchor + content
        if name == "img":
            src = self._link_url(str(node.get("src") or ""), base_url)
            alt = str(node.get("alt") or "image").replace("[", r"\[").replace("]", r"\]")
            return anchor + f"![{alt}]({src})" if src else anchor
        if name == "iframe":
            src = self._link_url(str(node.get("src") or ""), base_url)
            return anchor + f"[Embedded media]({src})" if src else anchor
        return anchor + content

    def _parse_table(self, table: Tag, base_url: str) -> str:
        rows = []
        for tr in table.find_all("tr"):
            if tr.find_parent("table") is not table:
                continue
            row = []
            for cell in tr.find_all(["td", "th"], recursive=False):
                value = "".join(self._parse_node(c, base_url) for c in cell.children)
                row.append(value.replace("\n", " ").replace("|", r"\|").strip())
            if row:
                rows.append(row)
        if not rows:
            return ""
        width = max(map(len, rows))
        padded = [row + [""] * (width - len(row)) for row in rows]
        padded.insert(1, ["---"] * width)
        return "\n".join("| " + " | ".join(row) + " |" for row in padded)
