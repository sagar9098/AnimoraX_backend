from django.db.backends.mysql.validation import DatabaseValidation as MySQLValidation


class DatabaseValidation(MySQLValidation):
    def check_field_type(self, field, field_type):
        issues = super().check_field_type(field, field_type)
        # Required InnoDB versions permit 3072-byte keys, unlike older MySQL.
        if field.max_length and field.max_length * 4 <= 3072:
            issues = [issue for issue in issues if issue.id != "mysql.W003"]
        return issues
