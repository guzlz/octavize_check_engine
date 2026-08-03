# -*- coding: utf-8 -*-
"""v19.0.36.7.0 (2026-05-29) — Sprint 10 : préparation multi-marque / gearbox.

Champ additif `engine.dossier.product_kind` (moteur / boîte de vitesse). Permet
de conditionner labels UI et catalogue d'opérations sans hardcode "moteur".
Le modèle technique reste générique (cf engine.process.template.product_kind
déjà existant Sprint 0). Aucun impact sur les flux existants (default=moteur).
"""
from odoo import fields, models


class EngineDossierProductKind(models.Model):
    _inherit = "engine.dossier"

    product_kind = fields.Selection(
        selection=[
            ("moteur", "Moteur"),
            ("gearbox", "Boîte de vitesse"),
        ],
        string="Type de produit",
        default="moteur",
        required=True,
        index=True,
        help="Nature du produit traité. Adapte les libellés et le catalogue "
             "d'opérations. « Boîte de vitesse » = extension à venir.",
    )
