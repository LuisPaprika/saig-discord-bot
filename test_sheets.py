import unittest
from datetime import date
from unittest.mock import Mock, patch

import sheets


class GetUnpaidPastPaymentMonthsTests(unittest.TestCase):
    @patch.dict("os.environ", {"PAYMENT_SHEET_KEY": "test-key"})
    @patch("sheets.get_registered_student_id", return_value="651234")
    @patch("sheets.gspread.service_account")
    def test_includes_current_month_but_not_future_months(
        self,
        service_account,
        _get_registered_student_id,
    ):
        worksheet = Mock()
        worksheet.title = "2026-2027"
        worksheet.get_all_values.return_value = [
            ["รหัสนักศึกษา", "July", "August", "September", "October",
             "December", "January", "February", "March"],
            ["651234", "", "", "", "", "", "", "", ""],
        ]
        payment_spreadsheet = Mock()
        payment_spreadsheet.worksheets.return_value = [worksheet]
        payment_spreadsheet.worksheet.return_value = worksheet
        service_account.return_value.open_by_key.return_value = payment_spreadsheet

        result = sheets.get_unpaid_past_payment_months(
            "123456789",
            today=date(2026, 12, 13),
        )

        self.assertEqual(
            result["unpaid_months"],
            ["July", "August", "September", "October", "December"],
        )


if __name__ == "__main__":
    unittest.main()
