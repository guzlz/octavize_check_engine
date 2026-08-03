# Part of Octavize CHECK ENGINE.
"""v19.0.38.22.7 — Type d'opération natif « Reconditionnement ».

Après le drop de mrp, le code de picking type `mrp_operation` (qui portait le
« Cycle moteur » / OF de fabrication) a disparu : son ondelete a rebasculé les PT
concernés en `internal` + inactif → plus AUCUN « type d'opération » natif ne
représente le flux de reconditionnement dans Inventaire ▸ Types d'opérations.

On recrée donc, possédé par nous, l'équivalent que mrp fournissait : un code
`refurbish` (« Reconditionnement ») sur stock.picking.type. C'est l'ANCRE native
de l'OF engine.refurbish.order (picking_type_id) : emplacements src/dest
configurables + visibilité Inventaire, sans réintroduire mrp.

NB : à NE PAS confondre avec engine.bom.operation.operation_type (decompose /
sablage / rectif / assembly) qui est le « type d'ÉTAPE » du routing, un niveau en
dessous. Modèle à 3 niveaux : picking type (l'OF) / workflow_type (le flux métier)
/ type d'étape (l'opération du routing).
"""
from odoo import fields, models


class StockPickingType(models.Model):
    _inherit = "stock.picking.type"

    # Calque EXACT du pattern mrp (selection_add 'mrp_operation', cf
    # _odoo_reference/odoo/addons/mrp/models/stock_picking.py). À la
    # désinstallation du module, les PT « refurbish » repassent en 'internal'
    # inactif (équivalent du fallback mrp vers 'incoming').
    code = fields.Selection(
        selection_add=[("refurbish", "Reconditionnement")],
        ondelete={
            "refurbish": lambda recs: recs.write(
                {"code": "internal", "active": False}
            )
        },
    )

    # v19.0.38.22.9 — emplacements moteur portés par le TYPE D'OPÉRATION
    # (pattern natif repair : default_*_location_* sur stock.picking.type, cf
    # _odoo_reference/odoo/addons/repair/models/stock_picking.py:27-42). Le natif
    # fournit déjà default_location_src_id / dest_id ; on ajoute les emplacements
    # spéciaux du reconditionnement. Configurés en Inventaire ▸ Types d'opérations
    # (remplacent l'onglet legacy « Motor Stock Configuration » de la fiche
    # société). Lus par la future règle de réassort + le repoint des getters
    # d'emplacement (incrément dédié, cf [[project_operation_type_locations_2026_06_03]]).
    engine_location_scrap_id = fields.Many2one(
        "stock.location", string="Emplacement rebut",
        help="Destination des pièces / moteurs rebutés (verdict remplacer, casse).",
    )
    engine_location_magasin_id = fields.Many2one(
        "stock.location", string="Emplacement magasin",
        help="Magasin moteur (sous-ensembles reconditionnés rangés, réassort).",
    )
    engine_location_overflow_id = fields.Many2one(
        "stock.location", string="Emplacement tampon",
        help="Tampon des pièces excédentaires post-démontage.",
    )
