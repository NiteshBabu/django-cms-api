from rest_framework.response import Response
from rest_framework.views import APIView


class OpenAPISchemaView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        return Response(
            {
                "openapi": "3.0.3",
                "info": {"title": "CMS API", "version": "single"},
                "paths": {
                    "/api/delivery/entries/": {
                        "get": {
                            "summary": "List published content entries",
                            "parameters": [
                                {
                                    "name": "organization",
                                    "in": "query",
                                    "required": True,
                                    "schema": {"type": "integer"},
                                }
                            ],
                            "responses": {
                                "200": {"description": "Published entries only"}
                            },
                        }
                    },
                    "/api/management/entries/": {
                        "get": {
                            "summary": "List organization-scoped content entries",
                            "security": [{"bearerAuth": []}],
                            "parameters": [
                                {
                                    "name": "organization",
                                    "in": "query",
                                    "required": True,
                                    "schema": {"type": "integer"},
                                },
                                {
                                    "name": "page",
                                    "in": "query",
                                    "schema": {"type": "integer"},
                                },
                            ],
                            "responses": {
                                "200": {"description": "Paginated entries"},
                                "401": {"description": "Authentication required"},
                            },
                        }
                    },
                    "/api/management/organizations/": {
                        "get": {"summary": "List organizations"},
                        "post": {"summary": "Create organization"},
                    },
                    "/api/management/organizations/{id}/memberships/": {
                        "get": {"summary": "List memberships"},
                        "post": {"summary": "Create membership"},
                    },
                },
                "components": {
                    "securitySchemes": {
                        "bearerAuth": {
                            "type": "http",
                            "scheme": "bearer",
                            "bearerFormat": "JWT",
                        }
                    },
                    "schemas": {
                        "ErrorResponse": {
                            "type": "object",
                            "properties": {
                                "errors": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "code": {"type": "string"},
                                            "detail": {"type": "string"},
                                            "attr": {
                                                "type": "string",
                                                "nullable": True,
                                            },
                                        },
                                    },
                                }
                            },
                        }
                    },
                },
            }
        )
