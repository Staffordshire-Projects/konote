"""Run scheduled work for every agency on the server.

Each agency on a shared server keeps its data in a PostgreSQL schema of its
own. A command started by a timer begins in the main one ("public") and sees
nothing of the others, so a task for the whole server must visit each in turn.
"""
import logging
from contextlib import nullcontext

from django.db import connection

logger = logging.getLogger(__name__)


def every_schema():
    """Schemas with an agency's data, the main one first.

    Agencies that are turned off are included: an approved deletion must
    still happen. A server with one agency, or SQLite, has only the main one.
    """
    if not hasattr(connection, "set_schema"):
        return ["public"]
    from django_tenants.utils import schema_exists

    from apps.tenants.models import Agency

    names = Agency.objects.order_by("pk").values_list("schema_name", flat=True)
    return ["public", *(n for n in names if n != "public" and schema_exists(n))]


def schemas_to_run():
    """The schemas a command covers: every one, unless it was started for one.

    ``manage.py tenant_command <command> --schema=<name>`` starts it for one.
    """
    current = getattr(connection, "schema_name", None) or "public"
    return every_schema() if current == "public" else [current]


def in_schema(name):
    """Context manager: work on one agency's data."""
    if not hasattr(connection, "set_schema"):
        return nullcontext()
    from django_tenants.utils import schema_context

    return schema_context(name)


def run_for_each(work):
    """Call ``work()`` once in every schema this command covers.

    One agency's failure does not stop the others. Returns the names of the
    schemas that failed, for the command to report.
    """
    failed = []
    for name in schemas_to_run():
        try:
            with in_schema(name):
                work()
        except Exception:
            logger.exception("Scheduled task failed for agency schema %s", name)
            failed.append(name)
    return failed
