# -*- coding: utf-8 -*-
# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class SaleOrder(models.Model):
    _inherit = "sale.order"

    dossier_id = fields.Many2one(
        "engine.dossier",
        string="Dossier Atelier",
        index=True,
        ondelete="restrict",
        copy=False,
        tracking=True,
    )

    type_OF = fields.Selection(
        selection=[
            ("MATCHING", "Matching"),
            ("ES", "Échange Standard"),
            ("GARANTIE", "Garantie"),
            ("USINAGE", "Usinage"),
        ],
        string="Type d'OF",
        help="Type de dossier moteur lié à ce devis.",
    )
    motor_serie_id = fields.Many2one("product.template", string="Engine Series")
    motor_model_id = fields.Many2one(
        "product.product",
        string="Engine Model",
        help="Modèle (variante) de moteur concerné par ce devis.",
        domain=lambda self: self._get_motor_model_domain(),
    )
    lot_id = fields.Many2one("stock.lot", string="Motor")
    motor_category_id = fields.Many2one('product.category',compute='_compute_motor_category')

    motor_model_domain = fields.Char(compute="_get_motor_model_domain")
    product_line_domain = fields.Char(compute="_get_product_line_domain")
    has_paid_downpayment = fields.Boolean(
        string="Has Paid Down Payment Invoice",
        compute="_compute_has_paid_downpayment",
        store=True,
    )
    # v19.0.38.109.0 — pre_of_id CALCULÉ depuis l'OF du dossier. Avant : M2o posé
    # par l'ère mrp (mort au drop) → toujours vide → boutons Go/No-Go de la
    # commande jamais affichés. On le dérive de l'OF de reconditionnement actif
    # du dossier pour réactiver les boutons sur la commande (symétrie dossier).
    pre_of_id = fields.Many2one(
        "engine.refurbish.order",
        string="OF diagnostic",
        compute="_compute_pre_of_id",
        store=True,
    )

    @api.depends(
        "dossier_id",
        "dossier_id.refurbish_order_ids",
        "dossier_id.refurbish_order_ids.state",
    )
    def _compute_pre_of_id(self):
        for order in self:
            ofs = order.dossier_id.refurbish_order_ids if order.dossier_id else False
            if not ofs:
                order.pre_of_id = False
                continue
            active = ofs.filtered(lambda o: o.state not in ("cancel", "refused"))
            order.pre_of_id = (active[:1] or ofs[:1]).id

    pre_of_state = fields.Selection(
        related="pre_of_id.state",
    )
    # v3.11.17 (2026-05-09) : remplace related code_statut_metier par
    # related dossier_id.state (drop statut_metier).
    pre_of_dossier_state = fields.Selection(
        related="pre_of_id.dossier_id.state",
        string="État dossier OF diagnostic",
    )

    # v19.0.33.0.58 (B0) — Alerte stock moteur recond + réservation lot
    # pour les devis ES. Calculé sans store car dépend du contexte stock
    # courant (autres devis, expiry).
    engine_motor_stock_alert = fields.Char(
        compute="_compute_engine_motor_stock_alert",
        string="Alerte stock moteur",
        help="Message d'alerte affiché sur un devis ES quand le moteur "
             "demandé est absent du stock ou déjà réservé par un autre devis.",
    )
    engine_motor_stock_alert_level = fields.Selection(
        selection=[
            ("ok", "OK — moteur disponible"),
            ("warning", "Attention — moteur réservé"),
            ("danger", "Bloquant — aucun moteur en stock"),
        ],
        compute="_compute_engine_motor_stock_alert",
        string="Niveau d'alerte",
    )
    engine_reserved_lot_ids = fields.Many2many(
        "stock.lot",
        "sale_order_reserved_motor_lot_rel",
        "sale_order_id", "lot_id",
        string="Moteurs réservés par ce devis",
        compute="_compute_engine_reserved_lot_ids",
        help="Moteurs reconditionnés du stock verrouillés pour ce devis "
             "(à la confirmation d'un devis ES).",
    )

    # v19.0.33.0.104 (Augustin 2026-05-25) — bouton "Lancer fabrication
    # urgente" déplacé du dossier vers le devis. Conditions cumulatives :
    # - type_OF = ES
    # - state = sale (devis confirmé)
    # - engine_motor_stock_alert_level = danger (= aucun moteur dispo)
    # - toutes les pièces de la BOM moteur dispo en stock dans un statut
    #   éligible (lot.repair_state in to_keep/to_repair/none ou pas de lot)
    engine_show_emergency_mo_button = fields.Boolean(
        compute="_compute_engine_show_emergency_mo_button",
        string="Afficher bouton 'Fab urgente'",
    )

    def _compute_engine_reserved_lot_ids(self):
        Lot = self.env["stock.lot"]
        for order in self:
            order.engine_reserved_lot_ids = Lot.search(
                [("reserved_sale_order_id", "=", order.id)]
            ) if "reserved_sale_order_id" in Lot._fields else Lot

    @api.depends(
        "type_OF", "state",
        "order_line.product_id",
        "order_line.product_id.categ_id",
        "validity_date",
        "dossier_id.type_OF",
    )
    def _compute_engine_motor_stock_alert(self):
        """v19.0.33.0.58 (B0) — Calcule l'alerte stock pour les devis ES.

        Règles :
        - Devis MATCHING / GARANTIE / USINAGE : pas d'alerte (le moteur
          n'est PAS pris du stock recond, c'est celui du client).
        - Devis ES sans ligne moteur recond : pas d'alerte.
        - Devis ES avec ligne moteur recond :
          - Compte les lots dispo (engine_location_repaired_ids + non
            réservé OU réservé par cette SO OU réservation expirée).
          - Si lots dispo >= 1 : OK.
          - Si lots dispo == 0 mais total existants > 0 (tous réservés) :
            warning + nom des SO qui les bloquent.
          - Si 0 lot existant pour ce product : danger.
        """
        Lot = self.env["stock.lot"]
        Quant = self.env["stock.quant"]
        today = fields.Date.context_today(self)
        for order in self:
            if order.type_OF != "ES" or (
                order.dossier_id and order.dossier_id.type_OF == "MATCHING"
            ):
                order.engine_motor_stock_alert = False
                order.engine_motor_stock_alert_level = "ok"
                continue
            motor_lines = order.order_line.filtered(
                lambda l: l.product_id and l.product_id.is_engine_recondit
            ) if "is_engine_recondit" in self.env["product.product"]._fields else order.order_line.filtered(
                lambda l: l.product_id and l.product_id.categ_id.id == (
                    self.env.ref("octavize_check_engine.category_engine_motor",
                                 raise_if_not_found=False).id
                    if self.env.ref("octavize_check_engine.category_engine_motor",
                                    raise_if_not_found=False) else 0
                )
            )
            if not motor_lines:
                order.engine_motor_stock_alert = False
                order.engine_motor_stock_alert_level = "ok"
                continue
            company = order.company_id or self.env.company
            # v19.0.33.0.103 (Augustin 2026-05-25) — BUG fix : on cherchait
            # le moteur recond dans engine_location_repaired_ids (étagères
            # magasin PIÈCES : Culasse rectifiée, Bloc rectifié, etc.). On
            # ne trouvait jamais de moteur entier. Le bon field est
            # engine_location_ready_to_deliver_id (= "Stock moteurs
            # reconditionnés" id=110), où vivent les moteurs entiers
            # prêts à vendre pour ES.
            stock_loc = (
                company.engine_location_ready_to_deliver_id
                if "engine_location_ready_to_deliver_id" in company._fields
                else False
            )
            stock_loc_ids = [stock_loc.id] if stock_loc else []
            problems = []
            level = "ok"
            for line in motor_lines:
                product = line.product_id
                quants = Quant.search([
                    ("product_id", "=", product.id),
                    ("location_id", "in", stock_loc_ids),
                    ("quantity", ">", 0),
                ])
                if not quants:
                    problems.append(_(
                        "%(p)s : aucun moteur en stock recond (pool magasin)."
                    ) % {"p": product.display_name})
                    level = "danger"
                    continue
                # Lots correspondants
                lot_ids = quants.mapped("lot_id").ids
                available_lots = Lot.search([
                    ("id", "in", lot_ids),
                    "|", ("reserved_sale_order_id", "=", False),
                    "|", ("reserved_sale_order_id", "=", order.id),
                    "&", ("reservation_expiry_date", "!=", False),
                    ("reservation_expiry_date", "<", today),
                ])
                if not available_lots:
                    # Tous réservés
                    reservers = Lot.search([
                        ("id", "in", lot_ids),
                        ("reserved_sale_order_id", "!=", False),
                        ("reserved_sale_order_id", "!=", order.id),
                    ]).mapped("reserved_sale_order_id")
                    so_names = ", ".join(reservers.mapped("name")) or "?"
                    problems.append(_(
                        "%(p)s : moteur(s) en stock mais tous réservés "
                        "par : %(so)s."
                    ) % {"p": product.display_name, "so": so_names})
                    if level != "danger":
                        level = "warning"
            order.engine_motor_stock_alert_level = level
            order.engine_motor_stock_alert = "\n".join(problems) if problems else False

    @api.depends(
        "type_OF", "state", "engine_motor_stock_alert_level",
        "dossier_id", "dossier_id.motor_serie_id",
    )
    def _compute_engine_show_emergency_mo_button(self):
        """v19.0.33.0.104 (Augustin 2026-05-25) — Bouton 'Lancer fab
        urgente' visible UNIQUEMENT si toutes les conditions cumulées :
        - type_OF = ES
        - state = sale (devis confirmé)
        - engine_motor_stock_alert_level = danger
        - Toutes les pièces de la BOM moteur dispo en stock (statut éligible)

        Statut éligible d'une pièce = lot.repair_state IN
        (False, 'none', 'to_keep', 'to_repair') OU pas de lot du tout.
        Statuts EXCLUS : 'repaired' (déjà utilisée), 'replaced' (scrap).
        Compte les quants quelle que soit la location (CHKEN entier).
        """
        Quant = self.env["stock.quant"]
        for order in self:
            if not (
                order.type_OF == "ES"
                and order.state == "sale"
                and order.engine_motor_stock_alert_level == "danger"
            ):
                order.engine_show_emergency_mo_button = False
                continue
            dossier = order.dossier_id
            if not dossier or not dossier.motor_serie_id:
                order.engine_show_emergency_mo_button = False
                continue
            bom = self.env["engine.bom"]._get_motor_root_bom(
                dossier.motor_serie_id,
            )
            if not bom:
                order.engine_show_emergency_mo_button = False
                continue
            product = (
                dossier.motor_model_id
                or dossier.motor_serie_id.product_variant_ids[:1]
            )
            if not product:
                order.engine_show_emergency_mo_button = False
                continue
            # Explode la BOM phantom cascade pour obtenir la liste à plat
            # des composants finaux et leurs qty requises.
            try:
                _boms_done, lines_done = bom.explode(product, 1.0)
            except Exception:  # noqa: BLE001
                order.engine_show_emergency_mo_button = False
                continue
            all_available = True
            for bom_line, line_data in lines_done:
                comp_product = bom_line.product_id
                qty_required = line_data.get("qty", bom_line.product_qty)
                quants = Quant.search([
                    ("product_id", "=", comp_product.id),
                    ("company_id", "=", (order.company_id or self.env.company).id),
                    ("quantity", ">", 0),
                    "|",
                    ("lot_id", "=", False),
                    ("lot_id.repair_state", "in",
                     (False, "none", "to_keep", "to_repair")),
                ])
                qty_dispo = sum(quants.mapped("quantity"))
                if qty_dispo < qty_required:
                    all_available = False
                    break
            order.engine_show_emergency_mo_button = all_available

    def action_launch_emergency_mo(self):
        """v19.0.33.0.104 — Wrapper qui appelle le bouton du dossier.
        Le bouton est exposé sur le devis (sale.order) mais la logique
        de création MO Fabrication urgente reste sur engine.dossier.
        """
        self.ensure_one()
        if not self.dossier_id:
            raise UserError(_(
                "Ce devis n'est pas lié à un dossier — impossible de "
                "lancer une fabrication urgente.",
            ))
        return self.dossier_id.action_launch_emergency_mo()

    @api.depends('name')
    def _compute_motor_category(self):
        for rec in self:
            rec.motor_category_id = self.env.ref('octavize_check_engine.category_engine_motor',raise_if_not_found=False)

    @api.depends("motor_model_domain", "type_OF")
    def _get_product_line_domain(self):
        services_category = self.env.ref(
            "octavize_check_engine.category_engine_services",
            raise_if_not_found=False,
        )
        for record in self:
            if record.type_OF == "ES":
                # Pour un échange standard, on reste sur le domaine des modèles de moteurs.
                record.product_line_domain = record.motor_model_domain
            elif record.type_OF in ("MATCHING","USINAGE"):
                # Moteur client : composants moteur OU services moteur.
                if services_category:
                    domain = [
                        "|",
                        ("is_engine_component", "=", True),
                        ("categ_id", "=", services_category.id),
                    ]
                else:
                    # Fallback : au minimum les composants moteur.
                    domain = [("is_engine_component", "=", True)]
                record.product_line_domain = str(domain)
            elif record.type_OF == "GARANTIE":
                # Garantie & usinage : uniquement les services moteur.
                if services_category:
                    domain = [("categ_id", "=", services_category.id)]
                else:
                    # Fallback raisonnable : tous les produits de type service.
                    domain = [("type", "=", "service")]
                record.product_line_domain = str(domain)
            else:
                # Par défaut, on conserve le comportement de base (modèles moteurs).
                record.product_line_domain = []

    @api.depends("motor_serie_id","motor_model_id")
    def _get_motor_model_domain(self):
        """Domain dynamique : si motor_serie_id est défini, filtrer par product_tmpl_id."""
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
        """Réinitialiser motor_model_id si incompatible avec la nouvelle série."""
        if (
            self.motor_model_id
            and self.motor_serie_id
            and self.motor_model_id.product_tmpl_id != self.motor_serie_id
        ):
            self.motor_model_id = False

    @api.depends('invoice_ids', 'invoice_ids.state', 'invoice_ids.line_ids.sale_line_ids.is_downpayment')
    def _compute_has_paid_downpayment(self):
        """Calcule si le devis a une facture d'acompte confirmée (posted)."""
        for order in self:
            downpayment_invoices = order.invoice_ids.filtered(
                lambda inv: inv._is_downpayment() and inv.state == 'posted'
            )
            order.has_paid_downpayment = bool(downpayment_invoices)

    

    def action_validate_pre_of(self):
        """Proxy to validate the Pre-OF from the sale order."""
        self.ensure_one()
        if not self.pre_of_id:
            raise UserError(_("Aucun Pré-OF actif lié à ce devis."))
        return self.pre_of_id.action_validate_pre_of()

    def action_reject_pre_of(self):
        """Proxy to reject the Pre-OF from the sale order."""
        self.ensure_one()
        if not self.pre_of_id:
            raise UserError(_("Aucun Pré-OF actif lié à ce devis."))
        return self.pre_of_id.action_reject_pre_of()

    def action_view_delivery(self):
        """Show only outgoing pickings (deliveries), not internal/diagnostic
        motor pickings linked to the same SO."""
        outgoing = self.picking_ids.filtered(
            lambda p: p.picking_type_id.code == "outgoing"
        )
        return self._get_action_view_picking(outgoing)

    @api.depends("picking_ids.picking_type_id.code")
    def _compute_picking_ids(self):
        super()._compute_picking_ids()
        for order in self:
            order.delivery_count = len(order.picking_ids.filtered(
                lambda p: p.picking_type_id.code == "outgoing"
            ))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for record in records:
            if record.dossier_id and record.dossier_id.state == "accueil":
                record.dossier_id.state = "devis"
        return records

    def _action_confirm(self):
        """Skip delivery picking creation for ES/MATCHING/USINAGE type_OF.

        v19.0.33.0.58 (B0) — verrouille les réservations moteur pour les
        devis ES non-matching, ou raise UserError si moteur indisponible.

        v19.0.33.0.63 (C2+C3) — Si type_OF='GARANTIE', pose discount=100
        sur toutes les order_line (sauf hors_garantie flag) avant le
        super → facture client générée à 0€.
        """
        # B0 : check + lock réservation moteur AVANT le super (qui peut
        # déclencher des effets de bord type pre-MO, picking, etc.).
        es_orders = self.filtered(
            lambda o: o.type_OF == "ES" and (
                not o.dossier_id or o.dossier_id.type_OF != "MATCHING"
            )
        )
        if es_orders:
            es_orders._engine_lock_motor_reservations()
        # C2+C3 : discount 100% sur SO Garantie.
        garantie_orders = self.filtered(lambda o: o.type_OF == "GARANTIE")
        for order in garantie_orders:
            order._engine_apply_warranty_discount()
        skip_orders = self.filtered(lambda o: o.type_OF in ('ES', 'MATCHING', 'USINAGE'))
        normal_orders = self - skip_orders
        if normal_orders:
            super(SaleOrder, normal_orders)._action_confirm()
        if skip_orders:
            super(SaleOrder, skip_orders.with_context(skip_procurement=True))._action_confirm()
        # Transition dossier → devis_confirme
        for order in self:
            if order.dossier_id and order.dossier_id.state == "devis":
                order.dossier_id.state = "devis_confirme"

    def _engine_lock_motor_reservations(self):
        """v19.0.33.0.58 (B0) — Pour chaque SO ES non-matching, verrouille
        un stock.lot moteur recond dispo par ligne contenant un product
        moteur. Raise UserError détaillée si aucun lot dispo.

        Trouve un lot dispo (engine_location_repaired_ids + non réservé OU
        réservé par cette SO OU réservation expirée) et pose :
        - lot.reserved_sale_order_id = self.id
        - lot.reservation_expiry_date = self.validity_date

        Si plusieurs lignes pointent sur le même product, on réserve N
        lots distincts.
        """
        Lot = self.env["stock.lot"]
        if "reserved_sale_order_id" not in Lot._fields:
            return  # Sécurité bootstrap.
        Quant = self.env["stock.quant"]
        today = fields.Date.context_today(self)
        for order in self:
            company = order.company_id or self.env.company
            # v19.0.33.0.105 (Augustin 2026-05-25) — BUG fix idem v33.0.103
            # mais 2ème occurrence (réservation lots au confirm).
            # v19.0.38.265.0 — le pool moteurs recond = engine_location_
            # reconditioned_id (Stock moteurs reconditionnés, 110) — c'est LÀ
            # que le rangement post-fab dépose le moteur et que la livraison
            # ES se sert (_es_assign_motor_from_stock). L'ancien code lisait
            # ready_to_deliver_id : à l'époque ce champ pointait 110, mais la
            # config a évolué (178 = zone d'expédition, toujours vide) → le
            # devis ES restait inconfirmable avec un moteur recond EN STOCK
            # (vécu E2E nuit, dossier ES/0027). On garde ready_to_deliver en
            # complément (un moteur déjà déplacé en zone d'expédition compte).
            stock_loc = (
                company.engine_location_reconditioned_id
                if "engine_location_reconditioned_id" in company._fields
                else False
            )
            ready_loc = (
                company.engine_location_ready_to_deliver_id
                if "engine_location_ready_to_deliver_id" in company._fields
                else False
            )
            repaired_locs = (stock_loc or self.env["stock.location"]) | (
                ready_loc or self.env["stock.location"]
            )
            if not repaired_locs:
                continue
            # Group lines by product : qty totale demandée par product.
            qty_by_product = {}
            for line in order.order_line:
                if not line.product_id:
                    continue
                cat = self.env.ref(
                    "octavize_check_engine.category_engine_motor",
                    raise_if_not_found=False,
                )
                if not cat or not line.product_id.categ_id:
                    continue
                # Le product moteur est dans la catégorie Moteurs ou enfant.
                tmpl_categ = line.product_id.categ_id
                if not self._is_categ_descendant(tmpl_categ, cat):
                    continue
                qty_by_product.setdefault(line.product_id, 0.0)
                qty_by_product[line.product_id] += line.product_uom_qty
            already_reserved = []
            for product, qty_needed in qty_by_product.items():
                # Lots existants pour ce product avec quants positifs dans
                # le pool repaired.
                quants = Quant.search([
                    ("product_id", "=", product.id),
                    ("location_id", "in", repaired_locs.ids),
                    ("quantity", ">", 0),
                ])
                lot_ids = list(set(quants.mapped("lot_id").ids))
                if not lot_ids:
                    raise UserError(_(
                        "Aucun moteur en stock recond pour %(p)s. "
                        "Le devis ES ne peut pas être confirmé. "
                        "Demande la fabrication d'un moteur via MO "
                        "urgent (cf B4)."
                    ) % {"p": product.display_name})
                # Lots dispo = non réservé OU réservé par cette SO OU
                # réservation expirée.
                available = Lot.search([
                    ("id", "in", lot_ids),
                    "|", "|",
                    ("reserved_sale_order_id", "=", False),
                    ("reserved_sale_order_id", "=", order.id),
                    "&", ("reservation_expiry_date", "!=", False),
                    ("reservation_expiry_date", "<", today),
                ])
                # Filtre out les lots déjà pris dans la même SO (multi-
                # lignes même product).
                available = available.filtered(
                    lambda l: l.id not in already_reserved
                )
                if len(available) < int(qty_needed):
                    blockers = Lot.search([
                        ("id", "in", lot_ids),
                        ("reserved_sale_order_id", "!=", False),
                        ("reserved_sale_order_id", "!=", order.id),
                    ]).mapped("reserved_sale_order_id")
                    raise UserError(_(
                        "Stock moteur %(p)s : %(need)s demandé(s), "
                        "%(av)s disponible(s) non réservé(s). "
                        "Réservation(s) bloquante(s) : %(b)s."
                    ) % {
                        "p": product.display_name,
                        "need": int(qty_needed),
                        "av": len(available),
                        "b": ", ".join(blockers.mapped("name")) or "?",
                    })
                # Lock les N premiers (FIFO sur lot.id).
                to_reserve = available.sorted("id")[:int(qty_needed)]
                to_reserve.write({
                    "reserved_sale_order_id": order.id,
                    "reservation_expiry_date": (
                        order.validity_date or False
                    ),
                })
                already_reserved.extend(to_reserve.ids)

    @api.model
    def _is_categ_descendant(self, categ, root_categ):
        """Helper récursif : True si `categ` ∈ descendants de `root_categ`."""
        current = categ
        while current:
            if current.id == root_categ.id:
                return True
            current = current.parent_id
        return False

    def _engine_apply_warranty_discount(self):
        """v19.0.33.0.63 (C2+C3) — Pose discount=100% sur toutes les
        order_line d'un SO GARANTIE pour facturer le client à 0€.

        Skip les lignes flaggées hors_garantie (engine_hors_garantie=True
        sur sale.order.line) si le field existe — intervention payante
        identifiée à l'atelier (ex: pièce non-garantie cassée par usure
        client).

        Idempotent : skip si discount déjà à 100.
        """
        self.ensure_one()
        for line in self.order_line:
            if (
                "engine_hors_garantie" in line._fields
                and line.engine_hors_garantie
            ):
                continue
            if line.discount < 100.0:
                line.discount = 100.0

    @api.model
    def cron_clear_expired_motor_reservations(self):
        """v19.0.33.0.58 (B0) — Cron quotidien qui libère les réservations
        moteur expirées (`stock.lot.reservation_expiry_date < today`).
        """
        Lot = self.env["stock.lot"]
        if "reserved_sale_order_id" not in Lot._fields:
            return
        today = fields.Date.context_today(self)
        expired = Lot.search([
            ("reserved_sale_order_id", "!=", False),
            ("reservation_expiry_date", "!=", False),
            ("reservation_expiry_date", "<", today),
        ])
        if not expired:
            return
        for lot in expired:
            old_so = lot.reserved_sale_order_id
            lot.message_post(
                body=_(
                    "Réservation expirée (devis %(so)s, date %(d)s) — "
                    "lot libéré automatiquement.",
                ) % {
                    "so": old_so.name if old_so else "?",
                    "d": lot.reservation_expiry_date,
                },
                subtype_xmlid="mail.mt_note",
            )
        expired.write({
            "reserved_sale_order_id": False,
            "reservation_expiry_date": False,
        })
        return {"cleared": len(expired), "lot_ids": expired.ids}