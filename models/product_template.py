# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

import logging

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


_logger = logging.getLogger(__name__)


class ProductTemplate(models.Model):
    """Plan 06 Magasin - Job 1 : extensions product.template.

    Ajoute :
      - les seuils de stock (stock_min / stock_max / target_stock) consommes
        par le dashboard et la logique de reassort,
      - le ranking best-seller (bestseller_rank, is_bestseller),
      - le flag "needs_reception_check" qui bascule les receptions vers
        l'etagere "Pieces neuves a controler" (Job 5 Magasin),
      - le helper is_engine_recondit pour identifier les series moteur
        reconditionnees (categorie engine_motor),
      - awaiting_core_return_qty (placeholder, calcule par le Plan 07 Job 4).

    La logique compute "constructibility_*" sera posee en Job 2 Magasin.
    Ce Job 1 ne fait que poser les fondations (champs, cron, parametre).
    """

    _inherit = "product.template"

    # ------------------------------------------------------------------
    # v19.0.33.0.55 — Default company_id = CHKEN si user a une engine
    # company comme société principale (env.company.engine_workshop_enabled).
    # Sinon laisse vide pour ne pas forcer un nouveau produit créé par
    # un user Flat Experts à être rattaché à CHKEN.
    # Le natif product.template.company_id n'a pas de default (=False
    # = produit partagé entre toutes les companies). Override pour
    # rattacher tout nouveau produit à CHKEN par défaut quand l'user
    # est en CHKEN.
    # ------------------------------------------------------------------
    company_id = fields.Many2one(
        default=lambda self: self._engine_default_company_id(),
    )

    # v19.0.38.246.0 (Augustin) — BARRIÈRE FOURNISSEUR : un produit « Peut être
    # acheté » DOIT avoir au moins un fournisseur. Sans ça, le RFQ au Go ne peut
    # pas commander la pièce → le moteur reste bloqué en silence (cas vécu : 9
    # pièces à remplacer sans fournisseur). On bloque l'enregistrement avec un
    # message clair. NB multi-société : la contrainte s'applique à tout produit
    # achetable (product.template est partagé) — c'est voulu (discipline appro).
    @api.constrains("purchase_ok", "seller_ids")
    def _check_engine_purchasable_has_supplier(self):
        for tmpl in self:
            if tmpl.purchase_ok and not tmpl.seller_ids:
                raise ValidationError(_(
                    "Le produit « %s » est marqué « Peut être acheté » mais n'a "
                    "AUCUN fournisseur.\n\nAjoutez au moins un fournisseur dans "
                    "l'onglet « Achat » avant d'enregistrer : sans fournisseur, "
                    "aucune commande ne peut partir et le moteur resterait bloqué.\n"
                    "(Si ce produit ne s'achète pas, décochez « Peut être acheté ».)",
                    tmpl.display_name,
                ))

    # v19.0.38.81.0 — Rôle catalogue dérivé de la catégorie (brand-agnostic).
    # Alimente les catalogues atelier (Type/Modèle moteur, Catalogue pièces) sans
    # filtre xmlid codé en dur → une nouvelle marque créée par l'admin remonte
    # automatiquement. Stocké + indexé pour des domaines d'action performants.
    engine_catalog_role = fields.Selection(
        related="categ_id.effective_engine_role",
        string="Rôle catalogue",
        store=True,
        index=True,
        help="Rôle atelier du produit, hérité de sa catégorie. Sert à filtrer les catalogues de l'atelier.",
    )

    # v19.0.38.81.0 — MARQUE (Porsche, Maserati…). Champ dédié + nom, PAS une
    # catégorie (sinon arbre répliqué par marque) ni un attribut (sinon variantes
    # inutiles). Référentiel admin (engine.brand). À NE PAS confondre avec le
    # fournisseur (onglet Achats). Hérité sur la variante via _inherits.
    marque_moteur_id = fields.Many2one(
        "engine.brand",
        string="Marque moteur",
        index=True,
        help="Marque du moteur / de la pièce (Porsche, Maserati, Jaguar…). "
             "Sert à filtrer et regrouper le catalogue ; n'a aucun impact sur les "
             "variantes. À ne pas confondre avec le fournisseur (onglet Achats). "
             "Liste gérée dans Catalogue > Marques moteur.",
    )

    @api.model
    def _engine_default_company_id(self):
        company = self.env.company
        if (
            "engine_workshop_enabled" in company._fields
            and company.engine_workshop_enabled
        ):
            return company.id
        return False

    # v19.0.38.17.1 (drop mrp — post-uninstall) : product.template.bom_ids était
    # le One2many mrp.bom (disparu à l'uninstall mrp). Restauré pointant
    # engine.bom (drop-in : engine.bom a product_tmpl_id + l'alias bom_line_ids)
    # pour que les computes/depends hérités (engine_cylinder_count,
    # constructibility) continuent de fonctionner.
    bom_ids = fields.One2many(
        "engine.bom", "product_tmpl_id", string="Nomenclatures (engine)",
    )
    # v19.0.38.21.0 — compteur + smart button "Nomenclatures" : le bouton BOM
    # natif a disparu a l'uninstall mrp ; on l'expose sur engine.bom.
    bom_count = fields.Integer(
        compute="_compute_bom_count", string="Nb nomenclatures",
    )

    @api.depends("bom_ids")
    def _compute_bom_count(self):
        for tmpl in self:
            tmpl.bom_count = len(tmpl.bom_ids)

    def action_view_engine_boms(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Nomenclatures — %s") % self.display_name,
            "res_model": "engine.bom",
            "view_mode": "list,form",
            "domain": [("product_tmpl_id", "=", self.id)],
            "context": {"default_product_tmpl_id": self.id},
        }

    # v19.0.38.253.0 (Augustin) — smart button « Utilisé dans » : parité avec
    # le mrp natif (used_in_bom_count, disparu à l'uninstall mrp) = les
    # nomenclatures où ce produit apparaît comme COMPOSANT. Non stocké
    # (search_count à la lecture, calque du natif mrp/models/product.py).
    # Niveau Série = toutes variantes confondues.
    used_in_bom_count = fields.Integer(
        compute="_compute_used_in_bom_count", string="Nb BOM où utilisé",
    )

    def _compute_used_in_bom_count(self):
        for tmpl in self:
            tmpl.used_in_bom_count = self.env["engine.bom"].search_count(
                [("bom_line_ids.product_id.product_tmpl_id", "in", tmpl.ids)]
            )

    def action_view_used_in_boms(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Utilisé dans — %s") % self.display_name,
            "res_model": "engine.bom",
            "view_mode": "list,form",
            "domain": [("bom_line_ids.product_id.product_tmpl_id", "=", self.id)],
        }

    # v19.0.38.76.0 — smart button « Modèles de contrôle » au niveau Série :
    # agrège les modèles de contrôle de TOUTES les variantes du template
    # (par product_tmpl_id). Non stocké (comme bom_count côté template).
    control_template_ids = fields.One2many(
        "engine.control.template", "product_tmpl_id",
        string="Modèles de contrôle",
    )
    control_template_count = fields.Integer(
        compute="_compute_control_template_count", string="Nb modèles de contrôle",
    )

    @api.depends("control_template_ids")
    def _compute_control_template_count(self):
        for tmpl in self:
            tmpl.control_template_count = len(tmpl.control_template_ids)

    def action_view_control_templates(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Modèles de contrôle — %s") % self.display_name,
            "res_model": "engine.control.template",
            "view_mode": "list,form",
            "domain": [("product_tmpl_id", "=", self.id)],
            "context": {"default_product_tmpl_id": self.id},
        }

    # v19.0.38.54.0 — Agrégats TYPE moteur : « au moins UNE variante manque une
    # nomenclature / un modèle de contrôle ». STOCKÉ, recalculé quand le flag d'une
    # variante change (léger). Sert l'alerte dossier AVANT réception, quand la
    # variante exacte n'est pas encore connue (seul le type est saisi) → le
    # commercial sait qu'il faut faire compléter par le directeur de production.
    engine_any_variant_missing_bom = fields.Boolean(
        string="Une variante sans nomenclature",
        compute="_compute_engine_any_variant_missing", store=True,
    )
    engine_any_variant_missing_control = fields.Boolean(
        string="Une variante sans modèle de contrôle",
        compute="_compute_engine_any_variant_missing", store=True,
    )

    @api.depends(
        "is_engine_recondit",
        "product_variant_ids.engine_missing_bom",
        "product_variant_ids.engine_missing_control_template",
    )
    def _compute_engine_any_variant_missing(self):
        for tmpl in self:
            variants = tmpl.product_variant_ids if tmpl.is_engine_recondit else False
            tmpl.engine_any_variant_missing_bom = bool(
                variants and any(variants.mapped("engine_missing_bom"))
            )
            tmpl.engine_any_variant_missing_control = bool(
                variants and any(variants.mapped("engine_missing_control_template"))
            )

    # ------------------------------------------------------------------
    # Cf Plan 01 §1bis.5 — nombre de cylindres pour checklists visuelles
    # ------------------------------------------------------------------
    # Refonte 14.1.0 : passage en compute auto-lecture depuis la BOM
    # phantom Sous-Ensembles (lignes pistons). Source de verite = BOM.
    # Si on ajoute/retire un piston dans la BOM, le count est mis a jour
    # automatiquement. Fallback 6 si pas de BOM ou pas de catégorie piston.
    # Decision Augustin 2026-05-04.
    engine_cylinder_count = fields.Integer(
        string="Nombre de cylindres",
        compute="_compute_engine_cylinder_count",
        store=True,
        readonly=False,
        help="Nombre de cylindres, calculé d'après les pistons de la BOM (modifiable à la main). "
             "Définit le nombre de colonnes par cylindre des contrôles qualité.",
    )

    @api.depends(
        "bom_ids",
        "bom_ids.bom_line_ids",
        "bom_ids.bom_line_ids.product_id.categ_id",
        "bom_ids.bom_line_ids.product_qty",
    )
    def _compute_engine_cylinder_count(self):
        piston_categ = self.env.ref(
            "octavize_check_engine.category_engine_piston",
            raise_if_not_found=False,
        )
        for tmpl in self:
            if not piston_categ or not tmpl.bom_ids:
                # Fallback historique : 6 cyl flat-6 (M97/M96)
                if not tmpl.engine_cylinder_count:
                    tmpl.engine_cylinder_count = 6
                continue
            # Cherche la BOM phantom Sous-Ensembles (KIT-SE-* ou name "Sous Ensembles")
            kit_se_boms = tmpl.bom_ids.filtered(
                lambda b: (b.code or "").startswith("KIT-SE")
                or "Sous Ensembles" in (b.product_tmpl_id.name or "")
            )
            if not kit_se_boms:
                # Pas de BOM SE -> fallback 6 (cas seed initial)
                if not tmpl.engine_cylinder_count:
                    tmpl.engine_cylinder_count = 6
                continue
            piston_lines = kit_se_boms.bom_line_ids.filtered(
                lambda l: l.product_id.categ_id.id == piston_categ.id
            )
            count = int(sum(piston_lines.mapped("product_qty")))
            tmpl.engine_cylinder_count = count or 6

    # ------------------------------------------------------------------
    # Identite moteur reconditionne
    # ------------------------------------------------------------------
    is_engine_recondit = fields.Boolean(
        string="Is Reconditioned Engine",
        compute="_compute_is_engine_recondit",
        store=True,
        help=(
            "Vrai si le produit est un moteur reconditionné (catégorie « Engine Motor »)."
        ),
    )

    # ------------------------------------------------------------------
    # Seuils de stock magasin (refactor 19.0.25.14.0)
    # ------------------------------------------------------------------
    # stock_min / stock_max sont des proxies vers l'orderpoint natif Odoo
    # (stock.warehouse.orderpoint, trigger='manual', route=Manufacture).
    # Ce design preserve la decision manuelle du magasin : aucune MO n'est
    # creee automatiquement. Une alerte apparait dans le menu natif
    # Manufacturing > Replenishment quand stock < stock_min, le magasinier
    # decide ensuite de cliquer "Replenish" pour lancer une MO d'assemblage.
    # target_stock reste un champ informatif custom (pas d'equivalent natif).
    stock_min = fields.Integer(
        string="Stock minimum",
        compute="_compute_stock_thresholds",
        inverse="_inverse_stock_min",
        help=(
            "Seuil bas du stock magasin. En dessous, une alerte de réapprovisionnement "
            "apparaît ; le magasinier décide alors de lancer une fabrication."
        ),
    )
    stock_max = fields.Integer(
        string="Stock maximum",
        compute="_compute_stock_thresholds",
        inverse="_inverse_stock_max",
        help=(
            "Plafond de stock visé. Au réapprovisionnement, la quantité à fabriquer est calculée pour atteindre ce niveau."
        ),
    )
    target_stock = fields.Integer(
        string="Stock cible",
        default=0,
        help=(
            "Objectif de stock servant à prioriser la reconstruction dans le dashboard. Objectif métier, pas un plafond physique comme le stock maximum."
        ),
    )

    # ------------------------------------------------------------------
    # Ranking best-sellers (Plan 06 Job 1)
    # ------------------------------------------------------------------
    bestseller_rank = fields.Integer(
        string="Best-seller rank",
        default=0,
        help=(
            "Rang des ventes sur 12 mois (1 = le plus vendu), recalculé chaque semaine. 0 = hors classement."
        ),
    )
    is_bestseller_manual = fields.Boolean(
        string="Best-seller (override manuel)",
        default=False,
        help=(
            "Force ce produit en best-seller quel que soit son rang de ventes. Utile pour mettre en avant un nouveau modèle."
        ),
    )
    is_bestseller = fields.Boolean(
        string="Best-seller",
        compute="_compute_is_bestseller",
        store=True,
        help=(
            "Vrai si le produit est forcé best-seller ou si son rang de ventes est dans le top (seuil paramétrable, 10 par défaut)."
        ),
    )

    # ------------------------------------------------------------------
    # Routage receptions fournisseurs (Plan 06 Job 5)
    # ------------------------------------------------------------------
    needs_reception_check = fields.Boolean(
        string="Reception check required",
        default=False,
        help=(
            "Si coché, les réceptions fournisseur de cette pièce vont d'abord en zone « Pièces neuves à contrôler » avant d'être disponibles."
        ),
    )

    # ------------------------------------------------------------------
    # v3.24-n (2026-05-15) — Selection `engine_rectif_mode` remplace l'ancien
    # M2O engine_rectif_operation_id (modèle engine.workorder.operation supprimé).
    # Sert à 3 rôles :
    #   1. Déclenche la création des WO Rectif au démarrage
    #      (_ensure_rectif_workorders_at_reception filtre les bom_lines dont
    #      product.template.engine_rectif_mode != 'none').
    #   2. Snapshot du mode sur mrp.workorder.engine_rectif_mode pour identifier
    #      la transition stock interne au button_finish (BLOC A RECTIFIER →
    #      BLOC RECTIFIE, idem culasse).
    #   3. Mapping vers engine.control.type (rectif_bloc / rectif_culasse /
    #      rectif_vilebrequin) lu par engine.control.session pour facturer le
    #      service via control_type.repair_service_product_id.
    # Migration : valeur initialisée depuis l'ancien engine_rectif_operation_id.mode
    # par migrations/19.0.27.22.46/post-migrate.py.
    # ------------------------------------------------------------------
    engine_rectif_mode = fields.Selection(
        [
            ("bloc", "Bloc moteur"),
            ("culasse", "Culasse"),
            ("vilebrequin", "Vilebrequin"),
        ],
        string="Mode rectif (sous-ensemble)",
        help="Sous-ensemble rectifiable auquel appartient cette pièce. "
             "Au verdict « à réparer », elle rejoint l'unique opération de "
             "rectif de ce sous-ensemble (1 op par sous-ensemble, pas par "
             "pièce). Vide = pièce jamais rectifiée.",
    )

    # ------------------------------------------------------------------
    # v19.0.38.85.0 — Catégorie de couverture garantie M9 (indicateur).
    # Mappe le produit/service vers une catégorie de la matrice
    # engine.warranty.coverage (category_op). Sert PUREMENT d'indicateur
    # visuel sur les lignes de devis GARANTIE (« couvert / hors couverture
    # selon le palier du dossier »). N'a AUCUN impact sur le prix : le
    # commercial reste seul maître du prix (décision verrouillée 2026-05-29,
    # GAR-L1). Vide = produit non catégorisé → indicateur « à vérifier ».
    # ------------------------------------------------------------------
    warranty_cost_category = fields.Selection(
        selection=[
            ("rectif_bloc", "Rectification bloc"),
            ("rectif_culasse", "Rectification culasse"),
            ("rectif_vilo", "Rectification vilebrequin"),
            ("sablage", "Sablage"),
            ("piece_neuve", "Pièce neuve"),
            ("main_oeuvre", "Main d'œuvre"),
            ("joints_externes", "Joints externes"),
            ("transport", "Transport / fluides"),
        ],
        string="Catégorie couverture garantie",
        help="Catégorie M9 de couverture de ce produit/service. Sert à "
             "indiquer sur un devis garantie si la ligne est couverte selon "
             "le palier du dossier. Vide = non catégorisé (indicateur "
             "« à vérifier »).",
    )

    # ------------------------------------------------------------------
    # Consigne en attente (Plan 06 v1.1 + Plan 07 Job 4)
    # ------------------------------------------------------------------
    awaiting_core_return_qty = fields.Float(
        string="Pieces consigne attendues",
        default=0.0,
        help=(
            "Nombre de pièces (blocs / vilos) attendues en retour de consigne client."
        ),
    )

    # ------------------------------------------------------------------
    # Compute methods
    # ------------------------------------------------------------------
    @api.depends("categ_id")
    def _compute_is_engine_recondit(self):
        motor_category = self.env.ref(
            "octavize_check_engine.category_engine_motor",
            raise_if_not_found=False,
        )
        if not motor_category:
            for tmpl in self:
                tmpl.is_engine_recondit = False
            return
        all_motor_categ_ids = set(
            self.env["product.category"].search([("id", "child_of", motor_category.id)]).ids
        )
        for tmpl in self:
            tmpl.is_engine_recondit = tmpl.categ_id.id in all_motor_categ_ids

    @api.depends("bestseller_rank", "is_bestseller_manual")
    def _compute_is_bestseller(self):
        threshold = self._get_bestseller_threshold()
        for tmpl in self:
            if tmpl.is_bestseller_manual:
                tmpl.is_bestseller = True
                continue
            rank = tmpl.bestseller_rank or 0
            tmpl.is_bestseller = bool(rank and rank <= threshold)

    # ------------------------------------------------------------------
    # Orderpoint pilote (Engine Magasin -> stock.warehouse.orderpoint natif)
    # ------------------------------------------------------------------
    def _engine_get_pilot_orderpoint(self, create=False):
        """Retourne l'orderpoint manuel pilote de la variante unique.

        - Cherche un orderpoint trigger='manual' sur le variant principal
          (product.product) du template.
        - Si create=True et aucun trouve : cree un orderpoint avec route
          Manufacture sur l'entrepot principal de la societe courante.
        - Multi-variant non gere ici (les moteurs reconditionnes ont
          generalement une seule variante par template).
        """
        self.ensure_one()
        Orderpoint = self.env["stock.warehouse.orderpoint"]
        variant = self.product_variant_id
        if not variant:
            return Orderpoint
        op = Orderpoint.search(
            [("product_id", "=", variant.id), ("trigger", "=", "manual")],
            limit=1,
        )
        if op or not create:
            return op
        warehouse = self.env["stock.warehouse"].search(
            [("company_id", "=", self.env.company.id)],
            limit=1,
        )
        if not warehouse:
            return Orderpoint
        vals = {
            "product_id": variant.id,
            "trigger": "manual",
            "warehouse_id": warehouse.id,
            "location_id": warehouse.lot_stock_id.id,
            "product_min_qty": 0,
            "product_max_qty": 0,
        }
        # v19.0.38.36.0 (drop mrp) — route propriétaire de fabrication magasin
        # (action='refurbish') au lieu de la route mrp « Fabriquer » disparue.
        # Get-or-create idempotent, scopé à la société de l'entrepôt.
        refurbish_route = warehouse.company_id._ensure_engine_refurbish_route(
            warehouse,
        )
        if refurbish_route:
            vals["route_id"] = refurbish_route.id
        return Orderpoint.create(vals)

    @api.depends("product_variant_id")
    def _compute_stock_thresholds(self):
        for tmpl in self:
            op = tmpl._engine_get_pilot_orderpoint(create=False)
            tmpl.stock_min = int(op.product_min_qty) if op else 0
            tmpl.stock_max = int(op.product_max_qty) if op else 0

    def _inverse_stock_min(self):
        for tmpl in self:
            op = tmpl._engine_get_pilot_orderpoint(create=bool(tmpl.stock_min))
            if op:
                op.product_min_qty = tmpl.stock_min

    def _inverse_stock_max(self):
        for tmpl in self:
            op = tmpl._engine_get_pilot_orderpoint(create=bool(tmpl.stock_max))
            if op:
                op.product_max_qty = tmpl.stock_max

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @api.model
    def _get_bestseller_threshold(self):
        """Lit ir.config_parameter engine.bestseller_threshold (defaut 10)."""
        try:
            value = self.env["ir.config_parameter"].sudo().get_param(
                "engine.bestseller_threshold", "10"
            )
            return max(int(value), 0)
        except (TypeError, ValueError):
            return 10

    # ------------------------------------------------------------------
    # Cron hebdomadaire : recalcul du ranking best-seller
    # ------------------------------------------------------------------
    @api.model
    def _cron_update_bestseller_rank(self):
        """Plan 06 Job 1 - recalcule bestseller_rank sur 12 mois.

        Implementation conservatrice : ne fait rien si la table sale_order
        n'est pas presente (pas de sales) ou si aucun type de moteur recondit
        n'existe. Idempotent : remet a 0 les serie qui sortent du top.
        """
        Template = self.env["product.template"].sudo()
        engine_templates = Template.search([("is_engine_recondit", "=", True)])
        if not engine_templates:
            _logger.info(
                "Engine bestseller cron: no reconditioned engine series, "
                "skipping."
            )
            return

        from_date = fields.Date.today() - relativedelta(months=12)
        query = """
            SELECT pt.id AS tmpl_id,
                   COALESCE(SUM(sol.product_uom_qty), 0) AS qty_total
              FROM sale_order_line sol
              JOIN product_product pp
                ON pp.id = sol.product_id
              JOIN product_template pt
                ON pt.id = pp.product_tmpl_id
              JOIN sale_order so
                ON so.id = sol.order_id
             WHERE pt.id IN %s
               AND so.state IN ('sale', 'done')
               AND so.date_order >= %s
          GROUP BY pt.id
          ORDER BY qty_total DESC, pt.id ASC
        """
        self.env.cr.execute(
            query,
            (tuple(engine_templates.ids), from_date),
        )
        rows = self.env.cr.dictfetchall()

        ranked_ids = []
        for rank, row in enumerate(rows, start=1):
            tmpl = Template.browse(row["tmpl_id"])
            if tmpl.exists():
                tmpl.bestseller_rank = rank
                ranked_ids.append(tmpl.id)

        # Reset des series qui ne sont plus dans le top
        unranked = engine_templates.filtered(
            lambda t: t.id not in ranked_ids and t.bestseller_rank
        )
        if unranked:
            unranked.write({"bestseller_rank": 0})

        _logger.info(
            "Engine bestseller cron: updated %s ranked / %s reset.",
            len(ranked_ids),
            len(unranked),
        )
