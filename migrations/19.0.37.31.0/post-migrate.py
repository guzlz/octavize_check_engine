# -*- coding: utf-8 -*-
"""v19.0.37.31.0 — Codification du nettoyage stock (refonte emplacements 2026-06-02).

POST-migrate : applique de façon IDEMPOTENTE et PROD-SAFE l'état stock propre
mis en place sur staging le 2026-06-02 (archive, jamais de delete) :

  1. Emplacement scrap (« Rebut / Scrap ») : flag natif `scrap_location=True`
     + `company.engine_location_rebut_id` pointe dessus (le rebut = le scrap,
     pas un emplacement interne dédié — décision Augustin 2026-06-02).
  2. Étagères magasin « rectifié » culasse/bloc : ré-activées (matrice
     type × état cohérente : à-rectifier / rectifié pour culasse et bloc).
  3. Types d'opérations résidu multi-OF (Sablage / Rectification /
     Transferts chariot) : archivés — en single-OF il n'y a qu'UN OF
     « reconditionnement moteur » qui porte tous les WO.
  4. Type d'opération OF : renommé « OF reconditionnement moteur ».
  5. Règle d'achat (Buy) : destination = Magasin (les pièces achetées
     arrivent au magasin + putaway par catégorie).

Tout est résolu par critère (sequence_code / tags / action), pas par id, donc
rejouable et applicable sur n'importe quelle base. No-op sur staging (déjà fait).
"""
import logging

_logger = logging.getLogger(__name__)

_MULTI_OF_SEQUENCE_CODES = ("SABL", "RECT", "INT/CHARIOT")


def migrate(cr, version):
    from odoo import SUPERUSER_ID, api

    env = api.Environment(cr, SUPERUSER_ID, {})
    Location = env["stock.location"]
    PickingType = env["stock.picking.type"]
    Rule = env["stock.rule"]

    for company in env["res.company"].search([]):
        warehouse = env["stock.warehouse"].search(
            [("company_id", "=", company.id)], order="sequence,id", limit=1
        )
        magasin = company.engine_location_magasin_id
        if not (warehouse and magasin):
            continue  # pas une company atelier

        # 1. Emplacement scrap = rebut.
        scrap = Location.search(
            [
                ("company_id", "=", company.id),
                ("is_engine_scrap_location", "=", True),
            ],
            limit=1,
        ) or Location.search(
            [
                ("company_id", "=", company.id),
                ("name", "=", "Rebut / Scrap"),
            ],
            limit=1,
        )
        if scrap:
            if not scrap.scrap_location:
                scrap.scrap_location = True
            if company.engine_location_rebut_id != scrap:
                company.engine_location_rebut_id = scrap.id

        # 2. Étagères rectifié culasse/bloc actives.
        shelves = Location.with_context(active_test=False).search(
            [
                ("id", "child_of", magasin.id),
                ("engine_subassembly_type", "in", ["culasse", "bloc"]),
                ("engine_repair_state_target", "=", "repaired"),
            ]
        )
        to_activate = shelves.filtered(lambda loc: not loc.active)
        if to_activate:
            to_activate.write({"active": True})

        # 3. Archive des types d'opérations résidu multi-OF.
        multi_of = PickingType.search(
            [
                ("warehouse_id", "=", warehouse.id),
                ("sequence_code", "in", list(_MULTI_OF_SEQUENCE_CODES)),
            ]
        )
        still_active = multi_of.filtered(lambda pt: pt.active)
        if still_active:
            still_active.write({"active": False})
            _logger.info(
                "[37.31.0] %s type(s) d'opération multi-OF archivé(s) : %s",
                len(still_active), still_active.mapped("sequence_code"),
            )

        # 4. Rename du type OF.
        of_pt = PickingType.search(
            [
                ("warehouse_id", "=", warehouse.id),
                ("code", "=", "mrp_operation"),
                ("sequence_code", "=", "OF"),
            ],
            limit=1,
        )
        if of_pt and of_pt.name != "OF reconditionnement moteur":
            of_pt.name = "OF reconditionnement moteur"

        # 5. Règle Buy → Magasin.
        for rule in Rule.search(
            [("company_id", "=", company.id), ("action", "=", "buy")]
        ):
            if rule.location_dest_id != magasin:
                rule.location_dest_id = magasin.id
