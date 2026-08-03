# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EngineAttachDocumentWizard(models.TransientModel):
    """Joindre un rapport (documents.document) à un devis du dossier."""

    _name = "engine.attach.document.wizard"
    _description = "Joindre un rapport à un devis"

    dossier_id = fields.Many2one(
        "engine.dossier",
        string="Dossier",
        required=True,
        default=lambda self: self.env.context.get("default_dossier_id"),
        readonly=True,
    )
    document_id = fields.Many2one(
        "documents.document",
        string="Rapport à joindre",
        required=True,
        default=lambda self: self.env.context.get("default_document_id"),
        readonly=True,
    )
    sale_order_ids = fields.Many2many(
        "sale.order",
        compute="_compute_sale_order_ids",
        string="Devis disponibles",
    )
    selected_sale_order_id = fields.Many2one(
        "sale.order",
        string="Devis cible",
        required=True,
        domain="[('id', 'in', sale_order_ids)]",
    )

    @api.depends("dossier_id")
    def _compute_sale_order_ids(self):
        for wiz in self:
            if not wiz.dossier_id:
                wiz.sale_order_ids = False
                continue
            wiz.sale_order_ids = wiz.dossier_id.sale_order_ids.filtered(
                lambda o: o.state in ("draft", "sent")
            )

    def action_attach(self):
        self.ensure_one()
        if not self.document_id.attachment_id:
            raise UserError(_("Ce document n'a pas de pièce jointe sous-jacente."))
        original = self.document_id.attachment_id
        new_attach = original.copy({
            "res_model": "sale.order",
            "res_id": self.selected_sale_order_id.id,
            "name": original.name,
        })
        self.dossier_id.message_post(
            body=_(
                "Rapport %(doc)s joint au devis %(so)s.",
                doc=self.document_id.name,
                so=self.selected_sale_order_id.name,
            ),
            attachment_ids=[new_attach.id],
            subtype_xmlid="mail.mt_note",
        )
        self.selected_sale_order_id.message_post(
            body=_("Rapport %(doc)s ajouté en pièce jointe.", doc=self.document_id.name),
            attachment_ids=[new_attach.id],
            subtype_xmlid="mail.mt_note",
        )
        return {
            "type": "ir.actions.act_window",
            "res_model": "sale.order",
            "res_id": self.selected_sale_order_id.id,
            "view_mode": "form",
            "target": "current",
        }
