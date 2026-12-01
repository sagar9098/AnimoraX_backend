"""Project serializer boundary: reject unknown input and unbounded scalar values."""

import math
from collections.abc import Mapping

from django.db import models
from rest_framework import serializers as drf
from rest_framework.serializers import *  # noqa: F403


class StrictInput:
    def to_internal_value(self, data):
        if isinstance(data, Mapping):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise drf.ValidationError(
                    {str(key): "Unknown field." for key in sorted(unknown, key=str)}
                )
        return super().to_internal_value(data)


class CharField(drf.CharField):
    def __init__(self, **kwargs):
        kwargs.setdefault("max_length", 200000)
        super().__init__(**kwargs)


class FloatField(drf.FloatField):
    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if not math.isfinite(value):
            raise drf.ValidationError("Enter a finite number.")
        return value


class Serializer(StrictInput, drf.Serializer):
    pass


class ModelSerializer(StrictInput, drf.ModelSerializer):
    serializer_field_mapping = {
        **drf.ModelSerializer.serializer_field_mapping,
        models.CharField: CharField,
        models.TextField: CharField,
        models.FloatField: FloatField,
    }
