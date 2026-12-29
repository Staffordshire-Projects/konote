"""Add many people to a group from a pasted list of names."""
from dataclasses import dataclass, field
from datetime import date

from django.db import transaction
from django.utils.translation import gettext as _

from apps.clients.models import ClientFile, ClientProgramEnrolment

from .models import GroupMembership

MAX_LINES = 200
HEADER_WORDS = {
    "name", "names", "first name", "last name", "given name", "surname", "full name",
    "nom", "noms", "prénom", "prenom", "nom de famille", "nom complet",
}


@dataclass
class Row:
    number: int
    first_name: str = ""
    last_name: str = ""
    birth_date: date | None = None
    problem: str = ""
    client: ClientFile | None = None
    status: str = "new"  # new, existing, member, repeated
    key: tuple = field(default=(), repr=False)


def _columns(line):
    for separator in ("\t", ";", ","):
        if separator in line:
            return [part.strip() for part in line.split(separator)]
    return [line.strip()]


def parse_names(text, last_name_first=False):
    """Turn pasted lines into rows. Accepts spreadsheet columns or plain names."""
    rows = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        columns = _columns(line)
        if not rows and columns[0].casefold() in HEADER_WORDS:
            continue
        row = Row(number)
        rows.append(row)

        if len(columns) > 1 and columns[-1][:1].isdigit():
            try:
                row.birth_date = date.fromisoformat(columns.pop())
            except ValueError:
                row.problem = _("The birth date must look like 2014-03-27.")
            else:
                if row.birth_date > date.today():
                    row.problem = _("The birth date is in the future.")
        columns = [" ".join(c.split()) for c in columns if c.strip()]
        if len(columns) == 1:
            # "Maya Chen": the last word is the family name
            words = columns[0].split()
            if last_name_first:
                columns = [words[0], " ".join(words[1:])]
            else:
                columns = [" ".join(words[:-1]), words[-1]]
        if len(columns) != 2 or not all(columns):
            row.first_name = " ".join(columns)
            row.problem = row.problem or _("A first name and a last name are needed.")
            continue
        row.first_name, row.last_name = reversed(columns) if last_name_first else columns
        if max(len(row.first_name), len(row.last_name)) > 255:
            row.problem = _("The name is too long.")
    return rows


def _same_person(row, client):
    if row.birth_date and client.birth_date and str(client.birth_date) != row.birth_date.isoformat():
        return False
    return True


def match_rows(rows, group, accessible_clients):
    """Mark rows for people already on file or already in the group.

    Looks only at people the user can already see, so the list never reveals
    that someone is known to another program. A file held by a confidential
    program is never reused, because joining a group elsewhere would open it
    to that group's staff.
    """
    held_in_confidence = set(ClientProgramEnrolment.objects.filter(
        program__is_confidential=True,
    ).exclude(program=group.program).values_list("client_file_id", flat=True))
    by_name = {}
    for client in accessible_clients:
        if client.pk in held_in_confidence:
            continue
        key = (client.first_name.casefold(), client.last_name.casefold())
        by_name.setdefault(key, []).append(client)
    member_ids = set(GroupMembership.objects.filter(
        group=group, status="active", client_file__isnull=False,
    ).values_list("client_file_id", flat=True))

    seen = set()
    for row in rows:
        if row.problem:
            continue
        name = (row.first_name.casefold(), row.last_name.casefold())
        key = (*name, row.birth_date)
        if key in seen:
            row.status = "repeated"
            continue
        seen.add(key)
        matches = [c for c in by_name.get(name, []) if _same_person(row, c)]
        if len(matches) > 1:
            row.problem = _("More than one person on file has this name. Add this person by hand.")
        elif matches:
            row.client = matches[0]
            row.status = "member" if row.client.pk in member_ids else "existing"
    return rows


@transaction.atomic
def add_rows(rows, group, user):
    """Create files and memberships. Returns (new files, people added)."""
    created = added = 0
    for row in rows:
        if row.problem or row.status in ("member", "repeated"):
            continue
        client = row.client
        if client is None:
            client = ClientFile(status="active", is_demo=user.is_demo)
            client.first_name = row.first_name
            client.last_name = row.last_name
            client.birth_date = row.birth_date
            client.save()
            created += 1
        if not ClientProgramEnrolment.objects.filter(
            client_file=client, program=group.program, status="active",
        ).exists():
            ClientProgramEnrolment.objects.create(
                client_file=client, program=group.program, status="active")
        GroupMembership.objects.create(group=group, client_file=client, role="member")
        added += 1
    return created, added
