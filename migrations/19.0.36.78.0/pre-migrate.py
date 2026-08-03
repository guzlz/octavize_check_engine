# -*- coding: utf-8 -*-
"""v19.0.36.78.0 (2026-05-31) — Déplacement chariot : SOURCE UNIQUE = le step.

Les champs engine_chariot_dest_at_start / _at_finish /
engine_require_manual_validation_at_finish sont retirés de
mrp.routing.workcenter (doublon des mêmes champs sur
engine.process.template.step — audit A11). Le mouvement du chariot est désormais
lu UNIQUEMENT sur le step (mrp.workorder._engine_launch_step), mécanisme de
mouvement inchangé (write natif chariot.location_id).

Pré-migration (les colonnes routing existent encore, le modèle Python n'est pas
rechargé) :
  1. RECOPIE les destinations chariot des ex-ops RECTIF / FAB vers les steps
     correspondants (par rôle). Les steps Démontage/Sablage/Fab portaient déjà
     leurs valeurs (migr 67) ; seuls les steps RECTIF étaient vides (les ops
     rectif n'étaient pas moteur-level). COALESCE = ne réécrit pas un step déjà
     renseigné (idempotent).
  2. DROP des colonnes orphelines sur mrp_routing_workcenter.

Préserve le comportement runtime (mêmes locations, source déplacée op -> step).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

_ROUTING = "mrp_routing_workcenter"
_COLS = (
    "engine_chariot_dest_at_start",
    "engine_chariot_dest_at_finish",
    "engine_require_manual_validation_at_finish",
)


def _col_exists(cr, col):
    cr.execute(
        """SELECT 1 FROM information_schema.columns
            WHERE table_name=%s AND column_name=%s""",
        (_ROUTING, col),
    )
    return bool(cr.fetchone())


def migrate(cr, version):
    # 0. Supprimer les vues STALE qui référencent encore engine_chariot_dest_*
    #    sur un modèle != step (mrp.bom operations + routing applicability).
    #    Sinon la validation de vue COMBINÉE (ex mrp.bom.form.inherit.oct_bom_
    #    structure, chargée AVANT mrp_bom_views.xml) échoue sur l'arch stale
    #    avant que le XML propre ne la rafraîchisse (piège ordre de chargement,
    #    cf brief). Elles sont recréées proprement depuis le XML au chargement
    #    du module (xmlids présents dans mrp_bom_views.xml / mrp_routing_*).
    env = api.Environment(cr, SUPERUSER_ID, {})
    stale = env["ir.ui.view"].search([
        ("model", "!=", "engine.process.template.step"),
        "|", "|",
        ("arch_db", "like", "engine_chariot_dest_at_start"),
        ("arch_db", "like", "engine_chariot_dest_at_finish"),
        ("arch_db", "like", "engine_require_manual_validation_at_finish"),
    ])
    if stale:
        _logger.info(
            "[78.0] suppression %s vue(s) stale réf. champ chariot routing "
            "(recréées depuis XML propre) : %s", len(stale), stale.ids,
        )
        stale.unlink()

    if not _col_exists(cr, "engine_chariot_dest_at_start"):
        _logger.info("[78.0] colonnes chariot déjà absentes du routing — skip.")
        return

    # 1a. Valeurs représentatives RECTIF (op rectif avec start ET finish).
    cr.execute(
        """SELECT engine_chariot_dest_at_start, engine_chariot_dest_at_finish
             FROM mrp_routing_workcenter
            WHERE engine_is_rectif_op = TRUE
              AND engine_chariot_dest_at_start IS NOT NULL
              AND engine_chariot_dest_at_finish IS NOT NULL
            LIMIT 1"""
    )
    rect = cr.fetchone()

    # 1b. Valeurs représentatives FAB (op non-rectif live avec start ET finish
    #     = op 52 ; les ops de la BOM archivée n'ont qu'un seul côté renseigné).
    cr.execute(
        """SELECT engine_chariot_dest_at_start, engine_chariot_dest_at_finish
             FROM mrp_routing_workcenter
            WHERE COALESCE(engine_is_rectif_op, FALSE) = FALSE
              AND engine_chariot_dest_at_start IS NOT NULL
              AND engine_chariot_dest_at_finish IS NOT NULL
            LIMIT 1"""
    )
    fab = cr.fetchone()

    if rect:
        cr.execute(
            """UPDATE engine_process_template_step
                  SET engine_chariot_dest_at_start =
                        COALESCE(engine_chariot_dest_at_start, %s),
                      engine_chariot_dest_at_finish =
                        COALESCE(engine_chariot_dest_at_finish, %s)
                WHERE step_role IN ('rectif_culasse_b1','rectif_culasse_b2',
                                    'rectif_bloc','rectif_autre')""",
            (rect[0], rect[1]),
        )
        _logger.info("[78.0] chariot dest RECTIF copiés sur les steps : %s", rect)
    else:
        _logger.warning("[78.0] aucune op rectif source — steps rectif non peuplés.")

    if fab:
        cr.execute(
            """UPDATE engine_process_template_step
                  SET engine_chariot_dest_at_start =
                        COALESCE(engine_chariot_dest_at_start, %s),
                      engine_chariot_dest_at_finish =
                        COALESCE(engine_chariot_dest_at_finish, %s)
                WHERE step_role = 'fab_moteur'""",
            (fab[0], fab[1]),
        )
        _logger.info("[78.0] chariot dest FAB copiés sur les steps : %s", fab)

    # 2. Drop des colonnes orphelines du routing (le modèle ne les porte plus).
    for col in _COLS:
        cr.execute("ALTER TABLE %s DROP COLUMN IF EXISTS %s" % (_ROUTING, col))
    _logger.info("[78.0] colonnes chariot droppées de mrp_routing_workcenter.")
