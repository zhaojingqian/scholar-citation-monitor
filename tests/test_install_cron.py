import unittest
import os
import sys


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from scripts.install_cron import BEGIN, END, render_crontab


class InstallCronTests(unittest.TestCase):
    def test_replaces_legacy_job_and_preserves_other_projects(self):
        existing = "\n".join(
            [
                "0 23 * * * /usr/local/bin/workspace-ctl refresh sports",
                "17 */12 * * * /root/scholar-citation-monitor/run_monitor.sh",
                "0 6 * * * /usr/local/bin/workspace-ctl paper maintenance",
            ]
        )
        rendered = render_crontab(existing, "/state/monitor.log")
        self.assertEqual(rendered.count(BEGIN), 1)
        self.assertEqual(rendered.count(END), 1)
        self.assertNotIn("/root/scholar-citation-monitor", rendered)
        self.assertEqual(rendered.count("workspace-ctl scholar check"), 1)
        self.assertIn("workspace-ctl refresh sports", rendered)
        self.assertIn("workspace-ctl paper maintenance", rendered)


if __name__ == "__main__":
    unittest.main()
