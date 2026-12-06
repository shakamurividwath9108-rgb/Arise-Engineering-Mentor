import csv
import datetime as dt
import importlib.util
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).with_name("hackathon_reminders.py")
SPEC = importlib.util.spec_from_file_location("hackathon_reminders", MODULE_PATH)
reminders = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(reminders)


class ReminderTests(unittest.TestCase):
    def event(self, name, deadline):
        return {field: "" for field in reminders.FIELDS} | {
            "name": name,
            "platform": "official source",
            "registration_deadline": deadline,
            "status": "found",
        }

    def test_only_requested_reminder_windows_are_reported(self):
        events = [
            self.event("two days", "2027-01-03"),
            self.event("seven days", "2027-01-08"),
            self.event("fourteen days", "2027-01-15"),
            self.event("other day", "2027-01-04"),
        ]
        result = reminders.due_reminders(events, dt.date(2027, 1, 1))
        self.assertEqual([(event["name"], days) for event, days in result], [
            ("two days", 2),
            ("seven days", 7),
            ("fourteen days", 14),
        ])

    def test_calendar_has_three_alarms_for_each_valid_deadline(self):
        event = self.event("Demo Day", "2027-01-15")
        calendar = reminders.make_calendar(
            [event], dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc)
        )
        self.assertEqual(calendar.count("BEGIN:VALARM"), 3)
        self.assertIn("DTSTART;VALUE=DATE:20270115", calendar)
        self.assertIn("TRIGGER:-P14D", calendar)
        self.assertIn("TRIGGER:-P7D", calendar)
        self.assertIn("TRIGGER:-P2D", calendar)

    def test_csv_export_escapes_spreadsheet_formulas(self):
        event = self.event("=IMPORTXML()", "2027-01-15")
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            reminders.write_outputs(
                [event], output, dt.date(2027, 1, 1)
            )
            with (output / "hackathons.csv").open(newline="", encoding="utf-8") as handle:
                row = next(csv.DictReader(handle))
            self.assertEqual(row["name"], "'=IMPORTXML()")


if __name__ == "__main__":
    unittest.main()
