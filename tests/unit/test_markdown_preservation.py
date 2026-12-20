"""Regression examples for code, links, anchors, lists and filenames."""

import unittest

from src.ingestion.normalizer import HtmlNormalizer


class TestMarkdownPreservation(unittest.TestCase):
    def setUp(self) -> None:
        self.normalizer = HtmlNormalizer()
        self.url = "https://support.optisigns.com/hc/en-us/articles/123-Guide"

    def test_code_whitespace_and_embedded_fence_are_preserved(self) -> None:
        code = "    first = 1  \n\n\n    second = '```'\n\n"
        output = self.normalizer.html_to_markdown(
            '<p>Before</p><pre><code class="language-python">' + code + "</code></pre><p>After</p>"
        )
        self.assertIn("````python\n" + code + "````", output)
        self.assertNotIn("DOCSTREAM_CODE_", output)

    def test_relative_links_use_article_url_and_keep_fragments(self) -> None:
        output = self.normalizer.html_to_markdown(
            '<a href="../999-Other#section">Other</a>'
            '<a href="//cdn.example.com/a.png">CDN</a>'
            '<a href="/hc/en-us/articles/10">Root</a>'
            '<a href="#CustomAnchor">Jump</a>', self.url,
        )
        self.assertIn("(https://support.optisigns.com/hc/en-us/999-Other#section)", output)
        self.assertIn("(https://cdn.example.com/a.png)", output)
        self.assertIn("(https://support.optisigns.com/hc/en-us/articles/10)", output)
        self.assertIn("(#CustomAnchor)", output)

    def test_code_inside_list_keeps_markdown_continuation_indentation(self) -> None:
        output = self.normalizer.html_to_markdown(
            '<ul><li>Example<pre><code>  first\n\n\n  second\n</code></pre></li></ul>'
        )
        self.assertIn("- Example", output)
        self.assertIn("  ```\n    first\n  \n  \n    second\n  ```", output)

    def test_explicit_anchors_survive_without_empty_markdown_links(self) -> None:
        output = self.normalizer.html_to_markdown(
            '<a href="#CustomAnchor">Jump</a><a name="CustomAnchor"></a>'
            '<h2 id="HeadingID">Title</h2><a href=""></a><a></a>'
        )
        self.assertIn('<a id="CustomAnchor"></a>', output)
        self.assertIn('<a id="HeadingID"></a>\n## Title', output)
        self.assertNotIn("[]()", output)

    def test_nested_lists_and_table_pipe(self) -> None:
        output = self.normalizer.html_to_markdown(
            '<ol start="3"><li>Parent<ul><li>Child</li></ul></li><li>Next</li></ol>'
            '<table><tr><th>A</th><th>B</th></tr><tr><td>x|y</td><td>z</td></tr></table>'
        )
        self.assertIn("3. Parent", output)
        self.assertIn("   - Child", output)
        self.assertIn("4. Next", output)
        self.assertIn(r"x\|y", output)

    def test_title_collisions_empty_title_and_path_like_slug(self) -> None:
        first = {"id": 1, "title": "Same", "slug": "../../escape"}
        second = {"id": 2, "title": "Same"}
        self.assertEqual(self.normalizer.article_filename(first), "article-1-same.md")
        self.assertNotEqual(self.normalizer.article_filename(first), self.normalizer.article_filename(second))
        self.assertEqual(self.normalizer.article_filename({"id": 3, "title": ""}), "article-3-untitled.md")
        with self.assertRaises(ValueError):
            self.normalizer.article_filename({"id": "../bad"})

    def test_article_url_and_useful_embedded_media(self) -> None:
        output = self.normalizer.normalize({
            "id": 1, "title": "Video", "html_url": self.url,
            "body": '<nav>menu</nav><div class="advertisement">ads</div>'
                    '<p><strong>Useful </strong>text</p>'
                    '<iframe src="https://www.youtube.com/embed/test"></iframe>',
        })
        self.assertIn("Article URL: " + self.url, output)
        self.assertIn("**Useful** text", output)
        self.assertIn("[Embedded media](https://www.youtube.com/embed/test)", output)
        self.assertNotIn("menu", output)
        self.assertNotIn("ads", output)

    def test_link_without_href_keeps_text_and_image_uses_article_base(self) -> None:
        output = self.normalizer.html_to_markdown(
            '<p><a>plain</a><img src="../image.png" alt="sample"></p>', self.url
        )
        self.assertIn("plain", output)
        self.assertIn("![sample](https://support.optisigns.com/hc/en-us/image.png)", output)
