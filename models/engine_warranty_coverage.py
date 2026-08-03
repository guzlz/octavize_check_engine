# -*- coding: utf-8 -*-
"""v19.0.36.3.0 (2026-05-29) — Sprint 2, GAR-L1 : matrice de couverture M9.

Refactor Phase 3. La matrice `engine.warranty.coverage` croise
tier × catégorie d'opération × catégorie de pièce → couvert (bool).

RÔLE RÉVISÉ (décision 2026-05-29, GAR-L1) : la matrice **n'auto-cale PLUS le
prix** des lignes de devis. Toutes les lignes garantie arrivent à 0 € par
défaut, le commercial monte le prix des lignes hors couverture. La matrice
sert (a) d'indicateur visuel d'aide à la décision dans le devis GARANTIE
(« selon le tier X, cette ligne devrait être couverte / hors couverture »),
et (b) de base de reporting/costing par tier.

R1 : seuls Start + Power sont seedés/actifs. Drive existe en tier `active=False`
(attente nouvelle doc). Cf [[project_arbitrages_phase2_2026_05_29]].
"""
from odoo import fields, models


class EngineWarrantyCoverage(models.Model):
    _name = "engine.warranty.coverage"
    _description = "Couverture garantie M9 (tier × op × pièce → couvert)"
    _order = "tier_id, category_op, id"

    tier_id = fields.Many2one(
        "engine.warranty.tier",
        string="Palier de garantie",
        required=True,
        ondelete="cascade",
        index=True,
    )
    category_op = fields.Selection(
        selection=[
            ("rectif_bloc", "Rectification bloc"),
            ("rectif_culasse", "Rectification culasse"),
            ("rectif_vilo", "Rectification vilebrequin"),
            ("sablage", "Sablage"),
            ("piece_neuve", "Pièce neuve"),
            ("main_oeuvre", "Main d'œuvre"),
            ("joints_externes", "Joints externes"),
            ("transport", "Transport / fluides"),
        ],
        string="Catégorie d'opération",
        required=True,
    )
    category_piece_id = fields.Many2one(
        "product.category",
        string="Catégorie de pièce",
        help="Restreint la règle à une catégorie de pièce. Vide = toute pièce "
             "de la catégorie d'opération.",
    )
    covered = fields.Boolean(
        string="Couvert",
        default=True,
        help="Coché = cette opération est prise en charge par la garantie pour "
             "ce palier. Sert de référence pour décider quoi facturer au devis.",
    )
    company_id = fields.Many2one(
        "res.company",
        string="Société",
        default=lambda self: self.env.company,
        index=True,
    )
    active = fields.Boolean(default=True)
    note = fields.Char(string="Note")

    _sql_constraints = [
        (
            "uniq_tier_op_piece",
            "unique(tier_id, category_op, category_piece_id, company_id)",
            "Une règle de couverture existe déjà pour ce palier × opération × "
            "catégorie de pièce.",
        ),
    ]
