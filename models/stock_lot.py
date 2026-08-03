# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).
"""stock.lot extension — fusion engine.motor → stock.lot natif (v3.27.11.18).

Le wrapper engine.motor a été supprimé. Tous ses champs custom et méthodes
métier sont portés ici sur stock.lot (modèle natif Odoo, déjà ACL-géré,
déjà M2O depuis stock.move/stock.move.line/stock.picking via lot_id natif).

Conventions :
- lot.name = VIN constructeur (= identifiant unique du moteur, scannable, utilisé toute la vie du moteur)
"""
import base64
import io
import json
import logging

import qrcode

from odoo import api, fields, models, _
from odoo.exceptions import UserError  # noqa: F401


_logger = logging.getLogger(__name__)


class StockLot(models.Model):
    """Extension stock.lot — moteur reconditionné = 1 stock.lot tracking='serial'.

    Reprend l'ensemble des champs et méthodes de l'ancien engine.motor.
    """

    _name = "stock.lot"
    _inherit = ["stock.lot", "image.mixin"]

    # ------------------------------------------------------------------
    # Identification moteur (champs custom Flat)
    # ------------------------------------------------------------------
    motor_serie_id = fields.Many2one("product.template", string="Engine Series")
    motor_model_id = fields.Many2one("product.product", string="Engine Model")

    sale_id = fields.Many2one("sale.order", string="Quotation")

    # v19.0.33.0.58 (B0) — Réservation moteur recond stock par un devis ES.
    # Le lot est verrouillé sur ce devis jusqu'à la date d'expiration
    # (= sale.order.validity_date copiée à la pose). Un cron quotidien
    # clear les réservations expirées. Exclus les SO de type MATCHING
    # (le moteur démonté reste celui du client, pas de réservation).
    reserved_sale_order_id = fields.Many2one(
        "sale.order",
        string="Réservé par devis",
        index=True,
        copy=False,
        tracking=True,
        help="Devis Échange Standard qui a réservé ce moteur. La réservation est libérée automatiquement à son expiration.",
    )
    reservation_expiry_date = fields.Date(
        string="Réservation expire le",
        copy=False,
        tracking=True,
        help="Date au-delà de laquelle la réservation du moteur est libérée automatiquement (reprise de la validité du devis).",
    )

    # Relations stock.picking (réceptions moteur)
    reception_picking_ids = fields.One2many(
        "stock.picking",
        "lot_id",
        string="Reception Pickings",
        domain=[("picking_type_id.code", "=", "incoming")],
        help="Historique des réceptions physiques de ce moteur.",
    )
    dossier_ids = fields.One2many(
        "engine.dossier",
        "lot_id",
        string="Dossiers atelier",
    )
    document_ids = fields.Many2many(
        "documents.document",
        compute="_compute_document_ids",
        string="Documents",
        help=(
            "Documents liés à ce moteur via ses dossiers atelier (réception, diagnostic, certificats)."
        ),
    )
    document_count = fields.Integer(
        compute="_compute_document_ids",
        string="Nombre de documents",
    )
    current_reception_picking_id = fields.Many2one(
        "stock.picking",
        string="Current Reception Picking",
        compute="_compute_current_reception_picking",
        store=True,
        help="Réception en cours de ce moteur (pas encore validée).",
    )

    state_history_ids = fields.One2many(
        "engine.state.history",
        "lot_id",
        string="State History",
    )
    motor_category = fields.Integer(compute="_compute_motor_category")

    complete_name = fields.Char(compute="_compute_complete_name")

    client_id = fields.Many2one(
        "res.partner",
        string="Client",
        compute="_compute_client_id",
        store=True,
        readonly=True,
        help="Client du moteur, déduit de sa réception la plus récente.",
    )

    can_create_reception_picking = fields.Boolean(
        string="Can Create Reception Picking",
        compute="_compute_can_create_reception_picking",
    )

    # Données de la dernière réception physique — remplies par le wizard
    reception_photo = fields.Binary(string="Photo de réception", readonly=True)
    reception_photo_filename = fields.Char(readonly=True)
    reception_visual_state = fields.Text(string="État visuel à la réception", readonly=True)
    reception_accessories = fields.Text(string="Accessoires présents", readonly=True)
    reception_photo_2 = fields.Binary(string="Photo de réception 2", readonly=True)
    reception_photo_2_filename = fields.Char(readonly=True)
    reception_photo_3 = fields.Binary(string="Photo de réception 3", readonly=True)
    reception_photo_3_filename = fields.Char(readonly=True)
    reception_report_id = fields.Many2one(
        "ir.attachment",
        string="Fiche de réception",
        compute="_compute_reception_report_id",
        help="Rapport PDF généré automatiquement à la réception physique.",
    )
    date_first_reception = fields.Datetime(
        string="Date 1ère réception",
        compute="_compute_date_first_reception",
        store=True,
        readonly=True,
        help="Date de validation du premier picking de réception du moteur.",
    )

    motor_model_domain = fields.Char(compute="_get_motor_model_domain")

    # v3.24-n (2026-05-15) : DROP pending_operation_ids + pending_operation_count
    # (M2m vers engine.workorder.operation supprimé). Le suivi des opérations
    # en attente passe désormais par les WO Rectif de la MO (mrp.workorder
    # is_rectif_workorder=True) et par engine.control.session.

    repair_state = fields.Selection(
        selection=[
            ("none", "Hors flux Matching"),
            ("to_keep", "À garder"),
            ("to_extract", "À extraire (vers magasin)"),
            ("to_scrap", "À scrapper"),
            ("to_repair", "À réparer"),
            ("repaired", "Rectifié"),
            ("replaced", "Remplacé (neuf)"),
        ],
        default="none",
        string="État pièce Matching",
        help="Verdict de la pièce dans le flux Matching (à garder, à réparer, à remplacer…). Pilote son routage en rectif et l'assemblage final.",
    )

    # v3.25-ii (2026-05-16) : lien direct vers le dossier moteur d'origine
    # pour les SN générés à la validation du contrôle Démontage/Valorisation
    # (1 SN par pièce keep/repair/replace). Permet d'imprimer les codes-barres
    # ZPL filtrés par dossier et d'isoler la traçabilité dossier ↔ pièces.
    engine_dossier_id = fields.Many2one(
        "engine.dossier",
        string="Dossier moteur d'origine",
        index=True,
        ondelete="set null",
        help="Dossier moteur d'où provient cette pièce (affectée au contrôle Démontage). Vide hors flux Matching.",
    )
    # v19.0.38.0.0 (INC-1 refonte reconditionnement parallèle) — OF de
    # reconditionnement custom (engine.refurbish.order) ayant créé ce lot à la
    # décomposition. Estampille les lots produits hors dossier (l'OF peut tourner
    # sans engine.dossier). Parallèle à engine_dossier_id.
    engine_refurbish_order_id = fields.Many2one(
        "engine.refurbish.order",
        string="OF reconditionnement d'origine",
        index=True,
        ondelete="set null",
        help="Ordre de reconditionnement qui a créé ce lot lors de la décomposition du moteur.",
    )

    # v19.0.30.0.18 (2026-05-21) — Costing E2E Phase 3
    # Coût cumulé des opérations de rectification subies par cette pièce.
    # Incrémenté au button_finish de chaque WO Rectif où ce lot est dans
    # repair_lot_ids (cf mrp.workorder._mark_rectif_lots_as_repaired_on_finish).
    rectif_cost = fields.Float(
        string="Coût de rectification",
        default=0.0,
        digits="Product Price",
        help="Coût cumulé des rectifications subies par cette pièce (durée × coût horaire), ajouté à chaque opération de rectif terminée.",
    )

    # v19.0.30.0.20 (2026-05-21) — Costing E2E Phase 4 bis
    # Coût total de la pièce = prix d'achat (standard_price) + coût rectif
    # cumulé. Utilisé sur la liste "Coût moteur" du dossier pour donner
    # à la direction la valeur unitaire de chaque pièce composant le
    # moteur livré.
    total_cost = fields.Float(
        string="Coût total pièce",
        compute="_compute_total_cost",
        store=False,
        digits="Product Price",
        help="Coût total de la pièce : prix d'achat (0 si récupérée d'un moteur) plus le coût de ses rectifications.",
    )
    standard_price = fields.Float(
        related="product_id.standard_price",
        string="Prix d'achat",
        readonly=True,
    )

    @api.depends("product_id.standard_price", "rectif_cost")
    def _compute_total_cost(self):
        for lot in self:
            lot.total_cost = (lot.product_id.standard_price or 0.0) + (lot.rectif_cost or 0.0)

    # ------------------------------------------------------------------
    # v19.0.38.170.0 — Traçabilité verdict CQ par pièce (audit historique)
    # ------------------------------------------------------------------
    # Quand un CQ de valorisation/diagnostic (puis rectif/final) est validé,
    # chaque pièce sériée reçoit un verdict (keep/repair/replace) qui pose
    # `repair_state`. Ce verdict est FIGÉ ici sous forme de snapshot JSON
    # historique pour pouvoir, plus tard, auditer au scan de la pièce
    # « pourquoi cette culasse a été réparée et pas remplacée » : mesures
    # relevées, tolérances de référence, override manuel + justification,
    # session CQ d'origine, date, opérateur.
    #
    # Structure : LISTE d'entrées (1 par validation CQ qui pose un verdict
    # sur ce lot). On APPEND à chaque passage (valo → rectif → final) plutôt
    # que d'écraser : l'historique des verdicts successifs est conservé
    # (décision documentée — audit ne doit jamais perdre le verdict de
    # valorisation initial). Chaque entrée :
    #   {
    #     "control_session_id": int, "control_session_name": str,
    #     "control_type": str (code), "control_type_label": str,
    #     "verdict": "keep"|"repair"|"replace",
    #     "repair_state": str (état posé sur le lot),
    #     "is_manual_override": bool, "override_reason": str|False,
    #     "measures": [{"name", "position", "value", "min", "max",
    #                   "unit", "in_tolerance", "verdict"}],
    #     "date": str (ISO), "user_id": int, "user": str,
    #   }
    engine_verdict_snapshot = fields.Json(
        string="Snapshot verdict CQ",
        copy=False,
        help="Historique figé des verdicts CQ posés sur cette pièce "
             "(mesures, tolérances, override). Audit au scan de la pièce.",
    )
    engine_verdict_summary = fields.Char(
        string="Verdict CQ (résumé)",
        compute="_compute_engine_verdict_summary",
        store=True,
        help="Résumé lisible du dernier verdict CQ posé sur cette pièce.",
    )
    engine_control_line_id = fields.Many2one(
        "engine.control.line",
        string="Ligne CQ d'origine",
        ondelete="set null",
        index=True,
        copy=False,
        help="Ligne du contrôle qualité ayant posé le dernier verdict sur "
             "cette pièce (navigation/audit).",
    )

    _VERDICT_LABELS = {
        "keep": "À garder",
        "repair": "À réparer",
        "replace": "À remplacer",
        "none": "Non renseigné",
    }

    @api.depends("engine_verdict_snapshot")
    def _compute_engine_verdict_summary(self):
        """Résumé humain du DERNIER verdict du snapshot (la dernière entrée
        de la liste = le verdict le plus récent posé sur la pièce).

        Ex : « À réparer — culasse hors-cote (jeu 0.08 > max 0.05) —
        validé le 08/06/2026 par Jean ». Défensif : ne lève jamais (un
        snapshot mal formé ⇒ résumé vide, pas de crash de rendu de vue)."""
        for lot in self:
            summary = False
            try:
                snap = lot.engine_verdict_snapshot
                entries = snap if isinstance(snap, list) else []
                if entries:
                    last = entries[-1] or {}
                    verdict = last.get("verdict") or "none"
                    label = self._VERDICT_LABELS.get(verdict, verdict)
                    parts = [label]
                    # Première mesure hors-cote = explication la plus parlante.
                    reason = lot._engine_verdict_reason_text(last)
                    if reason:
                        parts.append(reason)
                    date_str = last.get("date") or ""
                    date_disp = date_str[:10] if date_str else ""
                    user = last.get("user") or ""
                    tail = []
                    if date_disp:
                        tail.append(_("validé le %s") % date_disp)
                    if user:
                        tail.append(_("par %s") % user)
                    if tail:
                        parts.append(" ".join(tail))
                    if last.get("is_manual_override"):
                        parts.append(_("(verdict forcé manuellement)"))
                    summary = " — ".join(p for p in parts if p)
            except Exception:  # noqa: BLE001
                summary = False
            lot.engine_verdict_summary = summary

    @staticmethod
    def _engine_verdict_reason_text(entry):
        """Construit un fragment d'explication depuis les mesures d'une entrée
        de snapshot : la 1ère mesure hors-tolérance (ou la plus aggravante)
        décrite avec sa cote et la borne dépassée. Vide si rien de parlant."""
        try:
            measures = entry.get("measures") or []
        except Exception:  # noqa: BLE001
            return ""
        # Cherche une mesure hors-cote (in_tolerance is False), sinon rien.
        for m in measures:
            if m.get("in_tolerance") is False and m.get("value") is not None:
                name = m.get("name") or ""
                val = m.get("value")
                unit = m.get("unit") or ""
                mn = m.get("min")
                mx = m.get("max")
                bound = ""
                try:
                    if mx is not None and val > mx:
                        bound = _("%(v)s > max %(mx)s") % {"v": val, "mx": mx}
                    elif mn is not None and val < mn:
                        bound = _("%(v)s < min %(mn)s") % {"v": val, "mn": mn}
                    else:
                        bound = _("%(v)s hors-cote") % {"v": val}
                except Exception:  # noqa: BLE001
                    bound = str(val)
                frag = " ".join(p for p in [name, bound] if p).strip()
                if unit and frag:
                    frag = f"{frag} {unit}"
                return frag
        return ""

    def _engine_append_verdict_snapshot(self, entry, control_line=None):
        """Ajoute une entrée de verdict au snapshot historique du lot.

        APPEND (jamais écrase) : conserve la trace de tous les verdicts
        successifs (valorisation, puis rectif, puis final) posés sur la
        pièce. Défensif : encapsulé en try/except par l'appelant pour ne
        jamais bloquer la validation CQ sur une erreur de sérialisation.
        """
        for lot in self:
            snap = lot.engine_verdict_snapshot
            history = list(snap) if isinstance(snap, list) else []
            history.append(entry)
            vals = {"engine_verdict_snapshot": history}
            if control_line is not None:
                vals["engine_control_line_id"] = control_line.id if control_line else False
            lot.write(vals)

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------
    # v3.24-n (2026-05-15) : DROP _compute_pending_operation_count (champs
    # pending_operation_ids/_count retirés ci-dessus).

    @api.depends("reception_picking_ids", "reception_picking_ids.date_done")
    def _compute_date_first_reception(self):
        for lot in self:
            done_pickings = lot.reception_picking_ids.filtered(
                lambda p: p.state == "done" and p.date_done
            ).sorted("date_done")
            lot.date_first_reception = done_pickings[:1].date_done or False

    @api.depends("name")
    def _compute_reception_report_id(self):
        for lot in self:
            if not lot.id:
                lot.reception_report_id = False
                continue
            attach = self.env["ir.attachment"].search([
                ("res_model", "=", "stock.lot"),
                ("res_id", "=", lot.id),
                ("mimetype", "=", "application/pdf"),
                ("name", "like", "Fiche réception"),
            ], limit=1, order="create_date desc")
            lot.reception_report_id = attach

    @api.depends("dossier_ids", "dossier_ids.documents_count", "dossier_ids.documents_folder_id")
    def _compute_document_ids(self):
        has_documents = "documents.document" in self.env
        for lot in self:
            docs = self.env["documents.document"] if has_documents else False
            if lot.id and has_documents:
                folder_ids = lot.dossier_ids.mapped("documents_folder_id").ids
                if folder_ids:
                    try:
                        docs = self.env["documents.document"].sudo().search(
                            [("folder_id", "in", folder_ids), ("type", "=", "binary")]
                        )
                    except Exception:
                        docs = self.env["documents.document"]
            lot.document_ids = docs if docs else False
            lot.document_count = len(docs) if docs else 0

    @api.depends("motor_serie_id", "motor_model_id")
    def _get_motor_model_domain(self):
        category = self.env.ref(
            "octavize_check_engine.category_engine_motor",
            raise_if_not_found=False,
        )
        domain = [("type", "=", "consu")]
        if category:
            domain.append(("categ_id", "child_of", category.id))
        for record in self:
            record_domain = domain.copy()
            if record.motor_serie_id:
                record_domain.append(("product_tmpl_id", "=", record.motor_serie_id.id))
            record.motor_model_domain = str(record_domain)

    @api.onchange("motor_serie_id")
    def _onchange_motor_serie_id(self):
        if (
            self.motor_model_id
            and self.motor_serie_id
            and self.motor_model_id.product_tmpl_id != self.motor_serie_id
        ):
            self.motor_model_id = False

    @api.model
    def name_search(self, name="", domain=None, operator="ilike", limit=100):
        args = domain or []
        d = fields.Domain(args)

        if name:
            extra = fields.Domain([("name", "=", name)])
            d &= extra

        return super().name_search(
            name=name,
            domain=d,
            operator=operator,
            limit=limit,
        )

    @api.depends("name")
    def _compute_motor_category(self):
        motor_category = self.env.ref(
            "octavize_check_engine.category_engine_motor",
            raise_if_not_found=False,
        )
        for lot in self:
            lot.motor_category = motor_category.id if motor_category else False

    @api.depends("name", "motor_model_id")
    def _compute_complete_name(self):
        for lot in self:
            name_array = []
            if lot.motor_model_id:
                name_array.append(lot.motor_model_id.name)
            if lot.name:
                name_array.append(lot.name)
            else:
                name_array.append(_("New motor"))
            lot.complete_name = " - ".join(name_array)

    @api.depends("reception_picking_ids", "reception_picking_ids.state")
    def _compute_current_reception_picking(self):
        for lot in self:
            current = (
                lot.reception_picking_ids.filtered(
                    lambda p: p.state not in ["done", "cancel"]
                ).sorted("scheduled_date", reverse=True)
            )
            lot.current_reception_picking_id = current[0] if current else False

    @api.depends(
        "current_reception_picking_id",
        "current_reception_picking_id.partner_id",
        "reception_picking_ids.partner_id",
        "reception_picking_ids.name",
    )
    def _compute_client_id(self):
        for lot in self:
            picking = lot.current_reception_picking_id
            if not picking and lot.reception_picking_ids:
                picking = lot.reception_picking_ids.sorted("id", reverse=True)[:1]
            lot.client_id = picking.partner_id if picking else False

    @api.depends("current_reception_picking_id")
    def _compute_can_create_reception_picking(self):
        """Visibilité du bouton 'Réceptionner'."""
        active_picking = self.env.context.get("active_picking_id", False)
        for lot in self:
            lot.can_create_reception_picking = (
                not lot.current_reception_picking_id
                and not active_picking
            )

    # ------------------------------------------------------------------
    # Create / Write
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        # v3.11.70 (2026-05-09) : force company_id = env.company sur les lots
        # créés sans company_id explicite. Évite que le default natif (qui
        # peut être False dans certains contextes multi-company) ne pose un
        # lot orphelin de company.
        env_company_id = self.env.company.id
        for vals in vals_list:
            if not vals.get("company_id"):
                vals["company_id"] = env_company_id
        lots = super().create(vals_list)

        # Génération QR code si on a un motor_model_id (= moteur Flat)
        # v3.11.18 : QR encode lot.name (= VIN saisi par l'utilisateur).
        for lot in lots:
            if lot.motor_model_id and lot.name and not lot.image_1920:
                try:
                    qr_code_data = {
                        "id": lot.id,
                        "motor code": lot.name,
                        "barcode": lot.name,
                        "model": lot.motor_model_id.name if lot.motor_model_id else "",
                        "serie": lot.motor_serie_id.name if lot.motor_serie_id else "",
                    }
                    qr = qrcode.QRCode(
                        version=None,
                        error_correction=qrcode.constants.ERROR_CORRECT_L,
                        box_size=10,
                        border=4,
                    )
                    qr.add_data(json.dumps(qr_code_data))
                    qr.make(fit=True)
                    img = qr.make_image(fill="black", back_color="white")
                    buffer = io.BytesIO()
                    img.save(buffer, format="PNG")
                    lot.image_1920 = base64.b64encode(buffer.getvalue()).decode("utf-8")
                except Exception:
                    _logger.warning(
                        "QR generation failed for lot %s", lot.name, exc_info=True
                    )

            # Création initiale du picking de réception (no-op par défaut)
            lot._create_initial_reception_picking()
            # Historique d'état (création moteur)
            if lot.motor_model_id:
                lot._create_state_history_entry(
                    old_state=None,
                    new_state="reception_faite",
                    barcode_scanned=lot.name,
                )

        return lots

    # ------------------------------------------------------------------
    # Actions / business methods
    # ------------------------------------------------------------------
    def action_print_qr_code(self):
        """Ouvre le wizard d'impression QR code."""
        return {
            "name": _("Print QR Code"),
            "type": "ir.actions.act_window",
            "res_model": "engine.motor.print.qr.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "active_model": "stock.lot",
                "active_ids": self.ids,
            },
        }

    def action_regenerate_qr_image(self):
        """Génère ou regénère l'image QR code si absente."""
        self.ensure_one()
        if not self.name:
            return
        qr_code_data = {
            "id": self.id,
            "motor_code": self.name,
            "barcode": self.name,
            "model": self.motor_model_id.name if self.motor_model_id else "",
            "serie": self.motor_serie_id.name if self.motor_serie_id else "",
        }
        try:
            qr = qrcode.QRCode(
                version=None,
                error_correction=qrcode.constants.ERROR_CORRECT_L,
                box_size=10,
                border=4,
            )
            qr.add_data(json.dumps(qr_code_data))
            qr.make(fit=True)
            img = qr.make_image(fill="black", back_color="white")
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            self.image_1920 = base64.b64encode(buf.getvalue()).decode("utf-8")
        except Exception:
            pass

    def _ensure_reception_document(self, dossier=None, force_regenerate=False):
        """v3.11.77 (2026-05-09) : simplifié — drop la logique de cache
        (attachment_use=True droppé sur le report). Chaque appel regénère
        un PDF frais et droppe l'ancien attachment de même nom (1 PDF
        unique par lot, toujours à jour).

        Le param `force_regenerate` est gardé pour compat API mais
        n'a plus d'effet — le comportement est désormais toujours
        'fresh regen'.
        """
        self.ensure_one()
        report_action = self.env.ref(
            "octavize_check_engine.action_report_motor_reception",
            raise_if_not_found=False,
        )
        if not report_action:
            return False
        try:
            pdf_content, _mime = self.env["ir.actions.report"]._render_qweb_pdf(
                report_action, [self.id]
            )
        except Exception:
            _logger.warning(
                "PDF Fiche Réception : _render_qweb_pdf failed for lot %s.",
                self.name, exc_info=True,
            )
            return False
        report_name = f"Fiche réception — {self.name}.pdf"
        # Drop l'ancien attachment de même nom (idempotence : 1 PDF par lot).
        old = self.env["ir.attachment"].sudo().search([
            ("res_model", "=", "stock.lot"),
            ("res_id", "=", self.id),
            ("name", "=", report_name),
        ])
        if old:
            old.unlink()
        attach = self.env["ir.attachment"].create({
            "name": report_name,
            "res_model": "stock.lot",
            "res_id": self.id,
            "type": "binary",
            "datas": base64.b64encode(pdf_content).decode(),
            "mimetype": "application/pdf",
        })
        if dossier is None:
            dossier = self.dossier_ids[:1]
        if dossier and "documents.document" in self.env:
            folder = None
            try:
                folder = dossier._ensure_documents_folder()
            except Exception:
                _logger.warning(
                    "PDF Reception : _ensure_documents_folder failed for "
                    "dossier %s, falling back to ir.attachment standalone.",
                    dossier.name, exc_info=True,
                )
            if folder:
                try:
                    Document = self.env["documents.document"].sudo()
                    existing = Document.search([
                        ("attachment_id", "=", attach.id),
                    ], limit=1)
                    if existing:
                        if existing.folder_id != folder:
                            existing.write({"folder_id": folder.id})
                    else:
                        Document.create({
                            "name": attach.name,
                            "attachment_id": attach.id,
                            "folder_id": folder.id,
                        })
                except Exception:
                    _logger.warning(
                        "PDF Reception : documents.document create/update "
                        "failed for lot %s, ir.attachment OK standalone.",
                        self.name, exc_info=True,
                    )
        return attach

    def action_regenerate_reception_document(self):
        """Régénère le PDF Fiche de réception (toujours frais depuis v3.11.77)."""
        self.ensure_one()
        dossier = self.dossier_ids[:1]
        return self._ensure_reception_document(dossier=dossier or None)

    def action_open_reception_report(self):
        """Ouvre / génère et télécharge la fiche de réception PDF."""
        self.ensure_one()
        attach = self._ensure_reception_document()
        if not attach:
            return
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/{attach.id}?download=true",
            "target": "new",
        }

    def action_view_documents(self):
        """Ouvre le folder Documents du dossier moteur principal."""
        self.ensure_one()
        if self.id:
            self._ensure_reception_document()
        dossier = self.dossier_ids[:1]
        if dossier:
            return dossier.action_view_documents()
        return {
            "type": "ir.actions.act_window",
            "name": _("Documents — %s") % (self.name or ""),
            "res_model": "documents.document",
            "view_mode": "kanban,list,form",
            "domain": [("id", "in", [])],
            "context": {"create": False},
        }

    def _create_initial_reception_picking(self):
        """No-op : le picking est créé manuellement via le wizard."""
        self.ensure_one()
        return

    def action_create_reception_picking(self):
        """Crée un picking de réception pour ce moteur."""
        self.ensure_one()
        picking = self.env["stock.picking"].create_reception_picking_for_motor(
            lot_id=self.id,
            sale_id=self.sale_id.id if self.sale_id else False,
            partner_id=self.sale_id.partner_id.id if self.sale_id and self.sale_id.partner_id else False,
        )
        return {
            "type": "ir.actions.act_window",
            "name": _("Reception Picking"),
            "res_model": "stock.picking",
            "res_id": picking.id,
            "view_mode": "form",
            "target": "current",
        }

    def _create_state_history_entry(
        self, old_state=None, new_state=None, workstation=False, barcode_scanned=False
    ):
        """Crée un enregistrement d'historique d'état."""
        self.ensure_one()
        self.env["engine.state.history"].create({
            "lot_id": self.id,
            "old_state": old_state or False,
            "new_state": new_state or False,
            "user_id": self.env.user.id,
            "poste_id": workstation.id if workstation else False,
            "barcode_scanned": barcode_scanned or self.name,
        })

    # ------------------------------------------------------------------
    # Routing scan barcode
    # ------------------------------------------------------------------
    def _get_active_operation_action(self):
        """Return action to open the lot's current active operation."""
        self.ensure_one()
        dossier = self.dossier_ids.filtered(
            lambda d: d.state not in ("livre", "archive", "refuse")
        )[:1]
        if not dossier:
            return False
        state = dossier.state

        if state in ("prise_en_charge", "reception_faite"):
            picking = self._find_active_picking(
                [("picking_type_id.is_motor_reception", "=", True)]
            )
            if picking:
                return picking._engine_open_picking_form()

        elif state in (
            "demontage_planifie", "demontage", "controle_valorisation",
            "cq_demontage",
        ):
            production = self._find_active_production()
            if production:
                return production.action_open_barcode_client_action()

        elif state in (
            "attente_client", "sablage", "magasin",
            "magasin_reception_validee", "rectification",
            "prep_assemblage", "assemblage", "cq_final",
        ):
            production = self._find_active_production()
            if production:
                return production.action_open_barcode_client_action()

        elif state in ("pret_livrer", "livre"):
            picking = self._find_active_picking(
                [("picking_type_id.code", "=", "outgoing")]
            )
            if picking:
                return picking._engine_open_picking_form()

        return False

    def _find_active_picking(self, extra_domain=None):
        """Find the active (non-done/cancel) picking for this lot."""
        self.ensure_one()
        domain = [
            ("lot_id", "=", self.id),
            ("state", "not in", ["done", "cancel"]),
        ]
        if extra_domain:
            domain += extra_domain
        return self.env["stock.picking"].search(
            domain, limit=1, order="create_date desc",
        )

    def _find_active_production(self):
        """Find the active (non-done/cancel) MO for this lot."""
        self.ensure_one()
        return self.env["engine.refurbish.order"].search([
            ("lot_id", "=", self.id),
            ("state", "not in", ["done", "cancel"]),
        ], limit=1, order="create_date desc")
