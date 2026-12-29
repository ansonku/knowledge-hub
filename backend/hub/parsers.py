"""What the API accepts as JSON: an object of text that can be stored and sent back.

Anything else is turned away here with a 400, so that no view has to expect it."""
import json

from rest_framework import parsers
from rest_framework.exceptions import ParseError


class JSONParser(parsers.JSONParser):
    def parse(self, stream, media_type=None, parser_context=None):
        try:
            data = super().parse(stream, media_type, parser_context)
            # "\ud800" is valid JSON but half a character: neither the database nor an answer can hold it.
            json.dumps(data, ensure_ascii=False).encode()
        except (UnicodeEncodeError, RecursionError):
            raise ParseError("內容含有無法處理的文字或格式。") from None
        if not isinstance(data, dict):
            raise ParseError("內容必須是 JSON 物件。")
        return data
