import unittest
from unittest.mock import patch

from app import environment
from app.config import MINIMUM_PYTHON


class PythonCompatibilityTests(unittest.TestCase):
    def test_source_minimum_python_version_is_accepted(self):
        version = ".".join(str(part) for part in MINIMUM_PYTHON)
        with patch.object(environment, "installed_python_versions", return_value=[(version + ".0", "python-min")]):
            status = environment.python_status()
        self.assertTrue(status.ok)
        self.assertTrue(status.required.endswith(version))

    def test_python_below_source_minimum_is_rejected(self):
        with patch.object(environment, "installed_python_versions", return_value=[("3.9.99", "python-old")]):
            status = environment.python_status()
        self.assertFalse(status.ok)


if __name__ == "__main__":
    unittest.main()
