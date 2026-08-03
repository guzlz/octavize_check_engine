# -*- coding: utf-8 -*-
"""Post-migrate v19.0.33.0.108 — Seed 3 booleans applicable_to_<type> sur
mrp.routing.workcenter + Wipe MO USINAGE existantes.

Phase A+B du plan giggly-kindling-wreath.md.

1. Seed les 3 booleans applicable_to_matching / _es / _garantie selon la
   logique miroir de v33.0.107 :
   - applicable_to_matching = True partout (workflow MATCHING déjà
     applicable de bout en bout)
   - applicable_to_es = True UNIQUEMENT si workcenter.code IN (VALO, SAND)
     (workflow ES s'arrête après diagnostic moteur cassé + sablage des
     pièces récupérables — pas de Rectif/Fab/CQ Final côté MO ES)
   - applicable_to_garantie = True partout (workflow proche MATCHING)

   ⚠ Cohérence avec le default Python (True) : pour ne pas casser le
   workflow ES existant, on doit FORCER False sur les ops non-VALO/SAND
   pour ES après que le default ait posé True.

2. Wipe les MO USINAGE existantes (Augustin 2026-05-25 : "tu as le droit
   de wipe les dossiers en cours si ils te gênent") — le format MO USINAGE
   change radicalement en Phase D (1 MO par engine.dossier.piece). Cancel
   + unlink les MO USINAGE en state draft/confirmed.

3. Recompute is_engine_bom (related/stored vers company.engine_workshop_enabled)
   pour seeder le store sur les BOM existantes.
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

ES_APPLICABLE_WC_CODES = ("VALO", "SAND")


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # ─── 1. Seed les 3 booleans applicable_to_<type> ──────────────────
    ops = env["mrp.routing.workcenter"].search([])
    _logger.info(
        "[v33.0.108 post] %s mrp.routing.workcenter à câbler.", len(ops),
    )
    # Default Python est True pour les 3 — on s'assure que les ops nouvelles
    # créées au reload du module aient True. Mais pour les ops EXISTANTES,
    # la colonne SQL vient juste d'être ajoutée par Odoo init et est
    # initialisée à NULL → on force True d'abord, puis on overide ES.
    if ops:
        ops.write({
            "applicable_to_matching": True,
            "applicable_to_es": True,
            "applicable_to_garantie": True,
        })
    # Override : ES applicable uniquement pour VALO / SAND. Tout le reste False.
    ops_es_off = ops.filtered(
        lambda o: (o.workcenter_id.code or "").upper() not in ES_APPLICABLE_WC_CODES
    )
    if ops_es_off:
        ops_es_off.write({"applicable_to_es": False})
    _logger.info(
        "[v33.0.108 post] Applicabilités câblées : MATCHING=%s/GARANTIE=%s "
        "ES=%s (workcenters %s).",
        len(ops), len(ops),
        len(ops) - len(ops_es_off), ES_APPLICABLE_WC_CODES,
    )

    # ─── 2. Wipe MO USINAGE existantes ────────────────────────────────
    # Phase D va refondre _ensure_usinage_production : 1 MO par
    # engine.dossier.piece, plus de product=Moteur ni de BOM moteur. Donc
    # toute MO USINAGE active doit être cancelée pour éviter des records
    # inconsistents au reload.
    mo_usinage = env["mrp.production"].search([
        ("dossier_id.type_OF", "=", "USINAGE"),
        ("state", "in", ("draft", "confirmed", "progress")),
    ])
    if mo_usinage:
        try:
            mo_usinage.action_cancel()
            _logger.info(
                "[v33.0.108 post] %s MO USINAGE cancelées (refonte v2).",
                len(mo_usinage),
            )
        except Exception as exc:  # noqa: BLE001
            _logger.warning(
                "[v33.0.108 post] action_cancel MO USINAGE a échoué : %s. "
                "Tentative unlink direct des MO en draft.",
                exc,
            )
            draft_only = mo_usinage.filtered(lambda p: p.state == "draft")
            if draft_only:
                try:
                    draft_only.unlink()
                except Exception as exc2:  # noqa: BLE001
                    _logger.error(
                        "[v33.0.108 post] unlink MO USINAGE draft a échoué : %s",
                        exc2,
                    )

    # ─── 3. Recompute is_engine_bom sur BOM existantes ────────────────
    # Le related store via company_id.engine_workshop_enabled est calculé
    # automatiquement par Odoo à l'init du field. Pour les BOM existantes,
    # on déclenche un recompute explicite via SQL pour fiabilité.
    cr.execute(
        """
        UPDATE mrp_bom b
        SET is_engine_bom = COALESCE(c.engine_workshop_enabled, FALSE)
        FROM res_company c
        WHERE b.company_id = c.id;
        """
    )
    cr.execute(
        "UPDATE mrp_bom SET is_engine_bom = FALSE WHERE company_id IS NULL;"
    )
    _logger.info("[v33.0.108 post] is_engine_bom rétabli sur toutes les BOM.")
