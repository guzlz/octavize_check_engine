# -*- coding: utf-8 -*-
"""v19.0.38.159.0 (2026-06-08) — Retrait du cluster FLUX du code mort « chariot ».

Lot 3a de la refonte « code mort chariot » (logiciel stock.package). Les chariots
logiciels sont morts : l'isolation des pièces se fait par OWNER natif
(stock.move.restrict_partner_id / stock.quant.owner_id), les pièces restent au WIP.

Ce lot retire les CHAMPS + méthodes chariot du flux (modèles engine.refurbish.*,
engine.dossier(.es), stock.move, engine.stock.flow) et les références de vues :
  - engine.refurbish.order : package_id, magasin_package_id, chariot_quant_ids
  - engine.dossier         : chariot_matching_id, chariot_matching_quant_ids
  - stock.move             : engine_restrict_package_id, engine_qty_on_chariot
  - boutons / champs de vue : « Chariot » de l'OF, « chariot matching » du dossier,
    « Dissoudre chariot ES », engine_restrict_package_id.

Ce pre-migrate purge DÉFENSIVEMENT les VUES STALE en DB qui référenceraient encore
un de ces champs supprimés, pour éviter qu'une vue résiduelle ne casse la
validation combinée à l'upgrade (piège récurrent, cf
[[feedback_odoo19_drop_field_stale_view]]). Pur SQL idempotent, DELETE défensifs
(suppriment 0 ligne si déjà absent).

NB (PAS de DROP COLUMN ici) : l'archivage complet des packages chariot + le DROP
des colonnes (engine.refurbish.order.package_id / magasin_package_id,
engine.dossier.chariot_matching_id, stock.move.engine_restrict_package_id, …) est
réalisé par le Lot 3b (migration colonnes + archivage). Ici, on ne purge QUE les
vues stale, pour que `-u octavize_check_engine` passe.
"""
import logging

_logger = logging.getLogger(__name__)

MODULE = "octavize_check_engine"

# Tokens nus des champs/boutons SUPPRIMÉS. ATTENTION : `arch_db` est un jsonb en
# v19 → en `::text` les guillemets sont ÉCHAPPÉS (name=\"x\") donc un fragment
# 'name="x"' ne matche JAMAIS. On cible le token NU (convention maison, cf
# migrations 37.25/36.79). Tous ces tokens sont des noms custom distincts des
# champs chariot GARDÉS (chariot_es_id, chariot_es_quant_ids, chariot_extraction_id,
# chariot_ids = Lot 3b) → aucun faux-match. Les commentaires de vue contenant ces
# tokens ont été neutralisés dans les fichiers (sinon le form courant serait purgé
# puis recréé inutilement).
STALE_ARCH_TOKENS = (
    "action_dissolve_es_chariot",
    "show_button_dissolve_es_cart",
    "magasin_package_id",
    "chariot_quant_ids",
    "chariot_matching_quant_ids",
    "chariot_matching_id",
    "engine_restrict_package_id",
    "engine_qty_on_chariot",
)


def migrate(cr, version):
    purged = 0
    for token in STALE_ARCH_TOKENS:
        like = "%" + token + "%"
        # Vues du module (par ir_model_data) dont l'arch_db porte le token = nos
        # vues custom devenues stale (champ/bouton supprimé du modèle Python).
        # Une vue héritée stale est re-validée AVEC le form parent AVANT que son
        # fichier ne la recharge (piège ordre de chargement) → on la purge ici ;
        # si elle est encore définie dans un fichier, `-u` la recrée propre.
        cr.execute(
            """
            SELECT v.id FROM ir_ui_view v
             WHERE v.arch_db::text LIKE %s
               AND v.id IN (
                   SELECT res_id FROM ir_model_data
                    WHERE module = %s AND model = 'ir.ui.view'
               )
            """,
            (like, MODULE),
        )
        ids = tuple(r[0] for r in cr.fetchall())
        if not ids:
            _logger.info("[38.159] purge vues stale « %s » : 0 ligne(s).", token)
            continue
        # ir_model_data d'abord (référence générique res_id, pas de FK), puis la
        # vue (inherit_id ondelete=cascade gère les enfants stale éventuels).
        cr.execute(
            "DELETE FROM ir_model_data WHERE model = 'ir.ui.view' AND res_id IN %s",
            (ids,),
        )
        cr.execute("DELETE FROM ir_ui_view WHERE id IN %s", (ids,))
        purged += len(ids)
        _logger.info(
            "[38.159] purge vues stale « %s » : %s vue(s) %s.",
            token, len(ids), list(ids),
        )

    _logger.info(
        "[38.159] Lot 3a drop chariots (flux) : %s vue(s) stale purgée(s). "
        "DROP COLUMN + archivage packages = Lot 3b.",
        purged,
    )
