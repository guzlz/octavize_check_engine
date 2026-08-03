"""Générateur unifié de PDF moteur (v3.25-a, 2026-05-15).

Point d'entrée UNIQUE : `engine.document.generator.trigger(event, record)`.

Deux événements supportés :
  - `dossier_state` : déclenché par engine.dossier.write() quand `state` change.
  - `control_session_validated` : déclenché par engine.control.session.action_validate().

Contrainte forte (Augustin) : TOUS les PDF d'un même dossier moteur atterrissent
dans le MÊME folder Documents (CHECK ENGINE > Type_OF > Modèle > N° dossier),
quel que soit le record source (stock.lot, engine.dossier, engine.control.session,
stock.picking). Le résolveur de folder est unique et remonte toujours à
`engine.dossier._ensure_documents_folder()`.

Sprint v2.1 : rendu synchrone wrapped en savepoint Postgres. Si une génération
échoue, on rollback le savepoint + log + chatter, la transaction parente
(write motor, wizard reception, action_validate session) n'est PAS impactée.

Idempotence : les rapports avec `attachment_use=True` cachent le PDF en
ir.attachment (Odoo natif). En complément, on dédup les `documents.document`
par nom dans le folder cible avant create.
"""
import base64
import logging

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)


class EngineDocumentGenerator(models.Model):
    _name = "engine.document.generator"
    _description = "Engine Document Generator"

    name = fields.Char(string="Description", default="Engine document generation")

    # ------------------------------------------------------------------
    # PUBLIC API — Point d'entrée unique
    # ------------------------------------------------------------------
    @api.model
    def trigger(self, event, record):
        """Génère tous les PDF dont le template matche (event, record).

        Args:
            event: str, valeur de engine.document.template.trigger_event
                ('dossier_state' ou 'control_session_validated').
            record: recordset du record source (engine.dossier, stock.lot,
                engine.control.session, stock.picking — selon event).

        Comportement :
          - Match les templates actifs avec auto_generate=True.
          - Pour chaque template, résout la cible PDF + le folder Documents
            (toujours folder du dossier moteur parent).
          - Rend le PDF en savepoint isolé, attache l'ir.attachment et range
            dans documents.document.
          - Si rendu échoue : rollback savepoint + log + chatter, la trans
            parente n'est pas affectée.
        """
        if not record:
            return
        if event not in ("dossier_state", "control_session_validated"):
            return
        templates = self._match_templates(event, record)
        if not templates:
            return
        for template in templates:
            target_model, target_id = self._resolve_target(template, record)
            if not target_model or not target_id:
                continue
            dossier = self._resolve_dossier(record)
            folder_id = self._resolve_folder(dossier)
            self._render_safe(template, target_model, target_id, dossier, folder_id)

    # ------------------------------------------------------------------
    # Match templates pour un event donné
    # ------------------------------------------------------------------
    @api.model
    def _match_templates(self, event, record):
        Template = self.env["engine.document.template"].sudo()
        domain = [
            ("active", "=", True),
            ("auto_generate", "=", True),
            ("trigger_event", "=", event),
        ]
        if event == "dossier_state":
            state = record.state if hasattr(record, "state") else False
            if not state:
                return Template.browse([])
            domain.append(("trigger_value", "=", state))
        elif event == "control_session_validated":
            type_id = record.control_type_id.id if record.control_type_id else False
            values = ["all_control_types"]
            if type_id:
                values.append(f"control:{type_id}")
            domain.append(("trigger_value", "in", values))
        return Template.search(domain)

    # ------------------------------------------------------------------
    # Resolve target : (model, id) à passer en res_ids du rapport
    # ------------------------------------------------------------------
    @api.model
    def _resolve_target(self, template, record):
        """Retourne (target_model, target_id) à utiliser comme res_ids du rapport.

        Le modèle cible doit matcher `template.report_template_id.model`.
        Conversion automatique selon le couple (record source, modèle rapport) :
          - record = engine.control.session → cible = la session elle-même.
          - record = engine.dossier + rapport sur stock.lot → cible = lot du dossier.
          - record = engine.dossier + rapport sur engine.dossier → cible = self.
          - autres : on prend record si type compatible, sinon skip.
        """
        report_model = template.report_template_id.model
        if not report_model:
            return None, None

        # Source = engine.control.session
        if record._name == "engine.control.session":
            if report_model == "engine.control.session":
                return report_model, record.id
            if report_model == "engine.dossier" and record.dossier_id:
                return report_model, record.dossier_id.id
            if report_model == "stock.lot" and record.motor_lot_id:
                return report_model, record.motor_lot_id.id
            return None, None

        # Source = engine.dossier
        if record._name == "engine.dossier":
            if report_model == "engine.dossier":
                return report_model, record.id
            if report_model == "stock.lot" and record.lot_id:
                return report_model, record.lot_id.id
            return None, None

        # Source = stock.lot
        if record._name == "stock.lot":
            if report_model == "stock.lot":
                return report_model, record.id
            if report_model == "engine.dossier" and record.dossier_ids:
                return report_model, record.dossier_ids[:1].id
            return None, None

        # Source = stock.picking
        if record._name == "stock.picking":
            if report_model == "stock.picking":
                return report_model, record.id
            if report_model == "stock.lot" and record.lot_id:
                return report_model, record.lot_id.id
            return None, None

        return None, None

    # ------------------------------------------------------------------
    # Resolve dossier moteur parent
    # ------------------------------------------------------------------
    @api.model
    def _resolve_dossier(self, record):
        """Remonte au dossier moteur parent quel que soit le record source.

        Garantit que TOUS les PDF d'un même dossier atterrissent dans le
        même folder Documents.
        """
        if not record:
            return self.env["engine.dossier"]
        if record._name == "engine.dossier":
            return record
        if record._name == "engine.control.session" and record.dossier_id:
            return record.dossier_id
        if record._name == "stock.lot" and record.dossier_ids:
            return record.dossier_ids[:1]
        if record._name == "stock.picking":
            # picking → lot → dossier
            lot = record.lot_id if hasattr(record, "lot_id") else False
            if lot and lot.dossier_ids:
                return lot.dossier_ids[:1]
        return self.env["engine.dossier"]

    # ------------------------------------------------------------------
    # Resolve folder Documents — TOUJOURS via dossier._ensure_documents_folder()
    # ------------------------------------------------------------------
    @api.model
    def _resolve_folder(self, dossier):
        """Retourne l'id du folder Documents du dossier moteur.

        Contrainte forte : 1 dossier = 1 folder. Tous les PDF du dossier
        atterrissent dans le même endroit.

        Fallback : si pas de dossier (cas dégénéré), on range dans le
        workspace racine "CHECK ENGINE".
        """
        if dossier:
            folder = dossier._ensure_documents_folder()
            if folder:
                return folder.id
        Document = self.env["documents.document"].sudo()
        workspace = Document.search([
            ("type", "=", "folder"),
            ("name", "=", "CHECK ENGINE"),
            ("folder_id", "=", False),
        ], limit=1)
        if not workspace:
            workspace = Document.create({
                "name": "CHECK ENGINE",
                "type": "folder",
                "access_internal": "edit",
            })
        return workspace.id

    # ------------------------------------------------------------------
    # Render + attach (savepoint isolé + dédup)
    # ------------------------------------------------------------------
    @api.model
    def _render_safe(self, template, target_model, target_id, dossier, folder_id):
        """Rend le PDF + crée l'ir.attachment + range dans documents.document.

        Wrapped en savepoint Postgres : si rendu échoue, rollback savepoint +
        log + chatter sur le dossier. Transaction parente intacte.
        """
        sp = "engine_doc_%s_%s_%s" % (
            template.id, target_model.replace(".", "_"), target_id,
        )
        cr = self.env.cr
        cr.execute("SAVEPOINT %s" % sp)
        try:
            self._render_and_attach(template, target_model, target_id, folder_id)
            cr.execute("RELEASE SAVEPOINT %s" % sp)
        except Exception:
            cr.execute("ROLLBACK TO SAVEPOINT %s" % sp)
            _logger.exception(
                "Echec génération document %s pour %s:%s — skip.",
                template.name, target_model, target_id,
            )
            if dossier:
                try:
                    dossier.message_post(
                        body=(
                            "%s — %s %s"
                        ) % (
                            _("Échec génération document automatique"),
                            _("Le rendu du document %(name)s a échoué.",
                              name=template.name),
                            _("Le flux métier continue. Vous pouvez relancer "
                              "la génération manuellement depuis la fiche."),
                        ),
                        message_type="comment",
                    )
                except Exception:
                    _logger.warning("Chatter warning post failed", exc_info=True)

    @api.model
    def _render_and_attach(self, template, target_model, target_id, folder_id):
        """Effectue le rendu PDF + crée ir.attachment + documents.document.

        Dedup : si un documents.document du même nom (ou .pdf) existe déjà
        dans le folder cible, on skip (les rapports `attachment_use=True`
        retournent en plus le PDF caché Odoo natif côté ir.attachment).
        """
        report = template.report_template_id
        pdf_content, _format = report._render_qweb_pdf(
            report.report_name, res_ids=[target_id], data={},
        )

        target = self.env[target_model].browse(target_id)
        target_name = target.display_name or target._name
        doc_name = "%s - %s" % (template.name, target_name)

        DocumentModel = self.env["documents.document"].sudo()
        dedup_names = [doc_name, "%s.pdf" % doc_name]
        existing = DocumentModel.search([
            ("folder_id", "=", folder_id),
            ("name", "in", dedup_names),
        ], limit=1)
        if existing:
            _logger.info(
                "Document '%s' déjà présent dans folder %s, skip.",
                doc_name, folder_id,
            )
            return

        attachment = self.env["ir.attachment"].create({
            "name": "%s.pdf" % doc_name,
            "type": "binary",
            "datas": base64.b64encode(pdf_content),
            "mimetype": "application/pdf",
            "res_model": "documents.document",
        })
        DocumentModel.create({
            "name": doc_name,
            "folder_id": folder_id,
            "type": "binary",
            "attachment_id": attachment.id,
        })
        _logger.info(
            "Document '%s' généré et rangé dans folder %s.",
            doc_name, folder_id,
        )

    # ------------------------------------------------------------------
    # Backward-compat helper : utilisé par engine_warranty_certificate_emit_wizard
    # pour résoudre le folder du dossier moteur depuis un stock.lot.
    # ------------------------------------------------------------------
    @api.model
    def _get_document_folder(self, motor):
        """Retourne le folder Documents du dossier moteur principal.

        Garde la même signature historique pour compat avec le wizard
        certificat garantie qui passe un stock.lot et appelle
        _render_qweb_pdf directement.
        """
        if motor and motor.dossier_ids:
            dossier = motor.dossier_ids[:1]
            folder = dossier._ensure_documents_folder()
            if folder:
                return folder.id
        return self._resolve_folder(self.env["engine.dossier"])
