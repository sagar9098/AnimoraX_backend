from django.conf import settings
from django.db.backends.mysql.operations import DatabaseOperations as MySQLOperations


class DatabaseOperations(MySQLOperations):
    def _convert_sql_to_tz(self, sql, params, tzname):
        if tzname and settings.USE_TZ and self.connection.timezone_name != tzname:
            source = self.connection.timezone_name
            target = self._prepare_tzname_delta(tzname)
            return f"CONVERT_TZ({sql}, %s, %s)", (
                *params,
                "+00:00" if source == "UTC" else source,
                "+00:00" if target == "UTC" else target,
            )
        return sql, params
