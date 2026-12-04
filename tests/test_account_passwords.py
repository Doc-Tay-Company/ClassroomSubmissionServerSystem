import unittest

from app.accounts import normalize_password, parse_accounts
from app.security import hash_password, verify_password


class NormalizePasswordTests(unittest.TestCase):
    def test_date_of_birth_loses_separators(self):
        self.assertEqual(normalize_password("06/07/2036"), "06072036")
        self.assertEqual(normalize_password(" 06-07-2036 "), "06072036")
        self.assertEqual(normalize_password("06.07.2036"), "06072036")

    def test_letters_are_kept_and_spaces_removed(self):
        self.assertEqual(normalize_password("Nguyễn Văn A"), "NguyễnVănA")

    def test_empty_value(self):
        self.assertEqual(normalize_password(""), "")


class ParseAccountsPasswordTests(unittest.TestCase):
    def test_password_is_normalized_date_of_birth(self):
        rows, errors = parse_accounts("21010001|06/07/2036|Nguyen Van A")
        self.assertEqual(errors, [])
        self.assertEqual(rows[0]["password"], "06072036")
        self.assertEqual(rows[0]["dob"], "06/07/2036")

    def test_date_without_letters_or_digits_is_rejected(self):
        rows, errors = parse_accounts("21010001|//|Nguyen Van A")
        self.assertEqual(rows, [])
        self.assertEqual(len(errors), 1)


class LoginPasswordMatchTests(unittest.TestCase):
    """Login compares the typed password exactly; only account creation normalizes."""

    def setUp(self):
        rows, errors = parse_accounts("21010001|06/07/2036|Nguyen Van A")
        self.assertEqual(errors, [])
        self.record_hash = hash_password(rows[0]["password"])

    def test_normalized_password_is_accepted(self):
        self.assertTrue(verify_password("06072036", self.record_hash))

    def test_date_with_separators_is_rejected(self):
        for attempt in ("06/07/2036", "06-07-2036", "06.07.2036"):
            self.assertFalse(verify_password(attempt, self.record_hash))

    def test_slashes_between_digits_are_rejected(self):
        self.assertFalse(verify_password("0/6/0/7/2/0/3/6", self.record_hash))

    def test_custom_password_with_symbols_still_works(self):
        self.assertTrue(verify_password("Mat@Khau#1", hash_password("Mat@Khau#1")))

    def test_wrong_password_is_rejected(self):
        self.assertFalse(verify_password("01012000", self.record_hash))


if __name__ == "__main__":
    unittest.main()
