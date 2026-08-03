# -*- coding: utf-8 -*-
"""v19.0.36.6.0 (2026-05-29) — Sprint 8 : charte couleurs process.

Modèle config admin : 1 couleur par type d'OF, pour que rapports imprimés et
étiquettes chariot partagent le code couleur du flux (MATCHING orange / ES gris
/ USINAGE vert / GARANTIE bleu — chariots figés R5). Additif pur : aucun impact
sur les flux existants. Lu plus tard par computed `report_color_hex` (QWeb).
"""
from odoo import api, fields, models


class EngineReportColor(models.Model):
    _name = "engine.report.color"
    _description = "Charte couleurs process (rapports & chariots)"
    _order = "type_OF"

    type_OF = fields.Selection(
        selection=[
            ("MATCHING", "Matching"),
            ("ES", "Échange Standard"),
            ("USINAGE", "Usinage"),
            ("GARANTIE", "Garantie"),
            # v19.0.38.x — 5e flux : Fabrication magasin (production interne sans
            # dossier client). N'est pas un type_OF de dossier mais un workflow_type
            # d'OF ('magasin_batch') ; ajouté ici pour que le client édite TOUTES les
            # couleurs de flux au même endroit (charte unique). _color_map() la
            # remonte avec la clé lower 'magasin_batch' (cohérent avec flow_badge_map).
            ("MAGASIN_BATCH", "Fabrication magasin"),
        ],
        string="Type de flux",
        required=True,
    )
    name = fields.Char(string="Libellé couleur", required=True)
    color_hex = fields.Char(
        string="Couleur (hex)",
        required=True,
        default="#000000",
        help="Code hexadécimal de la couleur du flux (ex #E67E22 orange). "
             "Appliqué aux en-têtes de rapports et étiquettes chariot.",
    )
    company_id = fields.Many2one(
        "res.company",
        string="Société",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    active = fields.Boolean(default=True)

    _sql_constraints = [
        ("type_of_company_uniq", "unique(type_OF, company_id)",
         "Une seule couleur par type d'OF et société."),
    ]

    @api.model
    def _hex_for_type(self, type_of, company=None):
        """Couleur hex pour un type d'OF (fallback noir). Lu par les QWeb."""
        if not type_of:
            return "#000000"
        company = company or self.env.company
        rec = self.search([
            ("type_OF", "=", type_of),
            ("active", "=", True),
            "|", ("company_id", "=", company.id), ("company_id", "=", False),
        ], limit=1)
        return rec.color_hex or "#000000"

    @api.model
    def _color_map(self, company=None):
        """Dict {type_OF: hex} des 4 flux actifs (source unique pour dashboard/
        rapports). Clés MAJUSCULES (MATCHING/ES/USINAGE/GARANTIE)."""
        company = company or self.env.company
        recs = self.search([
            ("active", "=", True),
            "|", ("company_id", "=", company.id), ("company_id", "=", False),
        ])
        out = {}
        for rec in recs:
            if rec.type_OF and rec.color_hex and rec.type_OF not in out:
                out[rec.type_OF] = rec.color_hex
        return out

    # v19.0.38.160.0 (Lot 3b drop chariots) — _hex_for_chariot_type (+ maps
    # _CHARIOT_TYPE_TO_OF / _NON_FLOW_CHARIOT_HEX) SUPPRIMÉ : seul appelant = la
    # fiche/étiquette chariot supprimée. La charte par FLUX (_hex_for_type /
    # _color_map) est conservée (dashboard + rapports CQ).


class EngineDossierReportColor(models.Model):
    _inherit = "engine.dossier"

    report_color_hex = fields.Char(
        string="Couleur process (hex)",
        compute="_compute_report_color_hex",
        help="Couleur du flux (selon la charte couleurs) appliquée aux "
             "en-têtes des rapports imprimés du dossier.",
    )

    @api.depends("type_OF")
    def _compute_report_color_hex(self):
        Color = self.env["engine.report.color"]
        for dossier in self:
            dossier.report_color_hex = Color._hex_for_type(
                dossier.type_OF, dossier.company_id,
            )
