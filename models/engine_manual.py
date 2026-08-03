"""v3.18.9 (2026-05-11) — Manuel d'utilisation CHECK ENGINE pré-généré.

Singleton (1 record auto-créé). Le PDF est rendu **une seule fois** au
post_init du module ou au premier accès, puis stocké comme `ir.attachment`.
Les ouvertures suivantes lisent l'attachment directement (pas de re-rendu
QWeb → consultation instantanée).

Le PDF est re-généré automatiquement si la version installée du module
diffère de celle qui a généré le cache (upgrade du module = nouveau PDF).

Pour modifier le contenu : éditer `reports/engine_manual_report.xml` +
upgrade `-u octavize_check_engine`. Le post-migrate (cf migrations/) ou
le premier accès forceront la régénération du cache.
"""

import base64
import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class EngineManual(models.Model):
    _name = "engine.manual"
    _description = "Manuel d'utilisation CHECK ENGINE"

    name = fields.Char(
        default="Manuel d'utilisation CHECK ENGINE",
        readonly=True,
    )
    pdf_filename = fields.Char(
        default="manuel_check_engine.pdf",
        readonly=True,
    )
    company_id = fields.Many2one(
        "res.company",
        string="Société",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    pdf_attachment_id = fields.Many2one(
        "ir.attachment",
        string="PDF stocké",
        readonly=True,
        ondelete="set null",
    )
    pdf_content = fields.Binary(
        related="pdf_attachment_id.datas",
        readonly=True,
        string="Manuel",
    )
    pdf_module_version = fields.Char(
        readonly=True,
        help="Version du module qui a généré le PDF actuellement stocké. "
             "Si différente de la version installée, le PDF est regénéré.",
    )

    @api.model
    def _get_module_version(self):
        module = self.env["ir.module.module"].sudo().search(
            [("name", "=", "octavize_check_engine")], limit=1,
        )
        return module.installed_version or ""

    def _regenerate_pdf(self):
        """Rend le QWeb en PDF et stocke le résultat dans pdf_attachment_id."""
        self.ensure_one()
        report = self.env.ref(
            "octavize_check_engine.action_engine_manual_report",
            raise_if_not_found=False,
        )
        if not report:
            _logger.warning(
                "engine.manual : action_engine_manual_report introuvable, "
                "skip régénération PDF.",
            )
            return
        pdf_data, _content_type = report.with_context(
            report_load_assets=True
        )._render_qweb_pdf(
            "octavize_check_engine.engine_manual_template",
            res_ids=self.ids,
        )
        att_vals = {
            "name": self.pdf_filename or "manuel_check_engine.pdf",
            "datas": base64.b64encode(pdf_data),
            "res_model": "engine.manual",
            "res_id": self.id,
            "mimetype": "application/pdf",
            "type": "binary",
        }
        if self.pdf_attachment_id:
            self.pdf_attachment_id.sudo().write(att_vals)
        else:
            att = self.env["ir.attachment"].sudo().create(att_vals)
            self.pdf_attachment_id = att.id
        self.pdf_module_version = self._get_module_version()
        _logger.info(
            "engine.manual : PDF régénéré (%.1f KB) pour version %s.",
            len(pdf_data) / 1024, self.pdf_module_version,
        )

    @api.model
    def _get_or_create_singleton(self):
        """Retourne le record unique, régénère le PDF si manquant ou périmé."""
        rec = self.search([], limit=1)
        if not rec:
            rec = self.create({})
        current_version = self._get_module_version()
        needs_regen = (
            not rec.pdf_attachment_id
            or not rec.pdf_attachment_id.datas
            or rec.pdf_module_version != current_version
        )
        if needs_regen:
            try:
                rec._regenerate_pdf()
            except Exception as e:
                _logger.warning(
                    "engine.manual : échec régénération PDF : %s", e,
                )
        return rec

    def action_open_manual(self):
        """Ouvre le form du manuel singleton."""
        rec = self._get_or_create_singleton()
        return {
            "type": "ir.actions.act_window",
            "name": "Manuel d'utilisation",
            "res_model": "engine.manual",
            "res_id": rec.id,
            "view_mode": "form",
            "target": "current",
        }
