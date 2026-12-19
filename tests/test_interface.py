"""UI smoke test: run with dependencies installed."""
import unittest
from unittest.mock import patch
from pathlib import Path
try:
    from streamlit.testing.v1 import AppTest
except ImportError:
    AppTest = None
from research import Report

@unittest.skipIf(AppTest is None, "Streamlit is not installed")
class InterfaceTest(unittest.TestCase):
    def test_home_and_report(self):
        report = Report("https://example.com/")
        report.resolved = report.submitted
        report.pages[report.resolved] = "Submitted website"
        report.add("Company name", "Fixture Company Ltd", report.resolved, "Fixture Company Ltd", "Fixture")
        report.add("CEO", "Test Person", report.resolved, "CEO: Test Person", "Fixture")
        report.leads = [{"url":"https://example.org/", "title":"Fixture", "snippet":"Fixture snippet"}]
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=20).run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.text_input), 1)
        app.text_input[0].set_value("https://example.com/")
        with patch("research.research", return_value=report):
            app.button[0].click().run()
        self.assertFalse(app.exception)
        self.assertEqual([metric.value for metric in app.metric], ["2/11", "1", "1"])
        self.assertTrue(any("Company overview" in sub.value for sub in app.subheader))

if __name__ == "__main__":
    unittest.main()
