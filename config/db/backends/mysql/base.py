"""MySQL 8.0.16+ with database-enforced conditional unique constraints.

MySQL has no partial indexes. A unique functional key of CASE WHEN predicate
THEN value ELSE NULL END preserves the application's partial uniqueness rules:
matching rows are unique and nonmatching rows contribute NULL keys.
"""

from django.db import NotSupportedError
from django.db.backends.mysql.base import DatabaseWrapper as MySQLDatabaseWrapper
from django.db.backends.mysql.features import DatabaseFeatures as MySQLFeatures
from django.db.backends.mysql.schema import DatabaseSchemaEditor as MySQLSchemaEditor
from django.db.models import BooleanField, Case, ExpressionList, Value, When
from django.db.models.expressions import Col, RawSQL
from django.db.models.indexes import IndexExpression
from django.db.models.sql import Query

from .operations import DatabaseOperations
from .validation import DatabaseValidation


class DatabaseFeatures(MySQLFeatures):
    # Only conditional UNIQUE constraints are emulated. Conditional ordinary
    # indexes are rejected explicitly below rather than silently ignored.
    supports_partial_indexes = True


class DatabaseSchemaEditor(MySQLSchemaEditor):
    def column_sql(self, model, field, include_default=False):
        sql, params = super().column_sql(model, field, include_default)
        # Combination keys contain UUIDs and separators only. ASCII preserves
        # exact uniqueness while keeping the 1000-character key under InnoDB's
        # 3072-byte index limit (utf8mb4 would require 4000 bytes).
        if (
            model._meta.label_lower == "products.productvariant"
            and field.name == "combination_key"
        ):
            sql = sql.replace(
                "varchar(1000)", "varchar(1000) CHARACTER SET ascii COLLATE ascii_bin"
            )
        return sql, params

    def _create_unique_sql(self, model, fields, name=None, condition=None, **kwargs):
        if not condition:
            return super()._create_unique_sql(model, fields, name=name, **kwargs)
        if not self.connection.features.supports_expression_indexes:
            raise NotSupportedError(
                "Conditional uniqueness requires MySQL 8.0.16+ with InnoDB."
            )
        if (
            kwargs.get("deferrable")
            or kwargs.get("include")
            or kwargs.get("opclasses")
            or kwargs.get("nulls_distinct") is not None
        ):
            raise NotSupportedError(
                "Unsupported MySQL conditional unique constraint options."
            )
        expressions = kwargs.pop("expressions", None)
        sources = (
            [
                expression.get_source_expressions()[0]
                for expression in expressions.get_source_expressions()
            ]
            if expressions
            else [Col(model._meta.db_table, field) for field in fields]
        )
        compiler_query = Query(model, alias_cols=False)
        conditional = []
        for source in sources:
            expression = IndexExpression(
                Case(
                    When(
                        RawSQL(condition, (), output_field=BooleanField()), then=source
                    ),
                    default=Value(None),
                    output_field=source.output_field,
                )
            )
            expression.set_wrapper_classes(self.connection)
            conditional.append(expression.resolve_expression(compiler_query))
        return super()._create_unique_sql(
            model, [], name=name, expressions=ExpressionList(*conditional), **kwargs
        )

    def _create_index_sql(self, model, *, condition=None, **kwargs):
        if condition:
            raise NotSupportedError(
                "MySQL conditional nonunique indexes are not supported."
            )
        return super()._create_index_sql(model, condition=condition, **kwargs)


class DatabaseWrapper(MySQLDatabaseWrapper):
    SchemaEditorClass = DatabaseSchemaEditor
    features_class = DatabaseFeatures
    validation_class = DatabaseValidation
    ops_class = DatabaseOperations

    def init_connection_state(self):
        super().init_connection_state()
        if self.mysql_is_mariadb or self.mysql_version < (8, 0, 16):
            raise NotSupportedError(
                "AnimoraX requires MySQL 8.0.16+. "
                "MariaDB is not supported by this backend."
            )
