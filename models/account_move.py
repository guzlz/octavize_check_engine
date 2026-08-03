# -*- coding: utf-8 -*-
# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

import logging

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)


class AccountMove(models.Model):
    """Override action_post() pour le workflow ES :
    quand une facture d'acompte est postée, créer immédiatement le
    picking de livraison du moteur reconditionné (ES early delivery).

    Le bloc CRM stage advancement (legacy) a été retiré : le state du
    dossier engine.dossier est piloté par les boutons header et la sync
    statut métier moteur.
    """

    _inherit = "account.move"

    # v3.25-t : champs métier propagés depuis les SO lines de la facture
    # pour afficher Dossier / Type d'OF / Type de moteur en form facture.
    # Utilise un compute (pas related direct) car invoice_line_ids.sale_line_ids
    # est une chaîne multi-O2M qui ne supporte pas un related simple.
    engine_dossier_id = fields.Many2one(
        "engine.dossier",
        string="Dossier atelier",
        compute="_compute_engine_metadata",
        store=True,
        index=True,
    )
    engine_type_OF = fields.Selection(
        selection=[
            ("MATCHING", "Matching"),
            ("ES", "ES"),
            ("USINAGE", "Usinage"),
            ("GARANTIE", "Garantie"),
        ],
        string="Type d'OF",
        compute="_compute_engine_metadata",
        store=True,
    )
    engine_motor_serie_id = fields.Many2one(
        "product.template",
        string="Type de moteur",
        compute="_compute_engine_metadata",
        store=True,
    )
    engine_motor_model_id = fields.Many2one(
        "product.product",
        string="Modèle moteur",
        compute="_compute_engine_metadata",
        store=True,
    )
    # Related sur company pour filtrer l'affichage du bloc atelier moteur :
    # uniquement sur les factures de la société CHECK ENGINE (atelier),
    # pas pour Flat Experts SAS ou GmbH.
    company_engine_workshop_enabled = fields.Boolean(
        related="company_id.engine_workshop_enabled",
        store=False,
    )

    @api.depends("invoice_line_ids.sale_line_ids.order_id.dossier_id")
    def _compute_engine_metadata(self):
        for move in self:
            so = move.invoice_line_ids.sale_line_ids.order_id[:1]
            dossier = so.dossier_id if so else self.env["engine.dossier"]
            move.engine_dossier_id = dossier
            move.engine_type_OF = dossier.type_OF if dossier else False
            move.engine_motor_serie_id = (
                dossier.motor_serie_id if dossier else False
            )
            move.engine_motor_model_id = (
                dossier.motor_model_id if dossier else False
            )

    def action_post(self):
        res = super().action_post()
        for move in self:
            if move.move_type != "out_invoice":
                continue
            sale_orders = move.line_ids.sale_line_ids.order_id
            for order in sale_orders:
                # Transition dossier → acompte quand facture postée
                if order.dossier_id and order.dossier_id.state == "devis_confirme":
                    order.dossier_id.state = "acompte"
        # v19.0.33.0.60 (B2) — Le déclenchement du picking outgoing ES
        # est désormais sur `_invoice_paid_hook` (= acompte effectivement
        # payée, pas juste postée). Cohérent avec la spec Augustin :
        # "auto-création picking dès facture acompte PAYÉE".
        return res

    # v3.11.32 (2026-05-09) : déclencheur "à planifier" déplacé sur la
    # planification de la réception (cf engine_dossier._notify_to_plan,
    # appelé depuis engine.plan.reception.wizard.action_confirm). Avant
    # cette version, déclenché sur acompte validée.

    def _invoice_paid_hook(self):
        """Sprint 14 P0 Phase B fix B-001 (Augustin 2026-04-30) — transition
        dossier `acompte → acompte_paye` quand la facture acompte est
        réconciliée intégralement.

        Avant : override `write({"payment_state": ...})` qui ne se déclenchait
        pas car Odoo natif passe par compute, pas write direct.
        Maintenant : hook natif Odoo `_invoice_paid_hook` appelé à chaque
        réconciliation paiement → facture (mécanisme robuste, fonctionne
        avec tous les modes de paiement natifs).

        v19.0.33.0.60 (B2) — déclenche aussi `_create_es_early_delivery`
        sur les factures acompte ES payées (vs juste postées en v33.0.59
        et antérieures). Ainsi le picking outgoing est créé au moment où
        l'acompte est effectivement encaissé.
        """
        super()._invoice_paid_hook()
        for move in self:
            if move.move_type != "out_invoice":
                continue
            sale_orders = move.line_ids.sale_line_ids.order_id
            is_downpayment = move._is_downpayment()
            for order in sale_orders:
                if order.dossier_id and order.dossier_id.state == "acompte":
                    order.dossier_id.state = "acompte_paye"
                # B2 — picking outgoing auto sur facture ES acompte payée.
                if (
                    is_downpayment
                    and order.type_OF == "ES"
                    and order.motor_model_id
                    and not (
                        order.dossier_id
                        and order.dossier_id.type_OF == "MATCHING"
                    )
                ):
                    self._create_es_early_delivery(order)

    def _create_es_early_delivery(self, sale_order):
        """Crée un picking outgoing pour livrer immédiatement un moteur
        reconditionné depuis le stock dès l'acompte ES posté/payé.

        v19.0.33.0.60 (B2) — utilise le lot réservé via B0 si dispo
        (sale_order.engine_reserved_lot_ids). Source du picking = location
        du lot réservé (sous-pool engine_location_repaired_ids). Pose
        explicitement le lot_id sur la move_line pour garantir la sortie
        du bon moteur.
        """
        existing_delivery = self.env["stock.picking"].search(
            [
                ("sale_id", "=", sale_order.id),
                ("picking_type_id.code", "=", "outgoing"),
                ("state", "!=", "cancel"),
            ],
            limit=1,
        )
        if existing_delivery:
            return

        company = sale_order.company_id or self.env.company
        motor_model = sale_order.motor_model_id

        # v19.0.33.0.60 (B2) — Priorité : lot réservé via B0 (engine_reserved_lot_ids).
        # Filtre par produit du devis et lot.product_id == motor_model.
        reserved_lots = self.env["stock.lot"]
        if (
            "engine_reserved_lot_ids" in sale_order._fields
            and "reserved_sale_order_id" in self.env["stock.lot"]._fields
        ):
            reserved_lots = sale_order.engine_reserved_lot_ids.filtered(
                lambda l: l.product_id == motor_model
            )
        source_location = False
        target_lot = False
        if reserved_lots:
            target_lot = reserved_lots[:1]
            # Source = location du lot réservé (1er quant positif).
            quants = target_lot.quant_ids.filtered(lambda q: q.quantity > 0)
            if quants:
                source_location = quants[0].location_id

        # Fallback : pool engine_reconditioned (location par défaut historique).
        if not source_location:
            source_location = company._get_engine_reconditioned_location()
        if not source_location:
            _logger.warning(
                "ES early delivery: reconditioned location not found for %s.",
                company.name,
            )
            return

        picking_type = self.env["stock.picking.type"].search(
            [
                ("code", "=", "outgoing"),
                ("warehouse_id.company_id", "=", company.id),
            ],
            limit=1,
        )
        if not picking_type:
            return

        # v19.0.31.0.50 : pose company_id explicite + with_company().
        picking = self.env["stock.picking"].with_company(company).with_context(
            default_move_type="direct",
        ).create({
            "picking_type_id": picking_type.id,
            "location_id": source_location.id,
            "location_dest_id": picking_type.default_location_dest_id.id,
            "partner_id": sale_order.partner_id.id,
            "origin": _("SE Early Delivery - %s") % sale_order.name,
            "sale_id": sale_order.id,
            "dossier_id": sale_order.dossier_id.id if sale_order.dossier_id else False,
            "type_OF": sale_order.type_OF,
            "move_type": "direct",
            "company_id": company.id,
        })

        move = self.env["stock.move"].with_company(company).create({
            "product_id": motor_model.id,
            "product_uom": motor_model.uom_id.id,
            "product_uom_qty": 1.0,
            "location_id": source_location.id,
            "location_dest_id": picking_type.default_location_dest_id.id,
            "picking_id": picking.id,
            "origin": _("SE Early Delivery - %s") % sale_order.name,
            "company_id": company.id,
        })
        picking.action_confirm()
        # B2 : si lot réservé, force la move_line à viser ce lot précis.
        if target_lot:
            picking.action_assign()
            for ml in move.move_line_ids:
                ml.write({"lot_id": target_lot.id})
            if not move.move_line_ids:
                # Pas de move_line auto-créée (= pas de stock dispo trouvé
                # par action_assign) → on crée la move_line manuellement.
                self.env["stock.move.line"].create({
                    "move_id": move.id,
                    "product_id": motor_model.id,
                    "product_uom_id": motor_model.uom_id.id,
                    "location_id": source_location.id,
                    "location_dest_id": picking_type.default_location_dest_id.id,
                    "lot_id": target_lot.id,
                    "quantity": 1.0,
                    "picking_id": picking.id,
                    "company_id": company.id,
                })

        sale_order.message_post(
            body=_(
                "Livraison ES créée : picking %(p)s "
                "pour moteur %(m)s%(lot)s.",
            ) % {
                "p": picking.name,
                "m": motor_model.display_name,
                "lot": _(" (lot réservé : %s)") % target_lot.name if target_lot else "",
            },
            message_type="comment",
            subtype_xmlid="mail.mt_note",
        )
