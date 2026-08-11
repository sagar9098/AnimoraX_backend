import json

from django.core.serializers.json import DjangoJSONEncoder
from django.db import IntegrityError, transaction

from ..models import CatalogueAuditEvent


class CatalogueMutationConflict(Exception):
    pass


def _json_safe(value):
    return json.loads(json.dumps(value, cls=DjangoJSONEncoder))


def catalogue_snapshot(instance):
    snapshot = {}
    for field in instance._meta.concrete_fields:
        if field.name in {"created_at", "updated_at"}:
            continue
        snapshot[field.name] = _json_safe(getattr(instance, field.attname))
    return snapshot


def _changes_between(before, after):
    return {
        field_name: {
            "before": before.get(field_name),
            "after": after.get(field_name),
        }
        for field_name in before.keys() | after.keys()
        if before.get(field_name) != after.get(field_name)
    }


def _record_event(
    *,
    instance,
    actor,
    requested_ip,
    action,
    changes,
    entity_id=None,
    entity_label=None,
):
    return CatalogueAuditEvent.objects.create(
        actor=actor if actor and actor.is_authenticated else None,
        action=action,
        entity_type=instance._meta.model_name,
        entity_id=entity_id or instance.pk,
        entity_label=entity_label or str(instance),
        changes=changes,
        requested_ip=requested_ip,
    )


def create_catalogue_record(*, serializer, actor, requested_ip):
    try:
        with transaction.atomic():
            instance = serializer.save()
            _record_event(
                instance=instance,
                actor=actor,
                requested_ip=requested_ip,
                action=CatalogueAuditEvent.Action.CREATE,
                changes={"after": catalogue_snapshot(instance)},
            )
            return instance
    except IntegrityError as error:
        raise CatalogueMutationConflict from error


def update_catalogue_record(*, serializer, actor, requested_ip):
    try:
        with transaction.atomic():
            instance_model = serializer.instance.__class__
            serializer.instance = instance_model.objects.select_for_update().get(
                pk=serializer.instance.pk
            )
            before = catalogue_snapshot(serializer.instance)
            instance = serializer.save()
            after = catalogue_snapshot(instance)
            _record_event(
                instance=instance,
                actor=actor,
                requested_ip=requested_ip,
                action=CatalogueAuditEvent.Action.UPDATE,
                changes=_changes_between(before, after),
            )
            return instance
    except IntegrityError as error:
        raise CatalogueMutationConflict from error


def remove_catalogue_record(*, instance, actor, requested_ip):
    try:
        with transaction.atomic():
            instance = instance.__class__.objects.select_for_update().get(
                pk=instance.pk
            )
            before = catalogue_snapshot(instance)
            entity_id = instance.pk
            entity_label = str(instance)
            if hasattr(instance, "is_active"):
                instance.is_active = False
                instance.save(update_fields=("is_active", "updated_at"))
                action = CatalogueAuditEvent.Action.DEACTIVATE
                changes = _changes_between(
                    before,
                    catalogue_snapshot(instance),
                )
            else:
                instance.delete()
                action = CatalogueAuditEvent.Action.DELETE
                changes = {"before": before}

            _record_event(
                instance=instance,
                actor=actor,
                requested_ip=requested_ip,
                action=action,
                changes=changes,
                entity_id=entity_id,
                entity_label=entity_label,
            )
    except IntegrityError as error:
        raise CatalogueMutationConflict from error
