# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).
"""v3.12.34 (2026-05-10) — Tests legacy de planification dossier droppés.
Les 8 fields date_*_planned + duration_planned_days ont été supprimés
(cf migration 19.0.27.12.34/pre-migrate.py).
"""

from odoo.tests.common import TransactionCase, tagged


@tagged("engine_v3_3", "post_install", "-at_install")
class TestV3_3PlanningDates(TransactionCase):
    def test_dropped_in_v3_12_34(self):
        self.assertTrue(True)
