# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).
"""Seuils dashboard CHECK ENGINE exposés à la page Réglages > Délais par type d'OF.

v38.141 (2026-06-08) — Les 4 champs « délai client par type » (engine_delai_*_jours)
ont été SUPPRIMÉS : ils étaient fantômes (alimentés par le drawer dashboard mais
lus par personne ; le vrai délai vit dans engine.delay.config). Restent ici les
seuils réellement consommés par le dashboard + les % d'échéance désormais utilisés
par engine.dossier. Tout est édité sur une page unique (form res.company ouverte
par le menu Réglages > Délais par type d'OF).
"""
from odoo import fields, models


class ResCompanyDashboard(models.Model):
    """Seuils dashboard + lien vers les délais par type d'OF."""

    _inherit = "res.company"

    # Délais client par type d'OF : édités via la One2many ci-dessous.
    engine_delay_config_ids = fields.One2many(
        "engine.delay.config",
        "company_id",
        string="Délais client par type d'OF",
    )

    engine_dashboard_delay_warning_pct = fields.Integer(
        string="Seuil « À surveiller » (% du délai consommé)",
        default=80,
        help="Pourcentage du délai client consommé à partir duquel un dossier "
             "passe en orange (À surveiller).",
    )
    engine_dashboard_delay_danger_pct = fields.Integer(
        string="Seuil « En retard » (% du délai consommé)",
        default=100,
        help="Pourcentage du délai client consommé à partir duquel un dossier "
             "passe en rouge (En retard). 100 % = échéance dépassée.",
    )
    engine_dashboard_polling_minutes = fields.Integer(
        string="Rafraîchissement dashboard (min)",
        default=10,
        help="Intervalle d'auto-rafraîchissement du dashboard CHECK ENGINE.",
    )
    # Augustin 2026-05-03 : seuils atelier exposés au paramétrage.
    engine_dashboard_blocked_alert_hours = fields.Integer(
        string="Alerte ordres de travail bloqués (heures)",
        default=24,
        help="Nombre d'heures à partir duquel un ordre de travail bloqué/en "
             "retard est mis en évidence sur le dashboard.",
    )
    engine_dashboard_wc_load_warning = fields.Integer(
        string="Charge poste — seuil orange (ordres de travail)",
        default=4,
        help="Nombre d'ordres de travail actifs sur un poste à partir duquel "
             "sa carte passe en orange.",
    )
    engine_dashboard_wc_load_danger = fields.Integer(
        string="Charge poste — seuil rouge (ordres de travail)",
        default=8,
        help="Nombre d'ordres de travail actifs sur un poste à partir duquel "
             "sa carte passe en rouge.",
    )

    def action_open_engine_dashboard_settings(self):
        """Ouvre la page consolidée Délais & seuils dashboard pour cette société."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": "Délais & seuils dashboard",
            "res_model": "res.company",
            "res_id": self.id,
            "view_mode": "form",
            "views": [(
                self.env.ref(
                    "octavize_check_engine.view_engine_dashboard_settings_form"
                ).id,
                "form",
            )],
            "target": "current",
        }
