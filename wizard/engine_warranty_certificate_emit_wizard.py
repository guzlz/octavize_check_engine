# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

import base64

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class EngineWarrantyCertificateEmitWizard(models.TransientModel):
    """Émission manuelle du certificat de garantie sur un dossier."""

    _name = "engine.warranty.certificate.emit.wizard"
    _description = "Émission certificat garantie"

    dossier_id = fields.Many2one(
        "engine.dossier",
        string="Dossier",
        required=True,
        default=lambda self: self.env.context.get("default_dossier_id"),
        readonly=True,
    )
    lot_id = fields.Many2one(
        related="dossier_id.lot_id",
        readonly=True,
    )
    tier_id = fields.Many2one(
        "engine.warranty.tier",
        string="Niveau de garantie",
        required=True,
        domain="[('active', '=', True)]",
        compute="_compute_tier_id",
        store=True,
        # v19.0.38.273.1 — même piège que start_date (v38.271bis) : compute
        # stocké REQUIS sans precompute = NOT NULL violation au create
        # serveur (le calcul passe après l'INSERT).
        precompute=True,
        readonly=False,
        help="Palier inscrit sur le certificat. Pré-rempli depuis le palier du "
             "dossier, modifiable à la réémission (renouvellement, upgrade, "
             "déclassement).",
    )

    @api.depends("dossier_id")
    def _compute_tier_id(self):
        for wiz in self:
            if wiz.tier_id:
                continue
            dossier = wiz.dossier_id
            wiz.tier_id = (
                dossier.warranty_tier_id.id
                if dossier and dossier.warranty_tier_id else False
            )
    start_date = fields.Date(
        string="Date de début",
        compute="_compute_start_date",
        store=True,
        precompute=True,
        readonly=False,
        required=True,
        help="Début de la garantie = date de livraison du moteur. Pré-remplie "
             "depuis la livraison du dossier, modifiable.",
    )

    is_warranty_reprint = fields.Boolean(
        compute="_compute_is_warranty_reprint",
        help="Vrai sur un dossier GARANTIE : le certificat est un DUPLICATA "
             "de la garantie d'origine, pas une nouvelle garantie.",
    )

    @api.depends("dossier_id")
    def _compute_is_warranty_reprint(self):
        for wiz in self:
            wiz.is_warranty_reprint = bool(
                wiz.dossier_id and wiz.dossier_id.type_OF == "GARANTIE"
            )

    def _origin_delivery_date(self, dossier):
        """Date de livraison D'ORIGINE du moteur (départ réel de la garantie)
        pour un dossier GARANTIE : dossier d'origine référencé, sinon la plus
        ancienne livraison MATCHING/ES du même lot. False si introuvable
        (moteur legacy hors base)."""
        origin = (
            dossier.engine_warranty_origin_dossier_id
            if "engine_warranty_origin_dossier_id" in dossier._fields else False
        ) or dossier.original_dossier_id
        if origin and origin.date_delivery:
            return fields.Date.to_date(origin.date_delivery)
        if dossier.lot_id:
            first = self.env["engine.dossier"].search([
                ("lot_id", "=", dossier.lot_id.id),
                ("type_OF", "in", ("MATCHING", "ES")),
                ("date_delivery", "!=", False),
            ], order="date_delivery asc", limit=1)
            if first:
                return fields.Date.to_date(first.date_delivery)
        return False

    @api.depends("dossier_id", "dossier_id.date_delivery")
    def _compute_start_date(self):
        """v19.0.38.271.0 — la garantie court à partir de la LIVRAISON : la
        date est pré-remplie depuis dossier.date_delivery (sinon aujourd'hui).

        v19.0.38.273.0 (Augustin) — GARANTIE = DUPLICATA, PAS prolongation :
        une réparation sous garantie ne remet pas le compteur à zéro. La date
        pré-remplie est celle de la livraison D'ORIGINE du moteur (dossier
        d'origine, sinon première livraison MATCHING/ES du même lot). Si
        introuvable (moteur legacy), champ laissé vide → saisie manuelle
        obligatoire, plutôt qu'une date d'aujourd'hui silencieusement fausse."""
        for wiz in self:
            if wiz.start_date:
                continue
            dossier = wiz.dossier_id
            if not dossier:
                wiz.start_date = fields.Date.context_today(wiz)
                continue
            if dossier.type_OF == "GARANTIE":
                wiz.start_date = self._origin_delivery_date(dossier)
                continue
            delivery = dossier.date_delivery
            wiz.start_date = (
                fields.Date.to_date(delivery) if delivery
                else fields.Date.context_today(wiz)
            )
    duration_months = fields.Integer(
        string="Durée (mois)",
        compute="_compute_duration_months",
        readonly=True,
    )
    has_liners = fields.Boolean(
        string="Bloc chemisé en fonte",
        compute="_compute_has_liners",
        store=True,
        precompute=True,
        readonly=False,
        help="Pré-coché automatiquement si des chemises (pièces optionnelles "
             "posées au rectif bloc) ont été consommées sur les OF de ce "
             "moteur — dossier d'origine compris pour une garantie. "
             "Modifiable : coché = case « Chemisé en fonte » sur le "
             "certificat, décoché = « traitement lokasil / silicium ».",
    )
    additional_note = fields.Text(string="Note complémentaire")

    @api.depends("dossier_id", "dossier_id.lot_id")
    def _compute_has_liners(self):
        """v19.0.38.273.0 (Augustin) — « comment on sait dire si le moteur a
        reçu des chemises ? » : détection auto depuis les moves de pièces
        optionnelles (engine_is_optional_part, état done) de tous les OF
        porteurs du VIN. Logique partagée avec le rapport (impression directe
        sans wizard = même détection)."""
        report = self.env["report.octavize_check_engine.engine_warranty_report"]
        for wiz in self:
            wiz.has_liners = report._engine_has_liners(wiz.dossier_id.lot_id)

    @api.depends("tier_id")
    def _compute_duration_months(self):
        for wiz in self:
            wiz.duration_months = wiz.tier_id.duration_months if wiz.tier_id else 0

    def _validate_certificate_eligibility(self):
        """v19.0.38.167.0 (LOT C2) — Garde-fou de cohérence AVANT émission.

        Le bouton dashboard est déjà gaté `show_button_print_warranty_cert`
        (MATCHING/GARANTIE dès cq_final, ES après livraison — v38.271) ; on
        re-vérifie ici DÉFENSIVEMENT
        (le wizard peut être ouvert par une action serveur / un raccourci) et on
        contrôle la cohérence minimale des données portées par le certificat. On ne
        bloque QUE des cas réellement incohérents — un dossier garantie légitime,
        terminé, avec un palier et une date de départ garantie passe sans friction.

        Conditions retenues :
          (a) le dossier référence bien un moteur (lot_id) ;
          (b) le dossier est de type GARANTIE et son état autorise l'émission
              (cq_final / livre / archive) — même règle que le bouton ;
          (c) un palier de garantie (Start / Power / …) est sélectionné — il est
              imprimé sur le certificat (durée + couverture) ;
          (d) une date de départ de garantie est renseignée (start_date).

        Messages « novice » : phrase explicite + action corrective.
        """
        self.ensure_one()
        dossier = self.dossier_id

        # (a) moteur présent.
        if not self.lot_id:
            raise UserError(_(
                "Impossible d'émettre le certificat : le dossier ne référence "
                "aucun moteur. Vérifie que le moteur (numéro de série / VIN) est "
                "bien renseigné sur le dossier."
            ))

        # (b) type + état du dossier (défensif, miroir du gate du bouton).
        # v19.0.38.271.0 (Augustin) — le certificat accompagne tout moteur
        # reconditionné livré : MATCHING, ES (moteur fab magasin du stock) et
        # GARANTIE (réémission après réparation). Plus de restriction GARANTIE.
        if not dossier:
            raise UserError(_(
                "Impossible d'émettre le certificat : aucun dossier associé."
            ))
        allowed_states_by_type = {
            "MATCHING": ("cq_final", "pret_livrer", "livre", "archive"),
            "GARANTIE": ("cq_final", "pret_livrer", "livre", "archive"),
            "ES": ("livre", "archive"),
        }
        allowed_states = allowed_states_by_type.get(dossier.type_OF)
        if not allowed_states:
            raise UserError(_(
                "Impossible d'émettre le certificat : type de dossier « %s » "
                "non couvert (certificat = moteurs reconditionnés livrés : "
                "Matching, Échange standard, Garantie)."
            ) % (dossier.type_OF or _("non défini")))
        if dossier.state not in allowed_states:
            if dossier.type_OF == "ES":
                raise UserError(_(
                    "Impossible d'émettre le certificat : sur un Échange "
                    "standard, le certificat porte sur le moteur LIVRÉ du "
                    "stock — valide d'abord la livraison (bouton « Livrer le "
                    "moteur »), puis émets le certificat."
                ))
            raise UserError(_(
                "Impossible d'émettre le certificat : le moteur n'est pas encore "
                "prêt (le contrôle qualité final doit être validé). Termine le "
                "dossier jusqu'au contrôle final avant d'émettre la garantie."
            ))
        # (b-bis) ES : le certificat doit référencer le moteur LIVRÉ, jamais le
        # moteur repris au client. dossier.lot_id est re-pointé sur le lot livré
        # à la validation du picking outgoing (B7) — on revérifie la cohérence
        # avec la livraison réelle, au cas où le lot aurait été modifié à la main.
        if dossier.type_OF == "ES":
            delivered = dossier.picking_ids.filtered(
                lambda p: p.picking_type_id.code == "outgoing"
                and p.state == "done" and p.lot_id
            )[:1]
            if delivered and self.lot_id != delivered.lot_id:
                raise UserError(_(
                    "Incohérence Échange standard : le moteur du dossier "
                    "(%(dossier_lot)s) n'est pas celui de la livraison validée "
                    "(%(delivered_lot)s). Le certificat doit porter sur le "
                    "moteur livré — corrige le moteur du dossier avant d'émettre."
                ) % {
                    "dossier_lot": self.lot_id.name or "?",
                    "delivered_lot": delivered.lot_id.name or "?",
                })

        # (c) palier de garantie.
        if not self.tier_id:
            raise UserError(_(
                "Impossible d'émettre le certificat : aucun palier de garantie "
                "(Start / Power) n'est sélectionné. Choisis le palier avant "
                "d'émettre — il détermine la durée et la couverture inscrites sur "
                "le certificat."
            ))

        # (d) date de départ garantie.
        if not self.start_date:
            raise UserError(_(
                "Impossible d'émettre le certificat : aucune date de départ de "
                "garantie n'est renseignée. Indique la date de livraison du moteur "
                "(début de la garantie)."
            ))

    def action_emit(self):
        self.ensure_one()
        self._validate_certificate_eligibility()
        report = self.env.ref(
            "octavize_check_engine.engine_warranty_report_action",
            raise_if_not_found=False,
        ) or self.env.ref(
            "grev_od_engine_documents.engine_warranty_report_action",
            raise_if_not_found=False,
        )
        if not report:
            raise UserError(_("Le rapport 'engine_warranty_report' n'est pas disponible."))

        report_data = {
            "engine_trigger_model": "engine.dossier",
            "engine_trigger_id": self.dossier_id.id,
            "warranty_tier_id": self.tier_id.id,
            "warranty_start_date": fields.Date.to_string(self.start_date),
            "warranty_duration_months": self.duration_months,
            "warranty_has_liners": self.has_liners,
            "warranty_additional_note": self.additional_note or "",
        }
        pdf_content, _ext = report._render_qweb_pdf(
            report.report_name, res_ids=[self.lot_id.id], data=report_data,
        )

        doc_name = "%s - %s - %s" % (
            _("Certificat garantie"),
            self.tier_id.name,
            self.lot_id.name or "",
        )

        # Folder via le générateur existant (motor / client)
        folder_id = self.env["engine.document.generator"]._get_document_folder(self.lot_id)

        attachment = self.env["ir.attachment"].create({
            "name": "%s.pdf" % doc_name,
            "type": "binary",
            "datas": base64.b64encode(pdf_content),
            "mimetype": "application/pdf",
            "res_model": "documents.document",
        })
        # v19.0.37.33.0 : documents.document n'a PAS de champ dossier_id
        # (le rattachement au dossier se fait par folder_id). La clé
        # 'dossier_id' faisait planter l'émission du certificat (ValueError
        # invalid field) sur tout le flux GARANTIE. Le lien dossier est
        # assuré par le folder + le message_post ci-dessous.
        document = self.env["documents.document"].create({
            "name": doc_name,
            "folder_id": folder_id,
            "type": "binary",
            "attachment_id": attachment.id,
        })
        if self.is_warranty_reprint:
            # v19.0.38.273.0 (Augustin) — dossier GARANTIE : duplicata du
            # certificat d'origine, la garantie n'est PAS prolongée.
            body = _(
                "Duplicata du certificat de garantie %(tier)s émis "
                "(garantie d'origine du %(start)s, durée %(months)s mois — "
                "non prolongée par la réparation).",
                tier=self.tier_id.name,
                start=fields.Date.to_string(self.start_date),
                months=self.duration_months,
            )
        else:
            body = _(
                "Certificat de garantie %(tier)s émis (durée %(months)s mois).",
                tier=self.tier_id.name,
                months=self.duration_months,
            )
        self.dossier_id.message_post(
            body=body,
            attachment_ids=[attachment.id],
            subtype_xmlid="mail.mt_note",
        )
        return {
            "type": "ir.actions.act_url",
            "url": "/web/content/%s?download=true" % attachment.id,
            "target": "self",
        }
