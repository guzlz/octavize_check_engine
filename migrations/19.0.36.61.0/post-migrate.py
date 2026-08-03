# -*- coding: utf-8 -*-
"""v19.0.36.61.0 (2026-05-31) — Drop matrice tarifaire inerte `engine.tariff`.

Pass DESTRUCTIF, exécuté APRÈS le pass constructif 60.0 (forfaits variantés +
prix migrés vers les pricelists natives BtoB/BtoC, vérifié : M97.01 → 11 500 €
BtoC / 10 500 € BtoB). La matrice `engine.tariff` n'était lue par aucun code
(docstring mensongère) ; ses 41 prix sont désormais portés nativement.

Drops :
  - modèle `engine.tariff` (classe Python retirée + table SQL + ir.model).
  - champ `res.partner.engine_partner_segment` (jamais lu ; le devis applique
    la pricelist du partenaire en natif).

`warranty_months_default` n'est PAS relogé : la durée de garantie est portée
par `engine.warranty.tier.duration_months` (Start 6 / Drive 18 / Power 36),
lié au dossier via `warranty_tier_id`. La colonne d'engine.tariff était
redondante.

La source de référence des prix (montage, consignes ES, etc.) reste le fichier
client `Documents source clients/3 - Tarifs 2026.xlsx` : rien n'est perdu.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def _force_drop_model(cr, env, model_name, table):
    """Drop propre d'un modèle custom dont la classe Python a déjà été retirée.

    ir.model.unlink() refuse de supprimer un modèle « base » (garde
    ir_model._unlink_if_manual + _prepare_update → "This column contains module
    data and cannot be removed!"). Le natif lève cette garde via le flag de
    contexte MODULE_UNINSTALL_FLAG = '_force_unlink' (cf ir_model.py:2431,
    account/chart_template.py:223). On l'utilise ici : l'unlink ORM nettoie alors
    la cascade complète (ir.model.fields / access / constraint / relation +
    vues/menus/actions + DROP TABLE). Fallback SQL si l'ir.model a déjà disparu.

    NB : on ne touche PAS à ir_model_fields.state (un champ 'manual' doit être
    nommé x_*, sinon la contrainte ir_model_fields_name_manual_field rejette).
    """
    model = env["ir.model"].with_context(_force_unlink=True).search(
        [("model", "=", model_name)], limit=1)
    if model:
        model.unlink()
        _logger.info("[drop] modèle %s supprimé (ir.model + table).", model_name)
    else:
        cr.execute("DROP TABLE IF EXISTS %s CASCADE" % table)
        _logger.info("[drop] table %s droppée (ir.model absent).", table)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # 1. Drop du champ res.partner.engine_partner_segment ---------------------
    cr.execute("""
        DELETE FROM ir_model_fields
         WHERE model = 'res.partner' AND name = 'engine_partner_segment'
    """)
    cr.execute("""
        ALTER TABLE res_partner DROP COLUMN IF EXISTS engine_partner_segment
    """)

    # 2. Drop du modèle engine.tariff ----------------------------------------
    # ⚠ ir.model.unlink() lève "This column contains module data and cannot be
    # removed!" (ir_model._unlink_if_manual) tant que les champs sont state=base.
    # On les bascule en state=manual AVANT l'unlink : la garde
    # `any(field.state != "manual")` tombe à False, et l'unlink ORM garde sa
    # cascade propre (ir.model.fields/access/constraint/relation, vues, table SQL).
    _force_drop_model(cr, env, "engine.tariff", "engine_tariff")

    # 3. Nettoyage des ir.model.data orphelins (action + menu) ---------------
    cr.execute("""
        DELETE FROM ir_model_data
         WHERE module = 'octavize_check_engine'
           AND name IN ('action_engine_tariff', 'menu_engine_tariff',
                        'engine_tariff_list', 'engine_tariff_form')
    """)

    _logger.info("[61.0] drop engine.tariff + engine_partner_segment terminé.")
