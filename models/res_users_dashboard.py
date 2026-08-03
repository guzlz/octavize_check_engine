# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).
"""Plan 05 Job 7 - Persistance des preferences dashboard par utilisateur (JSON serialize)."""

from odoo import fields, models


class ResUsersDashboard(models.Model):
    """Champ JSON serialize pour persister filtres / onglet actif / drawer ouvert."""

    _inherit = "res.users"

    engine_dashboard_preferences = fields.Text(
        string="Preferences dashboard",
        default="{}",
        help="Préférences personnelles du dashboard (filtres, onglet actif, panneau) mémorisées par utilisateur.",
    )

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + ["engine_dashboard_preferences"]

    @property
    def SELF_WRITEABLE_FIELDS(self):
        return super().SELF_WRITEABLE_FIELDS + ["engine_dashboard_preferences"]
