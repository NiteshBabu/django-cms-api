from django.contrib import admin

from .models import AuditLog, ContentEntry, ContentType

# Register your models here.
admin.site.register(ContentType)
admin.site.register(ContentEntry)
admin.site.register(AuditLog)
