# Part of Octavize CHECK ENGINE.
"""v19.0.38.2.0 (INC-2b refonte) — Nomenclature custom `engine.bom`.

Modèle PROPRIÉTAIRE qui reproduit la recette (nomenclature) auparavant lue depuis
`mrp.bom`, pour que `mrp` soit dégagé à 100% en fin de refonte (cf
[[feedback_refonte_zero_mrp_build_own]]). Reprend de mrp.bom ce qui est utile au
reconditionnement : structure de composants imbriquée (NORMAL + phantom),
quantités, UoM, type, recherche par produit/variante, et les deux parcours
custom indispensables :
  - `_engine_explode_leaves` : éclate la recette en liste plate de feuilles
    (descend NORMAL **et** phantom) → décompose le moteur.
  - `_build_leaf_to_kit_index` : mappe chaque feuille à son kit ancêtre rectif
    (porteur de `engine_rectif_mode`) → dispatch des verdicts.

La cascade kit (Bloc / Culasse Banc 1/2 / Vilebrequin) est portée par
`product.template.engine_rectif_mode` (déjà custom, survit au drop mrp).
"""
import logging

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)


class EngineBom(models.Model):
    _name = "engine.bom"
    _description = "Nomenclature de reconditionnement"
    _order = "sequence, id"
    _check_company_auto = True

    code = fields.Char(
        "Référence", index=True,
        help="Code de la nomenclature. Convention : BOM-<code moteur> pour le "
             "moteur racine (ex. BOM-M97.01-EVO2), BOM-<default_code> pour un "
             "sous-ensemble.",
    )
    product_tmpl_id = fields.Many2one(
        "product.template", "Produit", required=True, index=True,
        help="Produit (modèle) reconditionné/assemblé par cette nomenclature.\n"
             "\n--- GUIDE NOMENCLATURE (pour création autonome, ex. via MCP) ---\n"
             "ARCHITECTURE PRODUITS = 1 product.template par FONCTION × marque ; "
             "les références (1 par moteur) sont des VARIANTES, jamais un nouveau "
             "template par réf. Exemples de templates partagés : 'Soupape "
             "Porsche', 'AAC ADM Porsche', 'Culasse Porsche (assemblée)', "
             "'Tendeur distribution Porsche'. Le moteur cible est porté par "
             "l'attribut 'Code Moteur Porsche' (ou 'Code Moteur Maserati' pour "
             "une autre marque) ; les autres dimensions : 'Banc Culasse' "
             "(Banc 1/2), 'Type' (ADM/ECH/Plat/Bombe), 'Position' (Inferieur/"
             "Superieur/Haut/Bas), 'Modele' (codes 152/171/180… pour tendeurs/"
             "patins/bouchons), 'Version' (V1/V2…), 'Code Vilebrequin'.\n"
             "Le MOTEUR lui-même = 1 template par modèle (ex. 'Moteur M97.01', "
             "variante Évolution).\n"
             "STRUCTURE CIBLE (v38.276, décision Augustin) — 1 SEULE BOM par "
             "moteur. Sous le Moteur (normal) :\n"
             "  • Culasse B1 + Culasse B2 ASSEMBLÉES (normal, tracking série) = "
             "sous-ensembles réels : chacune porte SA BOM (culasse nue + AAC + "
             "soupapes…) et son sous-OF de rectif qui l'ASSEMBLE (nouveau lot).\n"
             "  • Bloc moteur (core, série) + Vilebrequin (core, série) = PIÈCES "
             "directes du moteur, PAS des kits/produits à fabriquer. On les "
             "RECTIFIE en place (même n° de série), on ne les assemble pas. Le bloc "
             "reçoit ses CHEMISES via le wizard « pièces optionnelles » (le "
             "rectifieur saisit la qté posée). Les chemises sont une BOM RÉDUITE du "
             "bloc = lignes `optional` seules (catalogue du wizard) ; le vilo n'a "
             "rien à poser.\n"
             "  • Kits phantom (IMS/Carter palier, Pompe huile, Distribution, "
             "Joints bloc, Obturation) = regroupements de petites pièces éclatés au "
             "montage (type phantom).\n"
             "  • Toutes les autres pièces de montage (habillage bloc, accessoires "
             "vilo, pistons, bielles, joints culasse, bougies…) = lignes directes "
             "du moteur, montées au montage final.\n"
             "  • Le SHORT BLOC est un PRODUIT AUTONOME (acheté monté / démonté "
             "pour pièces), HORS de la BOM moteur, avec sa propre BOM.\n"
             "RÈGLE : un sous-ensemble est un NIVEAU (sa propre BOM) SSI il est "
             "matérialisé ENTIER pendant le recond (culasse). Sinon c'est une PIÈCE "
             "(bloc/vilo, rectifiés en place). Multi-marque = ajouter des templates "
             "'<fonction> Maserati' + attribut moteur Maserati (additif, zéro "
             "impact Porsche).",
    )
    product_id = fields.Many2one(
        "product.product", "Variante",
        domain="[('product_tmpl_id', '=', product_tmpl_id)]",
        help="Variante précise (combinaison d'attributs, ex. Culasse Porsche "
             "(M97.01, Banc 1)). Vide = s'applique à toutes les variantes du "
             "produit. Pour un moteur/sous-ensemble précis, pointer LA variante.",
    )
    product_qty = fields.Float(
        "Quantité produite", default=1.0, required=True,
        digits="Product Unit of Measure",
    )
    product_uom_id = fields.Many2one(
        "uom.uom", "Unité",
        compute="_compute_product_uom_id", store=True, readonly=False,
        precompute=True,
    )
    type = fields.Selection(
        selection=[
            ("normal", "Sous-ensemble (normal)"),
            ("phantom", "Kit (phantom)"),
        ],
        string="Type", default="normal", required=True,
        help="Normal : sous-ensemble réel (ex. Culasse assemblée). Phantom : kit "
             "éclaté à plat (jamais stocké en tant que tel).",
    )
    sequence = fields.Integer("Séquence", default=10)
    # v19.0.38.153.0 (Inc 9 — Augustin) — Fabrication interne d'une pièce à partir
    # d'une matière première (ex. chemise/guide/vis depuis un tube de fonte ou une
    # barre d'acier usinée). Routing minimal = 1 op Fabrication (consomme la
    # matière, produit la pièce), au lieu du routing moteur (démontage/sablage/
    # rectif). Produite en make-to-stock (route Fabrication magasin + orderpoint),
    # double source possible avec la route Acheter.
    is_simple_fabrication = fields.Boolean(
        "Fabrication simple (matière → pièce)", default=False,
        help="Pièce usinée depuis une matière première (composant brut). Génère "
             "un routing minimal d'une seule opération Fabrication.",
    )
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company", "Société", index=True,
        default=lambda self: self.env.company,
    )
    # Catégorie du produit/variante portant la nomenclature — RELATED (lecture
    # seule, jamais saisie ici) : sert à filtrer / regrouper les nomenclatures
    # par Activité/Marque/Famille dans la vue liste. Stocké pour le group-by.
    categ_id = fields.Many2one(
        "product.category", string="Catégorie",
        related="product_tmpl_id.categ_id", store=True, index=True, readonly=True,
        help="Catégorie du produit reconditionné (Activité / Marque / Famille). "
             "Reflétée automatiquement depuis le produit — non saisie sur la "
             "nomenclature. Permet de filtrer/regrouper les nomenclatures.",
    )
    bom_line_ids = fields.One2many(
        "engine.bom.line", "bom_id", "Composants", copy=True,
    )
    line_count = fields.Integer(
        string="Composants", compute="_compute_line_count",
    )
    operation_ids = fields.One2many(
        "engine.bom.operation", "bom_id", "Opérations", copy=True,
        help="Routing porté par la nomenclature : opérations instanciées sur "
             "l'OF de reconditionnement (décompose / sablage / rectif / "
             "assemblage…). Une BOM par process = ses opérations propres (ES = "
             "même structure, moins d'ops).",
    )
    # v19.0.38.22.3 — colonnes orphelines DROPPÉES (post-migrate 38.22.3) :
    #  - workflow_type (« Process ») : doublon du conditionnement par opération
    #    (« Flux applicables ») ; multi-BOM par flux abandonné = 1 BOM partagée.
    #  - legacy_mrp_bom_id (ex-Many2one mrp.bom, drop mrp étape D) : ne servait
    #    qu'au re-mapping FK de la pre-migrate 38.11.0, terminé.

    @api.depends("bom_line_ids")
    def _compute_line_count(self):
        for bom in self:
            bom.line_count = len(bom.bom_line_ids)

    # v19.0.38.178 — équivalent du smart button « Utilisé dans » natif mrp.bom :
    # nomenclatures PARENTES où le produit de CETTE nomenclature apparaît comme
    # composant (ex. la BOM Culasse est « utilisée dans » la BOM Moteur). Non
    # stocké (dépend des lignes d'AUTRES BOM, recalculé à l'ouverture de la fiche).
    used_in_bom_count = fields.Integer(
        string="Utilisé dans", compute="_compute_used_in_bom_count",
        help="Nombre de nomenclatures qui consomment le produit de cette "
             "nomenclature comme composant.",
    )

    def _compute_used_in_bom_count(self):
        Line = self.env["engine.bom.line"]
        for bom in self:
            products = bom.product_id or bom.product_tmpl_id.product_variant_ids
            if not products:
                bom.used_in_bom_count = 0
                continue
            parents = Line.search([
                ("product_id", "in", products.ids)
            ]).mapped("bom_id") - bom
            bom.used_in_bom_count = len(parents)

    def action_view_used_in(self):
        """Ouvre les nomenclatures parentes consommant le produit de cette BOM."""
        self.ensure_one()
        products = self.product_id or self.product_tmpl_id.product_variant_ids
        parents = self.env["engine.bom.line"].search([
            ("product_id", "in", products.ids)
        ]).mapped("bom_id") - self
        return {
            "type": "ir.actions.act_window",
            "name": _("Utilisé dans"),
            "res_model": "engine.bom",
            "view_mode": "list,form",
            "domain": [("id", "in", parents.ids)],
            "context": {"create": False},
        }

    @api.depends("code", "product_id", "product_tmpl_id")
    def _compute_display_name(self):
        """Nom court = la référence (code) de la nomenclature. Le produit est
        déjà affiché à côté (ex. champ Moteur sur l'OF), donc inutile de le
        répéter. Sinon Odoo afficherait 'engine.bom,<id>'. Fallback sur le
        produit si la BOM n'a pas de code."""
        for bom in self:
            if bom.code:
                bom.display_name = bom.code
            else:
                ref = bom.product_id or bom.product_tmpl_id
                bom.display_name = ref.display_name if ref else _("Nomenclature #%s") % bom.id

    @api.depends("product_tmpl_id")
    def _compute_product_uom_id(self):
        for bom in self:
            if not bom.product_uom_id and bom.product_tmpl_id:
                bom.product_uom_id = bom.product_tmpl_id.uom_id

    @api.onchange("product_id", "product_tmpl_id")
    def _onchange_warn_duplicate_bom(self):
        """Avertissement NON bloquant : une seule nomenclature par variante.

        EVO 1 et EVO 2 sont deux variantes distinctes (product_id différent) : une
        nomenclature chacune est NORMAL → aucun message. Le message n'apparaît que
        si une autre nomenclature (active) cible la MÊME variante (même product_id),
        ou — pour une BOM « tous variants » (product_id vide) — le même produit sans
        variante. On NE bloque PAS (l'admin peut vouloir une 2e BOM transitoire) ;
        calque du natif mrp.bom.onchange_product_tmpl_id mais compté au niveau
        VARIANTE, pas template (sinon EVO1/EVO2 déclencheraient à tort)."""
        if not self.product_tmpl_id:
            return
        if self.product_id:
            domain = [("product_id", "=", self.product_id.id)]
            cible = self.product_id.display_name
        else:
            domain = [
                ("product_tmpl_id", "=", self.product_tmpl_id.id),
                ("product_id", "=", False),
            ]
            cible = self.product_tmpl_id.display_name
        if self._origin.id:
            domain.append(("id", "!=", self._origin.id))
        if self.search_count(domain):
            return {
                "warning": {
                    "title": _("Nomenclature déjà existante"),
                    "message": _(
                        "Une nomenclature existe déjà pour « %s ». Il ne devrait y "
                        "avoir qu'une seule nomenclature par variante de produit. "
                        "Vérifie avant d'en créer une seconde.",
                        cible,
                    ),
                }
            }

    # ------------------------------------------------------------------
    # Recherche de nomenclature (équivalent mrp.bom._bom_find)
    # ------------------------------------------------------------------

    @api.model
    def _engine_bom_find(self, product, company_id=None):
        """Retourne la nomenclature engine.bom d'un produit (variante prioritaire
        puis modèle). Jumeau de mrp.bom._bom_find pour un produit unique.

        Args:
            product (product.product): produit dont on cherche la recette.
            company_id (int): société (ou None pour ignorer).

        Returns:
            engine.bom — la nomenclature (recordset vide si aucune).
        """
        if not product:
            return self.browse()
        domain = [
            "|",
            ("product_id", "=", product.id),
            "&", ("product_id", "=", False),
            ("product_tmpl_id", "=", product.product_tmpl_id.id),
            ("active", "=", True),
        ]
        if company_id:
            domain += ["|", ("company_id", "=", company_id),
                       ("company_id", "=", False)]
        boms = self.search(domain)
        # Variante-spécifique d'abord, puis la plus récente.
        boms = boms.sorted(lambda b: (not b.product_id, -b.id))
        return boms[:1]

    @api.model_create_multi
    def create(self, vals_list):
        boms = super().create(vals_list)
        boms._engine_attach_pending_orders()
        return boms

    def _engine_attach_pending_orders(self):
        """v19.0.38.93.0 — Quand une nomenclature est créée (ex. le dir prod
        renseigne enfin la recette d'une variante reçue SANS BOM — réception
        autorisée mais démontage bloqué), (re)résout les OF de reconditionnement
        actifs de cette variante restés sans recette : `bom_id` se pose et les
        opérations se génèrent → le WO Démontage apparaît et devient démarrable.

        Idempotent : ne touche que les OF actifs sans BOM ou sans opération de la
        variante (ou de toutes les variantes du modèle si BOM template-level).
        """
        Order = self.env["engine.refurbish.order"]
        for bom in self:
            products = bom.product_id or bom.product_tmpl_id.product_variant_ids
            if not products:
                continue
            orders = Order.search([
                ("refurbished_product_id", "in", products.ids),
                ("state", "not in", ("done", "cancel")),
            ]).filtered(lambda o: not o.bom_id or not o.operation_ids)
            for order in orders:
                order._engine_resolve_bom_and_operations()

    # ------------------------------------------------------------------
    # Éclatement en feuilles (équivalent _engine_refurbish_bom_leaves)
    # ------------------------------------------------------------------

    @api.model
    def _engine_has_structural_lines(self, bom):
        """v19.0.38.276.0 (architecture BOM — décision Augustin 2026-06-10) — une
        BOM « compose » réellement son produit SSI elle a au moins une ligne
        NON-optionnelle (structurelle). Une BOM dont TOUTES les lignes sont
        `optional` est une BOM « guide » (suggestions de pose, ex. les chemises du
        bloc) : elle ne fabrique RIEN, le produit est une PIÈCE indivisible.

        Sert à décider de DESCENDRE (éclater) un nœud ou de le garder comme feuille.
        Sans ce test, une BOM 100%-optionnelle déclencherait la descente mais ne
        produirait aucune feuille (les optionnelles étant sautées) → le produit
        DISPARAÎTRAIT de l'éclatement. C'est le cas du bloc core (BOM = chemises
        optionnelles servant uniquement au wizard du rectifieur) : il doit rester
        une feuille du moteur, pas être « cassé » en chemises.
        """
        return bool(bom) and any(not l.optional for l in bom.bom_line_ids)

    def _engine_explode_leaves(self, product=None, qty=None):
        """Éclate récursivement la nomenclature en liste plate
        {product.product: qty_total}, descendant À LA FOIS les sous-BOM phantom
        ET normales (la culasse assemblée est en `normal`). S'arrête aux vraies
        feuilles (produit sans sous-nomenclature STRUCTURELLE).

        v19.0.38.276.0 — un nœud dont la BOM n'a QUE des lignes optionnelles (bloc
        core = chemises-guide pour le wizard) est traité comme une PIÈCE (feuille),
        pas éclaté (cf _engine_has_structural_lines). Le bloc/vilo restent donc des
        pièces du moteur, rectifiées en place.

        Args:
            product (product.product): produit porté (défaut = celui de la BOM).
            qty (float): quantité produite (défaut = product_qty de la BOM).

        Returns:
            dict {product.product: float} — qty cumulée par produit feuille.
        """
        self.ensure_one()
        company_id = self.company_id.id if self.company_id else self.env.company.id
        qty = qty if qty is not None else self.product_qty
        leaves = {}
        visited = set()

        def _walk(bom, factor):
            if not bom or bom.id in visited:
                return
            visited.add(bom.id)
            for line in bom.bom_line_ids:
                leaf = line.product_id
                if not leaf:
                    continue
                if line.optional:
                    continue  # composant ajouté au besoin (ex. chemises) — non démonté
                line_qty = (line.product_qty or 0.0) * factor
                child = self._engine_bom_find(leaf, company_id=company_id)
                if (child and child.id not in visited
                        and self._engine_has_structural_lines(child)):
                    base = child.product_qty or 1.0
                    _walk(child, line_qty / base)
                else:
                    leaves[leaf] = leaves.get(leaf, 0.0) + line_qty

        base = self.product_qty or 1.0
        _walk(self, qty / base)
        return leaves

    def _engine_top_components(self, product=None, qty=None):
        """v19.0.38.156.0 (Inc 3 — Augustin) — Composants IMMÉDIATS à consommer
        pour FABRIQUER ce produit : explose les sous-BOM **phantom** (kits éclatés)
        mais GARDE les sous-BOM **normal** (sous-ensembles stockables : culasse
        assemblée, bloc…) comme composants. Pour la fabrication-magasin : on
        consomme les sous-ensembles ASSEMBLÉS du stock (pas leurs feuilles), +
        les pièces bas-moteur + les feuilles des kits phantom.

        Returns: dict {product.product: qty}.
        """
        self.ensure_one()
        company_id = self.company_id.id if self.company_id else self.env.company.id
        qty = qty if qty is not None else self.product_qty
        comps = {}
        visited = set()

        def _walk(bom, factor):
            if not bom or bom.id in visited:
                return
            visited.add(bom.id)
            for line in bom.bom_line_ids:
                comp = line.product_id
                if not comp or line.optional:
                    continue
                line_qty = (line.product_qty or 0.0) * factor
                child = self._engine_bom_find(comp, company_id=company_id)
                # Phantom STRUCTUREL → on explose ; normal (sous-ensemble réel),
                # feuille, ou phantom 100%-optionnel → composant (v19.0.38.276.0 :
                # _engine_has_structural_lines, cohérent avec explode_leaves).
                if (child and child.id not in visited
                        and child.type == "phantom"
                        and self._engine_has_structural_lines(child)):
                    base = child.product_qty or 1.0
                    _walk(child, line_qty / base)
                else:
                    comps[comp] = comps.get(comp, 0.0) + line_qty

        base = self.product_qty or 1.0
        _walk(self, qty / base)
        return comps

    # ------------------------------------------------------------------
    # Index feuille → ancêtre — mécanique de traversée PARTAGÉE
    # ------------------------------------------------------------------
    # v19.0.38.182.0 — FUSION : les deux index feuille→ancêtre
    # (`_build_leaf_to_kit_index`, clé engine_rectif_mode ; et
    # `_build_leaf_to_serial_subassembly_index`, clé normal+série) portaient une
    # descente récursive STRICTEMENT identique (doublon). On factorise la
    # mécanique dans `_engine_leaf_ancestor_index(is_ancestor, self_map)` ; chaque
    # index public ne porte plus QUE son prédicat d'ancêtre. Les RÈGLES DE
    # SÉLECTION restent distinctes (mode vs normal+série) — elles répondent à deux
    # questions différentes (dispatch verdict core→kit vs cible de sous-OF) et ne
    # coïncident PAS structurellement (un core nu mode-porteur ou un nœud phantom
    # mode-porteur les ferait diverger). Comportement de CHAQUE index INCHANGÉ.

    def _engine_leaf_ancestor_index(self, is_ancestor, self_map=False):
        """Descente BOM partagée (sous-BOM NORMAL **et** phantom). Pour chaque
        feuille, retient le plus PROCHE ancêtre vérifiant
        `is_ancestor(product, child_bom)` (évalué uniquement sur les nœuds dotés
        d'une sous-BOM descendable). PURE LECTURE — aucun effet de bord.

        Args:
            is_ancestor (callable): (product.product, engine.bom) → bool.
            self_map (bool): si True, mappe AUSSI chaque ancêtre retenu vers
                lui-même (compat index kit : feuille ET kit pointent le kit).

        Returns:
            dict {feuille product.id → ancêtre product.product}.
        """
        self.ensure_one()
        company_id = self.company_id.id if self.company_id else self.env.company.id
        index = {}
        visited = set()

        def _descend(bom, ancestor):
            if not bom or bom.id in visited:
                return
            visited.add(bom.id)
            for line in bom.bom_line_ids:
                product = line.product_id
                if not product:
                    continue
                if line.optional:
                    continue  # composant ajouté au besoin — hors recompo/dispatch
                child = self._engine_bom_find(product, company_id=company_id)
                # v19.0.38.276.0 — une BOM 100%-optionnelle (bloc core = chemises
                # guide) ne « compose » pas → le produit est une feuille, pas un
                # ancêtre (cf _engine_has_structural_lines).
                has_subbom = self._engine_has_structural_lines(child)
                is_anc = bool(has_subbom and is_ancestor(product, child))
                current = product if is_anc else ancestor
                if is_anc and self_map and product.id not in index:
                    index[product.id] = product
                if has_subbom:
                    _descend(child, current)
                elif current is not None:
                    index[product.id] = current

        _descend(self, None)
        return index

    def _build_leaf_to_kit_index(self):
        """Mapping {feuille product.id → kit product.id ancêtre porteur de
        engine_rectif_mode}, en descendant les sous-BOM NORMAL ET phantom.

        Un produit devient kit ancêtre SEULEMENT s'il porte engine_rectif_mode ET
        possède une sous-nomenclature descendable (vrai kit : Bloc/Culasse B1/B2/
        Vilo). Chaque feuille interne est mappée au PRODUIT KIT (distingue Banc 1
        ↔ kit 386, Banc 2 ↔ kit 387). Sert au dispatch des verdicts CQ core→kit.

        v19.0.38.182.0 — délègue à `_engine_leaf_ancestor_index` (traversée
        partagée) ; valeurs converties en product.id (compat consommateurs).
        `self_map=True` = port fidèle de mrp_bom._build_leaf_to_kit_index (le kit
        se mappe à lui-même).

        Returns:
            dict {product.id (feuille) : product.id (kit ancêtre rectif)}.
        """
        raw = self._engine_leaf_ancestor_index(
            lambda product, child: bool(product.product_tmpl_id.engine_rectif_mode),
            self_map=True,
        )
        return {leaf_id: sub.id for leaf_id, sub in raw.items()}

    def _build_leaf_to_serial_subassembly_index(self):
        """Mapping {feuille product.id → product.product du sous-ensemble NORMAL
        `tracking='serial'` ancêtre le plus PROCHE}.

        Cible le **nœud sérialisable réel** (= la cible d'un futur sous-OF de
        rectification : Culasse-asm B1 386, B2 387, Kit Bloc 954, Kit Vilo 955)
        au lieu du kit by-mode. Ancêtre retenu = sous-BOM `type='normal'` portée
        par un produit `tracking='serial'`. Les nœuds phantom (ex. short-bloc
        éclaté) ne sont JAMAIS retenus comme ancêtre (pas sérialisés).

        v19.0.38.182.0 — délègue à `_engine_leaf_ancestor_index` (traversée
        partagée). PURE LECTURE.

        Returns:
            dict {product.id (feuille) : product.product (sous-ensemble sérialisé)}.
        """
        return self._engine_leaf_ancestor_index(
            lambda product, child: child.type == "normal"
            and product.tracking == "serial",
        )

    # ------------------------------------------------------------------
    # Routing porté par la BOM (engine.bom.operation)
    # ------------------------------------------------------------------

    def _engine_seed_operations(self, force=False):
        """v19.0.38.3.0 (INC-2c) / v19.0.38.65.0 — Crée le routing standard.

        Deux cas selon le produit porté par la BOM :
          - **Moteur racine** (produit sans engine_rectif_mode) : Démontage →
            Sablage → 1 Rectif par KIT rectifiable (Culasse Banc 1/2, Bloc) →
            Fabrication finale.
          - **Sous-ensemble** (produit avec engine_rectif_mode : Culasse / Bloc) :
            Sablage → Rectification du sous-ensemble → Assemblage. Permet à un OF
            de fabrication magasin sur ce sous-ensemble seul (Augustin : « 1 BOM,
            chaque sous-produit porte ses opérations »).

        Les opérations rectif portent leur kit (kit_product_id), sous-ensemble
        (subassembly) et flag optionnel (Culasse = non-optionnelle = pré-assemblage
        systématique ; Bloc = optionnelle, annulée si aucune pièce à rectifier).
        Le dispatch des verdicts (_engine_dispatch_repair_verdicts) matche par
        kit_product_id → invariant tant que ce champ est posé.

        Args:
            force (bool): True = wipe + régénère (re-seed après refonte BOM).

        Returns:
            engine.bom.operation — les opérations (créées ou existantes).
        """
        self.ensure_one()
        if self.operation_ids and not force:
            return self.operation_ids
        if force and self.operation_ids:
            self.operation_ids.unlink()
        company = self.company_id or self.env.company
        Operation = self.env["engine.bom.operation"]
        # v19.0.38.172.0 — `Product` local retiré : la boucle rectif carrier (seule
        # à l'utiliser, via Product.browse(kit_pid)) est supprimée (plus aucune op
        # rectif sur le carrier).

        def wc(code, name):
            return company._get_engine_workcenter(code, name).id

        # v19.0.38.153.0 (Inc 9) — Fabrication SIMPLE (matière → pièce, ex. chemise
        # depuis fonte) : routing minimal = 1 op Fabrication (consomme la matière,
        # produit la pièce via le chemin make-to-stock existant). Pas de démontage/
        # sablage/rectif.
        if self.is_simple_fabrication:
            return Operation.create([{
                "bom_id": self.id, "sequence": 10,
                "workcenter_id": wc("ASSY", _("Fabrication")),
            }])

        sub_mode = (self.product_id.product_tmpl_id.engine_rectif_mode
                    if self.product_id else False)
        vals, seq = [], 10

        # --- Sous-ensemble (Culasse / Bloc / Vilo) : UNE SEULE op Rectif ---
        # name / operation_type / subassembly NE SONT PLUS posés : dérivés du
        # poste (operation_type) et du kit (subassembly), name calculé.
        # v19.0.38.172.0 (décision A Augustin) — PLUS DE SABLAGE sur le sous-OF :
        # le sablage est fait UNE FOIS au carrier (Démontage → Sablage → Montage).
        # v19.0.38.210.0 (décision Augustin) — PLUS D'op ASSY séparée non plus :
        # l'OF de rectif d'un sous-ensemble porte UNE SEULE opération (au poste
        # RECT, zone Rectif). Cette op rectif fait DEUX choses à son button_finish :
        # (1) change le statut des cores (to_repair → repaired) ; (2) si le produit
        # est une BOM normale assemblable (culasse/bloc/vilo), ASSEMBLE le
        # sous-ensemble (reassemble_subassembly) — dans la zone Rectif, pas en zone
        # Fab. « Normalement on n'a pas deux opérations dans l'OF de rectif. »
        if sub_mode:
            vals.append({
                "bom_id": self.id, "sequence": seq,
                "workcenter_id": wc("RECT", _("Rectification moteur")),
                "kit_product_id": self.product_id.id,
            })
            return Operation.create(vals)

        # --- Moteur racine : Démontage → Sablage → Rectif/kit → Fabrication ---
        vals.append({
            "bom_id": self.id, "sequence": seq,
            "workcenter_id": wc("DEM", _("Diagnostique")),
        })
        seq += 10
        vals.append({
            "bom_id": self.id, "sequence": seq,
            "workcenter_id": wc("SABL", _("Sablage")),
        })
        seq += 10
        # v19.0.38.172.0 (généralisé) — Le carrier ne seede PLUS AUCUNE op rectif.
        # Modèle UNIFORME (décision Augustin) : TOUT sous-ensemble normal sérialisé
        # porteur d'un engine_rectif_mode (culasse / bloc / vilebrequin) est
        # reconditionné par son propre SOUS-OF (RECT→ASSY, créé au Go client par
        # _engine_create_rectif_subofs), pas inline sur le carrier. Le carrier ne
        # porte donc plus que Démontage → Sablage → Montage final. Le gate cascade
        # de la fab carrier attend que ces sous-OF soient `done`.
        # NB : _build_leaf_to_kit_index() retournerait encore les kits by-mode
        # (porteurs engine_rectif_mode) — y compris bloc/vilo tant qu'ils sont
        # phantom — mais on n'instancie plus d'op rectif carrier quel que soit le
        # mode (RÉTRO-COMPAT : bloc/vilo phantom ne génèrent ni op carrier ni
        # sous-OF tant qu'ils ne sont pas normal+série ; ils ne disparaissent du
        # routing carrier que parce qu'on ne crée plus d'op rectif du tout). La
        # boucle est donc retirée ; on enchaîne Sablage → Fabrication.
        vals.append({
            "bom_id": self.id, "sequence": seq,
            "workcenter_id": wc("ASSY", _("Assemblage moteur")),
        })
        return Operation.create(vals)

    # ------------------------------------------------------------------
    # API compat mrp.bom (drop-in) — permet aux consommateurs hérités
    # (CQ, dashboard, dossier, sale, stock) de basculer
    # self.env["mrp.bom"] → self.env["engine.bom"] sans réécriture.
    # ------------------------------------------------------------------

    @api.model
    def _bom_find(self, products, picking_type=None, company_id=None, bom_type=False):
        """Compat drop-in de mrp.bom._bom_find : renvoie {product.product:
        engine.bom}. Les appelants font `engine.bom._bom_find(prod).get(prod)`."""
        if products and products._name == "product.template":
            products = products.product_variant_ids
        result = {}
        for product in products:
            result[product] = self._engine_bom_find(product, company_id=company_id)
        return result

    @api.model
    def _get_motor_root_bom(self, motor_template):
        """BOM moteur racine (ROOT) d'un product.template. Jumeau de
        mrp.bom._get_motor_root_bom (convention code ~ROOT, fallback 1ère normale)."""
        if not motor_template:
            return self.browse()
        motor_template.ensure_one()
        candidate = self.search([
            ("product_tmpl_id", "=", motor_template.id),
            ("type", "=", "normal"), ("active", "=", True),
            ("code", "ilike", "ROOT"),
        ], limit=1)
        if candidate:
            return candidate
        return self.search([
            ("product_tmpl_id", "=", motor_template.id),
            ("type", "=", "normal"), ("active", "=", True),
        ], order="id asc", limit=1)

    @api.model
    def _get_motor_bom_for_type_of(self, motor_template, type_of=None):
        """BOM moteur racine (générique). v19.0.38.22.3 : le multi-BOM par flux
        (workflow_type) est SUPPRIMÉ — une seule BOM moteur partagée, les
        opérations sont conditionnées par flux (applicable_*). `type_of` conservé
        pour la compat d'appel (engine.dossier), ignoré."""
        return self._get_motor_root_bom(motor_template)

    def _get_replaceable_lines(self):
        """Recordset plat des lignes `always_replace=True` (stabilots) cascadées
        depuis self à travers les sous-BOM phantom. Filtre INVERSE de
        _get_exploded_bom_lines_for_checklist : on garde les always_replace et on
        continue la cascade phantom pour les autres.

        v19.0.38.24.0 (drop mrp) — porté de mrp.bom (perdu au drop étape E) sur
        engine.bom. Utilisé par le scrap auto des stabilots + la réservation
        (stock_quant) + le devis (engine.control.session) + le chariot→magasin.

        Returns:
            recordset engine.bom.line (potentiellement vide).
        """
        self.ensure_one()
        result = self.env["engine.bom.line"]
        for line in self.bom_line_ids:
            if line.always_replace:
                result |= line
                continue
            child_bom = self._engine_bom_find(
                line.product_id, company_id=self.company_id.id,
            )
            if child_bom and child_bom.type == "phantom":
                result |= child_bom._get_replaceable_lines()
        return result

    def _get_exploded_bom_lines_for_checklist(self):
        """Liste plate des lignes feuilles (checklist CQ Démontage) après
        explosion récursive des sous-BOM (normal + phantom) :
          - Stabilot (always_replace=True) → bypass (scrapé auto) ;
          - Sous-BOM (phantom OU normal) → cascade sur les feuilles enfants ;
          - Pièce feuille non-stabilot → incluse.

        v19.0.38.24.0 (drop mrp) — porté de mrp.bom (perdu au drop étape E) sur
        engine.bom. Utilisé par la complétude chariot (stock_package, dashboard),
        la carte dossier et le wizard de préparation assemblage.

        Returns:
            recordset engine.bom.line (potentiellement vide).
        """
        self.ensure_one()
        result = self.env["engine.bom.line"]
        for line in self.bom_line_ids:
            if line.always_replace:
                continue  # Stabilot — bypass checklist
            if line.optional:
                continue  # composant ajouté au besoin (ex. chemises) — hors checklist
            child_bom = self._engine_bom_find(
                line.product_id, company_id=self.company_id.id,
            )
            if child_bom:
                # Cascade quel que soit le type (phantom OU normal) : on prend
                # les pièces feuilles, pas le sous-ensemble logique en propre.
                result |= child_bom._get_exploded_bom_lines_for_checklist()
            else:
                result |= line
        return result

    def _get_exploded_replaceable_lines(self):
        """Liste plate des lignes feuilles `always_replace=True` (pièces toujours
        remplacées : joints, visserie, consommables) après explosion récursive
        des sous-BOM (normal + phantom).

        SYMÉTRIQUE de _get_exploded_bom_lines_for_checklist (qui les EXCLUT) :
        ensemble les deux couvrent toutes les feuilles consommées. ≠
        _get_replaceable_lines, qui ne cascade que le phantom (et rate donc les
        stabilots logés dans une sous-BOM NORMALE, ex. joint/vis de culasse).

        v19.0.38.98.0 — alimente l'onglet « Composants » de l'OF : ces pièces
        n'ont pas de verdict CQ (statut figé « À remplacer »).

        Returns:
            recordset engine.bom.line (potentiellement vide).
        """
        self.ensure_one()
        result = self.env["engine.bom.line"]
        for line in self.bom_line_ids:
            if line.optional:
                continue  # composant ajouté au besoin (ex. chemises) — hors liste
            if line.always_replace:
                result |= line  # stabilot — feuille terminale, pas de cascade
                continue
            child_bom = self._engine_bom_find(
                line.product_id, company_id=self.company_id.id,
            )
            if child_bom:
                result |= child_bom._get_exploded_replaceable_lines()
        return result

    def _engine_structure_for_components(self, product=None, qty=None):
        """v19.0.38.126.0 — Arbre PLAT (depth-first) de la nomenclature pour
        l'onglet « Composants » de l'OF : 1 entrée par nœud (sous-ensembles
        NORMAUX + kits PHANTOM + feuilles), avec niveau d'indentation. Reflète le
        worktree de la BOM. La qté réellement sur le chariot est calculée en
        regard côté composant (un sous-ensemble assemblé = 1, ses feuilles = 0).

        Returns:
            list[dict] {product, qty, level, is_subassembly, always_replace,
                        optional} en ordre depth-first.
        """
        self.ensure_one()
        company_id = self.company_id.id or self.env.company.id
        qty = qty if qty is not None else (self.product_qty or 1.0)
        nodes = []
        visited = set()

        def _walk(bom, factor, level):
            if not bom or bom.id in visited:
                return
            visited.add(bom.id)
            for line in bom.bom_line_ids:
                leaf = line.product_id
                if not leaf:
                    continue
                line_qty = (line.product_qty or 0.0) * factor
                sub = self._engine_bom_find(leaf, company_id=company_id)
                is_sub = bool(sub and sub.bom_line_ids)
                nodes.append({
                    "product": leaf,
                    "qty": line_qty,
                    "level": level,
                    "is_subassembly": is_sub,
                    "always_replace": line.always_replace,
                    "optional": line.optional,
                })
                if is_sub and not line.optional and sub.id not in visited:
                    base = sub.product_qty or 1.0
                    _walk(sub, line_qty / base, level + 1)

        base = self.product_qty or 1.0
        _walk(self, qty / base, 0)
        return nodes

    def _engine_non_sablable_leaf_product_ids(self, product=None):
        """v19.0.38.191.0 (Inc G — ES sablage partiel) — set des product.id FEUILLES
        dont la ligne de nomenclature est `sablable=False`. Sert à la ventilation
        ÉCHANGE STANDARD : ces pièces ne vont PAS au sablage, elles partent aux
        étagères magasin (transfert validé par le magasinier). Descend les sous-BOM
        (NORMAL + PHANTOM, hors lignes optionnelles)."""
        self.ensure_one()
        company_id = self.company_id.id or self.env.company.id
        pids = set()
        visited = set()

        def _walk(bom):
            if not bom or bom.id in visited:
                return
            visited.add(bom.id)
            for line in bom.bom_line_ids:
                leaf = line.product_id
                if not leaf:
                    continue
                sub = self._engine_bom_find(leaf, company_id=company_id)
                is_sub = bool(sub and sub.bom_line_ids)
                if is_sub and not line.optional:
                    _walk(sub)
                elif not line.sablable and not line.optional:
                    pids.add(leaf.id)

        _walk(self)
        return pids

    def explode(self, product, quantity, picking_type=None, **kwargs):
        """Compat partielle de mrp.bom.explode : descend les sous-BOM PHANTOM
        (comme le natif mrp) et renvoie (boms_done, lines_done) au format
        [(record, {'qty':, 'parent_line':, 'product':})]. Les consommateurs qui
        veulent descendre AUSSI le NORMAL recursent eux-mêmes (cf CQ _deep_explode,
        qui appelle _engine_bom_find pour les sous-BOM normales)."""
        self.ensure_one()
        Line = self.env["engine.bom.line"]
        company_id = self.company_id.id if self.company_id else self.env.company.id
        boms_done = [(self, {"qty": quantity, "product": product,
                             "parent_line": Line})]
        lines_done = []
        stack = [(self, quantity, Line)]
        visited = set()
        while stack:
            bom, qty, parent_line = stack.pop()
            if bom.id in visited:
                continue
            visited.add(bom.id)
            factor = qty / (bom.product_qty or 1.0)
            for line in bom.bom_line_ids:
                leaf = line.product_id
                if not leaf:
                    continue
                if line.optional:
                    continue  # composant ajouté au besoin (ex. chemises) — hors explosion
                line_qty = (line.product_qty or 0.0) * factor
                child = self._engine_bom_find(leaf, company_id=company_id)
                if child and child.type == "phantom" and child.bom_line_ids:
                    boms_done.append((child, {"qty": line_qty, "product": leaf,
                                              "parent_line": line}))
                    stack.append((child, line_qty, line))
                else:
                    lines_done.append((line, {"qty": line_qty,
                                              "parent_line": parent_line}))
        return boms_done, lines_done

    def _build_leaf_to_rectif_index(self):
        """Alias compat : engine.bom descend normal+phantom, donc l'index
        feuille→kit (porteur engine_rectif_mode) tient lieu d'index rectif."""
        return self._build_leaf_to_kit_index()

    @api.model
    def oct_get_bom_structure_data(self, bom_id):
        """v19.0.38.4.0 (BOM tree UX) — Données à plat (multi-niveau) pour le
        widget OWL `oct_bom_structure_tree` : un seul écran arbre dépliable du
        moteur (Culasse Banc 1 ▸ pièces, Bloc ▸ …) au lieu des 11 nomenclatures
        séparées (demande Augustin : usage facile, on garde le multi-niveau).

        Le widget reconstruit l'arbre côté front via node_key/parent_node_key.
        Même contrat que mrp.bom.oct_get_bom_structure_data (widget réutilisé).

        Args:
            bom_id (int): nomenclature racine.

        Returns:
            list[dict] — une ligne par composant (tous niveaux), avec node_key.
        """
        bom = self.browse(bom_id)
        if not bom.exists():
            return []
        company_id = bom.company_id.id if bom.company_id else self.env.company.id
        lines = []
        counter = [0]
        visited = set()

        def _walk(node_bom, parent_key, level):
            if node_bom.id in visited:
                return
            visited.add(node_bom.id)
            for line in node_bom.bom_line_ids.sorted("sequence"):
                product = line.product_id
                if not product:
                    continue
                counter[0] += 1
                node_key = "%s/%s_%s" % (parent_key, line.id, counter[0])
                child = self._engine_bom_find(product, company_id=company_id)
                has_child = bool(
                    child and child.id not in visited and child.bom_line_ids
                )
                lines.append({
                    "product_id": product.id,
                    "product_name": product.name,
                    "product_default_code": product.default_code or "",
                    "product_categ_id": product.categ_id.id,
                    "product_categ_name": product.categ_id.name or "",
                    "quantity": line.product_qty,
                    "product_uom_qty": line.product_qty,
                    "product_uom_id": line.product_uom_id.id,
                    "product_uom_name": line.product_uom_id.name or "",
                    "level": level,
                    "parent_node_key": parent_key,
                    "node_key": node_key,
                    "bom_line_id": line.id,
                    # v19.0.38.191.0 — BOM enfant du nœud (sous-ensemble/kit qui
                    # porte sa propre nomenclature). Permet l'édition canonique de
                    # la sous-BOM en modale depuis l'arbre du parent (drill-in).
                    # 0 pour une feuille (pièce sans sous-BOM).
                    "child_bom_id": child.id if child else 0,
                    "sequence": line.sequence,
                    "is_storable": product.is_storable,
                })
                if has_child:
                    _walk(child, node_key, level + 1)
            visited.discard(node_bom.id)

        _walk(bom, "", 0)
        return lines

    def action_view_lines(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.display_name,
            "res_model": "engine.bom.line",
            "view_mode": "list,form",
            "domain": [("bom_id", "=", self.id)],
            "context": {"default_bom_id": self.id},
        }


class EngineBomLine(models.Model):
    _name = "engine.bom.line"
    _description = "Composant de nomenclature de reconditionnement"
    _order = "sequence, id"
    _rec_name = "product_id"

    bom_id = fields.Many2one(
        "engine.bom", "Nomenclature", required=True, index=True,
        ondelete="cascade",
    )
    product_id = fields.Many2one(
        "product.product", "Composant", required=True, index=True,
        help="Composant = une VARIANTE produit (pas un template). Convention : "
             "1 template par fonction × marque (ex. 'Soupape Porsche'), "
             "différenciée par attributs (Code Moteur Porsche, Banc Culasse, "
             "Type, Position, Modele, Version). Pour un nouveau moteur, AJOUTER "
             "une variante (combinaison d'attributs) sur le template de la "
             "fonction — ne PAS créer un template par référence. Une réf "
             "partagée entre moteurs = la MÊME variante réutilisée (même "
             "default_code). Un sous-ensemble (Short bloc, Bloc/Vilebrequin "
             "assemblé, Culasse assemblée, Kits) est lui-même un composant qui "
             "porte sa propre nomenclature (BOM imbriquée).",
    )
    product_qty = fields.Float(
        "Quantité", default=1.0, required=True, digits="Product Unit of Measure",
    )
    product_uom_id = fields.Many2one(
        "uom.uom", "Unité",
        compute="_compute_product_uom_id", store=True, readonly=False,
        precompute=True,
    )
    sequence = fields.Integer("Séquence", default=10)
    company_id = fields.Many2one(
        related="bom_id.company_id", store=True, index=True,
    )
    # Tag rectif lu depuis le produit (raccourci affichage).
    engine_rectif_mode = fields.Selection(
        related="product_id.product_tmpl_id.engine_rectif_mode",
        string="Mode rectif", readonly=True,
    )
    # v19.0.38.62.0 (refonte BOM depuis nomenclature client) — colonne « Conso »
    # du document : l'opération du routing où CE composant est consommé. RECT pour
    # les pièces intégrées à la rectif (sous-pièces culasse, pistons, chemises…),
    # FAB pour celles montées à l'assemblage final (joints, distribution, quincaillerie).
    # Jumeau de mrp.bom.line.operation_id. Le point de consommation est DÉCOUPLÉ des
    # temps d'opération (une pièce peut traverser plusieurs étapes mais n'être
    # consommée qu'à une seule).
    operation_id = fields.Many2one(
        "engine.bom.operation", "Consommée à l'opération",
        domain="[('bom_id', '=', bom_id)]", ondelete="set null", index=True,
        help="Opération du routing où ce composant est consommé (colonne « Conso » "
             "de la nomenclature). Vide = consommé à l'assemblage final par défaut.",
    )
    # Champs compat mrp.bom.line (drop-in) lus par les consommateurs hérités
    # (sablage stabilots, devis verdict Matching/ES, checklist). Valeurs par
    # défaut ; re-seedées à la refonte BOM (F).
    always_replace = fields.Boolean(
        string="Toujours remplacée (stabilot)", default=False,
        help="Pièce remplacée systématiquement (joints, spis…) : exclue du contrôle qualité et mise au rebut automatiquement au sablage.",
    )
    included_in_matching = fields.Boolean(
        string="Inclus dans presta Matching", default=True,
        help="Cochée : pièce prise en charge dans le forfait Matching, donc non refacturée au client même si son verdict est « à remplacer ».",
    )
    included_in_es = fields.Boolean(
        string="Inclus dans presta ES", default=False,
        help="Cochée : pièce prise en charge dans le forfait Échange Standard, donc non refacturée au client même si son verdict est « à remplacer ».",
    )
    # v19.0.38.191.0 (Inc G — refonte zones / ES sablage partiel) — pièce qui passe
    # au sablage. Défaut True (comportement actuel inchangé tant que la donnée n'est
    # pas saisie). En ÉCHANGE STANDARD, les pièces NON sablables ne vont pas au
    # sablage : elles partent directement aux étagères du magasin (transfert EN
    # ATTENTE validé par le magasinier). Sans effet en Matching/Garantie/Usinage
    # (tout reste groupé sur le chariot du moteur). Le client peut ajuster ce flag
    # pièce par pièce sans coder.
    sablable = fields.Boolean(
        string="Sablable", default=True,
        help="Cochée (défaut) : la pièce passe au sablage. Décochée : pièce qui ne "
             "supporte pas le sablage (électronique, plastique, roulement scellé…). "
             "En Échange standard, les pièces non sablables sont rangées directement "
             "aux étagères magasin au lieu d'aller au sablage.",
    )
    # v19.0.38.85.0 — Composant OPTIONNEL (ajouté au besoin, ex. chemises de bloc).
    # Présent dans la nomenclature uniquement pour GUIDER la bonne référence ; il
    # n'est NI démonté NI consommé automatiquement. L'opérateur du poste l'ajoute à
    # la main au moment de l'opération s'il en a besoin (le rectifieur pose N
    # chemises depuis le magasin). Ignoré par le démontage (_engine_explode_leaves),
    # la checklist CQ (_get_exploded_bom_lines_for_checklist), le dispatch verdict
    # (_build_leaf_to_kit_index) et l'explosion phantom (explode). Aucune ligne
    # n'est optionnelle aujourd'hui → ces skips sont des no-op sur l'existant
    # (zéro régression matching/garantie).
    optional = fields.Boolean(
        string="Optionnel (ajouté au besoin)", default=False,
        help="Composant non systématique : présent dans la nomenclature pour "
             "guider la bonne référence, mais ni démonté ni consommé "
             "automatiquement. Ajouté à la main par l'opérateur au moment de "
             "l'opération si nécessaire (ex. chemises de bloc, posées par le "
             "rectifieur). Ignoré par le démontage, la checklist CQ et le dispatch "
             "des verdicts.",
    )

    @api.depends("product_id")
    def _compute_product_uom_id(self):
        for line in self:
            if not line.product_uom_id and line.product_id:
                line.product_uom_id = line.product_id.uom_id


class EngineBomOperation(models.Model):
    _name = "engine.bom.operation"
    _description = "Opération de nomenclature (routing reconditionnement)"
    _order = "sequence, id"

    bom_id = fields.Many2one(
        "engine.bom", "Nomenclature", required=True, index=True,
        ondelete="cascade",
    )
    sequence = fields.Integer("Séquence", default=10)
    # v19.0.38.92.0 — nom CALCULÉ (= libellé du type d'étape, + kit pour la
    # rectif). Plus aucune saisie : le type d'étape (porté par le poste) suffit à
    # identifier l'opération. Non stocké (colonne droppée en migration).
    name = fields.Char("Opération", compute="_compute_name", store=False)
    workcenter_id = fields.Many2one(
        "engine.workcenter", "Poste de travail", required=True,
        help="Poste de travail où s'exécute l'opération. Il PORTE le type "
             "d'étape (1 type = 1 poste = 1 emplacement) : l'opération en hérite "
             "automatiquement. Repris sur l'OF et utilisé pour le planning atelier.",
    )
    # v19.0.38.92.0 — type d'étape DÉRIVÉ du poste (related stocké) : la
    # correspondance type↔poste vit sur engine.workcenter (éditable admin),
    # plus resaisie ici. On ne choisit que le poste, le type suit.
    operation_type = fields.Selection(
        related="workcenter_id.operation_type", store=True, readonly=True,
        string="Type d'étape",
    )
    # v19.0.38.92.0 — sous-ensemble DÉRIVÉ du kit (le produit rectifié porte déjà
    # son engine_rectif_mode bloc/culasse/vilebrequin) : plus de resaisie. Non
    # stocké (colonne droppée en migration).
    subassembly = fields.Selection(
        related="kit_product_id.product_tmpl_id.engine_rectif_mode",
        store=False, readonly=True, string="Sous-ensemble",
    )
    kit_product_id = fields.Many2one(
        "product.product", "Kit reconditionné",
        help="Kit ancêtre rectifié par cette opération (Culasse Banc 1/2, Bloc, "
             "Vilebrequin) — sert au dispatch des pièces verdict=repair.",
    )
    # v19.0.38.92.0 — DÉRIVÉ du kit : une rectif est « optionnelle » (annulée si
    # rien à rectifier) SAUF la culasse, qui est aussi un pré-assemblage et tourne
    # donc toujours. Plus de saisie : le sous-ensemble (kit) détermine la règle.
    # (Ne PAS fondre dans operation_type : culasse et bloc partagent le même poste
    # RECT, donc le même type — la distinction vit ici, pas sur le type.)
    is_optional = fields.Boolean(
        "Optionnelle", compute="_compute_is_optional", store=True, readonly=True,
        help="Annulée si aucune pièce du kit n'a le verdict « à rectifier » "
             "(les non-optionnelles tournent toujours). Dérivé : toute rectif est "
             "optionnelle sauf la culasse (pré-assemblage systématique).",
    )
    # v19.0.38.86.0 — champ `source` (provenance inline/stock) RETIRÉ : redondant
    # avec le contenu du chariot. Inline vs « pris fini au stock » est désormais
    # déterminé par CE QUE LE MAGASIN CHARGE sur le chariot (wizard « Remplir le
    # chariot » : sous-ensemble fini OU pièces à rectifier) — un seul mécanisme.
    # v19.0.38.62.0 — temps de charge prévu de l'opération (colonnes VALO/SABL/
    # RECT/FAB du document : ex. Culasse RECT 3h30). Alimente le planning atelier
    # (Gantt) ; saisi en minutes. Les temps spécifiques par pièce du document
    # (Variocam 15min…) sont agrégés ici, pas par ligne.
    duration_expected = fields.Float(
        "Durée prévue (min)", default=0.0,
        help="Temps de charge prévu de l'opération, en minutes (planning atelier).",
    )
    # v19.0.38.138.0 — « Flux applicables » : la condition de routing par flux est
    # de retour, mais portée par le POSTE (engine.workcenter.serves_*), pas par
    # chaque opération. Avantage : toute BOM qui réutilise les postes hérite du bon
    # routing sans paramétrage par BOM (reproductible). Ici on n'expose qu'un
    # LIBELLÉ lecture seule pour voir, depuis la BOM, quels flux l'op desservira
    # (la config réelle se fait sur le poste). Le filtre vit dans
    # engine.refurbish.order._engine_ensure_operations (poste._serves_workflow).
    flow_applicability_label = fields.Char(
        "Flux desservis", compute="_compute_flow_applicability_label",
        help="Flux pour lesquels cette opération sera instanciée sur l'OF "
             "(déterminé par le poste). Se configure sur le poste de travail.",
    )
    company_id = fields.Many2one(
        related="bom_id.company_id", store=True, index=True,
    )

    @api.depends(
        "workcenter_id.serves_matching", "workcenter_id.serves_es",
        "workcenter_id.serves_garantie", "workcenter_id.serves_usinage",
        "workcenter_id.serves_magasin_batch",
    )
    def _compute_flow_applicability_label(self):
        labels = [
            ("serves_matching", _("Matching")),
            ("serves_es", _("Échange std")),
            ("serves_garantie", _("Garantie")),
            ("serves_usinage", _("Usinage")),
            ("serves_magasin_batch", _("Fab magasin")),
        ]
        for op in self:
            wc = op.workcenter_id
            served = [lbl for f, lbl in labels if wc and wc[f]]
            op.flow_applicability_label = ", ".join(served) if served else _("Aucun")

    @api.depends("operation_type", "kit_product_id", "kit_product_id.display_name")
    def _compute_name(self):
        """Nom auto = libellé du type d'étape ; pour la rectif on suffixe le kit
        (« Rectification — Culasse B1 ») pour distinguer les rectifs d'un même
        moteur en planning/dashboard. Plus aucune saisie."""
        labels = dict(
            self.env["engine.workcenter"]._fields["operation_type"]
            ._description_selection(self.env)
        )
        for op in self:
            if op.operation_type == "rectif" and op.kit_product_id:
                op.name = _("Rectification — %s") % op.kit_product_id.display_name
            else:
                op.name = labels.get(op.operation_type) or _("Opération")

    @api.depends("operation_type", "subassembly")
    def _compute_is_optional(self):
        """v19.0.38.218.0 (B2 — fusion 1-op) — l'op rectif d'un SOUS-ENSEMBLE
        (culasse/bloc/vilo) ASSEMBLE le sous-ensemble à son finish (fusion
        RECT+ASSY) → elle n'est JAMAIS optionnelle : même sans pièce à rectifier
        (tout keep), elle doit tourner pour matérialiser le sous-ensemble (sinon
        954/955 jamais produits, incohérent avec la culasse). Avant : seule la
        culasse était non-optionnelle → bloc/vilo annulés en all-keep = bug.
        Une rectif SANS sous-ensemble (cas générique) reste optionnelle."""
        for op in self:
            op.is_optional = (
                op.operation_type == "rectif" and not op.subassembly
            )

    def _engine_operation_vals(self, order):
        """Valeurs pour instancier une engine.refurbish.operation depuis ce
        modèle d'opération (copie type/poste/kit/optionnel sur l'OF).

        v19.0.38.86.0 — plus de champ `source` : inline vs stock est déterminé par
        le contenu du chariot (ce que le magasin charge), pas par une config d'op.
        """
        self.ensure_one()
        return {
            "refurbish_order_id": order.id,
            "name": self.name,
            "sequence": self.sequence,
            "operation_type": self.operation_type,
            "workcenter_id": self.workcenter_id.id or False,
            "subassembly": self.subassembly or False,
            "kit_product_id": self.kit_product_id.id or False,
            "is_optional": self.is_optional,
            # decompose = prête (1ère étape) ; le reste en attente.
            "state": "ready" if self.operation_type == "decompose" else "pending",
        }
