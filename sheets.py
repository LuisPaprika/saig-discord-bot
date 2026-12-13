import gspread
import os
import re
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv


REGISTRATION_HEADERS = ["Discord ID", "Discord Name", "Student ID"]
PAYMENT_MONTHS = [
    "July",
    "August",
    "September",
    "October",
    "December",
    "January",
    "February",
    "March",
]
PAYMENT_STUDENT_ID_HEADER = "รหัสนักศึกษา"
THAILAND_TIMEZONE = timezone(timedelta(hours=7))
PAYMENT_MONTH_NUMBERS = [7, 8, 9, 10, 12, 1, 2, 3]


def _current_academic_year_start(today):
    if (today.month, today.day) >= (6, 15):
        return today.year
    return today.year - 1


def _get_payment_student_ids(source_worksheet):
    headers = source_worksheet.row_values(1)
    student_id_header = PAYMENT_STUDENT_ID_HEADER
    class_header = "ชั้นปี"
    if student_id_header not in headers or class_header not in headers:
        raise ValueError(
            "The SAIG sheet must contain รหัสนักศึกษา and ชั้นปี columns"
        )

    records = source_worksheet.get_all_records(numericise_ignore=["all"])
    student_ids = []
    seen_student_ids = set()
    for record in records:
        class_level = str(record.get(class_header, "")).strip()
        student_id = str(record.get(student_id_header, "")).strip()
        if (
            student_id
            and student_id not in seen_student_ids
            and re.fullmatch(r"[1-4]D", class_level, re.IGNORECASE)
        ):
            student_ids.append(student_id)
            seen_student_ids.add(student_id)

    return student_ids


def _get_paid_month_checkboxes(academic_year_start, today):
    paid_months = []
    for month in PAYMENT_MONTH_NUMBERS:
        month_year = academic_year_start if month >= 7 else academic_year_start + 1
        paid_months.append((month_year, month) <= (today.year, today.month))
    return paid_months


def _get_registration_worksheet():
    load_dotenv()
    sheet_key = os.getenv("SAIG_SHEET_KEY")
    if not sheet_key:
        raise ValueError("SAIG_SHEET_KEY is not set")

    gc = gspread.service_account(filename="credentials.json")
    worksheet = gc.open_by_key(sheet_key).worksheet("Discord Registration")
    headers = worksheet.row_values(1)
    if headers[:len(REGISTRATION_HEADERS)] != REGISTRATION_HEADERS:
        raise ValueError(
            "Discord Registration must start with these headers: "
            + ", ".join(REGISTRATION_HEADERS)
        )

    return worksheet


def get_member_data(student_id):
    gc = gspread.service_account(
        filename="credentials.json"
    )

    # Open spreadsheet using its ID
    load_dotenv()
    sheet_key = os.getenv("SAIG_SHEET_KEY")
    spreadsheet = gc.open_by_key(
        sheet_key
    )

    worksheet = spreadsheet.sheet1

    for member in worksheet.get_all_records(numericise_ignore=["all"]):
        if str(member.get("รหัสนักศึกษา", "")).strip() == str(student_id).strip():
            return member

    return None


def create_payment_sheet(academic_year_start=None):
    load_dotenv()
    source_key = os.getenv("SAIG_SHEET_KEY")
    payment_key = os.getenv("PAYMENT_SHEET_KEY")
    if not source_key:
        raise ValueError("SAIG_SHEET_KEY is not set")
    if not payment_key:
        raise ValueError("PAYMENT_SHEET_KEY is not set")

    if academic_year_start is None:
        today = datetime.now(THAILAND_TIMEZONE).date()
        academic_year_start = _current_academic_year_start(today)

    title = f"{academic_year_start}-{academic_year_start + 1}"
    gc = gspread.service_account(filename="credentials.json")
    payment_spreadsheet = gc.open_by_key(payment_key)
    if title in {worksheet.title for worksheet in payment_spreadsheet.worksheets()}:
        return {"status": "exists", "title": title}

    source_spreadsheet = gc.open_by_key(source_key)
    source_worksheet = source_spreadsheet.sheet1
    student_ids = _get_payment_student_ids(source_worksheet)
    student_rows = [
        [student_id] + [""] * len(PAYMENT_MONTHS)
        for student_id in student_ids
    ]

    if not student_rows:
        raise ValueError("No student IDs found for classes 1D through 4D")

    sheet_headers = [PAYMENT_STUDENT_ID_HEADER] + PAYMENT_MONTHS
    worksheet = payment_spreadsheet.add_worksheet(
        title=title,
        rows=len(student_rows) + 1,
        cols=len(sheet_headers),
    )
    worksheet.update(
        [sheet_headers] + student_rows,
        range_name="A1",
        value_input_option="RAW",
    )
    worksheet.add_validation(
        f"B2:I{len(student_rows) + 1}",
        condition_type=gspread.utils.ValidationConditionType.boolean,
        values=[],
        strict=True,
        showCustomUi=True,
    )
    return {
        "status": "created",
        "title": title,
        "student_count": len(student_rows),
    }


def update_payment_sheet(today=None):
    load_dotenv()
    source_key = os.getenv("SAIG_SHEET_KEY")
    payment_key = os.getenv("PAYMENT_SHEET_KEY")
    if not source_key:
        raise ValueError("SAIG_SHEET_KEY is not set")
    if not payment_key:
        raise ValueError("PAYMENT_SHEET_KEY is not set")

    if today is None:
        today = datetime.now(THAILAND_TIMEZONE).date()
    academic_year_start = _current_academic_year_start(today)
    title = f"{academic_year_start}-{academic_year_start + 1}"

    gc = gspread.service_account(filename="credentials.json")
    payment_spreadsheet = gc.open_by_key(payment_key)
    worksheet_titles = {
        worksheet.title for worksheet in payment_spreadsheet.worksheets()
    }
    if title not in worksheet_titles:
        raise ValueError(f"Payment sheet {title} does not exist")

    worksheet = payment_spreadsheet.worksheet(title)
    existing_rows = worksheet.get_all_values()
    expected_headers = [PAYMENT_STUDENT_ID_HEADER] + PAYMENT_MONTHS
    if not existing_rows or existing_rows[0] != expected_headers:
        raise ValueError(f"Payment sheet {title} has unexpected headers")

    existing_student_ids = {
        row[0].strip()
        for row in existing_rows[1:]
        if row and row[0].strip()
    }

    source_worksheet = gc.open_by_key(source_key).sheet1
    new_student_ids = [
        student_id
        for student_id in _get_payment_student_ids(source_worksheet)
        if student_id not in existing_student_ids
    ]
    if not new_student_ids:
        return {"status": "up_to_date", "title": title, "added_count": 0}

    paid_months = _get_paid_month_checkboxes(academic_year_start, today)
    new_rows = [
        [student_id] + paid_months
        for student_id in new_student_ids
    ]
    first_new_row = len(existing_rows) + 1
    last_new_row = first_new_row + len(new_rows) - 1
    worksheet.add_rows(len(new_rows))
    worksheet.add_validation(
        f"B{first_new_row}:I{last_new_row}",
        condition_type=gspread.utils.ValidationConditionType.boolean,
        values=[],
        strict=True,
        showCustomUi=True,
    )
    worksheet.update(
        new_rows,
        range_name=f"A{first_new_row}",
        value_input_option="RAW",
    )
    return {
        "status": "updated",
        "title": title,
        "added_count": len(new_student_ids),
    }


def get_registered_student_id(discord_id):
    worksheet = _get_registration_worksheet()

    for member in worksheet.get_all_records(numericise_ignore=["all"]):
        if str(member.get("Discord ID", "")).strip() != str(discord_id).strip():
            continue

        student_id = str(member.get("Student ID", "")).strip()
        return student_id or None

    return None


def get_unpaid_past_payment_months(discord_id, today=None):
    student_id = get_registered_student_id(discord_id)
    if student_id is None:
        return {"status": "not_registered"}

    if today is None:
        today = datetime.now(THAILAND_TIMEZONE).date()
    academic_year_start = _current_academic_year_start(today)
    title = f"{academic_year_start}-{academic_year_start + 1}"

    load_dotenv()
    payment_key = os.getenv("PAYMENT_SHEET_KEY")
    if not payment_key:
        raise ValueError("PAYMENT_SHEET_KEY is not set")

    gc = gspread.service_account(filename="credentials.json")
    payment_spreadsheet = gc.open_by_key(payment_key)
    worksheet_titles = {
        worksheet.title for worksheet in payment_spreadsheet.worksheets()
    }
    if title not in worksheet_titles:
        raise ValueError(f"Payment sheet {title} does not exist")

    worksheet = payment_spreadsheet.worksheet(title)
    rows = worksheet.get_all_values()
    expected_headers = [PAYMENT_STUDENT_ID_HEADER] + PAYMENT_MONTHS
    if not rows or rows[0] != expected_headers:
        raise ValueError(f"Payment sheet {title} has unexpected headers")

    for row in rows[1:]:
        if not row or row[0].strip() != student_id:
            continue

        unpaid_months = []
        for column, (month, month_number) in enumerate(
            zip(PAYMENT_MONTHS, PAYMENT_MONTH_NUMBERS),
            start=1,
        ):
            month_year = (
                academic_year_start if month_number >= 7 else academic_year_start + 1
            )
            if (month_year, month_number) > (today.year, today.month):
                continue

            checked = column < len(row) and row[column].strip().upper() == "TRUE"
            if not checked:
                unpaid_months.append(month)

        return {
            "status": "found",
            "title": title,
            "unpaid_months": unpaid_months,
        }

    return {"status": "not_on_sheet", "title": title}


def mark_oldest_unpaid_payment_months(discord_id, payment_count, today=None):
    if payment_count < 1:
        raise ValueError("payment_count must be positive")

    student_id = get_registered_student_id(discord_id)
    if student_id is None:
        return {"status": "not_registered"}

    if today is None:
        today = datetime.now(THAILAND_TIMEZONE).date()
    academic_year_start = _current_academic_year_start(today)
    title = f"{academic_year_start}-{academic_year_start + 1}"

    load_dotenv()
    payment_key = os.getenv("PAYMENT_SHEET_KEY")
    if not payment_key:
        raise ValueError("PAYMENT_SHEET_KEY is not set")

    gc = gspread.service_account(filename="credentials.json")
    payment_spreadsheet = gc.open_by_key(payment_key)
    worksheet_titles = {
        worksheet.title for worksheet in payment_spreadsheet.worksheets()
    }
    if title not in worksheet_titles:
        raise ValueError(f"Payment sheet {title} does not exist")

    worksheet = payment_spreadsheet.worksheet(title)
    rows = worksheet.get_all_values()
    expected_headers = [PAYMENT_STUDENT_ID_HEADER] + PAYMENT_MONTHS
    if not rows or rows[0] != expected_headers:
        raise ValueError(f"Payment sheet {title} has unexpected headers")

    for row_number, row in enumerate(rows[1:], start=2):
        if not row or row[0].strip() != student_id:
            continue

        unpaid_cells = []
        for column, (month, month_number) in enumerate(
            zip(PAYMENT_MONTHS, PAYMENT_MONTH_NUMBERS),
            start=1,
        ):
            month_year = (
                academic_year_start if month_number >= 7 else academic_year_start + 1
            )
            if (month_year, month_number) > (today.year, today.month):
                continue

            checked = column < len(row) and row[column].strip().upper() == "TRUE"
            if not checked:
                unpaid_cells.append((month, chr(ord("A") + column)))

        months_to_mark = unpaid_cells[:payment_count]
        if months_to_mark:
            worksheet.batch_update(
                [
                    {
                        "range": f"{column}{row_number}",
                        "values": [[True]],
                    }
                    for _, column in months_to_mark
                ],
                value_input_option="RAW",
            )

        return {
            "status": "updated",
            "title": title,
            "months": [month for month, _ in months_to_mark],
        }

    return {"status": "not_on_sheet", "title": title}


def register_member(discord_id, discord_name, student_id, overwrite=False):
    worksheet = _get_registration_worksheet()
    student_id = str(student_id).strip()

    for row_number, member in enumerate(
        worksheet.get_all_records(numericise_ignore=["all"]),
        start=2,
    ):
        if str(member.get("Student ID", "")).strip() != student_id:
            continue

        if not overwrite:
            return {"status": "exists", "member": member}

        worksheet.update(
            [[str(discord_id), discord_name, student_id]],
            f"A{row_number}:C{row_number}",
            value_input_option="RAW",
        )
        return {"status": "updated", "member": member}

    worksheet.append_row(
        [str(discord_id), discord_name, student_id],
        value_input_option="RAW",
    )
    return {"status": "created"}