# -*- coding: utf-8 -*-
"""v19.0.36.80.0 (2026-05-31) — Routing = ressource pure : DROP de tous les
champs custom de mrp.routing.workcenter (source unique = le process template).

Décision Augustin 2026-05-31 : un seul endroit pour paramétrer le process =
engine.process.template.step. On retire de mrp.routing.workcenter :
  - engine_control_type_id / engine_require_qc_to_finish  → portés par le step
  - engine_is_rectif_op / engine_rectif_subassembly       → dérivés du step_role
    (champs calculés mrp.workorder.is_rectif_workorder / engine_rectif_subassembly)
  - engine_check_replace_lots_at_start                    → porté par le step
  - applicable_to_matching/_es/_garantie                  → SUPPRIMÉS

Pré-migration (colonnes encore présentes, modèle Python pas rechargé) :
  1. Supprime les vues STALE référençant ces champs (sinon ParseError de
     validation combinée avant rafraîchissement XML — piège ordre de chargement).
  2. RECOPIE le type de CQ + gate des ops RECTIF vers les steps rectif
     correspondants (la migration 67 n'avait copié que les ops moteur-level ;
     les steps Fab ont déjà leurs valeurs). Préserve le CQ rectif.
  3. DROP des 8 colonnes orphelines.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

_ROUTING = "mrp_routing_workcenter"
_DROP_COLS = (
    "engine_control_type_id",
    "engine_require_qc_to_finish",
    "engine_is_rectif_op",
    "engine_rectif_subassembly",
    "engine_check_replace_lots_at_start",
    "applicable_to_matching",
    "applicable_to_es",
    "applicable_to_garantie",
)
# subassembly de l'op rectif -> rôles de step à alimenter
_SUB_TO_STEP_ROLES = {
    "culasse": ("rectif_culasse_b1", "rectif_culasse_b2"),
    "bloc": ("rectif_bloc",),
    "vilo": ("rectif_vilo",),
}


def _col_exists(cr, col):
    cr.execute(
        """SELECT 1 FROM information_schema.columns
            WHERE table_name=%s AND column_name=%s""",
        (_ROUTING, col),
    )
    return bool(cr.fetchone())


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # 1. Vues stale (records supprimés du XML + toute vue réf. un champ droppé
    #    sur un modèle != step) → suppression avant validation.
    for xmlid in (
        "octavize_check_engine.view_mrp_bom_form_engine_three_tabs",
        "octavize_check_engine.mrp_routing_workcenter_form_engine_applicability",
    ):
        v = env.ref(xmlid, raise_if_not_found=False)
        if v:
            _logger.info("[80.0] suppression vue %s (id %s).", xmlid, v.id)
            v.unlink()
    dom = ["!", ("model", "=", "engine.process.template.step")]
    ors = []
    for col in _DROP_COLS:
        ors.append(("arch_db", "like", col))
    dom += ["|"] * (len(ors) - 1) + ors
    stale = env["ir.ui.view"].search(dom)
    if stale:
        _logger.info("[80.0] suppression %s vue(s) stale réf. champ custom op : %s",
                     len(stale), stale.ids)
        stale.unlink()

    if not _col_exists(cr, "engine_is_rectif_op"):
        _logger.info("[80.0] colonnes custom op déjà absentes — copie/drop skip.")
        return

    # 2. Copie CQ (control_type + gate) des ops RECTIF vers les steps rectif.
    for sub, roles in _SUB_TO_STEP_ROLES.items():
        cr.execute(
            """SELECT engine_control_type_id, engine_require_qc_to_finish
                 FROM mrp_routing_workcenter
                WHERE engine_rectif_subassembly = %s
                  AND engine_control_type_id IS NOT NULL
                LIMIT 1""",
            (sub,),
        )
        row = cr.fetchone()
        if not row:
            continue
        ct_id, req_qc = row
        cr.execute(
            """UPDATE engine_process_template_step
                  SET engine_control_type_id =
                        COALESCE(engine_control_type_id, %s),
                      engine_require_qc_to_finish = %s
                WHERE step_role = ANY(%s)
                  AND engine_control_type_id IS NULL""",
            (ct_id, bool(req_qc), list(roles)),
        )
        _logger.info("[80.0] CQ rectif %s (ct=%s, qc=%s) copié sur steps %s",
                     sub, ct_id, req_qc, roles)

    # 3. Drop des colonnes orphelines.
    for col in _DROP_COLS:
        cr.execute("ALTER TABLE %s DROP COLUMN IF EXISTS %s" % (_ROUTING, col))
    _logger.info("[80.0] %s colonnes custom droppées de mrp_routing_workcenter.",
                 len(_DROP_COLS))
