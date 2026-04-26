from django.conf import settings
from django.core import signing

PREVIEW_TOKEN_SALT = "content.preview"


def create_preview_token(entry, revision):
    return signing.dumps(
        {
            "organization_id": entry.organization_id,
            "entry_id": entry.id,
            "revision_id": revision.id,
        },
        salt=PREVIEW_TOKEN_SALT,
        compress=True,
    )


def decode_preview_token(token):
    return signing.loads(
        token,
        salt=PREVIEW_TOKEN_SALT,
        max_age=settings.PREVIEW_TOKEN_MAX_AGE,
    )
