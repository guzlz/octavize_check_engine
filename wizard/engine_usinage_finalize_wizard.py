# Part of Octavize CHECK ENGINE.
"""v19.0.33.0.64 (D6 + D8) — Wizard de finalisation post-rectif USINAGE.

À la fin du WO Rectif d'un dossier USINAGE, l'opérateur ouvre ce
wizard pour décider du devenir des pièces :

- **Livraison directe** : picking outgoing → customer (= dossier.partner_id).
  La pièce est livrée au client.
- **Étagère temporaire** : picking interne → emplacement « prêt à livrer »
  résolu via le getter société (`engine_location_ready_to_deliver_id`, l'xmlid
  figé d'origine a été archivé à la refonte emplacements). Plus tard, le bouton
  « Envoyer en livraison » sur le dossier USINAGE déclenche un picking outgoing.

v19.0.38.201.0 (Inc L) — la pièce usinage porte owner=client dans les zones :
l'owner du quant est propagé sur le move/move_line de SORTIE (sinon le _gather
natif strict ne trouve pas le quant owner=client → quant fantôme négatif).
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EngineUsinageFinalizeWizard(models.TransientModel):
    _name = "engine.usinage.finalize.wizard"
    _description = "Finalisation post-rectif USINAGE"

    dossier_id = fields.Many2one(
        "engine.dossier",
        string="Dossier USINAGE",
        required=True,
        domain=[("type_OF", "=", "USINAGE")],
    )
    destination = fields.Selection(
        selection=[
            ("delivery", "Livraison directe au client"),
            ("temporary", "Étagère temporaire (envoi livraison plus tard)"),
        ],
        string="Destination",
        required=True,
        default="delivery",
    )

    @api.model
    def default_get(self, fields_list):
        defaults = super().default_get(fields_list)
        active_model = self.env.context.get("active_model")
        active_id = self.env.context.get("active_id")
        if active_model == "engine.dossier" and active_id:
            defaults["dossier_id"] = active_id
        return defaults

    def _get_lots_to_finalize(self):
        """Retourne les stock.lot du dossier USINAGE (= pièces reçues
        avec engine_dossier_id = dossier_id, avec quants positifs).
        """
        self.ensure_one()
        Lot = self.env["stock.lot"]
        if "engine_dossier_id" not in Lot._fields:
            return Lot
        lots = Lot.search([
            ("engine_dossier_id", "=", self.dossier_id.id),
        ])
        return lots.filtered(
            lambda l: any(q.quantity > 0 for q in l.quant_ids)
        )

    def action_validate(self):
        self.ensure_one()
        lots = self._get_lots_to_finalize()
        if not lots:
            raise UserError(_(
                "Aucune pièce USINAGE active sur le dossier %s.",
            ) % self.dossier_id.display_name)
        if self.destination == "delivery":
            return self._do_direct_delivery(lots)
        return self._do_temporary_storage(lots)

    def _do_direct_delivery(self, lots):
        """v19.0.33.0.68 — Sur USINAGE la pièce appartient toujours au
        client. Crée 1 picking outgoing vers le partner du dossier.
        """
        dossier = self.dossier_id
        if not dossier.partner_id:
            raise UserError(_(
                "Aucun client défini sur le dossier — livraison "
                "directe impossible.",
            ))
        cust_loc = self.env["stock.location"].search(
            [("usage", "=", "customer")], limit=1,
        )
        if not cust_loc:
            raise UserError(_(
                "Aucune location 'customer' trouvée.",
            ))
        return self._create_finalize_picking(
            lots, cust_loc, picking_code="outgoing",
            partner_id=dossier.partner_id.id,
        )

    def _do_temporary_storage(self, lots):
        """Picking interne lots → emplacement « prêt à livrer » (staging usinage).

        v19.0.38.39.0 — résout l'emplacement via le getter société (comme tout le
        reste du module) au lieu d'un env.ref('…location_…') figé (l'xmlid
        location_usinage_en_attente_livraison a été archivé à la refonte
        emplacements → l'env.ref retournait False et cassait la finalisation).
        """
        company = self.dossier_id.company_id or self.env.company
        temp_loc = (
            company.engine_location_ready_to_deliver_id
            or company._get_engine_deliverable_location()
        )
        if not temp_loc:
            raise UserError(_(
                "Aucun emplacement « prêt à livrer » configuré pour la société "
                "%s.",
            ) % company.display_name)
        return self._create_finalize_picking(
            lots, temp_loc, picking_code="internal",
        )

    def _create_finalize_picking(self, lots, dest_location, picking_code, partner_id=None):
        """Crée 1 picking groupé pour tous les lots, partant de leur
        location courante vers dest_location.
        """
        dossier = self.dossier_id
        company = dossier.company_id or self.env.company
        picking_type = self.env["stock.picking.type"].search([
            ("code", "=", picking_code),
            ("company_id", "=", company.id),
        ], limit=1)
        if not picking_type:
            raise UserError(_(
                "Aucun picking type '%(c)s' pour la société %(co)s.",
            ) % {"c": picking_code, "co": company.name})
        # Group lots par source_location (peuvent être à différents endroits).
        by_source = {}
        for lot in lots:
            for quant in lot.quant_ids.filtered(lambda q: q.quantity > 0):
                key = quant.location_id.id
                by_source.setdefault(key, []).append((lot, quant))
        Picking = self.env["stock.picking"]
        Move = self.env["stock.move"]
        ML = self.env["stock.move.line"]
        n_pickings = 0
        first_picking = False
        for src_id, lot_quants in by_source.items():
            vals = {
                "picking_type_id": picking_type.id,
                "location_id": src_id,
                "location_dest_id": dest_location.id,
                "company_id": company.id,
                "origin": _("Finalisation USINAGE %s") % (
                    dossier.name or dossier.ref or ""
                ),
                "dossier_id": dossier.id,
            }
            if partner_id:
                vals["partner_id"] = partner_id
            picking = Picking.create(vals)
            if not first_picking:
                first_picking = picking
            for lot, quant in lot_quants:
                # v19.0.38.201.0 (Inc L) — owner propagé du quant sur le move +
                # move_line : depuis Inc L la pièce usinage porte owner=client en
                # zone. Sans owner sur la sortie, le _gather natif (strict) ne
                # trouve pas le quant owner=client → quant fantôme NÉGATIF owner=
                # False et pièce NON consommée. owner=client sur la sortie = la
                # vraie pièce part.
                owner_id = quant.owner_id.id if quant.owner_id else False
                move = Move.create({
                    "product_id": lot.product_id.id,
                    "product_uom_qty": quant.quantity,
                    "product_uom": lot.product_id.uom_id.id,
                    "location_id": src_id,
                    "location_dest_id": dest_location.id,
                    "company_id": company.id,
                    "picking_id": picking.id,
                    "restrict_partner_id": owner_id,
                })
                ML.create({
                    "move_id": move.id,
                    "product_id": lot.product_id.id,
                    "product_uom_id": lot.product_id.uom_id.id,
                    "location_id": src_id,
                    "location_dest_id": dest_location.id,
                    "lot_id": lot.id,
                    "quantity": quant.quantity,
                    "picked": True,
                    "picking_id": picking.id,
                    "company_id": company.id,
                    "owner_id": owner_id,
                })
            picking.action_confirm()
            try:
                picking.with_context(
                    skip_backorder=True,
                    picking_ids_not_to_backorder=picking.ids,
                ).button_validate()
                n_pickings += 1
            except Exception as exc:  # noqa: BLE001
                raise UserError(_(
                    "Échec validation picking %(p)s : %(e)s",
                ) % {"p": picking.name, "e": exc})
        dossier.message_post(
            body=_(
                "Finalisation USINAGE : %(n)s picking(s) créés vers "
                "%(d)s.",
            ) % {"n": n_pickings, "d": dest_location.display_name},
            subtype_xmlid="mail.mt_note",
        )
        if first_picking:
            return {
                "type": "ir.actions.act_window",
                "name": _("Picking %s") % first_picking.name,
                "res_model": "stock.picking",
                "res_id": first_picking.id,
                "view_mode": "form",
                "target": "current",
            }
        return {"type": "ir.actions.act_window_close"}
