# -*- coding: utf-8 -*-
# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).
"""Engine control templates.

Archi 3 niveaux : section → subsection → line. Tolérances Float directement
sur template.line (snapshot sur measure). Templates dédiés par config moteur
(V6/V8/Flat-4) + variant vilo (V1-M4). Catch-all auto phase=diagnostic.

Modèles définis :
  - engine.control.template
  - engine.control.template.section
  - engine.control.template.subsection
  - engine.control.template.line
  - engine.control.template.option
"""
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)


class EngineControlTemplate(models.Model):
    """Configuration d'un contrôle qualité (structure 3 niveaux)."""

    _name = "engine.control.template"
    _description = "Engine Control — Template"
    # Tri par control_type_id (qui suit la sequence
    # via engine.control.type._order = 'sequence, id').
    _order = "control_type_id, name, id desc"

    # ──────────────────────────────────────────────────────────────────
    # Identification
    # ──────────────────────────────────────────────────────────────────
    # v19.0.38.52.0 — Nom AUTO pour les modèles de type « Démontage /
    # Valorisation » : « RT » + nom de la variante moteur, resynchronisé si le
    # nom du produit change. Champ calculé-éditable : pour les AUTRES types, le
    # compute n'assigne rien → le nom reste libre (saisi à la main).
    name = fields.Char(
        required=True, compute="_compute_template_name",
        store=True, readonly=False,
    )
    state = fields.Selection(
        selection=[
            ("draft", "Brouillon"),
            ("active", "Actif"),
            ("archived", "Archive"),
        ],
        default="draft",
        required=True,
    )
    active = fields.Boolean(default=True)
    display_name = fields.Char(compute="_compute_display_name", store=True)

    # v19.0.38.28.0 — Modèle « standard » réutilisable (squelette). Porte la
    # structure complète (sections / groupes / sous-sections / lignes /
    # contrôles / tolérances) mais SANS produits ni variante. Sert de point de
    # départ pour créer le modèle d'un nouveau moteur (action_create_from_standard).
    # copy=False : un modèle issu du standard n'est PAS lui-même un standard.
    # Exclu du matching runtime (cf engine_refurbish_operation _engine_open_*).
    is_standard = fields.Boolean(
        string="Modèle standard (squelette réutilisable)",
        default=False,
        copy=False,
        help="Squelette de référence (structure + tolérances, sans pièce) "
             "servant de base à « Créer depuis le standard ». Exclu du "
             "matching : jamais appliqué directement sur un OF.",
    )

    # Multi-company. Master data scopé par société (Check Engine vs autres
    # branches). Default = company de l'utilisateur courant.
    company_id = fields.Many2one(
        "res.company",
        string="Société",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )

    # ──────────────────────────────────────────────────────────────────
    # Scope (phase + filtres dossier/moteur/WO)
    # ──────────────────────────────────────────────────────────────────
    # `control_type_code` related store = utilisé en Python
    # (if control_type_code == 'X') et dans les attributs invisible XML.
    control_type_id = fields.Many2one(
        "engine.control.type",
        string="Type de contrôle",
        required=True,
        ondelete="restrict",
        index=True,
        default=lambda self: self.env.ref(
            "octavize_check_engine.control_type_valorisation",
            raise_if_not_found=False,
        ),
    )
    control_type_code = fields.Char(
        related="control_type_id.code",
        store=True,
        index=True,
        readonly=True,
    )
    control_type_description = fields.Text(
        related="control_type_id.description",
        readonly=True,
    )
    # Related store pour faciliter test JS / XML invisibles. Si False : pas de
    # produit BOM ni verdict, juste mesures + commentaires + photos + marge
    # rectif.
    control_type_verdict_on_lines = fields.Boolean(
        related="control_type_id.verdict_on_lines",
        store=True,
        readonly=True,
    )

    # Ciblage produit/BOM unifié pour TOUS les types (valorisation, CQ, rectif,
    # garantie). Pattern user-friendly :
    # 1) admin choisit un product.template parent (ex: "Moteur M97.01" ou
    #    "Vilebrequin Porsche"),
    # 2) admin choisit une variante (ex: "Bloc Fonte" ou "V1").
    # Le système calcule automatiquement product_id (le product.product variant
    # correspondant) et bom_id (BOM par défaut associée — pour les types rectif
    # on n'a pas besoin de BOM, juste du product_id pour matcher le WO Rectif).
    product_tmpl_id = fields.Many2one(
        "product.template",
        string="Produit parent",
        help="Produit ciblé par ce contrôle (ex. « Moteur M97.01 », "
             "« Vilebrequin Porsche »). Filtre le choix de la variante "
             "ci-dessous.",
    )
    # M2o direct vers product.product : l'admin sélectionne LA variante finale
    # (ex: "Vilebrequin Porsche (V1)") en 1 clic. Le domain dynamique limite
    # aux variants du parent.
    product_id = fields.Many2one(
        "product.product",
        string="Variante",
        domain="[('product_tmpl_id', '=', product_tmpl_id)]",
        help="Variante exacte contrôlée. Détermine la BOM auto et sert de "
             "clé de matching du modèle avec l'OF.",
    )
    bom_id = fields.Many2one(
        "engine.bom",
        string="BOM associée (auto)",
        compute="_compute_bom_from_product",
        store=True,
        help="BOM de la variante, calculée automatiquement. Sert à matcher "
             "l'OF pour les types valorisation/CQ. Vide pour les rectifs "
             "(aucun stock impacté).",
    )
    bom_warning = fields.Char(
        compute="_compute_bom_warning",
        help="Avertit quand le type exige une BOM mais qu'aucune n'est "
             "trouvée pour la variante choisie.",
    )

    # ──────────────────────────────────────────────────────────────────
    # Comportement (trigger / gate / stabilots lus sur self.control_type_id)
    # ──────────────────────────────────────────────────────────────────

    # ──────────────────────────────────────────────────────────────────
    # Structure imbriquée v3.23 : sections → subsections → lines
    # ──────────────────────────────────────────────────────────────────
    section_ids = fields.One2many(
        "engine.control.template.section",
        "template_id",
        string="Sections (tableaux)",
        copy=True,
    )
    # v3.23-p : 4 niveaux. product_group inséré entre section et subsection.
    product_group_ids = fields.One2many(
        "engine.control.template.product_group",
        "template_id",
        string="Groupes produit (tous niveaux)",
        copy=False,
    )
    subsection_ids = fields.One2many(
        "engine.control.template.subsection",
        "template_id",
        string="Sous-tableaux de saisie (toutes hiérarchies)",
        copy=False,
    )
    line_ids = fields.One2many(
        "engine.control.template.line",
        "template_id",
        string="Lignes de contrôle (toutes hiérarchies)",
        copy=False,
    )

    section_count = fields.Integer(compute="_compute_counts")
    product_group_count = fields.Integer(compute="_compute_counts")
    subsection_count = fields.Integer(compute="_compute_counts")
    line_count = fields.Integer(compute="_compute_counts")

    # v28.0.27 (2026-05-19) — Liste de toutes les bom_lines disponibles dans
    # la cascade phantom de bom_id. Utilisé comme domain du picker
    # bom_line_id sur les product_groups : l'admin ne peut sélectionner que
    # des bom_lines qui existent réellement dans la cascade phantom.
    bom_line_ids_available = fields.Many2many(
        "engine.bom.line",
        compute="_compute_bom_line_ids_available",
        string="Bom lines disponibles (cascade phantom)",
        help="Lignes de BOM issues de l'explosion de la cascade phantom. "
             "Restreint le picker de ligne BOM des groupes aux lignes "
             "réellement présentes.",
    )

    # v29.0.4 — Scope par section : {section_id: [bom_line_ids]}
    bom_line_scope_by_section = fields.Json(
        compute="_compute_bom_line_scope_by_section",
        string="Scope bom_lines par section",
        help="Lignes BOM autorisées par section. Restreint le picker de "
             "ligne BOM des groupes au périmètre de leur section parente.",
    )

    @api.depends(
        "section_ids", "section_ids.source_bom_id",
        "section_ids.source_bom_id.bom_line_ids",
        "section_ids.source_bom_line_id",
    )
    def _compute_bom_line_scope_by_section(self):
        """Scope = bom_lines internes de la sub-BOM + bom_line parente
        qui pointe vers cette sub-BOM (= la pièce racine elle-même).

        Sémantique : quand on contrôle "Culasse Banc 1", on contrôle :
          - les 26 pièces internes (BOM-CULASSE-B1) : AAC, soupapes, etc.
          - ET la culasse elle-même en tant qu'ensemble physique
            (épreuve pression, planéité, couvre, paliers...).
        Donc le scope du picker inclut les 2 sources.
        """
        for tpl in self:
            scope = {}
            for sec in tpl.section_ids:
                if not sec.source_bom_id:
                    continue
                ids = list(sec.source_bom_id.bom_line_ids.ids)
                if sec.source_bom_line_id and sec.source_bom_line_id.id not in ids:
                    ids.append(sec.source_bom_line_id.id)
                scope[str(sec.id)] = ids
            tpl.bom_line_scope_by_section = scope

    def action_import_structure_from_bom(self):
        """v29.0.4 — Crée automatiquement la structure sections miroir de
        la cascade phantom de bom_id.

        Pour chaque sub-BOM phantom de la cascade :
        - 1 section avec source_bom_id = sub-BOM
        - 1 PG is_catchall (vide) pour récupérer les bom_lines non couvertes

        L'admin ajoute ensuite manuellement les PGs spécifiques (pièces qu'il
        veut contrôler en détail) avec leurs subsections (visuel, métro…).

        Idempotent : skip les sections déjà existantes (par source_bom_id).
        """
        self.ensure_one()
        if not self.bom_id:
            raise UserError(_(
                "Le template doit avoir une BOM associée pour importer "
                "la structure."
            ))
        bom_product = (
            self.bom_id.product_id
            or self.bom_id.product_tmpl_id.product_variant_id
        )
        if not bom_product:
            raise UserError(_(
                "La BOM %s n'a pas de produit/variant associé."
            ) % (self.bom_id.code or self.bom_id.id))
        try:
            boms_done, _lines_done = self.bom_id.explode(bom_product, 1.0)
        except Exception as e:
            raise UserError(_(
                "Échec de l'explode BOM : %s"
            ) % str(e))

        Section = self.env["engine.control.template.section"]
        PG = self.env["engine.control.template.product_group"]
        # boms_done = [(bom, vals), ...] avec vals['parent_line'] (False
        # pour la racine). On crée les sections dans l'ordre top-down.
        section_by_bom_id = {}
        # Trie pour traiter le root d'abord
        sorted_boms = sorted(
            boms_done,
            key=lambda b: (b[1].get("parent_line") and b[1].get("parent_line").id or 0,),
        )
        for sub_bom, vals in sorted_boms:
            existing = Section.search([
                ("template_id", "=", self.id),
                ("source_bom_id", "=", sub_bom.id),
            ], limit=1)
            if existing:
                section_by_bom_id[sub_bom.id] = existing
                continue
            parent_line = vals.get("parent_line")
            parent_section = False
            if parent_line:
                # Cherche la section dont source_bom_id = bom_id du parent_line
                parent_bom_id = parent_line.bom_id.id
                parent_section = section_by_bom_id.get(parent_bom_id)
            section_name = (
                parent_line.product_id.display_name
                if parent_line and parent_line.product_id
                else (sub_bom.product_id.display_name if sub_bom.product_id else sub_bom.code or "Section")
            )
            max_seq = max(
                (s.sequence for s in self.section_ids if not s.parent_id), default=0,
            )
            new_sec = Section.create({
                "template_id": self.id,
                "name": section_name,
                "parent_id": parent_section.id if parent_section else False,
                "source_bom_id": sub_bom.id,
                "source_bom_line_id": parent_line.id if parent_line else False,
                "sequence": max_seq + 10,
            })
            section_by_bom_id[sub_bom.id] = new_sec
            # PG catch-all vide pour cette section
            PG.create({
                "section_id": new_sec.id,
                "name": _("Autres pièces — %s") % section_name,
                "is_catchall": True,
                "sequence": 1000,
            })
        return {"created_sections": len(section_by_bom_id)}

    @api.depends("bom_id")
    def _compute_bom_line_ids_available(self):
        """Toutes les bom_lines de la cascade phantom de bom_id.

        Inclut :
        - Les FEUILLES (lines_done de bom.explode) — pieces basses cascadees
        - Les NOEUDS INTERMEDIAIRES (parent_lines des sub-BOMs phantoms)
          qui sont elles-memes des bom_lines pointant vers des produits
          porteurs de sub-BOM (Culasse B1, Bloc moteur, Vilebrequin, etc.)

        Sans inclure les noeuds intermediaires, un PG pointant vers
        "Culasse B1" ne trouverait aucune bom_line a matcher (car
        bom.explode() eclate la culasse au profit de ses pieces enfants).
        """
        BomLine = self.env["engine.bom.line"]
        for tpl in self:
            if not tpl.bom_id:
                tpl.bom_line_ids_available = BomLine
                continue
            bom_product = (
                tpl.bom_id.product_id
                or tpl.bom_id.product_tmpl_id.product_variant_id
            )
            if not bom_product:
                tpl.bom_line_ids_available = BomLine
                continue
            # v19.0.37.43.0 (bug E2E Augustin 2026-06-03) — descente RECURSIVE
            # de TOUTE la cascade (sous-BOM normales ET phantom), pas seulement
            # explode() qui s'arrete aux BOM NORMALES. La BOM M97 est
            # nested-NORMAL (moteur -> Short bloc -> Kit Bloc/Vilebrequin) :
            # explode() traitait Short bloc comme une feuille -> le picker ne
            # proposait que le 1er niveau (Short bloc, culasses, pompe, vis) et
            # l'admin ne pouvait PAS cibler le vilebrequin/bloc imbriques, qui
            # retombaient alors dans le catch-all (incoherence remontee par
            # Augustin). On parcourt desormais tout l'arbre en descendant
            # chaque bom_line qui porte une sous-BOM (quel que soit son type).
            Bom = self.env["engine.bom"]
            ids = set()
            visited = set()
            stack = [tpl.bom_id]
            while stack:
                bom = stack.pop()
                if not bom or bom.id in visited:
                    continue
                visited.add(bom.id)
                for line in bom.bom_line_ids:
                    found = Bom._bom_find(
                        line.product_id, company_id=tpl.company_id.id,
                    )
                    child = (
                        found.get(line.product_id)
                        if isinstance(found, dict) else found
                    )
                    # v19.0.38.96.0 (Augustin go-live) — un nœud FABRIQUÉ
                    # (sous-ensemble : culasse assemblée, short bloc, kits) n'est
                    # PAS une pièce à contrôler au démontage : il se *reconstruit*
                    # plus tard, il n'existe pas comme pièce nue sur la table de
                    # valorisation. On DESCEND à travers lui (pour atteindre ses
                    # feuilles) mais on ne le propose JAMAIS dans le picker. Seules
                    # les FEUILLES (composants nus) sont contrôlables. Sinon le
                    # choix de pièces mélangeait le composant fabriqué ET ses
                    # propres composants (incohérence remontée par Augustin).
                    if child and child.bom_line_ids:
                        stack.append(child)
                        continue
                    if line.id:
                        ids.add(line.id)
            tpl.bom_line_ids_available = BomLine.browse(list(ids))
    session_ids = fields.One2many(
        "engine.control.session",
        "template_id",
        string="Sessions generees",
    )
    session_count = fields.Integer(compute="_compute_session_count")

    # v3.24-l-nonies (2026-05-15) : DROP _sql_constraints code_version_uniq
    # (fields code + version supprimés).

    # ──────────────────────────────────────────────────────────────────
    # Computes
    # ──────────────────────────────────────────────────────────────────
    @api.depends("name")
    def _compute_display_name(self):
        for tpl in self:
            tpl.display_name = tpl.name or _("New template")

    @api.depends("control_type_code", "product_id", "product_id.display_name")
    def _compute_template_name(self):
        """Type « Démontage / Valorisation » (code=valorisation) avec une variante
        ciblée → nom forcé « RT <nom du produit> » (suit le nom du produit). Pour
        tout autre type, on n'assigne rien : le nom reste libre (saisi à la main)."""
        for tpl in self:
            if tpl.control_type_code == "valorisation" and tpl.product_id:
                tpl.name = "RT %s" % (tpl.product_id.display_name or "")

    # v3.23-v (2026-05-15) : DROP _compute_workcenter_id (field workcenter_id
    # supprimé, routing_operation_id.workcenter_id porte la valeur).

    @api.depends("section_ids", "product_group_ids",
                 "subsection_ids", "line_ids")
    def _compute_counts(self):
        for tpl in self:
            tpl.section_count = len(tpl.section_ids)
            tpl.product_group_count = len(tpl.product_group_ids)
            tpl.subsection_count = len(tpl.subsection_ids)
            tpl.line_count = len(tpl.line_ids)

    @api.depends("session_ids")
    def _compute_session_count(self):
        for tpl in self:
            tpl.session_count = len(tpl.session_ids)

    # v3.24-l-nonies (2026-05-15) : product_id est désormais stocké
    # directement (admin sélectionne LA variante en 1 clic). On compute
    # uniquement bom_id depuis product_id pour les types valorisation/CQ.
    @api.depends("product_id", "company_id")
    def _compute_bom_from_product(self):
        Bom = self.env["engine.bom"]
        for tpl in self:
            tpl.bom_id = False
            if tpl.product_id:
                bom_dict = Bom._bom_find(
                    tpl.product_id,
                    company_id=tpl.company_id.id or self.env.company.id,
                )
                tpl.bom_id = bom_dict.get(tpl.product_id, Bom)

    @api.depends("product_id", "bom_id", "control_type_id.verdict_on_lines",
                 "control_type_id.code")
    def _compute_bom_warning(self):
        for tpl in self:
            tpl.bom_warning = ""
            # Pour les types rectif on s'en fout (pas de stock impacté).
            if tpl.control_type_id.code in (
                "rectif_bloc", "rectif_culasse", "rectif_vilebrequin",
            ):
                continue
            if tpl.product_id and not tpl.bom_id:
                tpl.bom_warning = _(
                    "⚠ Aucune BOM trouvée pour la variante '%(p)s'. Le "
                    "matching avec la MO ne fonctionnera pas tant que la "
                    "BOM n'est pas créée.", p=tpl.product_id.display_name,
                )

    # ──────────────────────────────────────────────────────────────────
    # Constraints
    # ──────────────────────────────────────────────────────────────────
    # v3.23 : constraint catchall unique déplacée sur la subsection elle-même
    # (sinon le constrain template ne se déclenche pas quand on crée une
    # subsection sans toucher section_ids du template). Cf
    # EngineControlTemplateSubsection._check_catchall_unique_per_template.

    # ──────────────────────────────────────────────────────────────────
    # Verrouillage modification post-activation
    # ──────────────────────────────────────────────────────────────────
    # v3.24-l-nonies : product_tmpl_id + product_id (M2o direct) remplacent
    # bom_id + engine_operation_id (drop). Variant vilo désormais identifié
    # par product.product natif Odoo (drop engine.crankshaft.variant).
    # v3.24-l-nonies : drop "code" du frozenset (field supprimé).
    _LOCKED_FIELDS = frozenset({
        "control_type_id",
        "product_tmpl_id", "product_id",
    })

    def write(self, vals):
        locked = self.filtered(
            lambda t: t.state == "active" and t.session_ids
        )
        if locked and self._LOCKED_FIELDS & set(vals.keys()):
            raise UserError(_(
                "Le template '%(name)s' est actif et a deja genere des "
                "sessions. Repasser en brouillon pour modifier.",
                name=", ".join(locked.mapped("display_name")),
            ))
        return super().write(vals)

    # ──────────────────────────────────────────────────────────────────
    # Actions
    # ──────────────────────────────────────────────────────────────────
    def action_activate(self):
        self.ensure_one()
        if self.state == "active":
            return
        if not self.section_ids:
            raise UserError(_(
                "Impossible d'activer un template sans section de contrôle."
            ))
        # v3.24-b (2026-05-15) : si verdict_on_lines=True, exiger un product_id
        # sur tous les product_groups (sauf catchall qui est auto). Sinon le
        # diagnostic ne peut pas faire de verdict par pièce.
        if self.control_type_id.verdict_on_lines:
            pgs_without_product = self.product_group_ids.filtered(
                lambda pg: not pg.product_id and not pg.is_catchall
            )
            if pgs_without_product:
                raise UserError(_(
                    "Le type de contrôle '%(t)s' exige un verdict par pièce "
                    "(verdict_on_lines coché). Les groupes suivants n'ont "
                    "PAS de produit BOM renseigné, impossible d'activer :\n%(g)s",
                    t=self.control_type_id.name,
                    g="\n".join("- " + pg.name for pg in pgs_without_product),
                ))
        collisions = self._find_matching_collisions()
        if collisions:
            raise UserError(_(
                "Conflit : un autre template actif a deja les memes criteres "
                "(control_type_id + product_tmpl_id + "
                "product_attribute_value_ids). Templates en conflit :\n%s",
                "\n".join(collisions.mapped("display_name")),
            ))
        self.state = "active"

    def action_archive_template(self):
        for tpl in self:
            tpl.state = "archived"
            tpl.active = False

    def action_back_to_draft(self):
        """v3.23-p : autorisé même si des sessions existent.

        Les sessions générées avant repassage en brouillon gardent leurs
        snapshots de tolérances + options : pas de re-calcul.
        """
        for tpl in self:
            if tpl.session_ids and not tpl.session_ids.filtered(lambda s: not s.is_preview):
                # Que des sessions preview → unlink puis OK
                tpl.session_ids.unlink()
            tpl.state = "draft"

    # v3.24-l-nonies (2026-05-15) : DROP action_new_version (versioning custom
    # inutilisé). Le user édite directement les templates (gate via state +
    # _LOCKED_FIELDS suffit).

    def copy(self, default=None):
        default = dict(default or {})
        if "state" not in default:
            default["state"] = "draft"
        if "name" not in default:
            default["name"] = _("Copie de %s") % (self.name or "")
        return super().copy(default)

    @api.model_create_multi
    def create(self, vals_list):
        """v19.0.38.30.0 — Auto-remplissage depuis le STANDARD DU TYPE.

        Quand on crée un modèle de contrôle d'un type qui porte un modèle
        standard (engine.control.type.standard_template_id), et qu'aucune
        structure n'est fournie, on recopie la structure du standard (sections /
        contrôles / tolérances, pièces vides). Concrètement : « créer un modèle
        de type Démontage / Valorisation → la structure standard est déjà là, il
        ne reste qu'à ajuster les pièces » (décision Augustin 2026-06-04)."""
        records = super().create(vals_list)
        for rec in records:
            rec._populate_from_type_standard()
        return records

    def _populate_from_type_standard(self):
        """Recopie la structure du standard du type dans ce modèle (vide,
        non-standard). Via dump/restore : ⚠ copy() natif CORROMPT l'arbre
        imbriqué (sections parent_id self-récursif + groupes à double parent
        template_id/section_id → liens parent emmêlés entre source et copie,
        corruption observée 2026-06-04). Le standard a déjà les pièces vides,
        rien à nettoyer. No-op si pas de standard / déjà rempli / est le standard."""
        self.ensure_one()
        if self.env.context.get("skip_standard_autofill"):
            return
        if self.is_standard or self.section_ids:
            return
        std = self.control_type_id.standard_template_id
        if not std or std == self or not std.is_standard or not std.section_ids:
            return
        for root in std.section_ids.filtered(
            lambda s: not s.parent_id
        ).sorted(key=lambda s: (s.sequence, s.id)):
            self.restore_subtree(
                std.dump_subtree("engine.control.template.section", root.id)
            )

    # ──────────────────────────────────────────────────────────────────
    # Aperçu de la matrice (preview worksheet)
    # ──────────────────────────────────────────────────────────────────
    def action_preview_worksheet(self):
        self.ensure_one()
        if not self.section_ids:
            raise UserError(_(
                "Ce modele n'a aucune section. Ajoutez-en avant de "
                "prévisualiser la matrice."
            ))
        Session = self.env["engine.control.session"]
        old = Session.search([
            ("template_id", "=", self.id),
            ("is_preview", "=", True),
            ("create_uid", "=", self.env.user.id),
        ])
        if old:
            old.unlink()
        session = Session.create({
            "template_id": self.id,
            "is_preview": True,
            "state": "draft",
        })
        self._create_session_lines_from_template(
            session, motor_bom=self.bom_id or None,
        )
        return {
            "type": "ir.actions.act_window",
            "name": _("Aperçu — %s", self.display_name),
            "res_model": "engine.control.session",
            "res_id": session.id,
            "view_mode": "form",
            "target": "current",
            "context": {"default_is_preview": True},
        }

    # ──────────────────────────────────────────────────────────────────
    # Algorithme création session v3.23
    # ──────────────────────────────────────────────────────────────────
    def _create_session_lines_from_template(self, session,
                                            motor_model=None, motor_serie=None,
                                            variant=None, motor_bom=None):
        """Génère les engine.control.line + measures selon l'archi v3.23-p (4 niveaux).

        Itère section → product_group → subsection → template_line, et crée
        1 engine.control.line par (template_line × position), avec snapshots
        product_id + rectif_control_type_id depuis le product_group parent.

        Le verdict consolidé par produit BOM est calculé runtime via
        engine.control.session.line_count_keep/repair/replace (group by
        product_id) + utilisé dans _apply_business_effects_diag.

        Phase=diagnostic uniquement : catch-all auto = 1 line par bom_line
        restante (hors always_replace, hors couvertes), input_type=selection,
        attachée au product_group is_catchall=True s'il existe.
        """
        self.ensure_one()
        Line = self.env["engine.control.line"]
        Measure = self.env["engine.control.measure"]

        # v28.0.27 (2026-05-19) — Source de vérité = pg.bom_line_id (direct).
        # Si le PG a une bom_line_id renseignée → on utilise cette bom_line
        # tel quelle (pas de lookup nécessaire). Fallback legacy : si le PG
        # n'a que product_id, on cherche la première bom_line de la cascade
        # phantom matching ce product_id (bom_by_product).
        #
        # Pour les pièces shared B1/B2 (Soupape ADM apparaît 2× dans la
        # cascade), 2 PGs distincts (chacun avec sa propre bom_line_id)
        # permettent de distinguer Banc 1 vs Banc 2. Sans bom_line_id, le
        # fallback ne voit que la 1ère bom_line trouvée en DFS.
        bom_by_product = {}
        bom_qty_by_product = {}
        cascade_bom_line_ids = set()
        # v19.0.38.105.0 — produits qui sont des NŒUDS D'ASSEMBLAGE (sous-BOM) :
        # ils n'existent PAS physiquement sur le chariot après démontage (éclatés
        # en feuilles) → à exclure du catch-all (on ne contrôle que les feuilles).
        assembly_product_ids = set()
        if motor_bom:
            company_id = motor_bom.company_id.id or self.env.company.id
            visited_boms = set()

            def _deep_explode(bom, product, qty):
                # v19.0.36.85.0 (Augustin 2026-05-31) — explosion RÉCURSIVE qui
                # descend AUSSI dans les sous-BOM NORMALES. Depuis le refactor
                # multi-OF, les kits Culasse/Bloc/Vilo sont en type=normal →
                # bom.explode() natif s'y ARRÊTE (il ne recurse que le phantom).
                # Or le CQ Valorisation inspecte les pièces INTERNES de ces kits
                # (culasse nue, soupapes, ressorts, guides…). Sans cette
                # descente, leurs sections restaient « vides » et les kits
                # tombaient en bloc au catch-all (Augustin 2026-05-31).
                if not bom or bom.id in visited_boms:
                    return
                visited_boms.add(bom.id)
                try:
                    _bd, lines = bom.explode(product, qty)
                except Exception:  # noqa: BLE001
                    return
                for bl, vals in lines:
                    if not bl.product_id:
                        continue
                    cascade_bom_line_ids.add(bl.id)
                    bom_by_product.setdefault(bl.product_id.id, bl)
                    q = vals.get("qty") or bl.product_qty or 0.0
                    bom_qty_by_product[bl.product_id.id] = (
                        bom_qty_by_product.get(bl.product_id.id, 0.0) + q
                    )
                    sub = self.env["engine.bom"]._bom_find(
                        bl.product_id, company_id=company_id,
                    ).get(bl.product_id)
                    if sub and sub.bom_line_ids:
                        # Nœud d'assemblage : exclu du catch-all (pas une feuille
                        # physique). On descend quand même dans ses feuilles.
                        assembly_product_ids.add(bl.product_id.id)
                    if sub and sub.id not in visited_boms and sub.bom_line_ids:
                        _deep_explode(sub, bl.product_id, q)

            bom_product = (
                motor_bom.product_id
                or motor_bom.product_tmpl_id.product_variant_id
            )
            if bom_product:
                _deep_explode(motor_bom, bom_product, 1.0)

        covered_product_ids = set()
        seq_counter = [0]

        def render_section(section, depth=1):
            seq_counter[0] += 100
            header_name = section.name
            if depth > 1:
                header_name = ("→ " * (depth - 1)) + section.name
            Line.create({
                "session_id": session.id,
                "name": header_name,
                "sequence": seq_counter[0],
                "display_type": "line_section",
                # v3.24-t : header visuel = required_min=0 (jamais filtré).
                "required_min": 0,
            })

            children = section.child_ids.sorted(key=lambda s: (s.sequence, s.id))
            if children:
                for child in children:
                    render_section(child, depth=depth + 1)
                return

            for pg in section.product_group_ids.sorted(
                key=lambda p: (p.sequence, p.id)
            ):
                if pg.is_catchall:
                    continue
                # v28.0.27 : matching prioritaire via bom_line_id.
                # Si pg.bom_line_id renseigné → on prend cette bom_line si
                # elle est dans la cascade actuelle (sinon skip = mismatch
                # template/BOM). Sinon fallback legacy product_id.
                matched_bl = None
                if pg.bom_line_id and motor_bom:
                    if pg.bom_line_id.id in cascade_bom_line_ids:
                        matched_bl = pg.bom_line_id
                        covered_product_ids.add(pg.bom_line_id.product_id.id)
                    else:
                        # v19.0.36.85.0 (Augustin 2026-05-31) — bom_line_id figé
                        # au seed absent de la cascade (BOM restructurée) : au
                        # lieu de SKIP (section vide + pièce renvoyée au
                        # catch-all), on retombe sur le PRODUIT (sa bom_line
                        # équivalente dans la cascade courante).
                        fb = pg.product_id or pg.bom_line_id.product_id
                        matched_bl = bom_by_product.get(fb.id) if fb else None
                        if not matched_bl:
                            continue
                        covered_product_ids.add(fb.id)
                elif pg.product_id and motor_bom:
                    matched_bl = bom_by_product.get(pg.product_id.id)
                    if not matched_bl:
                        continue
                    covered_product_ids.add(pg.product_id.id)

                seq_counter[0] += 50
                # Header product_group : header visuel "line_subsection"
                # (réutilise le display_type existant — pas de nouveau type
                # pour ne pas casser les rapports / vues legacy).
                Line.create({
                    "session_id": session.id,
                    "name": pg.name,
                    "sequence": seq_counter[0],
                    "display_type": "line_subsection",
                    # v3.24-t : header visuel = required_min=0 (jamais filtré).
                    "required_min": 0,
                })

                # v3.23-q45 : si PG "Contrôle par pièce" coché, nb de copies
                # = qty BOM (chaque pièce physique a sa propre session line).
                # Sinon 1 copie (cas normal). positions_count reste sur sub
                # (= nb de mesures internes par pièce, ex: 3 cyl d'une culasse).
                pieces_count = 1
                if pg.positions_are_separate_parts and matched_bl:
                    # v28.0.27 : si bom_line_id renseigné sur le PG, on prend
                    # la qty de CETTE bom_line spécifique (pas la somme
                    # cascade — c'est l'admin qui a choisi le banc cible).
                    # Sinon (legacy product_id seul), on prend la qty totale
                    # cumulée dans la cascade.
                    if pg.bom_line_id:
                        pieces_count = max(1, int(matched_bl.product_qty or 1))
                    else:
                        total_qty = bom_qty_by_product.get(
                            pg.product_id.id, matched_bl.product_qty or 1,
                        )
                        pieces_count = max(1, int(total_qty or 1))

                for subsection in pg.subsection_ids.sorted(
                    key=lambda s: (s.sequence, s.id)
                ):
                    seq_counter[0] += 10
                    sub_seq = seq_counter[0]
                    label_tpl = subsection.position_label_template or "Pos {n}"

                    for tl in subsection.line_ids.sorted(
                        key=lambda l: (l.sequence, l.id)
                    ):
                        # v19.0.38.185.0 : nb de positions PAR LIGNE (override
                        # ligne ou fallback sous-tableau).
                        count = tl._effective_position_count()
                        # v3.23-q45 : boucle sur les pièces (1 par défaut,
                        # bom_qty si "Contrôle par pièce")
                        for piece_idx in range(1, pieces_count + 1):
                            sub_seq += 1
                            line_vals = {
                                "session_id": session.id,
                                "template_line_id": tl.id,
                                "sequence": sub_seq,
                                "name": tl.name,
                                "input_type": tl.input_type or subsection.input_type,
                                "unit": tl.unit,
                                # v3.24-t (2026-05-15) : snapshot required_min
                                # depuis le template (drop required Boolean).
                                "required_min": tl.required_min or 0,
                                "piece_index": piece_idx,
                            }
                            if pg.product_id:
                                line_vals["product_id"] = pg.product_id.id
                            if pg.rectif_control_type_id:
                                line_vals["rectif_control_type_id"] = pg.rectif_control_type_id.id
                            if matched_bl:
                                line_vals["bom_line_id"] = matched_bl.id
                            line = Line.create(line_vals)
                            for pos in range(1, count + 1):
                                try:
                                    label = label_tpl.format(n=pos)
                                except (KeyError, IndexError):
                                    label = f"Pos {pos}"
                                Measure.create({
                                    "line_id": line.id,
                                    "position": pos,
                                    "position_label": label,
                                    "snapshot_tolerance_keep_min": tl.tolerance_keep_min,
                                    "snapshot_tolerance_keep_max": tl.tolerance_keep_max,
                                    "snapshot_tolerance_repair_min": tl.tolerance_repair_min,
                                    "snapshot_tolerance_repair_max": tl.tolerance_repair_max,
                                    "snapshot_tolerance_nominal": tl.tolerance_nominal,
                                    "snapshot_tolerance_unit": tl.tolerance_unit or tl.unit or "",
                                })

        root_sections = self.section_ids.filtered(
            lambda s: not s.parent_id
        ).sorted(key=lambda s: (s.sequence, s.id))
        for section in root_sections:
            render_section(section, depth=1)

        # v19.0.29.0.32 (2026-05-19) — Catchall GLOBAL unique.
        # Décision Augustin : drop du catchall par section (qui dépendait de
        # section.source_bom_id). On revient à 1 catchall générique à la fin
        # = TOUTES les leaves cascade non couvertes par un PG explicite. Pour
        # un scope restreint à une sub-BOM, créer un autre template avec
        # bom_id pointant sur cette sub-BOM.
        if self.control_type_code == "valorisation" and motor_bom:
            # leaves cascade - produits déjà couverts par un PG explicite
            remaining_leaves = [
                (pid, bl) for pid, bl in bom_by_product.items()
                if pid not in covered_product_ids
                # v19.0.38.105.0 — exclut les sous-ensembles ASSEMBLÉS (Culasse
                # assemblée, Short bloc…) : démontés en feuilles, ils ne sont pas
                # sur le chariot → pas de verdict catch-all sur une pièce absente.
                and pid not in assembly_product_ids
            ]
            if remaining_leaves:
                # 1er PG is_catchall (s'il existe) pour reprendre son
                # rectif_control_type_id éventuel.
                catchall_pg = self.product_group_ids.filtered(
                    lambda p: p.is_catchall
                )[:1]
                # Header visuel "Autres pièces (catch-all)" — 1 seul à la fin.
                seq_counter[0] += 1
                Line.create({
                    "session_id": session.id,
                    "name": _("Autres pièces (catch-all)"),
                    "sequence": seq_counter[0],
                    "display_type": "line_section",
                    "required_min": 0,
                    "is_catchall": True,
                })
                for _pid, bom_line in remaining_leaves:
                    seq_counter[0] += 1
                    line_vals = {
                        "session_id": session.id,
                        "name": bom_line.product_id.display_name,
                        "sequence": seq_counter[0],
                        "input_type": "selection",
                        "required_min": 0,
                        "bom_line_id": bom_line.id,
                        "product_id": bom_line.product_id.id,
                        "is_catchall": True,
                        "verdict": "keep",
                    }
                    if catchall_pg and catchall_pg.rectif_control_type_id:
                        line_vals["rectif_control_type_id"] = (
                            catchall_pg.rectif_control_type_id.id
                        )
                    line = Line.create(line_vals)
                    Measure.create({
                        "line_id": line.id,
                        "position": 1,
                        "position_label": "Verdict",
                    })

    # ──────────────────────────────────────────────────────────────────
    # Helpers matching (utilises par mrp.workorder.button_start v3.22.29
    # et repair.order.write état=under_repair v3.22.29)
    # ──────────────────────────────────────────────────────────────────
    def _find_matching_collisions(self):
        self.ensure_one()
        # v3.24-l (2026-05-15) : matching par product_id (variant résolu
        # depuis product_tmpl_id + product_attribute_value_ids). Deux
        # templates de même control_type_id ciblant le même product_id
        # sont en conflit.
        candidates = self.search([
            ("id", "!=", self.id),
            ("state", "=", "active"),
            ("control_type_id", "=", self.control_type_id.id),
            ("product_id", "=", self.product_id.id or False),
        ])
        return candidates

    @api.constrains("product_id", "control_type_id", "is_standard", "active")
    def _check_unique_variant_control_type(self):
        """v19.0.38.96.0 (Augustin) — Un seul modèle de contrôle (non standard,
        actif) par (VARIANTE produit × type de contrôle). Deux modèles concurrents
        sur la même variante rendent la résolution du contrôle AMBIGUË (mapping
        cassé : le runtime cherche un template actif par control_type + product/
        bom et n'a aucun moyen de trancher). On bloque donc dès la création /
        modification — pas seulement à l'activation. Les templates STANDARD
        (squelettes sans produit) et les ARCHIVÉS (active=False) sont hors scope.
        """
        for tpl in self:
            if tpl.is_standard or not tpl.product_id or not tpl.active:
                continue
            dup = self.search_count([
                ("id", "!=", tpl.id),
                ("is_standard", "=", False),
                ("active", "=", True),
                ("control_type_id", "=", tpl.control_type_id.id),
                ("product_id", "=", tpl.product_id.id),
            ])
            if dup:
                raise ValidationError(_(
                    "Il existe déjà un modèle de contrôle « %(type)s » pour la "
                    "variante « %(prod)s ». Un seul modèle par variante et par "
                    "type de contrôle est autorisé : deux modèles rendraient le "
                    "mapping du contrôle ambigu. Archivez ou modifiez l'existant "
                    "plutôt que d'en créer un second.",
                    type=tpl.control_type_id.name or tpl.control_type_code or "?",
                    prod=tpl.product_id.display_name,
                ))

    # v19.0.38.27.0 (drop mrp) — SUPPRIMÉ : _match_for_workorder /
    # _match_for_rectif_workorder / _create_session_for_workorder.
    # Sélection & création de session CQ basées sur mrp.workorder (inexistant
    # depuis le drop mrp) ; zéro appelant runtime (seuls des scripts jetables
    # rattrap_*.py les référençaient). La sélection de template vit désormais
    # dans engine_refurbish_operation._engine_open_valorisation_control
    # (search direct control_type_id + bom_id, fallback universel bom_id=False).
    # _create_session_lines_for_rectif_workorder (conservé ci-dessous) reste
    # utilisé par le CQ vilo « 1ère partie » (engine_control_session
    # _engine_maybe_create_vilo_first_part_session) — feature en sommeil tant
    # que le déclencheur mrp.workorder n'est pas recâblé, à traiter à part.

    def _create_session_lines_for_rectif_workorder(self, session, workorder,
                                                    primary_lot=None):
        """v19.0.35.0.14 (Augustin 2026-05-27) — Refonte : copie la structure
        complète du template (sections + product_groups + subsections +
        template_lines + measures). Permet à l'opérateur de voir TOUS les
        contrôles attendus dans le widget session_structure, indépendamment
        du nombre de lots à rectifier.

        Avant v35.0.14 : 1 ligne par lot dans repair_lot_ids (= 1 seule
        ligne pour la rectif Bloc sur 1 bloc). Conséquence : la session
        n'affichait qu'une ligne dans la première subsection trouvée, et
        toutes les autres sections apparaissaient "Section vide pour le
        moment". Or le template Bloc déclare 30+ contrôles répartis sur
        Métrologie Cylindres/Pistons + Plan de joint + Marques/rayures +
        Propreté chambre d'eau + etc.

        Nouvelle logique : itère sections → product_groups → subsections
        → template_lines (cascade complète) SANS matching BOM (rectif = on
        contrôle 1 pièce nue, pas un assemblage moteur). Lie chaque ligne
        au 1er lot du repair_lot_ids (= la pièce rectifiée principale).
        """
        self.ensure_one()
        Line = self.env["engine.control.line"]
        Measure = self.env["engine.control.measure"]

        # v19.0.36.89.0 — primary_lot optionnel : le CQ vilebrequin « 1ère
        # partie » ouvert dès la valorisation (cf engine_control_session.
        # _engine_maybe_open_vilo_control_first_part) n'a pas de WO Rectif
        # (créé plus tard au Go) → le caller passe explicitement le lot vilo.
        primary_lot = primary_lot or workorder.repair_lot_ids[:1]
        primary_product = primary_lot.product_id if primary_lot else False

        seq_counter = [0]

        def render_section(section, depth=1):
            seq_counter[0] += 100
            header_name = section.name
            if depth > 1:
                header_name = ("→ " * (depth - 1)) + section.name
            Line.create({
                "session_id": session.id,
                "name": header_name,
                "sequence": seq_counter[0],
                "display_type": "line_section",
                "required_min": 0,
            })
            children = section.child_ids.sorted(key=lambda s: (s.sequence, s.id))
            if children:
                for child in children:
                    render_section(child, depth=depth + 1)
                return
            # Leaf section : product_groups → subsections → template_lines.
            # Pas de matching BOM (rectif = pièce nue, pas cascade moteur).
            for pg in section.product_group_ids.sorted(
                key=lambda p: (p.sequence, p.id)
            ):
                if pg.is_catchall:
                    continue
                seq_counter[0] += 50
                Line.create({
                    "session_id": session.id,
                    "name": pg.name,
                    "sequence": seq_counter[0],
                    "display_type": "line_subsection",
                    "required_min": 0,
                })
                pg_product_id = pg.product_id.id if pg.product_id else (
                    primary_product.id if primary_product else False
                )
                pg_rectif_ct_id = (
                    pg.rectif_control_type_id.id
                    if pg.rectif_control_type_id else False
                )
                for subsection in pg.subsection_ids.sorted(
                    key=lambda s: (s.sequence, s.id)
                ):
                    seq_counter[0] += 10
                    sub_seq = seq_counter[0]
                    label_tpl = subsection.position_label_template or "Pos {n}"
                    for tl in subsection.line_ids.sorted(
                        key=lambda l: (l.sequence, l.id)
                    ):
                        # v19.0.38.185.0 : nb de positions PAR LIGNE.
                        count = tl._effective_position_count()
                        sub_seq += 1
                        line_vals = {
                            "session_id": session.id,
                            "template_line_id": tl.id,
                            "sequence": sub_seq,
                            "name": tl.name,
                            "input_type": tl.input_type or subsection.input_type,
                            "unit": tl.unit,
                            "required_min": tl.required_min or 0,
                            "lot_id": primary_lot.id if primary_lot else False,
                        }
                        if pg_product_id:
                            line_vals["product_id"] = pg_product_id
                        if pg_rectif_ct_id:
                            line_vals["rectif_control_type_id"] = pg_rectif_ct_id
                        line = Line.create(line_vals)
                        for pos in range(1, count + 1):
                            try:
                                label = label_tpl.format(n=pos)
                            except (KeyError, IndexError):
                                label = f"Pos {pos}"
                            Measure.create({
                                "line_id": line.id,
                                "position": pos,
                                "position_label": label,
                                "snapshot_tolerance_keep_min": tl.tolerance_keep_min,
                                "snapshot_tolerance_keep_max": tl.tolerance_keep_max,
                                "snapshot_tolerance_repair_min": tl.tolerance_repair_min,
                                "snapshot_tolerance_repair_max": tl.tolerance_repair_max,
                                "snapshot_tolerance_nominal": tl.tolerance_nominal,
                                "snapshot_tolerance_unit": (
                                    tl.tolerance_unit or tl.unit or ""
                                ),
                            })

        root_sections = self.section_ids.filtered(
            lambda s: not s.parent_id,
        ).sorted(key=lambda s: (s.sequence, s.id))
        for section in root_sections:
            render_section(section)

    # v3.23-t (2026-05-14) : DROP _create_session_for_repair_order (legacy
    # remplacé par _create_session_for_workorder qui prend désormais aussi
    # les WO Rectif via is_rectif_workorder=True).
    # v19.0.31.0.0 (2026-05-21) : DROP _create_session_for_rectif_operation
    # — logique fusionnée dans _create_session_for_workorder + helper
    # _create_session_lines_for_rectif_workorder. Cf plan
    # serene-forging-metcalfe.md Phase B.3.

    # ──────────────────────────────────────────────────────────────────
    # v3.23-q10 : undo suppression — dump/restore JSON d'une sous-arbre
    # ──────────────────────────────────────────────────────────────────
    def dump_subtree(self, model, record_id):
        """Retourne un dict JSON-serializable représentant la sous-arbre
        d'un record (section / product_group / subsection / line) avec
        ses descendants. Utilisé pour snapshot avant suppression côté UI.
        """
        self.ensure_one()
        if model == "engine.control.template.section":
            sec = self.env[model].browse(record_id)
            return {
                "model": model,
                "name": sec.name,
                "sequence": sec.sequence,
                "parent_id": sec.parent_id.id if sec.parent_id else False,
                "children": [
                    self.dump_subtree(model, c.id) for c in sec.child_ids
                ],
                "product_groups": [
                    self.dump_subtree("engine.control.template.product_group", pg.id)
                    for pg in sec.product_group_ids
                ],
            }
        if model == "engine.control.template.product_group":
            pg = self.env[model].browse(record_id)
            return {
                "model": model,
                "name": pg.name,
                "sequence": pg.sequence,
                "product_id": pg.product_id.id if pg.product_id else False,
                "rectif_control_type_id": pg.rectif_control_type_id.id if pg.rectif_control_type_id else False,
                "is_catchall": pg.is_catchall,
                "positions_are_separate_parts": pg.positions_are_separate_parts,  # v3.23-q37
                # v19.0.31.0.58 : compact_pieces_on_single_row DROPÉ.
                "subsections": [
                    self.dump_subtree("engine.control.template.subsection", s.id)
                    for s in pg.subsection_ids
                ],
            }
        if model == "engine.control.template.subsection":
            sub = self.env[model].browse(record_id)
            return {
                "model": model,
                "name": sub.name,
                "sequence": sub.sequence,
                "input_type": sub.input_type,
                "positions_mode": sub.positions_mode,
                "positions_count_fixed": sub.positions_count_fixed,
                "position_label_template": sub.position_label_template,
                "lines": [
                    self.dump_subtree("engine.control.template.line", l.id)
                    for l in sub.line_ids
                ],
            }
        if model == "engine.control.template.line":
            line = self.env[model].browse(record_id)
            return {
                "model": model,
                "name": line.name,
                "sequence": line.sequence,
                "input_type": line.input_type,  # v3.23-q23
                "product_id": line.product_id.id if line.product_id else False,
                "unit": line.unit,
                # v3.24-t : dump required_min (Integer) au lieu de required (bool).
                "required_min": line.required_min or 0,
                # v19.0.38.185.0 : override de positions PAR LIGNE.
                "positions_count": line.positions_count or 0,
                "tolerance_keep_min": line.tolerance_keep_min,
                "tolerance_keep_max": line.tolerance_keep_max,
                "tolerance_repair_min": line.tolerance_repair_min,
                "tolerance_repair_max": line.tolerance_repair_max,
                "tolerance_nominal": line.tolerance_nominal,
                "tolerance_unit": line.tolerance_unit,
                "options": [
                    {"name": opt.name, "verdict_mapping": opt.verdict_mapping,
                     "sequence": opt.sequence}
                    for opt in line.option_ids
                ],
            }
        return None

    def restore_subtree(self, payload, parent_id=None):
        """Recrée une sous-arbre à partir d'un payload dump_subtree.
        parent_id sert à attacher le record racine au bon parent
        (selon le model).
        """
        self.ensure_one()
        model = payload.get("model")
        if not model:
            return None
        if model == "engine.control.template.section":
            sec = self.env[model].create({
                "template_id": self.id,
                "name": payload["name"],
                "sequence": payload["sequence"],
                "parent_id": parent_id or payload.get("parent_id") or False,
            })
            for child_payload in payload.get("children", []):
                self.restore_subtree(child_payload, parent_id=sec.id)
            for pg_payload in payload.get("product_groups", []):
                self.restore_subtree(pg_payload, parent_id=sec.id)
            return sec.id
        if model == "engine.control.template.product_group":
            pg_vals = {
                "section_id": parent_id,
                "name": payload["name"],
                "sequence": payload["sequence"],
                "is_catchall": payload.get("is_catchall", False),
                "positions_are_separate_parts": payload.get(  # v3.23-q37
                    "positions_are_separate_parts", False,
                ),
                # v19.0.31.0.58 : compact_pieces_on_single_row DROPÉ —
                # on ignore le field s'il est présent dans un payload legacy.
            }
            if payload.get("product_id"):
                pg_vals["product_id"] = payload["product_id"]
            if payload.get("rectif_control_type_id"):
                pg_vals["rectif_control_type_id"] = payload["rectif_control_type_id"]
            pg = self.env[model].create(pg_vals)
            for sub_payload in payload.get("subsections", []):
                self.restore_subtree(sub_payload, parent_id=pg.id)
            return pg.id
        if model == "engine.control.template.subsection":
            sub = self.env[model].create({
                "product_group_id": parent_id,
                "name": payload["name"],
                "sequence": payload["sequence"],
                "input_type": payload["input_type"],
                "positions_mode": payload.get("positions_mode", "single"),
                "positions_count_fixed": payload.get("positions_count_fixed", 1),
                "position_label_template": payload.get(
                    "position_label_template", "Pos {n}"
                ),
            })
            for line_payload in payload.get("lines", []):
                self.restore_subtree(line_payload, parent_id=sub.id)
            return sub.id
        if model == "engine.control.template.line":
            line_vals = {
                "subsection_id": parent_id,
                "name": payload["name"],
                "sequence": payload["sequence"],
                "input_type": payload.get("input_type", "measure"),  # v3.23-q23
                # v3.24-t : restore required_min (Integer). Back-compat : si
                # le payload est ancien et porte encore `required` Boolean,
                # on convertit (True → 1 par défaut, False → 0).
                "required_min": (
                    payload.get("required_min")
                    if payload.get("required_min") is not None
                    else (1 if payload.get("required") else 0)
                ),
            }
            for field in ("product_id", "unit", "tolerance_keep_min",
                          "tolerance_keep_max", "tolerance_repair_min",
                          "tolerance_repair_max", "tolerance_nominal",
                          "tolerance_unit",
                          # v19.0.38.185.0 : restore override positions ligne
                          # (truthy => >=1, sinon défaut 0 = hérite).
                          "positions_count"):
                if payload.get(field):
                    line_vals[field] = payload[field]
            line = self.env[model].create(line_vals)
            Option = self.env["engine.control.template.option"]
            payload_options = payload.get("options", [])
            # v19.0.38.102.0 — l'override create de la ligne crée déjà les 3
            # options standard pour input_type='selection'. Si le payload porte
            # ses propres options, on repart de zéro (sinon doublon : auto-3 +
            # payload-N). Si le payload n'en porte pas, on garde l'auto-3.
            if payload_options and line.option_ids:
                line.option_ids.unlink()
            for opt in payload_options:
                Option.create({
                    "line_id": line.id,
                    "name": opt["name"],
                    "verdict_mapping": opt["verdict_mapping"],
                    "sequence": opt.get("sequence", 10),
                })
            return line.id
        return None


def _check_template_writable(records, action_label):
    """v3.23-p : helper — refuse modif d'un sous-record si template actif/archivé."""
    for rec in records:
        tpl = rec.template_id if hasattr(rec, "template_id") else False
        if tpl and tpl.state in ("active", "archived"):
            raise UserError(_(
                "Modèle '%(tpl)s' en état '%(state)s' : "
                "%(action)s impossible. Repasser en brouillon pour modifier.",
                tpl=tpl.display_name, state=tpl.state, action=action_label,
            ))


class EngineControlTemplateSection(models.Model):
    """Section (= tableau) — niveau 1 sous le template.

    v3.23-n (2026-05-13) : hiérarchie récursive via parent_id self. Une section
    peut être "parente" (groupe sans subsections directes, ex: CULASSE pour
    V6 avec 2 culasses B1/B2) ou "feuille" (porte les subsections, ex: CULASSE B1).

    Ex : "CULASSE", "BLOC EMBIELLE", "VILEBREQUIN", "CONTRÔLE QUALITE".
    """

    _name = "engine.control.template.section"
    _description = "Engine Control — Template Section"
    _parent_name = "parent_id"
    _parent_store = True
    _order = "template_id, sequence, id"

    template_id = fields.Many2one(
        "engine.control.template",
        required=True,
        ondelete="cascade",
        index=True,
    )
    company_id = fields.Many2one(
        "res.company",
        related="template_id.company_id",
        store=True,
        index=True,
    )
    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    parent_id = fields.Many2one(
        "engine.control.template.section",
        string="Section parente",
        ondelete="cascade",
        index=True,
        domain="[('template_id', '=', template_id), ('id', '!=', id)]",
        help="Imbrique cette section sous une section parente "
             "(ex. CULASSE > CULASSE B1 / B2). Vide = section racine.",
    )
    parent_path = fields.Char(index=True)
    child_ids = fields.One2many(
        "engine.control.template.section",
        "parent_id",
        string="Sections filles",
        copy=True,
    )
    level = fields.Integer(
        compute="_compute_level",
        store=True,
        help="Profondeur dans la hiérarchie (1 = racine, 2 = niveau 2, etc.)",
    )
    is_leaf = fields.Boolean(
        compute="_compute_level",
        store=True,
        help="True si pas de children — porte directement les subsections.",
    )

    @api.depends("parent_id", "parent_id.level", "child_ids")
    def _compute_level(self):
        for sec in self:
            sec.level = (sec.parent_id.level + 1) if sec.parent_id else 1
            sec.is_leaf = not sec.child_ids

    product_group_ids = fields.One2many(
        "engine.control.template.product_group",
        "section_id",
        string="Groupes produit",
        copy=True,
    )
    # v3.23-p : subsection_ids reste accessible en O2M via section_id related
    # store sur subsection (backward compat widget JS).
    subsection_ids = fields.One2many(
        "engine.control.template.subsection",
        "section_id",
        string="Sous-tableaux (toutes hiérarchies)",
    )

    # v29.0.4 (2026-05-19) — Lien direct avec la cascade phantom BOM.
    # Permet de restreindre le picker bom_line des PGs au scope de cette
    # section et de générer un catch-all par section.
    source_bom_id = fields.Many2one(
        "engine.bom",
        string="BOM source (cascade phantom)",
        ondelete="set null",
        help="Sub-BOM dont cette section reflète le contenu : restreint le "
             "picker de ligne BOM des groupes enfants. Vide = section libre.",
    )
    source_bom_line_id = fields.Many2one(
        "engine.bom.line",
        string="Bom line parente (cascade)",
        ondelete="set null",
        help="Ligne BOM parente pointant vers cette section. Sert au suivi "
             "de la cascade lors d'une resynchronisation.",
    )

    def write(self, vals):
        _check_template_writable(self, _("modification de section"))
        return super().write(vals)

    def unlink(self):
        _check_template_writable(self, _("suppression de section"))
        return super().unlink()

    # ──────────────────────────────────────────────────────────────────
    # v3.23-q : helpers UI plate — lookup-or-create PG + subsection puis
    # création de la ligne / des lignes. Permet à l'UI admin de masquer
    # la complexité 4 niveaux derrière des actions simples par section.
    # ──────────────────────────────────────────────────────────────────
    def add_simple_line(self, vals):
        """Ajoute une ligne single-position dans cette section.

        Lookup-or-create PG par product_id (ou is_catchall=False+product=False),
        puis subsection par (input_type, positions_mode='single'), puis crée
        la template.line. Pour input_type=selection, crée les 3 options
        par défaut keep/repair/replace.

        vals attendu :
            product_id (int|False), name (str), input_type (str),
            rectif_control_type_id (int|False),
            tolerance_keep_min/max, tolerance_repair_min/max,
            tolerance_nominal, tolerance_unit, unit

        Retourne {'pg_id': X, 'subsection_id': Y, 'line_id': Z}.
        """
        self.ensure_one()
        PG = self.env["engine.control.template.product_group"]
        Sub = self.env["engine.control.template.subsection"]
        Line = self.env["engine.control.template.line"]
        Option = self.env["engine.control.template.option"]

        product_id = vals.get("product_id") or False
        input_type = vals["input_type"]
        # v3.24-n (2026-05-15) : rename rectif_operation_id → rectif_control_type_id.
        # Backward compat de la signature wizard : on accepte les deux noms,
        # priorité au nouveau.
        rectif_ct_id = (
            vals.get("rectif_control_type_id")
            or vals.get("rectif_operation_id")
            or False
        )

        # 1. Lookup PG par produit.
        # v3.23-r : fusion automatique cross-section quand product_id est posé.
        # Un même produit BOM ne peut avoir qu'un seul PG dans tout le template
        # (les contrôles hétérogènes pour la même pièce sont des subsections du
        # même PG, pas des PGs séparés). Si product_id=False, on garde le scope
        # section pour éviter de fusionner tous les PGs sans produit.
        if product_id:
            pg_domain = [
                ("template_id", "=", self.template_id.id),
                ("is_catchall", "=", False),
                ("product_id", "=", product_id),
            ]
        else:
            pg_domain = [
                ("section_id", "=", self.id),
                ("is_catchall", "=", False),
                ("product_id", "=", False),
            ]
        pg = PG.search(pg_domain, limit=1)
        if not pg:
            # Nom PG par défaut : nom produit ou nom de la ligne
            pg_name = (
                self.env["product.product"].browse(product_id).display_name
                if product_id else vals.get("name", "Nouveau groupe")
            )
            last_seq = max(
                (p.sequence for p in self.product_group_ids), default=0
            )
            pg = PG.create({
                "section_id": self.id,
                "name": pg_name,
                "sequence": last_seq + 10,
                "product_id": product_id,
                "rectif_control_type_id": rectif_ct_id,
            })

        # 2. Lookup subsection par (input_type, positions_mode=single)
        sub_domain = [
            ("product_group_id", "=", pg.id),
            ("input_type", "=", input_type),
            ("positions_mode", "=", "single"),
        ]
        sub = Sub.search(sub_domain, limit=1)
        if not sub:
            last_seq = max(
                (s.sequence for s in pg.subsection_ids), default=0
            )
            sub = Sub.create({
                "product_group_id": pg.id,
                "name": dict(Sub._fields["input_type"].selection).get(
                    input_type, input_type
                ),
                "input_type": input_type,
                "positions_mode": "single",
                "sequence": last_seq + 10,
            })

        # 3. Crée la ligne
        last_seq = max((l.sequence for l in sub.line_ids), default=0)
        line_vals = {
            "subsection_id": sub.id,
            "name": vals["name"],
            "input_type": input_type,
            "sequence": last_seq + 10,
        }
        # v3.24-t : required_min Integer (drop required Boolean). Back-compat :
        # si le payload porte encore required (bool) on convertit en 0/1.
        if vals.get("required_min") is not None:
            line_vals["required_min"] = int(vals["required_min"] or 0)
        elif "required" in vals:
            line_vals["required_min"] = 1 if vals.get("required") else 0
        if product_id:
            line_vals["product_id"] = product_id
        if vals.get("unit"):
            line_vals["unit"] = vals["unit"]
        for tf in ("tolerance_keep_min", "tolerance_keep_max",
                   "tolerance_repair_min", "tolerance_repair_max",
                   "tolerance_nominal", "tolerance_unit"):
            if vals.get(tf) is not None:
                line_vals[tf] = vals[tf]
        line = Line.create(line_vals)

        # 4. Options auto pour selection : RIEN ici — l'override create de
        # engine.control.template.line crée déjà les 3 options standard
        # (Conforme/À réparer/À remplacer) pour input_type='selection'. Recréer
        # ici les dupliquait (→ 6 pills par ligne). v19.0.38.102.0.

        return {"pg_id": pg.id, "subsection_id": sub.id, "line_id": line.id}

    def add_multipos_block(self, vals):
        """Ajoute un bloc métrologie multi-positions dans cette section.

        Crée un PG dédié (séparé des PGs single-position pour clarté UI)
        + 1 subsection positions_mode=fixed. Pas de ligne créée, l'admin
        ajoutera ensuite les cotes mesure via add_line_to_subsection.

        vals attendu :
            name (str), positions_count (int), position_label_template (str),
            product_id (int|False), rectif_control_type_id (int|False)

        v3.24-n (2026-05-15) : rectif_operation_id → rectif_control_type_id
        (catalogue Flat dropé). Backward compat sur les anciens noms.

        Retourne {'pg_id': X, 'subsection_id': Y}.
        """
        self.ensure_one()
        PG = self.env["engine.control.template.product_group"]
        Sub = self.env["engine.control.template.subsection"]
        last_seq_pg = max(
            (p.sequence for p in self.product_group_ids), default=0
        )
        pg = PG.create({
            "section_id": self.id,
            "name": vals["name"],
            "sequence": last_seq_pg + 10,
            "product_id": vals.get("product_id") or False,
            "rectif_control_type_id": (
                vals.get("rectif_control_type_id")
                or vals.get("rectif_operation_id")
                or False
            ),
        })
        sub = Sub.create({
            "product_group_id": pg.id,
            "name": vals["name"],
            "input_type": "measure",
            "positions_mode": "fixed",
            "positions_count_fixed": vals.get("positions_count") or 1,
            "position_label_template": vals.get(
                "position_label_template", "Pos {n}"
            ),
            "sequence": 10,
        })
        return {"pg_id": pg.id, "subsection_id": sub.id}

    def reorder_sections(self, parent_id, ordered_ids):
        """v3.23-q20 : réordonne les sections d'un même parent par sequence.

        parent_id : False/None pour les sections racines, ou id de la section
        parente sinon. Toutes les sections du tableau ordered_ids doivent
        partager ce parent — sinon UserError (drag cross-parent interdit).
        """
        if not ordered_ids:
            return {"ok": True}
        recs = self.browse(ordered_ids).exists()
        if len(recs) != len(ordered_ids):
            raise UserError(_("Une ou plusieurs sections n'existent plus."))
        for s in recs:
            current_parent = s.parent_id.id or False
            target_parent = parent_id or False
            if current_parent != target_parent:
                raise UserError(_(
                    "Drag cross-parent interdit : la section '%(name)s' "
                    "n'appartient pas au même parent.", name=s.name,
                ))
        for idx, sid in enumerate(ordered_ids):
            self.browse(sid).sequence = (idx + 1) * 10
        return {"ok": True}


class EngineControlTemplateProductGroup(models.Model):
    """Groupe produit — niveau 3 sous la section (v3.23-p).

    Un product_group cible UN produit BOM dans la section et porte le
    verdict consolidé (pire-cas des verdicts des subsections enfants).
    Ex sous "CULASSE B1" : "Culasse B1" (le produit), "Électrovanne",
    "Variocam B1" — chacun avec ses propres subsections de saisie
    hétérogènes (visuel + mesure + GO/NO-GO).

    Le rectif_operation_id (remonté depuis subsection en v3.23-p) est porté
    ici car la SO line agrégée est créée par produit, pas par subsection.
    """

    _name = "engine.control.template.product_group"
    _description = "Engine Control — Template Product Group"
    _order = "section_id, sequence, id"

    section_id = fields.Many2one(
        "engine.control.template.section",
        required=True,
        ondelete="cascade",
        index=True,
    )
    template_id = fields.Many2one(
        "engine.control.template",
        compute="_compute_template_id",
        store=True,
        index=True,
    )
    company_id = fields.Many2one(
        "res.company",
        related="section_id.company_id",
        store=True,
        index=True,
    )

    @api.depends("section_id", "section_id.template_id")
    def _compute_template_id(self):
        for pg in self:
            pg.template_id = pg.section_id.template_id

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)

    # v28.0.27 (2026-05-19) — Le PG cible désormais une bom_line SPÉCIFIQUE
    # de la cascade phantom (au lieu d'un product.product libre). Source de
    # vérité = la bom_line, qui porte naturellement le contexte (sa
    # bom_id parente indique l'ancêtre rectif ; même produit shared B1/B2
    # = 2 bom_lines distinctes donc 2 PGs possibles). Le picker UI est
    # restreint à parent.bom_line_ids_available pour empêcher de cibler
    # une bom_line qui ne ferait pas partie de la cascade phantom.
    bom_line_id = fields.Many2one(
        "engine.bom.line",
        string="Bom line ciblée",
        ondelete="set null",
        help="Ligne BOM contrôlée par ce groupe. Clé de matching avec les "
             "pièces du chariot ; distingue deux exemplaires du même produit "
             "selon leur sous-ensemble (ex. soupape sous Culasse B1 ≠ B2).",
    )
    product_id = fields.Many2one(
        "product.product",
        string="Produit BOM ciblé",
        compute="_compute_product_id_from_bom_line",
        inverse="_inverse_product_id",
        store=True,
        help="Produit contrôlé par ce groupe (déduit de la ligne BOM). Son "
             "verdict consolidé (pire cas des sous-tableaux) pilote la "
             "décision stock et la ligne de devis rectif. Vide = contrôle "
             "global sans impact stock.",
    )

    @api.depends("bom_line_id", "bom_line_id.product_id")
    def _compute_product_id_from_bom_line(self):
        for pg in self:
            if pg.bom_line_id:
                pg.product_id = pg.bom_line_id.product_id
            # else : on laisse la valeur stockée (legacy / catchall sans bom_line)

    def _inverse_product_id(self):
        # Permet l'écriture directe de product_id (rétrocompat / catchall
        # sans bom_line). Si bom_line_id est posée, le compute reprend la
        # main au prochain recalcul.
        return
    # v3.24-n (2026-05-15) : rename rectif_operation_id (M2o
    # engine.workorder.operation dropé) → rectif_control_type_id (M2o
    # engine.control.type). Le service de facturation est désormais lu sur
    # engine.control.type.repair_service_product_id (cf v3.24-m).
    rectif_control_type_id = fields.Many2one(
        "engine.control.type",
        string="Type rectif déclenché (verdict=repair)",
        domain="[('code', 'in', ['rectif_bloc', 'rectif_culasse', 'rectif_vilebrequin'])]",
        help="Au verdict repair/replace, ajoute au devis le service de "
             "rectif de ce type de contrôle. Vide = aucune facturation rectif "
             "pour ce groupe.",
    )
    is_catchall = fields.Boolean(
        default=False,
        help="Groupe fourre-tout (1 max par section) qui récupère "
             "automatiquement les pièces BOM non couvertes par les autres "
             "groupes, pour qu'aucune pièce ne passe sans verdict.",
    )
    # v3.23-q37 : distinguer 2 cas de figure multi-positions :
    # - False (default) : N positions = N mesures sur LA MÊME pièce
    #   (ex: 3 cylindres internes à 1 culasse). Verdict consolidé global.
    # - True : N positions = N pièces SÉPARÉES (ex: 6 pistons, 8 cylindres
    #   en V8). Verdict calculé par position, chaque pièce a son propre
    #   keep/repair/replace.
    positions_are_separate_parts = fields.Boolean(
        string="Pièces séparées",
        default=False,
        help="Coché : chaque position est une pièce distincte avec son "
             "propre verdict (ex. 6 pistons). Décoché : toutes les positions "
             "appartiennent à une même pièce, verdict consolidé.",
    )
    # v19.0.31.0.58 : DROP du field compact_pieces_on_single_row (et de son
    # toggle UI). Le mode compact (1 ligne par critère avec N pièces côte à
    # côte) est désormais le seul rendu pour les PG "Contrôle par pièce".
    # Verdict consolidé par pièce (P1..PN) côté UI session.
    # Migration : migrations/19.0.31.0.58/pre-migrate.py DROP COLUMN.

    subsection_ids = fields.One2many(
        "engine.control.template.subsection",
        "product_group_id",
        string="Sous-tableaux de saisie",
        copy=True,
    )
    line_count = fields.Integer(compute="_compute_line_count")

    @api.depends("subsection_ids", "subsection_ids.line_ids")
    def _compute_line_count(self):
        for pg in self:
            pg.line_count = sum(len(s.line_ids) for s in pg.subsection_ids)

    @api.constrains("is_catchall", "section_id")
    def _check_catchall_unique_per_section(self):
        """v29.0.4 — Max 1 product_group is_catchall par SECTION.

        Avant : 1 par template. Désormais 1 par section pour permettre un
        catch-all distinct par sub-BOM (ex : pièces Culasse B1 non couvertes
        tombent dans catch-all Culasse B1, séparé de Culasse B2).
        """
        for pg in self:
            if not pg.is_catchall:
                continue
            if not pg.section_id:
                continue
            siblings = self.search([
                ("section_id", "=", pg.section_id.id),
                ("is_catchall", "=", True),
                ("id", "!=", pg.id),
            ])
            if siblings:
                raise ValidationError(_(
                    "La section '%(sec)s' a déjà un groupe catch-all. "
                    "Un seul max par section.",
                    sec=pg.section_id.name,
                ))

    @api.constrains("bom_line_id", "product_id", "section_id", "is_catchall")
    def _check_pg_uniqueness_per_template(self):
        """v28.0.27 (2026-05-19) — unicité étendue.

        Règles :
        - Si bom_line_id renseigné : un même `(template_id, bom_line_id)`
          ne peut exister qu'UNE fois (logique BOM-cascade). On peut donc
          avoir 2 PGs avec même product_id si bom_line_id distincts
          (Soupape ADM B1 vs Soupape ADM B2).
        - Si bom_line_id vide mais product_id renseigné (legacy / configs
          sans bom_line) : ancien comportement, 1 PG par
          `(template_id, product_id)`.
        """
        candidates = self.filtered(
            lambda p: not p.is_catchall and p.template_id
        )
        if not candidates:
            return
        # Cas 1 : avec bom_line_id
        with_bom_line = candidates.filtered("bom_line_id")
        if with_bom_line:
            domain = [
                ("is_catchall", "=", False),
                ("template_id", "in", with_bom_line.template_id.ids),
                ("bom_line_id", "in", with_bom_line.bom_line_id.ids),
            ]
            all_pgs = self.with_context(active_test=False).search(domain)
            by_key = {}
            for pg in all_pgs:
                by_key.setdefault(
                    (pg.template_id.id, pg.bom_line_id.id), [],
                ).append(pg)
            for pg in with_bom_line:
                siblings = [
                    p for p in by_key.get(
                        (pg.template_id.id, pg.bom_line_id.id), [],
                    )
                    if p.id != pg.id
                ]
                if siblings:
                    other = siblings[0]
                    raise ValidationError(_(
                        "La bom_line '%(bl)s' (produit '%(prod)s') a déjà "
                        "un groupe '%(other)s' dans la section '%(sec)s' "
                        "de ce template. Un même couple "
                        "(template, bom_line) ne peut avoir qu'un seul "
                        "groupe.",
                        bl=pg.bom_line_id.display_name,
                        prod=pg.product_id.display_name,
                        other=other.name,
                        sec=other.section_id.name,
                    ))
        # Cas 2 : sans bom_line_id, fallback legacy sur product_id
        without_bom_line = candidates.filtered(
            lambda p: not p.bom_line_id and p.product_id
        )
        if without_bom_line:
            domain = [
                ("is_catchall", "=", False),
                ("template_id", "in", without_bom_line.template_id.ids),
                ("product_id", "in", without_bom_line.product_id.ids),
                ("bom_line_id", "=", False),
            ]
            all_pgs = self.with_context(active_test=False).search(domain)
            by_key = {}
            for pg in all_pgs:
                by_key.setdefault(
                    (pg.template_id.id, pg.product_id.id), [],
                ).append(pg)
            for pg in without_bom_line:
                siblings = [
                    p for p in by_key.get(
                        (pg.template_id.id, pg.product_id.id), [],
                    )
                    if p.id != pg.id
                ]
                if siblings:
                    other = siblings[0]
                    raise ValidationError(_(
                        "Le produit '%(prod)s' a déjà un groupe '%(other)s' "
                        "dans la section '%(sec)s' de ce template (sans "
                        "bom_line_id). Renseignez bom_line_id pour autoriser "
                        "plusieurs PGs sur le même produit (cas pièces "
                        "shared B1/B2).",
                        prod=pg.product_id.display_name,
                        other=other.name,
                        sec=other.section_id.name,
                    ))

    def merge_into(self, target_pg_id):
        """v3.23-r : fusionne self dans le PG cible (déplace les subsections
        puis supprime self). Utilisé par l'UI quand l'admin résout un doublon
        produit ou pour consolider deux PGs séparés (ex: ADM B1 + ADM B2).
        """
        self.ensure_one()
        target = self.browse(target_pg_id)
        if not target.exists():
            raise UserError(_("Le groupe produit cible n'existe plus."))
        if target.id == self.id:
            raise UserError(_("Impossible de fusionner un groupe avec lui-même."))
        if target.template_id != self.template_id:
            raise UserError(_(
                "Fusion interdite : les deux groupes doivent appartenir au "
                "même template."
            ))
        # Décale les sequences des subsections déplacées pour qu'elles s'ajoutent
        # à la fin de la cible sans collision.
        last_seq = max(
            (s.sequence for s in target.subsection_ids), default=0
        )
        for idx, sub in enumerate(self.subsection_ids.sorted("sequence"), start=1):
            sub.write({
                "product_group_id": target.id,
                "sequence": last_seq + idx * 10,
            })
        self.unlink()
        return {"target_pg_id": target.id}

    def write(self, vals):
        _check_template_writable(self, _("modification de groupe produit"))
        return super().write(vals)

    def unlink(self):
        _check_template_writable(self, _("suppression de groupe produit"))
        return super().unlink()

    def reorder_pgs(self, section_id, ordered_ids):
        """v3.23-q20 : réordonne les product_groups d'une même section.

        Tous les PGs du tableau doivent appartenir à section_id — sinon
        UserError (drag cross-section interdit).
        """
        if not ordered_ids:
            return {"ok": True}
        recs = self.browse(ordered_ids).exists()
        if len(recs) != len(ordered_ids):
            raise UserError(_("Un ou plusieurs produits n'existent plus."))
        for pg in recs:
            if pg.section_id.id != section_id:
                raise UserError(_(
                    "Drag cross-section interdit : le produit '%(name)s' "
                    "n'appartient pas à la même section.",
                    name=pg.display_name or pg.name or "?",
                ))
        for idx, pid in enumerate(ordered_ids):
            self.browse(pid).sequence = (idx + 1) * 10
        return {"ok": True}

    def _get_bom_quantity(self):
        """v3.23-q38 : retourne la quantité du produit du PG dans la BOM du
        template (= entier, default 1 si pas en BOM ou pas de produit lié).

        v19.0.29.0.31 : adapté à la refonte BOM phantom v28.0.24 — si
        bom_line_id est renseigné sur le PG (= bom_line cible dans une sub-BOM),
        on prend la qty de CETTE bom_line. Sinon fallback explode cascade ou
        recherche directe ROOT (compat legacy FLAT).
        """
        self.ensure_one()
        # 1. Cas nominal post-phantom : bom_line_id pointe vers la bom_line
        # spécifique (peut être dans une sub-BOM phantom).
        if self.bom_line_id:
            return int(self.bom_line_id.product_qty) or 1
        # 2. Fallback ROOT direct (compat legacy FLAT)
        if not self.product_id or not self.template_id.bom_id:
            return 1
        bom_line = self.env["engine.bom.line"].search([
            ("bom_id", "=", self.template_id.bom_id.id),
            ("product_id", "=", self.product_id.id),
        ], limit=1)
        if bom_line:
            return int(bom_line.product_qty) or 1
        # 3. Fallback explode cascade phantom (somme cumulée des qty)
        bom = self.template_id.bom_id
        bom_product = bom.product_id or bom.product_tmpl_id.product_variant_id
        if not bom_product:
            return 1
        try:
            _boms, lines = bom.explode(bom_product, 1.0)
        except Exception:
            return 1
        total_qty = 0
        for line, vals in lines:
            if line.product_id.id == self.product_id.id:
                total_qty += vals.get("qty") or line.product_qty or 0
        return int(total_qty) or 1

    def set_separate_parts(self, value):
        """v3.23-q45 : toggle 'Contrôle par pièce'.

        Refonte sémantique : `positions_count_fixed` (= nb de mesures internes
        par pièce) est désormais DÉCOUPLÉ de "Contrôle par pièce". L'admin
        gère positions_count manuellement (via le champ "Pos N"), il
        représente la métrologie interne d'1 pièce (ex: 3 cyl internes
        d'1 culasse).

        "Contrôle par pièce" toggle = chaque pièce physique en BOM a sa
        propre engine.control.line (avec piece_index 1..N). Multiplication
        au niveau de la LIGNE, pas de la position. Side-effect : sync des
        sessions draft/in_progress/complete (création/suppression de lines
        dupliquées + leurs measures).
        """
        self.ensure_one()
        old_value = self.positions_are_separate_parts
        self.positions_are_separate_parts = bool(value)
        bom_qty = self._get_bom_quantity()
        target_pieces = bom_qty if value else 1

        # v19.0.29.0.30 : quand on coche "Contrôle par pièce", on force
        # positions_count_fixed=1 sur les subsections — 1 measure par pièce
        # physique (= 1 ligne dans le tableau session par serial/piece_index).
        # Évite le piège N lignes × N positions = N² mesures. L'admin peut
        # toujours bumper positions_count_fixed manuellement après coup s'il
        # veut N points de mesure par pièce (ex: 3 cyl par culasse).
        # v19.0.29.0.34 : on aligne aussi required_min des template_lines à 1
        # (cohérent avec positions=1) — sinon l'UI affiche "Requis Min N" alors
        # qu'il n'y a qu'1 measure possible.
        if value:
            for sub in self.subsection_ids:
                if sub.positions_count_fixed != 1:
                    sub.positions_count_fixed = 1
                for tl in sub.line_ids:
                    # v19.0.38.185.0 : "Contrôle par pièce" = 1 measure par
                    # pièce physique → on annule tout override de positions
                    # PAR LIGNE (retour à l'héritage = 1).
                    if tl.positions_count:
                        tl.positions_count = 0
                    if tl.required_min and tl.required_min > 1:
                        tl.required_min = 1

        # Sync sessions existantes (non figées)
        Line = self.env["engine.control.line"]
        Measure = self.env["engine.control.measure"]
        template_line_ids = self.subsection_ids.mapped("line_ids").ids
        if not template_line_ids:
            return {"ok": True, "pieces": target_pieces}
        # On va re-créer / dropper des session lines en fonction du nb cible
        # de pièces. Group par session.
        existing_lines = Line.search([
            ("template_line_id", "in", template_line_ids),
            ("session_id.state", "not in", ("validated", "cancelled")),
        ])
        by_session_tl = {}
        for sl in existing_lines:
            key = (sl.session_id.id, sl.template_line_id.id)
            by_session_tl.setdefault(key, []).append(sl)
        for (session_id, tl_id), lines in by_session_tl.items():
            tl = self.env["engine.control.template.line"].browse(tl_id)
            current = len(lines)
            if current == target_pieces:
                # Juste s'assurer que piece_index est bien posé 1..N
                lines_sorted = sorted(lines, key=lambda l: (l.piece_index, l.id))
                for idx, ln in enumerate(lines_sorted, start=1):
                    if ln.piece_index != idx:
                        ln.piece_index = idx
                continue
            if current < target_pieces:
                # Crée les lines manquantes (= clones de la 1ère ligne existante)
                if not lines:
                    continue  # rien à cloner
                tmpl = lines[0]
                sub = tl.subsection_id
                # v19.0.38.185.0 : nb de positions PAR LIGNE (override ligne).
                pos_count = tl._effective_position_count()
                label_tpl = sub.position_label_template or "Pos {n}"
                for idx in range(current + 1, target_pieces + 1):
                    new_line = tmpl.copy({
                        "piece_index": idx,
                        "sequence": tmpl.sequence + idx,
                        "verdict": False,
                    })
                    # copy() ne clone pas les measures (One2many), on les
                    # recrée from scratch
                    new_line.measure_ids.unlink()
                    for pos in range(1, pos_count + 1):
                        try:
                            label = label_tpl.format(n=pos)
                        except (KeyError, IndexError):
                            label = "Pos %s" % pos
                        Measure.create({
                            "line_id": new_line.id,
                            "position": pos,
                            "position_label": label,
                            "snapshot_tolerance_keep_min": tl.tolerance_keep_min,
                            "snapshot_tolerance_keep_max": tl.tolerance_keep_max,
                            "snapshot_tolerance_repair_min": tl.tolerance_repair_min,
                            "snapshot_tolerance_repair_max": tl.tolerance_repair_max,
                            "snapshot_tolerance_nominal": tl.tolerance_nominal,
                            "snapshot_tolerance_unit": tl.tolerance_unit or tl.unit or "",
                        })
            else:
                # Reduce : drop les lines en surplus (priorité aux sans saisie)
                lines_sorted = sorted(lines, key=lambda l: (l.piece_index, l.id))
                to_drop = []
                for ln in reversed(lines_sorted):
                    if len(lines_sorted) - len(to_drop) <= target_pieces:
                        break
                    has_value = any(
                        (m.value_measure or m.value_text or m.value_boolean is not None
                         or m.value_option_id) for m in ln.measure_ids
                    )
                    if not has_value:
                        to_drop.append(ln.id)
                # 2e passe : si on n'a pas atteint la cible, force le drop
                if len(lines_sorted) - len(to_drop) > target_pieces:
                    remaining = [l for l in lines_sorted if l.id not in to_drop]
                    for ln in reversed(remaining):
                        if len(lines_sorted) - len(to_drop) <= target_pieces:
                            break
                        to_drop.append(ln.id)
                if to_drop:
                    Line.browse(to_drop).unlink()
        return {"ok": True, "pieces": target_pieces, "previous": old_value}


class EngineControlTemplateSubsection(models.Model):
    """Sous-tableau de saisie — niveau 4 sous le product_group (v3.23-p).

    Un sous-tableau porte un input_type HOMOGÈNE (mesure, selection,
    boolean, texte, photo) et N positions. Plusieurs sous-tableaux peuvent
    coexister sous un même product_group pour permettre des contrôles
    hétérogènes sur le même produit (ex: Visuel + Métrologie + GO/NO-GO).

    Le ciblage BOM (product_id) et l'opération rectif (rectif_operation_id)
    remontent au product_group parent en v3.23-p.
    """

    _name = "engine.control.template.subsection"
    _description = "Engine Control — Template Subsection (Input Block)"
    _order = "product_group_id, sequence, id"

    product_group_id = fields.Many2one(
        "engine.control.template.product_group",
        required=True,
        ondelete="cascade",
        index=True,
        string="Groupe produit",
    )
    company_id = fields.Many2one(
        "res.company",
        related="product_group_id.company_id",
        store=True,
        index=True,
    )
    section_id = fields.Many2one(
        "engine.control.template.section",
        related="product_group_id.section_id",
        store=True,
        index=True,
    )
    template_id = fields.Many2one(
        "engine.control.template",
        related="product_group_id.template_id",
        store=True,
        index=True,
    )

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)

    # ─── Saisie ───────────────────────────────────────────────────────
    input_type = fields.Selection(
        selection=[
            ("measure", "Mesure de cote (mm/Nm/mbar...)"),
            ("selection", "keep / repair / replace"),
            ("boolean", "Vérification OK/NOK (GO/NO GO)"),
            ("text", "Commentaire libre"),
            ("photo", "Photo (pièce jointe)"),
        ],
        default="measure",
        required=True,
        string="Méthode de contrôle",
        help="Type de saisie par défaut des lignes de ce sous-tableau "
             "(chaque ligne peut ensuite le surcharger).",
    )

    # ─── Positions (N colonnes du sous-tableau) ───────────────────────
    positions_mode = fields.Selection(
        selection=[
            ("single", "Une seule position globale"),
            ("fixed", "Nombre fixe (hardcoded)"),
        ],
        default="single",
        required=True,
        help="Nombre de colonnes de saisie : « single » = 1, « fixed » = N "
             "fixées ci-dessous.",
    )
    positions_count_fixed = fields.Integer(
        default=1,
        string="Nombre fixe de positions",
    )
    position_label_template = fields.Char(
        default="Pos {n}",
        string="Modèle de label position",
        help="Modèle de label par position. {n} = numéro (1..N).",
    )

    line_ids = fields.One2many(
        "engine.control.template.line",
        "subsection_id",
        string="Lignes de contrôle",
        copy=True,
    )

    @api.constrains("positions_mode", "positions_count_fixed")
    def _check_positions(self):
        for sub in self:
            if sub.positions_mode == "fixed" and sub.positions_count_fixed < 1:
                raise ValidationError(_(
                    "Nombre fixe de positions doit être >= 1 "
                    "(sous-tableau '%(n)s').", n=sub.name,
                ))

    def write(self, vals):
        _check_template_writable(self, _("modification de sous-tableau"))
        return super().write(vals)

    def unlink(self):
        _check_template_writable(self, _("suppression de sous-tableau"))
        return super().unlink()


class EngineControlTemplateLine(models.Model):
    """Ligne de contrôle (= 1 mesure ou 1 verdict par position).

    v3.23 : attachée à un sous-tableau (subsection_id), plus à un template
    direct. Le type de saisie vient de la subsection (input_type homogène).
    Tolérances Float en dur sur cette ligne (drop algo 5-prio).
    """

    _name = "engine.control.template.line"
    _description = "Engine Control — Template Line"
    _order = "subsection_id, sequence, id"

    subsection_id = fields.Many2one(
        "engine.control.template.subsection",
        required=True,
        ondelete="cascade",
        index=True,
    )
    # v3.23-h : compute store (au lieu de related) pour permettre les O2M
    # inverse-name au niveau template.
    section_id = fields.Many2one(
        "engine.control.template.section",
        compute="_compute_section_template",
        store=True,
        index=True,
    )
    template_id = fields.Many2one(
        "engine.control.template",
        compute="_compute_section_template",
        store=True,
        index=True,
    )
    company_id = fields.Many2one(
        "res.company",
        related="subsection_id.company_id",
        store=True,
        index=True,
    )

    @api.depends("subsection_id", "subsection_id.section_id",
                 "subsection_id.section_id.template_id")
    def _compute_section_template(self):
        for line in self:
            line.section_id = line.subsection_id.section_id
            line.template_id = line.subsection_id.section_id.template_id

    sequence = fields.Integer(default=10)
    name = fields.Char(required=True)
    # v3.23-q23 : input_type passe de la subsection à la ligne. Permet de
    # changer le type d'un contrôle sans déplacer la ligne (l'archi
    # précédente forçait à migrer la ligne vers une autre subsection du PG
    # avec ce type, ce qui faisait "redescendre" la ligne en bas du
    # tableau et créait une frustration UX forte). La subsection garde
    # le champ pour back-compat / multi-pos, mais l'autorité côté UI est
    # désormais line.input_type. Migration 19.0.27.21.63 copie la valeur
    # depuis sub.input_type pour toutes les lignes existantes.
    input_type = fields.Selection(
        selection=[
            ("measure", "Mesure de cote (mm/Nm/mbar...)"),
            ("selection", "keep / repair / replace"),
            ("boolean", "Vérification OK/NOK (GO/NO GO)"),
            ("text", "Commentaire libre"),
            ("photo", "Photo (pièce jointe)"),
        ],
        default="measure",
        required=True,
        string="Méthode de contrôle",
    )
    # v3.23-n : liaison BOM par ligne. Le système matche le produit dans la
    # BOM du moteur courant à la création de session :
    # - product_id renseigné + présent dans BOM → génère la ligne (bom_line_id auto-lié)
    # - product_id renseigné + ABSENT dans BOM → skip (la pièce n'existe pas)
    # - product_id vide → toujours générer (ligne "abstraite" type "État culasse global")
    product_id = fields.Many2one(
        "product.product",
        string="Produit BOM ciblé",
        help="Si renseigné, la ligne n'est générée que si ce produit existe "
             "dans la BOM du moteur (sinon ignorée). Vide = ligne toujours "
             "générée (contrôle abstrait).",
    )

    unit = fields.Char(help="Unite (mm, micro, Nm, mbar) — pour input_type=measure.")
    # v3.24-t (2026-05-15) : remplace `required` (Boolean) par `required_min`
    # (Integer) qui exprime le nombre minimum de positions à saisir avant que
    # la ligne soit considérée complète.
    #   - 0 = aucune saisie requise (la ligne peut rester vide, finalisation OK).
    #   - 1..N = au moins N positions doivent avoir une valeur.
    # Le champ `required` (Boolean) est conservé en computed/inverse pour
    # back-compat (UI legacy + payloads dump_subtree). Il agit comme proxy de
    # `required_min > 0` :
    #   - lecture : True si required_min > 0
    #   - écriture : True → required_min = positions_count_fixed (toutes les
    #     positions deviennent obligatoires) ; False → required_min = 0.
    required_min = fields.Integer(
        default=0,
        string="Min positions requises",
        help="Positions à renseigner pour valider la ligne. 0 = saisie "
             "facultative.",
    )
    required = fields.Boolean(
        compute="_compute_required_from_min",
        inverse="_inverse_required_to_min",
        store=False,
        string="Requis (legacy)",
        help="Raccourci de « Min positions requises » : coché rend toutes "
             "les positions obligatoires, décoché les rend facultatives.",
    )

    # v19.0.38.185.0 (2026-06-09) — Nombre de positions/points de saisie PAR
    # LIGNE ("Pts" dans l'éditeur). Historiquement ce compte était porté par
    # le SOUS-TABLEAU (subsection.positions_count_fixed), donc toutes les
    # lignes d'un même sous-tableau le partageaient : changer le « Pts » d'une
    # ligne déplaçait celui des lignes voisines (au-dessus / en-dessous). Ce
    # champ surcharge le compte au niveau de la ligne, indépendamment des
    # voisines.
    #   - 0   = hérite du sous-tableau (comportement legacy, défaut).
    #   - >=1 = nombre de points propre à CE contrôle.
    # Lire via _effective_position_count() (jamais le champ brut côté logique).
    positions_count = fields.Integer(
        default=0,
        string="Points de saisie (ligne)",
        help="Nombre de points de saisie pour CE contrôle (ex: 3 cylindres, "
             "3 photos d'angle). 0 = hérite du sous-tableau ; >=1 = valeur "
             "propre à cette ligne, indépendante des lignes voisines.",
    )

    def _effective_position_count(self):
        """Nombre de positions effectif de la ligne : override ligne si posé
        (positions_count >= 1), sinon fallback sur le compte du sous-tableau
        (legacy). Toujours >= 1."""
        self.ensure_one()
        if self.positions_count and self.positions_count > 0:
            return max(1, self.positions_count)
        sub = self.subsection_id
        if sub.positions_mode == "fixed":
            return max(1, sub.positions_count_fixed or 1)
        return 1

    @api.depends("required_min")
    def _compute_required_from_min(self):
        for line in self:
            line.required = bool(line.required_min and line.required_min > 0)

    def _inverse_required_to_min(self):
        for line in self:
            if line.required:
                # True → toutes les positions deviennent obligatoires.
                # v19.0.38.185.0 — compte effectif PAR LIGNE (override ou
                # fallback sous-tableau).
                line.required_min = max(1, line._effective_position_count())
            else:
                line.required_min = 0

    # ─── Tolérances Float (v3.23 — drop algo 5-prio) ──────────────────
    tolerance_keep_min = fields.Float(
        digits=(12, 4),
        string="Garder min",
        help="Borne basse de la plage conforme : en dessous, la pièce n'est "
             "plus « à garder ».",
    )
    tolerance_keep_max = fields.Float(digits=(12, 4), string="Garder max")
    tolerance_repair_min = fields.Float(
        digits=(12, 4),
        string="Réparer min",
        help="Borne basse de la plage rectifiable (hors plage conforme) : "
             "en dessous, la pièce passe « à remplacer ».",
    )
    tolerance_repair_max = fields.Float(digits=(12, 4), string="Réparer max")
    # v3.24-b (2026-05-15) : pour les types de contrôle 'rapport rectification'
    # (verdict_on_lines=False), on remplace repair_max par une marge absolue
    # de matière à ne pas dépasser au rectifiage (ex: 0.5mm max enlevé).
    tolerance_rectif_margin = fields.Float(
        digits=(12, 4),
        string="Marge de rectif à ne pas dépasser",
        help="Matière maxi qu'on peut enlever au rectifiage avant que la "
             "pièce devienne irrécupérable (ex. 0,5 mm). Uniquement pour les "
             "rapports de rectification.",
    )
    tolerance_nominal = fields.Float(
        digits=(12, 4),
        string="Valeur nominale",
        help="Valeur cible (info pour l'opérateur).",
    )
    tolerance_unit = fields.Char(
        string="Unité tolérance",
        help="Unité des tolérances (mm, µm, Nm, mbar). Vide = reprend "
             "l'unité de la ligne.",
    )

    option_ids = fields.One2many(
        "engine.control.template.option",
        "line_id",
        string="Options de saisie",
        copy=True,
    )

    @api.constrains("tolerance_keep_min", "tolerance_keep_max",
                    "tolerance_repair_min", "tolerance_repair_max")
    def _check_tolerance_ranges(self):
        for line in self:
            if line.tolerance_keep_min and line.tolerance_keep_max \
                    and line.tolerance_keep_min > line.tolerance_keep_max:
                raise ValidationError(_(
                    "tolerance_keep_min (%(a)s) doit être <= "
                    "tolerance_keep_max (%(b)s) sur la ligne '%(n)s'.",
                    a=line.tolerance_keep_min, b=line.tolerance_keep_max,
                    n=line.name,
                ))
            if line.tolerance_repair_min and line.tolerance_repair_max \
                    and line.tolerance_repair_min > line.tolerance_repair_max:
                raise ValidationError(_(
                    "tolerance_repair_min (%(a)s) doit être <= "
                    "tolerance_repair_max (%(b)s) sur la ligne '%(n)s'.",
                    a=line.tolerance_repair_min, b=line.tolerance_repair_max,
                    n=line.name,
                ))

    def write(self, vals):
        _check_template_writable(self, _("modification de ligne"))
        return super().write(vals)

    def unlink(self):
        _check_template_writable(self, _("suppression de ligne"))
        return super().unlink()

    @api.model_create_multi
    def create(self, vals_list):
        """v29.0.12 (2026-05-19) — auto-création des 3 options par défaut
        (Garder / Réparer / Remplacer) pour les lignes input_type=selection
        qui n'ont pas d'options définies. Sans cela, le widget de session
        n'affiche pas les boutons verdict sur les cellules de position.

        Garde-fou côté code : l'admin n'a pas besoin de définir manuellement
        les 3 options pour chaque ligne selection (= cas le plus fréquent).
        Si des options custom sont définies dans vals_list, on les respecte
        et on ne touche pas.
        """
        lines = super().create(vals_list)
        Option = self.env["engine.control.template.option"]
        for line in lines:
            if line.input_type == "selection" and not line.option_ids:
                Option.create([
                    {"line_id": line.id, "name": "Conforme",
                     "verdict_mapping": "keep", "sequence": 10},
                    {"line_id": line.id, "name": "À réparer",
                     "verdict_mapping": "repair", "sequence": 20},
                    {"line_id": line.id, "name": "À remplacer",
                     "verdict_mapping": "replace", "sequence": 30},
                ])
        return lines

    def ensure_selection_options(self):
        """v29.0.12 — re-trigger auto-création options sur les lignes
        existantes (à appeler après upgrade ou via paramétrage MCP).

        Idempotent : si la ligne a déjà des options, ne touche pas.
        """
        Option = self.env["engine.control.template.option"]
        for line in self:
            if line.input_type != "selection":
                continue
            if line.option_ids:
                continue
            Option.create([
                {"line_id": line.id, "name": "Conforme",
                 "verdict_mapping": "keep", "sequence": 10},
                {"line_id": line.id, "name": "À réparer",
                 "verdict_mapping": "repair", "sequence": 20},
                {"line_id": line.id, "name": "À remplacer",
                 "verdict_mapping": "replace", "sequence": 30},
            ])

    # v3.23-q23 : changer input_type d'une ligne — sans déplacer la ligne.
    # input_type est désormais porté par la ligne elle-même. La subsection
    # n'est plus la source de vérité pour ce champ. La ligne reste donc à
    # sa position visuelle d'origine (sa subsection_id et sa sequence sont
    # inchangées).
    def change_input_type(self, new_input_type):
        self.ensure_one()
        Option = self.env["engine.control.template.option"]
        if self.input_type == new_input_type:
            return {"line_id": self.id, "subsection_id": self.subsection_id.id}
        self.input_type = new_input_type
        # Si nouveau type = selection et la ligne n'a pas d'options, crée les 3 par défaut.
        if new_input_type == "selection" and not self.option_ids:
            Option.create([
                {"line_id": self.id, "name": "Conforme",
                 "verdict_mapping": "keep", "sequence": 10},
                {"line_id": self.id, "name": "À réparer",
                 "verdict_mapping": "repair", "sequence": 20},
                {"line_id": self.id, "name": "À remplacer",
                 "verdict_mapping": "replace", "sequence": 30},
            ])
        return {"line_id": self.id, "subsection_id": self.subsection_id.id}

    def reorder_lines_in_pg(self, pg_id, ordered_entries):
        """v3.23-q24 : réordonne les lignes au sein d'un même PG (produit).

        ordered_entries : liste de {line_id, subsection_id} dans l'ordre
        final souhaité. Permet le drag cross-subsection au sein du même
        produit (le drag scope est désormais PG, pas subsection).

        Chaque ligne peut changer de subsection_id (= changer de tbody
        visuel) tout en gardant son input_type (porté par la ligne
        depuis q23). Sa sequence est réécrite (idx+1)*10.
        """
        if not ordered_entries:
            return {"ok": True}
        Sub = self.env["engine.control.template.subsection"]
        line_ids = [e["line_id"] for e in ordered_entries]
        recs = self.browse(line_ids).exists()
        if len(recs) != len(ordered_entries):
            raise UserError(_("Une ou plusieurs lignes n'existent plus."))
        for ln in recs:
            if ln.subsection_id.product_group_id.id != pg_id:
                raise UserError(_(
                    "Drag cross-PG interdit : la ligne '%(name)s' n'appartient "
                    "pas au produit cible.", name=ln.name,
                ))
        sub_ids = list({e["subsection_id"] for e in ordered_entries})
        subs = Sub.browse(sub_ids).exists()
        for sub in subs:
            if sub.product_group_id.id != pg_id:
                raise UserError(_(
                    "Sous-tableau cible hors PG : '%(name)s'.", name=sub.name,
                ))
        for idx, entry in enumerate(ordered_entries):
            line = self.browse(entry["line_id"])
            new_sub_id = entry["subsection_id"]
            vals = {"sequence": (idx + 1) * 10}
            if line.subsection_id.id != new_sub_id:
                vals["subsection_id"] = new_sub_id
            line.write(vals)
        return {"ok": True}

    def reorder_lines(self, subsection_id, ordered_ids):
        """v3.23-q20 : legacy — réordonne les lignes d'une même subsection.

        Toutes les lignes du tableau doivent appartenir à subsection_id —
        sinon UserError. Conservée pour back-compat ; v3.23-q24 utilise
        reorder_lines_in_pg.
        """
        if not ordered_ids:
            return {"ok": True}
        recs = self.browse(ordered_ids).exists()
        if len(recs) != len(ordered_ids):
            raise UserError(_("Une ou plusieurs lignes n'existent plus."))
        for ln in recs:
            if ln.subsection_id.id != subsection_id:
                raise UserError(_(
                    "Drag cross-subsection interdit : la ligne '%(name)s' "
                    "n'appartient pas à la même sous-section.", name=ln.name,
                ))
        for idx, lid in enumerate(ordered_ids):
            self.browse(lid).sequence = (idx + 1) * 10
        return {"ok": True}


class EngineControlTemplateOption(models.Model):
    """Options de saisie pour input_type=selection."""

    _name = "engine.control.template.option"
    _description = "Engine Control — Template Option"
    _order = "line_id, sequence, id"

    line_id = fields.Many2one(
        "engine.control.template.line",
        required=True,
        ondelete="cascade",
        index=True,
    )
    company_id = fields.Many2one(
        "res.company",
        related="line_id.company_id",
        store=True,
        index=True,
    )
    template_id = fields.Many2one(
        "engine.control.template",
        related="line_id.template_id",
        store=True,
        index=True,
    )
    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    verdict_mapping = fields.Selection(
        selection=[
            ("keep", "Garder"),
            ("repair", "Reparer"),
            ("replace", "Remplacer"),
        ],
        required=True,
        default="keep",
    )

    def write(self, vals):
        _check_template_writable(self, _("modification d'option"))
        return super().write(vals)

    def unlink(self):
        _check_template_writable(self, _("suppression d'option"))
        return super().unlink()
