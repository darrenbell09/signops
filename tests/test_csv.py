import pytest

from app.providers.directory_csv import CsvDirectoryProvider


def test_csv_import_maps_common_headers():
    raw = b"""Email,First Name,Last Name,Title,Department,Phone
alex@acme.example,Alex,Rivera,Head of IT,IT,+1-555-0100
,Skip,Me,Nobody,IT,+1-555-0999
jordan@acme.example,Jordan,Lee,Manager,Marketing,
"""
    people = CsvDirectoryProvider().import_people(raw)
    assert len(people) == 2
    assert people[0].email == "alex@acme.example"
    assert people[0].first_name == "Alex"
    assert people[0].job_title == "Head of IT"
    assert people[1].department == "Marketing"


def test_csv_requires_email_column():
    with pytest.raises(ValueError, match="email"):
        CsvDirectoryProvider().import_people(b"name,title\nAlex,IT\n")
