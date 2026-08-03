# -*- coding: utf-8 -*-
"""Configuration des délais client par type d'OF.

v38.141 (2026-06-08) — Source UNIQUE des délais client (jours) par type d'OF.
Auparavant la même notion existait en triple (constante codée en dur dans
engine_dossier.py + 4 champs fantômes sur res.company alimentés par le drawer
dashboard + ce modèle, alors orphelin). Ce modèle devient l'unique référence :
le calcul d'échéance des dossiers (`engine.dossier._compute_delai_deadline`) lit
désormais `sla_days` ici. Édité via Réglages > Délais par type d'OF (page
consolidée res.company).

Le champ `delivery_weeks` (délai livraison planifiée) a été supprimé : il était
mort depuis v3.12.34 (la date de livraison est saisie à la main).
"""
from odoo import api, fields, models

# Valeurs par défaut (jours) si aucun record de config pour un type donné.
# v38.141 : alignées sur les valeurs métier validées par Augustin (2026-06-08).
DEFAULT_SLA_DAYS_BY_TYPE = {
    "MATCHING": 30,
    "ES": 60,
    "USINAGE": 21,
    "GARANTIE": 14,
}


class EngineDelayConfig(models.Model):
    _name = "engine.delay.config"
    _description = "Délai client par type d'OF"
    _rec_name = "type_OF"
    _order = "sequence, id"

    type_OF = fields.Selection(
        selection=[
            ("MATCHING", "Matching"),
            ("ES", "Échange Standard"),
            ("USINAGE", "Rectification"),
            ("GARANTIE", "Garantie"),
        ],
        string="Type d'OF",
        required=True,
    )
    company_id = fields.Many2one(
        "res.company",
        string="Société",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    sla_days = fields.Integer(
        string="Délai client (jours)",
        default=30,
        required=True,
        help="Délai annoncé au client, en jours calendaires, à compter de la "
             "réception du moteur (ou de la création du dossier si pas encore "
             "réceptionné). Détermine l'échéance du dossier et son statut : "
             "Dans les temps / À surveiller / En retard.",
    )
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)

    _sql_constraints = [
        ("type_OF_uniq", "unique(type_OF, company_id)",
         "Un seul délai par type d'OF (Matching / ES / Rectification / Garantie)."),
    ]

    @api.model
    def get_sla_map(self, company=None):
        """Retourne {type_OF: sla_days} pour la société donnée (défaut: courante).

        Les types sans record de config retombent sur DEFAULT_SLA_DAYS_BY_TYPE.
        Utilisé par engine.dossier pour calculer l'échéance.
        """
        company = company or self.env.company
        result = dict(DEFAULT_SLA_DAYS_BY_TYPE)
        configs = self.with_context(active_test=False).search(
            [("company_id", "=", company.id)]
        )
        for config in configs:
            if config.active and config.sla_days:
                result[config.type_OF] = config.sla_days
        return result

    def _trigger_dossier_recompute(self):
        """Recalcule l'échéance des dossiers non terminés impactés.

        `engine.dossier.delai_deadline` est stocké : un changement de délai ici
        ne le retrigge pas automatiquement (dépendance cross-modèle). On force
        le recompute des dossiers ouverts du/des type(s) concerné(s).
        """
        types = self.mapped("type_OF")
        if not types:
            return
        dossiers = self.env["engine.dossier"].search([
            ("type_OF", "in", types),
            ("state", "not in", ("livre", "archive", "refuse")),
        ])
        if dossiers:
            dossiers._compute_delai_deadline()

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._trigger_dossier_recompute()
        return records

    def write(self, vals):
        res = super().write(vals)
        if "sla_days" in vals or "active" in vals or "type_OF" in vals:
            self._trigger_dossier_recompute()
        return res
