"""v19.0.32.0.10 — Création sous-location "Zone de valorisation/réception".

Décision Augustin 2026-05-24 : le moteur reçu n'est PAS encore en zone
démontage à la réception physique. Il est en zone d'accueil "réception",
puis transite vers "démontage" au start du WO Valorisation.

Ce script :
  1. Pour chaque company avec engine_workshop_enabled : crée la sous-location
     `Zone de valorisation/réception` (internal, sous le parent de l'ancienne
     location de réparation = parent de "démontage").
  2. Déplace le flag is_engine_repair_location depuis l'ancienne location
     (souvent "démontage" ou "Engines Under Repair") vers la nouvelle.
  3. Met à jour res.company.engine_location_repair_id.
  4. Repointe les pickings de réception non validés (state in draft/
     confirmed/assigned) et leurs moves vers la nouvelle location.

Idempotent : si la sous-location existe déjà, no-op.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})

    Company = env["res.company"]
    Location = env["stock.location"]
    Picking = env["stock.picking"]
    Move = env["stock.move"]

    companies = Company.search([("engine_workshop_enabled", "=", True)])
    for company in companies:
        disassembly = company.engine_location_disassembly_bench_id
        if not disassembly:
            _logger.info(
                "[v32.0.10] Company %s : engine_location_disassembly_bench_id "
                "vide — skip création réception.",
                company.name,
            )
            continue

        zone_valorisation = disassembly.location_id
        if not zone_valorisation:
            _logger.info(
                "[v32.0.10] Company %s : pas de parent pour le banc démontage "
                "(id=%s) — skip création réception.",
                company.name, disassembly.id,
            )
            continue

        # Cherche une sous-location "réception" existante sous Zone de valorisation
        reception = Location.search(
            [
                ("company_id", "=", company.id),
                ("location_id", "=", zone_valorisation.id),
                ("name", "=", "réception"),
                ("usage", "=", "internal"),
            ],
            limit=1,
        )
        if not reception:
            reception = Location.create({
                "name": "réception",
                "usage": "internal",
                "location_id": zone_valorisation.id,
                "company_id": company.id,
                "active": True,
                "is_engine_repair_location": True,
            })
            _logger.info(
                "[v32.0.10] Company %s : créé location 'réception' id=%s sous %s.",
                company.name, reception.id, zone_valorisation.display_name,
            )
        else:
            # Idempotence : s'assurer que le flag est posé.
            if not reception.is_engine_repair_location:
                reception.is_engine_repair_location = True

        # Retire le flag des autres locations qui l'avaient sur cette company
        # (sauf la nouvelle "réception" elle-même).
        old_flagged = Location.search([
            ("company_id", "=", company.id),
            ("is_engine_repair_location", "=", True),
            ("id", "!=", reception.id),
        ])
        if old_flagged:
            old_flagged.write({"is_engine_repair_location": False})
            _logger.info(
                "[v32.0.10] Company %s : retiré is_engine_repair_location de %s "
                "ancienne(s) location(s) : %s",
                company.name,
                len(old_flagged),
                ", ".join(old_flagged.mapped("display_name")),
            )

        # Repointe engine_location_repair_id sur la nouvelle.
        if company.engine_location_repair_id != reception:
            company.engine_location_repair_id = reception.id
            _logger.info(
                "[v32.0.10] Company %s : engine_location_repair_id => id=%s.",
                company.name, reception.id,
            )

        # Repointe les pickings de réception NON validés (draft/confirmed/
        # assigned) vers la nouvelle dest. Les pickings done ne sont pas
        # touchés (déjà historiques, ne pas réécrire).
        old_dest_ids = old_flagged.ids if old_flagged else []
        if old_dest_ids:
            pickings_to_repoint = Picking.search([
                ("company_id", "=", company.id),
                ("is_motor_reception", "=", True),
                ("state", "in", ["draft", "confirmed", "assigned", "waiting"]),
                ("location_dest_id", "in", old_dest_ids),
            ])
            if pickings_to_repoint:
                pickings_to_repoint.write({"location_dest_id": reception.id})
                _logger.info(
                    "[v32.0.10] Company %s : repointé %s picking(s) de réception "
                    "sur la nouvelle dest réception.",
                    company.name, len(pickings_to_repoint),
                )
                # Repoint aussi les moves liés à ces pickings
                moves = Move.search([
                    ("picking_id", "in", pickings_to_repoint.ids),
                    ("location_dest_id", "in", old_dest_ids),
                    ("state", "not in", ["done", "cancel"]),
                ])
                if moves:
                    moves.write({"location_dest_id": reception.id})
