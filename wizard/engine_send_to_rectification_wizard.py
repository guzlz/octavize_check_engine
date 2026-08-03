# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EngineSendToRectificationWizard(models.TransientModel):
    """Plan 01 Job 5 — Wizard léger "Envoyer en rectification".

    Crée un picking interne Magasin → Zone Rectification pour un chariot
    donné (Matching ou ES) en sélectionnant les lots à envoyer.

    Volontairement simple : pas de calcul d'opérations à effectuer ici, le
    chef d'orchestre coche les lots, choisit le rectifieur (partner) et
    confirme. Le picking est créé en draft puis confirmé immédiatement.
    """

    _name = "engine.send.to.rectification.wizard"
    _description = "Envoyer des lots en rectification"

    # v19.0.38.160.0 (Lot 3b drop chariots) — le wizard devient POOL-ONLY :
    # champs chariot_id (M2O stock.package, domain chariot_type) + dossier_id
    # (related chariot_id.dossier_id) SUPPRIMÉS — ils référençaient des champs
    # chariot droppés (related cassant le registre au load). Tous les appelants
    # vivants (dashboard magasin, prépa assemblage) l'ouvrent déjà en mode pool
    # (is_pool_rectif=True, lots préremplis). is_pool_rectif est conservé (et
    # forcé True par défaut) pour ne pas casser le parcours existant.
    is_pool_rectif = fields.Boolean(
        string="Rectif depuis le pool (sans dossier)",
        default=True,
        help="Rectifier des lots du pool magasin sans dossier client "
             "(préparation de stock anticipée).",
    )
    rectifier_partner_id = fields.Many2one(
        "res.partner",
        string="Rectifieur",
        domain=[("is_company", "=", True)],
        help="Partenaire externe destinataire de la rectification.",
    )
    expected_return_date = fields.Date(
        string="Date prévue de retour",
        help="Retour prévu du rectifieur. Sert au planning atelier et "
             "indique quand le moteur redeviendra assemblable.",
    )
    lot_ids = fields.Many2many(
        "stock.lot",
        string="Lots à envoyer",
        help="Lots présents dans le chariot à expédier en rectification.",
    )
    available_lot_ids = fields.Many2many(
        "stock.lot",
        relation="engine_send_rectif_wizard_avail_rel",
        compute="_compute_available_lot_ids",
        string="Lots disponibles dans le magasin",
    )
    note = fields.Text(string="Note rectifieur")

    @api.depends("is_pool_rectif")
    def _compute_available_lot_ids(self):
        # v19.0.38.160.0 (Lot 3b drop chariots) — POOL-ONLY : lots disponibles =
        # tout le pool magasin (plus de branche « lots du chariot »).
        for wiz in self:
            magasin_loc = wiz.env.company.engine_location_magasin_id
            if not magasin_loc:
                wiz.available_lot_ids = wiz.env["stock.lot"]
                continue
            quants = wiz.env["stock.quant"].search([
                ("location_id", "=", magasin_loc.id),
                ("quantity", ">", 0),
            ])
            wiz.available_lot_ids = quants.lot_id

    def action_create_picking(self):
        self.ensure_one()
        if not self.lot_ids:
            raise UserError(_("Sélectionnez au moins un lot à envoyer en rectification."))

        company = self.env.company
        src_location = company.engine_location_magasin_id
        dst_location = company.engine_location_rectification_id
        if not src_location or not dst_location:
            raise UserError(
                _("Les emplacements Magasin / Rectification ne sont pas configurés sur la société.")
            )

        Picking = self.env["stock.picking"]
        picking_type = self.env["stock.picking.type"].search(
            [
                ("code", "=", "internal"),
                ("warehouse_id.company_id", "=", company.id),
            ],
            limit=1,
        )
        if not picking_type:
            raise UserError(_("Aucun type de transfert interne configuré."))

        # v19.0.38.160.0 (Lot 3b drop chariots) — POOL-ONLY : qté lue depuis
        # l'emplacement Magasin (plus de branche « lots du chariot »).
        moves = []
        for lot in self.lot_ids:
            quants = self.env["stock.quant"].search([
                ("lot_id", "=", lot.id),
                ("location_id", "=", src_location.id),
                ("quantity", ">", 0),
            ], limit=1)
            qty = quants.quantity if quants else 1.0
            moves.append((0, 0, {
                "product_id": lot.product_id.id,
                "product_uom_qty": qty,
                "product_uom": lot.product_id.uom_id.id,
                "location_id": src_location.id,
                "location_dest_id": dst_location.id,
            }))

        origin_label = _("Rectif pool magasin (%s lots)") % len(self.lot_ids)
        picking_vals = {
            "picking_type_id": picking_type.id,
            "location_id": src_location.id,
            "location_dest_id": dst_location.id,
            "partner_id": self.rectifier_partner_id.id or False,
            "origin": origin_label,
            "note": self.note or False,
            "move_ids": moves,
        }
        if self.expected_return_date:
            picking_vals["rectif_expected_return_date"] = self.expected_return_date
            picking_vals["scheduled_date"] = self.expected_return_date
        picking = Picking.create(picking_vals)
        picking.action_confirm()

        return {
            "type": "ir.actions.act_window",
            "name": _("Picking Rectification"),
            "res_model": "stock.picking",
            "res_id": picking.id,
            "view_mode": "form",
            "target": "current",
        }
