"""Work out whose files a page showed, so the audit log can say.

A client is recorded when, during one request:
- a view opens their file through ``get_client_or_403``, or
- a page, PDF or email being built reads their name, or
- a view calls ``record_shown`` because it put names in a list or file itself.

AuditMiddleware starts the record and writes it. Outside a request nothing
is recorded. Reading a name while searching is not showing it, so names count
only while a template is being filled in.
"""
from contextlib import contextmanager
from contextvars import ContextVar

from django.template.backends import django as django_backend

_shown = ContextVar("konote_shown_clients", default=None)
_rendering = ContextVar("konote_rendering", default=False)


@contextmanager
def tracking():
    """Collect client IDs for one request. Yields the set being filled."""
    ids = set()
    token = _shown.set(ids)
    try:
        yield ids
    finally:
        _shown.reset(token)


def record_shown(client_ids):
    """Record that these clients were shown to the user."""
    ids = _shown.get()
    if ids is not None:
        ids.update(pk for pk in client_ids if pk)


def name_was_read(client_id):
    """Called by ClientFile when a name is read."""
    if _rendering.get():
        record_shown([client_id])


class _Template(django_backend.Template):
    def render(self, context=None, request=None):
        token = _rendering.set(True)
        try:
            return super().render(context, request)
        finally:
            _rendering.reset(token)


class Templates(django_backend.DjangoTemplates):
    """Django's template engine, noting which client names a page reads."""

    def from_string(self, template_code):
        return _Template(super().from_string(template_code).template, self)

    def get_template(self, template_name):
        return _Template(super().get_template(template_name).template, self)


def format_client_ids(ids):
    """Write IDs as ``,5,23,`` so one can be found with ``,5,`` in any database."""
    return f",{','.join(str(pk) for pk in sorted(ids))}," if ids else ""
