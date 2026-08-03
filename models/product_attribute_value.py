# -*- coding: utf-8 -*-
"""v19.0.36.60.0 (2026-05-31) — Hook auto-variante forfait par code moteur.

Quand un nouveau code moteur est ajouté à l'attribut natif "Code Moteur
Porsche", on l'ajoute automatiquement aux lignes d'attribut des forfaits
(reconditionnement MATCHING, échange standard ES, montage) → Odoo génère la
variante de forfait correspondante. L'admin n'a donc pas à penser à créer la
variante de forfait à la main quand il déclare un nouveau moteur (décision
Augustin 2026-05-31).

Les forfaits cibles sont identifiés par leurs xmlids stables. Le helper est
défensif : pas de crash si un forfait n'existe pas (env headless, install
partielle).
"""
import logging

from odoo import api, models

_logger = logging.getLogger(__name__)

ATTR_NAME = "Code Moteur Porsche"

# Templates forfait variantés par code moteur (xmlids stables).
_FORFAIT_XMLIDS = (
    "octavize_check_engine.product_service_reconditionnement_product_template",
    "octavize_check_engine.product_service_reprise_moteur_product_template",
    "octavize_check_engine.product_service_montage_product_template",
)


class ProductAttributeValue(models.Model):
    _inherit = "product.attribute.value"

    def _engine_propagate_to_forfaits(self):
        """Ajoute les valeurs (code moteur) aux attribute_lines des forfaits."""
        code_attr = self.env["product.attribute"].search(
            [("name", "=", ATTR_NAME)], limit=1)
        if not code_attr:
            return
        targets = self.filtered(lambda v: v.attribute_id == code_attr)
        if not targets:
            return
        for xmlid in _FORFAIT_XMLIDS:
            tmpl = self.env.ref(xmlid, raise_if_not_found=False)
            if not tmpl:
                continue
            line = tmpl.attribute_line_ids.filtered(
                lambda l: l.attribute_id == code_attr)
            if not line:
                # Le forfait n'a pas encore l'attribut (avant migration 60.0) :
                # on ne force pas ici, la migration s'en charge.
                continue
            missing = targets - line.value_ids
            if missing:
                line.write({"value_ids": [(4, v.id) for v in missing]})
                tmpl._create_variant_ids()
                _logger.info(
                    "[forfait auto-variante] %s : +%s code(s) moteur.",
                    tmpl.name, len(missing),
                )

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._engine_propagate_to_forfaits()
        return records
