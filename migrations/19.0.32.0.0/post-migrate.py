"""v19.0.32.0.0 — WIPE COMPLET transactionnel CHKEN (validé user).

Refonte majeure du mécanisme de transfert chariot atelier (réimplémentation
propre du `stock.package_level` Odoo natif supprimé en 19) + scrap groupé.

User a validé un wipe total des données transactionnelles CHKEN
(dossiers, MO, lots, quants, pickings, sessions CQ) pour repartir d'une
base 100% saine sans résidus des fix successifs v55-v65. Préserve : BOM,
config, locations, picking types, workcenters, routings, chariots
(remis à state='available').

Pas de backup demandé (staging only).
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    # ── 1. Pré-clear FK des quants pointant vers lots à supprimer ────
    cr.execute(
        "UPDATE stock_quant SET lot_id = NULL "
        "WHERE lot_id IN (SELECT id FROM stock_lot WHERE company_id = 3)"
    )
    cr.execute(
        "UPDATE stock_move_line SET lot_id = NULL "
        "WHERE lot_id IN (SELECT id FROM stock_lot WHERE company_id = 3)"
    )

    # ── 2. CQ sessions + lines + measures ────────────────────────────
    cr.execute(
        "DELETE FROM engine_control_measure WHERE line_id IN ("
        "SELECT id FROM engine_control_line WHERE company_id = 3"
        ")"
    )
    cr.execute("DELETE FROM engine_control_line WHERE company_id = 3")
    cr.execute("DELETE FROM engine_control_session WHERE company_id = 3")

    # ── 3. WO + unbuild (avant MO) ───────────────────────────────────
    cr.execute(
        "DELETE FROM mrp_workorder WHERE production_id IN ("
        "SELECT id FROM mrp_production WHERE company_id = 3"
        ")"
    )
    cr.execute("DELETE FROM mrp_unbuild WHERE company_id = 3")

    # ── 4. Stock pickings + moves + lines (avant MO car FK move→MO) ──
    # L'ordre est CRITIQUE : stock_move_line → stock_move → stock_picking
    # → mrp_production. Sinon FK violations.
    # Important : on cible par company_id=3 ET aussi par move/picking_id
    # CHKEN (cas cross-company avec move_line.company_id NULL).
    cr.execute("""
        DELETE FROM stock_move_line
        WHERE company_id = 3
           OR picking_id IN (SELECT id FROM stock_picking WHERE company_id = 3)
           OR move_id IN (SELECT id FROM stock_move WHERE company_id = 3)
    """)
    cr.execute("""
        DELETE FROM stock_move
        WHERE company_id = 3
           OR picking_id IN (SELECT id FROM stock_picking WHERE company_id = 3)
           OR production_id IN (SELECT id FROM mrp_production WHERE company_id = 3)
    """)
    cr.execute("DELETE FROM stock_picking WHERE company_id = 3")

    # ── 5. MO (après les moves orphelines) ───────────────────────────
    cr.execute("DELETE FROM mrp_production WHERE company_id = 3")

    # ── 6. Account + Sale ────────────────────────────────────────────
    cr.execute("DELETE FROM account_move_line WHERE company_id = 3")
    cr.execute("DELETE FROM account_move WHERE company_id = 3")
    cr.execute("DELETE FROM sale_order_line WHERE company_id = 3")
    cr.execute("DELETE FROM sale_order WHERE company_id = 3")

    # ── 7. Tables engine_* avec FK RESTRICT vers stock_lot ───────────
    # v19.0.32.0.1 — audit FK révélé : ces tables ont delete_rule=RESTRICT
    # sur lot_id, donc DELETE stock_lot échouerait si des records y
    # subsistent. On les wipe avant.
    cr.execute("""
        DELETE FROM engine_checklist_lot_operation
        WHERE lot_id IN (SELECT id FROM stock_lot WHERE company_id = 3)
    """)
    cr.execute("""
        DELETE FROM engine_component_provenance
        WHERE lot_id IN (SELECT id FROM stock_lot WHERE company_id = 3)
           OR motor_lot_id IN (SELECT id FROM stock_lot WHERE company_id = 3)
           OR dossier_id IN (SELECT id FROM engine_dossier WHERE company_id = 3)
    """)

    # ── 8. Dossiers + state history ──────────────────────────────────
    # engine_state_history n'a que lot_id (NOT NULL). On filtre via lot
    # CHKEN. Cohérent avec étape 9 qui supprime les lots.
    cr.execute("""
        DELETE FROM engine_state_history
        WHERE lot_id IN (SELECT id FROM stock_lot WHERE company_id = 3)
    """)
    # engine_dossier_piece a CASCADE sur dossier_id mais SET NULL sur
    # lot_id et production_id. Le CASCADE va auto-cleaner lors du
    # DELETE engine_dossier ci-dessous.
    cr.execute("DELETE FROM engine_dossier WHERE company_id = 3")

    # ── 9. Lots + quants CHKEN (wipe COMPLET, y compris NEUF-INIT) ───
    # Validé user : "on peut supprimer toutes les données de quantités en
    # stock". Le préload NEUF-INIT sera reset, à re-seeder manuellement
    # post-deploy si besoin pour le E2E suivant.
    cr.execute("DELETE FROM stock_quant WHERE company_id = 3")
    cr.execute("DELETE FROM stock_lot WHERE company_id = 3")

    # ── 10. Reset chariots à 'available' sans dossier ni lot ─────────
    # Préserve les chariots (config), juste reset leur état pour
    # repartir propre. Table stock.package = stock_package en SQL.
    cr.execute("""
        UPDATE stock_package
        SET state = 'available',
            engine_lot_id = NULL,
            dossier_id = NULL
        WHERE company_id = 3
    """)
    reset_chariots = cr.rowcount

    _logger.info(
        "[v19.0.32.0.0] Wipe complet CHKEN terminé — base prête pour test "
        "E2E avec nouveau service transfert chariot. %s chariots remis à "
        "available.",
        reset_chariots,
    )

    # ── 11. Création du picking type "Scrap dossier moteur" ──────────
    # Sur WH CHKEN auto-détectée. Pas seedable en XML car warehouse_id
    # doit pointer sur la WH CHKEN qui n'a pas de XML ID stable.
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    wh_chken = env["stock.warehouse"].search(
        [("company_id", "=", 3)], limit=1,
    )
    if not wh_chken:
        _logger.warning(
            "[v32.0.0] WH CHKEN introuvable — skip création picking type scrap."
        )
        return
    # Idempotent : skip si déjà créé.
    existing = env["stock.picking.type"].search([
        ("warehouse_id", "=", wh_chken.id),
        ("sequence_code", "=", "SCRAP-DOSSIER"),
    ], limit=1)
    if existing:
        _logger.info(
            "[v32.0.0] Picking type 'Scrap dossier moteur' déjà existant "
            "(id=%s) sur WH CHKEN.", existing.id,
        )
        # Pose l'XML ID si manquant.
        env["ir.model.data"]._update_xmlids([{
            "xml_id": "octavize_check_engine.picking_type_engine_scrap",
            "record": existing,
            "noupdate": True,
        }], update=True)
        return
    # Banc démontage = src par défaut (location CHKEN).
    banc_demontage = env.ref(
        "octavize_check_engine.location_banc_demontage",
        raise_if_not_found=False,
    )
    if not banc_demontage:
        _logger.warning(
            "[v32.0.0] location_banc_demontage introuvable — skip création "
            "picking type scrap."
        )
        return
    pt = env["stock.picking.type"].create({
        "name": "Scrap dossier moteur",
        "code": "internal",
        "sequence_code": "SCRAP-DOSSIER",
        "warehouse_id": wh_chken.id,
        "company_id": 3,
        "default_location_src_id": banc_demontage.id,
        "default_location_dest_id": banc_demontage.id,
    })
    env["ir.model.data"]._update_xmlids([{
        "xml_id": "octavize_check_engine.picking_type_engine_scrap",
        "record": pt,
        "noupdate": True,
    }], update=True)
    _logger.info(
        "[v32.0.0] Picking type 'Scrap dossier moteur' créé id=%s sur WH "
        "CHKEN (XML ID posé).",
        pt.id,
    )
