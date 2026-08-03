# -*- coding: utf-8 -*-
# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).
"""Wizard unifie de reception physique d'un moteur.

Avant ce wizard, la reception necessitait 4-5 etapes manuelles eclatees :
1. Scanner barcode dans wizard mini
2. Si moteur inconnu, creer via vue form pleine page (sortie du contexte
   picking)
3. Revenir au picking
4. Saisir visual_state
5. Saisir accessories
6. Attacher photo via chatter
7. Cliquer button_validate qui bloque si l'un des 3 manque

Ce wizard remplace toute cette sequence par UN SEUL formulaire qui :
- Scanne ou cree le moteur en inline (champs barcode + name + serie + modele)
- Capture l'etat visuel + accessoires + photo en parallele
- A la validation : cree/lie le moteur, ecrit visual_state + accessories,
  attache la photo, valide le picking automatiquement
"""

import base64
import io
import json
import logging

import qrcode

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


# Sélecteur rapide état visuel : valeurs prédéfinies les plus courantes,
# l'utilisateur peut completer en texte libre dans le champ visual_state.
VISUAL_STATE_PRESETS = [
    ("good", "Bon état général"),
    ("shock_engine", "Choc moteur visible"),
    ("shock_head", "Choc culasse"),
    ("shock_block", "Choc bloc moteur"),
    ("broken_pinion", "Casse pignon distribution"),
    ("water_damage", "Trace de dégât des eaux / corrosion"),
    ("oil_leak", "Fuite d'huile importante"),
    ("dirty", "Très encrassé / cokéfié"),
    ("other", "Autre (préciser)"),
]


class EngineUnifiedReceptionWizard(models.TransientModel):
    _name = "engine.unified.reception.wizard"
    _description = "Réception unifiée moteur (1 wizard, tout-en-un)"

    # ── Picking cible ─────────────────────────────────────────────────
    picking_id = fields.Many2one(
        "stock.picking",
        string="Picking de réception",
        required=True,
    )
    dossier_id = fields.Many2one(
        "engine.dossier",
        related="picking_id.dossier_id",
        readonly=True,
    )
    sale_id = fields.Many2one(
        "sale.order",
        string="Commande client",
        compute="_compute_sale_id",
        readonly=True,
    )

    @api.depends("picking_id", "dossier_id")
    def _compute_sale_id(self):
        for wiz in self:
            # Priorité : sale_id du picking, sinon première SO confirmée du dossier
            if wiz.picking_id and wiz.picking_id.sale_id:
                wiz.sale_id = wiz.picking_id.sale_id
            elif wiz.dossier_id:
                confirmed = wiz.dossier_id.sale_order_ids.filtered(
                    lambda s: s.state in ("sale", "done")
                )
                wiz.sale_id = confirmed[:1] or wiz.dossier_id.sale_order_ids[:1]
            else:
                wiz.sale_id = False
    # Q5 audit ES 2026-04-27 : badge type_OF pour clarifier au magasinier
    # s'il reçoit un moteur Matching (à réparer) ou ES (ancien client à
    # valoriser). Pas de logique différenciée au niveau wizard, juste un
    # repere visuel — la logique en aval (motor.statut, dossier flow) gere
    # deja la distinction.
    dossier_type_of = fields.Selection(
        related="dossier_id.type_OF",
        readonly=True,
        string="Type de dossier",
    )
    # D-OWNER passation 2026-05-06 soir : affiche en readonly le propriétaire
    # saisi par le commercial sur le dossier. Permet à l'opérateur de
    # réception de vérifier sans avoir à naviguer vers le dossier.
    dossier_owner_id = fields.Many2one(
        "res.partner",
        related="dossier_id.owner_id",
        readonly=True,
        string="Propriétaire (saisi sur le dossier)",
    )

    # ── Section 1 : moteur ────────────────────────────────────────────
    # v3.11.66 (2026-05-09) : fusion des 2 champs VIN (barcode + motor_name)
    # en un seul `lot_name`. Saisie clavier OU scan QR vont dans le même
    # champ — un scanner code-barre simule juste un input clavier. Le
    # compute auto-détecte si le VIN existe déjà en base : si oui, reuse
    # le lot existant ; sinon, crée un nouveau lot à la validation.
    lot_name = fields.Char(
        string="Numéro moteur",
        help="VIN gravé par le constructeur (clavier ou scan). VIN connu : "
             "le moteur existant est réutilisé ; sinon un nouveau lot est créé.",
    )
    existing_lot_id = fields.Many2one(
        "stock.lot",
        compute="_compute_existing_motor",
        string="Moteur existant",
    )
    motor_exists = fields.Boolean(
        compute="_compute_existing_motor",
    )
    motor_serie_id = fields.Many2one(
        "product.template",
        string="Type de moteur",
        help="Série constructeur (M97, M96...). Pré-remplie depuis le dossier.",
    )
    motor_model_id = fields.Many2one(
        "product.product",
        string="Modèle moteur",
        domain="[('product_tmpl_id', '=', motor_serie_id)]",
    )

    # ── Section 2 : état visuel ───────────────────────────────────────
    visual_state_preset = fields.Selection(
        VISUAL_STATE_PRESETS,
        string="État visuel rapide",
        help="Préremplit le commentaire d'état pour les cas courants.",
    )
    visual_state = fields.Text(
        string="Commentaire état visuel",
        help="Description libre de l'état du moteur à la réception.",
    )

    # ── Section 3 : accessoires (D14 acté 2026-05-06 : drop des 6 booleans) ─
    has_other_accessories = fields.Char(
        string="Accessoires reçus avec le moteur",
        help="Liste libre des accessoires présents (démarreur, alternateur, "
             "pompe à eau, distributeur, coquille, volant moteur, etc.).",
    )
    accessories = fields.Text(
        string="Récapitulatif accessoires",
        compute="_compute_accessories",
        store=False,
    )

    # ── Section 4 : photos ────────────────────────────────────────────
    # Au moins une photo obligatoire (validée server-side dans
    # action_complete_reception). Les photos 2 et 3 sont optionnelles.
    # Toutes les photos non-nulles sont transférées sur la fiche moteur.
    photo = fields.Binary(string="Photo 1 (obligatoire)")
    photo_filename = fields.Char()
    photo_2 = fields.Binary(string="Photo 2 (optionnelle)")
    photo_2_filename = fields.Char()
    photo_3 = fields.Binary(string="Photo 3 (optionnelle)")
    photo_3_filename = fields.Char()

    # ── Computes ──────────────────────────────────────────────────────
    @api.depends("lot_name")
    def _compute_existing_motor(self):
        for wiz in self:
            if not wiz.lot_name:
                wiz.existing_lot_id = False
                wiz.motor_exists = False
                continue
            motor = self.env["stock.lot"].search(
                [("name", "=", wiz.lot_name)], limit=1,
            )
            wiz.existing_lot_id = motor
            wiz.motor_exists = bool(motor)

    @api.depends("has_other_accessories")
    def _compute_accessories(self):
        for wiz in self:
            wiz.accessories = wiz.has_other_accessories or _("Aucun accessoire présent")

    @api.onchange("visual_state_preset")
    def _onchange_visual_state_preset(self):
        if self.visual_state_preset == "other":
            self.visual_state = False
        elif self.visual_state_preset:
            self.visual_state = dict(VISUAL_STATE_PRESETS).get(self.visual_state_preset, "")

    def action_generate_barcode(self):
        """v3.11.18 : la génération automatique de barcode interne est
        supprimée. L'identifiant unique du moteur est désormais
        EXCLUSIVEMENT le VIN constructeur (saisi à la main dans
        'N° série fabriquant'), posé sur stock.lot.name.
        """
        self.ensure_one()
        raise UserError(_(
            "La génération automatique de barcode est désactivée. "
            "Veuillez saisir le VIN constructeur du moteur dans le champ "
            "'Numéro moteur'. Ce VIN sera l'identifiant unique du "
            "moteur (= stock.lot.name)."
        ))

    def _compute_accessories_text(self, vals):
        """Calcule le récapitulatif accessoires depuis un dict de vals."""
        present = []
        if vals.get("has_starter"): present.append(_("Démarreur"))
        if vals.get("has_alternator"): present.append(_("Alternateur"))
        if vals.get("has_water_pump"): present.append(_("Pompe à eau"))
        if vals.get("has_distributor"): present.append(_("Distributeur"))
        if vals.get("has_shell"): present.append(_("Coquille / Tôles"))
        if vals.get("has_flywheel"): present.append(_("Volant moteur"))
        if vals.get("has_other_accessories"):
            present.append(vals["has_other_accessories"])
        return ", ".join(present) if present else _("Aucun accessoire présent")

    def _resolve_reception_owner(self):
        """Propage owner_id sur les quants à la réception selon type_OF du dossier.

        Règle owner (Augustin 2026-06-09) : à la RÉCEPTION, le moteur appartient
        TOUJOURS au client (matching / garantie / usinage / ES) — c'est SON moteur
        qu'il apporte. Pour l'ÉCHANGE STANDARD, l'acquisition par CHKEN se fait
        plus tard, au **Go client** (engine.stock.flow.switch_es_owner_to_company),
        pas à la réception. Avant v38.176, l'ES posait CHKEN dès la réception →
        incohérent avec dossier.owner_id (client) + sans bascule au Go (le switch ES
        avait été supprimé au drop mrp).
        - Autres / pas de dossier : pas d'override (None).
        """
        self.ensure_one()
        if not self.dossier_id:
            return False
        if self.dossier_id.type_OF in ("MATCHING", "USINAGE", "GARANTIE", "ES"):
            return self.dossier_id.partner_id
        return False

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        picking_id = self.env.context.get("default_picking_id") or self.env.context.get("active_id")
        if picking_id:
            picking = self.env["stock.picking"].browse(picking_id)
            vals["picking_id"] = picking.id
            if picking.dossier_id:
                dossier = picking.dossier_id
                if dossier.motor_serie_id:
                    vals["motor_serie_id"] = dossier.motor_serie_id.id
                if dossier.motor_model_id:
                    vals["motor_model_id"] = dossier.motor_model_id.id
                # v19.0.38.269.0 — GARANTIE : le moteur est identifié dès la
                # création du dossier (wizard garantie) → pré-remplir le VIN
                # au lieu d'exiger sa re-saisie (vécu E2E nuit 2026-06-10).
                # Reste modifiable si le magasinier scanne un autre VIN.
                if dossier.lot_id and not vals.get("lot_name"):
                    vals["lot_name"] = dossier.lot_id.name
        return vals

    # ── Action principale ─────────────────────────────────────────────
    def action_complete_reception(self):
        """Tout-en-un : crée/lie moteur + écrit visual_state + accessoires
        + attache photo + valide picking. Une seule transaction.

        Validation server-side des champs essentiels (deplacee depuis
        required=True cote model pour ne pas bloquer les autres boutons
        du wizard tant qu'ils ne sont pas remplis).
        """
        self.ensure_one()
        if not self.picking_id:
            raise UserError(_("Aucun picking de réception lié."))
        if not self.lot_name:
            raise UserError(_("Veuillez saisir ou scanner le numéro moteur (VIN) du moteur."))
        if not self.motor_serie_id:
            raise UserError(_("Veuillez sélectionner le type de moteur."))
        # v3.11.67 (2026-05-09) : modèle moteur requis à la validation
        # (avant : auto-picked si serie sélectionnée, ce qui pouvait
        # poser le mauvais variant).
        if not self.motor_model_id:
            raise UserError(_("Veuillez sélectionner le modèle de moteur."))
        if not self.visual_state_preset:
            raise UserError(_("Veuillez sélectionner l'état visuel du moteur."))
        # Générer visual_state depuis le preset si pas de commentaire libre
        if not self.visual_state:
            self.visual_state = dict(VISUAL_STATE_PRESETS).get(
                self.visual_state_preset, self.visual_state_preset
            )
        if not self.photo and not self.photo_2 and not self.photo_3:
            raise UserError(_(
                "Veuillez prendre au moins une photo du moteur avant "
                "de valider la réception (Photo 1, 2 ou 3)."
            ))

        # 1. Récupérer ou créer le moteur. v3.11.67 : les checks lot_name /
        # motor_serie_id / motor_model_id sont déjà validés en amont.
        motor = self.existing_lot_id
        if not motor:
            # v19.0.31.0.47 : company_id explicite depuis le picking (CHKEN)
            # pour éviter le crossover avec product_id qui est en CHKEN.
            # Sans ça, Odoo applique self.env.company = F-SAS.
            company = (
                self.picking_id.company_id
                or (self.dossier_id.company_id if self.dossier_id else False)
                or self.env.company
            )
            motor_vals = {
                "name": self.lot_name,
                "motor_serie_id": self.motor_serie_id.id,
                "motor_model_id": self.motor_model_id.id,
                "product_id": self.motor_model_id.id,
                "company_id": company.id,
            }
            if self.sale_id:
                motor_vals["sale_id"] = self.sale_id.id
            motor = self.env["stock.lot"].with_company(company).create(motor_vals)

        # 2. Lier le moteur au picking : barcode + QR + stock.lot + move + owner.
        self._link_motor_to_picking(motor, self.picking_id)
        if self.dossier_id:
            # D13 acté 2026-05-06 : la variante (motor_model_id) est saisie
            # ici au wizard récep et remonte vers le dossier en readonly.
            dossier_vals = {}
            if not self.dossier_id.lot_id:
                dossier_vals["lot_id"] = motor.id
            if motor.motor_model_id and self.dossier_id.motor_model_id != motor.motor_model_id:
                dossier_vals["motor_model_id"] = motor.motor_model_id.id
            if dossier_vals:
                self.dossier_id.write(dossier_vals)
        if not motor.sale_id:
            sale = self.sale_id or (
                self.dossier_id.sale_order_ids[:1] if self.dossier_id else False
            )
            if sale:
                motor.sale_id = sale.id

        # 3. Ecrire visual_state + accessories sur le picking ET sur le moteur
        self.picking_id.write({
            "visual_state": self.visual_state,
            "accessories": self.accessories,
        })
        motor.write({
            "reception_visual_state": self.visual_state,
            "reception_accessories": self.accessories,
        })

        # 4. Attacher les photos au picking + écrire sur le moteur
        # Toutes les photos non-nulles sont transférées sur la fiche moteur.
        photos = [
            (self.photo, self.photo_filename, "reception_photo", "reception_photo_filename"),
            (self.photo_2, self.photo_2_filename, "reception_photo_2", "reception_photo_2_filename"),
            (self.photo_3, self.photo_3_filename, "reception_photo_3", "reception_photo_3_filename"),
        ]
        attachment_ids = []
        for idx, (photo_data, photo_name, motor_field, motor_fname_field) in enumerate(photos, 1):
            if not photo_data:
                continue
            fname = photo_name or f"photo_reception_{idx}.jpg"
            attach = self.env["ir.attachment"].create({
                "name": fname,
                "res_model": "stock.lot",
                "res_id": motor.id,
                "type": "binary",
                "datas": photo_data,
                "mimetype": "image/jpeg",
            })
            attachment_ids.append(attach.id)
            motor.write({motor_field: photo_data, motor_fname_field: photo_name})
        if attachment_ids:
            # v3.25-aa : drop la copie sur le picking (l'ancien workaround
            # pour satisfaire message_attachment_count n'est plus nécessaire
            # en Odoo 19). On référence directement les attachments sur
            # stock.lot dans le message_post du picking — pas de doublon.
            self.picking_id.message_post(
                body=_("%s photo(s) de réception ajoutée(s).", len(attachment_ids)),
                attachment_ids=attachment_ids,
                subtype_xmlid="mail.mt_note",
            )

        # 5. (déplacé APRÈS la validation, v19.0.38.268.0) — poser sale_id
        # AVANT button_validate faisait passer le picking dans
        # sale_stock._action_synch_order au _action_done : sur une SO SANS
        # LIGNE (devis GARANTIE auto-créé vide), le natif crashe sur
        # max(order_line.mapped('sequence')) vide (ValueError, vécu E2E nuit,
        # réception GARANTIE/0011). Lier la SO après la validation conserve la
        # traçabilité sans déclencher la synchro de lignes.

        # 6. Valider le picking (déclenche _create_pre_of_after_reception
        # + auto-fill date_reception sur le dossier)
        # v3.18.4 (2026-05-11) — bypass quality.check natif retiré : Quality
        # Odoo désinstallé en base, aucun check à auto-pass.
        # Lot 5 (14.71) : propager owner_id selon type_OF avant validation.
        # MATCHING/USINAGE/GARANTIE : client garde ownership.
        # ES : Flat acquiert par echange (owner = company.partner_id).
        target_owner = self._resolve_reception_owner()
        if target_owner and self.picking_id.move_line_ids:
            self.picking_id.move_line_ids.sudo().write({"owner_id": target_owner.id})
        self.picking_id.button_validate()
        # 5bis. v19.0.38.268.0 — sale_id posé APRÈS validation (cf. bloc 5).
        if not self.picking_id.sale_id and self.dossier_id:
            confirmed = self.dossier_id.sale_order_ids.filtered(
                lambda s: s.state in ("sale", "done")
            )
            sale = confirmed[:1] or self.dossier_id.sale_order_ids[:1]
            if sale:
                self.picking_id.sale_id = sale.id
        # v3.11.77 (2026-05-09) : la fiche réception est désormais générée
        # automatiquement par le hook button_validate de stock.picking si
        # le flag `auto_print_motor_reception_report` est activé sur le
        # picking_type. Plus d'appel custom ici.

        # v3.25-a (2026-05-15) : la transition dossier.state → reception_faite
        # est faite ailleurs dans le wizard et déclenche désormais
        # automatiquement engine.document.generator.trigger('dossier_state',
        # dossier) via le hook engine.dossier.write(). Plus besoin de
        # déclenchement explicite ici. self.env.flush_all() reste utile
        # pour s'assurer que tout est persisté avant retour utilisateur.
        self.env.flush_all()

        # 8. Retour utilisateur — v19.0.38.234.0 : impression du PDF CONDENSÉ de
        # réception (fiche moteur + languette code-barres à découper/coller +
        # fiche OF) AVANT retour dossier. Le réceptionnaire imprime ce document
        # unique, colle la languette sur le moteur, et le démonteur retrouve les
        # 3 infos pré-imprimées au lancement de l'OF. Généralisé à tous les flux.
        # On chaîne `print_report` → puis l'utilisateur ferme le PDF et
        # arrive sur la fiche dossier au prochain refresh ; le contexte
        # `default_dossier_redirect_id` permettra au front d'enchaîner.
        report = self.env.ref(
            "octavize_check_engine.action_report_engine_reception_bundle",
            raise_if_not_found=False,
        )
        if motor and report:
            action = report.with_context(
                default_dossier_redirect_id=self.dossier_id.id if self.dossier_id else False,
            ).report_action(motor)
            # `close_on_report_download=True` : Odoo 19 ferme l'action
            # report dès le download lancé. On enchaîne ensuite manuellement
            # côté client via context.
            action["close_on_report_download"] = True
            if self.dossier_id:
                action["context"] = {
                    **(action.get("context") or {}),
                    "next_action_after_print": {
                        "type": "ir.actions.act_window",
                        "name": _("Dossier"),
                        "res_model": "engine.dossier",
                        "res_id": self.dossier_id.id,
                        "view_mode": "form",
                        "target": "current",
                    },
                }
            return action

        # Fallback : pas de moteur ou pas de rapport → retour direct dossier.
        if self.dossier_id:
            return {
                "type": "ir.actions.act_window",
                "name": _("Dossier"),
                "res_model": "engine.dossier",
                "res_id": self.dossier_id.id,
                "view_mode": "form",
                "target": "current",
            }
        if motor:
            return {
                "type": "ir.actions.act_window",
                "name": _("Fiche moteur"),
                "res_model": "stock.lot",
                "res_id": motor.id,
                "view_mode": "form",
                "target": "current",
            }
        return {"type": "ir.actions.act_window_close"}

    def _link_motor_to_picking(self, motor, picking):
        """Branche un moteur (stock.lot) sur un picking existant.

        v3.11.18 : motor est directement un stock.lot natif. On n'utilise
        QUE lot.name = VIN constructeur (saisi par l'utilisateur au wizard).
        Plus de barcode interne Flat (lot.ref n'est plus utilisé).
        """
        if not motor.name:
            raise UserError(_("Le VIN du moteur (lot.name) doit être saisi."))

        # Génération QR code (image) si absent — encode le VIN.
        if not motor.image_1920:
            try:
                qr_code_data = {
                    "id": motor.id,
                    "motor_code": motor.name,
                    "barcode": motor.name,
                    "model": motor.motor_model_id.name if motor.motor_model_id else "",
                    "serie": motor.motor_serie_id.name if motor.motor_serie_id else "",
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
                motor.image_1920 = base64.b64encode(buffer.getvalue()).decode("utf-8")
            except Exception:
                _logger.exception("QR generation failed for motor %s", motor.display_name)

        if not motor.motor_model_id:
            raise UserError(_("Le modèle moteur n'est pas renseigné pour ce numéro de série."))

        product = motor.motor_model_id
        if product.tracking != "serial":
            product.tracking = "serial"

        # Le motor EST déjà le stock.lot — on s'assure juste que product_id
        # est cohérent.
        if not motor.product_id:
            motor.product_id = product.id

        picking.lot_id = motor.id
        motor._compute_client_id()

        if picking.picking_type_id.code == "outgoing":
            matching_moves = picking.move_ids.filtered(
                lambda m: m.product_id == motor.motor_model_id
            )
            matching_moves.write({"lot_ids": [(6, 0, motor.ids)]})
        else:
            picking.create_move_id_for_motor()

        # Owner_id Phase 1 : moteur entier propriété client pour M/U/G.
        # ES exclu : le moteur ES est valorisé par Flat Experts dès la réception.
        # D-OWNER acté 2026-05-06 soir : source de vérité owner_id =
        # dossier.owner_id (saisi par commercial). Fallback partner_id si
        # legacy. Cas ES : owner = company.partner_id (Flat) car valorisation
        # immédiate.
        dossier = picking.dossier_id
        if dossier and dossier.type_OF in ("MATCHING", "USINAGE", "GARANTIE"):
            owner = (
                dossier.owner_id
                or picking.partner_id
                or dossier.partner_id
            )
            if owner:
                if not picking.owner_id or picking.owner_id != owner:
                    picking.write({"owner_id": owner.id})
                if picking.move_line_ids:
                    picking.move_line_ids.write({"owner_id": owner.id})
