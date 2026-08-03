# Part of Octavize CHECK ENGINE.
"""v19.0.33.0.2 — Simplification post-décision Augustin (nuit 24/05).

L'archi "4 picking_types engine custom" (v33.0.0) a été simplifiée :
on revient à 1 SEUL picking_type "Cycle moteur" (PT 88 legacy renommé). Le
dispatch du custom v33 se fait désormais via `production.dossier_id`
(truthy = MO engine, falsy = MO standard) + le `engine_workflow_code` qui
est un compute dérivé de `dossier.type_OF`.

Ce fichier ne garde que le helper `_is_engine_company()` qui sert de garde
multi-company (le custom v33 n'agit que sur les MO de la company CHKEN
avec engine_workshop_enabled=True).

DROPS v33.0.2 :
- 4 fields M2O `engine_picking_type_<matching|es|garantie|usinage>_id`
- Méthode `_ensure_engine_workflow_picking_types_for_company`
- Méthode `_get_engine_picking_type_for_workflow`
- Override `_create_engine_stock_config`
- 4 séquences ir.sequence `engine.picking.type.<workflow>.<company_id>`
- Les 4 records stock.picking.type (id 96/97/98/99) seedés en post-init
  (drop par migration 19.0.33.0.2/post-migrate.py)
"""

from odoo import models


class ResCompany(models.Model):
    _inherit = "res.company"

    def _is_engine_company(self):
        """True si cette company est CHKEN (= atelier moteur activé).

        Garde multi-company utilisée par les dispatch checks dans
        mrp.workorder.button_start/finish pour éviter d'activer le custom
        sur les autres companies (ex: Flat Experts GmbH compta-only).
        """
        self.ensure_one()
        return bool(self.engine_workshop_enabled)
