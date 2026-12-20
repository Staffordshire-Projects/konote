"""
Management command: lockdown_audit_db

Makes the audit log append-only for the running app.

Recommended setup (AUDIT_APP_DB_PASSWORD is set):
    The command runs as the audit database OWNER (the entrypoint sets
    KONOTE_AUDIT_OWNER_MODE=1 so Django connects with AUDIT_DATABASE_URL).
    It creates the restricted app account (AUDIT_APP_DB_USER, default
    "konote_audit_app") if it doesn't exist, keeps its password in step
    with AUDIT_APP_DB_PASSWORD, and grants it only SELECT + INSERT on
    audit_log. The running app then connects as that account, so it cannot
    change or delete log entries.

Legacy setup (AUDIT_APP_DB_PASSWORD not set):
    The app connects as the owner. Revoking rights from a table owner or a
    superuser does not really limit it, so the command prints a warning
    that the log is not tamper-proof.

Safe to run multiple times (idempotent).

Usage:
    KONOTE_AUDIT_OWNER_MODE=1 python manage.py lockdown_audit_db
"""

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connections
from psycopg.sql import SQL, Identifier, Literal


class Command(BaseCommand):
    help = (
        "Lock down the audit database: the app account may only SELECT and "
        "INSERT on audit_log."
    )

    def handle(self, *args, **options):
        connection = connections["audit"]
        owner = connection.settings_dict["USER"]
        app_user = getattr(settings, "AUDIT_APP_DB_USER", "konote_audit_app")
        app_password = getattr(settings, "AUDIT_APP_DB_PASSWORD", "")

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT EXISTS ("
                "  SELECT FROM information_schema.tables"
                "  WHERE table_schema = 'public' AND table_name = 'audit_log'"
                ")"
            )
            if not cursor.fetchone()[0]:
                self.stdout.write(
                    self.style.WARNING(
                        "audit_log table does not exist yet — skipping lockdown. "
                        "Run migrations first, then re-run this command."
                    )
                )
                return

            if not app_password:
                self._legacy_lockdown(cursor, owner)
                return

            if app_user == owner:
                self.stdout.write(self.style.ERROR(
                    "AUDIT_APP_DB_USER is the same account as the audit database "
                    "owner. Choose a different name so the app account can be "
                    "restricted."
                ))
                return

            role = Identifier(app_user)
            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [app_user])
            if cursor.fetchone():
                cursor.execute(
                    SQL("ALTER ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD {};").format(
                        role, Literal(app_password)
                    )
                )
                self.stdout.write(f"  Updated app account '{app_user}'")
            else:
                cursor.execute(
                    SQL("CREATE ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD {};").format(
                        role, Literal(app_password)
                    )
                )
                self.stdout.write(f"  Created app account '{app_user}'")

            cursor.execute("SELECT current_database()")
            database = cursor.fetchone()[0]
            cursor.execute(SQL("GRANT CONNECT ON DATABASE {} TO {};").format(Identifier(database), role))
            cursor.execute(SQL("GRANT USAGE ON SCHEMA public TO {};").format(role))
            cursor.execute(SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {};").format(role))
            cursor.execute(SQL("GRANT SELECT, INSERT ON audit_log TO {};").format(role))
            # Django's migration table is read at startup checks.
            cursor.execute(SQL("GRANT SELECT ON django_migrations TO {};").format(role))
            cursor.execute(SQL("GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {};").format(role))
            self._grant_reader(cursor)

        self.stdout.write(self.style.SUCCESS(
            f"Audit database locked down. The app account '{app_user}' can only "
            "add and read audit log entries."
        ))

    def _legacy_lockdown(self, cursor, owner):
        role = Identifier(owner)
        cursor.execute(SQL("REVOKE ALL ON audit_log FROM {};").format(role))
        cursor.execute(SQL("GRANT SELECT, INSERT ON audit_log TO {};").format(role))
        cursor.execute(SQL("GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {};").format(role))
        self._grant_reader(cursor)
        self.stdout.write(self.style.WARNING(
            "WARNING: the app connects to the audit database as its owner "
            f"('{owner}'). An owner or superuser can still change or delete "
            "audit entries, so the log is NOT tamper-proof. Set "
            "AUDIT_APP_DB_PASSWORD (see .env.example) to use a restricted "
            "app account."
        ))

    def _grant_reader(self, cursor):
        cursor.execute("SELECT EXISTS (SELECT FROM pg_roles WHERE rolname = 'audit_reader')")
        if cursor.fetchone()[0]:
            cursor.execute("GRANT SELECT ON audit_log TO audit_reader;")
            self.stdout.write("  GRANTED SELECT on audit_log to audit_reader")
            # Older setup scripts gave audit_reader a login with a password
            # written in the repository. It is meant to be a group role only.
            try:
                cursor.execute("ALTER ROLE audit_reader WITH NOLOGIN PASSWORD NULL;")
            except Exception as exc:  # e.g. owner lacks CREATEROLE
                self.stdout.write(self.style.WARNING(
                    f"  Could not turn off login for audit_reader: {exc}"
                ))
