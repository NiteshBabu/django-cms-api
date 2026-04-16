from content.models import AuditLog


def log_event(
    *,
    actor,
    organization,
    action,
    resource_type,
    resource_id,
    metadata=None,
):
    AuditLog.objects.create(
        actor=actor,
        organization=organization,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        metadata=metadata or {},
    )
