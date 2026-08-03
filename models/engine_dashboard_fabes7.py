# -*- coding: utf-8 -*-
"""v19.0.36.13.0 (2026-05-29) — Sprint 6 FAB-ES-7 : suggestion réassort séries.

Méthode ADDITIVE sur engine.dashboard (fichier inherit séparé — on ne touche
PAS get_es_constructibility_data ni les 6489 lignes existantes). Croise :
  (a) seuils réassort moteur (stock.warehouse.orderpoint NATIF, catégorie moteur)
  (b) stock moteur recond dispo
  (c) inventaire pièces "à réparer" (stock.lot.repair_state='to_repair')
→ suggère au magasin de lancer des séries de rectif quand un moteur passe sous
son seuil. PAS d'auto-déclenche (le magasin décide). Affiché sub-view Magasin
Construct (le front lit ce payload — ajout front = incrément suivant si besoin,
la méthode est appelable telle quelle via ORM/MCP).

v19.0.36.62.0 — bascule du modèle custom engine.motor.replenishment (doublon)
vers les orderpoints natifs : le seuil = product_min_qty, la stratégie est
dérivée du trigger natif (auto → construction, manual → alerte seule). On filtre
les orderpoints sur la catégorie moteur (category_engine_motor).
"""
import logging

from odoo import api, models

_logger = logging.getLogger(__name__)


class EngineDashboardFabEs7(models.AbstractModel):
    # engine.dashboard est un AbstractModel — l'inherit DOIT l'être aussi,
    # sinon la méthode ne s'enregistre pas sur le modèle (méthode introuvable).
    _inherit = "engine.dashboard"

    @api.model
    def get_fabes7_replenishment_suggestions(self):
        """Retourne les suggestions de réassort moteur (FAB-ES-7).

        Liste de dicts : {variant_id, variant_name, threshold, qty_available,
        under_threshold, strategy, to_repair_parts_count}. Trié sous-seuil
        d'abord. Lecture seule, sans effet de bord.
        """
        company = self.env.company
        Lot = self.env["stock.lot"]
        repaired_pool = company.engine_location_repaired_ids

        # Orderpoints natifs sur les variantes de catégorie moteur (réassort
        # moteur recond). Le modèle custom engine.motor.replenishment a été
        # remplacé par ces orderpoints en v62.0.
        motor_cat = self.env.ref(
            "octavize_check_engine.category_engine_motor", raise_if_not_found=False
        )
        op_domain = [("company_id", "=", company.id)]
        if motor_cat:
            op_domain.append(("product_id.categ_id", "child_of", motor_cat.id))
        orderpoints = self.env["stock.warehouse.orderpoint"].search(op_domain)

        suggestions = []
        for op in orderpoints:
            variant = op.product_id
            if not variant:
                continue
            threshold = op.product_min_qty
            # trigger natif → sémantique métier custom historique.
            strategy = "auto_build" if op.trigger == "auto" else "alert_only"
            qty = (
                company._engine_qty_repaired_for_product(variant)
                if repaired_pool and hasattr(company, "_engine_qty_repaired_for_product")
                else variant.qty_available
            )
            under = qty < threshold
            to_repair_count = 0
            try:
                to_repair_count = Lot.search_count([
                    ("repair_state", "=", "to_repair"),
                    ("company_id", "in", [company.id, False]),
                ])
            except Exception:  # noqa: BLE001
                to_repair_count = 0
            suggestions.append({
                "variant_id": variant.id,
                "variant_name": variant.display_name,
                "threshold": threshold,
                "qty_available": qty,
                "under_threshold": under,
                "strategy": strategy,
                "to_repair_parts_count": to_repair_count,
                "suggestion": (
                    "Lancer une série de rectif / fabrication"
                    if under and strategy != "alert_only"
                    else ("Sous le seuil — alerte" if under else "OK")
                ),
            })
        suggestions.sort(key=lambda s: (not s["under_threshold"], s["variant_name"]))
        return suggestions
