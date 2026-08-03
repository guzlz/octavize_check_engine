# -*- coding: utf-8 -*-
"""Extension stock.location pour le pool magasin Flat Experts.

Archi 2026-05-06 (cf memory/project_archi_finale_matching_es.md, D12).

L'admin métier configure les étagères A-N du magasin (nomenclature client
réelle) avec deux champs déclaratifs :
- `engine_subassembly_type` : type de sous-ensemble accueilli (bloc,
  culasse, vilebrequin, kit_m9, kit_ma, kit_me, kit_m4, chemises)
- `engine_repair_state_target` : état des lots posés sur cette étagère
  (to_repair / repaired)

Le wizard `engine.send.to.rectification.wizard` cherche dynamiquement la
location dest pour chaque rectif selon le subassembly_type + target_state
(uniquement pour les flux ES où les pièces partent en pool magasin ;
pour MATCHING, la pièce reste sur le chariot).
"""

from odoo import fields, models


class StockLocation(models.Model):
    _inherit = "stock.location"

    engine_subassembly_type = fields.Selection(
        selection=[
            ("bloc", "Bloc moteur"),
            ("culasse", "Culasse"),
            ("vilebrequin", "Vilebrequin / Carter palier"),
            ("kit_m9", "Kit & pièces M9"),
            ("kit_ma", "Kit & pièces MA"),
            ("kit_me", "Kit & pièces ME"),
            ("kit_m4", "Kit & pièces M4"),
            ("chemises", "Chemises moteur"),
        ],
        string="Type de sous-ensemble accueilli",
        help="Type de sous-ensemble rangé sur cette étagère. Sert à diriger "
             "automatiquement les pièces ES vers le bon emplacement à la rectification.",
    )

    engine_repair_state_target = fields.Selection(
        selection=[
            ("to_repair", "À rectifier"),
            ("repaired", "Rectifié"),
        ],
        string="État repair_state cible",
        help="État des pièces rangées ici : à rectifier (en attente) ou déjà "
             "rectifiées (dispo pour assemblage / reconstruction ES). Classe l'étagère "
             "dans le pool magasin correspondant.",
    )
