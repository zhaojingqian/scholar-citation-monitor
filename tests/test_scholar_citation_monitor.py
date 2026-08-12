import os
import sys
import unittest


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import scholar_citation_monitor as monitor


class ScholarCitationMonitorTests(unittest.TestCase):
    def test_parse_profile_metrics(self):
        html = """
        <html>
          <body>
            <div id="gsc_prf_in">Ada Lovelace</div>
            <table id="gsc_rsb_st">
              <tr>
                <td class="gsc_rsb_sc1">Citations</td>
                <td class="gsc_rsb_std">1,234</td>
                <td class="gsc_rsb_std">120</td>
              </tr>
              <tr>
                <td class="gsc_rsb_sc1">h-index</td>
                <td class="gsc_rsb_std">42</td>
                <td class="gsc_rsb_std">8</td>
              </tr>
            </table>
          </body>
        </html>
        """
        result = monitor.parse_google_scholar_profile(html)
        self.assertEqual(result["author_name"], "Ada Lovelace")
        self.assertEqual(result["citations"], 1234)
        self.assertEqual(result["metric_values"], [1234, 120, 42, 8])

    def test_parse_anti_bot_page(self):
        with self.assertRaises(monitor.ParseError):
            monitor.parse_google_scholar_profile("Our systems have detected unusual traffic")

    def test_parse_per_paper_citations(self):
        html = """
        <html><body>
          <div id="gsc_prf_in">Ada Lovelace</div>
          <table><tr><td class="gsc_rsb_std">12</td></tr></table>
          <table id="gsc_a_t">
            <tr class="gsc_a_tr">
              <td class="gsc_a_t">
                <a class="gsc_a_at" href="/citations?view_op=view_citation&amp;citation_for_view=user:paper1">Paper One</a>
                <div class="gs_gray">Ada Lovelace, Charles Babbage</div>
                <div class="gs_gray">Journal of Engines</div>
              </td>
              <td class="gsc_a_c"><a class="gsc_a_ac">7</a></td>
              <td class="gsc_a_y"><span>1843</span></td>
            </tr>
            <tr class="gsc_a_tr" data-cid="paper2">
              <td class="gsc_a_t">
                <a class="gsc_a_at">Paper Two</a>
                <div class="gs_gray">Ada Lovelace</div>
              </td>
              <td class="gsc_a_c"><a class="gsc_a_ac"></a></td>
              <td class="gsc_a_y"><span>1842</span></td>
            </tr>
          </table>
        </body></html>
        """
        result = monitor.parse_google_scholar_profile(html)
        self.assertTrue(result["papers_available"])
        self.assertEqual(result["papers"]["user:paper1"]["title"], "Paper One")
        self.assertEqual(result["papers"]["user:paper1"]["citations"], 7)
        self.assertEqual(result["papers"]["user:paper1"]["year"], 1843)
        self.assertEqual(result["papers"]["paper2"]["citations"], 0)

    def test_merged_record_marker_does_not_zero_citation_count(self):
        html = """
        <html><body>
          <table><tr><td class="gsc_rsb_std">34</td></tr></table>
          <table id="gsc_a_t">
            <tr class="gsc_a_tr" data-cid="merged-paper">
              <td class="gsc_a_t"><a class="gsc_a_at">Merged Paper</a></td>
              <td class="gsc_a_c">
                <a class="gsc_a_ac gs_ibl">34</a>
                <span class="gsc_a_m"><a class="gsc_a_am">*</a></span>
              </td>
              <td class="gsc_a_y"><span>2025</span></td>
            </tr>
          </table>
        </body></html>
        """
        result = monitor.parse_google_scholar_profile(html)
        self.assertEqual(result["papers"]["merged-paper"]["citations"], 34)
        self.assertEqual(monitor.sum_paper_citations(result["papers"]), 34)

    def test_compare_papers(self):
        previous = {
            "same": {"title": "Same Paper", "citations": 2},
            "removed": {"title": "Removed Paper", "citations": 4},
        }
        current = {
            "same": {"title": "Same Paper", "citations": 3},
            "new": {"title": "New Paper", "citations": 1},
        }
        changes = monitor.compare_papers(previous, current)
        self.assertEqual(
            [change["kind"] for change in changes],
            ["citation_change", "new_paper", "removed_paper"],
        )
        self.assertEqual(changes[0]["delta"], 1)

    def test_email_lists_changed_paper(self):
        subject, body = monitor.build_email(
            "https://example.test/profile",
            "Ada Lovelace",
            10,
            11,
            "2026-07-25T00:00:00Z",
            paper_changes=[
                {
                    "kind": "citation_change",
                    "id": "paper",
                    "title": "Analytical Engine",
                    "previous_citations": 4,
                    "current_citations": 5,
                    "delta": 1,
                }
            ],
            previous_listed_citations=8,
            current_listed_citations=9,
        )
        self.assertIn("+1 to 11", subject)
        self.assertIn("Analytical Engine: 4 -> 5 (+1)", body)
        self.assertIn("Listed-paper citation sum: 9", body)
        self.assertIn("Google Scholar profile-only records: 2", body)
        self.assertIn("Reconciled citation sum: 11", body)
        self.assertIn("Change attribution: complete", body)
        self.assertNotIn("Not attributable", body)
        self.assertNotIn("Profile-only change", body)

    def test_email_reports_only_unexplained_change_not_historical_gap(self):
        _, body = monitor.build_email(
            "https://example.test/profile",
            "Ada Lovelace",
            10,
            12,
            "2026-08-12T00:00:00Z",
            paper_changes=[],
            previous_listed_citations=8,
            current_listed_citations=9,
        )
        self.assertIn("Change attribution: incomplete", body)
        self.assertIn("Profile-only change: +1", body)
        self.assertNotIn("Not attributable", body)
        self.assertNotIn("citation gap", body.lower())

    def test_unchanged_preview_subject_is_readable(self):
        subject, _ = monitor.build_email(
            "https://example.test/profile",
            "Ada Lovelace",
            12,
            12,
            "2026-08-12T00:00:00Z",
        )
        self.assertEqual(
            subject,
            "[Scholar Citations] Ada Lovelace citations unchanged at 12",
        )

    def test_reconcile_change_explains_profile_delta(self):
        attribution = monitor.reconcile_change(156, 157, 122, 123)
        self.assertEqual(
            attribution,
            {
                "aggregate_delta": 1,
                "listed_paper_delta": 1,
                "profile_only_delta": 0,
                "complete": True,
            },
        )

    def test_parser_reconciliation_correction_is_not_a_citation_event(self):
        old_state = {
            "last_citations": 157,
            "citation_reconciliation": {
                "profile_total": 157,
                "listed_paper_total": 123,
                "profile_citation_gap": 34,
            },
        }
        new_state = {
            "last_citations": 157,
            "citation_reconciliation": {
                "profile_total": 157,
                "listed_paper_total": 157,
                "profile_citation_gap": 0,
            },
        }
        self.assertTrue(
            monitor.is_reconciliation_correction(
                old_state,
                new_state,
                157,
                157,
                123,
                157,
            )
        )
        self.assertFalse(
            monitor.is_reconciliation_correction(
                old_state,
                new_state,
                156,
                157,
                123,
                157,
            )
        )

    def test_state_replaces_legacy_unattributed_field_with_reconciliation(self):
        old_state = {
            "visible_paper_citations": 122,
            "unattributed_citations": 34,
            "history": [],
        }
        result = {
            "citations": 157,
            "author_name": "Ada Lovelace",
            "papers_available": True,
            "papers": {
                "paper": {"title": "Paper", "citations": 123},
            },
        }
        state = monitor.build_state("https://example.test/profile", old_state, result)
        self.assertNotIn("visible_paper_citations", state)
        self.assertNotIn("unattributed_citations", state)
        self.assertEqual(
            state["citation_reconciliation"],
            {
                "profile_total": 157,
                "listed_paper_total": 123,
                "profile_citation_gap": 34,
            },
        )
        self.assertEqual(state["citation_account_total"], 157)
        self.assertEqual(
            state["citation_accounts"][monitor.PROFILE_ONLY_ACCOUNT_ID],
            {
                "kind": "profile_only",
                "title": "Google Scholar profile-only records",
                "citations": 34,
            },
        )
        self.assertEqual(
            monitor.sum_citation_accounts(state["citation_accounts"]),
            state["last_citations"],
        )

    def test_citation_accounts_reject_impossible_listed_sum(self):
        with self.assertRaises(monitor.ParseError):
            monitor.build_citation_accounts(
                {"paper": {"title": "Paper", "citations": 11}},
                10,
            )

    def test_paginated_profile_url_replaces_existing_values(self):
        url = monitor.build_paginated_profile_url(
            "https://scholar.google.com/citations?user=abc&pagesize=20",
            100,
            100,
        )
        self.assertIn("user=abc", url)
        self.assertIn("cstart=100", url)
        self.assertIn("pagesize=100", url)


if __name__ == "__main__":
    unittest.main()
