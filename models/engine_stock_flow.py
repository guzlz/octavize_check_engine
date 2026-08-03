# -*- coding: utf-8 -*-
"""v19.0.36.102.0 (2026-06-01) — Service `engine.stock.flow` (refonte Codex §A).

Point d'entrée UNIQUE et flux-agnostique des mouvements de stock atelier, pour
l'orchestrateur, les hooks WO, le NoGo et le dashboard. Objectif (plan Codex,
invariants natifs) : plus AUCUN déplacement de stock par écriture directe de
`stock.package.location_id`. Tout passe par un `stock.picking` natif tracé.

Ce modèle est un AbstractModel (pas de table). Il porte les flux de stock atelier
(décompose / réassemblage / sous-ensembles / fab magasin / NoGo / rebut) via des
`stock.picking` ou stock.move natifs.

v19.0.38.159.0 (Inc 3a drop chariots) — les TRANSFERTS DE CHARIOT (package) sont
supprimés (`transfer_chariot`, `transfer_dossier_chariot`,
`receive_pending_magasin_returns`) : il n'y a plus de colis chariot. L'isolation
des pièces est portée par l'OWNER natif (restrict_partner_id / quant.owner_id),
les pièces restent au WIP. Les flux NoGo / rebut / scrap-always-replace lisent
désormais les pièces par owner au WIP (au lieu de chariot.quant_ids).
"""
import logging

from odoo import _, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class EngineStockFlow(models.AbstractModel):
    _name = "engine.stock.flow"
    _description = "Service de mouvements de stock atelier (pickings natifs)"

    # v19.0.38.159.0 (Inc 3a drop chariots) — TRANSFERTS DE CHARIOT SUPPRIMÉS
    # (code mort) : `transfer_chariot`, `transfer_dossier_chariot`,
    # `receive_pending_magasin_returns`. Plus de colis chariot à déplacer ; les
    # pièces restent au WIP, isolées par owner. Les retours magasin / routages
    # vers les postes n'ont plus lieu d'être.

    # ───────────────────── Invariant source unique ─────────────────────────────

    def _engine_single_source_location(self, quants, context_label):
        """Retourne l'UNIQUE emplacement source des quants, ou lève UserError si
        ils sont éclatés sur plusieurs emplacements.

        v19.0.38.37.0 — Invariant « source unique » : un lot de pièces traité en
        bloc (rebut, retour client, rangement moteur) doit partir d'un seul
        emplacement. Un éclatement multi-emplacements est un BUG amont ; on échoue
        FORT plutôt que de prendre silencieusement le 1ᵉʳ (`srcs[:1]`), ce qui
        créerait des quants négatifs et laisserait les vrais quants en place.
        Retourne un recordset vide si `quants` est vide (le caller gère le no-op).

        v19.0.38.159.0 (Inc 3a drop chariots) — CONSERVÉ (load-bearing) : utilisé
        par route_finished_engine_to_reconditioned + return_dossier_parts_to_customer
        + transfer_replace_parts_to_rebut. N'a rien de chariot (générique sur quants).
        """
        srcs = quants.mapped("location_id")
        if len(srcs) > 1:
            raise UserError(_(
                "%(ctx)s : les pièces sont réparties sur %(n)s emplacements "
                "(%(locs)s). Elles doivent partir d'un seul emplacement — "
                "corriger l'écart de stock avant de relancer l'opération.",
            ) % {
                "ctx": context_label,
                "n": len(srcs),
                "locs": ", ".join(srcs.mapped("display_name")),
            })
        return srcs[:1]

    # ─────────────────────── Scrap = transfert Rebut (P6, Inc 4) ────────────────

    def transfer_replace_parts_to_rebut(self, dossier, validate=False, origin=None):
        """v19.0.37.4.0 (Inc 4 refonte page blanche, P6) — Transfert RÉEL des
        pièces verdict=remplacer vers la location Rebut, via picking interne
        natif. Par défaut laissé en 'assigned' → le MAGASINIER valide
        (bouton dashboard).

        Les pièces SORTENT du WIP, owner conservé.

        v19.0.38.159.0 (Inc 3a drop chariots) — source = quants OWNER=client au WIP
        (au lieu du chariot du dossier, supprimé).

        Args:
            dossier (engine.dossier): dossier dont les pièces (owner=client) sont
                au WIP.
            validate (bool): True = picking validé immédiatement ; False (défaut)
                = laissé 'assigned' pour validation magasinier.
            origin (str): référence document.

        Returns:
            stock.picking | False (no-op si rien à rebuter).
        """
        if not dossier:
            return False
        owner = dossier.owner_id
        if not owner:
            return False
        exclude_ar = dossier.type_OF == "GARANTIE"
        quants = self.env["stock.quant"].search([
            ("owner_id", "=", owner.id),
            ("location_id.usage", "=", "internal"),
            ("quantity", ">", 0),
        ]).filtered(
            lambda q: q._engine_is_to_replace(exclude_always_replace=exclude_ar)
        )
        if not quants:
            _logger.info(
                "[engine.stock.flow] Rebut dossier %s : aucune pièce verdict="
                "remplacer au WIP — skip.", dossier.ref or dossier.id,
            )
            return False
        company = dossier.company_id or self.env.company
        rebut = company._get_engine_rebut_location()
        if not rebut:
            raise UserError(_(
                "Aucune location Rebut interne configurée pour la société %s "
                "(res.company.engine_location_rebut_id).", company.display_name,
            ))
        src = self._engine_single_source_location(
            quants, _("Rebut — dossier %s") % (dossier.ref or dossier.id),
        )
        picking_type = self.env["stock.picking.type"].search([
            ("code", "=", "internal"),
            ("warehouse_id.company_id", "=", company.id),
        ], limit=1)
        if not picking_type:
            raise UserError(_(
                "Aucun type d'opération interne configuré pour la société %s.",
                company.display_name,
            ))

        ctx = dict(self.env.context, engine_inter_wo_system_action=True)
        Picking = self.env["stock.picking"].sudo().with_context(ctx)
        Move = self.env["stock.move"].sudo().with_context(ctx)
        ML = self.env["stock.move.line"].sudo().with_context(ctx)

        picking = Picking.create({
            "picking_type_id": picking_type.id,
            "location_id": src.id,
            "location_dest_id": rebut.id,
            "origin": origin or _("Rebut dossier %s — pièces à remplacer")
            % (dossier.ref or dossier.id),
            "company_id": company.id,
        })
        by_product = {}
        for q in quants:
            by_product.setdefault(q.product_id.id, []).append(q)
        for product_id, prod_quants in by_product.items():
            product = prod_quants[0].product_id
            total_qty = sum(q.quantity for q in prod_quants)
            move = Move.create({
                "product_id": product_id,
                "product_uom_qty": total_qty,
                "product_uom": product.uom_id.id,
                "location_id": src.id,
                "location_dest_id": rebut.id,
                "picking_id": picking.id,
                "company_id": company.id,
            })
            for q in prod_quants:
                ml_vals = {
                    "move_id": move.id,
                    "product_id": product_id,
                    "product_uom_id": product.uom_id.id,
                    "location_id": src.id,
                    "location_dest_id": rebut.id,
                    # v19.0.38.159.0 (Inc 3a drop chariots) — plus de package source
                    # (chariot supprimé) : la pièce sort du WIP, owner conservé.
                    "package_id": q.package_id.id if q.package_id else False,
                    "quantity": q.quantity,
                    "picked": True,
                    "picking_id": picking.id,
                    "company_id": company.id,
                }
                if q.lot_id:
                    ml_vals["lot_id"] = q.lot_id.id
                if q.owner_id:
                    ml_vals["owner_id"] = q.owner_id.id
                ML.create(ml_vals)
        picking.action_confirm()
        if not validate:
            _logger.info(
                "[engine.stock.flow] Rebut dossier %s : picking %s laissé en "
                "'%s' (validation magasinier).",
                dossier.ref or dossier.id, picking.name, picking.state,
            )
            return picking
        picking.with_context(
            engine_inter_wo_system_action=True,
            skip_backorder=True,
            picking_ids_not_to_backorder=picking.ids,
        ).button_validate()
        _logger.info(
            "[engine.stock.flow] Rebut dossier %s : %s pièce(s) transférée(s) "
            "vers %s (picking %s).",
            dossier.ref or dossier.id, len(quants), rebut.complete_name,
            picking.name,
        )
        return picking

    # ──────────────── Scrap pièces toujours-remplacées (sablage) ────────────────

    def scrap_always_replace_parts(self, order, origin=None):
        """v19.0.38.98.0 — Met au REBUT (scrap natif, usage='inventory') à la FIN du
        SABLAGE toutes les pièces NON SÉRIÉES « à remplacer » présentes au WIP, pour
        que le magasin pioche ensuite les pièces NEUVES (picking pré-fab). Deux
        sources de « à remplacer » :

          1. always_replace de la BOM (joints, visserie, consommables) → toute
             la quantité présente part (pas de verdict, remplacée d'office) ;
          2. v19.0.38.119.0 — verdict CQ = replace sur une petite pièce → seul le
             NOMBRE d'exemplaires déclarés « à remplacer » part (partiel : sur 4
             bouchons, 2 à garder + 2 à remplacer → on n'en scrappe que 2).

        v19.0.38.238.0 (Augustin) — les pièces SÉRIÉES marquées « à remplacer »
        (verdict CQ replace → repair_state to_scrap/replaced, lu via
        engine_piece_status='to_scrap') partent AUSSI au rebut ici : 1 lot = 1
        exemplaire condamné, scopé au dossier courant (jamais le core d'un autre
        OF du même client). Les sériées « à garder » / « à réparer » restent
        (réutilisées / rectifiées).

        v19.0.38.159.0 (Inc 3a drop chariots) — source = quants OWNER=client au WIP
        (au lieu de chariot.quant_ids, supprimé). Sans owner (fab magasin), rien à
        scraper ici.

        Args:
            order (engine.refurbish.order): OF dont les pièces (owner=client) sont
                au WIP.
            origin (str): référence document portée par le scrap.

        Returns:
            stock.scrap recordset (les scraps créés ; vide si rien à scraper).
        """
        Scrap = self.env["stock.scrap"].sudo()
        if not order:
            return Scrap
        owner = order.owner_id
        bom = order.bom_id
        if not owner or not bom:
            return Scrap
        # 1. always_replace BOM → toute la quantité.
        repl_ids = set(
            bom._get_exploded_replaceable_lines().mapped("product_id").ids
        )
        # 2. verdict CQ = replace → quantité à remplacer PAR produit. Sémantique
        # identique à engine_piece_status (stock.quant) : verdict UNIFORME
        # (toutes les pièces contrôlées du produit = replace) → toute la quantité
        # part ; verdict MIXTE (ex. 11 garder · 1 remplacer sur 12 guides) →
        # seulement le nombre d'exemplaires « remplacer ».
        verdict_map = {}
        dossier = order.dossier_id
        if dossier:
            verdict_map = self.env["stock.quant"]._engine_cq_verdict_map(dossier)
        if not repl_ids and not verdict_map:
            return Scrap
        company = order.company_id or self.env.company
        # v19.0.38.118.0 — destination explicite = Rebut/Scrap. Sans ça, le compute
        # natif `stock.scrap._compute_scrap_location_id` prend la location
        # usage='inventory' au plus petit id (« Inventory adjustment »), PAS notre
        # « Rebut / Scrap ». On force la bonne.
        scrap_loc = company._get_engine_scrap_location() if hasattr(
            company, "_get_engine_scrap_location") else False
        wip_quants = self.env["stock.quant"].search([
            ("owner_id", "=", owner.id),
            ("location_id.usage", "=", "internal"),
            ("quantity", ">", 0),
        ])
        scraps = Scrap
        for q in wip_quants:
            pid = q.product_id.id
            if q.lot_id:
                # v19.0.38.238.0 — pièce SÉRIÉE : au rebut UNIQUEMENT si verdict
                # « à remplacer » (engine_piece_status='to_scrap'), et scopée au
                # dossier (pas le core d'un autre OF du même client). À garder /
                # à réparer → conservée.
                if q.engine_piece_status != "to_scrap":
                    continue
                if dossier and q.lot_id.engine_dossier_id != dossier:
                    continue
                scrap_qty = q.quantity
            elif pid in repl_ids:
                scrap_qty = q.quantity
            elif pid in verdict_map:
                verdicts = verdict_map[pid]
                n_replace = sum(1 for v in verdicts if v == "replace")
                if not n_replace:
                    continue
                # uniforme → toute la qté ; mixte → nb d'exemplaires replace.
                scrap_qty = (
                    q.quantity if n_replace == len(verdicts)
                    else min(q.quantity, float(n_replace))
                )
            else:
                continue
            if scrap_qty <= 0:
                continue
            vals = {
                "product_id": q.product_id.id,
                "product_uom_id": q.product_id.uom_id.id,
                "scrap_qty": scrap_qty,
                "location_id": q.location_id.id,
                "lot_id": q.lot_id.id if q.lot_id else False,
                "package_id": q.package_id.id if q.package_id else False,
                "owner_id": q.owner_id.id if q.owner_id else False,
                "company_id": company.id,
                "origin": origin or order.name,
            }
            if scrap_loc:
                vals["scrap_location_id"] = scrap_loc.id
            scrap = Scrap.create(vals)
            scrap.do_scrap()
            scraps |= scrap
        _logger.info(
            "[engine.stock.flow] Sablage OF %s : %s pièce(s) « à remplacer » "
            "(always_replace + verdict CQ) mise(s) au rebut (WIP owner %s).",
            order.name, len(scraps), owner.display_name,
        )
        return scraps

    # ──────────────────────────── NoGo : retour client ─────────────────────────

    def return_dossier_parts_to_customer(self, dossier, validate=True, origin=None):
        """NoGo client : renvoie au client les pièces démontées (owner=client) au
        WIP — EN VRAC, `owner_id = client` conservé — via un picking SORTANT natif
        (revue_process §2 phase E §23 / §3 ES §18 / §7 H4).

        Les pièces quittent le WIP vers la location client (pas de
        `result_package_id`). Correct APRÈS démontage : le moteur n'existe plus en
        tant que tel, seules ses pièces sont au WIP.

        v19.0.38.159.0 (Inc 3a drop chariots) — source = quants OWNER=client au WIP
        (au lieu du chariot du dossier, supprimé).

        Returns:
            stock.picking | False (False si rien au WIP — cas où le moteur n'a pas
            encore été démonté : le caller gère le retour moteur).
        """
        if not dossier:
            return False
        owner = dossier.owner_id
        if not owner:
            return False
        quants = self.env["stock.quant"].search([
            ("owner_id", "=", owner.id),
            ("location_id.usage", "=", "internal"),
            ("quantity", ">", 0),
        ])
        if not quants:
            _logger.info(
                "[engine.stock.flow] NoGo dossier %s : aucune pièce owner au WIP — "
                "pas de retour pièces (moteur non démonté ?).",
                dossier.ref or dossier.id,
            )
            return False

        company = dossier.company_id or self.env.company
        picking_type = self.env["stock.picking.type"].search([
            ("code", "=", "outgoing"),
            ("warehouse_id.company_id", "=", company.id),
        ], limit=1)
        if not picking_type:
            raise UserError(_(
                "Aucun type d'opération de livraison (sortant) configuré pour "
                "la société %s.", company.display_name,
            ))
        dest_location = picking_type.default_location_dest_id
        if not dest_location:
            raise UserError(_(
                "Le type d'opération « %s » n'a pas de destination client par "
                "défaut.", picking_type.display_name,
            ))
        src = self._engine_single_source_location(
            quants, _("Retour pièces client — dossier %s")
            % (dossier.ref or dossier.id),
        )
        partner = dossier.partner_id

        ctx = dict(self.env.context, engine_inter_wo_system_action=True)
        Picking = self.env["stock.picking"].sudo().with_context(ctx)
        Move = self.env["stock.move"].sudo().with_context(ctx)
        ML = self.env["stock.move.line"].sudo().with_context(ctx)

        picking = Picking.create({
            "picking_type_id": picking_type.id,
            "location_id": src.id,
            "location_dest_id": dest_location.id,
            "partner_id": partner.id if partner else False,
            "origin": origin or _("NoGo dossier %s — retour pièces client")
            % (dossier.ref or dossier.id),
            "company_id": company.id,
        })

        by_product = {}
        for q in quants:
            by_product.setdefault(q.product_id.id, []).append(q)
        for product_id, prod_quants in by_product.items():
            product = prod_quants[0].product_id
            total_qty = sum(q.quantity for q in prod_quants)
            owner = prod_quants[0].owner_id
            move = Move.create({
                "product_id": product_id,
                "product_uom_qty": total_qty,
                "product_uom": product.uom_id.id,
                "location_id": src.id,
                "location_dest_id": dest_location.id,
                "picking_id": picking.id,
                "company_id": company.id,
                **({"restrict_partner_id": owner.id} if owner else {}),
            })
            for q in prod_quants:
                ml_vals = {
                    "move_id": move.id,
                    "product_id": product_id,
                    "product_uom_id": product.uom_id.id,
                    "location_id": src.id,
                    "location_dest_id": dest_location.id,
                    # v19.0.38.159.0 (Inc 3a drop chariots) — plus de package chariot
                    # source : la pièce sort du WIP ; PAS de result_package_id
                    # (livrée en vrac). package éventuel = celui porté par le quant.
                    "package_id": q.package_id.id if q.package_id else False,
                    "quantity": q.quantity,
                    "picked": True,
                    "picking_id": picking.id,
                    "company_id": company.id,
                }
                if q.lot_id:
                    ml_vals["lot_id"] = q.lot_id.id
                if q.owner_id:
                    ml_vals["owner_id"] = q.owner_id.id
                ML.create(ml_vals)

        picking.action_confirm()
        if not validate:
            _logger.info(
                "[engine.stock.flow] NoGo dossier %s : picking retour %s laissé "
                "en '%s'.", dossier.ref or dossier.id, picking.name, picking.state,
            )
            return picking
        picking.with_context(
            engine_inter_wo_system_action=True,
            skip_backorder=True,
            picking_ids_not_to_backorder=picking.ids,
        ).button_validate()
        _logger.info(
            "[engine.stock.flow] NoGo dossier %s : %s pièces renvoyées au client "
            "(picking %s, owner conservé).",
            dossier.ref or dossier.id, len(quants), picking.name,
        )
        return picking

    def return_motor_to_customer(self, dossier, validate=True, origin=None):
        """NoGo AVANT démontage : renvoie le MOTEUR ENTIER (lot VIN) au client via
        un picking sortant natif. Complément de `return_dossier_parts_to_customer`
        (qui ne couvre que le cas démonté = pièces sur chariot).

        Returns:
            stock.picking | False (False si pas de moteur localisable en stock
            interne — rien à renvoyer).
        """
        if not dossier or not dossier.lot_id:
            return False
        motor = dossier.lot_id
        product = motor.product_id or dossier.motor_model_id
        if not product:
            return False
        company = dossier.company_id or self.env.company
        quant = self.env["stock.quant"].search([
            ("lot_id", "=", motor.id),
            ("product_id", "=", product.id),
            ("quantity", ">", 0),
            ("location_id.usage", "=", "internal"),
        ], limit=1)
        if not quant:
            _logger.info(
                "[engine.stock.flow] NoGo dossier %s : moteur %s introuvable en "
                "stock interne — pas de retour moteur.",
                dossier.ref or dossier.id, motor.name,
            )
            return False
        src = quant.location_id

        picking_type = self.env["stock.picking.type"].search([
            ("code", "=", "outgoing"),
            ("warehouse_id.company_id", "=", company.id),
        ], limit=1)
        if not picking_type:
            raise UserError(_(
                "Aucun type d'opération de livraison (sortant) configuré pour "
                "la société %s.", company.display_name,
            ))
        dest_location = picking_type.default_location_dest_id
        if not dest_location:
            raise UserError(_(
                "Le type d'opération « %s » n'a pas de destination client par "
                "défaut.", picking_type.display_name,
            ))
        partner = dossier.partner_id

        ctx = dict(self.env.context, engine_inter_wo_system_action=True)
        Picking = self.env["stock.picking"].sudo().with_context(ctx)
        Move = self.env["stock.move"].sudo().with_context(ctx)
        ML = self.env["stock.move.line"].sudo().with_context(ctx)

        picking = Picking.create({
            "picking_type_id": picking_type.id,
            "location_id": src.id,
            "location_dest_id": dest_location.id,
            "partner_id": partner.id if partner else False,
            "origin": origin or _("NoGo dossier %s — retour moteur client")
            % (dossier.ref or dossier.id),
            "company_id": company.id,
        })
        move = Move.create({
            "product_id": product.id,
            "product_uom_qty": quant.quantity,
            "product_uom": product.uom_id.id,
            "location_id": src.id,
            "location_dest_id": dest_location.id,
            "picking_id": picking.id,
            "company_id": company.id,
        })
        ml_vals = {
            "move_id": move.id,
            "product_id": product.id,
            "product_uom_id": product.uom_id.id,
            "location_id": src.id,
            "location_dest_id": dest_location.id,
            "lot_id": motor.id,
            "quantity": quant.quantity,
            "picked": True,
            "picking_id": picking.id,
            "company_id": company.id,
        }
        if quant.owner_id:
            ml_vals["owner_id"] = quant.owner_id.id
        ML.create(ml_vals)

        picking.action_confirm()
        if not validate:
            return picking
        picking.with_context(
            engine_inter_wo_system_action=True,
            skip_backorder=True,
            picking_ids_not_to_backorder=picking.ids,
        ).button_validate()
        _logger.info(
            "[engine.stock.flow] NoGo dossier %s : moteur %s renvoyé au client "
            "(picking %s).",
            dossier.ref or dossier.id, motor.name, picking.name,
        )
        return picking

    # ───────────────── Reconditionnement parallèle (INC-1) — décompose ──────────

    def _engine_next_lot_name(self, product):
        """v19.0.38.269.0 — SN MÉTIER pour un lot créé par la fabrication
        (kit assemblé au finish d'un sous-OF, moteur produit en fab magasin).
        Même table catégorie→séquence que l'unbuild et les feuilles
        (_engine_refurbish_create_lots), plus la catégorie Moteurs →
        séquence `engine.motor` (ENG-YYYY-xxxxx). Avant : Lot.create sans
        name → séquence stock.lot générique (« 0000084 »), illisible en
        atelier et sans préfixe scannable (vécu E2E nuit 2026-06-10).
        Retourne False si aucune séquence ne répond (le défaut natif
        s'applique alors)."""
        Sequence = self.env["ir.sequence"].sudo()
        categ_to_code = {}
        for xid, code in (
            ("octavize_check_engine.category_engine_motor", "engine.motor"),
            ("octavize_check_engine.category_engine_block", "engine.bloc.barcode"),
            ("octavize_check_engine.category_engine_head", "engine.culasse.barcode"),
            ("octavize_check_engine.category_engine_crankshaft", "engine.vilebrequin.barcode"),
            ("octavize_check_engine.category_engine_ims", "engine.ims.barcode"),
            ("octavize_check_engine.category_engine_piston", "engine.piston.barcode"),
        ):
            ref = self.env.ref(xid, raise_if_not_found=False)
            if ref:
                categ_to_code[ref.id] = code
        categ = product.categ_id
        while categ:
            if categ.id in categ_to_code:
                return Sequence.next_by_code(categ_to_code[categ.id]) or False
            categ = categ.parent_id
        return Sequence.next_by_code("engine.accessoire.barcode") or False

    def _engine_refurbish_create_lots(self, order, leaf_qty_by_product):
        """v19.0.38.0.0 (INC-1) — Crée les stock.lot/serials de dossier pour les
        feuilles produites (port de mrp.unbuild._engine_create_lots_for_dossier,
        sans dépendre de produce_moves).

        - tracking='lot'    → 1 stock.lot par produit (qty totale dessus).
        - tracking='serial' → N stock.lot (1 par pièce), suffixés -01..-NN.
        - tracking='none'   → aucun lot.

        Idempotent : réutilise/complète les lots existants pour
        (dossier × produit). Si l'OF porte un dossier, les lots y sont rattachés
        (engine_dossier_id) ; sinon ils sont juste estampillés sur le nom de
        l'OF (engine_dossier_id reste vide).

        Returns:
            (lot_by_product, serial_lots_by_product)
              - lot_by_product            : {product.id: stock.lot}
              - serial_lots_by_product    : {product.id: [stock.lot, ...]}
        """
        Lot = self.env["stock.lot"]
        Sequence = self.env["ir.sequence"].sudo()
        company = order.company_id or self.env.company
        dossier = order.dossier_id

        # Mapping catégorie produit → code séquence (même table que l'unbuild).
        category_to_seq = {}
        for xid, code in (
            ("octavize_check_engine.category_engine_block", "engine.bloc.barcode"),
            ("octavize_check_engine.category_engine_head", "engine.culasse.barcode"),
            ("octavize_check_engine.category_engine_crankshaft", "engine.vilebrequin.barcode"),
            ("octavize_check_engine.category_engine_ims", "engine.ims.barcode"),
            ("octavize_check_engine.category_engine_piston", "engine.piston.barcode"),
        ):
            ref = self.env.ref(xid, raise_if_not_found=False)
            if ref:
                category_to_seq[ref.id] = code

        def _seq_code_for(product):
            categ = product.categ_id
            while categ:
                if categ.id in category_to_seq:
                    return category_to_seq[categ.id]
                categ = categ.parent_id
            return "engine.accessoire.barcode"

        def _stamp():
            return order.name or (dossier.name if dossier else "REF")

        lot_by_product = {}
        serial_lots_by_product = {}
        for product, qty in leaf_qty_by_product.items():
            if product.tracking == "none":
                continue
            total_qty = max(1, int(qty or 1))
            domain = [("product_id", "=", product.id)]
            if dossier:
                domain.append(("engine_dossier_id", "=", dossier.id))
            else:
                domain.append(("engine_refurbish_order_id", "=", order.id))
            existing = Lot.search(domain, order="id asc")
            if product.tracking == "lot":
                if existing:
                    lot_by_product[product.id] = existing[:1]
                    continue
                sn = Sequence.next_by_code(_seq_code_for(product)) or (
                    "%s-%s" % (_stamp(), product.default_code or product.id)
                )
                lot_by_product[product.id] = Lot.create({
                    "name": sn,
                    "product_id": product.id,
                    "company_id": company.id,
                    "engine_dossier_id": dossier.id if dossier else False,
                    "engine_refurbish_order_id": order.id,
                })
            else:  # serial
                serials = list(existing)
                for _i in range(total_qty - len(serials)):
                    base_sn = Sequence.next_by_code(_seq_code_for(product)) or (
                        "%s-%s" % (_stamp(), product.default_code or product.id)
                    )
                    sn = "%s-%02d" % (base_sn, len(serials) + 1)
                    serials.append(Lot.create({
                        "name": sn,
                        "product_id": product.id,
                        "company_id": company.id,
                        "engine_dossier_id": dossier.id if dossier else False,
                        "engine_refurbish_order_id": order.id,
                    }))
                serial_lots_by_product[product.id] = serials[:total_qty]
        return lot_by_product, serial_lots_by_product

    def route_owner_quants_between_zones(self, order, src_zone, dest_zone,
                                         product_ids=None, exclude_product_ids=None,
                                         validate=True, product_qty_cap=None):
        """v19.0.38.189.0 (Inc C/M3 — refonte zones) — Déplace les quants owner de
        l'OF d'une zone interne à une autre (transfert interne, phantom-safe via
        quantity>0). Sert à : transition AUTO Valorisation→Sablage (sablage start),
        sablage→CHARIOTS (Inc D), fourniture magasin→zone (Inc E), ventilation ES
        non-sablable→magasin (Inc G).

        - product_ids : si fourni, ne déplace QUE ces produits.
        - exclude_product_ids : si fourni, EXCLUT ces produits.
        - validate=True : transfert AUTO validé immédiatement (déplacement effectif,
          bare moves). RÉSERVÉ aux transitions MÊME-ACTEUR/MÊME-ENDROIT (ex.
          Valorisation→Sablage par l'opérateur valo) — cf [[feedback_logiciel_ne_
          devance_pas_humain]].
          validate=False : crée un VRAI stock.picking interne laissé EN ATTENTE
          (assigned, lié au dossier) → le MAGASINIER le valide d'un clic (carte
          dashboard « Transferts à valider »). C'est CE clic qui dépose réellement
          les pièces dans la zone (le logiciel ne devance pas le geste physique).
          Toute transition impliquant le magasin (sablage→CHARIOTS, fourniture
          zone, ES non-sablable→magasin) DOIT passer validate=False.

        No-op si zones absentes/identiques ou rien à déplacer. Owner + lot
        conservés. ÉVOLUTIF : src/dest = zones de postes (poste.location_id).

        Returns:
          - validate=True : stock.move recordset (vide si no-op).
          - validate=False : stock.picking (vide si no-op) — le picking à valider.
        """
        order.ensure_one()
        Move = self.env["stock.move"]
        MoveLine = self.env["stock.move.line"]
        Quant = self.env["stock.quant"]
        Picking = self.env["stock.picking"]
        if not src_zone or not dest_zone or src_zone.id == dest_zone.id:
            return Move.browse() if validate else Picking.browse()
        owner = order.owner_id
        company = order.company_id or self.env.company
        domain = [
            ("location_id", "child_of", src_zone.id),
            ("quantity", ">", 0),
        ]
        if owner:
            domain.append(("owner_id", "=", owner.id))
        if product_ids:
            domain.append(("product_id", "in", list(product_ids)))
        if exclude_product_ids:
            domain.append(("product_id", "not in", list(exclude_product_ids)))
        quants = Quant.search(domain)
        # v19.0.38.260.0 — cap PAR PRODUIT ({product_id: qty max}) : un sous-OF
        # ne tire que la quantité de SON kit. Sans cap, deux sous-OF partageant
        # un même produit (soupapes des 2 culasses au tampon) génèrent chacun un
        # move sur le STOCK TOTAL → le 1er transfert validé draine tout, le 2e
        # reste insatisfiable (vécu E2E nuit, picking culasse B1 bloqué).
        if product_qty_cap is not None:
            remaining = dict(product_qty_cap)
            pairs = []
            for q in quants:
                left = remaining.get(q.product_id.id, 0.0)
                if left <= 1e-6:
                    continue
                take = min(q.quantity, left)
                remaining[q.product_id.id] = left - take
                pairs.append((q, take))
            quants = pairs
        if not quants:
            return Move.browse() if validate else Picking.browse()

        # ── validate=False : VRAI picking interne à valider par le magasinier ──
        if not validate:
            return self._engine_build_zone_picking(
                order, src_zone, dest_zone, quants,
            )

        # ── validate=True : transition AUTO (même acteur), bare moves + done ──
        moves = Move.browse()
        for item in quants:
            q, take = item if isinstance(item, tuple) else (item, item.quantity)
            move = Move.create({
                "product_id": q.product_id.id,
                "product_uom_qty": take,
                "product_uom": q.product_id.uom_id.id,
                "location_id": q.location_id.id,
                "location_dest_id": dest_zone.id,
                "company_id": company.id,
                "engine_refurbish_order_id": order.id,
                **({"restrict_partner_id": owner.id} if owner else {}),
            })
            move._action_confirm()
            move.move_line_ids.unlink()
            ml_vals = {
                "move_id": move.id,
                "product_id": q.product_id.id,
                "product_uom_id": q.product_id.uom_id.id,
                "location_id": q.location_id.id,
                "location_dest_id": dest_zone.id,
                "quantity": take,
                "picked": True,
                "company_id": company.id,
            }
            if q.lot_id:
                ml_vals["lot_id"] = q.lot_id.id
            if owner:
                ml_vals["owner_id"] = owner.id
            MoveLine.create(ml_vals)
            moves |= move
        if moves:
            moves._action_done()
        return moves

    def _engine_build_zone_picking(self, order, src_zone, dest_zone, quants, picking=None):
        """v19.0.38.213.0 (B3/B5 — le magasin valide) — construit un stock.picking
        interne EN ATTENTE (assigned, lié au dossier) déplaçant `quants` de
        `src_zone` vers `dest_zone`, SANS le valider. Le magasinier le valide d'un
        clic (carte « Transferts à valider ») → ce clic dépose physiquement les
        pièces dans la zone destination. Pattern jumeau de
        transfer_replace_parts_to_rebut. Phantom-safe (quants déjà filtrés qty>0).

        v19.0.38.247.0 (Augustin) :
          - `picked=False` (colonne « Transféré » DÉCOCHÉE) : le magasinier coche
            après avoir compté/vérifié ce qu'il sort (pas de validation aveugle).
          - `picking` optionnel : si fourni, on AJOUTE les moves à ce transfert
            existant (fusion cores + pièces neuves dans UN SEUL transfert).

        v19.0.38.260.0 : `quants` accepte un recordset OU une liste de paires
        (quant, qty) — qty bornée au kit du sous-OF (cap par produit).

        Returns: stock.picking (le transfert à valider)."""
        company = order.company_id or self.env.company
        owner = order.owner_id
        dossier = order.dossier_id
        if not isinstance(quants, (list, tuple)):
            quants = [(q, q.quantity) for q in quants]
        ctx = dict(self.env.context, engine_inter_wo_system_action=True)
        Picking = self.env["stock.picking"].sudo().with_context(ctx)
        Move = self.env["stock.move"].sudo().with_context(ctx)
        ML = self.env["stock.move.line"].sudo().with_context(ctx)
        if not picking:
            picking_type = self.env["stock.picking.type"].search([
                ("code", "=", "internal"),
                ("warehouse_id.company_id", "=", company.id),
            ], limit=1)
            if not picking_type:
                raise UserError(_(
                    "Aucun type d'opération interne configuré pour la société %s.",
                    company.display_name,
                ))
            picking = Picking.create({
                "picking_type_id": picking_type.id,
                "location_id": src_zone.id,
                "location_dest_id": dest_zone.id,
                "origin": order.name or (dossier.ref if dossier else ""),
                "company_id": company.id,
                **({"dossier_id": dossier.id} if dossier else {}),
                **({"type_OF": dossier.type_OF} if dossier and dossier.type_OF else {}),
            })
        for q, take in quants:
            move = Move.create({
                "product_id": q.product_id.id,
                "product_uom_qty": take,
                "product_uom": q.product_id.uom_id.id,
                "location_id": q.location_id.id,
                "location_dest_id": dest_zone.id,
                "picking_id": picking.id,
                "company_id": company.id,
                "engine_refurbish_order_id": order.id,
                **({"restrict_partner_id": owner.id} if owner else {}),
            })
            ml_vals = {
                "move_id": move.id,
                "product_id": q.product_id.id,
                "product_uom_id": q.product_id.uom_id.id,
                "location_id": q.location_id.id,
                "location_dest_id": dest_zone.id,
                "quantity": take,
                "picked": False,
                "picking_id": picking.id,
                "company_id": company.id,
            }
            if q.lot_id:
                ml_vals["lot_id"] = q.lot_id.id
            if q.package_id:
                ml_vals["package_id"] = q.package_id.id
            if owner:
                ml_vals["owner_id"] = owner.id
            ML.create(ml_vals)
        picking.action_confirm()
        # v19.0.38.273.3 (Augustin) — PUTAWAY ÉTAGÈRE pour le STOCK CHKEN UNIQUEMENT.
        # Quand le produit appartient à la société (ES après bascule Go, fabrication
        # magasin, pièce sans owner), on applique la stratégie de rangement native :
        # si l'admin a saisi une règle (produit → étagère B/C/E/F…), la destination de
        # chaque ligne s'auto-remplit ; sinon elle reste la racine Magasin. RÈGLE
        # MÉTIER DURE : une pièce owner=CLIENT (matching/garantie/usinage) NE doit
        # JAMAIS partir sur une étagère fongible — elle reste isolée dans la zone
        # CHARIOTS (isolation owner). On saute donc le putaway pour ces pièces : leur
        # destination est celle figée par l'appelant (CHARIOTS). `_apply_putaway_
        # strategy` ne touche que `location_dest_id` (préserve `picked`/`quantity`).
        if not owner or owner == company.partner_id:
            picking.move_line_ids._apply_putaway_strategy()
        _logger.info(
            "[engine.stock.flow] OF %s : picking %s laissé EN ATTENTE (%s) — "
            "%s→%s, validation magasinier.",
            order.name, picking.name, picking.state,
            src_zone.display_name, dest_zone.display_name,
        )
        return picking

    def supply_new_parts_to_zone(self, order, dest_zone, product_qty, picking=None):
        """v19.0.38.217.0 (B8 — le magasin fournit aussi le neuf) — fournit les
        PIÈCES NEUVES (owner=CHKEN société) du magasin vers `dest_zone`, selon
        `product_qty` ({product.product: qté}).

        v19.0.38.246.0 : DEMANDE complète (le move porte la qté voulue même sans
        stock CHKEN → le transfert MONTRE le manquant, non validable tant que pas
        reçu). v19.0.38.247.0 : `picking` optionnel — si fourni, on AJOUTE les moves
        à ce transfert (fusion cores + neuf dans UN SEUL transfert).

        Returns: stock.picking (vide si rien à fournir)."""
        order.ensure_one()
        Picking = self.env["stock.picking"]
        company = order.company_id or self.env.company
        company_partner = company.partner_id
        magasin = company.engine_location_magasin_id
        if not company_partner or not magasin or not dest_zone or not product_qty:
            return picking or Picking.browse()
        wanted = {p: q for p, q in (product_qty or {}).items() if q and q > 0}
        if not wanted:
            return picking or Picking.browse()
        dossier = order.dossier_id
        ctx = dict(self.env.context, engine_inter_wo_system_action=True)
        Pk = Picking.sudo().with_context(ctx)
        Move = self.env["stock.move"].sudo().with_context(ctx)
        if not picking:
            picking_type = self.env["stock.picking.type"].search([
                ("code", "=", "internal"),
                ("warehouse_id.company_id", "=", company.id),
            ], limit=1)
            if not picking_type:
                return Picking.browse()
            picking = Pk.create({
                "picking_type_id": picking_type.id,
                "location_id": magasin.id,
                "location_dest_id": dest_zone.id,
                "origin": _("%s — pièces neuves") % (order.name or ""),
                "company_id": company.id,
                **({"dossier_id": dossier.id} if dossier else {}),
                **({"type_OF": dossier.type_OF} if dossier and dossier.type_OF else {}),
            })
        for product, want in wanted.items():
            # v19.0.38.246.0 (Augustin) — DEMANDE COMPLÈTE : le move porte la qté
            # voulue MÊME sans stock CHKEN. Le natif réserve ce qui est dispo, le
            # manquant reste « à recevoir » → le transfert MONTRE la pièce manquante
            # et n'est pas validable tant qu'elle n'est pas là (achat/réception). On
            # NE pré-remplit PAS de move line « picked » : le magasinier compte/scanne
            # et saisit lui-même les quantités sorties.
            Move.create({
                "product_id": product.id,
                "product_uom_qty": want,
                "product_uom": product.uom_id.id,
                "location_id": magasin.id,
                "location_dest_id": dest_zone.id,
                "picking_id": picking.id,
                "company_id": company.id,
                "engine_refurbish_order_id": order.id,
                "restrict_partner_id": company_partner.id,
            })
        picking.action_confirm()
        picking.action_assign()
        return picking

    def route_usinage_piece_to_zone(self, order, dest_zone, validate=True):
        """v19.0.38.201.0 (Inc L — usinage dans les zones) — déplace LA pièce
        usinage (lot-scopé) vers `dest_zone`, owner conservé.

        Différence avec route_owner_quants_between_zones (owner-scopé) : on cible
        UNIQUEMENT le quant du lot de cette pièce → on ne draine pas les autres
        pièces du même client présentes dans la même zone. La pièce usinage est
        sériée (la réception force tracking='serial') : 1 lot = 1 pièce.

        Le quant source porte owner=client (posé à la réception usinage) ; on
        re-stampe owner sur le move_line de destination → cohérence owner de bout
        en bout (réception → zones → livraison). Phantom-safe (quantity>0).

        validate=False : crée un VRAI picking interne EN ATTENTE (validé par le
        magasinier d'un clic) — pour les transitions impliquant le magasin
        (sablage→CHARIOTS, magasin→Rectif). validate=True (défaut) = transition
        AUTO même-acteur (Réception→Valo, Valo→Sablage). cf
        [[feedback_logiciel_ne_devance_pas_humain]].

        No-op si pas de pièce/produit/dest_zone, pas de quant, ou pièce déjà
        sous dest_zone (idempotent). Returns: stock.move (validate=True) |
        stock.picking (validate=False) — vide si no-op.
        """
        order.ensure_one()
        Move = self.env["stock.move"]
        MoveLine = self.env["stock.move.line"]
        Quant = self.env["stock.quant"]
        Picking = self.env["stock.picking"]
        piece = order.engine_dossier_piece_id
        product = order.refurbished_product_id
        if not piece or not product or not dest_zone:
            return Move.browse() if validate else Picking.browse()
        lot = piece.lot_id
        owner = order.owner_id
        company = order.company_id or self.env.company
        dom = [
            ("product_id", "=", product.id),
            ("location_id.usage", "=", "internal"),
            ("quantity", ">", 0),
        ]
        if lot:
            dom.append(("lot_id", "=", lot.id))
        if owner:
            dom.append(("owner_id", "=", owner.id))
        quant = Quant.search(dom, limit=1)
        if not quant:
            return Move.browse() if validate else Picking.browse()
        src = quant.location_id
        # Idempotence : déjà dans la zone (ou une de ses sous-zones) → no-op.
        if src.id == dest_zone.id or (
            src.parent_path and dest_zone.parent_path
            and src.parent_path.startswith(dest_zone.parent_path)
        ):
            return Move.browse() if validate else Picking.browse()
        # ── validate=False : picking interne à valider par le magasinier ──
        if not validate:
            return self._engine_build_zone_picking(order, src, dest_zone, quant)
        # ── validate=True : transition AUTO (même acteur) ──
        move = Move.create({
            "product_id": product.id,
            "product_uom_qty": quant.quantity,
            "product_uom": product.uom_id.id,
            "location_id": src.id,
            "location_dest_id": dest_zone.id,
            "company_id": company.id,
            "engine_refurbish_order_id": order.id,
            **({"restrict_partner_id": owner.id} if owner else {}),
        })
        move._action_confirm()
        move.move_line_ids.unlink()
        ml_vals = {
            "move_id": move.id,
            "product_id": product.id,
            "product_uom_id": product.uom_id.id,
            "location_id": src.id,
            "location_dest_id": dest_zone.id,
            "quantity": quant.quantity,
            "picked": True,
            "company_id": company.id,
        }
        if lot:
            ml_vals["lot_id"] = lot.id
        if owner:
            ml_vals["owner_id"] = owner.id
        MoveLine.create(ml_vals)
        if validate:
            move._action_done()
        return move

    def decompose_engine(self, refurbish_order):
        """v19.0.38.0.0 (INC-1 refonte reconditionnement parallèle) — DÉCOMPOSE
        un moteur (lot série = VIN) en toutes ses pièces feuilles sur le chariot,
        via des stock.move natifs UNIQUEMENT (PAS de mrp.production / mrp.unbuild).

        Topologie (miroir de l'unbuild natif, mais moves générés à la main) :
          - RELOCATE (v38.177) : moteur Réception → Atelier (le moteur est reçu en
            Réception ; on le pose à l'Atelier avant de démonter, sinon les pièces
            décomposées atterriraient en Réception). `source` devient l'Atelier.
          - CONSUME : moteur (VIN, qty=product_qty) : source (Atelier) → PRODUCTION
            (sortie de stock = SVL OUT).
          - PRODUCE : chaque feuille BOM (qty cumulée) : PRODUCTION → source (Atelier)
            (entrée de stock = SVL IN), owner conservé (isolation par owner, plus de
            colis chariot), lot dossier, price_unit=0 (pièces récupérées = coût nul,
            règle métier costing — cf mrp_unbuild ligne 248).

        Étapes : relocate moteur → explosion BOM (phantom + normal) → lots dossier →
        move consume → moves produce → _action_done → nettoyage quant moteur résiduel
        sur PRODUCTION + quants qty<=0.

        Args:
            refurbish_order (engine.refurbish.order): OF source (refurbished_product_id
                = variant moteur, bom_id = BOM moteur, lot_id = VIN, package_id =
                chariot, owner_id = propriétaire).

        Returns:
            stock.move recordset — les moves PRODUCE (pièces produites).
        """
        order = refurbish_order
        order.ensure_one()
        Move = self.env["stock.move"]
        MoveLine = self.env["stock.move.line"]
        Quant = self.env["stock.quant"]

        engine_product = order.refurbished_product_id
        vin = order.lot_id
        bom = order.bom_id
        owner = order.owner_id
        company = order.company_id or self.env.company
        qty = order.product_qty or 1.0

        if not engine_product:
            raise UserError(_("L'OF de reconditionnement n'a pas de moteur cible."))
        if not bom:
            raise UserError(_(
                "L'OF de reconditionnement %s n'a pas de nomenclature (BOM) — "
                "impossible de décomposer.", order.name,
            ))
        if engine_product.tracking != "none" and not vin:
            raise UserError(_(
                "Le moteur est suivi par lot/série : renseigne le lot (VIN) sur "
                "l'OF avant de décomposer."
            ))

        # Source = emplacement INTERNE où se trouve le quant moteur (qty>0). Si le
        # VIN n'a pas de quant interne, on retombe sur l'Atelier du dossier.
        source = self.env["stock.location"]
        if vin:
            src_quant = Quant.search([
                ("product_id", "=", engine_product.id),
                ("lot_id", "=", vin.id),
                ("location_id.usage", "=", "internal"),
                ("quantity", ">", 0),
            ], limit=1)
            source = src_quant.location_id
        if not source:
            source = company._get_engine_atelier_location()
        if not source:
            raise UserError(_(
                "Impossible de localiser le moteur %s en stock interne, et aucun "
                "emplacement Atelier n'est configuré.",
                vin.name if vin else engine_product.display_name,
            ))

        prod_location = company._get_engine_production_location()
        if not prod_location:
            raise UserError(_(
                "Aucun emplacement de production (usage='production') configuré "
                "pour la société %s (res.company._get_engine_production_location)."
                % company.display_name,
            ))

        # 1. Feuilles plates {produit: qty} via la recette custom engine.bom
        # (descente nested NORMAL+phantom, zéro dépendance mrp.bom).
        leaf_qty_by_product = bom._engine_explode_leaves(engine_product, qty)
        if not leaf_qty_by_product:
            raise UserError(_(
                "La nomenclature du moteur %s n'a produit aucune pièce feuille — "
                "vérifie la structure BOM.", engine_product.display_name,
            ))

        # 2. Lots / serials de dossier pour les feuilles.
        lot_by_product, serial_lots_by_product = self._engine_refurbish_create_lots(
            order, leaf_qty_by_product,
        )

        # L'opération de décomposition « en cours » (button_start l'a passée en
        # progress juste avant d'appeler decompose). Sert à rattacher les moves
        # à l'opération. Fallback : 1ère opération decompose de l'OF.
        decompose_op = order.operation_ids.filtered(
            lambda o: o.operation_type == "decompose"
            and o.state == "progress"
        )[:1] or order.operation_ids.filtered(
            lambda o: o.operation_type == "decompose"
        )[:1]
        link_vals = {
            "engine_refurbish_order_id": order.id,
            "engine_refurbish_operation_id": decompose_op.id if decompose_op else False,
        }

        # v19.0.38.177.0 (Augustin 2026-06-09, option A) — DÉPLACEMENT du moteur
        # Réception → Atelier AVANT le démontage. Le moteur est reçu en Réception
        # (engine_location_repair_id) ; sans ce transfert, `source` resterait la
        # Réception et TOUTES les pièces décomposées y atterriraient. Or les
        # pièces doivent être posées à l'ATELIER (sur le porteur owner, là où se
        # font rectif/montage). On relocalise donc le moteur Réception → Atelier
        # (stock.move tracé sur l'op démontage, VIN + owner conservés), puis
        # `source` = Atelier → consume/produce s'ancrent sur l'Atelier.
        # v19.0.38.189.0 (Inc C — refonte zones) — destination = ZONE du poste de
        # DÉMONTAGE (Zone Valorisation), plus l'Atelier partagé : les pièces
        # décomposées atterrissent dans la zone Valorisation (cloisonnement par
        # étape). ÉVOLUTIF : la zone suit poste.location_id (éditable en UI, donc
        # réorganisation atelier = config, zéro code). Fallback Atelier si le poste
        # n'a pas de zone. (Variable `atelier` conservée = zone-dest pour diff min.)
        atelier = (
            (decompose_op and decompose_op._engine_zone())
            or company._get_engine_atelier_location()
        )
        if atelier and source != atelier:
            relocate = Move.create({
                "product_id": engine_product.id,
                "product_uom_qty": qty,
                "product_uom": engine_product.uom_id.id,
                "location_id": source.id,
                "location_dest_id": atelier.id,
                "company_id": company.id,
                **link_vals,
                **({"restrict_partner_id": owner.id} if owner else {}),
            })
            relocate._action_confirm()
            relocate.move_line_ids.unlink()
            relocate_ml_vals = {
                "move_id": relocate.id,
                "product_id": engine_product.id,
                "product_uom_id": engine_product.uom_id.id,
                "location_id": source.id,
                "location_dest_id": atelier.id,
                "quantity": qty,
                "picked": True,
                "company_id": company.id,
            }
            if vin:
                relocate_ml_vals["lot_id"] = vin.id
            if owner:
                relocate_ml_vals["owner_id"] = owner.id
            MoveLine.create(relocate_ml_vals)
            relocate._action_done()
            source = atelier

        # 3. Move CONSUME : moteur source → PRODUCTION.
        consume = Move.create({
            "product_id": engine_product.id,
            "product_uom_qty": qty,
            "product_uom": engine_product.uom_id.id,
            "location_id": source.id,
            "location_dest_id": prod_location.id,
            "company_id": company.id,
            # stock.move.name est computed/precompute v19 — on ne le pose pas
            # (cf convention des autres creates de ce service).
            **link_vals,
            **({"restrict_partner_id": owner.id} if owner else {}),
        })
        consume._action_confirm()
        # Move line consume explicite (lot VIN). v19.0.38.159.0 (Inc 3a drop
        # chariots) — plus de package source chariot : le moteur sort de son
        # emplacement WIP, owner conservé (q.package_id éventuel non répercuté ici,
        # le moteur reçu n'est pas en colis).
        consume.move_line_ids.unlink()
        consume_ml_vals = {
            "move_id": consume.id,
            "product_id": engine_product.id,
            "product_uom_id": engine_product.uom_id.id,
            "location_id": source.id,
            "location_dest_id": prod_location.id,
            "quantity": qty,
            "picked": True,
            "company_id": company.id,
        }
        if vin:
            consume_ml_vals["lot_id"] = vin.id
        if owner:
            consume_ml_vals["owner_id"] = owner.id
        MoveLine.create(consume_ml_vals)

        # 4. Moves PRODUCE : PRODUCTION → source/atelier, 1 move/feuille.
        produce_moves = Move.browse()
        # Pool de serials consommé 1 par 1 (1 ML qty=1 par serial).
        serial_iter_by_product = {
            pid: iter(lots) for pid, lots in serial_lots_by_product.items()
        }
        base_ml_vals = {}
        # v19.0.38.149.0 / v19.0.38.159.0 (Inc 2→3a drop chariots) — Les feuilles
        # décomposées atterrissent à l'emplacement WIP (source) avec owner=client :
        # c'est l'OWNER (pas un colis chariot) qui les isole. On NE pose PLUS de
        # result_package. Fab magasin (owner absent, sans dossier) : les feuilles
        # restent au WIP sans owner ni colis (cas non utilisé : la fab magasin
        # produit depuis le stock, pas par décompose).
        if owner:
            base_ml_vals["owner_id"] = owner.id
        for product, leaf_qty in leaf_qty_by_product.items():
            move_qty = max(1, int(leaf_qty or 1)) if product.tracking == "serial" \
                else (leaf_qty or 1.0)
            move = Move.create({
                "product_id": product.id,
                "product_uom_qty": move_qty,
                "product_uom": product.uom_id.id,
                "location_id": prod_location.id,
                "location_dest_id": source.id,
                "company_id": company.id,
                "price_unit": 0.0,
                **link_vals,
            })
            produce_moves |= move
        produce_moves._action_confirm()

        for move in produce_moves:
            product = move.product_id
            move.move_line_ids.unlink()
            if product.tracking == "serial":
                serial_iter = serial_iter_by_product.get(product.id)
                n = max(1, int(move.product_uom_qty or 1))
                for _i in range(n):
                    serial = next(serial_iter, False) if serial_iter else False
                    ml_vals = {
                        "move_id": move.id,
                        "product_id": product.id,
                        "product_uom_id": move.product_uom.id,
                        "location_id": prod_location.id,
                        "location_dest_id": source.id,
                        "quantity": 1.0,
                        "picked": True,
                        "company_id": company.id,
                    }
                    if serial:
                        ml_vals["lot_id"] = serial.id
                    ml_vals.update(base_ml_vals)
                    MoveLine.create(ml_vals)
            else:
                ml_vals = {
                    "move_id": move.id,
                    "product_id": product.id,
                    "product_uom_id": move.product_uom.id,
                    "location_id": prod_location.id,
                    "location_dest_id": source.id,
                    "quantity": move.product_uom_qty,
                    "picked": True,
                    "company_id": company.id,
                }
                product_lot = lot_by_product.get(product.id)
                if product_lot:
                    ml_vals["lot_id"] = product_lot.id
                ml_vals.update(base_ml_vals)
                MoveLine.create(ml_vals)
            # Costing : pièces récupérées = coût nul (cf mrp_unbuild l.248).
            move.price_unit = 0.0

        # 5. Validation : déplacement effectif des quants.
        (consume | produce_moves)._action_done()

        # 6a. Nettoyage du résidu sur l'emplacement PRODUCTION (critère #1 :
        # « zéro quantité fantôme au démontage »). Topologie unbuild : le consume
        # dépose +qty (moteur) sur la production, les produce y prélèvent -qty pour
        # CHAQUE composant (1 moteur != N pièces → la production ne s'équilibre
        # JAMAIS en quantité ; sans nettoyage, des quants négatifs s'accumulent,
        # ex. -48 demi-lunes par décompose).
        #
        # On ramène chaque quant production à zéro par ajustement DIRECT du niveau
        # de quant (`_update_available_quantity`, idiome natif documenté avec
        # `_unlink_zero_quants`) et NON par inventory adjustment : ce dernier
        # créerait un move de contrepartie qui ne ferait que RELOCALISER le fantôme
        # sur l'emplacement 'inventory'. Ici : aucun move, aucun SVL, aucune
        # contrepartie — on annule le résidu virtuel issu de la transformation.
        touched = (consume | produce_moves).product_id
        prod_residuals = Quant.search([
            ("location_id", "=", prod_location.id),
            ("product_id", "in", touched.ids),
            ("quantity", "!=", 0),
        ])
        for q in prod_residuals:
            Quant._update_available_quantity(
                q.product_id, q.location_id, -q.quantity,
                lot_id=q.lot_id, package_id=q.package_id, owner_id=q.owner_id,
            )
        # 6b. Filet final : purge des quants à 0 (le natif ne supprime jamais un
        # quant déplacé ; il reste à 0 sur la source). `_unlink_zero_quants` est un
        # balayage GLOBAL natif (ignore réservés / inventaire en cours) — couvre la
        # source du moteur et les résidus production remis à 0.
        Quant._unlink_zero_quants()

        _logger.info(
            "[engine.stock.flow] INC-1 décompose OF %s : moteur %s consommé, "
            "%s pièce(s) feuille produite(s) au WIP (owner %s).",
            order.name, vin.name if vin else engine_product.display_name,
            len(produce_moves), owner.display_name if owner else "—",
        )
        return produce_moves

    def reassemble_engine(self, refurbish_order):
        """v19.0.38.5.0 (INC-4 réassemblage) — REMONTE le moteur : consomme les
        pièces (owner=client) au WIP et RE-PRODUIT le moteur (MÊME lot VIN), via
        stock.move natifs (PAS mrp). Inverse exact de `decompose_engine`.

        Topologie miroir :
          - CONSUME : chaque pièce du WIP → PRODUCTION (sortie de stock).
          - PRODUCE : le moteur (VIN, qty) : PRODUCTION → emplacement de remontage
            (entrée de stock), `price_unit` = Σ(valeur composants consommés)
            [+ main d'œuvre].

        **GARDE SÉRIE** (= `_check_sn_uniqueness` mrp, cf inventaire drop mrp) : le
        lot VIN ne doit PAS déjà exister en stock INTERNE (qty>0) avant de
        re-produire (sinon doublon de série) → UserError. On RÉUTILISE le même lot
        VIN (jamais recréé) : invariant **VIN 1→0→1**.

        v19.0.38.159.0 (Inc 3a drop chariots) — source = quants OWNER=client au WIP
        (repli chariot supprimé). Sans owner → rien à remonter.

        Nettoyage no-fantôme identique à la décompose (résidus production → 0).

        Returns:
            stock.move — le move PRODUCE (moteur re-produit).
        """
        order = refurbish_order
        order.ensure_one()
        Move = self.env["stock.move"]
        MoveLine = self.env["stock.move.line"]
        Quant = self.env["stock.quant"]
        engine_product = order.refurbished_product_id
        vin = order.lot_id
        owner = order.owner_id
        company = order.company_id or self.env.company
        qty = order.product_qty or 1.0
        if not engine_product:
            raise UserError(_("L'OF de reconditionnement n'a pas de moteur cible."))
        if engine_product.tracking != "none" and not vin:
            raise UserError(_(
                "Le moteur est suivi par série : renseigne le lot (VIN) avant "
                "le remontage."
            ))
        prod_location = company._get_engine_production_location()
        if not prod_location:
            raise UserError(_(
                "Aucun emplacement de production (usage='production') configuré."
            ))
        # v19.0.38.149.0 / v19.0.38.159.0 (Inc 2→3a drop chariots) — les pièces de
        # CET OF à remonter = les quants owner=client à un emplacement interne (WIP),
        # qty>0 (hors moteur lui-même). L'OWNER les groupe (plus de chariot).
        if owner:
            source_quants = Quant.search([
                ("owner_id", "=", owner.id),
                ("location_id.usage", "=", "internal"),
                ("quantity", ">", 0),
                ("product_id", "!=", engine_product.id),
            ])
        else:
            source_quants = Quant.browse()
        if not source_quants:
            raise UserError(_(
                "Aucune pièce à remonter pour l'OF %s (aucune pièce owner=%s au "
                "WIP).", order.name, owner.name if owner else "—",
            ))
        # Emplacement de remontage = là où sont les pièces (le moteur y réapparaît).
        dest = source_quants[0].location_id

        # GARDE SÉRIE (invariant VIN 1→0→1) : le VIN ne doit pas déjà exister en
        # stock interne avant la re-production.
        if vin:
            existing = Quant.search([
                ("product_id", "=", engine_product.id),
                ("lot_id", "=", vin.id),
                ("location_id.usage", "=", "internal"),
                ("quantity", ">", 0),
            ])
            if existing:
                raise UserError(_(
                    "Le moteur série %(vin)s existe déjà en stock interne "
                    "(qty>0) : re-production refusée (invariant VIN 1→0→1). Il "
                    "doit être décomposé avant d'être remonté.",
                    vin=vin.name,
                ))

        link_vals = {"engine_refurbish_order_id": order.id}
        assembly_op = order.operation_ids.filtered(
            lambda o: o.operation_type == "assembly" and o.state == "progress"
        )[:1] or order.operation_ids.filtered(
            lambda o: o.operation_type == "assembly"
        )[:1]
        if assembly_op:
            link_vals["engine_refurbish_operation_id"] = assembly_op.id

        # v19.0.38.228.0 (Augustin — « on ne consomme que ce qui a été AMENÉ ») —
        # PIÈCES NEUVES niveau moteur (joints/visserie always_replace scrappés au
        # sablage) : le magasin les a apportées dans la zone du poste d'assemblage
        # (picking « Fournir la zone » validé, owner=société CHKEN). Le montage final
        # doit les consommer AUSSI (sinon le moteur est remonté sans elles). On scope
        # à la ZONE DU POSTE (pas le stock magasin général) : on ne prend QUE ce qui
        # a été physiquement déposé là pour CE montage. Additif : zone vide de CHKEN
        # en flux all-keep → aucun impact. La complétude (bloquer si PAS amené) est
        # portée par le gate de démarrage (cf _engine_start_blocking_reason assembly).
        company_partner = company.partner_id
        assembly_zone = assembly_op.workcenter_id.location_id if assembly_op else False
        if company_partner and assembly_zone:
            source_quants |= Quant.search([
                ("owner_id", "=", company_partner.id),
                ("location_id", "child_of", assembly_zone.id),
                ("quantity", ">", 0),
                ("product_id", "!=", engine_product.id),
            ])

        # 1. CONSUME : chaque pièce (owner=client OU neuf CHKEN amené en zone) → PROD.
        consume_moves = Move.browse()
        consume_value = 0.0
        for q in source_quants:
            product = q.product_id
            q_loc = q.location_id
            move = Move.create({
                "product_id": product.id,
                "product_uom_qty": q.quantity,
                "product_uom": product.uom_id.id,
                "location_id": q_loc.id,
                "location_dest_id": prod_location.id,
                "company_id": company.id,
                **link_vals,
                # v19.0.38.228.0 — owner PAR QUANT : client pour les cores, société
                # CHKEN pour le neuf amené en zone (sinon le quant CHKEN ne se
                # déstocke pas). En all-keep, q.owner_id == owner (client) → inchangé.
                **({"restrict_partner_id": q.owner_id.id} if q.owner_id else {}),
            })
            move._action_confirm()
            move.move_line_ids.unlink()
            ml_vals = {
                "move_id": move.id,
                "product_id": product.id,
                "product_uom_id": product.uom_id.id,
                "location_id": q_loc.id,
                "location_dest_id": prod_location.id,
                "quantity": q.quantity,
                "picked": True,
                "company_id": company.id,
            }
            if q.lot_id:
                ml_vals["lot_id"] = q.lot_id.id
            if q.package_id:
                ml_vals["package_id"] = q.package_id.id
            if q.owner_id:
                ml_vals["owner_id"] = q.owner_id.id
            MoveLine.create(ml_vals)
            consume_moves |= move
            consume_value += q.quantity * (product.standard_price or 0.0)

        # 2. PRODUCE : le moteur (VIN) → emplacement de remontage.
        # v19.0.38.154.0 (Inc 6b costing) — Valo = Σ composants + MAIN D'ŒUVRE des
        # opérations du MOTEUR (démontage/sablage/montage), SANS la rectif (déjà
        # portée par les sous-ensembles / lot.rectif_cost → pas de double-compte).
        # Moteur client (owner≠société) : move exclu du SVL (consignation) →
        # price_unit neutre ; il porte pour les flux société (ES / magasin).
        engine_labor = sum(
            order.operation_ids.filtered(
                lambda o: o.state == "done" and o.operation_type != "rectif"
            ).mapped("valuation_labor_cost")
        )
        price_unit = consume_value + engine_labor
        produce = Move.create({
            "product_id": engine_product.id,
            "product_uom_qty": qty,
            "product_uom": engine_product.uom_id.id,
            "location_id": prod_location.id,
            "location_dest_id": dest.id,
            "company_id": company.id,
            "price_unit": price_unit,
            **link_vals,
        })
        produce._action_confirm()
        produce.move_line_ids.unlink()
        produce_ml = {
            "move_id": produce.id,
            "product_id": engine_product.id,
            "product_uom_id": engine_product.uom_id.id,
            "location_id": prod_location.id,
            "location_dest_id": dest.id,
            "quantity": qty,
            "picked": True,
            "company_id": company.id,
        }
        if vin:
            produce_ml["lot_id"] = vin.id
        if owner:
            produce_ml["owner_id"] = owner.id
        MoveLine.create(produce_ml)
        produce.price_unit = price_unit

        # 3. Validation.
        (consume_moves | produce)._action_done()

        # 4. Nettoyage no-fantôme (résidus production → 0) — idem décompose.
        touched = (consume_moves | produce).product_id
        prod_residuals = Quant.search([
            ("location_id", "=", prod_location.id),
            ("product_id", "in", touched.ids),
            ("quantity", "!=", 0),
        ])
        for q in prod_residuals:
            Quant._update_available_quantity(
                q.product_id, q.location_id, -q.quantity,
                lot_id=q.lot_id, package_id=q.package_id, owner_id=q.owner_id,
            )
        Quant._unlink_zero_quants()

        _logger.info(
            "[engine.stock.flow] réassemblage OF %s : %s pièce(s) consommée(s), "
            "moteur %s re-produit (valeur %.2f) sur %s.",
            order.name, len(consume_moves),
            vin.name if vin else engine_product.display_name, price_unit,
            dest.complete_name,
        )
        return produce

    def route_finished_engine_to_reconditioned(
        self, refurbish_order, validate=False, origin=None,
    ):
        """v19.0.38.135.0 (spec Augustin 2026-06-07) — RANGE le moteur
        reconditionné réassemblé depuis son emplacement de fabrication vers le
        STOCK MOTEURS RECONDITIONNÉS (`_get_engine_reconditioned_location`), via
        picking interne natif laissé EN ATTENTE (validate=False) → le MAGASIN
        valide la mise en étagère (même geste que l'arrivée chariot / le rebut :
        bouton dashboard ou validation du transfert dans l'Inventaire).

        La livraison commerciale, elle, part de l'emplacement RÉEL du moteur
        (cf engine.dossier.action_create_delivery_picking_matching) : si le
        magasin n'a pas encore validé ce rangement, la livraison ANNULE ce
        transfert en attente et expédie directement depuis la fabrication
        (court-circuit voulu). Owner conservé (moteur client en MATCHING).

        No-op si pas de moteur en stock interne, pas d'emplacement recond, ou
        moteur déjà rangé (src == dest).

        Returns:
            stock.picking | False
        """
        order = refurbish_order
        if not order:
            return False
        order.ensure_one()
        company = order.company_id or self.env.company
        engine_product = order.refurbished_product_id
        vin = order.lot_id
        if not engine_product:
            return False
        dest = company._get_engine_reconditioned_location()
        if not dest:
            return False
        Quant = self.env["stock.quant"].sudo()
        domain = [
            ("product_id", "=", engine_product.id),
            ("location_id.usage", "=", "internal"),
            ("quantity", ">", 0),
        ]
        if vin:
            domain.append(("lot_id", "=", vin.id))
        quants = Quant.search(domain)
        if not quants:
            return False
        src = self._engine_single_source_location(
            quants, _("Rangement moteur — OF %s") % order.name,
        )
        if not src or src.id == dest.id:
            return False  # déjà rangé / produit directement en recond
        owner = order.owner_id
        picking_type = self.env["stock.picking.type"].search([
            ("code", "=", "internal"),
            ("warehouse_id.company_id", "=", company.id),
        ], limit=1)
        if not picking_type:
            raise UserError(_(
                "Aucun type d'opération interne configuré pour la société %s.",
                company.display_name,
            ))
        ctx = dict(self.env.context, engine_inter_wo_system_action=True)
        Picking = self.env["stock.picking"].sudo().with_context(ctx)
        Move = self.env["stock.move"].sudo().with_context(ctx)
        ML = self.env["stock.move.line"].sudo().with_context(ctx)
        total_qty = sum(quants.mapped("quantity"))
        picking = Picking.create({
            "picking_type_id": picking_type.id,
            "location_id": src.id,
            "location_dest_id": dest.id,
            "origin": origin
            or _("Rangement moteur reconditionné — OF %s") % order.name,
            "company_id": company.id,
        })
        move = Move.create({
            "product_id": engine_product.id,
            "product_uom_qty": total_qty,
            "product_uom": engine_product.uom_id.id,
            "location_id": src.id,
            "location_dest_id": dest.id,
            "picking_id": picking.id,
            "company_id": company.id,
        })
        for q in quants:
            ml_vals = {
                "move_id": move.id,
                "product_id": engine_product.id,
                "product_uom_id": engine_product.uom_id.id,
                "location_id": src.id,
                "location_dest_id": dest.id,
                "quantity": q.quantity,
                "picked": True,
                "picking_id": picking.id,
                "company_id": company.id,
            }
            if q.lot_id:
                ml_vals["lot_id"] = q.lot_id.id
            if q.owner_id:
                ml_vals["owner_id"] = q.owner_id.id
            ML.create(ml_vals)
        picking.action_confirm()
        # Estampille le dossier → le rangement remonte dans « Transferts » du
        # dossier et le magasin le retrouve par dossier_id.
        if order.dossier_id and "dossier_id" in picking._fields:
            picking.dossier_id = order.dossier_id.id
        if not validate:
            _logger.info(
                "[engine.stock.flow] Rangement moteur OF %s : picking %s "
                "%s → %s laissé en '%s' (validation magasin).",
                order.name, picking.name, src.complete_name,
                dest.complete_name, picking.state,
            )
            return picking
        picking.with_context(
            engine_inter_wo_system_action=True,
            skip_backorder=True,
            picking_ids_not_to_backorder=picking.ids,
        ).button_validate()
        _logger.info(
            "[engine.stock.flow] Rangement moteur OF %s : moteur %s rangé en "
            "%s (picking %s).",
            order.name, vin.name if vin else engine_product.display_name,
            dest.complete_name, picking.name,
        )
        return picking

    def reassemble_subassembly(self, refurbish_order, kit_product, qty=1.0,
                               link_operation=None):
        """v19.0.38.124.0 (Inc B) — MATÉRIALISE un sous-ensemble assemblé (ex.
        culasse assemblée Banc 1) au WIP : consomme les feuilles de CE sous-ensemble
        présentes au WIP (selon la BOM du kit, qté par banc) et produit 1
        `kit_product` au WIP. Les autres pièces (bloc/vilo en vrac, consommables)
        restent intactes.

        Décision archi (BOM) : culasse assemblée TÔT, short-bloc TARD (fab finale).
        La fab `reassemble_engine` est content-driven → elle consommera ensuite
        l'assemblé + le reste pour produire le moteur, sans ré-explosion BOM.

        v19.0.38.159.0 (Inc 3a drop chariots) — pièces lues par OWNER au WIP. Sans
        owner → no-op.

        v19.0.38.165.0 (Inc 3B core) — APPELÉE par l'ASSEMBLAGE d'un SOUS-OF culasse
        (`kit_product` = order.refurbished_product_id = 386/387). DEUX sous-OF
        culasse (B1 BOM 59 + B2 BOM 60) coexistent au MÊME owner WIP et partagent
        ~18 feuilles FONGIBLES (soupapes, demi-lunes, joints…, tracking='none').
        Lot-scoping de la consommation pour que B1 ne « mange » pas la part de B2 :

          1. On RESTREINT `source_quants` aux SEULS produits feuilles de CE kit
             (`leaf_qty`), en EXCLUANT le kit lui-même (anti-consommation d'une
             culasse déjà matérialisée) → on ne touche jamais l'autre culasse
             assemblée ni les pièces bloc/vilo.
          2. La consommation reste BORNÉE par `needed` PAR FEUILLE (boucle plus
             bas) : le pool fongible (2×qty au WIP) est ainsi SPLIT correctement —
             B1 prend ses 6 soupapes, B2 prendra les 6 restantes.
          3. Les feuilles BANK-SPÉCIFIQUES (culasse nue 1582 vs 1583, AAC banc 1
             vs 2…) sont des PRODUITS DISTINCTS, sérialisés : aucune ambiguïté
             inter-banc possible (la BOM de CE kit ne liste que les siennes).
          4. Pour les feuilles sérialisées, on PRÉFÈRE les quants dont le lot
             appartient au dossier de cet OF (tri), filet si plusieurs cores du
             même produit cohabitent.

        Returns:
            stock.move (produce du kit) | False (no-op si pas d'owner/BOM/feuilles).
        """
        order = refurbish_order
        order.ensure_one()
        Move = self.env["stock.move"]
        MoveLine = self.env["stock.move.line"]
        Quant = self.env["stock.quant"]
        Lot = self.env["stock.lot"]
        owner = order.owner_id
        company = order.company_id or self.env.company
        company_partner = company.partner_id
        if not kit_product or not owner:
            return False
        bom = self.env["engine.bom"]._engine_bom_find(
            kit_product, company_id=company.id,
        )
        # Sans BOM, rien à matérialiser. Cette méthode ne sert qu'aux sous-ensembles
        # ASSEMBLÉS (culasse) = produit fini DISTINCT de son core. Le bloc et le vilo
        # ne passent PAS ici : ce sont des PIÈCES du moteur rectifiées en place (le
        # bloc reçoit ses chemises via le wizard pièces optionnelles, le vilo rien).
        if not bom:
            _logger.warning(
                "[reassemble_subassembly] aucune BOM pour %s — matérialisation "
                "ignorée.", kit_product.display_name,
            )
            return False
        leaf_qty = bom._engine_explode_leaves(kit_product, qty)
        if not leaf_qty:
            return False
        prod_location = company._get_engine_production_location()
        if not prod_location:
            raise UserError(_(
                "Aucun emplacement de production (usage='production') configuré."
            ))
        # v19.0.38.165.0 (Inc 3B core, lot-scoping) — pièces de CE sous-ensemble
        # uniquement : quants owner=client au WIP, RESTREINTS aux feuilles de CE
        # kit (jamais l'autre culasse assemblée ni les pièces bloc/vilo). Le kit
        # lui-même est exclu (anti-consommation d'une culasse déjà matérialisée).
        leaf_ids = [p.id for p in leaf_qty if p.id != kit_product.id]
        if not leaf_ids:
            return False
        dossier = order.dossier_id
        source_quants = Quant.search([
            ("owner_id", "=", owner.id),
            ("location_id.usage", "=", "internal"),
            ("quantity", ">", 0),
            ("product_id", "in", leaf_ids),
        ])
        if not source_quants:
            return False
        # Préférence : pour départager des quants du même produit, ceux dont le lot
        # est rattaché à CE dossier passent d'abord (filet si plusieurs cores
        # cohabitent). Sans dossier → ordre stable par id.
        if dossier and "engine_dossier_id" in Lot._fields:
            source_quants = source_quants.sorted(
                key=lambda q: (
                    0 if q.lot_id and q.lot_id.engine_dossier_id == dossier else 1,
                    q.id,
                )
            )
        src = source_quants[0].location_id

        # v19.0.38.210.0 (fusion 1-op) — l'op qui matérialise le sous-ensemble est
        # désormais la RECTIF du sous-OF (passée en `link_operation`), plus une op
        # ASSY séparée. Fallback : op assembly (carrier/magasin) puis rectif, pour
        # rester compatible avec d'éventuels OF migrés portant encore une ASSY.
        link_op = link_operation or order.operation_ids.filtered(
            lambda o: o.operation_type in ("assembly", "rectif")
            and o.state in ("progress", "done")
        )[:1] or order.operation_ids.filtered(
            lambda o: o.operation_type in ("assembly", "rectif")
        )[:1]
        link_vals = {"engine_refurbish_order_id": order.id}
        if link_op:
            link_vals["engine_refurbish_operation_id"] = link_op.id

        # 1. CONSUME les feuilles du kit présentes au WIP owner (qté BOM par banc).
        # Borné par `needed` PAR FEUILLE → split correct du pool fongique entre B1/B2.
        consume_moves = Move.browse()
        consume_value = 0.0
        for leaf_product, needed in leaf_qty.items():
            remaining = needed
            for q in source_quants.filtered(
                lambda qt: qt.product_id == leaf_product and qt.quantity > 0
            ):
                if remaining <= 0:
                    break
                take = min(q.quantity, remaining)
                move = Move.create({
                    "product_id": leaf_product.id,
                    "product_uom_qty": take,
                    "product_uom": leaf_product.uom_id.id,
                    "location_id": q.location_id.id,
                    "location_dest_id": prod_location.id,
                    "company_id": company.id,
                    **link_vals,
                    **({"restrict_partner_id": owner.id} if owner else {}),
                })
                move._action_confirm()
                move.move_line_ids.unlink()
                ml = {
                    "move_id": move.id,
                    "product_id": leaf_product.id,
                    "product_uom_id": leaf_product.uom_id.id,
                    "location_id": q.location_id.id,
                    "location_dest_id": prod_location.id,
                    "quantity": take,
                    "picked": True,
                    "company_id": company.id,
                }
                if q.lot_id:
                    ml["lot_id"] = q.lot_id.id
                if q.package_id:
                    ml["package_id"] = q.package_id.id
                if owner:
                    ml["owner_id"] = owner.id
                MoveLine.create(ml)
                consume_moves |= move
                consume_value += take * (leaf_product.standard_price or 0.0)
                remaining -= take
            # v19.0.38.211.0 (règle Augustin) — PIÈCES NEUVES : si la pièce
            # d'origine (client) est MANQUANTE (remaining>0 après conso client) ET
            # qu'elle n'est PAS « à réparer », on pose du NEUF (stock CHKEN, owner
            # société). Une pièce à réparer est rectifiée et réutilisée (jamais
            # remplacée) ; une pièce manquante = scrappée au sablage (always_replace
            # / verdict à remplacer) → on pioche le neuf du magasin. Le neuf consommé
            # est valorisé dans le sous-ensemble assemblé (consume_value).
            if remaining > 0 and company_partner:
                leaf_to_repair = bool(dossier) and bool(Lot.search_count([
                    ("product_id", "=", leaf_product.id),
                    ("engine_dossier_id", "=", dossier.id),
                    ("repair_state", "=", "to_repair"),
                ]))
                if not leaf_to_repair:
                    for q in Quant.search([
                        ("product_id", "=", leaf_product.id),
                        ("owner_id", "=", company_partner.id),
                        ("location_id.usage", "=", "internal"),
                        ("quantity", ">", 0),
                    ]):
                        if remaining <= 0:
                            break
                        take = min(q.quantity, remaining)
                        move = Move.create({
                            "product_id": leaf_product.id,
                            "product_uom_qty": take,
                            "product_uom": leaf_product.uom_id.id,
                            "location_id": q.location_id.id,
                            "location_dest_id": prod_location.id,
                            "company_id": company.id,
                            "restrict_partner_id": company_partner.id,
                            **link_vals,
                        })
                        move._action_confirm()
                        move.move_line_ids.unlink()
                        nml = {
                            "move_id": move.id,
                            "product_id": leaf_product.id,
                            "product_uom_id": leaf_product.uom_id.id,
                            "location_id": q.location_id.id,
                            "location_dest_id": prod_location.id,
                            "quantity": take,
                            "picked": True,
                            "company_id": company.id,
                            "owner_id": company_partner.id,
                        }
                        if q.lot_id:
                            nml["lot_id"] = q.lot_id.id
                        MoveLine.create(nml)
                        consume_moves |= move
                        consume_value += take * (leaf_product.standard_price or 0.0)
                        remaining -= take
            if remaining > 0:
                _logger.warning(
                    "[reassemble_subassembly] %s : manque %.0f × %s au WIP "
                    "(matérialisation partielle ; pièce à réparer non revenue, ou "
                    "neuf indisponible au magasin).",
                    kit_product.display_name, remaining, leaf_product.display_name,
                )
        if not consume_moves:
            return False

        # 2. PRODUCE 1 kit assemblé → WIP (owner conservé).
        kit_lot = False
        if kit_product.tracking != "none":
            lot_vals = {"product_id": kit_product.id, "company_id": company.id}
            # v19.0.38.269.0 — SN métier (CU/BL/VL/…) au lieu de la séquence
            # stock.lot générique « 0000076 ».
            sn = self._engine_next_lot_name(kit_product)
            if sn:
                lot_vals["name"] = sn
            if order.dossier_id and "engine_dossier_id" in Lot._fields:
                lot_vals["engine_dossier_id"] = order.dossier_id.id
            kit_lot = Lot.create(lot_vals)
        produce = Move.create({
            "product_id": kit_product.id,
            "product_uom_qty": qty,
            "product_uom": kit_product.uom_id.id,
            "location_id": prod_location.id,
            "location_dest_id": src.id,
            "company_id": company.id,
            "price_unit": consume_value,
            **link_vals,
        })
        produce._action_confirm()
        produce.move_line_ids.unlink()
        pml = {
            "move_id": produce.id,
            "product_id": kit_product.id,
            "product_uom_id": kit_product.uom_id.id,
            "location_id": prod_location.id,
            "location_dest_id": src.id,
            "quantity": qty,
            "picked": True,
            "company_id": company.id,
        }
        # v19.0.38.159.0 (Inc 3a drop chariots) — owner-based : pas de colis
        # (result_package chariot supprimé).
        if owner:
            pml["owner_id"] = owner.id
        if kit_lot:
            pml["lot_id"] = kit_lot.id
        MoveLine.create(pml)

        (consume_moves | produce)._action_done()

        # 3. Nettoyage no-fantôme (résidus production → 0).
        touched = (consume_moves | produce).product_id
        for q in Quant.search([
            ("location_id", "=", prod_location.id),
            ("product_id", "in", touched.ids),
            ("quantity", "!=", 0),
        ]):
            Quant._update_available_quantity(
                q.product_id, q.location_id, -q.quantity,
                lot_id=q.lot_id, package_id=q.package_id, owner_id=q.owner_id,
            )
        Quant._unlink_zero_quants()
        _logger.info(
            "[engine.stock.flow] Sous-OF %s : %s matérialisé(e) au WIP (owner %s) "
            "(%s feuille(s) consommée(s), valeur %.2f).",
            order.name, kit_product.display_name,
            owner.display_name if owner else "—",
            len(consume_moves), consume_value,
        )
        return produce

    def produce_from_stock(self, refurbish_order):
        """v19.0.38.156.0 (Inc 3/9 — Augustin) — FABRICATION MAGASIN make-to-stock,
        SANS chariot : réserve les COMPOSANTS IMMÉDIATS au stock société (sous-
        ensembles assemblés gardés, kits phantom explosés, matière première), les
        consomme, et produit le produit fini (moteur OU pièce simple) au stock.
        Couvre la chemise (1 matière) ET le moteur fab-magasin (top-composants).
        Si un composant manque au stock → UserError listant le manque (à procurer :
        achat, ou sous-OF de fabrication du sous-ensemble). Coût = composants +
        main d'œuvre → price_unit.
        """
        order = refurbish_order
        order.ensure_one()
        Move = self.env["stock.move"]
        MoveLine = self.env["stock.move.line"]
        Quant = self.env["stock.quant"]
        Lot = self.env["stock.lot"]
        company = order.company_id or self.env.company
        product = order.refurbished_product_id
        bom = order.bom_id
        qty = order.product_qty or 1.0
        if not product or not bom:
            raise UserError(_("OF de fabrication simple sans produit ou nomenclature."))
        prod_location = company._get_engine_production_location()
        wh = self.env["stock.warehouse"].search(
            [("company_id", "=", company.id)], order="sequence,id", limit=1)
        stock_loc = wh.lot_stock_id
        leaves = bom._engine_top_components(product, qty)
        if not leaves:
            raise UserError(_("Nomenclature de fabrication vide (aucun composant)."))
        link = {"engine_refurbish_order_id": order.id}
        # 1. CONSUME les composants (réservés au stock société).
        consume_moves = Move.browse()
        consume_value = 0.0
        missing = []
        for matiere, need in leaves.items():
            mv = Move.create({
                "product_id": matiere.id, "product_uom_qty": need,
                "product_uom": matiere.uom_id.id, "location_id": stock_loc.id,
                "location_dest_id": prod_location.id, "company_id": company.id,
                **link,
            })
            mv._action_confirm()
            mv._action_assign()
            reserved = sum(mv.move_line_ids.mapped("quantity"))
            if reserved < need - 1e-6:
                missing.append((matiere, need - reserved))
            mv.move_line_ids.write({"picked": True})
            consume_value += need * (matiere.standard_price or 0.0)
            consume_moves |= mv
        if missing:
            consume_moves._action_cancel()
            raise UserError(_(
                "Matière insuffisante au stock pour fabriquer %(p)s : %(m)s. "
                "Réapprovisionner la matière (achat) avant de fabriquer.",
            ) % {"p": product.display_name,
                 "m": ", ".join("%s (manque %g)" % (x.display_name, q) for x, q in missing)})
        # 2. PRODUCE la pièce → stock (coût = matière + main d'œuvre usinage).
        labor = sum(order.operation_ids.filtered(
            lambda o: o.state == "done").mapped("valuation_labor_cost"))
        produce = Move.create({
            "product_id": product.id, "product_uom_qty": qty,
            "product_uom": product.uom_id.id, "location_id": prod_location.id,
            "location_dest_id": stock_loc.id, "company_id": company.id,
            "price_unit": consume_value + labor, **link,
        })
        produce._action_confirm()
        produce.move_line_ids.unlink()
        pml = {
            "move_id": produce.id, "product_id": product.id,
            "product_uom_id": product.uom_id.id, "location_id": prod_location.id,
            "location_dest_id": stock_loc.id, "quantity": qty, "picked": True,
            "company_id": company.id,
        }
        if product.tracking != "none":
            # v19.0.38.269.0 — SN métier : moteur fab magasin → ENG-YYYY-xxxxx
            # (séquence engine.motor), pièce → préfixe catégorie (CU/BL/VL/…).
            lot_vals = {"product_id": product.id, "company_id": company.id}
            sn = self._engine_next_lot_name(product)
            if sn:
                lot_vals["name"] = sn
            lot = Lot.create(lot_vals)
            pml["lot_id"] = lot.id
        MoveLine.create(pml)
        (consume_moves | produce)._action_done()
        # Nettoyage no-fantôme (résidus production → 0).
        touched = (consume_moves | produce).product_id
        for q in Quant.search([
            ("location_id", "=", prod_location.id),
            ("product_id", "in", touched.ids), ("quantity", "!=", 0),
        ]):
            Quant._update_available_quantity(
                q.product_id, q.location_id, -q.quantity,
                lot_id=q.lot_id, package_id=q.package_id, owner_id=q.owner_id)
        Quant._unlink_zero_quants()
        _logger.info(
            "[engine.stock.flow] Fabrication simple OF %s : %s produit (coût %.2f) "
            "depuis %s matière(s).", order.name, product.display_name,
            consume_value + labor, len(consume_moves))
        return produce

    # v19.0.38.87.0 — `consume_subassembly_from_stock` RETIRÉ (code mort) : son
    # unique appelant était le levier source=stock du button_start, supprimé avec
    # le champ `source`. La prise d'un sous-ensemble fini au stock passe désormais
    # par le wizard « Remplir le chariot » (create_fill_chariot_picking), qui
    # charge le produit fini sur le chariot comme n'importe quelle pièce.

    def consume_optional_part(self, refurbish_order, product, qty):
        """v19.0.38.85.0 — Consommation d'une pièce OPTIONNELLE (ex. chemises)
        ajoutée à la main au poste, depuis le MAGASIN (PAS le chariot).

        Cas d'usage : au rectif bloc, le rectifieur (l'expert) décide de poser N
        chemises. Il va les chercher au magasin et les consomme pour le dossier.
        On crée un stock.move magasin → production (consommation interne),
        rattaché à l'OF, SANS engine_restrict_package_id → il se réserve
        normalement depuis le magasin. Décrémente le magasin de N. Lève UserError
        si le stock magasin est insuffisant (réassort nécessaire) plutôt que de
        créer un quant négatif.

        Args:
            refurbish_order (engine.refurbish.order): l'OF.
            product (product.product): la pièce optionnelle (ex. chemise).
            qty (float): quantité à consommer (> 0).

        Returns:
            stock.move — le mouvement consommé (done), ou recordset vide.
        """
        order = refurbish_order
        order.ensure_one()
        if not product or qty <= 0:
            return self.env["stock.move"]
        company = order.company_id or self.env.company
        magasin = getattr(company, "engine_location_magasin_id", False)
        if not magasin:
            raise UserError(_(
                "Aucun emplacement Magasin configuré pour la société %(c)s.",
                c=company.display_name,
            ))
        prod_loc = company._get_engine_production_location()
        if not prod_loc:
            raise UserError(_(
                "Aucun emplacement de production configuré pour la société %(c)s.",
                c=company.display_name,
            ))
        Move = self.env["stock.move"]
        move = Move.create({
            # v19.0.38.131.0 — PAS de "name" : stock.move.name est computed en
            # Odoo 19 (piège CLAUDE.md §5) → "Invalid field 'name'" à la create.
            "product_id": product.id,
            "product_uom_qty": qty,
            "product_uom": product.uom_id.id,
            "location_id": magasin.id,
            "location_dest_id": prod_loc.id,
            "company_id": company.id,
            "engine_refurbish_order_id": order.id,
            "engine_is_optional_part": True,
        })
        move._action_confirm()
        move._action_assign()
        if move.state != "assigned":
            move._action_cancel()
            raise UserError(_(
                "Stock insuffisant au magasin pour « %(p)s » (demandé %(q)s). "
                "Réassort nécessaire avant de poser cette pièce.",
                p=product.display_name, q=qty,
            ))
        move.picked = True
        move._action_done()
        _logger.info(
            "[engine.stock.flow] OF %s : %s × %s consommée(s) depuis le magasin "
            "(pièce optionnelle ajoutée au poste).",
            order.name, qty, product.display_name,
        )
        return move

    def create_fill_chariot_picking(self, refurbish_order, items):
        """v19.0.38.85.0 (Phase B fab magasin) — Transfert interne NATIF
        stock → atelier (WIP) pour COMPLÉTER les pièces d'un OF avant la fab.

        Le magasin pioche au stock les pièces choisies (sous-ensembles finis et/ou
        pièces) et les amène à l'atelier. Le transfert est créé en `assigned` mais
        N'EST PAS validé : le magasin le traite au **code-barres natif** (scanne
        chaque pièce — le lot scanné porte son `repair_state`) puis valide.

        v19.0.38.159.0 (Inc 3a drop chariots) — plus de `result_package` chariot :
        les pièces atterrissent au WIP atelier. Si l'OF a un owner (flux client),
        on le pose sur les move lines pour que l'isolation par owner soit respectée
        (les pièces complétées rejoignent le lot owner=client au WIP).

        Args:
            refurbish_order (engine.refurbish.order): l'OF.
            items (list[tuple[product.product, float]]): pièces + quantités à charger.

        Returns:
            stock.picking — le transfert (à scanner/valider par le magasin).
        """
        order = refurbish_order
        order.ensure_one()
        company = order.company_id or self.env.company
        warehouse = self.env["stock.warehouse"].search(
            [("company_id", "=", company.id)], limit=1,
        )
        src = warehouse.lot_stock_id
        dest = company._get_engine_atelier_location() or src
        pt = self.env["stock.picking.type"].search([
            ("code", "=", "internal"), ("company_id", "=", company.id),
        ], limit=1)
        if not (src and dest and pt):
            raise UserError(_(
                "Configuration stock incomplète (emplacement source/atelier ou "
                "type de transfert interne) pour la société %(c)s.",
                c=company.display_name,
            ))
        owner = order.owner_id
        Picking = self.env["stock.picking"]
        Move = self.env["stock.move"]
        picking = Picking.create({
            "picking_type_id": pt.id,
            "location_id": src.id,
            "location_dest_id": dest.id,
            "company_id": company.id,
            "origin": _("Complément pièces %(of)s", of=order.name),
        })
        for product, qty in items:
            if not product or qty <= 0:
                continue
            # v19 : stock.move.name est COMPUTED — ne PAS le poser à la create
            # (sinon ValueError: Invalid field 'name'). cf piège Odoo 19 connu.
            Move.create({
                "product_id": product.id,
                "product_uom_qty": qty,
                "product_uom": product.uom_id.id,
                "location_id": src.id,
                "location_dest_id": dest.id,
                "picking_id": picking.id,
                "company_id": company.id,
                "engine_refurbish_order_id": order.id,
            })
        picking.action_confirm()
        picking.action_assign()
        # v19.0.38.159.0 (Inc 3a drop chariots) — dépose au WIP avec owner=client
        # (rejoint le lot owner au WIP) au lieu d'un colis chariot.
        if owner and picking.move_line_ids:
            picking.move_line_ids.write({"owner_id": owner.id})
        # Filet appro : pièces non entièrement réservées (manque au stock) →
        # demande(s) de prix brouillon. Le réassort natif reste la 1ère ligne ;
        # ce cas doit rester rare.
        self._engine_rfq_for_picking_shortfall(picking)
        _logger.info(
            "[engine.stock.flow] OF %s : transfert de complément pièces créé "
            "(%s ligne(s)), à scanner par le magasin.",
            order.name, len(picking.move_ids),
        )
        return picking

    def switch_es_owner_to_company(self, carrier):
        """Bascule d'ownership ÉCHANGE STANDARD : client → CHECK ENGINE, au Go.

        Règle métier (Augustin 2026-06-09) : owner=client UNIQUEMENT matching /
        garantie / usinage ; pour l'ES, au **Go client**, CHKEN ACQUIERT le moteur
        (reprise) → toutes les pièces du dossier (moteur reçu + pièces décomposées)
        passent owner client → `company.partner_id`, pour entrer en stock CHKEN au
        coût de reconditionnement.

        Re-greffe de l'ancien `engine_es_owner_switch` (supprimé au drop mrp, qui
        était scopé par le CHARIOT — disparu). Scoping désormais par les LOTS du
        dossier (lot.dossier_id + moteur) ET les lots produits par le décompose du
        carrier → précis pour les pièces sériées (moteur, culasse, bloc, vilo), qui
        sont justement celles qui entrent en stock ES.

        Idempotent (skip si déjà CHKEN). Défensif (jamais de raise — appelé au Go).
        """
        carrier.ensure_one()
        dossier = carrier.dossier_id
        client = carrier.owner_id
        company = carrier.company_id or self.env.company
        company_partner = company.partner_id
        if not client or not company_partner or client == company_partner:
            return
        Quant = self.env["stock.quant"].sudo()
        Lot = self.env["stock.lot"]
        # Scoping dossier-précis (4 signaux convergents) : lots produits par le
        # décompose du carrier + lots estampillés engine_refurbish_order_id=carrier
        # + lots rattachés au dossier (engine_dossier_id) + lot du moteur reçu.
        lot_ids = set(
            carrier.move_ids.filtered(
                lambda m: m.engine_refurbish_operation_id
                and m.engine_refurbish_operation_id.operation_type == "decompose"
            ).move_line_ids.mapped("lot_id").ids
        )
        lot_ids |= set(Lot.search([("engine_refurbish_order_id", "=", carrier.id)]).ids)
        if dossier:
            lot_ids |= set(Lot.search([("engine_dossier_id", "=", dossier.id)]).ids)
            if dossier.lot_id:
                lot_ids.add(dossier.lot_id.id)
        flipped = 0
        if lot_ids:
            quants = Quant.search([
                ("owner_id", "=", client.id),
                ("location_id.usage", "=", "internal"),
                ("company_id", "=", company.id),
                ("quantity", ">", 0),
                ("lot_id", "in", list(lot_ids)),
            ])
            if quants:
                quants.write({"owner_id": company_partner.id})
                flipped = len(quants)
        # v19.0.38.266.0 — pièces NON TRACÉES du démontage ES : sans lot, le
        # scoping ci-dessus les laissait owner=client à jamais → le sablage ES
        # (route owner=CHKEN après le switch) ne les trouvait plus (zone Valo
        # pleine, sablage à vide ; vécu E2E nuit, dossier ES/0027 : 9 sériées
        # basculées, 455 fongibles oubliées). On bascule aussi les quants SANS
        # lot owner=client dans les zones ATELIER — le scope physique
        # qu'apportait l'ancien chariot. Limitation connue : deux dossiers
        # atelier simultanés du même client mélangent leurs fongibles
        # (cf feedback_owner_isolation_per_client_not_per_engine).
        atelier = (
            company._get_engine_atelier_location()
            if hasattr(company, "_get_engine_atelier_location") else False
        )
        if atelier:
            untracked = Quant.search([
                ("owner_id", "=", client.id),
                ("location_id", "child_of", atelier.id),
                ("company_id", "=", company.id),
                ("quantity", ">", 0),
                ("lot_id", "=", False),
            ])
            if untracked:
                untracked.write({"owner_id": company_partner.id})
                flipped += len(untracked)
        # Moves de conso encore ouverts du carrier : re-key restrict_partner_id
        # (sinon ils ne réserveraient plus que des quants client, désormais absents).
        open_moves = carrier.move_ids.filtered(
            lambda m: m.state not in ("done", "cancel")
            and m.restrict_partner_id == client
        )
        if open_moves:
            open_moves.write({"restrict_partner_id": company_partner.id})
        # Owner du dossier + de l'OF carrier → CHKEN. owner_different_from_partner
        # passe à True pour que le compute `_compute_owner_id` PRÉSERVE la valeur
        # CHKEN (sinon il la réécraserait à partner_id).
        if dossier and dossier.owner_id == client:
            dossier.write({
                "owner_different_from_partner": True,
                "owner_id": company_partner.id,
            })
        carrier.owner_id = company_partner.id
        _logger.info(
            "[ES owner switch] dossier %s : %s quant(s) + OF %s basculés owner "
            "%s → CHKEN au Go (acquisition échange standard).",
            dossier.ref if dossier else "?", flipped, carrier.name, client.name,
        )

    def route_produced_to_storage(self, order, produce):
        """v19.0.38.252.0 (audit pré-démo) — RANGEMENT d'un produit fini de
        FABRICATION MAGASIN : picking EN ATTENTE du lieu de production (stock
        racine, dest du move produce) vers le stockage cible :
          - MOTEUR (sérié, sans engine_rectif_mode) → Stock moteurs reconditionnés
            (c'est là que la livraison ES pioche) ;
          - sous-ensemble / pièce (chemise…) → Magasin (putaway étagère à la
            validation magasinier).
        Sans ce maillon, le produit fini stagnait au stock racine (149), invisible
        du magasin. No-op si rien à ranger / pas d'emplacement / déjà au bon
        endroit. Returns: stock.picking (vide si no-op)."""
        Picking = self.env["stock.picking"]
        if not produce:
            return Picking.browse()
        order.ensure_one()
        company = order.company_id or self.env.company
        product = produce.product_id
        dest = False
        if (product.tracking == "serial"
                and not product.product_tmpl_id.engine_rectif_mode):
            dest = company._get_engine_reconditioned_location()
        if not dest:
            dest = company.engine_location_magasin_id
        src = produce.location_dest_id
        if not dest or not src or dest.id == src.id:
            return Picking.browse()
        dom = [
            ("product_id", "=", product.id),
            ("location_id", "=", src.id),
            ("quantity", ">", 0),
            ("owner_id", "=", False),
        ]
        lots = produce.move_line_ids.lot_id
        if lots:
            dom.append(("lot_id", "in", lots.ids))
        quants = self.env["stock.quant"].search(dom)
        if not quants:
            return Picking.browse()
        return self._engine_build_zone_picking(order, src, dest, quants)

    def _engine_rfq_for_picking_shortfall(self, picking):
        """v19.0.38.85.0 (Phase B) — Crée des demandes de prix BROUILLON pour les
        pièces d'un transfert non entièrement réservées (manque au stock), groupées
        par fournisseur principal. No-op si tout est réservé ou si la pièce manquante
        n'a pas de fournisseur (réassort à régler à la main). Un humain valide la
        RFQ → commande."""
        Purchase = self.env["purchase.order"]
        by_supplier = {}
        for move in picking.move_ids:
            reserved = sum(move.move_line_ids.mapped("quantity"))
            shortfall = (move.product_uom_qty or 0.0) - reserved
            if shortfall <= 0:
                continue
            seller = move.product_id.seller_ids[:1]
            if not seller or not seller.partner_id:
                continue
            by_supplier.setdefault(seller.partner_id, []).append(
                (move.product_id, shortfall)
            )
        created = Purchase.browse()
        for partner, lines in by_supplier.items():
            po = Purchase.create({
                "partner_id": partner.id,
                "origin": picking.origin or "",
                "order_line": [
                    (0, 0, {
                        "product_id": product.id,
                        "product_qty": qty,
                        "name": product.display_name,
                    })
                    for product, qty in lines
                ],
            })
            created |= po
        if created:
            picking.message_post(body=_(
                "Pièces manquantes au stock pour remplir le chariot → %(n)s "
                "demande(s) de prix créée(s) (brouillon, à valider).",
                n=len(created),
            ))
        return created
