from rest_framework.pagination import PageNumberPagination
from rest_framework.views import exception_handler


class StandardPageNumberPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


def standard_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return None

    response.data = {"errors": _format_errors(response.data)}
    return response


def _format_errors(data, attr=None):
    if isinstance(data, dict):
        errors = []
        for key, value in data.items():
            field = None if key == "detail" else key
            errors.extend(_format_errors(value, field))
        return errors

    if isinstance(data, list):
        errors = []
        for item in data:
            errors.extend(_format_errors(item, attr))
        return errors

    return [
        {
            "code": "error",
            "detail": str(data),
            "attr": attr,
        }
    ]
