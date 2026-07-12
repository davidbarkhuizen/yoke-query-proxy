import asyncio
from pathlib import Path

import pytest

from brave.parse import parse_brave_ai_html
from common.file_utils import read_text_file_async

pytest_plugins = ("pytest_asyncio",)


TEST_DATA_PATH: str = "../test_data/sample_brave_ai.html"


@pytest.mark.asyncio
async def test_parse_brave_ai_html():
    html: str = await read_text_file_async(Path(TEST_DATA_PATH))
    markdown_str: str = await parse_brave_ai_html(html)
    print(markdown_str)
