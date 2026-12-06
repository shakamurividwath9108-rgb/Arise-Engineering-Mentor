#!/usr/bin/env python3
"""Export an opted-in Google Sheet/CSV to deadline reminders without scraping event sites."""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

FIELDS = [
    "name",
    "platform",
    "url",
    "dates",
    "registration_deadline",
    "eligibility_year",
    "eligibility_country",
    "team_size",
    "mode",
    "theme",
    "prize",
    "rules_link",
    "judging_criteria",
    "fit_score",
    "status",
    "next_action",
    "date_added",
]
REMINDER_DAYS = (14, 7, 2)
INDIA = ZoneInfo("Asia/Kolkata")


def safe_csv_cell(value: object) -> str:
    text = str(value or "")
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


def load_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [field for field in FIELDS if field not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"CSV is missing required columns: {', '.join(missing)}")
        return [normalize(row) for row in reader if row.get("name", "").strip()]


def load_google_sheet(sheet_id: str, credentials_json: str) -> list[dict[str, str]]:
    try:
        from google.oauth2.service_account import Credentials
        from googleapiclient.discovery import build
    except ImportError as error:
        raise RuntimeError(
            "Google Sheets sync needs automation/requirements.txt installed."
        ) from error

    info = json.loads(credentials_json)
    credentials = Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"]
    )
    service = build("sheets", "v4", credentials=credentials, cache_discovery=False)
    response = (
        service.spreadsheets()
        .values()
        .get(spreadsheetId=sheet_id, range="Tracker!A1:Q")
        .execute()
    )
    values = response.get("values", [])
    if not values:
        return []
    columns = [str(value).strip() for value in values[0]]
    missing = [field for field in FIELDS if field not in columns]
    if missing:
        raise ValueError(f"Google Sheet is missing required columns: {', '.join(missing)}")
    events = []
    for row in values[1:]:
        record = {field: row[columns.index(field)] if columns.index(field) < len(row) else "" for field in FIELDS}
        if record["name"].strip():
            events.append(normalize(record))
    return events


def normalize(row: dict[str, object]) -> dict[str, str]:
    return {field: str(row.get(field, "") or "").strip() for field in FIELDS}


def deadline_date(event: dict[str, str]) -> dt.date | None:
    raw = event["registration_deadline"]
    if not raw:
        return None
    try:
        return dt.date.fromisoformat(raw)
    except ValueError:
        print(f"Skipping invalid deadline for {event['name']!r}: {raw!r}", file=sys.stderr)
        return None


def due_reminders(events: list[dict[str, str]], today: dt.date) -> list[tuple[dict[str, str], int]]:
    due = []
    for event in events:
        deadline = deadline_date(event)
        if deadline is None:
            continue
        days = (deadline - today).days
        if days in REMINDER_DAYS:
            due.append((event, days))
    return due


def ics_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace(",", "\\,").replace(";", "\\;")


def fold_ics_line(line: str) -> str:
    chunks: list[str] = []
    current = ""
    for char in line:
        if len((current + char).encode("utf-8")) > 73:
            chunks.append(current)
            current = " " + char
        else:
            current += char
    chunks.append(current)
    return "\r\n".join(chunks)


def make_calendar(events: list[dict[str, str]], now: dt.datetime) -> str:
    stamp = now.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ARISE//Hackathon reminders//EN",
        "CALSCALE:GREGORIAN",
    ]
    for index, event in enumerate(events):
        deadline = deadline_date(event)
        if deadline is None:
            continue
        date_text = deadline.strftime("%Y%m%d")
        end_date_text = (deadline + dt.timedelta(days=1)).strftime("%Y%m%d")
        description = " · ".join(
            value for value in (event["next_action"], event["url"], event["rules_link"]) if value
        )
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:arise-hackathon-{index}-{date_text}@local",
                f"DTSTAMP:{stamp}",
                f"DTSTART;VALUE=DATE:{date_text}",
                f"DTEND;VALUE=DATE:{end_date_text}",
                f"SUMMARY:{ics_escape('Deadline: ' + event['name'])}",
                f"DESCRIPTION:{ics_escape(description or 'Check the official event rules.')}",
            ]
        )
        for days in REMINDER_DAYS:
            alarm_description = ics_escape(f"{days}-day reminder: {event['name']}")
            lines.extend(
                [
                    "BEGIN:VALARM",
                    "ACTION:DISPLAY",
                    f"DESCRIPTION:{alarm_description}",
                    f"TRIGGER:-P{days}D",
                    "END:VALARM",
                ]
            )
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold_ics_line(line) for line in lines) + "\r\n"


def write_outputs(events: list[dict[str, str]], output_dir: Path, today: dt.date) -> list[tuple[dict[str, str], int]]:
    output_dir.mkdir(parents=True, exist_ok=True)
    with (output_dir / "hackathons.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows({key: safe_csv_cell(value) for key, value in event.items()} for event in events)
    now = dt.datetime.now(tz=INDIA)
    (output_dir / "hackathon-reminders.ics").write_text(
        make_calendar(events, now), encoding="utf-8", newline=""
    )
    reminders = due_reminders(events, today)
    lines = [
        f"# Hackathon deadline review — {today.isoformat()} (Asia/Kolkata)",
        "",
        "Deadlines and eligibility are copied from the manually maintained organizer-linked tracker. Verify each event's current official rules before acting.",
        "",
    ]
    if reminders:
        for event, days in reminders:
            lines.append(
                f"- **{event['name']}** ({event['platform']}) — deadline in {days} day(s); "
                f"status: {event['status'] or 'found'}; next action: {event['next_action'] or 'recheck official rules'}; "
                f"source: {event['url'] or event['rules_link'] or 'UNVERIFIED'}"
            )
    else:
        lines.append("No entries have deadlines exactly 14, 7 or 2 days from today.")
    (output_dir / "reminders.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return reminders


def main() -> int:
    today_value = os.environ.get("ARISE_TODAY")
    today = dt.date.fromisoformat(today_value) if today_value else dt.datetime.now(INDIA).date()
    sheet_id = os.environ.get("GOOGLE_SHEET_ID", "").strip()
    credentials_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if sheet_id and credentials_json:
        events = load_google_sheet(sheet_id, credentials_json)
        source = "private Google Sheet"
    else:
        csv_path = Path(os.environ.get("HACKATHON_CSV", "automation/hackathons.example.csv"))
        events = load_csv(csv_path)
        source = f"CSV template/input ({csv_path})"
        if sheet_id or credentials_json:
            print(
                "Google Sheet sync skipped: set both GOOGLE_SHEET_ID and "
                "GOOGLE_SERVICE_ACCOUNT_JSON; using the CSV input instead.",
                file=sys.stderr,
            )

    output_dir = Path(os.environ.get("ARISE_OUTPUT_DIR", ".arise-automation-output"))
    reminders = write_outputs(events, output_dir, today)
    summary = (
        f"## ARISE hackathon check-in\n\n"
        f"- Date: {today.isoformat()} (Asia/Kolkata)\n"
        f"- Source: {source}\n"
        f"- Tracked events: {len(events)}\n"
        f"- 14/7/2-day reminders: {len(reminders)}\n"
        f"- Outputs: CSV, ICS calendar, and Markdown reminder report.\n"
    )
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with Path(summary_path).open("a", encoding="utf-8") as handle:
            handle.write(summary)
            handle.write((output_dir / "reminders.md").read_text(encoding="utf-8"))
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
