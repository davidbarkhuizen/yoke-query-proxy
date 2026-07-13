from lxml import html
from markdownify import markdownify as md


async def extract_brave_ai_response_from_html(html_str: str) -> str:

    markdown_sections: list[str] = list()

    parser = html.HTMLParser(remove_comments=True)
    tree = html.fromstring(html_str, parser=parser)
    for message_node in tree.xpath(
        "//div[contains(@class, 'message') and contains(@class, 'assistant') and contains(@class, 'llm-output')]"
    ):
        for element in message_node.iter():
            for attr in ["id", "class", "style", "aria-hidden"]:
                if attr in element.attrib:
                    del element.attrib[attr]

        for button in message_node.xpath("//button"):
            button.drop_tree()

        for span in message_node.xpath("//span[not(node())]"):
            parent = span.getparent()
            if parent is not None:
                parent.remove(span)

        message_html: str = html.tostring(message_node, encoding="unicode")
        message_markdown = md(message_html, heading_style="atx")

        markdown_sections.append(message_markdown)

    return "\n\n".join(markdown_sections)
