from odoo import _, api, fields, models


class EngineProduct(models.Model):
    _inherit = "product.product"

    is_not_engine_product = fields.Boolean(
        string="Is Not Engine Product",
        compute="_compute_is_not_engine_product",
        store=True,
    )
    is_engine_component = fields.Boolean(
        string="Is Engine Component",
        compute="_compute_is_engine_component",
        store=True,
    )
    # v19.0.38.53.0 — Nomenclatures (engine.bom) + alertes VARIANT-AWARE, en
    # STOCKÉ. product.product `_inherits` product.template : sans shadow, bom_count
    # d'une variante = compteur AGRÉGÉ du template (toutes variantes) → EVO 1
    # montrait la BOM de l'EVO 2. On shadow par variante (comme mrp natif :
    # product.product.bom_ids est variant-specific). STOCKÉ + recalculé UNIQUEMENT
    # quand une BOM / ses lignes changent → lecture = simple colonne (léger, pas de
    # search au rendu de la liste des modèles). Gère nativement le cas BOM vide
    # auto-sauvée (sans ligne → toujours « manquante »).
    bom_ids = fields.One2many(
        "engine.bom", "product_id", string="Nomenclatures (variante)",
    )
    bom_count = fields.Integer(
        compute="_compute_engine_bom_flags", store=True,
        string="Nb nomenclatures",
    )
    engine_missing_bom = fields.Boolean(
        string="Sans nomenclature (BOM)",
        compute="_compute_engine_bom_flags", store=True,
        help="Vrai si ce moteur n'a aucune nomenclature utilisable (avec au "
             "moins une ligne). Bloque la réception et le reconditionnement "
             "tant qu'une nomenclature n'est pas créée.",
    )

    def unlink(self):
        """v19.0.38.71.0 — Garde-fou : on ne supprime PAS un produit service
        utilisé comme « Service réparation » (rectif pièce) par un type de
        contrôle. Sinon la facturation des verdicts=repair se casserait
        silencieusement. Message clair (en plus du ondelete=restrict DB)."""
        CType = self.env["engine.control.type"].sudo()
        used = CType.search([("repair_service_product_id", "in", self.ids)])
        if used:
            from odoo.exceptions import UserError
            blocked = used.mapped("repair_service_product_id")
            raise UserError(_(
                "Impossible de supprimer le(s) produit(s) de service "
                "réparation : %(prods)s.\nIls sont utilisés comme « Service "
                "réparation » (facturation des pièces à rectifier) par le(s) "
                "type(s) de contrôle : %(types)s.\nRetirez-les d'abord de ces "
                "types de contrôle, ou archivez le produit au lieu de le "
                "supprimer.",
                prods=", ".join(blocked.mapped("display_name")),
                types=", ".join(used.mapped("name")),
            ))
        return super().unlink()

    @api.depends(
        "product_tmpl_id.is_engine_recondit",
        "bom_ids", "bom_ids.bom_line_ids",
    )
    def _compute_engine_bom_flags(self):
        for product in self:
            boms = product.bom_ids
            product.bom_count = len(boms)
            product.engine_missing_bom = bool(
                product.product_tmpl_id.is_engine_recondit
                and not any(boms.mapped("bom_line_ids"))
            )

    def _engine_variant_bom_domain(self):
        """BOM propre à CETTE variante OU au niveau modèle (product_id vide).
        Utilisé par les ACTIONS (clic) — pas au rendu de liste."""
        self.ensure_one()
        return [
            ("product_tmpl_id", "=", self.product_tmpl_id.id),
            "|", ("product_id", "=", self.id), ("product_id", "=", False),
        ]

    # v19.0.38.53.0 — Alerte « pas de modèle de contrôle valorisation », STOCKÉE
    # (déclenchée par les changements de modèles de contrôle de la variante).
    control_template_ids = fields.One2many(
        "engine.control.template", "product_id",
        string="Modèles de contrôle (variante)",
    )
    engine_missing_control_template = fields.Boolean(
        string="Sans modèle de contrôle valorisation",
        compute="_compute_engine_missing_control_template", store=True,
        help="Vrai si cette variante n'a aucun modèle de contrôle de "
             "valorisation actif. Sans lui, aucun contrôle qualité ne s'ouvre "
             "à la réception d'un OF sur ce moteur.",
    )
    # v19.0.38.76.0 — compteur variant-aware pour le smart button « Modèles de
    # contrôle » (moteurs + grosses pièces). STOCKÉ comme bom_count (recalcul
    # uniquement quand les modèles de contrôle de la variante changent).
    control_template_count = fields.Integer(
        compute="_compute_control_template_count", store=True,
        string="Nb modèles de contrôle",
    )

    @api.depends("control_template_ids")
    def _compute_control_template_count(self):
        for product in self:
            product.control_template_count = len(product.control_template_ids)

    @api.depends(
        "product_tmpl_id.is_engine_recondit",
        "control_template_ids", "control_template_ids.state",
        "control_template_ids.is_standard", "control_template_ids.control_type_code",
    )
    def _compute_engine_missing_control_template(self):
        for product in self:
            if not product.product_tmpl_id.is_engine_recondit:
                product.engine_missing_control_template = False
                continue
            active_valo = product.control_template_ids.filtered(
                lambda t: t.state == "active" and not t.is_standard
                and t.control_type_code == "valorisation"
            )
            product.engine_missing_control_template = not active_valo

    # v19.0.38.253.0 (Augustin) — « Utilisé dans » sur le form VARIANT, parité
    # mrp natif. Variant-aware : seules les BOM dont une LIGNE référence CE
    # modèle précis (jamais celles d'une variante sœur). Non stocké
    # (search_count à la lecture, calque du natif mrp/models/product.py —
    # les champs/méthodes ne se délèguent pas via _inherits, d'où le double).
    used_in_bom_count = fields.Integer(
        compute="_compute_used_in_bom_count", string="Nb BOM où utilisé",
    )

    def _compute_used_in_bom_count(self):
        for product in self:
            product.used_in_bom_count = self.env["engine.bom"].search_count(
                [("bom_line_ids.product_id", "in", product.ids)]
            )

    def action_view_used_in_boms(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Utilisé dans — %s") % self.display_name,
            "res_model": "engine.bom",
            "view_mode": "list,form",
            "domain": [("bom_line_ids.product_id", "=", self.id)],
        }

    # v19.0.38.21.2 — smart-button Nomenclatures sur le form VARIANT. Les méthodes
    # ne se délèguent PAS via _inherits → sans override, clic = AttributeError.
    # Variant-aware : ne liste que les BOM de cette variante + celles au niveau
    # modèle (jamais celles d'une variante sœur).
    def action_view_engine_boms(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Nomenclatures — %s") % self.display_name,
            "res_model": "engine.bom",
            "view_mode": "list,form",
            "domain": self._engine_variant_bom_domain(),
            "context": {
                "default_product_tmpl_id": self.product_tmpl_id.id,
                "default_product_id": self.id,
            },
        }

    # v19.0.38.76.0 — smart-button « Modèles de contrôle » (variant-aware) :
    # ne liste que les modèles de contrôle rattachés À CETTE variante.
    def action_view_control_templates(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Modèles de contrôle — %s") % self.display_name,
            "res_model": "engine.control.template",
            "view_mode": "list,form",
            "domain": [("product_id", "=", self.id)],
            "context": {
                "default_product_tmpl_id": self.product_tmpl_id.id,
                "default_product_id": self.id,
            },
        }

    # v19.0.38.52.0 — Actions « Créer » depuis la fiche modèle moteur (bandeaux +
    # liste variantes du template). BOM et modèle de contrôle sont VARIANT-AWARE :
    # on pré-remplit product_id (+ product_tmpl_id) pour que la création soit
    # rattachée au bon modèle.
    def action_create_engine_bom(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Nouvelle nomenclature — %s") % self.display_name,
            "res_model": "engine.bom",
            "view_mode": "form",
            "target": "current",
            "context": {
                "default_product_tmpl_id": self.product_tmpl_id.id,
                "default_product_id": self.id,
            },
        }

    def action_create_control_template(self):
        """Ouvre un nouveau modèle de contrôle (engine.control.template) de type
        valorisation, pré-rattaché à cette variante moteur."""
        self.ensure_one()
        ctx = {"default_product_id": self.id, "default_is_standard": False}
        ctype = self.env.ref(
            "octavize_check_engine.control_type_valorisation",
            raise_if_not_found=False,
        )
        if ctype:
            ctx["default_control_type_id"] = ctype.id
        bom = self.env["engine.bom"]._engine_bom_find(self)
        if bom:
            ctx["default_bom_id"] = bom.id
        return {
            "type": "ir.actions.act_window",
            "name": _("Nouveau modèle de contrôle — %s") % self.display_name,
            "res_model": "engine.control.template",
            "view_mode": "form",
            "target": "current",
            "context": ctx,
        }

    @api.model
    def _engine_generate_barcodes_from_ref(self):
        """v19.0.38.231.0 (Augustin — scan opérationnel) — Pose `barcode` = réf
        interne (`default_code`) sur les produits qui n'ont PAS de code-barre, pour
        que le scan natif (inventaire / transferts via stock_barcode) ET l'impression
        d'étiquettes produit reconnaissent la pièce par scan. Outil idempotent et
        rejouable (PAS de données figées dans le module — conforme « produits = data »)
        : saute les collisions d'unicité (réf déjà prise comme code-barre ailleurs).
        Renvoie le nombre de codes-barres posés."""
        candidates = self.search([
            ("barcode", "=", False),
            ("default_code", "!=", False),
        ])
        posed, seen = 0, set()
        for product in candidates:
            code = product.default_code
            if code in seen or self.search_count([("barcode", "=", code)]):
                continue
            product.barcode = code
            seen.add(code)
            posed += 1
        return posed

    # v3.24-l : drop engine_crankshaft_variant_id (model
    # engine.crankshaft.variant supprimé). La variante d'un produit est
    # directement portée par product.template.attribute.value natif Odoo via
    # product.product.product_template_attribute_value_ids.

    @api.depends("categ_id")
    def _compute_is_engine_component(self):
        try:
            engine_component_categories = [
                self.env.ref("octavize_check_engine.category_engine_block").id,
                self.env.ref("octavize_check_engine.category_engine_head").id,
                self.env.ref("octavize_check_engine.category_engine_crankshaft").id,
                self.env.ref("octavize_check_engine.category_engine_ims").id,
                self.env.ref("octavize_check_engine.category_engine_accessories").id,
                self.env.ref("octavize_check_engine.category_engine_piston").id,
            ]
        except Exception:
            engine_component_categories = []
        for product in self:
            product.is_engine_component = product.categ_id.id in engine_component_categories

    @api.depends("categ_id")
    def _compute_is_not_engine_product(self):
        motor_category = self.env.ref(
            "octavize_check_engine.category_engine_motor",
            raise_if_not_found=False,
        )
        if not motor_category:
            for product in self:
                product.is_not_engine_product = True
            return
        all_motor_categ_ids = set(
            self.env["product.category"].search([("id", "child_of", motor_category.id)]).ids
        )
        for product in self:
            product.is_not_engine_product = product.categ_id.id not in all_motor_categ_ids

    # ------------------------------------------------------------------
    # v19.0.32.0.14 (2026-05-24) — Owner-aware availability
    # ------------------------------------------------------------------
    # Odoo natif ne filtre PAS qty_available / virtual_available / incoming_qty
    # par owner_id sauf si l'appelant passe `owner_id` en kwarg explicite.
    # Conséquence métier : un moteur client en cours de Matching (quant
    # owner_id = partner client + moves restrict_partner_id = partner client)
    # pollue la disponibilité du product → un test Échange Standard verrait
    # à tort +1 moteur Evo 2 dispo à vendre, alors qu'il appartient à un
    # client en cycle.
    #
    # Fix : si l'appelant ne précise PAS owner_id (kwarg) ni context['owners'],
    # on filtre :
    #   - les quants : owner_id IN [False, company.partner_id]
    #     (via context['owners'] passé au super())
    #   - les moves in/out : restrict_partner_id IN [False, company.partner_id]
    #     (via recalcul des incoming_qty / outgoing_qty / virtual_available
    #      après l'appel super())
    #
    # Hypothèse forte : tous les flux Matching/Garantie posent l'owner_id
    # client sur les quants ET le restrict_partner_id client sur les moves
    # de production (cf engine_dossier / mrp.production custom). Si un move
    # de production Matching n'a PAS restrict_partner_id posé, il sera
    # toujours compté comme dispo CHKEN — c'est un bug à fixer côté création.
    #
    # Cas où on laisse le natif tel quel :
    #   - owner_id passé explicitement en kwarg (scope client, ex : Inventory)
    #   - context['owners'] déjà présent (l'appelant sait ce qu'il fait)
    #   - pas de company.partner_id (cas edge dev/test)
    #
    # Impact : ce filtre s'applique à TOUS les computes natifs qui passent
    # par _compute_quantities_dict (qty_available, virtual_available,
    # free_qty, incoming_qty, outgoing_qty). À surveiller sur les flux ES,
    # ACHAT, MO action_assign, valorisation stock.
    def _compute_quantities_dict(self, lot_id, owner_id, package_id, from_date=False, to_date=False):
        if owner_id is not None or "owners" in self.env.context:
            return super()._compute_quantities_dict(
                lot_id, owner_id, package_id, from_date=from_date, to_date=to_date,
            )
        company_partner = self.env.company.partner_id
        if not company_partner:
            return super()._compute_quantities_dict(
                lot_id, owner_id, package_id, from_date=from_date, to_date=to_date,
            )
        # Étape 1 — Quants filtrés via context['owners'] (mécanisme natif).
        allowed_owners = [False, company_partner.id]
        res = super(EngineProduct, self.with_context(
            owners=allowed_owners,
        ))._compute_quantities_dict(
            lot_id, owner_id, package_id, from_date=from_date, to_date=to_date,
        )
        # Étape 2 — Recalcul incoming_qty / outgoing_qty / virtual_available
        # avec filtre restrict_partner_id sur les moves (le natif ne filtre
        # pas via context['owners'], seulement via owner_id kwarg).
        Move = self.env["stock.move"].with_context(active_test=False)
        _, domain_move_in_loc, domain_move_out_loc = self._get_domain_locations()
        base_states = [("state", "in", (
            "waiting", "confirmed", "assigned", "partially_available",
        ))]
        owner_dom = [
            "|",
            ("restrict_partner_id", "=", False),
            ("restrict_partner_id", "=", company_partner.id),
        ]
        in_dom = (
            base_states
            + [("product_id", "in", self.ids)]
            + list(domain_move_in_loc)
            + owner_dom
        )
        out_dom = (
            base_states
            + [("product_id", "in", self.ids)]
            + list(domain_move_out_loc)
            + owner_dom
        )
        in_res = {
            p.id: q for p, q in Move._read_group(
                in_dom, ["product_id"], ["product_qty:sum"],
            )
        }
        out_res = {
            p.id: q for p, q in Move._read_group(
                out_dom, ["product_id"], ["product_qty:sum"],
            )
        }
        for product in self:
            pid = product.id
            if pid not in res:
                continue
            in_q = in_res.get(pid, 0.0)
            out_q = out_res.get(pid, 0.0)
            res[pid]["incoming_qty"] = product.uom_id.round(in_q)
            res[pid]["outgoing_qty"] = product.uom_id.round(out_q)
            res[pid]["virtual_available"] = product.uom_id.round(
                res[pid].get("qty_available", 0.0) + in_q - out_q,
            )
        return res
