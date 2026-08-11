from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response


class CataloguePageNumberPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100

    def get_paginated_response_schema(self, schema):
        return {
            "type": "object",
            "required": ["status", "data"],
            "properties": {
                "status": {"type": "string", "example": "success"},
                "data": {
                    "type": "object",
                    "required": [
                        "count",
                        "next",
                        "previous",
                        "results",
                    ],
                    "properties": {
                        "count": {"type": "integer", "example": 123},
                        "next": {
                            "type": "string",
                            "nullable": True,
                            "format": "uri",
                        },
                        "previous": {
                            "type": "string",
                            "nullable": True,
                            "format": "uri",
                        },
                        "results": schema,
                    },
                },
            },
        }

    def get_paginated_response(self, data):
        return Response(
            {
                "status": "success",
                "data": {
                    "count": self.page.paginator.count,
                    "next": self.get_next_link(),
                    "previous": self.get_previous_link(),
                    "results": data,
                },
            }
        )
