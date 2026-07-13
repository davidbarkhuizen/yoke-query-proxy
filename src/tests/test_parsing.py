import asyncio
from pathlib import Path

import pytest

from brave.parse import extract_brave_ai_response_from_html
from common.file_utils import read_text_file_async

pytest_plugins = ("pytest_asyncio",)


TEST_DATA_PATH: str = "../test_data/sample_brave_ai.html"


@pytest.mark.asyncio
async def test_parse_brave_ai_html():
    html: str = await read_text_file_async(Path(TEST_DATA_PATH))
    markdown_str: str = await extract_brave_ai_response_from_html(html)
    print(markdown_str)
