import csv
import io

from app.providers.base import DirectoryPerson


REQUIRED = {"email"}


class CsvDirectoryProvider:
    """CSV adapter — works for any HR/directory export without vendor lock-in."""

    name = "csv"

    FIELD_MAP = {
        "email": "email",
        "mail": "email",
        "firstname": "first_name",
        "first_name": "first_name",
        "first": "first_name",
        "lastname": "last_name",
        "last_name": "last_name",
        "last": "last_name",
        "jobtitle": "job_title",
        "job_title": "job_title",
        "title": "job_title",
        "department": "department",
        "dept": "department",
        "phone": "phone",
        "mobile": "mobile",
        "cellphone": "mobile",
        "linkedin": "linkedin_url",
        "linkedin_url": "linkedin_url",
        "x": "x_url",
        "twitter": "x_url",
        "x_url": "x_url",
        "photo": "photo_url",
        "photo_url": "photo_url",
    }

    def import_people(self, raw: bytes) -> list[DirectoryPerson]:
        text = raw.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise ValueError("CSV has no header row")

        normalized_headers = {
            self._norm(h): h for h in reader.fieldnames if h is not None
        }
        mapped = {}
        for header_key, original in normalized_headers.items():
            target = self.FIELD_MAP.get(header_key)
            if target:
                mapped[target] = original

        if "email" not in mapped:
            raise ValueError("CSV must include an email column")

        people: list[DirectoryPerson] = []
        for row in reader:
            email = (row.get(mapped["email"]) or "").strip()
            if not email:
                continue
            kwargs = {"email": email}
            for field, col in mapped.items():
                if field == "email":
                    continue
                kwargs[field] = (row.get(col) or "").strip()
            people.append(DirectoryPerson(**kwargs))
        return people

    @staticmethod
    def _norm(value: str) -> str:
        return value.strip().lower().replace(" ", "_").replace("-", "_")
