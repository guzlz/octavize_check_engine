from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
import base64
import io
import json
import qrcode
import logging

_logger = logging.getLogger(__name__)

class StockPickingType(models.Model):
    _inherit = "stock.picking.type"
    
    is_motor_reception = fields.Boolean(
        string="Motor Reception",
        help="Vrai si ce type d'opération est celui configuré comme réception moteur sur la société. Calculé, non éditable.",
        compute="_compute_is_motor_vals",
    )
    is_motor_diagnostic = fields.Boolean(
        string="Motor Diagnostic",
        help="Vrai si ce type d'opération est celui configuré comme diagnostic moteur sur la société. Calculé, non éditable.",
        compute="_compute_is_motor_vals",
    )
    is_motor_assembly = fields.Boolean(
        string="Motor Assembly",
        help="Vrai si ce type d'opération est l'assemblage moteur. Calculé, non éditable (aucun champ société dédié à ce jour : reste faux).",
        compute="_compute_is_motor_vals",
    )
    is_motor_conditionnement= fields.Boolean(
        string="Motor Packaging",
        help="Vrai si ce type d'opération est celui configuré comme conditionnement moteur sur la société. Calculé, non éditable.",
        compute="_compute_is_motor_vals",
    )
    is_motor_shipping = fields.Boolean(
        string="Motor Shipping",
        help="Vrai si ce type d'opération est l'expédition moteur. Calculé, non éditable (aucun champ société dédié à ce jour : reste faux).",
        compute="_compute_is_motor_vals",
    )
    is_motor_return = fields.Boolean(
        string="Motor Return",
        help="Vrai si ce type d'opération est le retour moteur. Calculé, non éditable (aucun champ société dédié à ce jour : reste faux).",
        compute="_compute_is_motor_vals",
    )
    is_motor_chariot = fields.Boolean(
        string="Manufacturing Cart",
        help="Vrai si ce type d'opération est celui configuré pour les mouvements de chariot sur la société. Calculé, non éditable.",
        compute="_compute_is_motor_vals",
    )
    is_motor_related = fields.Boolean(
        string="Motor Related",
        help="Vrai si ce type d'opération relève d'un des flux moteur (réception, diagnostic, conditionnement, chariot, expédition, retour). Calculé.",
        compute="_compute_is_motor_related",
    )
    # v3.11.77 (2026-05-09) : flag natif pour auto-générer la fiche
    # de réception moteur à la validation du picking. Pattern Odoo
    # standard (cf auto_print_lot_labels). Visible uniquement sur les
    # picking_types code='incoming'. Configurable par l'admin.
    auto_print_motor_reception_report = fields.Boolean(
        string="Imprimer la fiche de réception moteur",
        default=False,
        help="Si activé, la fiche de réception moteur (PDF) est générée et attachée au lot moteur à la validation du transfert. Visible sur les types réception.",
    )
    count_mo_diagnostic = fields.Integer(
        string="Diagnostic MO Count",
        compute="_get_motor_mo_count",
    )
    count_mo_accord_client = fields.Integer(
        string="Awaiting Client Approval MO Count",
        compute="_get_motor_mo_count",
    )
    count_mo_accord_accorde = fields.Integer(
        string="Approved MO Count",
        compute="_get_motor_mo_count",
    )
    count_mo_a_rectifier = fields.Integer(
        string="To Rectify MO Count",
        compute="_get_motor_mo_count",
    )
    count_mo_rectifie = fields.Integer(
        string="Rectified MO Count",
        compute="_get_motor_mo_count",
    )
    count_mo_montage_cours = fields.Integer(
        string="Assembly in Progress MO Count",
        compute="_get_motor_mo_count",
    )
    count_mo_control_qualite_cours = fields.Integer(
        string="QC in Progress MO Count",
        compute="_get_motor_mo_count",
    )
    count_mo_montage_fini = fields.Integer(
        string="Assembly Complete MO Count",
        compute="_get_motor_mo_count",
    )
    count_mo_cq_fini = fields.Integer(
        string="QC Complete MO Count",
        compute="_get_motor_mo_count",
    )


    @api.depends("name")
    def _compute_is_motor_related(self):
        for picking_type in self:
            if (
                picking_type.is_motor_reception
                or picking_type.is_motor_diagnostic
                or picking_type.is_motor_assembly
                or picking_type.is_motor_conditionnement
                or picking_type.is_motor_chariot
                or picking_type.is_motor_shipping
                or picking_type.is_motor_return
            ):
                picking_type.is_motor_related = True
            else:
                picking_type.is_motor_related = False
    

    def action_open_reception_wizard(self):
        """Ouvre le wizard unifié de réception moteur.

        I-002 fix 13.25 (Augustin 2026-05-02) : pointait sur l'ancien wizard
        `engine.motor.reception.wizard`. Aligné sur le bouton UI qui ouvre
        `action_engine_unified_reception_wizard` (le bon wizard).
        """
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id(
            "octavize_check_engine.action_engine_unified_reception_wizard"
        )
        action["context"] = {"default_picking_type_id": self.id}
        return action

    @api.depends("warehouse_id", "warehouse_id.company_id")
    def _compute_is_motor_vals(self):
        """Compute motor flags from company fields (multi-company)."""
        for picking_type in self:
            # Initialize all flags to False
            picking_type.is_motor_reception = False
            picking_type.is_motor_diagnostic = False
            picking_type.is_motor_assembly = False
            picking_type.is_motor_conditionnement = False
            picking_type.is_motor_chariot = False
            picking_type.is_motor_shipping = False
            picking_type.is_motor_return = False

            # Récupérer la compagnie via l'entrepôt
            company = picking_type.warehouse_id.company_id if picking_type.warehouse_id else False
            if not company:
                continue

            # Comparer avec les champs de compagnie
            picking_type.is_motor_reception = (
                company.engine_picking_type_reception_id
                and picking_type.id == company.engine_picking_type_reception_id.id
            )
            picking_type.is_motor_diagnostic = (
                company.engine_picking_type_diagnostic_id
                and picking_type.id == company.engine_picking_type_diagnostic_id.id
            )
            picking_type.is_motor_conditionnement = (
                company.engine_picking_type_conditionnement_id
                and picking_type.id == company.engine_picking_type_conditionnement_id.id
            )
            picking_type.is_motor_chariot = (
                company.engine_picking_type_chariot_id
                and picking_type.id == company.engine_picking_type_chariot_id.id
            )
            # Types supplémentaires (assemblage / expédition / retour) pourront
            # être marqués plus tard si des champs dédiés sont introduits sur res.company.
    
    def _get_motor_mo_count(self):
        mrp_picking_types = self.filtered(lambda picking: picking.code == 'mrp_operation')
        remaining = (self - mrp_picking_types)
        remaining.count_mo_diagnostic = remaining.count_mo_accord_client = False
        remaining.count_mo_accord_accorde = remaining.count_mo_a_rectifier = False
        remaining.count_mo_rectifie = remaining.count_mo_montage_cours = False
        remaining.count_mo_control_qualite_cours = False
        remaining.count_mo_montage_fini = remaining.count_mo_cq_fini = False
        # v3.11.17 (2026-05-09) : domains via dossier.state (drop statut_metier_id).
        domains = {
            'count_mo_diagnostic': [('lot_id.dossier_ids.state', '=', 'demontage')],
            'count_mo_accord_client': [('lot_id.dossier_ids.state', '=', 'attente_client')],
            'count_mo_accord_accorde': [('lot_id.dossier_ids.state', '=', 'magasin')],
            'count_mo_a_rectifier': [('lot_id.dossier_ids.state', '=', 'rectification')],
            'count_mo_rectifie': [('lot_id.dossier_ids.state', '=', 'magasin')],
            'count_mo_montage_cours': [('lot_id.dossier_ids.state', '=', 'assemblage')],
            'count_mo_control_qualite_cours': [('lot_id.dossier_ids.state', '=', 'cq_final')],
            'count_mo_montage_fini': [('lot_id.dossier_ids.state', '=', 'cq_final')],
            'count_mo_cq_fini': [('lot_id.dossier_ids.state', '=', 'pret_livrer')],
        }
        
        
        # v19.0.38.14.0 (drop mrp) : ces compteurs comptaient les mrp.production
        # carrier par picking_type. mrp retiré → 0 par défaut. Les compteurs OF
        # seront rebâtis sur engine.refurbish.order au dashboard (F).
        for key in domains:
            for record in mrp_picking_types:
                record[key] = 0
class StockPicking(models.Model):
    _inherit = "stock.picking"

    # v19.0.38.160.0 (Lot 3b drop chariots) — champ dossier_chariot_ids
    # (compute agrégeant les chariots stock.package du picking) SUPPRIMÉ : plus de
    # chariot logiciel, et le champ n'était plus affiché (onglet « Transferts »
    # retiré). Aucune lecture restante.

    # Audit stock/magasin Q1.b + Q3.3 (2026-04-27) : suivi date prevue
    # de retour pour les pickings internes Magasin -> Rectification.
    # Saisi via le wizard engine.send.to.rectification.wizard.
    rectif_expected_return_date = fields.Date(
        string="Date prevue retour rectif",
        help="Date estimée de retour des pièces parties chez le rectifieur. Affichée dans le planning atelier pour anticiper l'assemblage.",
    )

    # Essential logistic fields (only for motor reception)
    lot_id = fields.Many2one(
        "stock.lot",
        string="Motor",
        help="Lot moteur (VIN) reçu sur ce transfert. Renseigné sur les réceptions moteur.",
        index=True,
    )
    motor_serie_id = fields.Many2one(
        "product.template",
        string="Engine Series",
    )
    motor_model_id = fields.Many2one(
        "product.product",
        string="Engine Model",
        help="Modèle (variante) du moteur concerné par ce transfert.",
    )
    dossier_id = fields.Many2one(
        "engine.dossier",
        string="Dossier Atelier",
        index=True,
        copy=False,
        help="Dossier atelier à l'origine de ce transfert. Relie le mouvement de stock au flux moteur (les 4 flux).",
    )
    dossier_documents_count = fields.Integer(
        related="dossier_id.documents_count",
        string="Nombre de documents (dossier)",
    )
    # v19.0.38.247.0 (Augustin) — transfert d'APPRO d'une zone de poste (magasin →
    # zone Rectif/Fab) : contient TOUTES les pièces du kit (cores + neuf). Marqueur
    # utilisé pour BLOQUER la validation PARTIELLE : on ne dépose les pièces dans la
    # zone que lorsque TOUT est présent (sinon écarts de stock + rectif non
    # démarrable faute du reste). Posé par engine.refurbish.operation au build.
    engine_is_zone_supply = fields.Boolean(
        string="Appro zone (kit complet)", default=False, copy=False,
    )
    # v19.0.38.252.0 (audit pré-démo) — transfert créé À LA MAIN par le magasinier
    # depuis le dashboard (« Nouveau transfert entrant/sortant »). Sans marqueur,
    # le picking (sans dossier ni OF) disparaissait de la worklist « Transferts à
    # valider » dès qu'on quittait le formulaire.
    engine_is_magasin_manual = fields.Boolean(
        string="Transfert manuel magasin", default=False, copy=False,
    )
    type_OF = fields.Selection(
        selection=[
            ("ES", "Standard Exchange"),
            ("MATCHING", "Matching"),
            ("GARANTIE", "Warranty"),
            ("USINAGE", "Machining / Parts"),
        ],
        string="MO Type",
        help="Flux moteur (Matching, Échange Standard, Garantie, Usinage) propagé depuis le CRM, le SAV ou le devis.",
    )
    visual_state = fields.Text(
        string="Visual State",
        help="État visuel du moteur constaté à la réception (notes libres).",
        tracking=True
    )
    accessories = fields.Text(
        string="Accessories",
        help="Accessoires livrés avec le moteur à la réception (notes libres).",
        tracking=True
    )
    
    is_motor_related = fields.Boolean(
        string="Motor Related",
        related="picking_type_id.is_motor_related",
        help="Vrai si le type d'opération de ce transfert relève d'un flux moteur. Reflète le type d'opération.",
    )
    is_motor_reception = fields.Boolean(
        string="Motor Reception",
        related="picking_type_id.is_motor_reception",
        help="Vrai si ce transfert est une réception moteur. Reflète le type d'opération.",
    )
    is_motor_diagnostic = fields.Boolean(
        string="Motor Diagnostic",
        related="picking_type_id.is_motor_diagnostic",
        help="Vrai si ce transfert est un diagnostic moteur. Reflète le type d'opération.",
    )
    is_motor_assembly = fields.Boolean(
        string="Motor Assembly",
        related="picking_type_id.is_motor_assembly",
        help="Vrai si ce transfert est un assemblage moteur. Reflète le type d'opération.",
    )
    is_motor_conditionnement = fields.Boolean(
        string="Motor Packaging",
        related="picking_type_id.is_motor_conditionnement",
        help="Vrai si ce transfert est un conditionnement moteur. Reflète le type d'opération.",
    )
    is_motor_shipping = fields.Boolean(
        string="Motor Shipping",
        related="picking_type_id.is_motor_shipping",
        help="Vrai si ce transfert est une expédition moteur. Reflète le type d'opération.",
    )
    is_motor_return = fields.Boolean(
        string="Motor Return",
        related="picking_type_id.is_motor_return",
        help="Vrai si ce transfert est un retour moteur. Reflète le type d'opération.",
    )
    needs_motor_association = fields.Boolean(
        compute="_compute_needs_motor_association",
    )

    @api.depends("is_motor_reception", "type_OF", "lot_id", "picking_type_id.code")
    def _compute_needs_motor_association(self):
        for picking in self:
            is_reception = picking.is_motor_reception and picking.type_OF
            is_es_delivery = (
                picking.type_OF == "ES"
                and picking.picking_type_id.code == "outgoing"
            )
            picking.needs_motor_association = (
                (is_reception or is_es_delivery) and not picking.lot_id
            )

    @api.onchange("lot_id")
    def _onchange_lot_id(self):
        self.create_move_id_for_motor()

    # ─── D-OWNER acté 2026-05-06 soir : propagation owner_id picking → moves ───
    @api.model_create_multi
    def create(self, vals_list):
        pickings = super().create(vals_list)
        for picking in pickings:
            if picking.is_motor_related and picking.owner_id:
                picking._propagate_owner_to_moves()
        return pickings

    def write(self, vals):
        res = super().write(vals)
        if "owner_id" in vals:
            for picking in self:
                if picking.is_motor_related and picking.owner_id:
                    picking._propagate_owner_to_moves()
        return res

    def _propagate_owner_to_moves(self):
        """Propage le owner_id du picking vers ses moves et move_lines.

        Sans ça, les opérations de l'onglet "Opérations" du picking n'ont
        pas l'owner pré-rempli — l'utilisateur doit le saisir à la main.
        Cf demande Augustin 2026-05-06 soir : owner doit être poussé auto.
        """
        self.ensure_one()
        if not self.owner_id:
            return
        # stock.move.restrict_partner_id force l'owner pour tous les move_lines
        # créés via _action_assign() (réservation Odoo natif).
        if self.move_ids:
            moves_to_update = self.move_ids.filtered(
                lambda m: m.restrict_partner_id != self.owner_id
            )
            if moves_to_update:
                moves_to_update.write({"restrict_partner_id": self.owner_id.id})
        # Backfill direct sur les move_lines existantes (cas où l'owner change
        # après création du picking).
        if self.move_line_ids:
            mls_to_update = self.move_line_ids.filtered(
                lambda ml: ml.owner_id != self.owner_id
            )
            if mls_to_update:
                mls_to_update.write({"owner_id": self.owner_id.id})

    
    def create_move_id_for_motor(self):
        # Odoo 19 : le champ stock.move.name n'existe plus comme fields.Char
        # ecrivable, c'est desormais un computed via product_id.display_name.
        # On ne le passe donc PLUS dans move_data sinon ValueError 'Invalid
        # field name in stock.move'.
        # Idem stock.move.lot_id (M2O) a ete remplace par lot_ids (M2M) en
        # Odoo 19 — on adapte aussi.
        for picking in self:
            if picking.is_motor_related:
                if picking.lot_id:
                    move_data = {
                        'product_id': picking.lot_id.motor_model_id.id,
                        'product_uom': picking.lot_id.motor_model_id.uom_id.id,
                        'product_uom_qty': 1.0,
                        'location_id': picking.location_id.id,
                        'location_dest_id': picking.location_dest_id.id,
                        'picking_id': picking.id,
                        'origin': picking.name,
                        # v19.0.31.0.42 : pose company_id explicite depuis
                        # le picking (sinon stock.move hérite de self.env.company
                        # = F-SAS par défaut → crossover avec picking CHKEN
                        # qui raise _check_company).
                        'company_id': picking.company_id.id,
                    }
                    # D-OWNER : propage owner picking → move (restrict_partner_id)
                    # qui force ensuite owner_id sur les move_lines créées.
                    if picking.owner_id:
                        move_data['restrict_partner_id'] = picking.owner_id.id
                    if picking.lot_id:
                        move_data['lot_ids'] = [(6, 0, [picking.lot_id.id])]
                    if self.move_ids:
                        if product_move := self.move_ids.filtered(
                            lambda m: m.product_id == picking.lot_id.motor_model_id
                        ):
                            product_move.write(move_data)
                            return
                        else:
                            self.move_ids.unlink()
                    self.move_ids = [(0, 0, move_data)]
                elif self.move_ids:
                    self.move_ids.unlink()
               

    

    @api.constrains("lot_id", "picking_type_id", "state")
    def _check_motor_required_for_reception(self):
        """Motor required for reception pickings only at validation (state=done).

        CRM/Helpdesk create empty pickings without lot_id — the motor is
        scanned/assigned before the picking is validated.
        """
        for picking in self:
            if picking.state != "done":
                continue
            p_type = picking.picking_type_id
            if not p_type or picking.lot_id:
                continue

            company = picking.company_id or self.env.company
            if not company:
                continue

            if (
                company.engine_picking_type_reception_id
                and p_type.id == company.engine_picking_type_reception_id.id
            ):
                raise ValidationError(
                    _("The Motor field is required to validate a motor reception picking.")
                )

    @api.model
    def create_reception_picking_for_motor(
        self,
        lot_id,
        visual_state=None,
        accessories=None,
        image=None,
        partner_id=None,
        sale_id=None,
    ):
        """Crée un stock.picking de réception pour un moteur.

        Cette méthode remplace complètement engine.reception.dossier.

        IMPORTANT: Le barcode du moteur devient le serial_number du lot.

        :param lot_id: ID du moteur (engine.motor)
        :param visual_state: État visuel du moteur (optionnel)
        :param accessories: Accessoires présents (optionnel)
        :param image: Image du moteur (optionnel)
        :param partner_id: ID du partenaire/client (optionnel)
        :param sale_id: ID du devis (sale.order) à attacher (optionnel)
        :return: stock.picking créé
        """
        motor = self.env["stock.lot"].browse(lot_id)
        if not motor.exists():
            raise UserError(_("Le moteur indiqué n'existe pas."))

        # 1. Récupérer le type de picking "Réception moteurs à réparer"
        company = motor.company_id or self.env.company
        picking_type = company._get_engine_reception_picking_type()
        if not picking_type:
            raise UserError(_("Le type d'opération « Réception moteurs » n'est pas configuré."))

        # 2. Vérifier que le VIN (= lot.name) est saisi.
        # v3.11.18 : on n'utilise plus de barcode interne. lot.name = VIN saisi.
        if not motor.name:
            raise UserError(_("Le VIN du moteur (lot.name) doit être saisi avant de créer la réception."))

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
                pass

        # 3. Créer stock.picking avec lot_id et champs logistiques
        location_dest = company._get_engine_repair_location()
        if not location_dest:
            raise UserError(_("L'emplacement « Moteurs en réparation » n'existe pas pour cette société."))

        picking_vals = {
            "picking_type_id": picking_type.id,
            "location_id": picking_type.default_location_src_id.id,
            "location_dest_id": location_dest.id,
            "lot_id": motor.id,
            "visual_state": visual_state,
            "accessories": accessories,
        }
        if partner_id:
            picking_vals["partner_id"] = partner_id
        elif hasattr(motor, "client_id") and motor.client_id:
            picking_vals["partner_id"] = motor.client_id.id
        if sale_id:
            picking_vals["sale_id"] = sale_id
        # D-OWNER acté 2026-05-06 soir : owner_id sur picking réception
        # moteur. Source de vérité = dossier.owner_id (saisi par le commercial).
        # Fallback partner_id si pas de dossier (cas legacy).
        dossier_owner_id = False
        if sale_id:
            sale = self.env["sale.order"].browse(sale_id)
            if sale.dossier_id and sale.dossier_id.owner_id:
                dossier_owner_id = sale.dossier_id.owner_id.id
        if dossier_owner_id:
            picking_vals["owner_id"] = dossier_owner_id
        elif picking_vals.get("partner_id"):
            picking_vals["owner_id"] = picking_vals["partner_id"]

        picking = self.create(picking_vals)
        if image:
            # L'image de réception doit être stockée en pièce jointe (pas de champ image sur picking)
            datas = image
            if isinstance(datas, bytes):
                datas = base64.b64encode(datas)
            self.env["ir.attachment"].create(
                {
                    "name": _("Motor reception - %s") % (motor.name,),
                    "res_model": "stock.picking",
                    "res_id": picking.id,
                    "type": "binary",
                    "datas": datas,
                    "mimetype": "image/png",
                }
            )

        # 4. Créer stock.move pour le moteur (produit = motor.motor_model_id, tracking='serial')
        if not motor.motor_model_id:
            raise UserError(_("Le modèle moteur n'est pas renseigné pour ce numéro de série."))

        product = motor.motor_model_id
        # S'assurer que le produit a tracking='serial'
        if product.tracking != "serial":
            product.tracking = "serial"

        # 5. v3.11.18 : motor === stock.lot natif. Pas de second lot à créer.
        # Le lot utilisé sur les move.line est directement le motor lui-même.
        # On s'assure que product_id est cohérent.
        lot = motor
        if not lot.product_id:
            lot.product_id = product.id

        # Créer le stock.move avec le lot
        # v19.0.31.0.50 : pose company_id explicite + with_company().
        move_vals = {
            "product_id": product.id,
            "product_uom": product.uom_id.id,
            "product_uom_qty": 1.0,
            "location_id": picking.location_id.id,
            "location_dest_id": picking.location_dest_id.id,
            "picking_id": picking.id,
            "origin": f"Motor reception {motor.name}",
            "company_id": picking.company_id.id,
        }
        move_id = self.env["stock.move"].with_company(picking.company_id).create(move_vals)
        move_line_id = self.env["stock.move.line"].with_company(picking.company_id).create({
            "product_id": product.id,
            "product_uom_id": product.uom_id.id,
            "quantity": 1.0,
            "location_id": picking.location_id.id,
            "location_dest_id": picking.location_dest_id.id,
            "picking_id": picking.id,
            "move_id": move_id.id,
            "lot_id": lot.id,
            "company_id": picking.company_id.id,
        })
        if sale_id:
            picking.write({"sale_id": sale_id})
        return picking

    def action_print_qr_code(self):
        """Ouvre le wizard d'impression QR code du moteur."""
        self.ensure_one()
        if not self.lot_id:
            raise UserError(_("Aucun moteur associé à ce transfert."))
        return self.lot_id.action_print_qr_code()

    
    def action_associate_motor(self):
        """Open the motor reception wizard to associate a motor to this picking."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Associate a Motor'),
            'res_model': 'engine.motor.reception.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_picking_type_id': self.picking_type_id.id,
                'default_motor_model_id': self.motor_model_id and self.motor_model_id.id or None,
                'default_motor_serie_id': self.motor_serie_id and self.motor_serie_id.id or None,
                'default_sale_id': self.sale_id and self.sale_id.id or None,
                'active_picking_id': self.id,
            },
        }

    def action_open_reception_wizard(self):
        """Ouvre le wizard unifié de réception moteur.

        I-002 fix 13.55 (Augustin 2026-05-03) : alignement avec le bouton UI et
        StockPickingType.action_open_reception_wizard (déjà fix 13.25). Ouvre
        désormais `action_engine_unified_reception_wizard`.
        """
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id(
            "octavize_check_engine.action_engine_unified_reception_wizard"
        )
        action["context"] = {
            "default_picking_type_id": self.picking_type_id.id,
            "active_picking_id": self.id,
        }
        return action

    def _engine_open_picking_form(self):
        """v19.0.38.237.0 — ouvre la FICHE (formulaire) du transfert.

        Cible de NAVIGATION du scan moteur (réception / livraison), appelée par
        stock.lot._get_active_operation_action : scanner un VIN amène à l'écran du
        picking, en mode formulaire.

        ⚠ Ex-`action_open_picking_client_action` (stub v38.178 ajouté quand
        stock_barcode était retiré). RENOMMÉ en v38.237 : stock_barcode est revenu
        (v38.231), et garder l'override du nom natif MASQUAIT l'écran de scan natif
        (le bouton « Scanner » d'un transfert + les boutons natifs de l'app Barcode
        retombaient sur le formulaire). On libère donc le nom natif et on garde un
        helper DÉDIÉ à la navigation-formulaire."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.name or _("Transfert"),
            "res_model": "stock.picking",
            "res_id": self.id,
            "view_mode": "form",
            "views": [[False, "form"]],
            "target": "current",
        }

    def action_view_documents(self):
        """Ouvre le folder Documents du dossier moteur lié au picking."""
        self.ensure_one()
        if not self.dossier_id:
            return False
        return self.dossier_id.action_view_documents()

    def _get_motor_for_reception_report(self):
        """v3.0 : helper QWeb pour le rapport Fiche Réception bindé sur
        stock.picking. Retourne le moteur lié au picking (lot_id direct,
        ou via lot des move_lines, ou via dossier_id).
        Utilisé par engine_motor_reception_report_picking_template.
        """
        self.ensure_one()
        if self.lot_id:
            return self.lot_id
        # Lookup via lot serial du picking
        for ml in self.move_line_ids:
            if ml.lot_id:
                motor = self.env["stock.lot"].search([
                    ("lot_id", "=", ml.lot_id.id),
                ], limit=1)
                if motor:
                    return motor
        # Fallback via dossier
        if self.dossier_id and self.dossier_id.lot_id:
            return self.dossier_id.lot_id
        return self.env["stock.lot"]

    def _resolve_type_of(self):
        """Resolve the type_OF for this picking from available sources."""
        self.ensure_one()
        if self.type_OF:
            return self.type_OF
        if self.sale_id and self.sale_id.type_OF:
            return self.sale_id.type_OF
        if self.dossier_id and self.dossier_id.type_OF:
            return self.dossier_id.type_OF
        return False

    def _es_assign_motor_from_stock(self):
        """For an ES delivery picking with no motor/lot yet, find a reconditioned
        motor of the requested model in the reconditioned stock location and
        assign it to the picking and its move lines.
        """
        self.ensure_one()
        if self.lot_id:
            return
        company = self.company_id or self.env.company
        reconditioned_location = company._get_engine_reconditioned_location()
        if not reconditioned_location:
            raise UserError(_("Reconditioned motors location not configured."))

        move = self.move_ids[:1]
        if not move:
            raise UserError(_("Aucune ligne sur ce transfert de livraison."))
        product = move.product_id

        quant = self.env["stock.quant"].search(
            [
                ("product_id", "=", product.id),
                ("location_id", "=", reconditioned_location.id),
                ("quantity", ">", 0),
                ("lot_id", "!=", False),
            ],
            limit=1,
        )
        if not quant:
            raise UserError(_(
                "No reconditioned %s available in stock to deliver."
            ) % product.display_name)

        # v19.0.38.265.0 — quant.lot_id EST le stock.lot ; l'ancien search
        # [("lot_id","=",...)] visait un champ inexistant sur stock.lot →
        # ValueError au moment de la livraison ES (bug latent jamais exécuté).
        motor = quant.lot_id
        self.write({
            "location_id": reconditioned_location.id,
            "lot_id": motor.id if motor else False,
        })
        for mv in self.move_ids:
            mv.write({"location_id": reconditioned_location.id})
            if mv.move_line_ids:
                mv.move_line_ids.write({
                    "lot_id": quant.lot_id.id,
                    "location_id": reconditioned_location.id,
                })
            else:
                # v19.0.31.0.50 : pose company_id explicite + with_company().
                self.env["stock.move.line"].with_company(self.company_id).create({
                    "move_id": mv.id,
                    "picking_id": self.id,
                    "product_id": mv.product_id.id,
                    "product_uom_id": mv.product_uom.id,
                    "quantity": mv.product_uom_qty,
                    "lot_id": quant.lot_id.id,
                    "location_id": reconditioned_location.id,
                    "location_dest_id": mv.location_dest_id.id,
                    "company_id": self.company_id.id,
                })

    def button_validate(self):
        # v19.0.33.0.0 — DROP guard "is_engine_inter_wo system" : plus de
        # pickings inter-WO pré-créés en v33. Les pickings inline sont créés
        # à la volée au button_start/finish du WO et validés dans la foulée.
        # Le field is_engine_inter_wo reste en compat (default False) pour
        # ne pas casser les anciennes vues qui le référencent.
        self = self.filtered(lambda p: p.state != 'done')
        # v19.0.38.247.0 (Augustin) — appro zone : pas de validation aveugle.
        # v19.0.38.252.0 (Augustin, live) — le blocage DUR « tout ou rien » est
        # remplacé : le magasinier SAISIT (coche) les quantités qu'il met
        # réellement sur le chariot → la validation partielle passe par le
        # RELIQUAT NATIF (wizard backorder : le manquant reste à traiter plus
        # tard). On ne bloque plus que le cas « rien n'est saisi » avec un
        # message qui explique le geste. La rectif reste protégée par son
        # propre gate kit-complet-en-zone (B8) : un reliquat ne la démarre pas.
        for picking in self:
            if not picking.engine_is_zone_supply:
                continue
            missing = picking.move_ids.filtered(
                lambda m: m.state not in ("assigned", "done", "cancel")
            )
            if not missing:
                continue
            picked_any = any(
                ml.picked and ml.quantity > 0 for ml in picking.move_line_ids
            )
            if picked_any:
                continue  # partiel assumé → le natif proposera le reliquat
            noms = ", ".join(missing.mapped("product_id.display_name")[:8])
            raise UserError(_(
                "Transfert d'appro « %(zone)s » : il manque des pièces du kit.\n\n"
                "Pièces manquantes : %(p)s\n\n"
                "Remplissez (cochez) les quantités que vous avez réellement "
                "mises sur le chariot. Pour les pièces manquantes (en attente "
                "d'achat fournisseur) : validez ce transfert plus tard d'une "
                "traite, OU validez maintenant ce que vous avez et choisissez "
                "« Créer un reliquat » pour traiter le reste plus tard.",
                zone=picking.location_dest_id.display_name, p=noms,
            ))
        # Auto-create a move for the motor model (tracked by its lot) when the
        # picking carries a lot_id but has no moves yet.
        for picking in self:
            if (
                picking.lot_id
                and not picking.move_ids
                and picking.lot_id.motor_model_id
            ):
                motor = picking.lot_id
                # v19.0.31.0.50 : pose company_id explicite + with_company().
                self.env["stock.move"].with_company(picking.company_id).create({
                    "product_id": motor.motor_model_id.id,
                    "product_uom_qty": 1.0,
                    "product_uom": motor.motor_model_id.uom_id.id,
                    "picking_id": picking.id,
                    "location_id": picking.location_id.id,
                    "location_dest_id": picking.location_dest_id.id,
                    # v3.11.68 : motor IS un stock.lot natif post-fusion v3.11.18.
                    "lot_ids": [(6, 0, motor.ids)],
                    "company_id": picking.company_id.id,
                })
        matching_receptions = self.env["stock.picking"]
        # ES delivery: assign motor/lot from reconditioned stock if missing
        for picking in self:
            if (
                picking.picking_type_code == "outgoing"
                and picking._resolve_type_of() == "ES"
                and not picking.lot_id
            ):
                picking._es_assign_motor_from_stock()
        for picking in self:
            if picking.is_motor_reception:
                lot = picking.lot_id
                has_motor_photo = bool(lot and (
                    lot.reception_photo or lot.reception_photo_2 or lot.reception_photo_3
                ))
                if not (picking.message_attachment_count or has_motor_photo):
                    raise UserError(_("Merci de joindre la photo prise lors de la réception du moteur."))
                if not picking.visual_state:
                    raise UserError(_("Merci de saisir l'état visuel du moteur."))
                if not picking.accessories:
                    raise UserError(_("Merci de saisir les accessoires reçus avec le moteur."))
                if picking.lot_id:
                    # Auto-fill motor.sale_id depuis le SO du dossier (ou
                    # picking.sale_id directement). Sinon le wizard de
                    # validation Pre-OF echoue plus tard avec "No quotation
                    # linked to motor X. Cannot add diagnostic lines."
                    if not picking.lot_id.sale_id:
                        sale = picking.sale_id or (
                            picking.dossier_id.sale_order_ids[:1]
                            if picking.dossier_id else False
                        )
                        if sale:
                            picking.lot_id.sale_id = sale.id
                    picking._create_pre_of_after_reception()
                    if picking.dossier_id and not picking.dossier_id.lot_id:
                        picking.dossier_id.lot_id = picking.lot_id
                # Auto-fill date_reception sur le dossier au moment ou le
                # picking de reception est valide. Si le dossier en avait deja
                # une (saisie manuellement), on respecte la valeur existante.
                if picking.dossier_id and not picking.dossier_id.date_reception:
                    picking.dossier_id.date_reception = fields.Datetime.now()
                # v3.11.86 (2026-05-09) : transition automatique de state.
                # À la validation du picking de réception, le dossier passe
                # de 'prise_en_charge' (Réception en attente) ou
                # 'acompte_paye' (Acompte payé, si on saute la phase
                # prise_en_charge) à 'reception_faite' (Réception).
                if (
                    picking.dossier_id
                    and picking.dossier_id.state in (
                        "acompte_paye", "prise_en_charge",
                    )
                ):
                    picking.dossier_id.state = "reception_faite"
                # v3.11.99 (2026-05-10) : la création des MO + RO se fait
                # désormais dans `_ensure_diagnostic_production` (avant
                # réception physique). Ici on PROPAGE le lot moteur + le
                # variant (motor_model_id) sur les records existants.
                # v3.12.4 (2026-05-10) : push aussi motor_model_id sur le
                # dossier + product_id sur les MOs (les MOs ont été créées
                # avec une variante par défaut, on aligne sur le vrai
                # variant du lot reçu).
                if picking.dossier_id and picking.lot_id:
                    motor_lot = picking.lot_id
                    motor_variant = motor_lot.product_id
                    dossier = picking.dossier_id
                    # Push motor_model_id sur le dossier si pas saisi (ou
                    # différent du lot reçu — confiance au lot scanné).
                    if motor_variant and dossier.motor_model_id != motor_variant:
                        dossier.with_context(
                            _skip_dossier_dates_back_propagation=True,
                        ).write({"motor_model_id": motor_variant.id})
                    # v19.0.38.24.0 (drop mrp) — propage le lot moteur (VIN) +
                    # variant sur l'OF refurbish du dossier. L'OF a été créé +
                    # confirmé par _ensure_refurbish_order (planif réception)
                    # SANS lot (dossier.lot_id est posé juste après). L'OF porte
                    # lot_id (M2O) + refurbished_product_id ; lot_producing_ids /
                    # engine_rectif_lot_id (mrp) supprimés — la rectif retrouve
                    # ses lots via repair_lot_ids dispatché au CQ valorisation.
                    # v19.0.38.256.0 — carriers seulement : si des sous-OF
                    # rectif existaient (re-réception), on écraserait leur
                    # refurbished_product_id (culasse/bloc) par le moteur.
                    active_ofs = dossier.sudo()._engine_carrier_ofs().filtered(
                        lambda p: p.state not in ("done", "cancel")
                    )
                    for of in active_ofs:
                        of_vals = {}
                        if of.lot_id != motor_lot:
                            of_vals["lot_id"] = motor_lot.id
                        if motor_variant and of.refurbished_product_id != motor_variant:
                            of_vals["refurbished_product_id"] = motor_variant.id
                        if of_vals:
                            of.write(of_vals)
                        # Réception physique : variant + lot connus. (Ré)résout
                        # chariot/owner/lot + BOM + routing si l'OF a été créé à
                        # la planif réception (avant le variant exact). Si la
                        # variante réelle n'a pas de recette, _engine_resolve_*
                        # PURGE la BOM périmée devinée → OF sans opération.
                        # v19.0.38.93.0.
                        of._engine_resolve_from_dossier()
                        of._engine_resolve_bom_and_operations()
                        # v19.0.38.93.0 (Augustin) — la réception N'EST PLUS bloquée
                        # sans nomenclature : le moteur est physiquement là, on le
                        # trace toujours. C'est le DÉMONTAGE qui est bloqué tant que
                        # la BOM de la variante n'existe pas (gate
                        # engine.refurbish.operation._engine_start_blocking_reason).
                        # Sans BOM l'OF n'a aucune opération (donc aucun WO Démontage
                        # démarrable) ; il les récupère dès que la BOM est créée
                        # (trigger engine.bom.create → _engine_attach_pending_orders).
                        if of.state == "draft":
                            of.action_confirm()
                    _logger.info(
                        "v19.0.38.24.0 : lot moteur %s + variant %s propagés sur "
                        "%s OF refurbish du dossier %s.",
                        motor_lot.name,
                        motor_variant.display_name if motor_variant else "?",
                        len(active_ofs), dossier.name,
                    )
                # v3.12.34 (2026-05-10) : DROP _propagate_planned_dates legacy.
                # v19.0.38.173.0 (Augustin 2026-06-09) — DROP _notify_review_timeline :
                # la planification de la timeline atelier ne se déclenche plus à la
                # réception physique mais à l'accord client (action_validate_pre_of),
                # pour les flux diagnostic. Plus d'activité « timeline atelier » ni
                # de bouton « Revoir la timeline » avant le Go.
                if picking._resolve_type_of() == "MATCHING":
                    matching_receptions |= picking
        result = super().button_validate()

        # v19.0.38.249.0 (Augustin) — appro zone : OWNER = CLIENT à la fourniture.
        # Une pièce neuve sortie du magasin (owner CHKEN / aucun) déposée dans la
        # zone d'un OF client devient propriété du client, exactement comme les
        # cores du moteur. Sinon elle reste INVISIBLE pour toute la couche kit
        # (qty_on_chariot / gate de démarrage / consommation au réassemblage), qui
        # est scopée owner=client — ex. le Variocam neuf affiché « 0 disponible »
        # bien que physiquement en zone. Odoo conserve l'owner à travers un move
        # interne ; on re-stampe donc à la validation par un rééquilibrage natif du
        # quant destination (même emplacement + même qté, seul l'owner change →
        # neutre en stock). Les cores, déjà owner=client, sont ignorés (no-op).
        Quant = self.env["stock.quant"].sudo()
        for picking in self.filtered(
            lambda p: p.engine_is_zone_supply and p.state == "done"
        ):
            for move in picking.move_ids.filtered(lambda m: m.state == "done"):
                order = move.engine_refurbish_order_id
                client = order.owner_id if order else False
                if not client:
                    continue
                for ml in move.move_line_ids:
                    if ml.quantity <= 0 or ml.owner_id == client:
                        continue
                    dest = ml.location_dest_id
                    if dest.usage != "internal":
                        continue
                    Quant._update_available_quantity(
                        ml.product_id, dest, -ml.quantity,
                        lot_id=ml.lot_id or None,
                        package_id=ml.result_package_id or None,
                        owner_id=ml.owner_id or None,
                    )
                    Quant._update_available_quantity(
                        ml.product_id, dest, ml.quantity,
                        lot_id=ml.lot_id or None,
                        package_id=ml.result_package_id or None,
                        owner_id=client,
                    )

        # v19.0.38.258.0 — resynchronise le label pending/ready des opérations
        # du dossier après TOUTE validation de transfert (gate présence-en-zone).
        # Le RPC dashboard magasin_validate_transfer le faisait déjà, mais PAS la
        # validation depuis le formulaire picking natif — où mène pourtant le
        # bouton « Ouvrir » de la carte magasin → la rectif restait étiquetée
        # « pending », invisible de la file du rectifieur malgré la zone fournie
        # (vécu E2E nuit 2026-06-10, dossier 0267). Placé APRÈS le re-stamp
        # owner ci-dessus (le gate kit est scopé owner client).
        for picking in self:
            if picking.state != "done":
                continue
            if picking.dossier_id:
                picking.dossier_id.refurbish_order_ids.operation_ids\
                    ._engine_refresh_ready_states()
            else:
                # v19.0.38.263.0 — FAB MAGASIN : pas de dossier sur le picking
                # de fourniture (OF magasin_batch sans dossier client) → resync
                # via les OF référencés par les moves (vécu E2E nuit : les 4
                # rectifs magasin restaient « pending » zone pourtant fournie).
                orders = picking.move_ids.engine_refurbish_order_id
                if orders:
                    orders.operation_ids._engine_refresh_ready_states()

        # v19.0.33.0.0 — DROP cascade inter-WO. Les pickings inline créés
        # au button_start/finish d'un WO sont validés directement dans le
        # helper _engine_create_inline_picking du WO (pas de cascade
        # post-validation).

        # v19.0.33.0.61 (B7) — Livraison ES : à validation du picking
        # outgoing, propager le lot moteur livré sur dossier_id.lot_id
        # et libérer la réservation (lot.reserved_sale_order_id +
        # reservation_expiry_date). Le dossier reprend le VIN du moteur
        # livré (≠ VIN du moteur cassé client, qui restera traçable via
        # la SO d'origine).
        for picking in self:
            if (
                picking.state != "done"
                or picking.picking_type_id.code != "outgoing"
                or picking._resolve_type_of() != "ES"
                or not picking.dossier_id
            ):
                continue
            delivered_lots = picking.move_line_ids.mapped("lot_id").filtered(
                lambda l: l.motor_model_id or "reserved_sale_order_id" in l._fields
            )
            if not delivered_lots:
                continue
            motor_lot = delivered_lots[:1]
            dossier = picking.dossier_id
            if dossier.lot_id != motor_lot:
                dossier.with_context(
                    _skip_dossier_dates_back_propagation=True,
                ).write({"lot_id": motor_lot.id})
                _logger.info(
                    "[v33.0.61 B7] Dossier ES %s : lot_id = %s "
                    "(moteur stock livré).",
                    dossier.name or dossier.ref, motor_lot.name,
                )
            # Clear réservation.
            if (
                "reserved_sale_order_id" in motor_lot._fields
                and motor_lot.reserved_sale_order_id
            ):
                old_so = motor_lot.reserved_sale_order_id
                motor_lot.write({
                    "reserved_sale_order_id": False,
                    "reservation_expiry_date": False,
                })
                motor_lot.message_post(
                    body=_(
                        "Réservation libérée (livraison %(p)s confirmée "
                        "pour devis %(so)s).",
                    ) % {"p": picking.name, "so": old_so.name},
                    subtype_xmlid="mail.mt_note",
                )

        # v3.11.77 (2026-05-09) : auto-print fiche réception moteur si flag
        # `auto_print_motor_reception_report` activé sur le picking_type.
        # Pattern Odoo natif (cf auto_print_lot_labels). Le PDF généré est
        # attaché au stock.lot, et le hook ir.attachment.create v3.8 le
        # rattache au folder Documents du dossier moteur.
        for picking in self:
            ptype = picking.picking_type_id
            if (ptype.code == "incoming"
                    and ptype.auto_print_motor_reception_report
                    and picking.lot_id):
                try:
                    picking.lot_id._ensure_reception_document(
                        dossier=picking.dossier_id or None,
                    )
                except Exception as e:
                    _logger.warning(
                        "v3.11.77 : auto-print fiche réception échoué "
                        "pour picking %s : %s", picking.name, e,
                    )

        # MATCHING: no delivery picking should exist at reception validation.
        # The delivery is created at MO end via the refurbished motor delivery
        # procurement rule (see MrpProduction.action_finalize_production).
        # Cancel any stray outgoing picking linked to the SO (defensive guard
        # in case a stock rule created one).
        for picking in matching_receptions:
            if not picking.sale_id:
                continue
            stray_deliveries = self.env["stock.picking"].search([
                ("sale_id", "=", picking.sale_id.id),
                ("picking_type_id.code", "=", "outgoing"),
                ("state", "not in", ("done", "cancel")),
            ])
            if stray_deliveries:
                stray_deliveries.action_cancel()
                _logger.info(
                    "MATCHING reception %s: cancelled %d stray delivery "
                    "picking(s) for SO %s; delivery will be created at MO end.",
                    picking.name,
                    len(stray_deliveries),
                    picking.sale_id.name,
                )

        # v3.11.17 (2026-05-09) : delivery validated → dossier.state = 'livre'.
        # Drop écriture motor.statut_metier_id (champ supprimé). Le bloc
        # suivant ("Delivery validated -> avance le state du dossier vers 'livre'")
        # gère déjà la transition state du dossier ; on log juste un history entry.
        for picking in self:
            if (
                picking.picking_type_code == "outgoing"
                and picking.lot_id
                and picking.state == "done"
            ):
                motor = picking.lot_id
                dossier = motor.dossier_ids.filtered(
                    lambda d: d.state not in ("archive",)
                )[:1]
                if dossier and dossier.state != "livre":
                    old_state = dossier.state
                    motor._create_state_history_entry(
                        old_state=old_state,
                        new_state="livre",
                        barcode_scanned=motor.name,
                    )

        # Delivery validated -> avance le state du dossier vers 'livre'
        # + auto-fill date_delivery (si pas deja saisie manuellement)
        for picking in self:
            if (
                picking.picking_type_code == "outgoing"
                and picking.state == "done"
                and picking.dossier_id
            ):
                if picking.dossier_id.state not in ("livre", "archive", "refuse"):
                    picking.dossier_id.state = "livre"
                if not picking.dossier_id.date_delivery:
                    picking.dossier_id.date_delivery = fields.Datetime.now()

        # Lot 5 (14.71) : transfert ownership Flat -> client a la livraison ES.
        # Le moteur reconditionne ES est en stock Flat (owner=Flat depuis sa
        # production). A la livraison, ownership transfere au client (vente).
        for picking in self:
            if (
                picking.picking_type_code == "outgoing"
                and picking.state == "done"
                and picking._resolve_type_of() == "ES"
                and picking.dossier_id
                and picking.dossier_id.partner_id
            ):
                client = picking.dossier_id.partner_id
                target_lots = picking.move_line_ids.mapped("lot_id")
                if target_lots:
                    quants = self.env["stock.quant"].sudo().search([
                        ("lot_id", "in", target_lots.ids),
                        ("location_id.usage", "=", "customer"),
                    ])
                    quants.filtered(lambda q: q.owner_id != client).sudo().write(
                        {"owner_id": client.id}
                    )

        return result

    # v19.0.33.0.57 — drop `_engine_cascade_to_next_inter_wo_picking()`
    # (méthode déjà documentée morte dans Plan dev/REFACTOR_v33_REPORT.md
    # Phase 8c — jamais appelée depuis v33.0.0, dépendait de
    # `wo.engine_inter_wo_picking_id` fake compat toujours False).

    def _create_pre_of_after_reception(self):
        """Crée l'OF de reconditionnement après validation de la réception.

        v19.0.38.37.0 (drop mrp) — délègue à engine.dossier._ensure_refurbish_order
        (idempotent : crée + confirme l'OF engine.refurbish.order, instancie les
        opérations depuis engine.bom). L'ancien bloc legacy (pré-OF de fabrication
        + groupe de production) a été supprimé (Phase A).
        """
        self.ensure_one()
        if self.dossier_id and not self.dossier_id.refurbish_order_ids:
            self.dossier_id.sudo()._ensure_refurbish_order()
        return
