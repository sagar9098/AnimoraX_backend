import json
import math

from rest_framework.exceptions import ParseError
from rest_framework.parsers import JSONParser


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate object field")
        result[key] = value
    return result


class StrictJSONParser(JSONParser):
    def parse(self, stream, media_type=None, parser_context=None):
        def invalid_constant(value):
            raise ValueError("Non-finite number")

        def finite_float(value):
            number = float(value)
            if not math.isfinite(number):
                raise ValueError("Non-finite number")
            return number

        try:
            value = json.load(
                stream,
                object_pairs_hook=unique_object,
                parse_constant=invalid_constant,
                parse_float=finite_float,
            )
            self.check_depth(value)
            return value
        except (ValueError, UnicodeError, RecursionError) as error:
            raise ParseError(
                "Malformed JSON, duplicate fields, or excessive nesting."
            ) from error

    def check_depth(self, value, depth=0):
        if depth > 32:
            raise ValueError("Excessive nesting")
        if isinstance(value, dict):
            if len(value) > 2000:
                raise ValueError("Too many fields")
            for item in value.values():
                self.check_depth(item, depth + 1)
        elif isinstance(value, list):
            if len(value) > 2000:
                raise ValueError("Too many items")
            for item in value:
                self.check_depth(item, depth + 1)
