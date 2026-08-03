# -*- coding: utf-8 -*-
"""v19.0.38.168.0 (2026-06-08) — Lot D : nettoyage du code mort « chariot » du
sous-système SCAN (engine.scan.step / engine.scan.handler).

Les chariots logiciels (stock.package custom) ont été supprimés (v38.160). Le
sous-système scan gardait des OPTIONS MORTES qui ne pourraient plus jamais matcher
(un admin pouvait créer une étape non-testable ; le gate requires_chariot='yes' ne
matche jamais). On retire ici, en code, le SEUL deadcode chariot du scan :
  - engine.scan.step.barcode_type : valeur 'chariot' retirée ;
  - engine.scan.step.requires_chariot : CHAMP entier retiré (gate _step_matches
    mort : le contexte de scan n'a plus jamais de clé 'chariot') ;
  - engine.scan.step.action_type : valeurs open_chariot_wizard / assign_chariot /
    open_cart_to_warehouse_wizard retirées (wizards chariot supprimés Inc 2b).

CE pre-migrate (tourne AVANT la synchro schéma) :
  1. Purge DÉFENSIVEMENT les VUES STALE en DB référençant le champ supprimé
     `requires_chariot` (calque EXACT des pre-migrate 38.159 / 38.160 : token NU sur
     arch_db::text jsonb, restreint au module + model='engine.scan.step').
  2. DELETE les engine.scan.step MORTS (chariot) en DB : ceux dont
     barcode_type='chariot' OU requires_chariot='yes' OU action_type ∈ valeurs
     droppées. Ces étapes ne peuvent plus jamais matcher → suppression (anti-deadcode,
     évite qu'un selection-value droppé reste en base et casse une lecture stricte).
     Le seul résidu attendu = l'étape « réception magasin » seedée par
     res.company._ensure_engine_scan_steps_for_company (barcode_type='chariot',
     requires_chariot='yes') — désormais neutralisée (no-op). L'action « valider
     l'arrivée magasin » reste accessible via le dashboard magasin.

Le DROP COLUMN requires_chariot = post-migrate (tourne APRÈS la synchro schéma).
Pur SQL idempotent, DELETE défensifs (0 ligne si déjà absent).
"""
import logging

_logger = logging.getLogger(__name__)

MODULE = "octavize_check_engine"

# Tokens NUS des champs supprimés (vues stale éventuelles). `arch_db` est un jsonb
# en v19 → en ::text les guillemets sont ÉCHAPPÉS, on cible donc le token NU
# (convention maison, cf 38.159 / 38.160). `requires_chariot` est un nom custom
# distinct de tout champ gardé → aucun faux-match.
STALE_ARCH_TOKENS = (
    "requires_chariot",
)

# Valeurs action_type droppées (wizards chariot supprimés Inc 2b).
DEAD_ACTION_TYPES = (
    "open_chariot_wizard",
    "assign_chariot",
    "open_cart_to_warehouse_wizard",
)


def _table_exists(cr, table):
    cr.execute("SELECT to_regclass(%s)", (table,))
    return cr.fetchone()[0] is not None


def _column_exists(cr, table, column):
    cr.execute(
        """
        SELECT 1 FROM information_schema.columns
         WHERE table_name = %s AND column_name = %s
        """,
        (table, column),
    )
    return cr.fetchone() is not None


def migrate(cr, version):
    # ── 1) Purge des VUES STALE référençant `requires_chariot` (calque 38.159). ──
    purged_views = 0
    for token in STALE_ARCH_TOKENS:
        like = "%" + token + "%"
        cr.execute(
            """
            SELECT v.id FROM ir_ui_view v
             WHERE v.arch_db::text LIKE %s
               AND v.model = 'engine.scan.step'
               AND v.id IN (
                   SELECT res_id FROM ir_model_data
                    WHERE module = %s AND model = 'ir.ui.view'
               )
            """,
            (like, MODULE),
        )
        ids = tuple(r[0] for r in cr.fetchall())
        if not ids:
            _logger.info("[38.168] purge vues stale « %s » : 0 ligne(s).", token)
            continue
        cr.execute(
            "DELETE FROM ir_model_data WHERE model = 'ir.ui.view' AND res_id IN %s",
            (ids,),
        )
        cr.execute("DELETE FROM ir_ui_view WHERE id IN %s", (ids,))
        purged_views += len(ids)
        _logger.info(
            "[38.168] purge vues stale « %s » : %s vue(s) %s.",
            token, len(ids), list(ids),
        )

    # ── 2) DELETE les engine.scan.step chariot MORTS. ──
    if not _table_exists(cr, "engine_scan_step"):
        _logger.info("[38.168] table engine_scan_step absente : rien à purger.")
        return

    conditions = []
    params = []
    if _column_exists(cr, "engine_scan_step", "barcode_type"):
        conditions.append("barcode_type = 'chariot'")
    if _column_exists(cr, "engine_scan_step", "requires_chariot"):
        conditions.append("requires_chariot = 'yes'")
    if _column_exists(cr, "engine_scan_step", "action_type"):
        conditions.append("action_type IN %s")
        params.append(DEAD_ACTION_TYPES)

    if not conditions:
        _logger.info("[38.168] aucune colonne cible présente : rien à purger.")
        return

    where = " OR ".join(conditions)
    cr.execute(
        "SELECT id FROM engine_scan_step WHERE %s" % where, tuple(params)
    )
    dead_ids = tuple(r[0] for r in cr.fetchall())
    if not dead_ids:
        _logger.info("[38.168] aucune engine.scan.step chariot morte à supprimer.")
        return

    # Purge d'abord les pointeurs ir.model.data (xmlid) éventuels, puis les records.
    cr.execute(
        """
        DELETE FROM ir_model_data
         WHERE model = 'engine.scan.step' AND res_id IN %s
        """,
        (dead_ids,),
    )
    cr.execute("DELETE FROM engine_scan_step WHERE id IN %s", (dead_ids,))
    _logger.info(
        "[38.168] %s engine.scan.step chariot morte(s) supprimée(s) : %s.",
        len(dead_ids), list(dead_ids),
    )
