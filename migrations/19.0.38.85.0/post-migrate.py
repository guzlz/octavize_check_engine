# -*- coding: utf-8 -*-
"""v19.0.38.85.0 (2026-06-07) — tag transport sur la couverture garantie M9.

Pose product.template.warranty_cost_category = 'transport' (si vide) sur les
produits de transport / livraison, pour que l'indicateur d'aide à la décision
des lignes de devis GARANTIE remonte « couvert / hors couverture » selon le
palier du dossier (Start = transport NON couvert, Power = couvert).

Critère (l'un OU l'autre) :
  - une variante a un default_code commençant par "TRANSP-" ;
  - le template est rattaché à la catégorie « Livraison » (complete_name
    « Services / Livraison »).

Idempotent (ne réécrit pas une catégorie déjà posée) et défensif.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    try:
        Template = env["product.template"]
        if "warranty_cost_category" not in Template._fields:
            _logger.warning(
                "[85.0] warranty_cost_category absent de product.template, skip."
            )
            return

        templates = env["product.template"]

        # a) variante avec default_code TRANSP-*
        variants = env["product.product"].search(
            [("default_code", "=like", "TRANSP-%")]
        )
        templates |= variants.mapped("product_tmpl_id")

        # b) catégorie « Livraison » (complete_name « Services / Livraison »)
        livraison_categ = env.ref(
            "delivery.product_category_deliveries", raise_if_not_found=False
        )
        categ_domain = []
        if livraison_categ:
            categ_domain = [("categ_id", "child_of", livraison_categ.id)]
        else:
            categ_domain = [("categ_id.complete_name", "ilike", "Livraison")]
        templates |= Template.search(categ_domain)

        to_tag = templates.filtered(lambda t: not t.warranty_cost_category)
        if to_tag:
            to_tag.write({"warranty_cost_category": "transport"})
            _logger.info(
                "[85.0] warranty_cost_category='transport' posé sur %s "
                "template(s) transport/livraison.",
                len(to_tag),
            )
        else:
            _logger.info("[85.0] aucun template transport à tagger (déjà fait).")
    except Exception:  # pragma: no cover - défensif, ne jamais casser l'upgrade
        _logger.exception(
            "[85.0] échec du tag transport (non bloquant), ignoré."
        )
