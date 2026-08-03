from odoo import api, fields, models, _
import logging

_logger = logging.getLogger(__name__)

# v19.0.38.23.0 — Topologie atelier : à chaque poste de reconditionnement
# correspond une ZONE physique (sous-emplacement INTERNAL de l'Atelier) où le
# chariot est amené au démarrage de l'opération (transfert induit, cf
# engine.refurbish.operation.button_start). Mapping code poste → nom de zone,
# source de vérité unique consommée lazy par _get_engine_workcenter.
#
# v19.0.38.161.0 (Inc 2c) — `_ENGINE_WORKCENTER_ZONES` + `_ensure_engine_workcenter_zone`
# SUPPRIMÉS : le poste (engine.workcenter) est une RESSOURCE (modèle MRP natif),
# pas un emplacement. Le décompose / reassemble du flux owner/WIP produit à
# l'Atelier (173) / Stock (149) par OWNER, plus aux sous-zones de poste ; le
# transfert chariot qui lisait `workcenter.location_id` est retiré (Lot 3a). Les
# 4 sous-zones (Diagnostique/Sablage/Rectification/Fabrication) sont archivées par
# la migration 38.161 et le champ `engine.workcenter.location_id` est droppé.

# v19.0.38.145.0 (Augustin 2026-06-08) — NOM canonique de chaque poste standard,
# posé à la création (install fraîche). Le poste DEM s'appelle « Diagnostique »
# (et non « Démontage ») : l'opération est un démontage + contrôle avec verdict,
# mais on l'affiche « Diagnostique » partout (poste + opération decompose).
_ENGINE_WORKCENTER_NAME = {
    "DEM": "Diagnostique",
    "SABL": "Sablage",
    "RECT": "Rectification",
    "ASSY": "Fabrication",
}

# v19.0.38.92.0 — Type d'étape par défaut de chaque poste standard (1 type =
# 1 poste). Posé à la création du poste ; éditable ensuite en UI. Les opérations
# de nomenclature héritent du type via leur poste.
_ENGINE_WORKCENTER_OPERATION_TYPE = {
    "DEM": "decompose",
    "SABL": "sablage",
    "RECT": "rectif",
    "ASSY": "assembly",
}


class StockLocation(models.Model):
    _inherit = "stock.location"

    is_engine_repair_location = fields.Boolean(
        string="Engines Under Repair Location",
        help="Marque cet emplacement comme zone des moteurs en réparation. Sert à le retrouver automatiquement si le pointeur société est vide.",
        default=False,
    )
    is_engine_reconditioned_location = fields.Boolean(
        string="Reconditioned Engines Location",
        help="Marque cet emplacement comme stock des moteurs reconditionnés. Sert à le retrouver automatiquement si le pointeur société est vide.",
        default=False,
    )
    is_engine_deliverable_location = fields.Boolean(
        string="Deliverable Refurbished Engines Location",
        help="Marque cet emplacement comme stock des moteurs prêts à livrer. Sert à le retrouver automatiquement si le pointeur société est vide.",
        default=False,
    )
    # Sprint 14.85 : is_engine_chariot_location Boolean DROPPÉ (champ
    # engine_location_chariot_id supprimé, plus de location dédiée chariot).
    is_engine_scrap_location = fields.Boolean(
        string="Engine Scrap Location",
        help="Marque l'emplacement de rebut natif Odoo (usage 'inventaire') comme rebut moteur. Pas de doublon interne custom.",
        default=False,
    )


class ResCompany(models.Model):
    _inherit = "res.company"

    # ---------------------------
    # Champs de configuration stock moteur
    # ---------------------------

    # Activation atelier (False pour les sociétés compta-only, ex: Flat Experts GmbH)
    engine_workshop_enabled = fields.Boolean(
        string="CHECK ENGINE activé",
        default=True,
        help="Décoché : aucune config atelier n'est créée pour la société (emplacements, types d'opération, postes). À réserver aux sociétés compta-only (ex : Flat Experts GmbH).",
    )

    # Emplacements moteurs
    engine_location_repair_id = fields.Many2one(
        "stock.location",
        string="Engines Under Repair Location",
        domain=[("usage", "=", "internal")],
        help="Emplacement où arrivent les moteurs à réparer (aujourd'hui le quai de réception).",
    )
    engine_location_reconditioned_id = fields.Many2one(
        "stock.location",
        string="Reconditioned Engines Location",
        domain=[("usage", "=", "internal")],
        help="Stock des moteurs reconditionnés (avant mise à disposition pour livraison).",
    )
    engine_location_deliverable_id = fields.Many2one(
        "stock.location",
        string="Deliverable Refurbished Engines Location",
        domain=[("usage", "=", "internal")],
        help="Stock des moteurs reconditionnés prêts à être livrés au client.",
    )
    # Sprint 14.85 (Augustin 2026-05-06) : engine_location_chariot_id DROPPÉ
    # car pointait vers location archivée 92. Helper de remplacement :
    # res.company._engine_default_chariot_fallback_location() (banc démontage).
    engine_location_scrap_id = fields.Many2one(
        "stock.location",
        string="Engine Scrap Location",
        # v19.0.31.0.9 : on cible désormais la location Scrap native Odoo
        # (usage='inventory'), pas une internal custom. Les stock.scrap
        # orders pointent automatiquement sur les locations usage='inventory'.
        domain=[("usage", "=", "inventory")],
        help="Emplacement de rebut natif Odoo (usage 'inventaire') où partent les pièces et moteurs mis au rebut. Sortie de valorisation.",
    )

    # ── Plan 01 Matching § 3.2 — 6 emplacements physiques atelier ──
    engine_location_disassembly_bench_id = fields.Many2one(
        "stock.location",
        string="Banc de démontage",
        domain=[("usage", "=", "internal")],
        help="Banc de démontage : moteur entier à l'arrivée, avant démontage.",
    )
    engine_location_sandblasting_id = fields.Many2one(
        "stock.location",
        string="Zone sablage",
        domain=[("usage", "=", "internal")],
        help="Zone sablage : chariot pendant l'opération de sablage.",
    )
    engine_location_magasin_id = fields.Many2one(
        "stock.location",
        string="Magasin moteur",
        domain=[("usage", "=", "internal")],
        help=(
            "Magasin atelier : chariot entre sablage et rectification, "
            "et entre rectification et fabrication."
        ),
    )
    # ── Sprint 14.81 (Augustin 2026-05-06) — pool magasin dynamique
    # Décision archi : les stocks "Neuf" sont en fait les stocks déjà
    # rectifiés. Donc plus de notion Neuf séparée. L'admin configure les
    # étagères magasin via les 2 champs custom posés sur stock.location
    # (engine_subassembly_type + engine_repair_state_target) depuis
    # Inventory > Configuration > Locations. Les 2 computed Many2many
    # ci-dessous calculent dynamiquement les pools "À rectifier" et
    # "Rectifiées / dispo" à partir des étagères filles du magasin.
    engine_location_to_repair_ids = fields.Many2many(
        "stock.location",
        string="Étagères magasin 'À rectifier'",
        compute="_compute_engine_location_pool_magasin_ids",
        help="Étagères du magasin marquées « À rectifier ». Calculé automatiquement, pas à saisir.",
    )
    engine_location_repaired_ids = fields.Many2many(
        "stock.location",
        string="Étagères magasin 'Rectifiées / dispo'",
        compute="_compute_engine_location_pool_magasin_ids",
        help="Étagères du magasin avec pièces dispo (marquées « Rectifié », ou typées sans état = kits achetés neufs). Calculé automatiquement.",
    )

    engine_location_rectification_id = fields.Many2one(
        "stock.location",
        string="Zone rectification",
        domain=[("usage", "=", "internal")],
        help="Zone rectification : chariot chez le rectifieur.",
    )
    engine_location_assembly_bench_id = fields.Many2one(
        "stock.location",
        string="Zone d'assemblage",
        domain=[("usage", "=", "internal")],
        ondelete="restrict",
        help=(
            "Zone d'assemblage : emplacement où le moteur est remonté en "
            "fin de cycle (configurable par l'administrateur)."
        ),
    )
    # ── v19.0.37.2.0 (Inc 1 refonte page blanche, P1) — emplacements cibles ──
    # Modèle "stock immobile" : le chariot reste dans UNE zone Atelier tout le
    # cycle (démontage/sablage/rectif/assemblage). Plus de déplacement cosmétique
    # entre Zone Sablage / Zone Rectification / Zone Fabrication. Les anciens
    # champs (disassembly_bench/sandblasting/rectification/assembly_bench) sont
    # conservés (rétrocompat) ; ils convergeront vers Atelier au moment du drop
    # des band-aids chariot (Inc 5). engine_location_atelier_id est la source de
    # vérité cible pour la zone de travail.
    engine_location_atelier_id = fields.Many2one(
        "stock.location",
        string="Atelier (zone unique)",
        domain=[("usage", "=", "internal")],
        help="Zone atelier unique où le chariot reste immobile pendant tout le "
             "cycle (démontage, sablage, rectification, assemblage).",
    )
    # ── v19.0.37.2.0 (Inc 1, P6 préparation Inc 4) — Rebut interne ──
    # Destination du transfert de scrap validé par le magasinier (picking
    # interne Atelier → Rebut). Distinct du Scrap natif (usage='inventory',
    # engine_location_scrap_id) qui sort de la valorisation : Rebut interne
    # garde la traçabilité d'un transfert magasinier avant éventuel scrap final.
    engine_location_rebut_id = fields.Many2one(
        "stock.location",
        string="Rebut (transfert magasinier)",
        domain=[("usage", "=", "internal")],
        help="Emplacement interne « Rebut » : destination des pièces verdict "
             "« à remplacer » lors du transfert validé par le magasinier. "
             "Différent du rebut natif (qui sort de la valorisation).",
    )
    # ── v19.0.38.0.0 (INC-1 refonte reconditionnement parallèle) ──
    # Emplacement de PRODUCTION (usage='production', NON valorisé) dédié au
    # sous-système engine.refurbish.*. La décomposition d'un moteur génère un
    # move CONSUME (moteur : stock → production = sortie de stock) puis N moves
    # PRODUCE (pièces : production → stock = entrée de stock). C'est cet
    # emplacement non valorisé (comme la location production native MRP) qui fait
    # que les SVL s'équilibrent (consume=OUT, produce=IN). Volontairement DISTINCT
    # de product.property_stock_production pour que le nettoyage du quant moteur
    # résiduel (recherche usage='production') soit déterministe et isolé.
    engine_location_production_id = fields.Many2one(
        "stock.location",
        string="Production moteur (reconditionnement)",
        domain=[("usage", "=", "production")],
        help="Emplacement virtuel de production (non valorisé) pivot de la "
             "décomposition : le moteur y sort du stock, ses pièces y entrent. "
             "Équilibre la valorisation comptable.",
    )

    # v19.0.31.0.23 (2026-05-23) : engine_location_reception_id DROPPÉ.
    # Decision user : fusion Zone Reception + Zone Valorisation.
    # Les moteurs arrivent direct en Zone Valorisation (via PT REC-MOT
    # default_dest = engine_location_disassembly_bench_id = 47).
    # Cf migrations/19.0.31.0.23/{pre,post}-migrate.py.
    engine_location_ready_to_deliver_id = fields.Many2one(
        "stock.location",
        string="Ready to Deliver Shelf",
        domain=[("usage", "=", "internal")],
        help="Étagère prêt à livrer : moteur assemblé, en attente de livraison.",
    )

    # Sprint 14.85 (Augustin 2026-05-06) : 2 champs DROPPÉS car pointaient
    # vers locations archivées (86 et 87). Remplacés par le pool dynamique
    # M2M `engine_location_to_repair_ids` / `engine_location_repaired_ids`
    # (computed via tags engine_subassembly_type +
    # engine_repair_state_target sur les étagères filles du magasin).
    # Helpers : `res.company._engine_qty_repaired_for_product` /
    # `_engine_qty_to_repair_for_product` /
    # `_engine_default_repaired_location` /
    # `_engine_default_to_repair_location`.
    engine_location_overflow_id = fields.Many2one(
        "stock.location",
        string="Stock d'attente — pièces en trop ES",
        domain=[("usage", "=", "internal")],
        help=(
            "Emplacement d'attente pour les pièces ES non utilisées en sortie "
            "d'assemblage (surplus, pièces équivalentes non montées)."
        ),
    )

    # ── Plan 04 Garantie §3.6 — paramètres société garantie M9 ──
    warranty_extension_default_months = fields.Integer(
        string="Extension garantie par défaut (mois)",
        default=0,
        help=(
            "Si > 0, à chaque clôture d'un dossier garantie le certificat est "
            "régénéré avec une extension de N mois (date de départ = aujourd'hui)."
        ),
    )
    warranty_emit_auto_on_warranty = fields.Boolean(
        string="Émission auto certificat sur dossier garantie",
        default=False,
        help=(
            "Si coché : un nouveau certificat M9 est généré automatiquement à la "
            "livraison d'un dossier garantie. Sinon (V1 : défaut), bouton manuel "
            "uniquement."
        ),
    )

    # Types de picking moteurs
    engine_picking_type_reception_id = fields.Many2one(
        "stock.picking.type",
        string="Picking Type: Engine Reception",
        help="Type d'opération utilisé pour la réception des moteurs à réparer.",
    )
    engine_picking_type_diagnostic_id = fields.Many2one(
        "stock.picking.type",
        string="Picking Type: Engine Diagnostic",
        help="Type d'opération utilisé pour le diagnostic moteur.",
    )
    engine_picking_type_conditionnement_id = fields.Many2one(
        "stock.picking.type",
        string="Picking Type: Engine Conditioning",
        help="Type d'opération utilisé pour le conditionnement moteur.",
    )
    engine_picking_type_es_refurbishing_id = fields.Many2one(
        "stock.picking.type",
        string="Picking Type: Standard Exchange Refurbishing",
        help="Type d'opération pour reconditionner l'ancien moteur du client en Échange Standard. Destination par défaut : le stock des moteurs reconditionnés.",
    )
    engine_picking_type_refurbished_delivery_id = fields.Many2one(
        "stock.picking.type",
        string="Picking Type: Refurbished Motor Delivery",
        help="Type d'opération de sortie pour livrer les moteurs reconditionnés au client.",
    )
    engine_picking_type_chariot_id = fields.Many2one(
        "stock.picking.type",
        string="Picking Type: Cart Movement",
        help="Type d'opération pour les mouvements internes vers/depuis le chariot.",
    )

    # ---------------------------
    # Computed pool magasin (Sprint 14.81 — décision Augustin 2026-05-06)
    # ---------------------------

    @api.depends("engine_location_magasin_id")
    def _compute_engine_location_pool_magasin_ids(self):
        """Calcule dynamiquement les pools magasin "À rectifier" /
        "Rectifiées / dispo" à partir des étagères filles du magasin.

        Critères :
          - to_repair  : étagères avec engine_repair_state_target='to_repair'
          - repaired   : étagères avec engine_repair_state_target='repaired'
            OU engine_subassembly_type renseigné sans repair_state_target
            (kits achat fournisseur, dispo direct)
        """
        Location = self.env["stock.location"]
        for company in self:
            if not company.engine_location_magasin_id:
                company.engine_location_to_repair_ids = False
                company.engine_location_repaired_ids = False
                continue
            domain_base = [
                ("id", "child_of", company.engine_location_magasin_id.id),
                ("usage", "=", "internal"),
            ]
            company.engine_location_to_repair_ids = Location.search(
                domain_base + [("engine_repair_state_target", "=", "to_repair")]
            )
            company.engine_location_repaired_ids = Location.search(
                domain_base
                + [
                    "|",
                    ("engine_repair_state_target", "=", "repaired"),
                    "&",
                    ("engine_subassembly_type", "!=", False),
                    ("engine_repair_state_target", "=", False),
                ]
            )

    # ---------------------------
    # Sprint 14.85 — helpers pool magasin dynamique (Augustin 2026-05-06)
    # Remplacent la lecture directe de engine_location_warehouse_ready_id /
    # engine_location_warehouse_to_repair_id (champs droppés en 14.85 car
    # pointaient vers des locations archivées en 14.84).
    # ---------------------------

    def _engine_qty_for_product_in_magasin(self, product, repair_states):
        """Retourne la qté de `product` dispo dans le sous-arbre Magasin moteur
        (lookup récursif via child_of), filtrée par `repair_state` du lot.

        Args:
            product: product.product (recordset singleton ou ID).
            repair_states: tuple/list de valeurs autorisées du
                stock.lot.repair_state (ex : ("none", "repaired") pour "prêt
                pour fab"). Un quant sans lot (tracking=none) est considéré
                comme repair_state="none" — donc inclus si "none" dans
                repair_states.
        Returns:
            float : somme des quantities des quants qui matchent.

        Sprint 14.92 → 19.0.31.0.10 : remplace l'ancienne logique pool tagué
        (engine_location_to_repair_ids / _repaired_ids) qui filtrait par tag
        d'étagère et ratait les pièces dans les étagères non taguées. La
        catégorisation passe au niveau du LOT (lot.repair_state) — plus
        robuste, couvre 100 % des pièces du BOM.
        """
        self.ensure_one()
        if not product or not self.engine_location_magasin_id:
            return 0.0
        Quant = self.env["stock.quant"]
        quants = Quant.search(
            [
                ("location_id", "child_of", self.engine_location_magasin_id.id),
                ("product_id", "=", product.id if hasattr(product, "id") else product),
                ("quantity", ">", 0),
            ]
        )
        total = 0.0
        allowed = set(repair_states)
        for q in quants:
            if q.lot_id:
                state = q.lot_id.repair_state or "none"
            else:
                state = "none"
            if state in allowed:
                total += q.quantity
        return total

    def _engine_qty_repaired_for_product(self, product):
        """Retourne la qté de `product` "prête pour fabrication" en magasin
        moteur : lots avec repair_state in {none, to_keep, repaired} OU
        quants sans lot (pièces achetées neuves).

        Sprint 19.0.31.0.10 : refonte du lookup. La sémantique conceptuelle
        "prêt pour fab" est conservée mais l'implémentation passe d'un
        filtrage par tag d'étagère (engine_location_repaired_ids) à un
        filtrage par état du lot (stock.lot.repair_state). Le sous-arbre
        complet du magasin est scanné en récursif.
        """
        return self._engine_qty_for_product_in_magasin(
            product, repair_states=("none", "to_keep", "repaired")
        )

    def _engine_qty_to_repair_for_product(self, product):
        """Retourne la qté de `product` "à rectifier avant fab" en magasin
        moteur : lots avec repair_state == "to_repair".

        Sprint 19.0.31.0.10 : refonte du lookup (voir
        _engine_qty_repaired_for_product).
        """
        return self._engine_qty_for_product_in_magasin(
            product, repair_states=("to_repair",)
        )

    def _engine_default_repaired_location(self):
        """Retourne 1 location représentative du pool "rectifiées / dispo"
        pour les usages qui ont besoin d'UN id (ex: source d'un stock.move).

        Préfère la 1ère étagère 'repaired' du M2M ; fallback sur le parent
        magasin si pool vide. Aucun raise pour ne pas casser les flows
        admin où le pool n'est pas encore configuré.
        """
        self.ensure_one()
        if self.engine_location_repaired_ids:
            return self.engine_location_repaired_ids[0]
        return self.engine_location_magasin_id or False

    def _engine_default_to_repair_location(self):
        """Pendant de _engine_default_repaired_location pour le pool 'to_repair'."""
        self.ensure_one()
        if self.engine_location_to_repair_ids:
            return self.engine_location_to_repair_ids[0]
        return self.engine_location_magasin_id or False

    def _engine_default_chariot_fallback_location(self):
        """Sprint 14.85 — remplace `engine_location_chariot_id` (droppé,
        pointait vers location archivée 92).

        Retourne une location safe pour poser un chariot vide (cas rare où
        un wizard verdict dispatche vers un chariot sans aucun quant). On
        prend le banc de démontage car c'est l'emplacement physique où le
        chariot vide est posé pendant l'opération de démontage.
        """
        self.ensure_one()
        return (
            self.engine_location_disassembly_bench_id
            or self.engine_location_magasin_id
            or False
        )

    def _engine_ensure_two_step_reception(self):
        """v19.0.38.116.0 (Augustin) — Réception ACHATS en 2 ÉTAPES : sépare la
        réception physique du colis (LOGISTICIEN : Fournisseur→Réception) du
        rangement (MAGASINIER : Réception→Stock, étagère via putaway). Deux rôles,
        deux validations.

        Idempotent ; ne bascule QUE si l'entrepôt est en one_step (respecte un
        choix client en 3-step). N'affecte PAS la réception MOTEUR client (picking
        type dédié REC-MOT, src=Customers, locations fixes) ni la fabrication
        (mrp_one_step). Société moteur uniquement (multi-company : ne touche pas
        Flat Experts)."""
        Warehouse = self.env["stock.warehouse"]
        for company in self:
            if hasattr(company, "_is_engine_company") and not company._is_engine_company():
                continue
            for wh in Warehouse.search([("company_id", "=", company.id)]):
                if wh.reception_steps == "one_step":
                    wh.reception_steps = "two_steps"

    def _get_engine_magasin_chariot_location(self):
        """v19.0.38.113.0 — Emplacement INTERNE où poser le chariot quand il
        arrive au magasin (tampon « CHARIOTS », pièces groupées sans putaway).

        v19.0.38.252.0 (Augustin) — la sous-loc « CHARIOTS » est TOUJOURS
        prioritaire, même si la racine magasin est interne. Avant : raccourci
        « racine internal → la renvoyer » (écrit quand la racine était une vue) ;
        or la racine est passée internal au fix v38.249 (validation transferts)
        → les retours post-sablage atterrissaient à la RACINE « Magasin moteur »
        au lieu du tampon CHARIOTS. Ordre : sous-loc CHARIOTS > racine si
        interne > 1ère sous-loc interne > vide.
        """
        self.ensure_one()
        magasin = self.engine_location_magasin_id
        if not magasin:
            return self.env["stock.location"]
        Location = self.env["stock.location"]
        sub = [
            ("id", "child_of", magasin.id),
            ("id", "!=", magasin.id),
            ("usage", "=", "internal"),
        ]
        return (
            Location.search(sub + [("name", "ilike", "chariot")], limit=1)
            or (magasin if magasin.usage == "internal" else Location.search(sub, limit=1))
            or self.env["stock.location"]
        )

    # ---------------------------
    # Public helpers (utilisées ailleurs)
    # ---------------------------

    def _get_engine_repair_location(self):
        """Retourne l'emplacement 'moteurs en réparation' de la compagnie.

        Idempotent : si la configuration n'existe pas encore, tente de la créer.
        """
        self.ensure_one()
        # Priorité au champ de compagnie
        if self.engine_location_repair_id:
            return self.engine_location_repair_id

        Location = self.env["stock.location"]
        # Fallback : recherche par flag technique
        location = Location.search(
            [
                ("company_id", "=", self.id),
                ("usage", "=", "internal"),
                ("is_engine_repair_location", "=", True),
            ],
            limit=1,
        )
        if location:
            # Mettre à jour le champ de compagnie pour les prochaines fois
            self.engine_location_repair_id = location.id
            return location

        # Tente de créer la configuration puis relance la recherche
        self._create_engine_stock_config()
        # Après création, le champ devrait être rempli, sinon recherche par flag
        if self.engine_location_repair_id:
            return self.engine_location_repair_id
        location = Location.search(
            [
                ("company_id", "=", self.id),
                ("usage", "=", "internal"),
                ("is_engine_repair_location", "=", True),
            ],
            limit=1,
        )
        if location:
            self.engine_location_repair_id = location.id
        return location

    def _get_engine_reconditioned_location(self):
        """Retourne l'emplacement 'moteurs reconditionnés' de la compagnie."""
        self.ensure_one()
        # Priorité au champ de compagnie
        if self.engine_location_reconditioned_id:
            return self.engine_location_reconditioned_id

        Location = self.env["stock.location"]
        # Fallback : recherche par flag technique
        location = Location.search(
            [
                ("company_id", "=", self.id),
                ("usage", "=", "internal"),
                ("is_engine_reconditioned_location", "=", True),
            ],
            limit=1,
        )
        if location:
            # Mettre à jour le champ de compagnie pour les prochaines fois
            self.engine_location_reconditioned_id = location.id
            return location

        self._create_engine_stock_config()
        # Après création, le champ devrait être rempli, sinon recherche par flag
        if self.engine_location_reconditioned_id:
            return self.engine_location_reconditioned_id
        location = Location.search(
            [
                ("company_id", "=", self.id),
                ("usage", "=", "internal"),
                ("is_engine_reconditioned_location", "=", True),
            ],
            limit=1,
        )
        if location:
            self.engine_location_reconditioned_id = location.id
        return location

    def _get_engine_deliverable_location(self):
        """Retourne l'emplacement 'moteurs reconditionnés livrables' de la compagnie."""
        self.ensure_one()
        if self.engine_location_deliverable_id:
            return self.engine_location_deliverable_id

        Location = self.env["stock.location"]
        location = Location.search(
            [
                ("company_id", "=", self.id),
                ("usage", "=", "internal"),
                ("is_engine_deliverable_location", "=", True),
            ],
            limit=1,
        )
        if location:
            self.engine_location_deliverable_id = location.id
            return location

        self._create_engine_stock_config()
        if self.engine_location_deliverable_id:
            return self.engine_location_deliverable_id
        location = Location.search(
            [
                ("company_id", "=", self.id),
                ("usage", "=", "internal"),
                ("is_engine_deliverable_location", "=", True),
            ],
            limit=1,
        )
        if location:
            self.engine_location_deliverable_id = location.id
        return location

    # Sprint 14.85 : _get_engine_chariot_location() supprimé (champ
    # engine_location_chariot_id droppé). Remplacé par
    # `_engine_default_chariot_fallback_location()` ci-dessus.

    def _get_engine_scrap_location(self):
        """Retourne l'emplacement 'Engine Scrap' de la compagnie.

        v19.0.31.0.9 : on cible désormais la location native Odoo de scrap
        (usage='inventory'), avec un fallback name='Scrap' si le flag custom
        n'est pas encore posé. Drop du duplicate internal historique.
        """
        self.ensure_one()
        if self.engine_location_scrap_id:
            return self.engine_location_scrap_id

        location = self._get_native_scrap_location()
        if location:
            # Pose le flag custom + cache sur la company. Idempotent.
            if not location.is_engine_scrap_location:
                location.sudo().write({"is_engine_scrap_location": True})
            self.engine_location_scrap_id = location.id
            return location

        # Si Odoo n'a même pas créé son Scrap natif (cas extrême : company
        # toute neuve), on déclenche la config full puis on retente.
        self._create_engine_stock_config()
        if self.engine_location_scrap_id:
            return self.engine_location_scrap_id
        location = self._get_native_scrap_location()
        if location:
            if not location.is_engine_scrap_location:
                location.sudo().write({"is_engine_scrap_location": True})
            self.engine_location_scrap_id = location.id
        return location

    def _get_native_scrap_location(self):
        """Retourne la location Scrap native Odoo de la compagnie courante.

        Stratégie de recherche (du plus spécifique au plus permissif) :
          1. (company_id, usage='inventory', scrap_location=True)
             — Odoo 19 expose `scrap_location` Boolean sur stock.location ;
          2. fallback (company_id, usage='inventory', name='Scrap')
             — au cas où le field `scrap_location` aurait été renommé/dropé
             dans une version future.
        """
        self.ensure_one()
        Location = self.env["stock.location"]
        # Détection runtime du champ pour rester robuste cross-versions.
        if "scrap_location" in Location._fields:
            loc = Location.search(
                [
                    ("company_id", "=", self.id),
                    ("usage", "=", "inventory"),
                    ("scrap_location", "=", True),
                ],
                limit=1,
            )
            if loc:
                return loc
        return Location.search(
            [
                ("company_id", "=", self.id),
                ("usage", "=", "inventory"),
                ("name", "=", "Scrap"),
            ],
            limit=1,
        )

    def _get_engine_atelier_location(self):
        """v19.0.37.2.0 (Inc 1, P1) — Zone Atelier unique (immobile).

        Idempotent : crée `CHKEN/Stock/Atelier` (interne, sous le stock racine)
        si le champ n'est pas encore renseigné. C'est la zone cible où le chariot
        reste immobile tout le cycle. Fallback historique : banc de démontage.
        """
        self.ensure_one()
        if self.engine_location_atelier_id:
            return self.engine_location_atelier_id
        warehouse = self.env["stock.warehouse"].search(
            [("company_id", "=", self.id)], order="sequence,id", limit=1,
        )
        if not warehouse:
            return self.engine_location_disassembly_bench_id or False
        Location = self.env["stock.location"]
        loc = Location.search([
            ("company_id", "=", self.id),
            ("usage", "=", "internal"),
            ("name", "=", "Atelier"),
            ("location_id", "=", warehouse.lot_stock_id.id),
        ], limit=1)
        if not loc:
            loc = Location.create({
                "name": "Atelier",
                "usage": "internal",
                "location_id": warehouse.lot_stock_id.id,
                "company_id": self.id,
                "active": True,
            })
        self.engine_location_atelier_id = loc.id
        return loc

    def _get_engine_rebut_location(self):
        """v19.0.37.2.0 (Inc 1, P6) — Emplacement interne « Rebut ».

        Idempotent : crée `CHKEN/Stock/Rebut` (interne) si absent. Destination du
        transfert de scrap validé par le magasinier (Inc 4). Distinct du Scrap
        natif (usage='inventory').
        """
        self.ensure_one()
        if self.engine_location_rebut_id:
            return self.engine_location_rebut_id
        warehouse = self.env["stock.warehouse"].search(
            [("company_id", "=", self.id)], order="sequence,id", limit=1,
        )
        if not warehouse:
            return False
        Location = self.env["stock.location"]
        loc = Location.search([
            ("company_id", "=", self.id),
            ("usage", "=", "internal"),
            ("name", "=", "Rebut"),
            ("location_id", "=", warehouse.lot_stock_id.id),
        ], limit=1)
        if not loc:
            loc = Location.create({
                "name": "Rebut",
                "usage": "internal",
                "location_id": warehouse.lot_stock_id.id,
                "company_id": self.id,
                "active": True,
            })
        self.engine_location_rebut_id = loc.id
        return loc

    def _get_engine_production_location(self):
        """v19.0.38.0.0 (INC-1 refonte reconditionnement parallèle) —
        Emplacement de PRODUCTION (usage='production') du sous-système custom.

        Idempotent : retourne le champ s'il est posé, sinon cherche
        (company_id, usage='production', name='Production moteur') puis crée la
        location si absente. Le PARENT est le `view_location_id` de l'entrepôt
        (racine usage='view'), JAMAIS `lot_stock_id` (interne) : une location de
        production sous le stock interne fausserait le stock disponible. usage=
        'production' est natif à `stock` (la location production MRP fonctionne
        ainsi) : non valorisée, elle permet aux SVL de s'équilibrer quand on
        consomme le moteur (OUT) et produit ses pièces (IN).

        Returns:
            stock.location | False (False si aucun entrepôt pour la société).
        """
        self.ensure_one()
        if self.engine_location_production_id:
            return self.engine_location_production_id
        warehouse = self.env["stock.warehouse"].search(
            [("company_id", "=", self.id)], order="sequence,id", limit=1,
        )
        if not warehouse:
            return False
        Location = self.env["stock.location"]
        # Parent = racine 'view' de l'entrepôt (pas le stock interne).
        parent = warehouse.view_location_id or warehouse.lot_stock_id.location_id
        loc = Location.search([
            ("company_id", "=", self.id),
            ("usage", "=", "production"),
            ("name", "=", "Production moteur"),
        ], limit=1)
        if not loc:
            loc = Location.create({
                "name": "Production moteur",
                "usage": "production",
                "location_id": parent.id if parent else False,
                "company_id": self.id,
                "active": True,
            })
        self.engine_location_production_id = loc.id
        return loc

    def _get_engine_workcenter(self, code, name=None):
        """v19.0.38.1.0 (INC-2 refonte) — Poste de travail custom
        (engine.workcenter) de la société, get-or-create idempotent par `code`.
        Remplace mrp.workcenter pour le sous-système reconditionnement (cf
        feedback_refonte_zero_mrp_build_own). Lazy : créé à la 1ère opération qui
        en a besoin, renommable ensuite en UI.

        Args:
            code (str): code court du poste (ex. "DEM", "RECT").
            name (str): libellé à la création (défaut = code).

        Returns:
            engine.workcenter
        """
        self.ensure_one()
        WC = self.env["engine.workcenter"]
        wc = WC.search([
            ("company_id", "=", self.id), ("code", "=", code),
        ], limit=1)
        if not wc:
            # sudo : la création crée une resource.resource (resource.mixin) —
            # un opérateur lambda n'a pas forcément le droit create dessus.
            # with_company(self) : le calendrier par défaut (resource.mixin lit
            # env.company.resource_calendar_id) doit être celui de CETTE société,
            # sinon contrainte _check_company (calendrier d'une autre société).
            op_type = _ENGINE_WORKCENTER_OPERATION_TYPE.get(code)
            wc = WC.sudo().with_company(self).create(dict({
                "code": code,
                "name": _ENGINE_WORKCENTER_NAME.get(code) or name or code,
                "company_id": self.id,
                "operation_type": op_type,
            # v19.0.38.138.0 — défauts « flux desservis » dérivés du type d'étape
            # (ES s'arrête au sablage, fab magasin saute le démontage). Routing
            # par flux paramétrable sur le poste, hérité par toutes les BOM.
            }, **WC._engine_default_flow_flags(op_type)))
        # v19.0.38.187.0 (Inc A — refonte zones) — le poste est re-couplé 1:1 à sa
        # zone de stock (champ location_id ré-ajouté). On la pose selon le type
        # d'étape si elle est vide (idempotent : n'écrase pas un choix manuel).
        if not wc.location_id:
            wc._engine_default_zone_location()
        return wc

    def _engine_resolve_magasin_shelf(self, subassembly_type, target_state):
        """v19.0.37.2.0 (Inc 1 refonte, ES-H1) — Résout l'étagère magasin cible
        pour une pièce, par type de sous-ensemble + état repair_state cible
        (putaway par verdict). Réutilisable par le post-sablage ES (les pièces
        reprises par CHKEN partent en pool magasin selon leur verdict).

        Args:
            subassembly_type (str): valeur stock.location.engine_subassembly_type
                (bloc/culasse/vilebrequin/kit_*/chemises).
            target_state (str): 'to_repair' ou 'repaired' (verdict).

        Returns:
            stock.location | False — l'étagère taguée la plus spécifique, sinon
            le pool repaired/to_repair, sinon le magasin racine.
        """
        self.ensure_one()
        if not self.engine_location_magasin_id:
            return False
        Location = self.env["stock.location"]
        base = [
            ("id", "child_of", self.engine_location_magasin_id.id),
            ("usage", "=", "internal"),
        ]
        if subassembly_type:
            shelf = Location.search(base + [
                ("engine_subassembly_type", "=", subassembly_type),
                ("engine_repair_state_target", "=", target_state),
            ], limit=1) or Location.search(base + [
                ("engine_subassembly_type", "=", subassembly_type),
            ], limit=1)
            if shelf:
                return shelf
        if target_state == "to_repair":
            return self._engine_default_to_repair_location()
        return self._engine_default_repaired_location()

    def _get_engine_picking_type(self, sequence_code, code=None):
        """Retourne un type de picking moteur pour la compagnie courante.

        Recherche par `sequence_code` et entrepôt de la compagnie.
        Idempotent : tente de créer la configuration si rien n'est trouvé.
        """
        self.ensure_one()
        PickingType = self.env["stock.picking.type"]
        domain = [
            ("sequence_code", "=", sequence_code),
            ("warehouse_id.company_id", "=", self.id),
        ]
        if code:
            domain.append(("code", "=", code))

        picking_type = PickingType.search(domain, limit=1)
        if picking_type:
            return picking_type

        # Créer la configuration puis relancer la recherche
        self._create_engine_stock_config()
        picking_type = PickingType.search(domain, limit=1)
        return picking_type

    def _get_engine_reception_picking_type(self):
        """Type de picking 'Réception moteurs à réparer'."""
        self.ensure_one()
        # Priorité au champ de compagnie
        if self.engine_picking_type_reception_id:
            return self.engine_picking_type_reception_id
        # Fallback : recherche par sequence_code (aide interne)
        picking_type = self._get_engine_picking_type(
            "REC-MOT", code="incoming")
        if picking_type:
            # Mettre à jour le champ de compagnie pour les prochaines fois
            self.engine_picking_type_reception_id = picking_type.id
        return picking_type

    def _get_engine_diagnostic_picking_type(self):
        """Type de picking 'Cycle moteur' (ex 'Diagnostic moteur').

        v19.0.31.0.44 : le PT legacy DIAG-MOT (sequence_code) a été DROPPÉ
        en v31.0.21 (bascule PT 13 → PT 88). On cherche désormais en
        priorité le PT 88 'Cycle moteur' (sequence_code='OF', code='mrp_operation')
        qui porte tout le cycle MO Matching.
        """
        self.ensure_one()
        # Priorité au champ de compagnie (peut pointer sur l'ancien DIAG-MOT
        # ou directement sur le nouveau PT 88 'OF').
        if self.engine_picking_type_diagnostic_id and self.engine_picking_type_diagnostic_id.active:
            return self.engine_picking_type_diagnostic_id
        # v31.0.44 : on cherche d'abord OF (PT 88), puis fallback DIAG-MOT legacy.
        PickingType = self.env["stock.picking.type"]
        warehouse = self.env["stock.warehouse"].search(
            [("company_id", "=", self.id)], limit=1,
        )
        if warehouse:
            picking_type = PickingType.search([
                ("sequence_code", "=", "OF"),
                ("code", "=", "mrp_operation"),
                ("warehouse_id", "=", warehouse.id),
                ("active", "=", True),
            ], limit=1)
            if picking_type:
                self.engine_picking_type_diagnostic_id = picking_type.id
                return picking_type
        # Fallback ultime : le getter générique qui peut déclencher la création
        # legacy. Skip si la création est cassée par un picking_template
        # obsolète (cf KeyError 'chariot' v31.0.44).
        try:
            picking_type = self._get_engine_picking_type(
                "DIAG-MOT", code="mrp_operation")
        except KeyError as exc:
            _logger.warning(
                "[v31.0.44] _get_engine_diagnostic_picking_type fallback "
                "_create_engine_stock_config KeyError %s — ignored (PT legacy).",
                exc,
            )
            return False
        if picking_type:
            self.engine_picking_type_diagnostic_id = picking_type.id
        return picking_type

    def _get_engine_conditionnement_picking_type(self):
        """Type de picking 'Conditionnement moteur'."""
        self.ensure_one()
        # Priorité au champ de compagnie
        if self.engine_picking_type_conditionnement_id:
            return self.engine_picking_type_conditionnement_id
        # Fallback : recherche par sequence_code (aide interne)
        picking_type = self._get_engine_picking_type(
            "COND-MOT", code="mrp_operation")
        if picking_type:
            # Mettre à jour le champ de compagnie pour les prochaines fois
            self.engine_picking_type_conditionnement_id = picking_type.id
        return picking_type

    def _get_engine_es_refurbishing_picking_type(self):
        """Type de picking 'Standard Exchange refurbishing'."""
        self.ensure_one()
        if self.engine_picking_type_es_refurbishing_id:
            return self.engine_picking_type_es_refurbishing_id
        picking_type = self._get_engine_picking_type(
            "ESREF-MOT", code="mrp_operation")
        if picking_type:
            self.engine_picking_type_es_refurbishing_id = picking_type.id
        return picking_type

    def _get_engine_refurbished_delivery_picking_type(self):
        """Type de picking 'Refurbished Motor Delivery'."""
        self.ensure_one()
        if self.engine_picking_type_refurbished_delivery_id:
            return self.engine_picking_type_refurbished_delivery_id
        picking_type = self._get_engine_picking_type(
            "DLV-MOT", code="outgoing")
        if picking_type:
            self.engine_picking_type_refurbished_delivery_id = picking_type.id
        return picking_type

    def _get_engine_chariot_picking_type(self):
        """Type de picking 'Mouvement chariot fabrication'."""
        self.ensure_one()
        if self.engine_picking_type_chariot_id:
            return self.engine_picking_type_chariot_id
        picking_type = self._get_engine_picking_type(
            "CHAR-MOT", code="internal")
        if picking_type:
            self.engine_picking_type_chariot_id = picking_type.id
        return picking_type

    def _get_engine_refurbish_picking_type(self):
        """Type d'opération natif « Reconditionnement » (code refurbish).

        Ancre l'OF engine.refurbish.order côté Inventaire : c'est l'équivalent
        que mrp fournissait via le PT `mrp_operation` « Cycle moteur », disparu
        au drop mrp (son ondelete l'a rebasculé en internal+inactif). Idempotent :
        get-or-create par (code refurbish, entrepôt de la compagnie)."""
        self.ensure_one()
        PickingType = self.env["stock.picking.type"]
        # Société non-moteur (ex Flat Experts) : pas d'ancre reconditionnement.
        # On sort AVANT les helpers d'emplacement (qui créent en lazy) pour
        # éviter pollution + crossover multi-société (_check_company).
        if "engine_workshop_enabled" in self._fields and not self.engine_workshop_enabled:
            return PickingType.browse()
        warehouse = self.env["stock.warehouse"].search(
            [("company_id", "=", self.id)], order="sequence,id", limit=1,
        )
        if not warehouse:
            return PickingType.browse()
        # Recherche par sequence_code (marqueur stable, comme les autres getters
        # PT du repo) et PAS par code='refurbish' seul : un orphelin repair
        # (xmlid repair.picking_type_warehouse0_repair) partageait ce code.
        existing = PickingType.search([
            ("sequence_code", "=", "RECOND"),
            ("warehouse_id", "=", warehouse.id),
        ], limit=1)
        if existing:
            return existing
        src = self._get_engine_atelier_location() or warehouse.lot_stock_id
        dest = self._get_engine_reconditioned_location() or warehouse.lot_stock_id
        # Défense en profondeur anti-crossover : ne créer que si les emplacements
        # sont de CETTE société (les helpers peuvent renvoyer les emplacements
        # CHKEN même appelés sur une autre société → _check_company planterait).
        for loc in (src, dest):
            if loc.company_id and loc.company_id != self:
                return PickingType.browse()
        # with_company(self) + company_id explicite : sinon le PT défaulte sur
        # env.company (souvent Flat Experts en post-migrate/headless) alors que
        # entrepôt + emplacements + séquence sont CHKEN → _check_company planterait.
        return PickingType.with_company(self).create({
            "name": _("Reconditionnement"),
            "code": "refurbish",
            "sequence_code": "RECOND",
            "company_id": self.id,
            "warehouse_id": warehouse.id,
            "default_location_src_id": src.id,
            "default_location_dest_id": dest.id,
            # Emplacements spéciaux recond (repair-style) seedés depuis les
            # pointeurs société existants (legacy onglet masqué).
            "engine_location_scrap_id": self.engine_location_scrap_id.id or False,
            "engine_location_magasin_id": self.engine_location_magasin_id.id or False,
            "engine_location_overflow_id": self.engine_location_overflow_id.id or False,
        })

    def _ensure_engine_refurbish_route(self, warehouse):
        """v19.0.38.23.3 — Route + règle de FABRICATION MAGASIN (make-to-stock).

        Remplace la route mrp « Fabriquer » morte (désinstallation mrp). Une règle
        `action='refurbish'` qui, au déclenchement d'un besoin (règle de réappro /
        orderpoint, ou MTO), crée un `engine.refurbish.order` 'magasin_batch' au
        lieu d'un achat. Ainsi un moteur n'est JAMAIS « acheté » : il est fabriqué
        depuis le stock magasin, et la cascade BOM en découle.

        Get-or-create idempotent, multi-société-safe. **Self-provisionné à
        l'install** (appelé par `_create_engine_stock_config`, lui-même appelé par
        le post_init_hook) + rejoué en migration pour l'existant.

        Returns:
            stock.route | False
        """
        self.ensure_one()
        if not self.engine_workshop_enabled:
            return False
        Route = self.env["stock.route"]
        Rule = self.env["stock.rule"]
        route_name = _("Reconditionnement (fabrication magasin)")
        route = Route.search([
            ("company_id", "=", self.id), ("name", "=", route_name),
        ], limit=1)
        if not route:
            route = Route.with_company(self).create({
                "name": route_name,
                "company_id": self.id,
                "product_selectable": True,
                "product_categ_selectable": True,
                "sequence": 5,
            })
        pt = self._get_engine_refurbish_picking_type()
        prod = self._get_engine_production_location()
        stock = warehouse.lot_stock_id
        if not (pt and prod and stock):
            return route
        # Anti-crossover multi-société : n'utiliser que des records de CETTE société.
        for rec in (pt, prod):
            if rec.company_id and rec.company_id != self:
                return route
        rule = Rule.search([
            ("route_id", "=", route.id), ("action", "=", "refurbish"),
            ("warehouse_id", "=", warehouse.id),
        ], limit=1)
        if not rule:
            Rule.with_company(self).create({
                "name": _("Reconditionner le moteur"),
                "route_id": route.id,
                "action": "refurbish",
                "location_src_id": prod.id,        # contrepartie virtuelle (186)
                "location_dest_id": stock.id,      # le moteur fini rejoint le stock
                "picking_type_id": pt.id,          # PT « Reconditionnement » (refurbish)
                "procure_method": "make_to_order",
                "warehouse_id": warehouse.id,
                "company_id": self.id,
            })
        return route

    def _ensure_refurbish_route_on_subassemblies(self):
        """v19.0.38.164.0 (Lot 3B-2) — Pose la route de reconditionnement
        (fabrication magasin) sur les SOUS-ENSEMBLES sérialisés rectifiables de
        cette société, s'ils ne la portent pas déjà.

        Fondation des futurs sous-OF de rectification : un sous-ensemble NORMAL
        sérialisé (Culasse-asm B1 386 / B2 387 / Short-bloc 983) doit porter une
        route refurbish pour qu'un besoin (MTO au Go client, MTS via orderpoint)
        puisse tirer un engine.refurbish.order dessus. CE LOT ne crée AUCUN
        sous-OF — il pose seulement la route (pré-requis dormant).

        Critère d'un sous-ensemble rectifiable (data-driven, zéro id en dur) :
          - `tracking == 'serial'` ET `is_storable`, ET
          - possède une `engine.bom` NORMAL (sous-ensemble réel, pas un kit
            phantom), ET
          - soit son template porte `engine_rectif_mode` (Culasse / Bloc /
            Vilo — couvre 386/387), soit il apparaît comme nœud NORMAL
            sérialisé d'une BOM carrier (index serial-subassembly — couvre le
            short-bloc 983 qui n'a pas de rectif_mode).

        Idempotent (route déjà présente → no-op). Self-provisionné à l'install
        (appelé par `_create_engine_stock_config`) + rejoué en migration
        backfill (cf feedback_module_self_provision_install). Sans effet sur le
        flux inline existant : poser une route ne déclenche rien tant qu'aucun
        besoin (orderpoint / MTO) ne la sollicite — et 386/387/983 n'ont aucun
        orderpoint (vérifié staging 2026-06-08).

        Returns:
            product.product recordset — les sous-ensembles touchés (route ajoutée).
        """
        self.ensure_one()
        Product = self.env["product.product"]
        if not self.engine_workshop_enabled:
            return Product.browse()
        warehouse = self.env["stock.warehouse"].search(
            [("company_id", "=", self.id)], order="sequence,id", limit=1,
        )
        if not warehouse:
            return Product.browse()
        route = self._ensure_engine_refurbish_route(warehouse)
        if not route:
            return Product.browse()

        Bom = self.env["engine.bom"]
        # Tous les sous-ensembles sérialisables stockables de la société porteurs
        # d'une engine.bom NORMAL.
        candidates = Product.search([
            ("tracking", "=", "serial"),
            ("is_storable", "=", True),
            "|", ("company_id", "=", self.id), ("company_id", "=", False),
        ])
        targets = Product.browse()
        # (a) Sous-ensembles NORMAL sérialisés exposés par les BOM carrier
        #     (index serial-subassembly) — couvre le short-bloc sans rectif_mode.
        normal_boms = Bom.search([
            ("type", "=", "normal"),
            "|", ("company_id", "=", self.id), ("company_id", "=", False),
        ])
        serial_sub_ids = set()
        for bom in normal_boms:
            try:
                serial_sub_ids.update(
                    p.id for p in bom._build_leaf_to_serial_subassembly_index().values()
                )
            except Exception:  # noqa: BLE001
                _logger.exception(
                    "[38.164] index serial-subassembly KO sur BOM %s — ignorée.",
                    bom.id,
                )
        for product in candidates:
            tmpl = product.product_tmpl_id
            has_normal_bom = bool(Bom._engine_bom_find(
                product, company_id=self.id,
            ).filtered(lambda b: b.type == "normal"))
            if not has_normal_bom:
                continue
            # (b) rectif_mode set OU repéré comme nœud sérialisé d'une carrier BOM.
            if tmpl.engine_rectif_mode or product.id in serial_sub_ids:
                targets |= product

        touched = Product.browse()
        for product in targets:
            if route not in product.route_ids:
                product.route_ids = [(4, route.id)]
                touched |= product
        if touched:
            _logger.info(
                "[38.164] Route reconditionnement posée sur %s sous-ensemble(s) "
                "rectifiable(s) : %s.",
                len(touched), touched.mapped("default_code"),
            )
        else:
            _logger.info(
                "[38.164] Sous-ensembles rectifiables : route déjà présente "
                "(rien à poser).",
            )
        return touched

    def _ensure_engine_simple_fab_orderpoint(self, product, warehouse):
        """v19.0.38.166.0 (Lot B) — Crée (idempotent) un point de commande
        (stock.warehouse.orderpoint) pour une pièce de FABRICATION SIMPLE
        (engine.bom.is_simple_fabrication=True : chemise / guide / vis usiné
        depuis matière) afin que le réapprovisionnement par FABRICATION MAGASIN
        se déclenche automatiquement.

        PROBLÈME RÉSOLU : sans orderpoint, ces pièces n'ont jamais de stock
        (jamais achetées, jamais fabriquées d'avance). Quand le rectifieur les
        pose (wizard pièces optionnelles), le picking magasin tire une quantité
        0 (rien en stock, aucun réappro armé) → échec muet. L'orderpoint, posé
        sur la route Reconditionnement (fabrication magasin), arme un besoin :
        dès que l'on-hand passe sous le min, le planificateur tire un
        engine.refurbish.order 'magasin_batch' (fab depuis matière), PAS un
        achat.

        CHOIX min/max = 2 / 6 (et NON 0/0) — ASSUMÉ et documenté :
          - Un orderpoint min=0/max=0 EXISTE mais ne déclenche JAMAIS de
            réappro (on-hand=0 n'est pas < 0) → il ne corrige PAS le picking
            qty=0, donc raterait l'objectif même du Lot B.
          - min=2 garde un petit tampon de pièces usinées prêtes (consommées à
            l'unité à la rectif), max=6 borne la fabrication d'avance. Valeurs
            volontairement basses et FACILEMENT ajustables par le client dans
            l'écran Réapprovisionnement (Inventaire > Produits > Règles de
            réappro) — c'est une amorce raisonnable, pas une politique figée.

        Get-or-create idempotent (contrainte native unique
        product_id/location_id/company_id). Multi-société-safe. Sans effet sur
        le flux nominal (poser un orderpoint ne consomme rien ; il n'arme qu'un
        besoin de réappro).

        Args:
            product (product.product): la pièce de fabrication simple.
            warehouse (stock.warehouse): l'entrepôt de la société.

        Returns:
            stock.warehouse.orderpoint | False
        """
        self.ensure_one()
        if not self.engine_workshop_enabled:
            return False
        if not product or not warehouse:
            return False
        Orderpoint = self.env["stock.warehouse.orderpoint"]
        location = warehouse.lot_stock_id
        if not location:
            return False
        existing = Orderpoint.with_context(active_test=False).search([
            ("product_id", "=", product.id),
            ("location_id", "=", location.id),
            ("company_id", "=", self.id),
        ], limit=1)
        if existing:
            return existing
        route = self._ensure_engine_refurbish_route(warehouse)
        vals = {
            "product_id": product.id,
            "warehouse_id": warehouse.id,
            "location_id": location.id,
            "company_id": self.id,
            "product_min_qty": 2.0,
            "product_max_qty": 6.0,
        }
        # Route Reconditionnement (fabrication magasin) explicite → le réappro
        # tire un engine.refurbish.order, pas un achat. Si elle manque (cas
        # dégradé), on laisse Odoo résoudre la route depuis le produit.
        if route:
            vals["route_id"] = route.id
        return Orderpoint.with_company(self).create(vals)

    def _ensure_engine_simple_fab_orderpoints(self):
        """v19.0.38.166.0 (Lot B) — Boucle : arme un orderpoint de fabrication
        magasin sur CHAQUE produit de fabrication simple
        (engine.bom.is_simple_fabrication=True) de la société.

        Self-provisionné à l'install (appelé par `_create_engine_stock_config`)
        + rejoué en migration backfill (cf feedback_module_self_provision_install).
        Idempotent. No-op si l'atelier moteur n'est pas activé. NE SEED AUCUNE
        nomenclature : le catalogue BOM est data client ; ce helper ne fait que
        fournir le MÉCANISME de réappro sur les pièces déjà marquées
        is_simple_fabrication par le client.

        Returns:
            stock.warehouse.orderpoint recordset — orderpoints garantis présents.
        """
        self.ensure_one()
        Orderpoint = self.env["stock.warehouse.orderpoint"]
        if not self.engine_workshop_enabled:
            return Orderpoint.browse()
        warehouse = self.env["stock.warehouse"].search(
            [("company_id", "=", self.id)], order="sequence,id", limit=1,
        )
        if not warehouse:
            return Orderpoint.browse()
        Bom = self.env["engine.bom"]
        Product = self.env["product.product"]
        simple_boms = Bom.search([
            ("is_simple_fabrication", "=", True),
            "|", ("company_id", "=", self.id), ("company_id", "=", False),
        ])
        # Résolution des variantes concrètes : product_id précis si renseigné,
        # sinon toutes les variantes du template porteur de la BOM.
        products = Product.browse()
        for bom in simple_boms:
            if bom.product_id:
                products |= bom.product_id
            elif bom.product_tmpl_id:
                products |= bom.product_tmpl_id.product_variant_ids
        result = Orderpoint.browse()
        for product in products:
            op = self._ensure_engine_simple_fab_orderpoint(product, warehouse)
            if op:
                result |= op
        if result:
            _logger.info(
                "[38.166] Orderpoint(s) fabrication simple garanti(s) sur %s "
                "pièce(s) : %s.",
                len(result), result.mapped("product_id.default_code"),
            )
        return result

    # ---------------------------
    # Création / configuration
    # ---------------------------

    @api.model_create_multi
    def create(self, vals_list):
        companies = super().create(vals_list)
        # Tente de générer la configuration stock moteur pour chaque nouvelle compagnie.
        # Si les entrepôts ne sont pas encore créés, la méthode est inoffensive
        # et pourra être rappelée plus tard via les helpers.
        companies._create_engine_stock_config()
        return companies

    def _create_engine_stock_config(self):
        """Crée (ou complète) la configuration stock moteur pour chaque compagnie.

        - Emplacements moteurs (réparation / reconditionné) par compagnie.
        - Types de picking moteurs par entrepôt principal de la compagnie.
        Méthode idempotente : peut être appelée plusieurs fois sans créer de doublons.
        """
        Warehouse = self.env["stock.warehouse"]

        # Références modèles : compagnie / entrepôt principal
        ref_company = self.env.ref(
            "base.main_company", raise_if_not_found=False)
        if not ref_company:
            ref_company = self.env.company
        ref_warehouse = Warehouse.search(
            [("company_id", "=", ref_company.id)], order="sequence,id", limit=1
        )

        fr_country = self.env.ref("base.fr", raise_if_not_found=False)
        for company in self:
            # Skip société compta-only (Flat Experts GmbH ou autre non-FR)
            if not company.engine_workshop_enabled:
                _logger.info(
                    "Company %s has engine_workshop_enabled=False; skipping engine stock config.",
                    company.name,
                )
                continue
            if fr_country and company.country_id and company.country_id != fr_country:
                _logger.info(
                    "Company %s country=%s is not France; skipping engine stock config.",
                    company.name,
                    company.country_id.code,
                )
                continue

            warehouse = Warehouse.search(
                [("company_id", "=", company.id)], order="sequence,id", limit=1
            )
            if not warehouse:
                _logger.warning(
                    "No warehouse found for company %s, "
                    "engine stock configuration not generated.",
                    company.name,
                )
                continue

            locations = company._ensure_engine_locations_for_company(warehouse)
            if not locations:
                continue
            company._ensure_engine_picking_types_for_company(
                warehouse=warehouse,
                ref_warehouse=ref_warehouse,
                locations=locations,
            )
            # v19.0.38.23.3 : route + règle de fabrication magasin (make-to-stock)
            # — self-provisionnée à l'install au même titre que locations + PT.
            company._ensure_engine_refurbish_route(warehouse)
            # v19.0.38.164.0 (Lot 3B-2) : pose la route refurbish sur les
            # sous-ensembles sérialisés rectifiables (Culasse-asm B1/B2,
            # Short-bloc) — pré-requis dormant des futurs sous-OF de
            # rectification. Aucun sous-OF créé ici ; sans orderpoint, poser la
            # route ne déclenche rien (l'inline rectif reste 100% actif).
            company._ensure_refurbish_route_on_subassemblies()
            # v19.0.38.166.0 (Lot B) : orderpoints de fabrication magasin sur
            # les pièces de fabrication simple (chemises/guides/vis usinés
            # depuis matière) — sans ça, leur picking magasin tire qty 0 (rien
            # en stock, aucun réappro armé) quand le rectifieur les pose.
            # Mécanisme seulement (aucune BOM seedée : catalogue = data client).
            company._ensure_engine_simple_fab_orderpoints()
            # v19.0.38.168.0 (Lot D) — seed scan « réception magasin » NEUTRALISÉ.
            # Il créait une étape chariot (barcode_type=chariot, requires_chariot=yes)
            # qui ne peut plus JAMAIS matcher depuis le drop des chariots logiciels
            # (v38.160). L'action « valider l'arrivée magasin » reste accessible via
            # le dashboard magasin (engine.dossier.action_validate_magasin_arrival).
            # Le point de scan magasin sera recâblé sans chariot en Inc 4.
            company._ensure_engine_scan_steps_for_company()

    def _ensure_engine_scan_steps_for_company(self):
        """v19.0.38.168.0 (Lot D) — Seed scan atelier NEUTRALISÉ (no-op).

        Historique : ce seed (v38.25.0) créait l'étape « réception magasin » qui
        déclenchait validate_arrival_picking sur un SCAN DE QR CHARIOT
        (barcode_type=chariot, requires_chariot=yes). Depuis le drop des chariots
        logiciels (stock.package custom, v38.160), il n'y a plus de QR chariot :
        l'étape ne pourrait plus jamais matcher → on ne la crée plus (anti-deadcode).

        L'action « valider l'arrivée magasin » reste disponible via le bouton du
        dashboard magasin (engine.dossier.action_validate_magasin_arrival). Le
        workflow scan complet sera recâblé sans chariot en Inc 4 (R2 avec Augustin).

        Conservé en no-op pour préserver le point d'extension (appelé par
        _create_engine_stock_config + migration 38.25.0).
        """
        self.ensure_one()
        return False

    # ---------------------------
    # Détails de génération
    # ---------------------------

    def _engine_native_dock(self, warehouse, which, label, reparent_to=None):
        """v19.0.38.23.2 — Réutilise l'emplacement NATIF de l'entrepôt comme quai
        de réception/livraison, au lieu d'un custom (R3 natif>custom ; décision
        Augustin 2026-06-04). Réactive le natif (archivé en one-step/ship-only)
        et le renomme au vocabulaire CLIENT.

        Args:
            warehouse (stock.warehouse): l'entrepôt de la société.
            which (str): 'input' (Entrée→Réception) ou 'output' (Sortie→livraison).
            label (str): nom client à poser (ex. « Réception », « Prêt à livrer »).
            reparent_to (stock.location | None): si fourni, re-parente le quai sous
                cet emplacement.

        Returns:
            stock.location | False — le natif réutilisable, ou False si l'entrepôt
            n'expose pas ce quai.
        """
        self.ensure_one()
        loc = (warehouse.wh_input_stock_loc_id if which == "input"
               else warehouse.wh_output_stock_loc_id)
        if not loc:
            return False
        vals = {}
        if not loc.active:
            vals["active"] = True
        if loc.name != label:
            vals["name"] = label
        # v19.0.38.143.0 (Augustin, refonte 2026-06-08) — la RÉCEPTION doit être
        # SOUS le Stock (lot_stock) pour que le démontage (qui réserve via
        # child_of(lot_stock)) trouve le moteur reçu. Le quai Input natif est
        # créé SOUS la vue entrepôt → on le re-parente sous Stock. Dry-run validé :
        # sans ce re-parentage, la réservation du démontage = 0.
        if reparent_to and loc.location_id != reparent_to:
            vals["location_id"] = reparent_to.id
        if vals:
            loc.sudo().write(vals)
        return loc

    def _ensure_engine_locations_for_company(self, warehouse):
        """Crée les emplacements moteurs pour la compagnie si nécessaire.

        Skip si la société est compta-only (engine_workshop_enabled=False) ou
        non-France. Idempotence renforcée : recherche par (name, company_id,
        usage) avant création pour éviter les doublons constatés en MCP.
        """
        self.ensure_one()

        # Skip société compta-only (Flat Experts GmbH ou autre non-FR)
        if not self.engine_workshop_enabled:
            _logger.info(
                "Company %s has engine_workshop_enabled=False; skipping engine locations.",
                self.name,
            )
            return {}
        fr_country = self.env.ref("base.fr", raise_if_not_found=False)
        if fr_country and self.country_id and self.country_id != fr_country:
            _logger.info(
                "Company %s country=%s is not France; skipping engine locations.",
                self.name,
                self.country_id.code,
            )
            return {}

        Location = self.env["stock.location"]

        def _ensure_location(field_name, name, flag_field=None, parent_location=None):
            """Récupère ou crée un emplacement, idempotent par (name, company_id).

            :param parent_location: stock.location optionnel — si fourni,
                la sous-location est créée comme enfant de ce parent (au
                lieu de warehouse.lot_stock_id par défaut).
            """
            current = getattr(self, field_name)
            if current:
                return current
            domain = [
                ("company_id", "=", self.id),
                ("usage", "=", "internal"),
                ("name", "=", name),
            ]
            if parent_location:
                domain.append(("location_id", "=", parent_location.id))
            current = Location.search(domain, limit=1)
            if not current and flag_field:
                # Fallback : flag technique (anciens emplacements créés sans nom standard)
                current = Location.search(
                    [
                        ("company_id", "=", self.id),
                        ("usage", "=", "internal"),
                        (flag_field, "=", True),
                    ],
                    limit=1,
                )
            if not current:
                vals = {
                    "name": name,
                    "usage": "internal",
                    "location_id": (parent_location or warehouse.lot_stock_id).id,
                    "company_id": self.id,
                    "active": True,
                }
                if flag_field:
                    vals[flag_field] = True
                current = Location.create(vals)
            setattr(self, field_name, current.id)
            return current

        # Emplacements modèles (compagnie de référence) – utilisés pour les noms
        src_location_repair = self.env.ref(
            "octavize_check_engine.location_moteurs_en_reparation",
            raise_if_not_found=False,
        )
        src_location_reconditionned = self.env.ref(
            "octavize_check_engine.location_moteurs_reconditionnes",
            raise_if_not_found=False,
        )
        src_location_deliverable = self.env.ref(
            "octavize_check_engine.location_moteurs_reconditionnes_livrables",
            raise_if_not_found=False,
        )
        # Sprint 14.85 : src_location_chariot DROPPÉ (champ
        # engine_location_chariot_id supprimé).
        # v19.0.31.0.9 (Phase A9) : on n'utilise plus l'xml_id
        # location_engine_scrap (duplicate internal custom). À la place on
        # cible le Scrap natif Odoo (usage='inventory') via
        # _get_native_scrap_location(). La location custom historique est
        # droppée par migrations/19.0.31.0.9/post-migrate.py.

        # v19.0.38.23.2 : RÉCEPTION = emplacement NATIF Entrée (Input) de
        # l'entrepôt, réactivé + renommé « Réception » (vocab client), au lieu d'un
        # custom (R3 natif>custom ; décision Augustin 2026-06-04). Le moteur reçu
        # atterrit à Réception ; l'OF/chariot le prend ensuite vers les zones.
        # Fallback custom uniquement si l'entrepôt n'expose pas d'Input.
        repair_location = self._engine_native_dock(
            warehouse, "input", _("Réception"),
            reparent_to=warehouse.lot_stock_id,
        )
        if repair_location:
            if self.engine_location_repair_id != repair_location:
                self.engine_location_repair_id = repair_location.id
        else:
            repair_location = _ensure_location(
                "engine_location_repair_id",
                (src_location_repair and src_location_repair.name) or _("Engines Under Repair"),
                flag_field="is_engine_repair_location",
            )
        reconditioned_location = _ensure_location(
            "engine_location_reconditioned_id",
            (src_location_reconditionned and src_location_reconditionned.name)
            or _("Reconditioned Engines Stock"),
            flag_field="is_engine_reconditioned_location",
        )
        deliverable_location = _ensure_location(
            "engine_location_deliverable_id",
            (src_location_deliverable and src_location_deliverable.name)
            or _("Deliverable Refurbished Motors"),
            flag_field="is_engine_deliverable_location",
        )

        # v19.0.31.0.9 (Phase A9) : Scrap = native Odoo (usage='inventory').
        # On pose juste le flag is_engine_scrap_location + on cache l'id
        # sur la company. Pas de création de location custom.
        scrap_location = self.engine_location_scrap_id
        if not scrap_location:
            scrap_location = self._get_native_scrap_location()
            if scrap_location:
                if not scrap_location.is_engine_scrap_location:
                    scrap_location.sudo().write({"is_engine_scrap_location": True})
                self.engine_location_scrap_id = scrap_location.id
            else:
                _logger.warning(
                    "Company %s : aucune Scrap location native (usage='inventory') "
                    "trouvée — engine_location_scrap_id reste vide.",
                    self.name,
                )

        # ── Plan 01 Matching §3.2 + Plan 02 ES §3.2 — emplacements atelier ──
        # Sprint 14.85 : suppression des 2 entrees
        # engine_location_warehouse_to_repair_id / _ready_id (champs droppes,
        # pool magasin dynamique via tags etagere).
        matching_locations_spec = [
            ("engine_location_disassembly_bench_id", _("Diagnostique")),
            ("engine_location_sandblasting_id", _("Réparation/sablage")),
            ("engine_location_magasin_id", _("Magasin moteur")),
            ("engine_location_rectification_id", _("Zone rectification")),
            ("engine_location_assembly_bench_id", _("Zone d'assemblage")),
            # v19.0.31.0.23 : engine_location_reception_id DROP (fusion Réception+Valo).
            # v19.0.38.23.2 : ready_to_deliver sorti du spec → natif Sortie (ci-dessous).
            ("engine_location_overflow_id", _("Tampon pièces excédentaires")),
        ]
        matching_locations = {}
        for field_name, default_name in matching_locations_spec:
            matching_locations[field_name] = _ensure_location(field_name, default_name)

        # v19.0.38.23.2 : LIVRAISON = emplacement NATIF Sortie (Output) réactivé +
        # renommé « Prêt à livrer » (vocab client §L), au lieu d'un custom. Fallback
        # custom seulement si l'entrepôt n'expose pas d'Output.
        deliver_dock = self._engine_native_dock(warehouse, "output", _("Prêt à livrer"))
        if deliver_dock:
            if self.engine_location_ready_to_deliver_id != deliver_dock:
                self.engine_location_ready_to_deliver_id = deliver_dock.id
            matching_locations["engine_location_ready_to_deliver_id"] = deliver_dock
        else:
            matching_locations["engine_location_ready_to_deliver_id"] = _ensure_location(
                "engine_location_ready_to_deliver_id", _("Prêt à livrer"))

        # Sprint 14.81 (Augustin 2026-05-06) : suppression de la création
        # automatique des 3 sous-locations magasin (Neuf / Reconditionné /
        # À rectifier). Le pool magasin est désormais configuré
        # dynamiquement par l'admin via les 2 tags custom sur
        # stock.location (engine_subassembly_type +
        # engine_repair_state_target). Cf computed
        # `engine_location_to_repair_ids` / `engine_location_repaired_ids`.

        # v19.0.38.114.0 — Destination DÉTERMINISTE du chariot au magasin. Quand
        # « Magasin moteur » est une VUE (cas client : vue racine + étagères),
        # un stock.move ne peut PAS y aboutir → on garantit une sous-loc INTERNE
        # « CHARIOTS » sous le magasin (créée si absente). _get_engine_magasin_
        # chariot_location la résout en priorité. Idempotent (no-op si déjà là ;
        # no-op si le magasin est déjà interne = il sert lui-même de destination).
        magasin_loc = matching_locations.get("engine_location_magasin_id")
        if magasin_loc and magasin_loc.usage == "view":
            Location = self.env["stock.location"]
            has_chariot_child = Location.search_count([
                ("id", "child_of", magasin_loc.id),
                ("usage", "=", "internal"),
                ("name", "ilike", "chariot"),
            ])
            if not has_chariot_child:
                Location.create({
                    "name": _("CHARIOTS"),
                    "location_id": magasin_loc.id,
                    "usage": "internal",
                    "company_id": self.id,
                })

        return {
            "repair": repair_location,
            "reconditioned": reconditioned_location,
            "deliverable": deliverable_location,
            "scrap": scrap_location,
            "disassembly_bench": matching_locations["engine_location_disassembly_bench_id"],
            "sandblasting": matching_locations["engine_location_sandblasting_id"],
            "magasin": matching_locations["engine_location_magasin_id"],
            "rectification": matching_locations["engine_location_rectification_id"],
            "assembly_bench": matching_locations["engine_location_assembly_bench_id"],
            # v19.0.31.0.23 : 'reception' key droppée (fusion Réception+Valo).
            # Le caller doit utiliser 'disassembly_bench' pour l'arrivée du moteur.
            "ready_to_deliver": matching_locations["engine_location_ready_to_deliver_id"],
            "overflow": matching_locations["engine_location_overflow_id"],
        }

    def _ensure_engine_picking_types_for_company(self, warehouse, ref_warehouse, locations):
        """Crée les types de picking moteurs pour l'entrepôt de la compagnie si nécessaire."""
        self.ensure_one()
        PickingType = self.env["stock.picking.type"]

        # Mapping des types moteurs par sequence_code (aide interne pour trouver le modèle)
        picking_templates = [
            # Réception moteurs à réparer
            {
                "sequence_code": "REC-MOT",
                "code": "incoming",
                "xml_id": "octavize_check_engine.picking_type_reception_moteurs",
                "src_kind": None,
                "dest_kind": "repair",
                "company_field": "engine_picking_type_reception_id",
            },
            # v19.0.38.23.2 : templates DIAG-MOT / COND-MOT / ESREF-MOT SUPPRIMÉS
            # (code `mrp_operation` mort depuis la désinstallation de mrp, xmlids
            # droppés, 0 usage — le flux refurbish passe par le PT « Reconditionnement »
            # + l'OF engine.refurbish.order). Coquilles purgées en DB par
            # migrations/19.0.38.23.2. Restent la RÉCEPTION (REC-MOT → Entrée native
            # « Réception ») et la LIVRAISON (DLV-MOT → Sortie « Prêt à livrer »).
            # Refurbished motor delivery (outgoing)
            {
                "sequence_code": "DLV-MOT",
                "code": "outgoing",
                "xml_id": "octavize_check_engine.picking_type_refurbished_motor_delivery",
                "src_kind": "deliverable",
                "dest_kind": "customers",
                "company_field": "engine_picking_type_refurbished_delivery_id",
            },
            # v19.0.31.0.44 : template CHAR-MOT DROPPÉ (legacy).
            # Les pickings inter-WO chariot utilisent désormais le PT internal
            # standard de la company (cf sprint v31.0.18 inter-WO pickings
            # via procurement_group_id natif). La key 'chariot' n'existait
            # plus dans le dict locations → KeyError au build.
        ]

        for tmpl in picking_templates:
            sequence_code = tmpl["sequence_code"]
            code = tmpl["code"]
            company_field = tmpl["company_field"]

            # Vérifier si le champ de compagnie est déjà rempli
            existing_from_field = getattr(self, company_field, False)
            if existing_from_field:
                continue

            # Rechercher un type existant par sequence_code (aide interne)
            existing = PickingType.search(
                [
                    ("sequence_code", "=", sequence_code),
                    ("code", "=", code),
                    ("warehouse_id", "=", warehouse.id),
                ],
                limit=1,
            )
            if existing:
                # Mettre à jour le champ de compagnie avec l'existant
                setattr(self, company_field, existing.id)
                continue

            # Récupérer le modèle de référence via xml_id ou via ref_warehouse
            model = self.env.ref(tmpl["xml_id"], raise_if_not_found=False)
            if not model and ref_warehouse:
                model = PickingType.search(
                    [
                        ("sequence_code", "=", sequence_code),
                        ("code", "=", code),
                        ("warehouse_id", "=", ref_warehouse.id),
                    ],
                    limit=1,
                )
            if not model:
                _logger.warning(
                    "Engine picking type template not found for sequence_code=%s, code=%s",
                    sequence_code,
                    code,
                )
                continue

            default_vals = {
                "warehouse_id": warehouse.id,
                "company_id": self.id,
            }

            src_kind = tmpl["src_kind"]
            dest_kind = tmpl["dest_kind"]

            if src_kind == "stock":
                default_vals["default_location_src_id"] = warehouse.lot_stock_id.id
            elif src_kind == "repair":
                default_vals["default_location_src_id"] = locations["repair"].id
            elif src_kind == "reconditioned":
                default_vals["default_location_src_id"] = locations["reconditioned"].id
            elif src_kind == "deliverable":
                default_vals["default_location_src_id"] = locations["deliverable"].id

            if dest_kind == "repair":
                default_vals["default_location_dest_id"] = locations["repair"].id
            elif dest_kind == "reconditioned":
                default_vals["default_location_dest_id"] = locations["reconditioned"].id
            elif dest_kind == "deliverable":
                default_vals["default_location_dest_id"] = locations["deliverable"].id
            # v19.0.38.273.3 — branche `dest_kind == "chariot"` SUPPRIMÉE (code mort) :
            # le seul template qui l'utilisait (CHAR-MOT) a été droppé en v31.0.44, la
            # clé "chariot" n'existe plus dans `locations` → branche jamais atteinte.
            elif dest_kind == "customers":
                customers = self.env.ref(
                    "stock.stock_location_customers", raise_if_not_found=False
                )
                if customers:
                    default_vals["default_location_dest_id"] = customers.id

            created_type = PickingType.browse(model.id).copy(default_vals)
            # Mettre à jour le champ de compagnie avec le type créé
            setattr(self, company_field, created_type.id)
