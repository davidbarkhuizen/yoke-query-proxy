from lxml import html
from markdownify import markdownify as md


async def parse_brave_ai_html(html_str: str) -> str:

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

        markdown_text = md(message_html, heading_style="ATX")
        print(markdown_text)

    markdown: str = ""
    return markdown
