# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EngineWarrantyOpenWizard(models.TransientModel):
    """Plan 04 Garantie §3.1 — wizard d'ouverture d'un dossier Garantie.

    Le client signale un défaut sur un moteur livré précédemment. Plutôt
    que créer un dossier vide depuis le menu, ce wizard permet de :
    - scanner le barcode EM... du moteur (mode priorité)
    - ou rechercher par client / type de moteur si le barcode est inaccessible
    Et créer le dossier Garantie pré-rempli avec :
    - lot_id du moteur existant
    - partner_id (client du moteur ou explicite)
    - motor_serie_id et motor_model_id auto-remontés
    - original_dossier_id : dernier dossier MATCHING/ES livré sur ce moteur
    - symptom_description (saisi par le commercial)
    """

    _name = "engine.warranty.open.wizard"
    _description = "Ouverture d'un dossier Garantie"

    search_mode = fields.Selection(
        selection=[
            ("customer", "Par client"),
            ("barcode", "Par barcode moteur (EM...)"),
        ],
        default="customer",
        required=True,
    )
    motor_barcode = fields.Char(string="Barcode moteur")
    partner_id = fields.Many2one("res.partner", string="Client")
    lot_id = fields.Many2one(
        "stock.lot",
        string="Moteur sélectionné",
        domain="[('client_id', '=', partner_id), "
               "('dossier_ids.state', 'in', ('livre', 'archive'))] if partner_id else "
               "[('dossier_ids.state', 'in', ('livre', 'archive'))]",
        help="Seuls les moteurs déjà livrés ou archivés (= chez le client) "
             "peuvent ouvrir un dossier garantie ; ceux en cours de "
             "reconditionnement sont exclus.",
    )
    symptom_description = fields.Text(
        string="Symptôme signalé par le client",
        required=True,
    )

    # ── Champs auto-remontés depuis le moteur (readonly UI) ──
    original_dossier_id = fields.Many2one(
        "engine.dossier",
        compute="_compute_motor_context",
        readonly=True,
    )
    original_delivery_date = fields.Date(
        compute="_compute_motor_context",
        readonly=True,
    )
    motor_info = fields.Html(
        compute="_compute_motor_context",
        readonly=True,
        help="Récapitulatif du moteur sélectionné : série, modèle, dossier d'origine.",
    )

    @api.onchange("motor_barcode")
    def _onchange_motor_barcode(self):
        if not self.motor_barcode:
            self.lot_id = False
            return
        motor = self.env["stock.lot"].search(
            [("name", "=", self.motor_barcode.strip())], limit=1
        )
        if motor:
            self.lot_id = motor.id
            if motor.client_id:
                self.partner_id = motor.client_id.id

    @api.depends("lot_id")
    def _compute_motor_context(self):
        for wiz in self:
            wiz.original_dossier_id = False
            wiz.original_delivery_date = False
            wiz.motor_info = False
            if not wiz.lot_id:
                continue
            last_dossier = self.env["engine.dossier"].search(
                [
                    ("lot_id", "=", wiz.lot_id.id),
                    ("type_OF", "in", ("MATCHING", "ES")),
                    ("state", "in", ("livre", "archive")),
                ],
                order="date_delivery desc",
                limit=1,
            )
            wiz.original_dossier_id = last_dossier
            wiz.original_delivery_date = (
                last_dossier.date_delivery.date() if last_dossier and last_dossier.date_delivery else False
            )
            parts = []
            if wiz.lot_id.motor_serie_id:
                parts.append("<b>Série</b> : %s" % wiz.lot_id.motor_serie_id.display_name)
            if wiz.lot_id.motor_model_id:
                parts.append("<b>Modèle</b> : %s" % wiz.lot_id.motor_model_id.display_name)
            if last_dossier:
                parts.append("<b>Dossier d'origine</b> : %s" % last_dossier.ref)
            wiz.motor_info = "<br/>".join(parts) if parts else "<i>Aucune info</i>"

    def action_open_dossier(self):
        """Crée le dossier Garantie et ouvre sa form."""
        self.ensure_one()
        if not self.lot_id:
            raise UserError(_("Sélectionner un moteur avant de valider le wizard."))
        partner = self.partner_id or self.lot_id.client_id
        if not partner:
            raise UserError(
                _("Aucun client trouvé. Renseigner le client manuellement ou "
                  "compléter le moteur (champ client_id).")
            )
        dossier_vals = {
            "type_OF": "GARANTIE",
            "partner_id": partner.id,
            "lot_id": self.lot_id.id,
            "motor_serie_id": self.lot_id.motor_serie_id.id if self.lot_id.motor_serie_id else False,
            "motor_model_id": self.lot_id.motor_model_id.id if self.lot_id.motor_model_id else False,
            "symptom_description": self.symptom_description,
        }
        if self.original_dossier_id:
            dossier_vals["original_dossier_id"] = self.original_dossier_id.id
        dossier = self.env["engine.dossier"].create(dossier_vals)
        # Lot F (v19.0.38.169.0) — rattache le dossier à une réclamation
        # garantie (RMA), get-or-create par (client, moteur). Idempotent et
        # additif : si la réclamation échoue/ne s'applique pas, le dossier
        # garantie reste fonctionnel (helper no-op hors GARANTIE).
        dossier._link_to_warranty_claim()
        return {
            "type": "ir.actions.act_window",
            "res_model": "engine.dossier",
            "view_mode": "form",
            "res_id": dossier.id,
            "target": "current",
        }
