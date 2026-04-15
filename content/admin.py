from django.contrib import admin

from .models import ContentEntry, ContentType

# Register your models here.
admin.site.register(ContentType)
admin.site.register(ContentEntry)
