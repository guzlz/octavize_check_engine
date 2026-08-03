# -*- coding: utf-8 -*-
"""v19.0.36.88.0 (2026-05-31) — Débloque le piège « vue stale » introduit par
le renommage de champ stock.quant.engine_repair_state -> engine_verdict (v86).

Symptôme : ParseError au -u sur views/mrp_workorder_engine_control_views.xml:16.
Cause : la form mrp.production en base (vue mrp.view.form) référence encore
`engine_repair_state` (champ supprimé). Or mrp_workorder_engine_control_views
est validée AVANT que mrp_production_views ne soit ré-écrite → la validation
combinée de la form mrp.production voit l'ancien arch stale avec un champ qui
n'existe plus → ParseError → tout le -u rollback → la vue n'est jamais mise à
jour → boucle infinie. cf memory/feedback_odoo19_drop_field_stale_view.md.

Fix : on remplace `engine_repair_state` par `engine_verdict` dans l'arch des
vues AVANT le chargement (pre-migrate). SQL direct (pas d'ORM) pour ne
déclencher aucune validation pendant la migration. arch_db est un jsonb en
Odoo 19 → cast text + regexp_replace + cast jsonb.

⚠ regexp_replace AVEC garde `([^_])` : il ne faut PAS toucher le champ
`engine_repair_state_target` (stock.location, étagères magasin) qui contient
`engine_repair_state` en préfixe. On ne remplace que `engine_repair_state`
suivi d'un caractère NON-underscore (`"`, espace, `=`…). Idempotent.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute(r"""
        UPDATE ir_ui_view
           SET arch_db = regexp_replace(
                   arch_db::text,
                   'engine_repair_state([^_])', 'engine_verdict\1', 'g')::jsonb
         WHERE arch_db::text ~ 'engine_repair_state[^_]'
    """)
    _logger.info("[88.0] %s vue(s) stale scrubée(s) (engine_repair_state "
                 "-> engine_verdict).", cr.rowcount)
