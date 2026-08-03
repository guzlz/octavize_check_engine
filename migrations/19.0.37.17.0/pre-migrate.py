# -*- coding: utf-8 -*-
"""v19.0.37.17.0 (2026-06-02) — Cluster refonte : DROP engine.process.template/.step.

La génération des WO est désormais 100% NATIVE depuis le routing de la BOM
(operation_id), seedé par une spec self-contained (mrp.bom._ENGINE_ROUTING_SPEC).
Le modèle engine.process.template/.step + le champ engine_launch_step_id
(mrp.workorder / mrp.production, M2o → step) sont SUPPRIMÉS.

Pré-migrate (ordre critique) :
  1. Supprimer les vues stale référençant le modèle (sinon FieldError à la
     validation combinée de l'arch DB stale — piège
     feedback_odoo19_drop_field_stale_view).
  2. Drop FK + colonnes engine_launch_step_id (la cible est droppée) AVANT
     que le table de step ne disparaisse.
  3. Drop les tables + ir.model.data + ir.model du modèle.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return

    # 1. Vues stale (xmlid + model + arch_db like).
    cr.execute(
        """
        DELETE FROM ir_ui_view
        WHERE model IN ('engine.process.template', 'engine.process.template.step')
           OR arch_db::text LIKE '%%engine.process.template%%'
        """
    )
    _logger.info("[v37.17.0] vues stale process.template supprimées (%s).", cr.rowcount)

    # 2. FK + colonnes engine_launch_step_id (cible droppée).
    for table in ("mrp_workorder", "mrp_production"):
        cr.execute(
            "ALTER TABLE %s DROP COLUMN IF EXISTS engine_launch_step_id CASCADE"
            % table
        )
    _logger.info("[v37.17.0] colonnes engine_launch_step_id droppées (mrp_workorder/production).")

    # 3. Tables + métadonnées du modèle (CASCADE pour les rel M2M dep/serie).
    cr.execute("DROP TABLE IF EXISTS engine_process_step_dep_rel CASCADE")
    cr.execute("DROP TABLE IF EXISTS engine_process_template_step CASCADE")
    cr.execute("DROP TABLE IF EXISTS engine_process_template CASCADE")
    cr.execute(
        """
        DELETE FROM ir_model_data
        WHERE model IN ('engine.process.template', 'engine.process.template.step')
           OR (model = 'ir.model.fields' AND name LIKE '%%engine_launch_step_id%%')
        """
    )
    cr.execute(
        """
        DELETE FROM ir_model_fields
        WHERE model IN ('mrp.workorder', 'mrp.production')
          AND name = 'engine_launch_step_id'
        """
    )
    cr.execute(
        "DELETE FROM ir_model WHERE model IN "
        "('engine.process.template', 'engine.process.template.step')"
    )
    _logger.info("[v37.17.0] modèle engine.process.template/.step supprimé.")
