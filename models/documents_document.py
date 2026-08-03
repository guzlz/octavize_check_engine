from odoo import _, models
from odoo.exceptions import UserError


class DocumentsDocument(models.Model):
    """Extension documents.document — actions UI rapports atelier."""

    _inherit = "documents.document"

    def action_open_attachment(self):
        """Télécharge la pièce jointe du document (download=true).

        Utilisé par le bouton "Télécharger" dans l'onglet Rapports.
        """
        self.ensure_one()
        if self.attachment_id:
            return {
                "type": "ir.actions.act_url",
                "url": f"/web/content/{self.attachment_id.id}?download=true",
                "target": "new",
            }
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/{self.id}?download=true&model=documents.document",
            "target": "new",
        }

    def action_open_in_documents(self):
        """Navigue vers le document dans l'app Documents Enterprise.

        Ouvre la kanban Documents native dans le folder du document,
        avec ce dernier sélectionné — ce qui déclenche la preview
        overlay PDF native d'Odoo Documents Enterprise (sidebar liste,
        viewer central, navigation flèches).
        """
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Documents"),
            "res_model": "documents.document",
            "view_mode": "kanban,list",
            "domain": [("folder_id", "=", self.folder_id.id)] if self.folder_id else [],
            "context": {
                "searchpanel_default_folder_id": self.folder_id.id if self.folder_id else False,
                "default_folder_id": self.folder_id.id if self.folder_id else False,
                "active_id": self.id,
            },
            "target": "current",
        }

    def action_send_email(self):
        """Ouvre le composer mail avec le rapport en pièce jointe.

        Pré-remplit le destinataire avec le client du dossier atelier
        rattaché. Le mail apparaît dans le chatter du dossier (modèle =
        engine.dossier) pour traçabilité côté atelier.
        """
        self.ensure_one()
        if not self.attachment_id:
            raise UserError(_("Ce document n'a pas de pièce jointe à envoyer."))
        # Sprint 14 P0 : pas de field dossier_id sur documents.document.
        # On retrouve le dossier via le folder_id parent (folder dossier
        # créé par engine.dossier._ensure_documents_folder), ou via le
        # res_model+res_id de l'attachment.
        dossier = False
        if self.folder_id:
            dossier = self.env["engine.dossier"].search([
                ("documents_folder_id", "=", self.folder_id.id),
            ], limit=1)
        if not dossier and self.attachment_id and self.attachment_id.res_model == "engine.dossier":
            dossier = self.env["engine.dossier"].browse(self.attachment_id.res_id)
        ctx = {
            "default_composition_mode": "comment",
            "default_subject": _("Rapport — %s") % (self.name or ""),
            "default_attachment_ids": [(6, 0, [self.attachment_id.id])],
            "mail_post_autofollow": True,
        }
        if dossier:
            ctx.update({
                "default_model": "engine.dossier",
                "default_res_ids": [dossier.id],
            })
            if dossier.partner_id:
                ctx["default_partner_ids"] = [dossier.partner_id.id]
        else:
            ctx.update({
                "default_model": "documents.document",
                "default_res_ids": [self.id],
            })
        return {
            "type": "ir.actions.act_window",
            "name": _("Envoyer le rapport au client"),
            "res_model": "mail.compose.message",
            "view_mode": "form",
            "target": "new",
            "context": ctx,
        }
