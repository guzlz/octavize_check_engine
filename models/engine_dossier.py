# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

import logging
import re
from datetime import timedelta

from odoo import _, api, fields, models, Command
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

PREFIX_BY_TYPE = {
    "MATCHING": "MATCHING",
    "ES": "ES",
    "USINAGE": "USINAGE",
    "GARANTIE": "GARANTIE",
}

# Regex pour extraire le code série constructeur d'un default_code ou d'un name.
# Match une lettre majuscule suivie d'un nombre (avec décimales optionnelles) :
# "M97.01" → "97.01", "B58" → "58", "Moteur M97.01" → "97.01".
_MOTOR_CODE_RE = re.compile(r"[A-Z](\d+(?:\.\d+)*)")

SEQ_CODE_BY_TYPE = {
    "MATCHING": "engine.dossier.mat",
    "ES": "engine.dossier.es",
    "USINAGE": "engine.dossier.usin",
    "GARANTIE": "engine.dossier.gar",
}

# v38.141 (2026-06-08) : le délai client par type_OF n'est plus codé en dur.
# Source unique = engine.delay.config (Réglages > Délais par type d'OF), lu via
# get_sla_map(). Fallback = engine_delay_config.DEFAULT_SLA_DAYS_BY_TYPE.

# Mapping type_OF → kanban color (V4 V/B/O/Bl)
COLOR_BY_TYPE = {
    "MATCHING": 2,    # orange
    "ES": 0,          # white/neutral
    "USINAGE": 10,    # green
    "GARANTIE": 4,    # blue
}

# Business priority per type_OF (V4 codification)
BUSINESS_PRIORITY_BY_TYPE = {
    "MATCHING": "1",
    "GARANTIE": "2",
    "USINAGE": "3",
    "ES": "4",
}

# engine.statut.metier code (court, cf. data/engine_statut_metier.xml) ->
# engine.dossier.state. Anciens codes longs ("RECEPTIONNE", "CQ_FINI"...)
# remplaces par les codes effectifs en base : RCPT/DIAG/METRO/QUALP/WAIT/
# ACRD/SABL/QUALV/AREC/RECT/MONT/MONTF/CQ/CQF/DISP/LIVR. Avant ce fix,
# AUCUNE transition automatique n'avait jamais lieu (les codes ne
# matchaient pas).
STATUT_METIER_TO_STATE = {
    "RCPT": "reception_faite",
    "DIAG_P": "demontage_planifie",
    "DIAG": "demontage",
    "CONTROLE_V": "controle_valorisation",
    "METRO": "controle_valorisation",  # déprécié, alias compatibilité
    "QUALP": "cq_demontage",
    "WAIT": "attente_client",
    "ACRD": "magasin",
    "SABL": "sablage",
    "QUALV": "cq_valorisation",
    "MAGRC": "magasin_reception_validee",
    "AREC": "rectification",
    "RECT": "magasin",
    "PREP_ASSY": "prep_assemblage",
    "MONT": "assemblage",
    "MONTF": "cq_final",
    "CQ": "cq_final",
    "CQF": "pret_livrer",
    "DISP": "pret_livrer",
    "LIVR": "livre",
}


class EngineDossier(models.Model):
    _name = "engine.dossier"
    _description = "Dossier CHECK ENGINE"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "priority desc, create_date desc"
    _rec_name = "ref"

    # ─── Identification ──────────────────────────────────────────────
    ref = fields.Char(
        string="Référence",
        copy=False,
        readonly=True,
        default=lambda self: _("Nouveau"),
        index=True,
    )
    name = fields.Char(compute="_compute_name", store=True)
    type_OF = fields.Selection(
        selection=[
            ("MATCHING", "Matching"),
            ("ES", "ES"),
            ("USINAGE", "Usinage"),
            ("GARANTIE", "Garantie"),
        ],
        string="Type d'OF",
        required=True,
        tracking=True,
        index=True,
    )
    priority = fields.Selection(
        selection=[
            ("0", "Normale"),
            ("1", "Haute"),
            ("2", "Temps critique"),
            ("3", "Maximale"),
        ],
        default="0",
        tracking=True,
    )

    # v19.0.33.0.69 — Composants de la BOM du moteur (Usinage : pour
    # filtrer la sélection des pièces attendues à la réception).
    bom_component_ids = fields.Many2many(
        "product.product",
        "engine_dossier_bom_product_rel",
        "dossier_id", "product_id",
        compute="_compute_bom_component_ids",
        string="Composants BOM moteur",
        help="Composants de la nomenclature du moteur. Restreint le choix "
             "des pièces attendues à la réception (dossiers Usinage).",
    )

    @api.depends("motor_model_id")
    def _compute_bom_component_ids(self):
        BomModel = self.env["engine.bom"]
        for rec in self:
            if not rec.motor_model_id:
                rec.bom_component_ids = False
                continue
            bom_map = BomModel._bom_find(rec.motor_model_id)
            bom = bom_map.get(rec.motor_model_id) if isinstance(bom_map, dict) else False
            if not bom:
                rec.bom_component_ids = False
                continue
            product_ids = set()
            try:
                exploded = bom._get_exploded_bom_lines_for_checklist()
            except Exception:  # noqa: BLE001
                exploded = bom.bom_line_ids
            for line in exploded:
                if line.product_id:
                    product_ids.add(line.product_id.id)
            rec.bom_component_ids = [(6, 0, list(product_ids))]

    # v19.0.33.0.65 (E4+E5) — Costing : agrégation des coûts liés au
    # dossier pour visualisation directe sur la fiche + récap rentabilité.
    engine_lot_ids = fields.One2many(
        "stock.lot",
        "engine_dossier_id",
        string="Pièces du dossier",
        help="Pièces rattachées au dossier (démontées + achetées). Base de "
             "calcul des coûts pièces et rectif du moteur.",
    )
    engine_purchase_cost = fields.Float(
        compute="_compute_engine_costs",
        string="Coût achat pièces",
        digits="Product Price",
        store=False,
        help="Coût d'achat cumulé des pièces du dossier (somme de leurs "
             "prix de revient).",
    )
    engine_rectif_cost_total = fields.Float(
        compute="_compute_engine_costs",
        string="Coût rectif cumulé",
        digits="Product Price",
        store=False,
        help="Coût de rectification cumulé des pièces du dossier "
             "(temps des opérations de rectif valorisé au coût horaire).",
    )
    engine_po_cost = fields.Float(
        compute="_compute_engine_costs",
        string="Coût achats fournisseurs",
        digits="Product Price",
        store=False,
        help="Montant HT cumulé des bons d'achat fournisseurs rattachés "
             "au dossier (achats spécifiques de pièces).",
    )
    engine_total_cost = fields.Float(
        compute="_compute_engine_costs",
        string="Coût total moteur",
        digits="Product Price",
        store=False,
        help="Coût de revient total (pièces + rectif + achats "
             "fournisseurs). Base du calcul de marge (vente HT − ce coût).",
    )

    @api.depends(
        "engine_lot_ids",
        "engine_lot_ids.rectif_cost",
        "engine_lot_ids.product_id.standard_price",
    )
    def _compute_engine_costs(self):
        Purchase = self.env["purchase.order"]
        has_po_dossier = "dossier_id" in Purchase._fields
        for rec in self:
            purchase_cost = sum(
                (lot.product_id.standard_price or 0.0)
                for lot in rec.engine_lot_ids
            )
            rectif_cost = sum(
                (lot.rectif_cost or 0.0) for lot in rec.engine_lot_ids
            )
            po_cost = 0.0
            if has_po_dossier:
                pos = Purchase.search([
                    ("dossier_id", "=", rec.id),
                    ("state", "in", ("purchase", "done")),
                ])
                po_cost = sum(po.amount_untaxed or 0.0 for po in pos)
            rec.engine_purchase_cost = purchase_cost
            rec.engine_rectif_cost_total = rectif_cost
            rec.engine_po_cost = po_cost
            rec.engine_total_cost = purchase_cost + rectif_cost + po_cost
    color = fields.Integer(compute="_compute_color", store=True)
    # v3.11.17 (2026-05-09) : DROP statut_metier_id sur engine.dossier.
    # Le champ Many2one vers engine.statut.metier a été retiré (décision
    # client : fusion complète, source de vérité unique = `state`). La
    # migration purge la colonne DB + ir_model_data + ir_model_fields.
    state = fields.Selection(
        group_expand="_group_expand_states",
        selection=[
            ("accueil", "Accueil"),
            ("devis", "Devis"),
            ("devis_confirme", "Devis confirmé"),
            ("acompte", "Acompte"),
            ("acompte_paye", "Acompte payé"),
            ("prise_en_charge", "Réception en attente"),
            ("reception_faite", "Réception"),
            ("demontage_planifie", "Valorisation planifiée"),
            ("demontage", "Valorisation"),
            ("controle_valorisation", "Contrôle valorisation"),
            ("cq_demontage", "CQ post-valorisation"),
            ("attente_client", "Attente GO client"),
            ("sablage", "Sablage"),
            ("cq_valorisation", "CQ valorisation"),
            ("magasin_reception_validee", "Magasin — réception validée"),
            ("magasin", "Magasin"),
            ("rectification", "Rectification"),
            ("prep_assemblage", "Préparation fabrication"),
            ("assemblage", "Fabrication"),
            ("cq_final", "CQ final"),
            ("pret_livrer", "Prêt à livrer"),
            ("livre", "Livré"),
            ("archive", "Archivé"),
            ("refuse", "Refusé (NO GO client)"),
        ],
        default="accueil",
        tracking=True,
        index=True,
    )
    active = fields.Boolean(default=True)
    description = fields.Html(string="Description")

    # ------------------------------------------------------------------
    # Guidage novice — « quoi faire maintenant » par état (v19.0.38.178.0)
    # ------------------------------------------------------------------
    # Mapping état → (ton, message d'action). Ton : info / warning / success /
    # muted (pilote la couleur du bandeau). Affiché en haut de la fiche dossier
    # ET de l'OF (related) pour qu'un opérateur novice sache l'action suivante
    # sans formation. Contrainte terrain #3 (fiabilité, zéro zone d'ombre).
    _ENGINE_NEXT_ACTION = {
        "accueil": ("info", "Créer le devis pour ce client."),
        "devis": ("info", "Finaliser et envoyer le devis au client."),
        "devis_confirme": ("info", "En attente du paiement de l'acompte client."),
        "acompte": ("warning", "Acompte à encaisser avant de poursuivre."),
        "acompte_paye": ("success", "Acompte reçu — lancer la réception du moteur."),
        "prise_en_charge": ("warning", "Réceptionner le moteur : scanner le VIN, renseigner l'état visuel et la photo."),
        "reception_faite": ("success", "Moteur reçu — démarrer le démontage au poste Diagnostique."),
        "demontage_planifie": ("info", "Démarrer le démontage au poste Diagnostique."),
        "demontage": ("info", "Démontage en cours — compléter le contrôle de valorisation."),
        "controle_valorisation": ("warning", "Compléter et valider le contrôle de valorisation (verdicts des pièces)."),
        "cq_demontage": ("warning", "Valider le CQ de valorisation."),
        "attente_client": ("warning", "En attente de l'accord client (GO) sur le devis de valorisation."),
        "sablage": ("info", "Sabler les pièces puis valider le CQ post-sablage."),
        "cq_valorisation": ("warning", "Valider le CQ de valorisation."),
        "magasin_reception_validee": ("info", "Pièces réceptionnées au magasin — préparer la rectification."),
        "magasin": ("warning", "Réceptionner et ranger les pièces au magasin."),
        "rectification": ("info", "Rectifier les sous-ensembles (sous-OF culasse / bloc / vilebrequin)."),
        "prep_assemblage": ("info", "Préparer le kit d'assemblage — toutes les pièces doivent être présentes."),
        "assemblage": ("info", "Assembler le moteur puis valider le CQ final."),
        "cq_final": ("warning", "Valider le CQ final."),
        "pret_livrer": ("success", "Livrer le moteur au client."),
        "livre": ("muted", "Moteur livré — archiver le dossier."),
        "archive": ("muted", "Dossier archivé."),
        "refuse": ("muted", "Dossier refusé (NO GO client)."),
    }

    engine_next_action_hint = fields.Char(
        string="Prochaine action",
        compute="_compute_engine_next_action",
        help="Action suivante à réaliser sur ce dossier (guidage opérateur).",
    )
    engine_next_action_tone = fields.Char(compute="_compute_engine_next_action")

    @api.depends("state", "type_OF")
    def _compute_engine_next_action(self):
        for rec in self:
            tone, hint = rec._ENGINE_NEXT_ACTION.get(
                rec.state, ("info", "")
            )
            # Affinages par flux : la garantie remet un certificat M9.
            if (rec.type_OF or "").upper() == "GARANTIE":
                if rec.state == "cq_final":
                    hint = "Valider le CQ final puis émettre le certificat de garantie."
                elif rec.state == "pret_livrer":
                    hint = "Livrer le moteur au client et remettre le certificat de garantie."
            # ES : le dossier client s'ARRÊTE au sablage (décision Augustin
            # 2026-06-10). Le moteur reconditionné a été livré depuis le stock ;
            # le core rendu part en reconditionnement magasin DÉCOUPLÉ (flux
            # « Fabrication magasin », hors dossier). Le passage en 'pret_livrer'
            # est mécanique (l'OF ES n'a que démontage+sablage, cf
            # engine.workcenter._engine_default_flow_flags) → on reformule pour
            # éviter de faire croire qu'il reste un moteur à assembler/livrer.
            elif (rec.type_OF or "").upper() == "ES":
                if rec.state == "sablage":
                    hint = ("Sabler les pièces puis valider le CQ post-sablage : "
                            "c'est la dernière étape atelier de l'échange standard.")
                elif rec.state in ("pret_livrer", "livre", "archive"):
                    tone = "muted"
                    hint = ("Échange standard terminé côté atelier. Moteur "
                            "reconditionné livré depuis le stock ; le core rendu "
                            "part en reconditionnement magasin (hors dossier).")
            rec.engine_next_action_hint = hint
            rec.engine_next_action_tone = tone

    # v19.0.37.6.0 (Inc 7 refonte page blanche, A2) — Annulation tardive : gate
    # « palier » sur le NoGo. Une fois la fabrication démarrée (assemblage) ou
    # au-delà, le moteur est en reconstruction → le NoGo client classique
    # (retour pièces) n'est plus applicable (à traiter en exception manuelle).
    # Lu par engine.reject.pre.of.wizard pour bloquer le NoGo trop tardif.
    can_cancel = fields.Boolean(
        string="Annulation possible (NoGo)",
        compute="_compute_can_cancel",
        help="Faux dès que la fabrication a démarré (et au-delà) : le NoGo "
             "client n'est alors plus applicable et doit être traité en exception.",
    )

    @api.depends("state")
    def _compute_can_cancel(self):
        # Paliers « point de non-retour » communs aux 4 flux (la fabrication a
        # démarré → reconstruction engagée). Avant : annulation/NoGo possible.
        _NO_CANCEL_STATES = (
            "assemblage", "cq_final", "pret_livrer", "livre", "archive", "refuse",
        )
        for dossier in self:
            dossier.can_cancel = dossier.state not in _NO_CANCEL_STATES

    # ─── Client et responsables ─────────────────────────────────────
    partner_id = fields.Many2one(
        "res.partner",
        string="Client",
        # v19.0.33.0.96 (Augustin 2026-05-25) — drop du default
        # "company.partner_id" pour ES. Le client doit être saisi
        # manuellement par le commercial (comme pour Matching/Usinage/
        # Garantie) ; pré-remplir avec CHECK ENGINE n'a aucun sens
        # métier et créait de la confusion.
        required=True,
        tracking=True,
    )
    partner_shipping_id = fields.Many2one("res.partner", string="Adresse livraison")
    # v2.10 : pays related stored pour searchpanel filter par pays.
    country_id = fields.Many2one(
        "res.country",
        related="partner_id.country_id",
        string="Pays client",
        store=True,
        index=True,
    )
    user_id = fields.Many2one(
        "res.users",
        string="Responsable commercial",
        default=lambda self: self.env.user,
        tracking=True,
    )
    # v19.0.31.0.32 : user_atelier_id DROPPÉ — le directeur de production
    # est unique (1 seule personne pour tous les dossiers atelier), ce field
    # par dossier n'apportait aucune info. Drop Python + colonne SQL +
    # toutes les références views/filters/group_by.

    team_id = fields.Many2one(
        "crm.team",
        string="Équipe",
        default=lambda self: self._default_team_id(),
    )

    @api.model
    def _default_team_id(self):
        """v19.0.31.0.32 : default team_id = CHECK ENGINE (équipe unique
        de l'atelier). Search par name pour rester portable inter-DBs
        (pas d'xml_id seedé sur crm.team)."""
        team = self.env["crm.team"].search([("name", "=", "CHECK ENGINE")], limit=1)
        return team.id if team else False

    # ─── Moteur ─────────────────────────────────────────────────────
    motor_serie_id = fields.Many2one(
        "product.template",
        string="Type de moteur",
        tracking=True,
    )
    motor_model_id = fields.Many2one(
        "product.product",
        string="Modèle moteur",
        tracking=True,
    )
    # v19.0.38.30.0 — Alerte « moteur sans modèle de contrôle valorisation ».
    # Anti-surprise : un OF peut se lancer, mais aucun CQ ne s'ouvrira au
    # démontage si le moteur n'a pas de modèle. Dérivé du flag de la variante.
    engine_missing_control_alert = fields.Boolean(
        string="Moteur sans modèle de contrôle",
        compute="_compute_engine_missing_control_alert",
    )

    @api.depends("motor_model_id", "motor_model_id.engine_missing_control_template")
    def _compute_engine_missing_control_alert(self):
        for dossier in self:
            dossier.engine_missing_control_alert = bool(
                dossier.motor_model_id
                and dossier.motor_model_id.engine_missing_control_template
            )

    # v19.0.38.51.0 — Alerte « moteur sans nomenclature (BOM) ». Anti-surprise :
    # un moteur sans BOM propre ne peut pas être décomposé/reconditionné et sa
    # réception est bloquée (gate dur engine.stock.picking). On le signale tôt sur
    # le dossier. Résolution variant-aware via engine.bom._engine_bom_find (BOM de
    # la variante OU au niveau modèle — jamais celle d'une variante sœur).
    engine_missing_bom_alert = fields.Boolean(
        string="Moteur sans nomenclature",
        compute="_compute_engine_missing_bom_alert",
    )

    @api.depends("motor_model_id", "motor_model_id.engine_missing_bom")
    def _compute_engine_missing_bom_alert(self):
        # Lit le flag STOCKÉ variant-aware (product.product.engine_missing_bom) —
        # léger, cohérent avec engine_missing_control_alert.
        for dossier in self:
            dossier.engine_missing_bom_alert = bool(
                dossier.motor_model_id and dossier.motor_model_id.engine_missing_bom
            )

    # v19.0.38.54.0 — Alertes de niveau TYPE moteur (AVANT réception : seul le
    # type est saisi, pas la variante exacte). On prévient le commercial qu'au
    # moins UNE variante du type manque une nomenclature / un modèle de contrôle,
    # pour qu'il fasse compléter par le directeur de production. Actives UNIQUEMENT
    # tant que la variante précise n'est pas connue (sinon les alertes variante
    # ci-dessus, exactes, prennent le relais).
    engine_type_missing_bom_alert = fields.Boolean(
        string="Type moteur : une variante sans nomenclature",
        compute="_compute_engine_type_missing_alerts",
    )
    engine_type_missing_control_alert = fields.Boolean(
        string="Type moteur : une variante sans modèle de contrôle",
        compute="_compute_engine_type_missing_alerts",
    )

    @api.depends(
        "motor_model_id", "motor_serie_id",
        "motor_serie_id.engine_any_variant_missing_bom",
        "motor_serie_id.engine_any_variant_missing_control",
    )
    def _compute_engine_type_missing_alerts(self):
        for dossier in self:
            type_level = bool(dossier.motor_serie_id and not dossier.motor_model_id)
            dossier.engine_type_missing_bom_alert = bool(
                type_level and dossier.motor_serie_id.engine_any_variant_missing_bom
            )
            dossier.engine_type_missing_control_alert = bool(
                type_level and dossier.motor_serie_id.engine_any_variant_missing_control
            )

    # Liste des variantes du type à compléter (nom + ce qui manque) pour le
    # bandeau dossier. Léger : lit les flags STOCKÉS des variantes (pas de search).
    engine_type_missing_summary = fields.Html(
        string="Variantes à compléter",
        compute="_compute_engine_type_missing_summary",
        sanitize=False,
    )

    @api.depends(
        "motor_model_id", "motor_serie_id",
        "motor_serie_id.product_variant_ids.engine_missing_bom",
        "motor_serie_id.product_variant_ids.engine_missing_control_template",
        "motor_serie_id.product_variant_ids.display_name",
    )
    def _compute_engine_type_missing_summary(self):
        for dossier in self:
            summary = False
            if dossier.motor_serie_id and not dossier.motor_model_id:
                rows = []
                for variant in dossier.motor_serie_id.product_variant_ids:
                    miss = []
                    if variant.engine_missing_bom:
                        miss.append(_("nomenclature"))
                    if variant.engine_missing_control_template:
                        miss.append(_("modèle de contrôle"))
                    if miss:
                        rows.append(
                            "<li><strong>%s</strong> — manque : %s</li>"
                            % (variant.display_name, " et ".join(miss))
                        )
                if rows:
                    summary = "<ul class='mb-0 mt-1'>%s</ul>" % "".join(rows)
            dossier.engine_type_missing_summary = summary
    # v3.24-l : drop crankshaft_variant_id (model engine.crankshaft.variant
    # supprimé). Pour identifier la variante du moteur, utilise directement
    # `motor_model_id` (product.product) qui porte déjà l'attribute Variante
    # natif Odoo.

    lot_id = fields.Many2one(
        "stock.lot",
        string="Moteur",
        tracking=True,
        index=True,
    )
    barcode = fields.Char(related="lot_id.name", readonly=True, store=True)
    motor_reception_report_id = fields.Many2one(
        "ir.attachment",
        compute="_compute_motor_reception_report_id",
        store=False,
    )

    @api.depends("lot_id", "lot_id.name")
    def _compute_motor_reception_report_id(self):
        for rec in self:
            if not rec.lot_id or not rec.lot_id.id:
                rec.motor_reception_report_id = False
                continue
            attach = self.env["ir.attachment"].search([
                ("res_model", "=", "stock.lot"),
                ("res_id", "=", rec.lot_id.id),
                ("mimetype", "=", "application/pdf"),
                ("name", "like", "Fiche réception"),
            ], limit=1, order="create_date desc")
            rec.motor_reception_report_id = attach

    # ─── Domaines dynamiques série / modèle ─────────────────────────
    motor_category_id = fields.Many2one(
        "product.category",
        compute="_compute_motor_category",
        help="Limite le choix du type de moteur à la catégorie produit Moteur.",
    )
    motor_model_domain = fields.Char(
        compute="_compute_motor_model_domain",
        help="Limite le choix du modèle aux variantes du type de moteur sélectionné.",
    )

    # ─── Acompte / paiement (pour conditionner prise en charge) ────
    has_confirmed_downpayment = fields.Boolean(
        string="Acompte confirmé",
        compute="_compute_has_confirmed_downpayment",
        store=True,
        help="Vrai dès qu'une facture du dossier est validée. Débloque le "
             "lancement de la réception du moteur.",
    )

    # ─── Liens métier (O2M via dossier_id inverse) ───────────────
    sale_order_ids = fields.One2many(
        "sale.order", "dossier_id", string="Devis et commandes"
    )
    production_ids = fields.One2many(
        "engine.refurbish.order", "dossier_id", string="Ordres de fabrication"
    )
    # v19.0.38.6.0 (R1 drop mrp) — OF de reconditionnement custom (remplace à
    # terme la MO carrier mrp ci-dessus).
    refurbish_order_ids = fields.One2many(
        "engine.refurbish.order", "dossier_id",
        string="OF de reconditionnement",
    )
    refurbish_order_count = fields.Integer(
        compute="_compute_refurbish_order_count",
    )
    picking_ids = fields.One2many(
        "stock.picking", "dossier_id", string="Transferts"
    )
    # Sprint 14.60 — exposé pour les vues filles : column_invisible
    # "parent.cylinder_count < N" sur les list views Métrologie ne peut
    # référencer que des champs accessibles sur le parent (engine.dossier).
    # Source : motor_id.motor_model_id.product_tmpl_id.engine_cylinder_count
    # (idem mrp.production._compute_cylinder_count). Default 6.
    cylinder_count = fields.Integer(
        string="Nombre de cylindres",
        compute="_compute_cylinder_count",
        store=True,
        help=(
            "Nombre de cylindres du moteur. Détermine le nombre de colonnes "
            "Cyl_X affichées dans les onglets Métrologie."
        ),
    )

    @api.depends(
        "lot_id",
        "lot_id.motor_model_id",
        "lot_id.motor_model_id.product_tmpl_id",
        "lot_id.motor_model_id.product_tmpl_id.engine_cylinder_count",
    )
    def _compute_cylinder_count(self):
        for rec in self:
            n = 0
            if rec.lot_id and rec.lot_id.motor_model_id:
                tmpl = rec.lot_id.motor_model_id.product_tmpl_id
                if tmpl:
                    n = tmpl.engine_cylinder_count or 0
            rec.cylinder_count = n or 6
    piece_ids = fields.One2many(
        "engine.dossier.piece", "dossier_id",
        string="Pièces à usiner (Usinage)",
        help="Une ligne par pièce reçue à usiner (dossiers Usinage uniquement).",
    )
    invoice_ids = fields.Many2many(
        "account.move",
        compute="_compute_invoice_ids",
        string="Factures",
    )
    document_ids = fields.Many2many(
        "documents.document",
        compute="_compute_document_ids",
        string="Documents",
    )
    documents_folder_id = fields.Many2one(
        "documents.document",
        string="Dossier Documents",
        domain="[('type', '=', 'folder')]",
        help="Dossier Documents auto-créé regroupant tous les rapports "
             "atelier du moteur (réception, diagnostic, certificats, etc.).",
    )
    documents_count = fields.Integer(
        compute="_compute_documents_count",
        string="Nombre de documents",
    )

    # ─── Compteurs (smart buttons) ──────────────────────────────────
    quotation_count = fields.Integer(compute="_compute_sale_order_count")
    order_count = fields.Integer(compute="_compute_sale_order_count")
    production_count = fields.Integer(compute="_compute_production_count")
    of_count = fields.Integer(compute="_compute_production_count")
    # v3.23-t (2026-05-14) : DROP du smart button "Rectifications" (One2many
    # repair_order_ids + count + action). Les rectifs sont désormais des
    # mrp.workorder dans la MO unique du dossier (is_rectif_workorder=True),
    # accessibles directement via le smart button OF du dossier.
    # v19.0.30.0.4 (2026-05-21) : RE-INTRODUCTION du smart button
    # "Rectifications".
    # v19.0.31.0.2 (2026-05-21) : Phase D refonte rectif — pointe désormais
    # sur les mrp.workorder filtrés is_rectif_workorder=True au lieu des
    # engine.rectif.operation (dropées en Phase E).
    engine_rectif_workorder_count = fields.Integer(
        compute="_compute_engine_rectif_workorder_count",
        string="Opérations de rectification",
    )
    # v19.0.31.0.6 (2026-05-21) : alias backward-compat
    # engine_rectif_operation_count dropé (Phase E finalisée).
    picking_count = fields.Integer(compute="_compute_picking_count")
    invoice_count = fields.Integer(compute="_compute_invoice_count")

    # ─── Costing (v19.0.30.0.19 — Sprint Costing E2E Phase 4) ───────────
    # Le natif Odoo 19 n'expose PAS de `production_real_cost` direct sur
    # mrp.production : on l'agrège manuellement à partir des move_ids
    # (matières) et operation_ids (main d'œuvre). Les hooks pricing
    # (unbuild/rectif) sont gérés en Phase 2/3 par un autre agent et
    # alimentent move.price_unit / workorder.duration côté backend.
    # Tous ces champs sont non-stored : recalculés à la volée pour avoir
    # toujours la valeur la plus fraîche (acceptable car déclenchés
    # uniquement à l'ouverture de la fiche dossier ou du dashboard).
    production_material_cost = fields.Monetary(
        compute="_compute_engine_dossier_costs",
        currency_field="currency_id",
        string="Coût matières",
        help="Valeur des pièces consommées par les ordres de fabrication "
             "du dossier.",
    )
    production_labor_cost = fields.Monetary(
        compute="_compute_engine_dossier_costs",
        currency_field="currency_id",
        string="Coût main d'œuvre",
        help="Temps passé sur les opérations du dossier valorisé au coût "
             "horaire (opérateur si défini, sinon poste de travail).",
    )
    production_optional_cost = fields.Monetary(
        compute="_compute_engine_dossier_costs",
        currency_field="currency_id",
        string="Coût pièces optionnelles",
        help="Pièces optionnelles posées au poste (ex. chemises) et consommées "
             "depuis le magasin, valorisées au coût catalogue.",
    )
    production_real_cost = fields.Monetary(
        compute="_compute_engine_dossier_costs",
        currency_field="currency_id",
        string="Coût total moteur",
        help="Coût matières + pièces optionnelles + main d'œuvre du dossier "
             "(pièces neuves, pièces rectifiées et temps de fabrication).",
    )
    production_invoiced_amount = fields.Monetary(
        compute="_compute_engine_dossier_costs",
        currency_field="currency_id",
        string="CA facturé",
        help="Chiffre d'affaires HT des commandes confirmées du dossier.",
    )
    production_margin = fields.Monetary(
        compute="_compute_engine_dossier_costs",
        currency_field="currency_id",
        string="Marge",
        help="CA facturé − coût total. Négatif = moteur déficitaire.",
    )
    production_margin_pct = fields.Float(
        compute="_compute_engine_dossier_costs",
        string="Marge %",
        help="Marge rapportée au CA facturé. 0 % en l'absence de CA.",
    )

    # v19.0.38.116.0 — Valorisation moteur détaillée (smart button "Coût
    # moteur" + onglet Coûts). Deux blocs qui s'additionnent exactement à
    # production_real_cost :
    #   1. Pièces achetées = pièces RACHETÉES neuves (verdict=replace),
    #      1 ligne par pièce physique, valorisées au coût catalogue.
    #   2. Main d'œuvre = opérations de l'OF (durée × taux horaire).
    # Les pièces conservées (keep) ne sont pas valorisées (pas listées) ;
    # les pièces réparées (repair) passent par la main d'œuvre (temps rectif).
    valuation_replace_line_ids = fields.One2many(
        "engine.control.line",
        compute="_compute_valuation_lines",
        string="Pièces achetées (remplacées)",
        help="Pièces déclarées à remplacer au contrôle, rachetées neuves par "
             "CHECK ENGINE. Une ligne par pièce physique, valorisée à son coût.",
    )
    valuation_optional_move_ids = fields.One2many(
        "stock.move",
        compute="_compute_valuation_lines",
        string="Pièces optionnelles posées",
        help="Pièces optionnelles (ex. chemises) consommées depuis le magasin, "
             "valorisées au coût catalogue.",
    )
    valuation_labor_op_ids = fields.One2many(
        "engine.refurbish.operation",
        compute="_compute_valuation_lines",
        string="Main d'œuvre",
        help="Opérations de l'ordre de reconditionnement, valorisées au temps "
             "réel passé × coût horaire du poste.",
    )

    def _engine_valuation_replace_lines(self):
        """v19.0.38.116.0 — Retourne une engine.control.line représentative
        par PIÈCE PHYSIQUE (product_id, piece_index) dont le verdict
        consolidé (pire-cas de tous ses critères) = 'replace'.

        Base de la liste "Pièces achetées" : chaque pièce remplacée est
        rachetée neuve → 1 ligne = 1 pièce à valoriser au coût catalogue
        (standard_price). La dédup par (produit, piece_index) évite de
        compter plusieurs fois une même pièce contrôlée sur N critères
        (ex. État visuel + cote dimensionnelle sur la même soupape).

        Inclut les pièces non sérialisées (le verdict porte un product_id,
        pas un lot) — c'est tout l'intérêt vs l'ancienne liste de stock.lot.
        """
        self.ensure_one()
        Line = self.env["engine.control.line"]
        sessions = self.env["engine.control.session"].search([
            ("dossier_id", "=", self.id),
        ])
        lines = sessions.line_ids.filtered(
            lambda l: not l.display_type and l.product_id
        )
        priority = {"none": 0, "keep": 1, "repair": 2, "replace": 3}
        groups = {}
        for line in lines:
            key = (line.product_id.id, line.piece_index)
            entry = groups.setdefault(key, {"lines": Line, "worst": "none"})
            entry["lines"] |= line
            if priority.get(line.verdict, 0) > priority.get(entry["worst"], 0):
                entry["worst"] = line.verdict
        result = Line
        for entry in groups.values():
            if entry["worst"] == "replace":
                result |= entry["lines"][:1]
        return result

    def _engine_optional_part_moves(self):
        """v19.0.38.131.0 — Mouvements de consommation des pièces OPTIONNELLES
        posées (chemises) sur les OF du dossier : done + flag
        engine_is_optional_part. Base de la ligne de coût « Pièces optionnelles »
        et de la liste de valorisation. Lecture directe (pas de verdict CQ, pas de
        bom_line_id sur ces moves)."""
        self.ensure_one()
        if not self.production_ids:
            return self.env["stock.move"]
        return self.env["stock.move"].search([
            ("engine_refurbish_order_id", "in", self.production_ids.ids),
            ("engine_is_optional_part", "=", True),
            ("state", "=", "done"),
        ])

    def _compute_valuation_lines(self):
        for rec in self:
            rec.valuation_replace_line_ids = rec._engine_valuation_replace_lines()
            rec.valuation_optional_move_ids = rec._engine_optional_part_moves()
            rec.valuation_labor_op_ids = rec.production_ids.operation_ids.filtered(
                lambda o: o.state != "cancel"
            )
    # v3.24-n (2026-05-15) : DROP preof_selected_operation_ids (M2m vers
    # engine.workorder.operation supprimé). Les WO Rectif sont désormais
    # auto-créés à la réception via _ensure_rectif_workorders_at_reception
    # depuis product.template.engine_rectif_mode + facturés via
    # engine.control.type.repair_service_product_id.
    all_pieces_repaired = fields.Boolean(
        compute="_compute_all_pieces_repaired", store=True,
        help="Vrai quand toutes les pièces du dossier Usinage sont rectifiées.",
    )

    # ─── Verdict démontage : progression visible (v2.6) ─────────────
    verdict_total_count = fields.Integer(
        compute="_compute_verdict_progress",
        help="Nombre de pièces dont le verdict de valorisation est attendu.",
    )
    verdict_done_count = fields.Integer(
        compute="_compute_verdict_progress",
        help="Nombre de verdicts de valorisation déjà saisis. Mesure "
             "l'avancement face au total attendu.",
    )

    # ─── Chariots (Plan 01 §1bis.1) ─────────────────────────────────
    # v19.0.38.160.0 (Lot 3b drop chariots) — TOUS les pointeurs dossier→chariot
    # (stock.package custom) SUPPRIMÉS, le modèle chariot est purgé. Étaient ici :
    #   - chariot_matching_id / chariot_matching_quant_ids (déjà retirés Inc 3a) ;
    #   - chariot_extraction_id (navette magasin, domain chariot_type=magasin) ;
    #   - chariot_ids (One2many inverse stock.package.dossier_id, recherche) ;
    #   - chariot_es_id / chariot_es_quant_ids (computes lisant chariot_type=es).
    # L'isolation des pièces se fait désormais par OWNER natif (restrict_partner_id
    # / quant.owner_id) au WIP, sans colis chariot ni pointeur dossier→chariot.

    # ─── D-OWNER acté 2026-05-06 soir : propriétaire moteur sur dossier ───
    # Le service commercial remplit l'info à la création du dossier.
    # Par défaut : owner_id = partner_id (= contact = client final). Si la
    # propriété physique du moteur diffère (ex: pro qui apporte un moteur
    # appartenant à un de ses clients), cocher `owner_different_from_partner`
    # et saisir le propriétaire effectif. Cet owner_id se propage ensuite
    # automatiquement sur le picking de réception et toutes les pièces
    # extraites au démontage (traçabilité valeur stock).
    owner_different_from_partner = fields.Boolean(
        string="Propriétaire différent du contact",
        default=False,
        help="Cocher si le moteur appartient à quelqu'un d'autre que le "
             "contact qui a commandé. Permet de saisir le vrai propriétaire.",
    )
    owner_id = fields.Many2one(
        "res.partner",
        string="Propriétaire du moteur",
        compute="_compute_owner_id",
        store=True,
        readonly=False,
        help="Propriétaire du moteur et de ses pièces extraites, propagé sur "
             "le stock. Par défaut = le contact. En Échange Standard, le moteur "
             "rendu devient propriété CHKEN à l'accord client.",
    )

    @api.depends("partner_id", "owner_different_from_partner")
    def _compute_owner_id(self):
        for rec in self:
            if rec.owner_different_from_partner:
                # User a coché → on garde la valeur saisie (ne réécrase pas)
                if not rec.owner_id:
                    rec.owner_id = rec.partner_id
            else:
                # Default : owner = partner
                rec.owner_id = rec.partner_id

    # ─── Multi-company ──────────────────────────────────────────────
    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self._default_workshop_company(),
        domain="[('engine_workshop_enabled', '=', True)]",
    )
    currency_id = fields.Many2one(
        "res.currency",
        default=lambda self: self.env.company.currency_id,
    )

    # ─── Dates ──────────────────────────────────────────────────────
    date_reception = fields.Datetime(tracking=True)
    date_expected_delivery = fields.Date(string="Livraison prévue")
    date_delivery = fields.Datetime(tracking=True)
    date_archive = fields.Datetime()

    # v3.11.32 (2026-05-09) : date de réception planifiée — lue depuis
    # le picking de réception (scheduled_date posée par le wizard
    # engine.plan.reception.wizard). Sert de point d'entrée pour la
    # planification atelier (le directeur de production planifie les 8
    # dates aval *à partir* de cette date).
    date_reception_planned = fields.Datetime(
        string="Réception planifiée",
        compute="_compute_date_reception_planned",
        store=True,
        help="Date prévue d'arrivée du moteur, reprise du transfert de "
             "réception. Point de départ de la planification atelier.",
    )

    @api.depends("picking_ids.scheduled_date", "picking_ids.is_motor_reception",
                 "picking_ids.state")
    def _compute_date_reception_planned(self):
        for rec in self:
            reception = rec.picking_ids.filtered(
                lambda p: p.is_motor_reception and p.state != "cancel"
            )[:1]
            rec.date_reception_planned = reception.scheduled_date if reception else False

    # v3.12.34 (2026-05-10) : DROP COMPLET des 8 fields date_*_planned + 8
    # fields user_*_id + atelier_dates_complete + duration_planned_days +
    # livraison_planned_inconsistent. Ces champs legacy v3.3-v3.11 driaient
    # le système de planification dossier qui a été remplacé en v3.12.x
    # par l'écriture directe sur mrp.workorder/repair.order/stock.picking
    # via le Gantt natif. Cf migration v3.12.34/pre-migrate.py qui drop
    # les colonnes SQL.

    # v3.12.33 (2026-05-10) : flag posé par action_validate_planification
    # quand le dir prod a explicitement validé la planification (tous les
    # slots ont date + opérateur). Cache le bouton "Planifier" + retire la
    # carte du dashboard "Dossiers à planifier".
    engine_planification_validated = fields.Boolean(
        string="Planification dir. prod. validée",
        default=False,
        copy=False,
        tracking=True,
    )

    # v3.14.6 (2026-05-11) — flag computed pour piloter la visibilité du
    # bouton "Revoir la timeline (dir. prod.)" : True s'il y a une activité
    # OUVERTE "À planifier ...".
    # v19.0.38.173.0 (Augustin 2026-06-09) — source unique = l'activité
    # "À planifier" (préfixe), créée à l'ACCORD CLIENT (action_validate_pre_of)
    # pour les flux diagnostic (MATCHING/GARANTIE) et à la réception pour
    # USINAGE/ES (pas de gate Go). L'ancienne activité "Revoir la timeline
    # atelier" (réception) est supprimée. Quand le dir prod valide la planif via
    # action_validate_planification → _close_to_plan_activity ferme l'activité
    # → ce flag passe à False → bouton se cache automatiquement.
    # ⚠ USAGE LECTURE SEULE (compute fiable). NE PAS mettre ce champ dans un
    # domaine de recherche : l'ORM v19 n'applique pas son search method pour ce
    # champ non stocké (le leaf est ignoré → renvoie TOUS les dossiers). Pour
    # filtrer, passer par la relation : ("activity_ids.summary","=like","À
    # planifier%") — cf get_dossiers_to_plan / _notification_dossier_domain.
    has_open_planification_activity = fields.Boolean(
        string="Activité planif ouverte",
        compute="_compute_has_open_planification_activity",
        search="_search_has_open_planification_activity",
    )

    def _compute_has_open_planification_activity(self):
        Activity = self.env["mail.activity"]
        for rec in self:
            rec.has_open_planification_activity = bool(Activity.search_count([
                ("res_model", "=", "engine.dossier"),
                ("res_id", "=", rec.id),
                ("summary", "=like", "À planifier%"),
            ]))

    def _search_has_open_planification_activity(self, operator, value):
        Activity = self.env["mail.activity"]
        activities = Activity.search([
            ("res_model", "=", "engine.dossier"),
            ("summary", "=like", "À planifier%"),
        ])
        ids = activities.mapped("res_id")
        if (operator == "=" and value) or (operator == "!=" and not value):
            return [("id", "in", ids)]
        return [("id", "not in", ids)]

    # ─── Points bloquants (v3.10 — décision client 2026-05-08) ──────
    is_blocked = fields.Boolean(
        string="Point bloquant",
        default=False,
        tracking=True,
        copy=False,
        index=True,
        help="Signale un dossier sans action depuis 48 h. Posé "
             "automatiquement par un cron horaire, réinitialisable à la main.",
    )
    block_reason = fields.Char(
        string="Raison du blocage",
        tracking=True,
        copy=False,
        help="Motif du blocage, renseigné automatiquement ou à la main.",
    )

    # ─── Délai client ───────────────────────────────────────────────
    delai_deadline = fields.Datetime(compute="_compute_delai_deadline", store=True)
    delai_jours_restants = fields.Integer(compute="_compute_delai_remaining")
    delai_status = fields.Selection(
        selection=[
            ("on_track", "Dans les temps"),
            ("warning", "À surveiller"),
            ("overdue", "En retard"),
        ],
        compute="_compute_delai_remaining",
        search="_search_delai_status",
    )
    days_at_state = fields.Integer(
        string="Jours à l'étape",
        compute="_compute_days_at_state",
        help="Nombre de jours écoulés depuis le dernier changement d'état.",
    )

    # ─── Spécifique GARANTIE (Plan 04 §3.2) ─────────────────────────
    state_entered_at = fields.Datetime(
        string="Date entree etape",
        default=fields.Datetime.now,
        copy=False,
        index=True,
        help="Date du dernier changement d'etat metier du dossier.",
    )

    symptom_description = fields.Text(
        string="Symptôme client",
        help="Symptôme signalé par le client à l'ouverture du dossier garantie.",
    )
    original_dossier_id = fields.Many2one(
        "engine.dossier",
        string="Dossier d'origine",
        domain="[('type_OF', 'in', ['MATCHING', 'ES']), ('lot_id', '=', lot_id)]",
        help="Dossier MATCHING/ES qui a fourni le moteur initialement.",
    )
    warranty_coverage = fields.Selection(
        selection=[
            ("full", "Garantie totale (Flat paye)"),
            ("partial", "Partielle (certaines opérations facturées)"),
            ("none", "Hors garantie (tout facturé)"),
        ],
        string="Couverture garantie",
        tracking=True,
    )
    warranty_decision_note = fields.Text(
        string="Note décision garantie",
        help="Motifs de la décision commerciale RMA.",
    )
    partial_disassembly = fields.Boolean(
        string="Valorisation partielle",
        help="Coché via le bouton « Problème trouvé » de la valorisation "
             "garantie : la pièce fautive est isolée sans tout démonter.",
    )
    piece_identified_id = fields.Many2one(
        "stock.lot",
        string="Pièce fautive identifiée",
        help="Sous-ensemble démonté (lot BL/CU/VL/IM/PI) identifié comme fautif.",
    )
    cause_identified = fields.Text(
        string="Cause identifiée",
        help="Description de la cause du défaut diagnostiquée par l'atelier.",
    )
    # v19.0.38.169.0 (Lot F) — réclamation garantie (RMA) parente. ADDITIF :
    # un dossier GARANTIE peut être rattaché à une réclamation client qui
    # regroupe plusieurs interventions sur le même moteur. Optionnel : sans
    # réclamation, le dossier fonctionne comme avant.
    warranty_claim_id = fields.Many2one(
        "engine.guarantee.claim",
        string="Réclamation garantie",
        ondelete="set null",
        index=True,
        copy=False,
        help="Réclamation (RMA) client qui regroupe les interventions sous "
             "garantie sur ce moteur. Rattachée à l'ouverture du dossier garantie.",
    )

    # ─── Codification V4 ────────────────────────────────────────────
    # business_priority : initialisee a partir de type_OF au create
    # (BUSINESS_PRIORITY_BY_TYPE), puis surchargeable manuellement par le
    # chef d'atelier via le wizard "Ajouter au planning" ou directement par
    # edit du dossier. Plus en compute pour permettre l'override.
    business_priority = fields.Selection(
        selection=[
            ("1", "1 — MAXIMALE (temps critique)"),
            ("2", "2 — Temps critique"),
            ("3", "3 — Temps critique"),
            ("4", "4 — Stock"),
        ],
        string="Priorité dossier",
        store=True,
        index=True,
        tracking=True,
        help="Priorité d'ordonnancement à l'atelier. Pré-remplie selon le "
             "type d'OF, modifiable ensuite par le chef d'atelier.",
    )

    # ─── Affichage boutons header (pattern Odoo natif show_X) ────────
    # Booléens computed lus par `invisible="not show_button_X"` dans les
    # form views. Inspiré du pattern mrp.production.show_lock / show_produce
    # (_odoo_reference/odoo/addons/mrp/models/mrp_production.py). Chaque
    # règle métier visible/cachée tient sur 1 ligne Python avec docstring,
    # au lieu d'une condition XML longue et illisible.
    show_button_new_quote = fields.Boolean(compute="_compute_show_buttons")
    show_button_launch_reception = fields.Boolean(compute="_compute_show_buttons")
    show_button_review_timeline = fields.Boolean(compute="_compute_show_buttons")
    show_button_client_agreement = fields.Boolean(compute="_compute_show_buttons")
    show_button_receive_cart = fields.Boolean(compute="_compute_show_buttons")
    show_button_schedule_assembly = fields.Boolean(compute="_compute_show_buttons")
    show_button_print_warranty_cert = fields.Boolean(compute="_compute_show_buttons")
    show_button_scan_machining_part = fields.Boolean(compute="_compute_show_buttons")
    show_button_deliver_motor = fields.Boolean(compute="_compute_show_buttons")
    show_button_archive = fields.Boolean(compute="_compute_show_buttons")
    show_button_es_immediate_delivery = fields.Boolean(compute="_compute_show_buttons")
    show_button_dissolve_es_cart = fields.Boolean(compute="_compute_show_buttons")

    # ─── Computes ───────────────────────────────────────────────────
    @api.depends("ref", "partner_id", "type_OF")
    def _compute_name(self):
        for rec in self:
            parts = [rec.ref or ""]
            if rec.partner_id:
                parts.append(rec.partner_id.display_name)
            rec.name = " — ".join(p for p in parts if p)

    @api.depends("type_OF")
    def _compute_color(self):
        for rec in self:
            rec.color = COLOR_BY_TYPE.get(rec.type_OF, 0)

    @api.depends(
        "state",
        "type_OF",
        "has_open_planification_activity",
        "has_confirmed_downpayment",
        "all_pieces_repaired",
    )
    def _compute_show_buttons(self):
        """Visibilité des boutons header de la fiche dossier.

        Chaque condition reproduit à l'identique le `invisible="..."` XML
        d'origine (pattern Odoo natif mrp.production.show_X). La logique
        métier est ainsi lisible en français côté Python, avec git blame
        ciblé bouton par bouton.
        """
        for rec in self:
            state = rec.state
            type_of = rec.type_OF

            # Gate métier : v19.0.33.0.99 (Augustin 2026-05-25) — pour
            # USINAGE et ES, le modèle moteur (variant) est requis pour
            # créer devis/réception.
            # - USINAGE : filtrage pièces BOM par sub-assembly.
            # - ES : le devis injecte une ligne "Moteur du dossier"
            #   (motor_model_id) ; sans modèle, la ligne est skippée
            #   silencieusement et le devis n'a qu'1 ligne au lieu de 2.
            # Matching/Garantie : pas de gate (précisé à la réception).
            has_motor_model = (
                rec.type_OF not in ("USINAGE", "ES")
                or bool(rec.motor_model_id)
            )

            # Nouveau devis : caché en états terminaux + si pas de modèle.
            rec.show_button_new_quote = (
                has_motor_model
                and state not in ("livre", "archive", "refuse")
            )

            # Lancer la réception :
            # - MATCHING : à acompte/acompte_paye (workflow facturation
            #   complet avant arrivée du moteur cassé)
            # - ES : dès la création du devis (spec §3 Phase B §4, Augustin
            #   2026-05-28) — le bouton doit être dispo avant confirmation et
            #   avant facturation pour le Cas A (diagnostic avant engagement).
            #   ES est facturé à 100% (pas d'acompte), donc le gater sur
            #   acompte/acompte_paye comme MATCHING le rendait invisible.
            # - USINAGE : dès qu'un devis a été créé (Augustin v33.0.86,
            #   2026-05-25 — pas de gate facturation, le commercial planifie
            #   la réception des pièces dès le devis pour aller vite)
            # - GARANTIE : aux premiers états (devis pas confirmé OK car
            #   réclamation sous garantie ≠ vente standard)
            rec.show_button_launch_reception = has_motor_model and (
                (
                    type_of == "MATCHING"
                    and state in ("acompte", "acompte_paye")
                )
                or (
                    type_of == "ES"
                    and state in (
                        "devis", "devis_confirme",
                        "acompte", "acompte_paye",
                    )
                )
                or (
                    type_of == "USINAGE"
                    and state in (
                        "devis", "devis_confirme",
                        "acompte", "acompte_paye",
                    )
                )
                or (
                    type_of == "GARANTIE"
                    and state in (
                        "accueil", "devis", "devis_confirme",
                        "acompte", "acompte_paye",
                    )
                )
            )

            # Revoir timeline : flag activité custom.
            rec.show_button_review_timeline = bool(
                rec.has_open_planification_activity
            )

            # Accord client : uniquement à l'état d'attente.
            rec.show_button_client_agreement = state == "attente_client"

            # Réceptionner le chariot : Matching, à la fin du sablage ou
            # à l'arrivée en magasin.
            rec.show_button_receive_cart = (
                type_of == "MATCHING"
                and state in ("cq_valorisation", "magasin")
            )

            # Planifier l'assemblage : Matching, pendant la phase
            # magasin → rectification → prep_assemblage.
            rec.show_button_schedule_assembly = (
                type_of == "MATCHING"
                and state in (
                    "magasin", "magasin_reception_validee",
                    "rectification", "prep_assemblage",
                )
            )

            # Imprimer certificat garantie — v19.0.38.271.0 (Augustin) : le
            # certificat accompagne TOUT moteur reconditionné livré, pas
            # seulement les retours garantie.
            # - MATCHING / GARANTIE : même moteur reçu/livré (VIN préservé)
            #   → émissible dès le CQ final.
            # - ES : le certificat porte sur le moteur LIVRÉ du stock (fab
            #   magasin), connu seulement à la validation de la livraison
            #   (dossier.lot_id re-pointé sur le lot livré, cf B7) → émissible
            #   uniquement après livraison.
            rec.show_button_print_warranty_cert = (
                (
                    type_of in ("MATCHING", "GARANTIE")
                    and state in ("cq_final", "pret_livrer", "livre", "archive")
                )
                or (type_of == "ES" and state in ("livre", "archive"))
            )

            # Scanner pièce usinage : Usinage, sauf états terminaux.
            rec.show_button_scan_machining_part = (
                type_of == "USINAGE"
                and state not in ("livre", "archive", "refuse")
            )

            # Livrer moteur : Matching ET Garantie, à la fin du cycle (cq_final
            # ou pret_livrer). v19.0.38.179.0 (Inc 0bis) — GARANTIE livre le
            # MÊME moteur client (même VIN, réassemblé) que MATCHING : même
            # bouton. Avant, GARANTIE n'avait AUCUN bouton « Livrer » alors que
            # le bandeau next-action disait « Livrer le moteur + certificat M9 ».
            # v19.0.38.267.0 — ES AJOUTÉ : en fin de cycle ES (pret_livrer),
            # AUCUN bouton ne livrait le moteur recond du stock (la « livraison
            # immédiate » ES est gatée acompte, inexistant en ES facturé 100%).
            # action_deliver crée le picking ES via _create_es_delivery_picking.
            rec.show_button_deliver_motor = (
                state in ("pret_livrer", "cq_final")
                and type_of in ("MATCHING", "GARANTIE", "ES")
            )

            # Archiver : visible partout sauf déjà archivé ou refusé.
            rec.show_button_archive = state not in ("archive", "refuse")

            # ES : livraison immédiate après acompte confirmé en début de
            # cycle (devis ou prise_en_charge).
            rec.show_button_es_immediate_delivery = (
                type_of == "ES"
                and state in ("devis", "prise_en_charge")
                and bool(rec.has_confirmed_downpayment)
            )

            # ES : dissolution du chariot en magasin (étapes finales ES).
            rec.show_button_dissolve_es_cart = (
                type_of == "ES" and state == "magasin"
            )

    @api.depends("name")
    def _compute_motor_category(self):
        cat = self.env.ref(
            "octavize_check_engine.category_engine_motor", raise_if_not_found=False
        )
        for rec in self:
            rec.motor_category_id = cat

    @api.depends("motor_serie_id")
    def _compute_motor_model_domain(self):
        category = self.env.ref(
            "octavize_check_engine.category_engine_motor", raise_if_not_found=False
        )
        base = []
        if category:
            base.append(("categ_id", "child_of", category.id))
        for record in self:
            record_domain = list(base)
            if record.motor_serie_id:
                record_domain.append(
                    ("product_tmpl_id", "=", record.motor_serie_id.id)
                )
            record.motor_model_domain = str(record_domain)

    @api.onchange("motor_serie_id")
    def _onchange_motor_serie_id(self):
        if (
            self.motor_model_id
            and self.motor_serie_id
            and self.motor_model_id.product_tmpl_id != self.motor_serie_id
        ):
            self.motor_model_id = False

    def _engine_motor_code(self):
        """Code moteur normalisé du dossier (= valeur d'attribut 'Code Moteur
        Porsche'), pour résoudre la variante de forfait correspondante.

        Priorité au default_code de la variante moteur (ex 'M48.50') ; fallback
        sur le nom de la série/variante sans le préfixe 'Moteur ' (ex
        'Moteur M97.01' -> 'M97.01'). Utilisé par
        engine.quotation.default.line._resolve_forfait_variant (v36.60.0).
        """
        self.ensure_one()
        variant = self.motor_model_id
        if variant and variant.default_code:
            return variant.default_code.strip()
        name = (
            (self.motor_serie_id.name if self.motor_serie_id else False)
            or (variant.name if variant else False)
            or ""
        ).strip()
        if name.lower().startswith("moteur "):
            name = name[len("moteur "):].strip()
        return name or False

    @api.depends(
        "sale_order_ids",
        "sale_order_ids.invoice_ids",
        "sale_order_ids.invoice_ids.state",
    )
    def _compute_has_confirmed_downpayment(self):
        for dossier in self:
            has_dp = False
            for order in dossier.sale_order_ids:
                downpayment_invoices = order.invoice_ids.filtered(
                    lambda inv: inv._is_downpayment() and inv.state == "posted"
                )
                if downpayment_invoices:
                    has_dp = True
                else:
                    posted = order.invoice_ids.filtered(
                        lambda inv: inv.state == "posted"
                    )
                    if posted:
                        has_dp = True
            dossier.has_confirmed_downpayment = has_dp


    @api.depends("type_OF", "create_date", "date_reception")
    def _compute_delai_deadline(self):
        """v3.11.13 (2026-05-09) — bugfix "ES dans les temps même hors délai".

        Le délai est désormais calculé depuis `date_reception` (date de
        réception physique du moteur) avec fallback sur `create_date`. Sinon
        un dossier créé bien avant la réception affichait un délai "futur"
        alors que le moteur n'était même pas encore arrivé en atelier.
        """
        sla_by_company = {}
        delay_model = self.env["engine.delay.config"]
        for rec in self:
            company = rec.company_id or self.env.company
            if company.id not in sla_by_company:
                sla_by_company[company.id] = delay_model.get_sla_map(company)
            days = sla_by_company[company.id].get(rec.type_OF, 30)
            anchor = rec.date_reception or rec.create_date
            if anchor:
                rec.delai_deadline = anchor + timedelta(days=days)
            else:
                rec.delai_deadline = False

    # v3.12.34 (2026-05-10) : DROP des computes/actions legacy
    # _compute_livraison_planned_inconsistent, action_recompute_livraison_planned,
    # _compute_default_livraison_planned, _compute_duration_planned_days. Leurs
    # fields source (date_livraison_planned, date_demontage_planned, etc.) ont
    # été dropés. Le delivery scheduled_date est désormais saisi directement
    # sur stock.picking via le Gantt natif.

    @api.depends("sale_order_ids.invoice_ids")
    def _compute_invoice_ids(self):
        for rec in self:
            rec.invoice_ids = rec.sale_order_ids.mapped("invoice_ids")

    @api.depends("sale_order_ids", "sale_order_ids.state")
    def _compute_sale_order_count(self):
        for rec in self:
            rec.quotation_count = len(rec.sale_order_ids.filtered(
                lambda o: o.state in ("draft", "sent")
            ))
            rec.order_count = len(rec.sale_order_ids.filtered(
                lambda o: o.state in ("sale", "done")
            ))

    @api.depends("production_ids")
    def _compute_production_count(self):
        for rec in self:
            rec.production_count = len(rec.production_ids)
            rec.of_count = len(rec.production_ids)

    # v3.23-t (2026-05-14) : DROP _compute_repair_order_count + action_open_repair_orders
    # (smart button + One2many repair_order_ids retirés ci-dessus).

    @api.depends(
        "production_ids",
        "production_ids.move_ids.product_uom_qty",
        "production_ids.move_ids.price_unit",
        "production_ids.move_ids.state",
        "production_ids.move_ids.quantity",
        "production_ids.move_ids.engine_is_optional_part",
        "production_ids.operation_ids.duration",
        "production_ids.operation_ids.costs_hour",
        "production_ids.operation_ids.employee_costs_hour",
        "production_ids.operation_ids.workcenter_id",
        "sale_order_ids.amount_untaxed",
        "sale_order_ids.state",
    )
    def _compute_engine_dossier_costs(self):
        """v19.0.30.0.19 Sprint Costing E2E Phase 4.

        Agrège matières / main d'œuvre / CA / marge sur toutes les MO du
        dossier. Pas de short-circuit sur state : on inclut les MO draft
        et progress pour suivre le coût en temps réel pendant l'atelier.
        """
        for rec in self:
            # Matières = pièces RACHETÉES neuves par CHECK ENGINE (verdict
            # =replace au contrôle), valorisées au coût catalogue. On NE peut
            # PAS lire les moves de l'OF : l'override unbuild les met tous à
            # price_unit=0 (ce sont les pièces démontées du client, gratuites)
            # → ils ne portent jamais la dépense réelle. La vraie dépense
            # pièces = les pièces que le contrôle déclare à remplacer.
            # v19.0.38.116.0 — bascule moves→verdicts (cf smart button Coût
            # moteur). Cohérent avec la liste "Pièces achetées" de la valo.
            material_cost = sum(
                (line.product_id.standard_price or 0.0)
                for line in rec._engine_valuation_replace_lines()
            )
            # v19.0.38.131.0 — pièces OPTIONNELLES posées (chemises) : consommées
            # depuis le magasin (engine_is_optional_part), elles sont une dépense
            # réelle non couverte par les verdicts replace ci-dessus. Valorisées au
            # coût catalogue, cohérent avec les pièces rachetées. Ligne de coût
            # SÉPARÉE (récapitulatif honnête) ≠ moves unbuild mis à price_unit=0.
            optional_cost = sum(
                m.engine_optional_part_cost for m in rec._engine_optional_part_moves()
            )
            labor_cost = 0.0
            for prod in rec.production_ids:
                # Main d'œuvre : Σ duration (en heures) × taux horaire.
                # Priorité employee_costs_hour (posé par Odoo natif depuis
                # hr.employee.hourly_cost), fallback workcenter.costs_hour.
                for wo in prod.operation_ids:
                    if wo.state == "cancel":
                        continue
                    duration_hours = (wo.duration or 0.0) / 60.0
                    rate = wo.employee_costs_hour or wo.costs_hour or 0.0
                    if not rate and wo.workcenter_id:
                        rate = wo.workcenter_id.costs_hour or 0.0
                    labor_cost += duration_hours * rate
            invoiced = sum(
                so.amount_untaxed
                for so in rec.sale_order_ids
                if so.state in ("sale", "done")
            )
            total = material_cost + optional_cost + labor_cost
            margin = invoiced - total
            margin_pct = (margin / invoiced * 100.0) if invoiced else 0.0
            rec.production_material_cost = material_cost
            rec.production_optional_cost = optional_cost
            rec.production_labor_cost = labor_cost
            rec.production_real_cost = total
            rec.production_invoiced_amount = invoiced
            rec.production_margin = margin
            rec.production_margin_pct = margin_pct

    def action_open_engine_dossier_costs(self):
        """v19.0.38.116.0 : ouvre la valorisation détaillée du moteur en
        popup — deux blocs (Pièces achetées + Main d'œuvre) qui s'additionnent
        au coût total affiché sur le smart button (production_real_cost).

        Remplace l'ancienne liste de stock.lot (v30) qui ne montrait que les
        pièces sérialisées sans prix et sans lien avec la valeur du bouton.

        Cf project_costing_requirements.md §"Smart button Coût moteur".
        """
        self.ensure_one()
        view_ref = self.env.ref(
            "octavize_check_engine.view_engine_dossier_valuation_popup",
            raise_if_not_found=False,
        )
        return {
            "type": "ir.actions.act_window",
            "name": _("Valorisation moteur — %s") % self.ref,
            "res_model": "engine.dossier",
            "res_id": self.id,
            "view_mode": "form",
            "views": [(view_ref.id if view_ref else False, "form")],
            "target": "new",
        }

    @api.depends("production_ids.operation_ids.is_rectif_workorder")
    def _compute_engine_rectif_workorder_count(self):
        """v19.0.31.0.2 (2026-05-21) : Phase D refonte rectif — compte les
        mrp.workorder Rectif natifs des MO du dossier (toutes MO confondues
        — en pratique 1 MO/dossier mais on agrège quand même)."""
        for rec in self:
            if not rec.production_ids:
                rec.engine_rectif_workorder_count = 0
                continue
            count = len(
                rec.production_ids.operation_ids.filtered(
                    "is_rectif_workorder"
                )
            )
            rec.engine_rectif_workorder_count = count

    # v3.24-n (2026-05-15) : DROP _compute_preof_selected_operation_ids
    # (champ preof_selected_operation_ids dropé, dépendance
    # mrp.production.selected_workorder_operation_ids dropée).

    @api.depends("picking_ids")
    def _compute_picking_count(self):
        for rec in self:
            rec.picking_count = len(rec.picking_ids)

    @api.model
    def _group_expand_states(self, states, domain):
        """v2.7 : force le kanban a afficher TOUTES les colonnes d'etat,
        meme celles sans dossier dedans. Sans ca, Odoo 19 cache les colonnes
        vides au regroupement par Selection field.
        """
        return [code for code, _label in self._fields["state"].selection]

    @api.model
    def get_motor_stock_ready_for_delivery(self):
        """v2.14 : retourne TOUS les modèles moteur (catégorie
        category_engine_motor + descendants), avec leur stock physique
        en location repaired pool (qty=0 si pas de stock).

        Source : product.product filtrés par categorie + agrégat
        stock.quant sur les locations engine_location_repaired_ids.

        Format : [{"id": product_id, "name": display_name, "qty": int}, ...]
        Trié par qty desc puis nom asc.
        """
        motor_category = self.env.ref(
            "octavize_check_engine.category_engine_motor",
            raise_if_not_found=False,
        )
        if not motor_category:
            return []

        Product = self.env["product.product"].sudo()
        motor_products = Product.search([
            ("categ_id", "child_of", motor_category.id),
            ("active", "=", True),
        ])
        if not motor_products:
            return []

        # qty disponible en location repaired pool, par produit
        qty_by_product = {p.id: 0 for p in motor_products}
        company = self.env.company
        repaired_locations = company.engine_location_repaired_ids
        if repaired_locations:
            Quant = self.env["stock.quant"].sudo()
            rows = Quant.read_group(
                [
                    ("location_id", "in", repaired_locations.ids),
                    ("product_id", "in", motor_products.ids),
                ],
                ["quantity:sum", "product_id"],
                ["product_id"],
            )
            for r in rows:
                if r.get("product_id"):
                    qty_by_product[r["product_id"][0]] = int(r["quantity"] or 0)

        result = [
            {
                "id": p.id,
                "name": p.display_name,
                "qty": qty_by_product.get(p.id, 0),
            }
            for p in motor_products
        ]
        result.sort(key=lambda r: (-r["qty"], r["name"].lower()))
        return result

    def _compute_verdict_progress(self):
        """v3.18.1 (2026-05-11) — neutralisé : disassembly_verdict supprimé
        avec le drop quality_check.py custom (palier 2). Counts à 0 jusqu'au
        rebranche sur engine.control.* (session suivante).
        """
        for rec in self:
            rec.verdict_total_count = 0
            rec.verdict_done_count = 0

    def action_open_verdict_checks(self):
        """v3.18.4 (2026-05-11) — placeholder neutralisé : le moteur custom
        engine.control.* prendra la suite. Le modèle quality.check n'existe
        plus en base, donc on ne peut plus l'ouvrir."""
        self.ensure_one()
        raise UserError(_(
            "Le moteur de contrôle qualité custom n'est pas encore disponible. "
            "Les verdicts pièce reviendront dans une prochaine version."
        ))

    @api.depends("invoice_ids")
    def _compute_invoice_count(self):
        for rec in self:
            rec.invoice_count = len(rec.invoice_ids)

    def _compute_document_ids(self):
        for rec in self:
            if not rec.id or not rec.documents_folder_id or "documents.document" not in self.env:
                rec.document_ids = False
                continue
            try:
                # Filtre par folder_id du dossier (plus robuste que dossier_id
                # qui pose problème côté Odoo Documents Enterprise — write
                # sur dossier_id génère parfois des erreurs ACL silencieuses).
                rec.document_ids = self.env["documents.document"].sudo().search(
                    [("folder_id", "=", rec.documents_folder_id.id),
                     ("type", "=", "binary")]
                )
            except Exception:
                rec.document_ids = False

    @api.depends("document_ids")
    def _compute_documents_count(self):
        for rec in self:
            rec.documents_count = len(rec.document_ids) if rec.document_ids else 0

    # Labels FR pour les types d'OF (utilisés comme nom de folder Documents)
    _TYPE_OF_FOLDER_LABELS = {
        "MATCHING": "Matching",
        "ES": "Échange Standard",
        "USINAGE": "Usinage",
        "GARANTIE": "Garantie",
        "FABRICATION": "Fabrication",
    }

    def _ensure_documents_workspace(self):
        """Retourne le folder racine "CHECK ENGINE" dans Documents.

        Créé à la demande (lazy). Ce workspace est la racine commune de
        toute l'arborescence atelier (par type d'OF / série / modèle /
        dossier). Partagé entre tous les dossiers d'une même société.

        owner_id=False : le folder apparaît dans la sidebar "Société"
        de l'app Documents (workspace partagé) au lieu de "Mon Drive"
        (folder personnel d'admin).
        """
        Document = self.env["documents.document"].sudo()
        company = self.company_id or self.env.company
        workspace = Document.search([
            ("type", "=", "folder"),
            ("name", "=", "CHECK ENGINE"),
            ("folder_id", "=", False),
            ("company_id", "in", [company.id, False]),
        ], limit=1)
        if not workspace:
            workspace = Document.create({
                "name": "CHECK ENGINE",
                "type": "folder",
                "company_id": company.id,
                "access_internal": "edit",
                "owner_id": False,
            })
        return workspace

    def _ensure_documents_subfolder(self, parent, name):
        """Crée (si absent) un sous-folder Documents 'name' sous 'parent'.

        Idempotent — si un folder du même nom existe déjà sous ce parent,
        on le réutilise. Utilisé pour construire la hiérarchie type_OF /
        série / modèle. owner_id=False pour rester en workspace Société.
        """
        if not parent or not name:
            return parent
        Document = self.env["documents.document"].sudo()
        folder = Document.search([
            ("type", "=", "folder"),
            ("name", "=", name),
            ("folder_id", "=", parent.id),
        ], limit=1)
        if not folder:
            folder = Document.create({
                "name": name,
                "type": "folder",
                "folder_id": parent.id,
                "company_id": parent.company_id.id or (self.company_id or self.env.company).id,
                "access_internal": "edit",
                "owner_id": False,
            })
        return folder

    def _get_documents_parent_folder(self):
        """Retourne le folder parent du dossier dans la hiérarchie Documents.

        Hiérarchie : CHECK ENGINE > Type d'OF > Série > [Modèle].
        Le niveau Modèle est crée seulement si son nom diffère de la Série
        (cas product.product variant != product.template). Quand serie ==
        modèle (cas mono-variant), on saute le niveau intermédiaire pour
        ne pas dupliquer le même libellé d'arborescence.
        """
        self.ensure_one()
        workspace = self._ensure_documents_workspace()
        type_label = self._TYPE_OF_FOLDER_LABELS.get(self.type_OF, "Autre")
        type_folder = self._ensure_documents_subfolder(workspace, type_label)
        serie_name = self.motor_serie_id.name if self.motor_serie_id else "Sans série"
        serie_folder = self._ensure_documents_subfolder(type_folder, serie_name)
        if not self.motor_model_id:
            return serie_folder
        model_name = self.motor_model_id.name
        if model_name == serie_name:
            return serie_folder
        return self._ensure_documents_subfolder(serie_folder, model_name)

    def _ensure_documents_folder(self):
        """Crée (si absent) le folder Documents dédié à ce dossier moteur,
        rangé dans la hiérarchie CHECK ENGINE > Type > Série > Modèle.

        Si le dossier a déjà un folder mais qu'il est mal rangé (héritage
        d'une ancienne organisation), il est déplacé au bon endroit.
        Idempotent.
        """
        self.ensure_one()
        if "documents.document" not in self.env:
            return False
        Document = self.env["documents.document"].sudo()
        parent_folder = self._get_documents_parent_folder()
        folder = self.documents_folder_id
        if folder:
            # Folder existant : on s'assure qu'il est sous le bon parent
            if folder.folder_id != parent_folder:
                folder.write({"folder_id": parent_folder.id})
            return folder
        # Nouveau folder (sans owner pour rester en workspace Société)
        folder = Document.create({
            "name": self.name or _("Dossier sans nom"),
            "type": "folder",
            "folder_id": parent_folder.id,
            "company_id": (self.company_id or self.env.company).id,
            "access_internal": "edit",
            "owner_id": False,
        })
        self.sudo().documents_folder_id = folder.id
        # Sprint 13 nuit (Augustin 2026-04-28) : on filtre via folder_id (pas
        # dossier_id qui n'existe plus sur documents.document, clean slate
        # Sprint 14 P0). Si un orphelin existe sans folder_id mais qu'on
        # peut l'identifier par res_model+res_id pointant vers ce dossier ou
        # son moteur, on le rattache.
        if self.lot_id:
            orphan_docs = Document.search([
                "|",
                "&", ("res_model", "=", "stock.lot"), ("res_id", "=", self.lot_id.id),
                "&", ("res_model", "=", "engine.dossier"), ("res_id", "=", self.id),
                ("type", "=", "binary"),
                "|", ("folder_id", "=", False), ("folder_id", "!=", folder.id),
            ])
            if orphan_docs:
                orphan_docs.write({"folder_id": folder.id})
        return folder

    def _engine_resolve_motor_stock_location(self, product, motor_lot, company):
        """v19.0.38.135.0 (spec Augustin) — Emplacement INTERNE réel du moteur
        (quant qty>0), pour livrer depuis là où il se trouve physiquement : Stock
        moteurs reconditionnés si le magasin a validé le rangement post-fab,
        sinon Fabrication (court-circuit). Priorise le quant du lot VIN exact ;
        fallback recond → prêt à livrer → atelier si aucun quant (cas dégradé).

        Returns:
            stock.location | False
        """
        Quant = self.env["stock.quant"].sudo()
        base = [
            ("product_id", "=", product.id),
            ("location_id.usage", "=", "internal"),
            ("quantity", ">", 0),
        ]
        if motor_lot:
            quant = Quant.search(
                base + [("lot_id", "=", motor_lot.id)],
                order="quantity desc", limit=1,
            )
            if quant:
                return quant.location_id
        quant = Quant.search(base, order="quantity desc", limit=1)
        if quant:
            return quant.location_id
        return (
            company._get_engine_reconditioned_location()
            or company.engine_location_ready_to_deliver_id
            or company.engine_location_assembly_bench_id
        )

    def action_create_delivery_picking_matching(self):
        """v19.0.31.0.20 (2026-05-23) : bouton 'Créer la livraison' sur
        dossier MATCHING en state='pret_livrer'.

        Crée un stock.picking outgoing depuis Zone d'assemblage
        (company.engine_location_assembly_bench_id) vers Customers, avec
        picking_type 'Livraison moteur reconditionné' (xml_id
        picking_type_refurbished_motor_delivery, sequence DLV-MOT).

        Idempotent : si un picking outgoing en draft/assigned/confirmed
        existe déjà sur le dossier, retourne ce picking sans en recréer.

        Pattern miroir de engine_dossier_es._create_es_delivery_picking
        (ES) et engine_dossier_usinage.action_usinage_create_delivery
        (Usinage). Cf [serene-forging-metcalfe.md](Plan dev) Partie 3.

        À la différence d'ES (qui pioche un moteur dispo en stock recond)
        et d'Usinage (qui livre une pièce seule), Matching livre LE moteur
        produit par la MO du dossier (production.lot_producing_ids[:1]), qui
        se trouve en Zone d'assemblage (130) à l'issue du WO Fabrication.
        """
        self.ensure_one()
        # v19.0.38.179.0 (Inc 0bis) — étendu à GARANTIE : même livraison que
        # MATCHING (moteur client réassemblé, même VIN, depuis Zone d'assemblage).
        if self.type_OF not in ("MATCHING", "GARANTIE"):
            raise UserError(_(
                "La création de livraison moteur n'est disponible que pour "
                "les dossiers Matching ou Garantie (type actuel : %s)."
            ) % (self.type_OF or "?"))
        if self.state not in ("pret_livrer", "cq_final"):
            raise UserError(_(
                "Action 'Créer la livraison' disponible seulement quand le "
                "dossier est en state 'pret_livrer' (state actuel : %s)."
            ) % self.state)

        # Idempotence : si picking outgoing déjà créé pour ce dossier, on le rouvre.
        existing = self.picking_ids.filtered(
            lambda p: p.picking_type_id.code == "outgoing"
            and p.state not in ("done", "cancel")
        )[:1]
        if existing:
            return self._action_open_picking(existing) if hasattr(self, "_action_open_picking") else {
                "type": "ir.actions.act_window",
                "res_model": "stock.picking",
                "res_id": existing.id,
                "view_mode": "form",
                "target": "current",
            }

        company = self.company_id or self.env.company

        # v19.0.38.135.0 (spec Augustin) — Source résolue DYNAMIQUEMENT plus bas
        # (après identification du moteur) = emplacement RÉEL du moteur
        # reconditionné. Le câblage statique précédent partait de
        # `engine_location_ready_to_deliver_id` (dock « Prêt à livrer ») où le
        # moteur n'arrivait jamais → livraison bloquée. cf bloc « Source
        # dynamique » ci-dessous.

        # Picking type : Livraison moteur reconditionné (DLV-MOT).
        picking_type = self.env.ref(
            "octavize_check_engine.picking_type_refurbished_motor_delivery",
            raise_if_not_found=False,
        )
        if not picking_type:
            picking_type = self.env["stock.picking.type"].search([
                ("code", "=", "outgoing"),
                ("warehouse_id.company_id", "=", company.id),
            ], limit=1)
        if not picking_type:
            raise UserError(_(
                "Aucun type de picking outgoing trouvé pour la société %s."
            ) % company.display_name)

        # Destination : Customers (depuis picking_type ou fallback natif).
        dest_location = picking_type.default_location_dest_id or self.env.ref(
            "stock.stock_location_customers", raise_if_not_found=False,
        )
        if not dest_location:
            raise UserError(_(
                "Emplacement Customers introuvable pour la livraison Matching."
            ))

        # Moteur à livrer : lot moteur (VIN) de l'OF refurbish du dossier (= le
        # moteur reconditionné, réassemblé sur le MÊME VIN). Fallback : self.lot_id
        # (moteur reçu, identique en MATCHING car single lot préservé).
        # v19.0.38.24.0 (drop mrp) : production.lot_producing_ids (M2M mrp) →
        # engine.refurbish.order.lot_id (M2O).
        # v19.0.38.256.0 — carrier (pas le dernier sous-OF, O2M id desc).
        production = self._engine_carrier_ofs()[:1]
        motor_lot = (
            (production and production.lot_id)
            or self.lot_id
            or False
        )
        product = (motor_lot and motor_lot.product_id) or (
            production and production.refurbished_product_id
        )
        if not product:
            raise UserError(_(
                "Aucun produit moteur identifié sur le dossier ou sa MO."
            ))

        # v19.0.38.135.0 (spec Augustin) — Source DYNAMIQUE = emplacement RÉEL du
        # moteur. Le rangement post-fab (Fabrication → Stock moteurs
        # reconditionnés) est laissé EN ATTENTE de validation magasin. Deux cas :
        #   • magasin a validé → moteur en Stock recond → on livre de là ;
        #   • pas encore validé → moteur encore en Fabrication → on ANNULE le
        #     rangement en attente (libère la réservation) et on livre
        #     directement depuis la fabrication (court-circuit voulu).
        recond = company._get_engine_reconditioned_location()
        pending_putaway = self.picking_ids.filtered(
            lambda p: p.picking_type_id.code == "internal"
            and p.state not in ("done", "cancel")
            and recond and p.location_dest_id.id == recond.id
        )
        if pending_putaway:
            pending_putaway.action_cancel()
        src_location = self._engine_resolve_motor_stock_location(
            product, motor_lot, company,
        )
        if not src_location:
            raise UserError(_(
                "Moteur introuvable en stock interne pour le dossier %s : "
                "impossible de déterminer l'emplacement de départ de la "
                "livraison (vérifie que le moteur a bien été réassemblé)."
            ) % (self.ref or self.name or self.id))

        # Partner livraison = celui du dossier (ou shipping si renseigné).
        partner = (
            getattr(self, "partner_shipping_id", False)
            or self.partner_id
            or False
        )

        sale_order = self.sale_order_ids.filtered(
            lambda o: o.state in ("sale", "done")
        )[:1]
        if not sale_order:
            sale_order = self.sale_order_ids[:1]

        origin = _("Matching delivery - %s") % (self.ref or self.name or self.id)

        # v19.0.31.0.50 : pose company_id explicite + with_company() pour que
        # picking_type/sequence/defaults soient résolus dans la company du dossier
        # (sinon crash _check_company si self.env.company ≠ dossier.company_id).
        picking_vals = {
            "picking_type_id": picking_type.id,
            "location_id": src_location.id,
            "location_dest_id": dest_location.id,
            "partner_id": partner.id if partner else False,
            "origin": origin,
            "dossier_id": self.id,
            "type_OF": "MATCHING",
            "move_type": "direct",
            "company_id": company.id,
        }
        if sale_order:
            picking_vals["sale_id"] = sale_order.id

        picking = self.env["stock.picking"].with_company(company).with_context(
            default_move_type="direct",
        ).create(picking_vals)

        self.env["stock.move"].with_company(company).create({
            "product_id": product.id,
            "product_uom": product.uom_id.id,
            "product_uom_qty": 1.0,
            "location_id": src_location.id,
            "location_dest_id": dest_location.id,
            "picking_id": picking.id,
            "origin": origin,
            "company_id": company.id,
        })

        if motor_lot:
            picking.lot_id = motor_lot.id

        try:
            picking.action_confirm()
            picking.action_assign()
        except Exception as exc:  # noqa: BLE001 - defensive, ne pas bloquer le flow
            _logger.warning(
                "Matching delivery picking %s : confirm/assign raised %s.",
                picking.name, exc,
            )

        self.message_post(
            body=_(
                "Livraison Matching créée : %(name)s "
                "(moteur %(prod)s%(lot)s)."
            ) % {
                "name": picking.name,
                "prod": product.display_name,
                "lot": (
                    _(" lot %s") % motor_lot.display_name
                    if motor_lot else ""
                ),
            },
            message_type="comment",
            subtype_xmlid="mail.mt_note",
        )
        return {
            "type": "ir.actions.act_window",
            "name": _("Livraison moteur"),
            "res_model": "stock.picking",
            "res_id": picking.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_deliver(self):
        """T9 acté 2026-05-06 : bouton 'Livrer le moteur' sur dossier MATCHING.

        Visible quand state='pret_livrer'. Valide le picking outgoing
        (livraison client) + transitionne motor.statut → LIVR + dossier.state → livre.

        v19.0.31.0.20 (2026-05-23) : si aucun picking outgoing n'existe encore
        sur le dossier, on en crée un à la volée via
        `action_create_delivery_picking_matching` avant de valider. Ça évite
        de bloquer le flow Matching (qui n'avait pas de génération auto
        de picking livraison, contrairement à ES / Usinage).
        """
        self.ensure_one()
        if self.state not in ("pret_livrer", "cq_final"):
            raise UserError(_(
                "Action 'Livrer' disponible seulement quand le dossier est "
                "en state 'pret_livrer' (state actuel : %s)."
            ) % self.state)
        # Valide le picking outgoing si présent
        outgoing = self.picking_ids.filtered(
            lambda p: p.picking_type_id.code == "outgoing"
            and p.state in ("assigned", "confirmed")
        )[:1]
        # v19.0.31.0.20 : auto-create si absent (cas Matching).
        # v19.0.38.179.0 (Inc 0bis) : étendu à GARANTIE (même livraison moteur).
        if not outgoing and self.type_OF in ("MATCHING", "GARANTIE"):
            self.action_create_delivery_picking_matching()
            outgoing = self.picking_ids.filtered(
                lambda p: p.picking_type_id.code == "outgoing"
                and p.state in ("assigned", "confirmed")
            )[:1]
        # v19.0.38.267.0 — ES : le moteur livré vient du STOCK RECOND (pas du
        # dossier) ; le picking est créé par _create_es_delivery_picking
        # (idempotent, assigne le lot réservé). Avant : aucun outgoing → le
        # dossier passait « livré » SANS rien expédier (vécu E2E nuit, ES/0027).
        elif not outgoing and self.type_OF == "ES":
            self._create_es_delivery_picking()
            outgoing = self.picking_ids.filtered(
                lambda p: p.picking_type_id.code == "outgoing"
                and p.state in ("assigned", "confirmed")
            )[:1]
        if outgoing:
            # v19.0.37.33.0 : NE PLUS avaler l'erreur ni forcer 'livré'.
            # button_validate peut (a) renvoyer une action wizard (transfert
            # immédiat / backorder) → on la PROPAGE pour que le préparateur la
            # complète ; (b) lever une erreur → on la laisse remonter. On ne
            # passe 'livré' QUE si le picking est réellement 'done' (avant, le
            # dossier affichait 'Livré' alors que rien n'était expédié).
            result = outgoing.with_context(skip_backorder=True).button_validate()
            if isinstance(result, dict) and result.get("type"):
                return result
            if outgoing.state != "done":
                raise UserError(_(
                    "La livraison n'a pas pu être validée (transfert %s en état "
                    "%s). Vérifie la réservation puis relance la livraison."
                ) % (outgoing.name, outgoing.state))
        # v3.11.17 : source de vérité = dossier.state (le moteur n'a plus de
        # statut métier propre).
        self.write({"state": "livre"})
        return {"type": "ir.actions.client", "tag": "reload"}

    def action_view_documents(self):
        """Ouvre l'app Documents Enterprise native dans le folder du dossier.

        Navigation directe vers la kanban Documents Enterprise (avec
        sidebar workspaces, preview overlay PDF, recherche, etc.) en
        pré-sélectionnant le folder du dossier moteur via
        searchpanel_default_folder_id.
        """
        self.ensure_one()
        folder = self._ensure_documents_folder()
        if not folder:
            return False
        # v3.25-aa : ajout `views` explicite (sans ça, Odoo 19 peut ignorer
        # le context searchpanel_default_folder_id et ouvrir la kanban sur le
        # workspace racine au lieu du folder du dossier).
        return {
            "type": "ir.actions.act_window",
            "name": _("Documents"),
            "res_model": "documents.document",
            "views": [[False, "kanban"], [False, "list"]],
            "view_mode": "kanban,list",
            "domain": [("folder_id", "=", folder.id)],
            "context": {
                "searchpanel_default_folder_id": folder.id,
                "default_folder_id": folder.id,
            },
            "target": "current",
        }

    @api.depends("piece_ids.state", "type_OF")
    def _compute_all_pieces_repaired(self):
        for rec in self:
            if rec.type_OF != "USINAGE" or not rec.piece_ids:
                rec.all_pieces_repaired = False
                continue
            rec.all_pieces_repaired = all(
                p.state in ("repaired", "hs_returned") for p in rec.piece_ids
            )

    def _compute_days_at_state(self):
        """Calcule le nombre de jours depuis le dernier changement de l'état.

        La date est stockee dans `state_entered_at` pour eviter de relire
        le chatter a chaque ouverture du dashboard.
        """
        now = fields.Datetime.now()
        for rec in self:
            ref_date = rec.state_entered_at or rec.create_date
            if not ref_date:
                rec.days_at_state = 0
                continue
            delta = (now - ref_date).days
            rec.days_at_state = max(delta, 0)

    def action_unblock(self):
        """v3.10 (2026-05-08) — Reset manuel is_blocked depuis la fiche."""
        for rec in self:
            rec.write({"is_blocked": False, "block_reason": False})
            rec.message_post(
                body=_("Point bloquant levé manuellement par %s.") % self.env.user.name,
                subtype_xmlid="mail.mt_note",
            )
        return True

    @api.model
    def _cron_check_blocked_dossiers(self):
        """v3.10 (2026-05-08) — Cron horaire : auto-flag is_blocked sur les
        dossiers en stagnation.

        Cas 1 : pas d'action depuis plus de 48h (write_date < now - 48h)
                AND state pas terminal AND is_blocked déjà False.
        Cas 2 : en state='attente_client' depuis plus de 48h
                (state_entered_at < now - 48h) AND is_blocked False.

        Reset manuel : l'utilisateur peut décocher is_blocked depuis la fiche.
        """
        now = fields.Datetime.now()
        threshold_48h = now - timedelta(hours=48)
        terminal_states = ["livre", "archive", "refuse"]

        # Cas 1 : pas d'action depuis 48h
        inactive = self.search([
            ("state", "not in", terminal_states),
            ("write_date", "<", threshold_48h),
            ("is_blocked", "=", False),
            ("active", "=", True),
        ])
        for rec in inactive:
            rec.write({
                "is_blocked": True,
                "block_reason": _("Pas d'action depuis plus de 48h"),
            })
            rec.message_post(
                body=_("⚠ Point bloquant détecté : pas d'action depuis "
                       "plus de 48 heures."),
                subtype_xmlid="mail.mt_note",
            )

        # Cas 2 : en attente_client depuis 48h
        waiting = self.search([
            ("state", "=", "attente_client"),
            ("state_entered_at", "<", threshold_48h),
            ("is_blocked", "=", False),
            ("active", "=", True),
        ])
        for rec in waiting:
            rec.write({
                "is_blocked": True,
                "block_reason": _("Sans réponse client depuis plus de 48h"),
            })
            rec.message_post(
                body=_("⚠ Point bloquant détecté : sans réponse client "
                       "depuis plus de 48 heures."),
                subtype_xmlid="mail.mt_note",
            )

        _logger.info(
            "v3.10 : cron points bloquants — %s dossiers inactifs 48h, "
            "%s dossiers attente_client 48h.",
            len(inactive), len(waiting),
        )
        return True

    @api.depends("delai_deadline", "state", "type_OF", "date_reception", "create_date")
    def _compute_delai_remaining(self):
        # v38.141 : les seuils orange/rouge ne sont plus codés en dur (20 %).
        # Ils viennent des % paramétrables sur la société (Réglages > Délais par
        # type d'OF) : orange à warning_pct du délai consommé, rouge à danger_pct.
        now = fields.Datetime.now()
        terminal_states = {"livre", "archive", "refuse"}
        for rec in self:
            if rec.state in terminal_states or not rec.delai_deadline:
                rec.delai_jours_restants = 0
                rec.delai_status = "on_track"
                continue
            company = rec.company_id or self.env.company
            warning_pct = company.engine_dashboard_delay_warning_pct or 80
            danger_pct = company.engine_dashboard_delay_danger_pct or 100
            rec.delai_jours_restants = (rec.delai_deadline - now).days
            anchor = rec.date_reception or rec.create_date
            window = (rec.delai_deadline - anchor).total_seconds() if anchor else 0
            consumed_pct = (
                (now - anchor).total_seconds() / window * 100
                if anchor and window > 0 else 0
            )
            if consumed_pct >= danger_pct:
                rec.delai_status = "overdue"
            elif consumed_pct >= warning_pct:
                rec.delai_status = "warning"
            else:
                rec.delai_status = "on_track"

    def _search_delai_status(self, operator, value):
        """Permet de filtrer sur delai_status (champ calculé non stocké) depuis
        la barre de recherche native Odoo.

        v19.0.36.52.0 — réutilise le compute réel (filtered) plutôt que de
        ré-encoder l'algèbre de domaine du seuil « warning » (20 % du délai,
        par type_OF). engine.dossier est un volume modéré → coût négligeable et
        résultat garanti cohérent avec les KPIs/cartes.
        """
        if operator in ("=", "!="):
            wanted = {value}
            negate = operator == "!="
        elif operator in ("in", "not in"):
            wanted = set(value or [])
            negate = operator == "not in"
        else:
            # Opérateur non géré → pas de contrainte (laisse passer tout).
            return []
        candidates = self.with_context(active_test=False).search([])
        matched = candidates.filtered(
            lambda d: (d.delai_status in wanted) != negate
        )
        return [("id", "in", matched.ids)]

    # ─── Constraints ────────────────────────────────────────────────
    @api.model
    def _default_workshop_company(self):
        """Default company_id : CHECK ENGINE en priorité, sinon première company
        avec ``engine_workshop_enabled=True``.

        v19.0.31.0.43 : module MONO-COMPANY (CHECK ENGINE). Tous les dossiers
        + records dérivés (SO, MO, picking) doivent être sur la company CHKEN
        pour éviter les crossovers avec les picking_types / BOMs / locations
        CHKEN. Même si l'utilisateur a env.company=F-SAS, on bascule sur CHKEN.

        Fallback (cas inattendu où CHKEN n'existe pas) : 1ère company workshop.
        """
        chken = self.env["res.company"].search([("name", "=", "CHECK ENGINE")], limit=1)
        if chken and chken.engine_workshop_enabled:
            return chken
        return self.env["res.company"].search(
            [("engine_workshop_enabled", "=", True)],
            limit=1, order="id",
        ) or self.env.company

    @api.constrains("company_id")
    def _check_company_workshop_enabled(self):
        for rec in self:
            if rec.company_id and not rec.company_id.engine_workshop_enabled:
                raise ValidationError(_(
                    "Le dossier ne peut pas être affecté à la société '%(c)s' "
                    "car son atelier moteur n'est pas activé. Choisir une "
                    "société avec 'CHECK ENGINE activé' coché.",
                    c=rec.company_id.name,
                ))

    @api.constrains("type_OF")
    def _check_type_of_immutable(self):
        for rec in self:
            if not rec.id:
                continue
            origin = rec._origin
            if origin and origin.type_OF and origin.type_OF != rec.type_OF:
                raise ValidationError(
                    _("Le type d'OF ne peut pas être modifié après création.")
                )

    @api.constrains("type_OF", "motor_serie_id")
    def _check_motor_serie_required(self):
        # USI-A1 (2026-05-29) : USINAGE = pièces seules, jamais de moteur
        # source → motor_serie_id non requis (comme GARANTIE legacy). Le champ
        # est aussi masqué côté form pour USINAGE.
        for rec in self:
            if rec.type_OF not in ("GARANTIE", "USINAGE") and not rec.motor_serie_id:
                raise ValidationError(
                    _("Le type de moteur est obligatoire pour un dossier %(type)s.",
                      type=rec.type_OF)
                )

    # ─── Sequence helpers ───────────────────────────────────────────
    def _get_motor_code(self, vals=None):
        """Return short motor series code for ref formatting.

        Format cible : code constructeur nu (ex '97.01', '58'), sans préfixe
        marque ('M' pour Porsche, 'B' pour BMW…). Le préfixe marque est strippé
        via _MOTOR_CODE_RE qui matche `<lettre><nombre>` et capture le nombre.

        Priorité :
        1. `motor_model_id.default_code` (variant — ex 'M97.01').
        2. `motor_serie_id.default_code` (template — ex 'M97').
        3. Regex sur `motor_serie_id.name` (ex 'Moteur M97.01' → '97.01').
        4. Slug alphanum du name en dernier recours.
        """
        def _strip_brand_prefix(code):
            if not code:
                return code
            match = _MOTOR_CODE_RE.fullmatch(code.strip())
            return match.group(1) if match else code

        # 1. Variant (motor_model_id) en priorité
        product = None
        if vals and vals.get("motor_model_id"):
            product = self.env["product.product"].browse(vals["motor_model_id"])
        elif self.motor_model_id:
            product = self.motor_model_id
        if product and product.default_code:
            return _strip_brand_prefix(product.default_code)

        # 2. Template (motor_serie_id) en fallback
        tmpl = None
        if vals and vals.get("motor_serie_id"):
            tmpl = self.env["product.template"].browse(vals["motor_serie_id"])
        elif self.motor_serie_id:
            tmpl = self.motor_serie_id
        if not tmpl:
            return "NA"
        if tmpl.default_code:
            return _strip_brand_prefix(tmpl.default_code)

        # 3. Regex sur name (ex 'Moteur M97.01' → '97.01').
        match = _MOTOR_CODE_RE.search(tmpl.name or "")
        if match:
            return match.group(1)

        # 4. Slug du name en dernier recours
        return "".join(c for c in (tmpl.name or "") if c.isalnum()).upper()[:8] or "NA"

    # v3.11.17 (2026-05-09) : DROP COMPLET de statut_metier_id (décision client).
    # Les méthodes _statut_for_state / _sync_statut_from_state /
    # _sync_state_from_statut / default_get(statut_metier_id) ont été
    # supprimées. La source de vérité unique est désormais `state`.

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("ref", _("Nouveau")) == _("Nouveau"):
                type_of = vals.get("type_OF")
                seq_code = SEQ_CODE_BY_TYPE.get(type_of)
                if seq_code:
                    seq = self.env["ir.sequence"].next_by_code(seq_code) or "0001"
                    motor_code = self._get_motor_code(vals)
                    year = fields.Date.today().year
                    prefix = PREFIX_BY_TYPE.get(type_of, "DOSS")
                    vals["ref"] = f"{prefix}/{motor_code}/{year}/{seq}"
            if not vals.get("business_priority") and vals.get("type_OF"):
                vals["business_priority"] = BUSINESS_PRIORITY_BY_TYPE.get(
                    vals["type_OF"], "4"
                )
        records = super().create(vals_list)
        # v3.12.18 (2026-05-10) : DROP de l'appel _ensure_diagnostic_production
        # ici. Les MO/RO se créent désormais UNIQUEMENT à la planification de
        # la réception (engine.plan.reception.wizard.action_confirm). Cf
        # décision user : pas de création prématurée à la saisie du dossier.
        return records

    # ─── Lien réclamation garantie (Lot F, v19.0.38.169.0) ──────────
    def _link_to_warranty_claim(self):
        """Rattache ce dossier GARANTIE à une réclamation client (RMA).

        ADDITIF / idempotent. Pour un dossier GARANTIE non encore rattaché,
        get-or-create une réclamation pour le couple (client, moteur) et y
        lie le dossier. Appelé explicitement à l'ouverture du dossier garantie
        (engine.warranty.open.wizard), JAMAIS dans un compute.

        Garde-fous :
        - no-op si type_OF != GARANTIE (la réclamation ne concerne que la garantie) ;
        - no-op si warranty_claim_id déjà posé (idempotent) ;
        - no-op si pas de client (pas de clé de regroupement pertinente).
        """
        Claim = self.env["engine.guarantee.claim"]
        for dossier in self:
            if dossier.type_OF != "GARANTIE" or dossier.warranty_claim_id:
                continue
            if not dossier.partner_id:
                continue
            domain = [
                ("partner_id", "=", dossier.partner_id.id),
                ("company_id", "=", (dossier.company_id or self.env.company).id),
                ("state", "in", ("new", "approved")),
            ]
            # Regroupement par moteur si on a un lot ; sinon par client seul.
            if dossier.lot_id:
                domain.append(("lot_id", "=", dossier.lot_id.id))
            else:
                domain.append(("lot_id", "=", False))
            claim = Claim.search(domain, order="id desc", limit=1)
            if not claim:
                origin = (
                    dossier.original_dossier_id
                    or dossier.engine_warranty_origin_dossier_id
                )
                claim = Claim.create({
                    "partner_id": dossier.partner_id.id,
                    "lot_id": dossier.lot_id.id if dossier.lot_id else False,
                    "origin_dossier_id": origin.id if origin else False,
                    "symptom_description": dossier.symptom_description,
                    "company_id": (dossier.company_id or self.env.company).id,
                })
            dossier.warranty_claim_id = claim.id
        return True

    # ─── State synchronisation ──────────────────────────────────────
    def _sync_state_from_motor(self):
        """v3.11.17 (2026-05-09) : DROP _sync_state_from_motor.

        Avant, on relisait `motor.statut_metier_id` pour propager au dossier.
        Source de vérité unique = `dossier.state` (drop complet du M2O statut).
        Méthode conservée comme no-op pour ne pas casser les éventuels appels
        residuels (write hook, scan handlers). Sera retirée en v3.12.
        """
        return  # noop

    def _create_attente_client_activity(self):
        """Cree une activite a faire pour le commercial gestionnaire :
        reprendre la main sur le devis + envoyer au client + demander accord.
        """
        self.ensure_one()
        if not self.user_id:
            return
        # Eviter de creer un doublon si une activite identique existe deja
        existing = self.env["mail.activity"].search([
            ("res_model", "=", "engine.dossier"),
            ("res_id", "=", self.id),
            ("user_id", "=", self.user_id.id),
            ("summary", "=ilike", "%accord client%"),
            ("date_done", "=", False),
        ], limit=1)
        if existing:
            return
        activity_type = self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
        self.env["mail.activity"].create({
            "res_model_id": self.env["ir.model"]._get_id("engine.dossier"),
            "res_id": self.id,
            "activity_type_id": activity_type.id if activity_type else False,
            "summary": _("Pré-OF en attente d'accord client"),
            "note": _(
                "Le diagnostic est terminé pour le moteur %s. "
                "Reprenez la main sur le devis %s : enrichissez les "
                "lignes (services + pièces à remplacer + opérations "
                "d'usinage), envoyez le devis mis à jour au client "
                "et obtenez son accord. Une fois l'accord reçu, "
                "cliquez sur 'Accord client : démarrer le reconditionnement' "
                "depuis le dossier."
            ) % (
                self.lot_id.name if self.lot_id else "?",
                self.sale_order_ids[:1].name if self.sale_order_ids else "(aucun devis)",
            ),
            "user_id": self.user_id.id,
            "date_deadline": fields.Date.today(),
        })

    def _notify_to_plan(self):
        """v3.11.32 (2026-05-09) — Marque le dossier comme "à planifier" en
        postant un message chatter visible et en créant une activité
        mail.activity (Todo) pour le directeur de production.

        v19.0.38.173.0 (Augustin 2026-06-09) — déclencheur déplacé :
        - MATCHING / GARANTIE : à l'ACCORD CLIENT (action_validate_pre_of,
          transition attente_client→sablage). On ne peut planifier la timeline
          atelier qu'une fois le diagnostic validé par le client (le scope réel
          des opérations — rectifs requises — n'est connu qu'au Go).
        - USINAGE / ES : à la planification de la réception (pas de gate Go ;
          le commercial planifie dès l'arrivée des pièces / du moteur).
        Avant : déclenché pour tous à la réception (décision 2026-05-09,
        révisée car la timeline n'a de sens qu'après le Go pour les flux
        diagnostic).
        """
        self.ensure_one()
        existing = self.env["mail.activity"].search([
            ("res_model", "=", "engine.dossier"),
            ("res_id", "=", self.id),
            ("summary", "=like", "À planifier%"),
            ("user_id", "=", self.user_id.id if self.user_id else self.env.user.id),
        ], limit=1)
        if existing:
            return
        # v3.25-z : Markup pour rendre l'HTML + mt_note (note interne,
        # jamais envoyée par mail au client).
        from markupsafe import Markup
        body = Markup(_(
            "<strong>Dossier à planifier</strong>. Saisir les dates atelier "
            "dans le dashboard <em>Dir. prod. → À planifier</em> en regardant "
            "la charge sur le Gantt."
        ))
        self.message_post(
            body=body,
            subject=_("À planifier"),
            message_type="comment",
            subtype_xmlid="mail.mt_note",
        )
        try:
            todo_act_type = self.env.ref("mail.mail_activity_data_todo")
            self.env["mail.activity"].create({
                "res_model_id": self.env["ir.model"]._get("engine.dossier").id,
                "res_id": self.id,
                "activity_type_id": todo_act_type.id,
                "summary": _("À planifier"),
                "note": body,
                "user_id": (self.user_id or self.env.user).id,
            })
        except Exception as e:
            _logger.warning(
                "v3.11.32 : impossible de créer l'activité 'À planifier' "
                "sur dossier %s : %s", self.name, e,
            )

    def write(self, vals):
        # v3.11.17 (2026-05-09) : DROP des sync calls _sync_statut_from_state /
        # _sync_state_from_statut / _sync_state_from_motor (drop statut_metier_id).
        if "state" in vals and "state_entered_at" not in vals:
            vals = dict(vals, state_entered_at=fields.Datetime.now())
        res = super().write(vals)
        # v3.12.21 (2026-05-10) : si le client refuse (no go), annule les
        # MO/RO non encore commencés (Sablage, Assemblage, Rectif, voire
        # Diagnostic si pas démarré). Couvre Matching / ES / Garantie d'un
        # coup. Les MO/RO en `progress`/`done` restent en l'état.
        if vals.get("state") == "refuse":
            for rec in self:
                rec._cancel_pending_ops_on_no_go()
        # v3.25-a (2026-05-15) : déclenche la génération auto des documents
        # configurés (engine.document.template avec trigger_event=
        # dossier_state et trigger_value=<nouveau state>). Le générateur
        # range les PDF dans le folder Documents du dossier moteur via
        # un savepoint Postgres isolé — n'impacte pas la transaction write.
        if vals.get("state"):
            Generator = self.env.get("engine.document.generator")
            if Generator is not None:
                for rec in self:
                    Generator.sudo().trigger("dossier_state", rec)
        # v3.12.34 (2026-05-10) : DROP du bloc `planned_keys` (legacy v3.11.x).
        # Les 8 dates dossier + 8 opérateurs ont été dropés ; le dir prod
        # planifie via le Gantt natif qui écrit directement sur les MO/WO/RO.
        return res

    # v19.0.38.173.0 (Augustin 2026-06-09) — DROP du trio
    # _notify_review_timeline / _notify_review_timeline_overdue /
    # _create_review_timeline_activity (activité « Revoir la timeline atelier »
    # créée à la réception physique / accord client retardé). La planification
    # de la timeline est désormais UNIQUE et déclenchée à l'accord client
    # (cf _notify_to_plan appelé depuis action_validate_pre_of) — plus de
    # double notion « à planifier » + « à revoir ».

    def _close_to_plan_activity(self):
        """v3.11.42 (2026-05-09) — Marque comme done l'activité "À planifier"
        quand le dir prod a fini de saisir les dates.

        v19.0.38.173.0 — ferme aussi toute activité "timeline atelier" héritée
        (ancien flux pré-accord-client) restée ouverte sur des dossiers en
        cours, par sécurité.
        """
        self.ensure_one()
        activities = self.env["mail.activity"].search([
            ("res_model", "=", "engine.dossier"),
            ("res_id", "=", self.id),
            "|",
            ("summary", "=like", "À planifier%"),
            ("summary", "ilike", "timeline atelier"),
        ])
        if activities:
            try:
                activities.action_feedback(feedback="Planification validée par le dir. prod.")
            except Exception:
                # Fallback si action_feedback indisponible (sig changée
                # entre versions Odoo) — unlink direct.
                activities.unlink()

    def action_acknowledge_planning_no_change(self):
        """v3.11.85 (2026-05-09) — Le directeur de production confirme que
        la planification est OK telle quelle. Ferme les activités liées.
        v3.12.34 (2026-05-10) : drop référence `_advance_state_on_planning_complete`
        (lui-même dropé car basé sur atelier_dates_complete legacy).
        """
        for rec in self:
            rec._close_to_plan_activity()
            review_activities = self.env["mail.activity"].search([
                ("res_model", "=", "engine.dossier"),
                ("res_id", "=", rec.id),
                ("summary", "ilike", "timeline atelier"),
            ])
            if review_activities:
                try:
                    review_activities.action_feedback(
                        feedback="Timeline atelier validée sans changement.",
                    )
                except Exception:
                    review_activities.unlink()
        return True

    def get_planification_payload(self):
        """v3.12.9 (2026-05-10) — Payload dynamique pour la page custom
        "Planifier le dossier". Retourne 1 ligne par MO/WO/RO/picking réel
        du dossier, ordonnée chronologiquement workflow.

        Replace le mode hardcoded 8 dates dossier — supporte N RO Rectif
        (selon BOM) et tout futur moteur sans modif code.
        """
        self.ensure_one()
        operations = []
        # v3.13.0 — 1 seule MO avec routing 4 WO. Ordre = operation_id.sequence.
        active_prod = self.production_ids.filtered(
            lambda p: p.state not in ("done", "cancel")
        )
        # v3.12.17 (2026-05-10) : on retourne la date d'une opération UNIQUEMENT
        # si le slot planning lié est `published`. Tant que `draft`, la carte
        # affiche "À planifier" et force le dir prod à valider.
        # SAUF si une activité de review est ouverte sur le dossier — dans ce
        # cas on force "À planifier" pour TOUS les slots, publiés ou non.
        force_replan = bool(self.env["mail.activity"].search_count([
            ("res_model", "=", "engine.dossier"),
            ("res_id", "=", self.id),
            ("summary", "like", "Revoir la timeline atelier%"),
        ]))
        for wo in active_prod.operation_ids.sorted(
            lambda w: (w.sequence or 100, w.id)
        ):
            # v19.0.38.24.0 (drop mrp) — l'opération porte directement
            # sequence/name (plus de wo.operation_id routing mrp) ; l'opérateur
            # est wo.user_id (plus d'employee_id/employee_assigned_ids).
            employee = wo.user_id
            # v3.12.17 : date affichée si slot lié est `published` (et pas
            # de review forcé sur le dossier).
            slot_published = bool(wo.planning_slot_ids.filtered(
                lambda s: s.state == "published"
            )) if "planning_slot_ids" in wo._fields else False
            date_str = (
                fields.Datetime.to_string(wo.date_start)
                if wo.date_start and slot_published and not force_replan
                else False
            )
            # v3.13.0 — step_kind dérivé du nom d'opération (utilisé pour
            # l'insertion des RO Rectif après le WO Sablage).
            op_name = (wo.name or "").lower()
            if "sablage" in op_name:
                step_kind = "sablage"
            elif "valorisation" in op_name or "démontage" in op_name or "demontage" in op_name:
                step_kind = "valorisation"
            elif "fabrication" in op_name or "assemblage" in op_name or "remontage" in op_name:
                step_kind = "fabrication"
            elif "cq" in op_name or "contrôle" in op_name or "controle" in op_name:
                step_kind = "cq_final"
            else:
                step_kind = "autre"
            operations.append({
                "model": "engine.refurbish.operation",
                "id": wo.id,
                "label": wo.name or "WO",
                "workcenter_id": wo.workcenter_id.id,
                "workcenter_name": wo.workcenter_id.name,
                "date_start": date_str,
                "employee_id": employee.id if employee else False,
                "employee_name": employee.name if employee else False,
                "state": wo.state,
                "step_kind": step_kind,
            })
        # v3.23-t (2026-05-14) : DROP de la branche RO Rectif. Les WO Rectif
        # sont désormais des mrp.workorder dans la MO unique (boucle WO
        # ci-dessus les inclut automatiquement via is_rectif_workorder=True).
        # 3. Picking livraison (outgoing)
        delivery = self.picking_ids.filtered(
            lambda p: p.picking_type_id.code == "outgoing"
            and p.state not in ("done", "cancel")
        )[:1]
        if delivery:
            operations.append({
                "model": "stock.picking",
                "id": delivery.id,
                "label": _("Livraison"),
                "workcenter_name": _("Livraison"),
                "date_start": fields.Datetime.to_string(delivery.scheduled_date) if delivery.scheduled_date else False,
                "employee_id": False,
                "employee_name": False,
                "state": delivery.state,
                "step_kind": "livraison",
            })
        # Liste employés (pour selects)
        employees = self.env["hr.employee"].search_read(
            [("active", "=", True)], ["id", "name"], order="name"
        )
        # v3.12.10 (2026-05-10) : flag d'activité de review en cours.
        # Le bouton "Pas de changement nécessaire" ne s'affiche que si le
        # dir prod est en train de faire un review (post-réception ou
        # post-accord client retardé). Pas à la planif initiale.
        has_review = bool(self.env["mail.activity"].search_count([
            ("res_model", "=", "engine.dossier"),
            ("res_id", "=", self.id),
            ("summary", "like", "Revoir la timeline atelier%"),
        ]))
        return {
            "dossier": {
                "id": self.id,
                "name": self.name,
                "ref": self.ref or "",
                "type_OF": self.type_OF,
                "state": self.state,
                "partner_name": self.partner_id.display_name if self.partner_id else "",
                "motor_name": self.motor_serie_id.name if self.motor_serie_id else "",
                "is_blocked": self.is_blocked,
                "date_reception_planned": fields.Datetime.to_string(self.date_reception_planned) if self.date_reception_planned else False,
                "has_pending_review": has_review,
            },
            "operations": operations,
            "employees": employees,
        }

    @staticmethod
    def _find_rectif_insert_index(operations):
        """v3.13.0 — index d'insertion pour les RO : après le dernier WO
        Sablage, avant le WO Fabrication."""
        for i in range(len(operations) - 1, -1, -1):
            if operations[i].get("step_kind") == "sablage":
                return i + 1
        return len(operations)

    def save_planification_payload(self, payload):
        """v3.12.9 — write les dates + employés sur les MO/WO/RO/picking
        depuis le payload édité par le user.

        payload = [{model, id, date_start, employee_id}, ...]
        """
        self.ensure_one()
        for op in payload:
            model = op.get("model")
            rec_id = op.get("id")
            if not model or not rec_id:
                continue
            try:
                rec = self.env[model].browse(rec_id).exists()
                if not rec:
                    continue
                vals = {}
                publish_slot = False
                if model == "engine.refurbish.operation":
                    if op.get("date_start") is not None:
                        vals["date_start"] = op["date_start"] or False
                        if op["date_start"]:
                            publish_slot = True
                    if op.get("employee_id") is not None:
                        # v19.0.38.24.0 (drop mrp) — opérateur = user_id (réel,
                        # par opération) ; plus d'employee_assigned_ids (mrp).
                        vals["user_id"] = op["employee_id"] or False
                # v3.23-t (2026-05-14) : DROP branche repair.order. Les
                # rectifs sont désormais des mrp.workorder (cf branche ci-dessus).
                elif model == "stock.picking":
                    if op.get("date_start") is not None:
                        vals["scheduled_date"] = op["date_start"] or False
                if vals:
                    rec.write(vals)
                # v3.12.17 (2026-05-10) : publier le slot lié pour matérialiser
                # "date validée par le dir prod". Le pill Gantt passe gris→vert.
                if publish_slot and "planning_slot_ids" in rec._fields:
                    slots = rec.planning_slot_ids.filtered(
                        lambda s: s.state == "draft"
                    )
                    if slots:
                        try:
                            slots.write({"state": "published"})
                        except Exception as e:
                            _logger.warning(
                                "v3.12.17 : publish slot %s échoué : %s",
                                slots.ids, e,
                            )
            except Exception as e:
                _logger.warning(
                    "v3.12.9 : save_planification_payload échec pour %s/%s : %s",
                    model, rec_id, e,
                )
        return True

    # v3.12.34 (2026-05-10) : DROP des méthodes legacy _propagate_planned_dates
    # (~170 lignes) et _sync_dossier_planning_slots (~55 lignes). Ces méthodes
    # propageaient les 8 dates dossier (date_*_planned) vers les MO/WO/RO/picking
    # et créaient des slots orphelins. Avec le workflow v3.12.x (Gantt natif),
    # le dir prod écrit directement sur les MO/WO/RO via les popups Gantt.

    @api.depends("refurbish_order_ids")
    def _compute_refurbish_order_count(self):
        for dossier in self:
            dossier.refurbish_order_count = len(dossier.refurbish_order_ids)

    def _engine_carrier_ofs(self):
        """v19.0.38.256.0 — OF(s) CARRIER du dossier : sans parent (les sous-OF
        rectif portent parent_refurbish_order_id) et hors usinage, triés id asc.

        `engine.refurbish.order._order = "id desc"` → un `production_ids[:1]`
        brut ramène le DERNIER sous-OF créé, PAS le carrier (vécu : carte
        Sablage du dashboard affichait REF/2026/0217 = sous-OF vilo au lieu du
        carrier REF/2026/0213 ; même racine que le bug appro Go v38.243).
        Toute résolution « l'OF du dossier » DOIT passer par ce helper.
        """
        self.ensure_one()
        return self.production_ids.filtered(
            lambda p: not p.parent_refurbish_order_id and not p.is_usinage
        ).sorted("id")

    def _ensure_refurbish_order(self):
        """v19.0.38.6.0 (R1 drop mrp) — Crée l'OF de reconditionnement CUSTOM du
        dossier (engine.refurbish.order), équivalent propriétaire de la MO carrier
        mrp. Idempotent. L'OF instancie ses opérations depuis engine.bom
        (décompose → sablage → rectif/kit → assemblage) à `action_confirm`, qui
        résout aussi chariot / propriétaire / lot depuis le dossier.

        Skippé si le moteur (motor_serie_id) n'est pas encore saisi ou si un OF
        actif existe déjà.

        Returns:
            engine.refurbish.order — l'OF (existant ou créé).
        """
        self.ensure_one()
        # v19.0.38.256.0 — carriers seulement : un sous-OF rectif actif ne doit
        # jamais être retourné comme « l'OF du dossier » (O2M triée id desc).
        active = self.refurbish_order_ids.filtered(
            lambda o: o.state != "cancel" and not o.parent_refurbish_order_id
            and not o.is_usinage
        )
        if active:
            return active.sorted("id")[:1]
        if not self.motor_serie_id:
            return self.env["engine.refurbish.order"]
        product = self.motor_model_id or self.motor_serie_id.product_variant_ids[:1]
        if not product:
            return self.env["engine.refurbish.order"]
        bom = self.env["engine.bom"]._engine_bom_find(
            product, company_id=self.company_id.id,
        )
        order = self.env["engine.refurbish.order"].create({
            "refurbished_product_id": product.id,
            "bom_id": bom.id if bom else False,
            "product_qty": 1.0,
            "workflow_type": (self.type_OF or "MATCHING").lower(),
            "lot_id": self.lot_id.id if self.lot_id else False,
            "owner_id": self.owner_id.id if self.owner_id else False,
            "dossier_id": self.id,
            "company_id": self.company_id.id,
        })
        order.action_confirm()
        return order

    def _ensure_diagnostic_production(self):
        """v3.13.0 (2026-05-11) — crée la mrp.production UNIQUE en draft si
        pas encore présente.

        Idempotent. Skippé si :
        - motor_serie_id absent (sera repris à la réception)
        - une MO existe déjà (state != done/cancel) sur ce dossier

        La MO unique porte le routing 4 WO via la BOM moteur (Valorisation +
        Sablage + Fabrication + CQ Final), avec dépendances séquentielles via
        operation_id.blocked_by_operation_ids.

        v19.0.33.0.87 (2026-05-25, Augustin) — USINAGE a son propre flux
        (cf _ensure_usinage_production) : MO sans BOM, product=Prestation
        Usinage (service), composants = piece_ids du dossier, WO Valo +
        Sablage + Rectif des sub-assemblies présents créés manuellement.
        """
        self.ensure_one()
        if self.type_OF == "USINAGE":
            return self._ensure_usinage_production()
        # v19.0.38.24.0 (drop mrp) — NEUTRALISÉ : l'OF de reconditionnement est
        # désormais l'OF refurbish custom (engine.refurbish.order), créé +
        # confirmé par _ensure_refurbish_order (idempotent ; instancie les
        # opérations depuis engine.bom). Cette méthode délègue pour préserver ses
        # appelants (wizard planif réception, bouton manuel). Le corps legacy
        # ci-dessous (création MO carrier mrp + _engine_seed_motor_routing +
        # _engine_filter_workorders_by_type_of + _compute_locations) est MORT
        # (jamais atteint) — retiré en F.
        return self._ensure_refurbish_order()
    # v19.0.37.14.0 (cluster refonte) — `_engine_create_carrier_workorders`
    # + constantes _ENGINE_CARRIER_WO_ROLES/_ENGINE_RECTIF_WO_ROLES SUPPRIMÉS :
    # la génération des WO est 100% NATIVE depuis le routing de la BOM (cf
    # _ensure_diagnostic_production ci-dessus). Plus de création depuis les steps.

    def _get_usinage_process_config(self):
        """v19.0.33.0.110 — retourne la config Process Usinage pour le moteur.

        Recherche `engine.usinage.process.config` actif sur motor_serie_id +
        company. Retourne recordset vide si aucun matching (fallback
        category_to_sub hardcodé).
        """
        self.ensure_one()
        if not self.motor_serie_id:
            return self.env["engine.usinage.process.config"]
        company = self.company_id or self.env.company
        return self.env["engine.usinage.process.config"].search([
            ("motor_serie_id", "=", self.motor_serie_id.id),
            ("company_id", "=", company.id),
            ("active", "=", True),
        ], limit=1)

    def _infer_usinage_subassembly(self, product):
        """Fallback sub-assembly inference (sans config). Categ (par XMLID, robuste
        aux renommages FR/EN) + name match. v19.0.38.x : matche les catégories cœur
        par xmlid (l'ancien match par NOM anglais ne matchait pas les libellés FR ;
        le fallback mots-clés du nom ci-dessous rattrapait, mais l'xmlid est fiable)."""
        if not product:
            return "other"
        xmlid_to_sub = {
            "octavize_check_engine.category_engine_block": "bloc",
            "octavize_check_engine.category_engine_head": "culasse",
            "octavize_check_engine.category_engine_crankshaft": "vilebrequin",
        }
        id_to_sub = {}
        for xmlid, sub in xmlid_to_sub.items():
            categ_ref = self.env.ref(xmlid, raise_if_not_found=False)
            if categ_ref:
                id_to_sub[categ_ref.id] = sub
        categ = product.categ_id
        while categ:
            if categ.id in id_to_sub:
                return id_to_sub[categ.id]
            categ = categ.parent_id
        name_keywords = {
            "culasse": "culasse", "bloc moteur": "bloc",
            "bloc-moteur": "bloc", "vilebrequin": "vilebrequin",
            "vilo": "vilebrequin", "crankshaft": "vilebrequin",
        }
        if product.name:
            name_lc = product.name.lower()
            for kw, sub in name_keywords.items():
                if kw in name_lc:
                    return sub
        return "other"

    def _ensure_usinage_production(self):
        """v19.0.38.201.0 (Inc L — usinage dans les zones) — 1 OF USINAGE par
        engine.dossier.piece, qui fait CIRCULER la pièce dans les zones atelier
        comme un moteur matching (réception → Valo → Sablage → Magasin → Rectif →
        livraison), au lieu de l'ancienne « rectif en place ».

        L'OF (engine.refurbish.order) décroche du moteur : `refurbished_product_id`
        = la PIÈCE elle-même, SANS BOM, `workflow_type='usinage'`, owner=client,
        `lot_id` = lot de la pièce (sérié à la réception). 3 WO TYPÉS, couplés à
        leur zone via le poste RÉEL (codes DEM/SABL/RECT) :
          1. Diagnostic (DEM, operation_type='decompose') — diag + CQ en zone Valo
          2. Sablage   (SABL, operation_type='sablage')
          3. Rectif    (RECT, operation_type='rectif') — verrou présence-zone

        Pas de WO « livraison » : le débouché = wizard de finalisation (livraison
        directe / rangement). Le discriminant métier de toute la branche usinage =
        `dossier.type_OF=='USINAGE'` (les handlers button_start/finish + le gate y
        sont scopés → 0 impact sur les flux moteur).

        Idempotent par pièce (skip si OF actif existe). Déclenché depuis le wizard
        de réception usinage, seul point où `piece.lot_id` est garanti posé.
        """
        self.ensure_one()
        if not self.piece_ids:
            return
        company = self.company_id or self.env.company
        config = self._get_usinage_process_config()

        Production = self.env["engine.refurbish.order"].with_company(company)
        Workorder = self.env["engine.refurbish.operation"]
        # v19.0.38.201.0 (Inc L — usinage dans les zones) — postes = les 4
        # engine.workcenter RÉELS, couplés 1:1 à leur ZONE de stock (DEM→Valo 214,
        # SABL→Sablage 215, RECT→Rectif 216). Les anciens codes VALO/SAND/LIVR/MONT
        # n'existent plus → l'ancienne version créait 0 WO et crashait au create
        # (champs OF inexistants type_OF/product_id/product_uom_id/sale_id +
        # is_rectif_workcenter). La pièce circule désormais zone à zone (mêmes
        # transitions que matching, scopées dossier.type_OF=='USINAGE').
        Workcenter = self.env["engine.workcenter"]
        wc_dem = Workcenter.search([
            ("code", "=", "DEM"), ("company_id", "=", company.id),
        ], limit=1)
        wc_sand = Workcenter.search([
            ("code", "=", "SABL"), ("company_id", "=", company.id),
        ], limit=1)
        wc_rect = Workcenter.search([
            ("code", "=", "RECT"), ("company_id", "=", company.id),
        ], limit=1)

        diag_picking_type = False
        if hasattr(company, "_get_engine_diagnostic_picking_type"):
            diag_picking_type = company._get_engine_diagnostic_picking_type()

        for piece in self.piece_ids:
            # Idempotence : skip si un OF actif existe déjà pour cette pièce.
            if piece.production_ids.filtered(
                lambda p: p.state not in ("cancel", "done")
            ):
                continue
            product = piece.product_id
            if not product:
                continue
            # La pièce DOIT avoir son lot (sérié à la réception) pour circuler en
            # zone + être surfacée au dashboard (filtre lot_id). Le point d'entrée
            # nominal = post-réception (wizard), où le lot est garanti posé.
            if not piece.lot_id:
                _logger.warning(
                    "[Inc L USINAGE] Pièce %s du dossier %s sans lot — OF non créé "
                    "(sera créé au passage post-réception).",
                    product.display_name, self.ref or self.id,
                )
                continue

            # Sous-ensemble + poste rectif : config dédiée si présente, sinon RECT.
            cfg_line = config._find_line_for_product(product) if config else False
            if cfg_line:
                sub_assembly = cfg_line.sub_assembly
                wc_rectif = cfg_line.rectif_workcenter_id or wc_rect
                rectif_label = cfg_line.description or (
                    _("Rectification %s") % sub_assembly
                )
            else:
                sub_assembly = self._infer_usinage_subassembly(product)
                wc_rectif = wc_rect
                rectif_label = _("Rectification %s") % sub_assembly

            # OF usinage : la PIÈCE est le produit, SANS BOM (livrée telle quelle),
            # owner=client, lot=pièce, workflow_type='usinage'. Le discriminant
            # métier reste dossier.type_OF=='USINAGE' (workflow_type sert au routing
            # par poste serves_*).
            vals = {
                "refurbished_product_id": product.id,
                "product_qty": piece.qty or 1.0,
                "bom_id": False,
                "workflow_type": "usinage",
                "lot_id": piece.lot_id.id,
                "owner_id": self.owner_id.id if self.owner_id else False,
                "dossier_id": self.id,
                "engine_dossier_piece_id": piece.id,
                "origin": (_("Dossier %(ref)s — Usinage %(p)s") % {
                    "ref": self.ref or "",
                    "p": product.display_name,
                })[:255],
                "company_id": company.id,
            }
            if diag_picking_type:
                vals["picking_type_id"] = diag_picking_type.id

            production = Production.create(vals)

            # 3 WO TYPÉS (diagnostic→sablage→rectif), couplés à leur zone via le
            # poste. Pas de WO « livraison » : le débouché = wizard de finalisation
            # (livraison directe / rangement). Créés AVANT action_confirm pour que
            # _engine_ensure_operations soit no-op (aucun routing BOM généré).
            wo_specs = []
            if wc_dem:
                wo_specs.append({
                    "name": _("Diagnostic USINAGE %s") % product.display_name,
                    "workcenter": wc_dem,
                    "operation_type": "decompose",
                    "sequence": 10,
                    "subassembly": False,
                })
            if wc_sand:
                wo_specs.append({
                    "name": _("Sablage USINAGE %s") % product.display_name,
                    "workcenter": wc_sand,
                    "operation_type": "sablage",
                    "sequence": 20,
                    "subassembly": False,
                })
            if wc_rectif:
                wo_specs.append({
                    "name": _("%(label)s — %(p)s") % {
                        "label": rectif_label,
                        "p": product.display_name,
                    },
                    "workcenter": wc_rectif,
                    "operation_type": "rectif",
                    "sequence": 30,
                    "subassembly": (
                        sub_assembly
                        if sub_assembly in ("bloc", "culasse", "vilebrequin")
                        else False
                    ),
                })

            for spec in wo_specs:
                Workorder.create({
                    "name": spec["name"][:255],
                    "refurbish_order_id": production.id,
                    "workcenter_id": spec["workcenter"].id,
                    "operation_type": spec["operation_type"],
                    "sequence": spec["sequence"],
                    "subassembly": spec["subassembly"],
                    "duration": 0.0,
                    "company_id": company.id,
                })

            production.action_confirm()

            _logger.info(
                "[Inc L USINAGE] OF %s créé pour pièce %s (lot %s, sub=%s, %s WO "
                "typés DEM/SABL/RECT).",
                production.name, product.display_name,
                piece.lot_id.name, sub_assembly, len(wo_specs),
            )

    # Mapping mode rectif → xmlid workcenter dédié. Conservé pour usage par
    # engine_control_session._cancel_rectif_workorders_for_keep (lookup WO via
    # engine_rectif_mode/engine_rectif_product_id snapshotés).
    _RECTIF_MODE_TO_WORKCENTER_XMLID = {
        "bloc": "octavize_check_engine.workcenter_rectif_bloc",
        "culasse": "octavize_check_engine.workcenter_rectification_moteur",
        "vilebrequin": "octavize_check_engine.workcenter_rectif_vilebrequin",
    }

    # v19.0.29.0.21 (2026-05-19) — DROP _ensure_rectif_workorders_at_reception.
    # Les WO Rectif sont désormais portés par le routing de la BOM moteur
    # (mrp.routing.workcenter avec is_rectif_operation=True + engine_rectif_mode
    # + engine_rectif_product_id), créés natifs par Odoo à la confirmation de
    # la MO. Le snapshot engine_rectif_* est propagé op→WO par
    # mrp.workorder.create (cf models/mrp_workorder.py).
    #
    # L'ordre Sablage → Rectifs (parallèle) → Fabrication est désormais porté
    # par routing.workcenter.blocked_by_operation_ids (DAG natif Odoo sur le
    # routing). Le code DAG dynamique sur mrp.workorder.blocked_by_operation_ids
    # est dropé (Odoo propage le DAG du routing aux WO automatiquement).
    #
    # Cf migration 19.0.29.0.21/post-migrate.py qui seed les operations
    # Valorisation/Sablage/Fabrication + N Rectif sur les BOM ROOT existantes.

    def copy(self, default=None):
        """D12 — Duplication partielle.

        Ne reporte que les 4 champs d'identité moteur : partner_id,
        motor_serie_id, motor_model_id, lot_id. Tout le reste est laissé
        à default_get() (state=accueil, statut=Accueil, ref généré, chariots
        à False, etc.). Évite la régression "dossier dupliqué qui rouvre
        des chariots déjà affectés à un autre dossier".
        """
        self.ensure_one()
        default = dict(default or {})
        vals = {
            "partner_id": self.partner_id.id if self.partner_id else False,
            "motor_serie_id": self.motor_serie_id.id if self.motor_serie_id else False,
            "motor_model_id": self.motor_model_id.id if self.motor_model_id else False,
            "lot_id": self.lot_id.id if self.lot_id else False,
        }
        vals.update(default)
        return self.create(vals)

    # ─── Actions métier (boutons header / smart-buttons) ────────────
    def _prepare_quotation_vals(self):
        """Construit les vals de ``create`` du SO pré-rempli depuis le dossier.

        Injecte type_OF / motor_serie_id / motor_model_id / partner / user /
        team. Les lignes de produits par défaut sont paramétrées dans
        ``engine.quotation.default.line`` (menu CHECK ENGINE > Configuration
        > Devis par type d'OF, v3.22.27).

        v19.0.36.65.0 (2026-05-31) : on construit des vals de create (et non
        plus un contexte de defaults) car le devis est désormais créé côté
        serveur — cf action_create_quotation pour le pourquoi (prix pricelist).
        """
        self.ensure_one()
        vals = {
            "partner_id": self.partner_id.id,
            "dossier_id": self.id,
            "company_id": self.company_id.id,
        }
        if self.type_OF:
            vals["type_OF"] = self.type_OF
        if self.motor_serie_id:
            vals["motor_serie_id"] = self.motor_serie_id.id
        if self.motor_model_id:
            vals["motor_model_id"] = self.motor_model_id.id
        if self.user_id:
            vals["user_id"] = self.user_id.id
        if self.team_id:
            vals["team_id"] = self.team_id.id

        order_lines = self.env["engine.quotation.default.line"] \
            ._build_order_lines_for_dossier(self)
        if order_lines:
            vals["order_line"] = order_lines
        return vals

    def action_create_quotation(self):
        """Crée un nouveau devis (SO) lié au dossier et l'ouvre.

        v19.0.36.65.0 (2026-05-31) — FIX prix pricelist : on crée le SO côté
        serveur au lieu d'ouvrir un formulaire vierge avec ``default_order_line``.
        Le natif ``sale.order.line._compute_price_unit`` ne dépend que de
        (product_id, product_uom_id, product_uom_qty), PAS de pricelist_id ; en
        formulaire NewId la ligne pré-injectée calculait son prix avant la
        résolution de la pricelist du partner → repli sur le prix catalogue
        (ex 15 000 € au lieu de 11 500 € BtoC), figé tant qu'on ne ré-éditait
        pas la ligne. En create ORM, le partner (donc la pricelist) est posé
        avant le calcul du prix → prix correct dès l'ouverture.
        """
        self.ensure_one()
        if not self.partner_id:
            raise UserError(_("Renseigner le client avant de créer un devis."))
        # v19.0.33.0.99 (Augustin 2026-05-25) — gate USINAGE + ES :
        # modèle moteur (variant) requis pour le devis.
        # - USINAGE : filtre les pièces de la BOM par sub-assembly.
        # - ES : la ligne "Moteur du dossier" du devis utilise
        #   motor_model_id ; sans modèle, le devis est incomplet (1
        #   ligne au lieu de 2).
        if self.type_OF in ("USINAGE", "ES") and not self.motor_model_id:
            raise UserError(_(
                "Renseigne le modèle moteur sur le dossier avant de créer "
                "un devis (le devis utilise ce modèle comme produit "
                "principal pour les dossiers %(t)s).",
                t=self.type_OF,
            ))
        order = self.env["sale.order"].create(self._prepare_quotation_vals())
        return {
            "type": "ir.actions.act_window",
            "name": _("Nouveau devis"),
            "res_model": "sale.order",
            "res_id": order.id,
            "view_mode": "form",
            "views": [[False, "form"]],
            "target": "current",
        }

    def action_open_planification(self):
        """v3.12.32 (2026-05-10) — Wrapper OWL minimal autour du Gantt natif
        avec un bouton "Valider la planification" en haut. Le Gantt est
        filtré sur le dossier (engine_dossier_id). Click sur un slot →
        popup natif (date + opérateur via engine_employee_id).
        """
        self.ensure_one()
        return {
            "type": "ir.actions.client",
            "tag": "octavize_check_engine.dossier_planification",
            "name": _("Planifier %s") % (self.name or self.ref or ""),
            "params": {
                "dossier_id": self.id,
                "dossier_name": self.name or self.ref or "",
            },
            "context": {
                "focus_dossier_id": self.id,
                "default_engine_dossier_id": self.id,
            },
            "target": "current",
        }

    def action_validate_planification(self):
        """v3.12.30 (2026-05-10) — Valide l'étape de planification dir prod.
        Vérifie que tous les slots du dossier ont une date + un opérateur,
        puis ferme l'activité "À planifier" et avance le state si applicable."""
        self.ensure_one()
        slots = self.env["planning.slot"].search([
            ("engine_dossier_id", "=", self.id),
        ])
        if not slots:
            raise UserError(_(
                "Aucun slot atelier trouvé pour ce dossier. "
                "Lance d'abord la planification de la réception."
            ))
        # v19.0.33.0.154 (Augustin 2026-05-26) — drop le check missing_op.
        # Le dir prod valide les DATES atelier ; l'affectation opérateur
        # (resource_id) reste optionnelle et se fait en aval (au démarrage
        # du WO, ou via dispatch magasin pour la rectif). Les slots "Open
        # Shift" (sans resource_id) sont un mode natif Planning Odoo.
        missing_date = slots.filtered(lambda s: not s.start_datetime)
        if missing_date:
            raise UserError(_(
                "Impossible de valider la planification : %s opération(s) "
                "sans date.\nOuvre le Gantt et complète chaque opération."
            ) % len(missing_date))
        # v19.0.29.0.65 (2026-05-20) : publier tous les slots draft pour
        # matérialiser visuellement la validation par le dir prod sur le
        # Gantt (pill hachuré → solid). Sans ce write, les slots restaient
        # en draft même après validation et le user ne voyait pas la
        # différence avec un slot non confirmé.
        draft_slots = slots.filtered(lambda s: s.state == "draft")
        if draft_slots:
            draft_slots.write({"state": "published"})
        self._close_to_plan_activity()
        # v3.12.33 (2026-05-10) : flag explicite de validation dir prod
        # → cache bouton "Planifier" + carte dashboard.
        self.engine_planification_validated = True
        # Si dossier au state prise_en_charge ET réception déjà faite, avance.
        if self.state == "reception_faite":
            self.state = "demontage_planifie"
        # v3.25-z : drop le message_post doublon — _close_to_plan_activity()
        # ci-dessus appelle action_feedback qui poste déjà le feedback dans
        # la chatter. Le 2ème message_post produisait un doublon visible
        # par l'utilisateur.
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Planification validée"),
                "message": _("Activité \"À planifier\" clôturée."),
                "type": "success",
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

    def action_ensure_diagnostic_production(self):
        """v19.0.33.0.83 — Wrapper public pour appel MCP : rattrape les
        dossiers créés avant l'activation du flux MO@planif (cas USINAGE
        pré-v33.0.82). Idempotent : si la MO existe déjà, no-op.

        Crée la MO en draft + l'activité « À planifier » pour le dir prod.
        """
        for dossier in self:
            dossier.sudo()._ensure_diagnostic_production()
            dossier.sudo()._notify_to_plan()
        return True

    def action_launch_prise_en_charge(self):
        """Ouvre le wizard de planification de réception.

        Le wizard crée le picking en attente avec une date planifiée.
        Le magasinier traite la réception depuis son dashboard.
        """
        self.ensure_one()
        if not self.type_OF:
            raise UserError(_("Le type d'OF du dossier n'est pas défini."))
        # v19.0.33.0.99 (Augustin 2026-05-25) — gate USINAGE + ES.
        # Matching/Garantie peuvent planifier la réception sans
        # motor_model_id (précisé à la réception physique).
        if self.type_OF in ("USINAGE", "ES") and not self.motor_model_id:
            raise UserError(_(
                "Renseigne le modèle moteur sur le dossier avant de "
                "planifier la réception.",
            ))
        wizard = self.env["engine.plan.reception.wizard"].create({
            "dossier_id": self.id,
        })
        return {
            "type": "ir.actions.act_window",
            "name": _("Planifier la réception"),
            "res_model": "engine.plan.reception.wizard",
            "res_id": wizard.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_validate_pre_of(self):
        """v33.0.0 — Accord client SIMPLIFIÉ.

        Drop de la cascade inter-WO custom V32 (engine.package.transfer,
        guards zones, appels MO.action_validate_pre_of). Les pickings
        inter-WO sont désormais créés à la volée au button_start/finish
        des WO via les helpers v33 du WO.

        Cette méthode se contente de :
        1. Confirmer le(s) sale.order encore en draft
        2. v19.0.37.0.0 (single-OF) — activer le process post-Go via
           l'orchestrateur : annule les WO rectif non requis (verdict/signal),
           assigne move.workorder_id aux feuilles rectif, peuple repair_lot_ids.
        3. Débloquer le WO Sablage du carrier (state blocked → ready)
        4. Passer dossier.state à 'sablage' si actuellement 'attente_client'
        """
        self.ensure_one()
        # 1. Confirmer le sale.order
        for so in self.sale_order_ids.filtered(lambda s: s.state == "draft"):
            so.action_confirm()
        # 2. v19.0.37.0.0 (single-OF) — active le process post-Go sur le carrier
        # (cancel rectif non requis + move.workorder_id + repair_lot_ids). Ne crée
        # plus de MO (le carrier porte déjà tous les WO depuis la réception).
        self.env["engine.process.orchestrator"].activate_after_go(self)
        # 3. v19.0.37.19.0 (refonte) — Plus de déblocage forcé du WO Sablage.
        # Le DAG natif (blocked_by_operation_ids) le passe en 'ready' tout seul
        # dès que le Démontage est 'done'. C'est le passage de l'état du dossier
        # ci-dessous (→ 'sablage') qui débloque l'AUTORISATION de démarrer (gate
        # requires_customer_approval), pas un forçage d'état du WO.
        # 4. État dossier (porte le gate accord client).
        if self.state == "attente_client":
            self.state = "sablage"
            # v19.0.38.87.0 — filet appro : au Go, anticiper les pièces À REMPLACER
            # manquantes au stock par des RFQ brouillon (anticipe les délais). Dans
            # la transition unique attente_client→sablage → pas de doublon. Défensif :
            # ne bloque JAMAIS le Go.
            self._engine_rfq_replacements_at_go()
            # v19.0.38.173.0 (Augustin 2026-06-09) — c'est MAINTENANT (accord
            # client validé) que le dir prod peut planifier la timeline atelier :
            # le scope réel des opérations (rectifs requises) est figé par le Go.
            # → activité "À planifier" + bouton "Revoir la timeline" + carte
            # R-prod. Idempotent (USINAGE/ES l'ont déjà eue à la réception, ce
            # qui n'arrive pas ici car ils ne passent pas par attente_client).
            self._notify_to_plan()
        # 5. v19.0.38.37.0 — Go obtenu : resync pending→ready des opérations
        #    (le sablage devient démarrable, gate _engine_start_blocking_reason).
        self.refurbish_order_ids.operation_ids._engine_refresh_ready_states()
        return True

    def _engine_rfq_replacements_at_go(self):
        """v19.0.38.120.0 — Appro FULL AUTO au Go client : crée les demandes de
        prix BROUILLON pour TOUTES les pièces À REMPLACER du dossier (anti-oubli),
        groupées par fournisseur principal. Le magasin n'a plus qu'à VALIDER les
        RFQ (activité posée par purchase_order._mat12_schedule_magasin_activity).

        Règles (Augustin 2026-06-07) :
          1. Couverture EXHAUSTIVE = always_replace BOM (joints/visserie/conso) +
             verdict CQ = replace. Plus de dépendance aux lignes devis (qui
             rataient des pièces → oublis garantis).
          2. Quantités = PRÉVUES (BOM/verdict), PAS le stock réel. uniforme →
             qté BOM ; verdict mixte → nb d'exemplaires « remplacer ». On ne
             réduit PAS par le stock : au Go, les VIEILLES pièces à remplacer sont
             encore sur le chariot (stock interne) et ne partent au scrap qu'au
             sablage → un calcul « prévu − stock » les compterait et raterait le
             RFQ (oubli). Le magasin ajuste à la validation s'il a déjà la pièce.
          3. Pas de dédup PO : ce filet ne tourne QUE dans la transition unique
             attente_client→sablage (cf action_validate_pre_of) → une seule fois
             par dossier par construction.

        DÉFENSIF : try/except — un souci d'appro ne bloque JAMAIS le Go. Sans
        fournisseur → pièce ignorée (réassort manuel)."""
        self.ensure_one()
        try:
            planned = self._engine_planned_replacement_quantities()
            if not planned:
                return
            Purchase = self.env["purchase.order"]
            Quant = self.env["stock.quant"]
            company = self.company_id or self.env.company
            company_partner = company.partner_id
            by_supplier = {}
            skipped_no_supplier = []
            for product, qty in planned.items():
                if qty <= 0:
                    continue
                # v19.0.38.219.0 (Augustin, B1) — ne commander que le NET = prévu −
                # STOCK PRÉVU CHKEN (pièces neuves owner société, libre = quantité −
                # réservé par d'autres OF), HORS cores client (owner=client, voués au
                # scrap). Avant : on commandait le prévu plein (sur-commande, le
                # magasin ajustait à la main). Si le stock prévu couvre le besoin →
                # pas de RFQ.
                available = 0.0
                if company_partner:
                    for q in Quant.search([
                        ("product_id", "=", product.id),
                        ("owner_id", "=", company_partner.id),
                        ("location_id.usage", "=", "internal"),
                        ("quantity", ">", 0),
                    ]):
                        reserved = getattr(q, "reserved_quantity", 0.0) or 0.0
                        available += max(0.0, q.quantity - reserved)
                net = qty - available
                if net <= 1e-6:
                    continue  # stock prévu CHKEN suffisant → pas de commande
                seller = product.seller_ids[:1]
                if seller and seller.partner_id:
                    by_supplier.setdefault(seller.partner_id, []).append((product, net))
                else:
                    # v19.0.38.243.0 (Augustin) — PAS de fournisseur : on crée QUAND
                    # MÊME le RFQ, regroupé sous un fournisseur PLACEHOLDER
                    # « Fournisseur à définir ». Le magasinier y affecte (ou crée) le
                    # vrai fournisseur PUIS confirme (jamais auto-confirmé). Avant : la
                    # pièce était ignorée = oubli d'appro silencieux qui bloquait le
                    # kit. Désormais rien ne passe à la trappe.
                    placeholder = self._engine_rfq_placeholder_supplier()
                    by_supplier.setdefault(placeholder, []).append((product, net))
                    skipped_no_supplier.append(product.display_name)
            created = Purchase.browse()
            for partner, items in by_supplier.items():
                po = Purchase.create({
                    "partner_id": partner.id,
                    "origin": self.name or "",
                    "dossier_id": self.id,
                    "order_line": [
                        (0, 0, {
                            "product_id": product.id,
                            "product_qty": qty,
                            "name": product.display_name,
                        })
                        for product, qty in items
                    ],
                })
                created |= po
            if created or skipped_no_supplier:
                body = _(
                    "Go client : %(n)s demande(s) de prix créée(s) (brouillon) "
                    "pour les pièces à remplacer — à valider par le magasin.",
                    n=len(created),
                )
                if skipped_no_supplier:
                    body += " — " + _(
                        "Pièces SANS fournisseur regroupées dans un RFQ "
                        "« Fournisseur à définir » — le magasin doit y renseigner le "
                        "fournisseur avant de confirmer : %(p)s",
                        p=", ".join(skipped_no_supplier[:10]),
                    )
                self.message_post(body=body)
        except Exception:  # noqa: BLE001
            _logger.exception(
                "[dossier %s] Filet RFQ Go-client : échec NON bloquant.", self.name,
            )

    def _engine_rfq_placeholder_supplier(self):
        """v19.0.38.243.0 (Augustin) — Fournisseur PLACEHOLDER « Fournisseur à
        définir » utilisé pour les RFQ de pièces SANS vendeur configuré. Le RFQ est
        créé quand même (anti-oubli) ; le magasinier y renseigne/crée le vrai
        fournisseur avant de confirmer. find-or-create (stable par nom)."""
        Partner = self.env["res.partner"].sudo()
        name = "Fournisseur à définir"
        partner = Partner.search([("name", "=", name)], limit=1)
        if not partner:
            partner = Partner.create({
                "name": name,
                "supplier_rank": 1,
                "company_type": "company",
            })
        return partner

    def _engine_planned_replacement_quantities(self):
        """v19.0.38.120.0 — {product: qté PRÉVUE à remplacer} du dossier, source
        unique pour l'appro Go et cohérente avec le scrap sablage.

        Basé sur les composants matérialisés de l'OF (engine.refurbish.component,
        expected_qty = qté BOM) + les verdicts CQ — JAMAIS le stock réel :
          - always_replace (joint/visserie/conso) → expected_qty pleine ;
          - verdict CQ = replace → uniforme : expected_qty ; mixte (ex. 11 garder
            · 1 remplacer) : nb d'exemplaires « remplacer ».
        Les grosses pièces sériées (cores) suivent leur chemin lot distinct, hors
        de ce filet appro consommables/petites pièces."""
        self.ensure_one()
        # v19.0.38.243.0 (Augustin) — cibler le CARRIER (bom + SANS parent), pas
        # n'importe quel OF avec bom : la One2many est triée id desc → `[:1]`
        # ramenait un SOUS-OF rectif (ex. vilo, 7 composants) au lieu du carrier
        # (BOM moteur complète) → planned VIDE → aucun RFQ créé au Go. Bug de
        # l'appro Go (pièces à remplacer jamais commandées).
        order = self.refurbish_order_ids.filtered(
            lambda o: o.bom_id and not o.parent_refurbish_order_id
        )[:1]
        if not order or not order.component_ids:
            return {}
        verdict_map = self.env["stock.quant"]._engine_cq_verdict_map(self)
        planned = {}
        for comp in order.component_ids:
            product = comp.product_id
            if not product:
                continue
            # Grosses pièces sériées (bloc/culasse/vilo/AAC) exclues : leur
            # remplacement (achat core neuf + sort de l'ancien) suit le chemin
            # lot/rectif distinct, pas ce filet appro consommables. Cohérent avec
            # le scrap sablage (qui exclut aussi le sérié).
            if product.tracking == "serial":
                continue
            if comp.always_replace:
                qty = comp.expected_qty or 0.0
            else:
                verdicts = verdict_map.get(product.id, [])
                n_replace = sum(1 for v in verdicts if v == "replace")
                if not n_replace:
                    continue
                qty = (
                    (comp.expected_qty or 0.0) if n_replace == len(verdicts)
                    else float(n_replace)
                )
            if qty > 0:
                planned[product] = planned.get(product, 0.0) + qty
        return planned

    def action_reject_pre_of(self):
        """Refus diagnostic (NoGo client) depuis le dossier.

        v19.0.38.37.0 — délègue à l'OF actif (engine.refurbish.order.
        action_reject_pre_of), symétrique du « Go client ». L'ancien wizard
        engine.reject.pre.of.wizard (basé mrp.production, source supprimée au drop
        mrp) est abandonné : la logique (retour client + annulation devis +
        dossier 'refuse' + OF 'refused') vit sur l'OF.
        """
        self.ensure_one()
        target_mo = self.env["engine.refurbish.order"].search([
            ("dossier_id", "=", self.id),
            ("state", "in", ["draft", "confirmed", "in_progress"]),
        ], limit=1, order="id desc")
        if not target_mo:
            raise UserError(_(
                "Aucune MO active à refuser sur ce dossier."
            ))
        return target_mo.action_reject_pre_of()

    def action_launch_emergency_mo(self):
        """v19.0.33.0.61 (B4) — Lance une MO Fabrication urgente
        (priority='3') sur le moteur du dossier ES pour reconstituer
        le stock magasin recond.

        La MO N'est PAS liée au dossier ES (le hook B1 cancel les WO
        Rectif/Fab pour les dossiers ES → MO inutilisable). On garde
        la traçabilité via `origin` (ref du dossier).

        Le moteur fabriqué arrive dans engine_location_repaired_ids
        au finish de la MO et redevient candidat à réservation.
        """
        self.ensure_one()
        if self.type_OF != "ES":
            raise UserError(_(
                "Ce bouton est réservé aux dossiers ES."
            ))
        motor = self.motor_model_id or (
            self.sale_order_ids[:1].motor_model_id
            if self.sale_order_ids else False
        )
        if not motor:
            raise UserError(_(
                "Aucun modèle moteur défini sur le dossier ou ses devis. "
                "Renseigne motor_model_id avant de lancer la fabrication."
            ))
        bom = self.env["engine.bom"]._bom_find(motor).get(motor)
        if not bom:
            raise UserError(_(
                "Aucune BOM trouvée pour le moteur %s. Configure la BOM "
                "avant de lancer la fabrication urgente."
            ) % motor.display_name)
        Production = self.env["engine.refurbish.order"]
        company = self.company_id or self.env.company
        prod = Production.with_company(company).create({
            "refurbished_product_id": motor.id,
            "product_qty": 1.0,
            "workflow_type": "magasin_batch",
            "bom_id": bom.id,
            "company_id": company.id,
            "origin": _(
                "Fabrication urgente — pénurie stock dossier ES %s"
            ) % (self.name or self.ref or ""),
        })
        # v19.0.38.37.0 — « Lancer » = créer ET confirmer (génère les opérations
        # depuis le routing engine.bom). Sans ça l'OF restait en brouillon.
        prod.action_confirm()
        self.message_post(
            body=_(
                "OF Fabrication magasin urgente créé : %(name)s "
                "pour reconstituer le stock du moteur %(m)s.",
            ) % {"name": prod.name, "m": motor.display_name},
            subtype_xmlid="mail.mt_note",
        )
        return {
            "type": "ir.actions.act_window",
            "name": _("MO urgente %s") % prod.name,
            "res_model": "engine.refurbish.order",
            "res_id": prod.id,
            "view_mode": "form",
            "target": "current",
        }

    def _ensure_usinage_reception_document(self):
        """v19.0.33.0.81 — Génère le PDF "Fiche réception pièces Usinage"
        pour ce dossier USINAGE, attache au folder Documents du dossier.

        Calque _ensure_reception_document() de stock.lot (pattern Matching)
        mais 1 PDF unique par dossier (pas par lot). Idempotent : drop
        l'ancien attachment de même nom avant de recréer.

        Retourne l'ir.attachment créé (ou False si erreur).
        """
        self.ensure_one()
        import base64
        if self.type_OF != "USINAGE":
            return False
        report_action = self.env.ref(
            "octavize_check_engine.action_report_usinage_reception",
            raise_if_not_found=False,
        )
        if not report_action:
            return False
        try:
            pdf_content, _mime = self.env["ir.actions.report"]._render_qweb_pdf(
                report_action, [self.id],
            )
        except Exception:  # noqa: BLE001
            _logger.warning(
                "PDF Fiche réception USINAGE : render échec pour dossier %s.",
                self.name, exc_info=True,
            )
            return False
        report_name = (
            "Fiche réception pièces Usinage — %s.pdf"
            % (self.ref or self.name or "")
        )
        # Idempotence : drop l'ancien attachment de même nom.
        old = self.env["ir.attachment"].sudo().search([
            ("res_model", "=", "engine.dossier"),
            ("res_id", "=", self.id),
            ("name", "=", report_name),
        ])
        if old:
            old.unlink()
        attach = self.env["ir.attachment"].create({
            "name": report_name,
            "res_model": "engine.dossier",
            "res_id": self.id,
            "type": "binary",
            "datas": base64.b64encode(pdf_content).decode(),
            "mimetype": "application/pdf",
        })
        # Attache au folder Documents du dossier.
        if "documents.document" in self.env:
            folder = None
            try:
                folder = self._ensure_documents_folder()
            except Exception:  # noqa: BLE001
                _logger.warning(
                    "PDF Réception USINAGE : _ensure_documents_folder échec "
                    "dossier %s — attachment laissé standalone.",
                    self.name, exc_info=True,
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
                except Exception:  # noqa: BLE001
                    _logger.warning(
                        "PDF Réception USINAGE : documents.document create/"
                        "update échec dossier %s.", self.name, exc_info=True,
                    )
        return attach

    def action_launch_usinage_reception(self):
        """v19.0.33.0.69 — Lance la réception des pièces du dossier USINAGE.

        Workflow (Augustin 2026-05-25) :
        1. Le commercial saisit les pièces attendues dans piece_ids
           (onglet "Pièces à usiner" du dossier).
        2. Le commercial doit avoir motor_serie_id + motor_model_id remplis.
        3. Ce bouton crée un stock.picking incoming avec 1 stock.move
           par engine.dossier.piece (qty = piece.qty).
        4. La logistique valide ensuite le picking via le wizard
           engine.usinage.reception.wizard (scan SN obligatoire +
           ajout/suppression possible si reçu ≠ prévu).
        """
        self.ensure_one()
        if self.type_OF != "USINAGE":
            raise UserError(_("Action réservée aux dossiers Usinage."))
        if not self.motor_model_id:
            raise UserError(_(
                "Le modèle de moteur doit être renseigné sur le dossier "
                "avant de lancer la réception des pièces.",
            ))
        if not self.piece_ids:
            raise UserError(_(
                "Aucune pièce attendue sur le dossier. Saisis d'abord les "
                "pièces dans l'onglet « Pièces à usiner » (le client te "
                "donne la liste).",
            ))
        if not self.partner_id:
            raise UserError(_(
                "Aucun client défini sur le dossier — impossible de créer "
                "le picking de réception.",
            ))
        company = self.company_id or self.env.company
        existing = self.env["stock.picking"].search([
            ("dossier_id", "=", self.id),
            ("picking_type_id.code", "=", "incoming"),
            ("state", "!=", "cancel"),
        ], limit=1)
        if existing:
            # Idempotent : renvoie le picking existant.
            return {
                "type": "ir.actions.act_window",
                "name": _("Réception %s") % existing.name,
                "res_model": "stock.picking",
                "res_id": existing.id,
                "view_mode": "form",
                "target": "current",
            }
        # v19.0.33.0.77 — picking type dédié "Réception pièces Usinage"
        # (sequence_code REC-PIE-USI, dest = Zone valorisation/réception).
        # Seedé par migration 19.0.33.0.77/post-migrate.py. Distinct du
        # REC-MOT (moteurs entiers) pour clarifier l'opération côté
        # logistique (le sequence_code dans le name est explicite).
        picking_type = self.env.ref(
            "octavize_check_engine.picking_type_reception_pieces_usinage",
            raise_if_not_found=False,
        )
        if not picking_type:
            raise UserError(_(
                "Le type d'opération « Réception pièces Usinage » n'est "
                "pas configuré pour la société %s. Demande à l'admin de "
                "le créer (code=incoming, destination=Zone valorisation/"
                "réception).",
                company.name,
            ))
        customers_loc = self.env["stock.location"].search(
            [("usage", "=", "customer")], limit=1,
        )
        if not customers_loc:
            raise UserError(_("Aucune location 'customer' trouvée."))
        dest_location = picking_type.default_location_dest_id
        if not dest_location:
            raise UserError(_(
                "Le type d'opération « Réception » n'a pas de location "
                "destination. Contactez l'admin.",
            ))
        Move = self.env["stock.move"]
        # v19.0.33.0.79 — owner_id = partner du dossier (les pièces
        # restent propriété du client jusqu'à la livraison retour).
        picking = self.env["stock.picking"].with_company(company).create({
            "picking_type_id": picking_type.id,
            "location_id": customers_loc.id,
            "location_dest_id": dest_location.id,
            "partner_id": self.partner_id.id,
            "owner_id": self.partner_id.id,
            "origin": self.ref or self.name or "",
            "dossier_id": self.id,
            "type_OF": "USINAGE",
            "company_id": company.id,
        })
        for piece in self.piece_ids:
            if not piece.product_id:
                continue
            Move.with_company(company).create({
                "product_id": piece.product_id.id,
                "product_uom_qty": piece.qty or 1.0,
                "product_uom": piece.product_id.uom_id.id,
                "location_id": customers_loc.id,
                "location_dest_id": dest_location.id,
                "picking_id": picking.id,
                "company_id": company.id,
            })
        picking.action_confirm()
        self.message_post(
            body=_(
                "Réception lancée : picking %(p)s créé pour "
                "%(n)s pièce(s). La logistique valide via le wizard "
                "« Réceptionner les pièces ».",
            ) % {"p": picking.name, "n": len(self.piece_ids)},
            subtype_xmlid="mail.mt_note",
        )
        if self.state in ("accueil", "devis", "devis_confirme",
                          "acompte", "acompte_paye"):
            self.state = "prise_en_charge"
        return {
            "type": "ir.actions.act_window",
            "name": _("Réception %s") % picking.name,
            "res_model": "stock.picking",
            "res_id": picking.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_launch_es_delivery(self):
        """v19.0.33.0.60 (B3) — Raccourci commercial : lance manuellement
        la livraison du moteur ES sans attendre le paiement de l'acompte.

        Délègue à `account.move._create_es_early_delivery` qui :
        - prend le 1er sale.order ES du dossier
        - cherche un lot moteur réservé via B0
        - crée un picking outgoing depuis la location du lot vers le client
        - lie sale_id + dossier_id + type_OF=ES

        Idempotent : si un picking outgoing existe déjà sur la SO, no-op.
        """
        self.ensure_one()
        if self.type_OF != "ES":
            raise UserError(_(
                "Ce raccourci est réservé aux dossiers Échange Standard."
            ))
        es_so = self.sale_order_ids.filtered(
            lambda s: s.type_OF == "ES"
            and s.state in ("sale", "done")
            and s.motor_model_id
        )[:1]
        if not es_so:
            raise UserError(_(
                "Aucun devis ES confirmé avec moteur sélectionné sur "
                "ce dossier. Confirme d'abord le devis."
            ))
        AM = self.env["account.move"]
        # Crée 1 picking. Le helper est idempotent.
        AM._create_es_early_delivery(es_so)
        # Récupère le picking créé pour ouvrir le formulaire.
        picking = self.env["stock.picking"].search([
            ("sale_id", "=", es_so.id),
            ("picking_type_id.code", "=", "outgoing"),
            ("state", "!=", "cancel"),
        ], limit=1, order="id desc")
        if not picking:
            raise UserError(_(
                "Impossible de créer le picking outgoing. Vérifie que "
                "le moteur stock est dispo (location reconditionnée "
                "configurée + lot disponible / réservé)."
            ))
        return {
            "type": "ir.actions.act_window",
            "name": _("Livraison %s") % picking.name,
            "res_model": "stock.picking",
            "res_id": picking.id,
            "view_mode": "form",
            "target": "current",
        }

    # v19.0.32.0.0 — DROP des helpers legacy :
    #   - `_engine_seed_inter_wo_picking_from_chariot` (créait 1 move_line
    #     par quant avec result_package_id=chariot, faisait raise le check
    #     natif "same package content more than once")
    #   - `_auto_scrap_replace_parts` (créait N stock.scrap distincts)
    # Remplacés par les services :
    #   - `engine.package.transfer.move_package_location()` (transfert chariot)
    #   - `engine.package.scrap.transfer.scrap_replace_parts()` (scrap groupé)
    # Cf engine_package_transfer.py et engine_package_scrap_transfer.py.

    # v3.12.34 (2026-05-10) : DROP de _create_repair_orders_after_accord
    # (legacy v3.5, plus appelé). v3.24-n (2026-05-15) : les WO Rectif sont
    # créés à "Planifier la réception" via _ensure_rectif_workorders_at_reception
    # (itère sur la BOM avec engine_rectif_mode renseigné sur le product.template,
    # cf rename engine_rectif_operation_id → engine_rectif_mode).

    def _create_sablage_picking_after_accord(self):
        """v3.6 (2026-05-07) — crée un stock.picking interne Sablage à l'accord
        client. PLAN_V3 §1.2 / §2 Mission v3.6.

        Le sablage = simple transfert physique des composants démontés depuis
        le banc de démontage vers la zone sablage. Pas de MO/WO custom (drop
        en v3.3.1 du WO Sablage du routing). Le picking est créé VIDE (pas de
        moves) avec scheduled_date depuis date_sablage_planned. Le user
        ajoute les moves manuellement au moment du sablage physique.

        Skipped pour USINAGE (pas de démontage moteur, donc pas de sablage).

        Idempotent : skip si un picking sablage existe déjà pour ce dossier.
        """
        self.ensure_one()
        if self.type_OF == "USINAGE":
            return
        company = self.company_id or self.env.company
        zone_sablage = company.engine_location_sandblasting_id
        if not zone_sablage:
            zone_sablage = self.env["stock.location"].search([
                ("name", "ilike", "sablage"),
                ("usage", "=", "internal"),
                ("company_id", "in", [company.id, False]),
            ], limit=1, order="id asc")
        if not zone_sablage:
            _logger.warning(
                "v3.6 : dossier %s — aucune location 'Sablage' trouvée, "
                "skip création picking sablage.", self.ref,
            )
            return

        # Source : banc de démontage du dossier (où sont les composants démontés)
        banc_demontage = (
            company.engine_location_disassembly_bench_id
            if hasattr(company, "engine_location_disassembly_bench_id")
            else False
        )
        if not banc_demontage:
            banc_demontage = self.env["stock.location"].search([
                ("name", "ilike", "banc"),
                ("name", "ilike", "démontage"),
                ("usage", "=", "internal"),
                ("company_id", "in", [company.id, False]),
            ], limit=1)
        if not banc_demontage:
            _logger.warning(
                "v3.6 : dossier %s — aucune location 'Banc de démontage' trouvée, "
                "skip création picking sablage.", self.ref,
            )
            return

        # Picking type interne par défaut
        picking_type = self.env["stock.picking.type"].search([
            ("code", "=", "internal"),
            ("company_id", "in", [company.id, False]),
        ], limit=1, order="sequence asc, id asc")
        if not picking_type:
            _logger.warning(
                "v3.6 : aucun picking_type internal trouvé pour company %s.",
                company.name,
            )
            return

        # Idempotence : skip si picking sablage existe déjà pour ce dossier
        existing = self.env["stock.picking"].search([
            ("dossier_id", "=", self.id),
            ("location_dest_id", "=", zone_sablage.id),
            ("state", "not in", ("cancel",)),
        ], limit=1)
        if existing:
            _logger.info(
                "v3.6 : dossier %s — picking sablage %s existe déjà, skip.",
                self.ref, existing.name,
            )
            return

        try:
            picking = self.env["stock.picking"].create({
                "picking_type_id": picking_type.id,
                "location_id": banc_demontage.id,
                "location_dest_id": zone_sablage.id,
                "scheduled_date": fields.Datetime.now(),
                "dossier_id": self.id,
                "company_id": company.id,
                "origin": _("Accord client — Sablage %s") % self.ref,
            })
            _logger.info(
                "v3.6 : dossier %s — picking sablage %s créé (scheduled=%s).",
                self.ref, picking.name, picking.scheduled_date,
            )
            self.message_post(
                body=_(
                    "Accord client : picking interne Sablage %s créé "
                    "(transfert Banc démontage → Zone sablage, scheduled %s)."
                ) % (picking.name, picking.scheduled_date),
                subtype_xmlid="mail.mt_note",
            )
            return picking
        except Exception as e:
            _logger.warning(
                "v3.6 : échec création picking sablage pour dossier %s : %s",
                self.ref, e,
            )
            return False

    # v3.13.0 (2026-05-11) : DROP _create_assemblage_production_after_accord
    # (legacy v3.7). Avec la MO unique 4 WO, l'assemblage est le WO Fabrication
    # du routing porté par la BOM-FLAT. Plus de 2e MO à créer post-accord.

    def action_validate_magasin_arrival(self):
        """Plan 01 §1bis.8 — bouton magasinier "Reception chariot".

        Idempotent (Augustin 2026-05-02 — fix GAP-G3 Debug.md) :
          - Si un picking interne en attente existe vers le magasin -> valider.
          - Sinon (pickings deja done par auto-flow Phase A) -> simplement
            avancer le state du dossier vers magasin_reception_validee +
            mettre a jour le statut moteur MAGRC.

        Mode equivalent au scan QR moteur — utilisable depuis le dashboard
        magasin ou la fiche dossier.
        """
        self.ensure_one()
        company = self.company_id or self.env.company
        magasin_loc = company.engine_location_magasin_id
        base_domain = [
            ("dossier_id", "=", self.id),
            ("picking_type_id.code", "=", "internal"),
        ]
        if magasin_loc:
            # v19.0.38.113.0 — child_of : le transfert aboutit dans une sous-loc
            # INTERNE du magasin (ex. « CHARIOTS »), pas la vue racine.
            base_domain.append(("location_dest_id", "child_of", magasin_loc.id))
        pickings = self.env["stock.picking"].search(
            base_domain + [("state", "in", ("assigned", "confirmed"))],
            order="create_date desc", limit=5,
        )
        # v19.0.38.116.0 (Augustin) — GATE intégrité : on ne peut PAS valider une
        # arrivée magasin tant qu'aucun transfert vers le magasin n'existe. Ce
        # transfert n'est créé qu'à la FIN du SABLAGE (_engine_route_chariot_to_
        # magasin), lequel exige l'accord client (Go) pour démarrer. Sans picking
        # (ni en attente, ni déjà fait), l'arrivée est impossible → on refuse au
        # lieu d'avancer l'état « à vide » (bug : chariot in_magasin sans bouger).
        if not pickings:
            already_done = self.env["stock.picking"].search(
                base_domain + [("state", "=", "done")], limit=1,
            )
            if not already_done:
                raise UserError(_(
                    "Réception magasin impossible : aucun transfert du chariot "
                    "vers le magasin n'existe. Ce transfert est créé à la fin du "
                    "SABLAGE (après l'accord client « Go »). Terminez d'abord le "
                    "sablage."
                ))
        target = pickings[:1]
        if target:
            target.with_context(
                skip_backorder=True,
                picking_ids_not_to_backorder=target.ids,
            ).button_validate()
        # v19.0.38.159.0 (Inc 3a drop chariots) — marquage « chariot arrivé au
        # magasin » (flag engine_magasin_arrived via _engine_get_chariot) SUPPRIMÉ :
        # plus de chariot. La validation du picking interne ci-dessus + l'avancée
        # d'état suffisent ; l'isolation des pièces reste portée par l'owner.
        # v3.11.17 (2026-05-09) : drop bascule motor.statut_metier_id MAGRC.
        # Source de vérité unique = dossier.state. La transition est portée
        # directement ici sans passer par le statut moteur.
        if self.state in ("cq_valorisation", "sablage", "magasin"):
            self.write({"state": "magasin_reception_validee"})
        return True

    @api.model
    def _cron_check_pending_magasin_arrivals(self):
        """Plan 01 §1bis.8 — cron quotidien : crée une activité sur le
        responsable atelier si un picking interne vers le magasin reste
        en `assigned` plus de 24h pour un dossier MATCHING.

        Empêche les chariots oubliés en zone tampon entre QC valo et
        magasin. Relance le magasinier (chef d'orchestre) via mail.activity.
        """
        threshold = fields.Datetime.now() - timedelta(hours=24)
        pickings = self.env["stock.picking"].search([
            ("dossier_id.type_OF", "=", "MATCHING"),
            ("state", "=", "assigned"),
            ("picking_type_id.code", "=", "internal"),
            ("create_date", "<=", threshold),
        ])
        Activity = self.env["mail.activity"]
        for picking in pickings:
            dossier = picking.dossier_id
            # v19.0.31.0.50 : user_atelier_id DROPPÉ en v19.0.31.0.32 — fallback
            # sur user_id (commercial responsable du dossier).
            if not dossier or not dossier.user_id:
                continue
            # Évite les doublons : pas d'activité si déjà une en cours sur ce dossier.
            existing = Activity.search([
                ("res_model", "=", "engine.dossier"),
                ("res_id", "=", dossier.id),
                ("summary", "=", _("Chariot en attente de réception magasin")),
            ], limit=1)
            if existing:
                continue
            Activity.create({
                "res_model": "engine.dossier",
                "res_model_id": self.env["ir.model"]._get_id("engine.dossier"),
                "res_id": dossier.id,
                "summary": _("Chariot en attente de réception magasin"),
                "note": _(
                    "Le chariot du dossier %s est en attente de réception "
                    "magasin depuis plus de 24h (picking %s). "
                    "Vérifiez en zone tampon ou validez la réception."
                ) % (dossier.name, picking.name),
                # v19.0.31.0.50 : user_atelier_id DROPPÉ — utilise user_id.
                "user_id": dossier.user_id.id,
                "activity_type_id": self.env.ref(
                    "mail.mail_activity_data_todo"
                ).id,
                "date_deadline": fields.Date.today(),
            })

    def action_schedule_assembly(self):
        """Plan 01 §1bis.14 — bouton "Planifier l'assemblage".

        Acteur : magasin (chef d'orchestre). Ouvre le wizard standard
        `engine.production.schedule.wizard` sur la real OF d'assemblage du dossier
        — date + opérateur + priorité.

        v19.0.38.159.0 (Inc 3a drop chariots) — gate « chariot matching complet »
        SUPPRIMÉ (plus de chariot) : la complétude des pièces est vérifiée par le
        gate de démarrage de l'assemblage (présence par owner au WIP), pas ici.
        """
        self.ensure_one()
        # Single OF : la MO unique non-rectif du dossier en draft/confirmed.
        real_of = self.env["engine.refurbish.order"].search([
            ("dossier_id", "=", self.id),
            ("is_usinage", "=", False),
            ("state", "in", ("draft", "confirmed")),
        ], limit=1, order="id desc")
        if not real_of:
            raise UserError(_(
                "Aucune MO d'assemblage active sur ce dossier."
            ))
        return real_of.action_open_schedule_wizard()


    def _cancel_pending_ops_on_no_go(self):
        """v3.12.21 (2026-05-10) — annule les MO non commencées en cas de
        no go client. Skip celles en `progress`, `to_close`, `done`, `cancel`
        (déjà engagées / terminées).

        Couvre Matching, ES, Garantie. Appelé auto via `write({"state":
        "refuse"})` et explicitement par `engine.reject.pre.of.wizard`.

        v3.23-t (2026-05-14) : DROP de la branche RO Rectif (action_cancel sur
        la MO unique annule en cascade les WO Rectif dynamiques).
        """
        self.ensure_one()
        mo_cancellable = ("draft", "confirmed")
        for mo in self.production_ids.filtered(lambda p: p.state in mo_cancellable):
            try:
                mo.action_cancel()
                _logger.info(
                    "v3.12.21 : MO %s annulée (no go client dossier %s).",
                    mo.name, self.ref,
                )
            except Exception as e:
                _logger.warning(
                    "v3.12.21 : action_cancel MO %s échoué : %s",
                    mo.name, e,
                )

    def action_archive_dossier(self):
        self.write({"state": "archive", "active": False, "date_archive": fields.Datetime.now()})

    @api.model
    def _cron_archive_old_delivered(self):
        """Archive automatiquement les dossiers livres depuis plus de 30 jours."""
        threshold = fields.Datetime.now() - timedelta(days=30)
        dossiers = self.search([
            ("state", "=", "livre"),
            ("active", "=", True),
            ("date_delivery", "!=", False),
            ("date_delivery", "<=", threshold),
        ])
        if dossiers:
            dossiers.write({
                "state": "archive",
                "active": False,
                "date_archive": fields.Datetime.now(),
            })

    def action_open_motor(self):
        self.ensure_one()
        if not self.lot_id:
            return False
        return {
            "type": "ir.actions.act_window",
            "res_model": "stock.lot",
            "res_id": self.lot_id.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_open_reception_report(self):
        self.ensure_one()
        if not self.lot_id or not self.lot_id.reception_report_id:
            return
        return self.lot_id.action_open_reception_report()

    def _related_records_action(self, model, ids, name):
        return {
            "type": "ir.actions.act_window",
            "res_model": model,
            "name": name,
            "view_mode": "list,form",
            "domain": [("id", "in", ids)],
            "context": {"default_dossier_id": self.id},
        }

    def action_open_sale_orders(self):
        self.ensure_one()
        return self._related_records_action(
            "sale.order", self.sale_order_ids.ids, _("Devis et commandes")
        )

    def action_open_quotations(self):
        self.ensure_one()
        quotations = self.sale_order_ids.filtered(
            lambda o: o.state in ("draft", "sent")
        )
        return self._related_records_action(
            "sale.order", quotations.ids, _("Devis")
        )

    def action_open_orders(self):
        self.ensure_one()
        orders = self.sale_order_ids.filtered(
            lambda o: o.state in ("sale", "done")
        )
        return self._related_records_action(
            "sale.order", orders.ids, _("Commandes")
        )

    def action_open_invoices(self):
        self.ensure_one()
        return self._related_records_action(
            "account.move", self.invoice_ids.ids, _("Factures")
        )

    def action_open_productions(self):
        self.ensure_one()
        return self._related_records_action(
            "engine.refurbish.order", self.production_ids.ids, _("Ordres de fabrication")
        )

    def action_open_of(self):
        self.ensure_one()
        return self._related_records_action(
            "engine.refurbish.order", self.production_ids.ids, _("OF")
        )

    def action_open_engine_rectif_workorders(self):
        """v19.0.31.0.2 (2026-05-21) : smart button "Rectifications" →
        liste les mrp.workorder Rectif des MO du dossier (filtrés
        is_rectif_workorder=True). Phase D refonte rectif — ex
        action_open_engine_rectif_operations sur engine.rectif.operation."""
        self.ensure_one()
        wo_ids = self.production_ids.operation_ids.filtered(
            "is_rectif_workorder"
        ).ids
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "octavize_check_engine.action_engine_rectif_workorders"
        )
        action["domain"] = [("id", "in", wo_ids)]
        action["context"] = {
            "default_production_id": (
                self._engine_carrier_ofs()[:1].id or False
            ),
        }
        return action

    # v19.0.31.0.6 (2026-05-21) : Phase E finalisée — drop de l'alias
    # action_open_engine_rectif_operations qui pointait sur l'ancien
    # modèle engine.rectif.operation.

    def action_open_pickings(self):
        """v19.0.32.0.0 — smart button "Transferts" : affiche les pickings
        non-inter-WO (réception, livraison, scrap, autres). Les transferts
        inter-WO ont leur propre smart button "Transferts moteur démonté"
        (cf action_open_inter_wo_pickings) pour les séparer visuellement
        (validé user).
        """
        self.ensure_one()
        pickings = self.picking_ids.filtered(
            lambda p: p.picking_type_id.id != self._get_engine_scrap_picking_type_id()
        )
        return self._related_records_action(
            "stock.picking", pickings.ids, _("Transferts")
        )

    # v19.0.37.36.0 : action_open_inter_wo_pickings + action_open_scrap_pickings
    # PURGÉES (smart buttons inertes droppés — chariot immobile / plus de
    # pickings inter-WO). _get_engine_scrap_picking_type_id conservé
    # (utilisé par action_open_pickings pour exclure les pickings scrap).

    @api.model
    def _get_engine_scrap_picking_type_id(self):
        """Helper : retourne l'id du picking type 'Scrap dossier moteur'
        seedé en data XML, ou 0 si introuvable."""
        pt = self.env.ref(
            "octavize_check_engine.picking_type_engine_scrap",
            raise_if_not_found=False,
        )
        return pt.id if pt else 0

    # v19.0.37.36.0 : champs inter_wo_picking_count / scrap_picking_count +
    # leur compute PURGÉS (smart buttons inertes droppés).

    # v19.0.38.25.2 : action_open_reserved_lines RETIRÉE (smart button dossier
    # « Pièces réservées » droppé, Augustin 2026-06-04). Info ATELIER = quants du
    # chariot (onglet « Pièces (chariot) » de l'OF), pas commerciale ; en
    # refurbish la réservation vit sur le chariot (package engine_restrict_
    # package_id), pas sur des stock.move.line de picking.

    def action_send_document_email(self):
        """Ouvre le composer email Odoo standard pour envoyer un document
        (rapport / certificat) au client. Pré-remplit le destinataire avec
        le client du dossier et joint les documents disponibles.
        """
        self.ensure_one()
        if not self.partner_id:
            raise UserError(_("Renseigner le client avant d'envoyer un email."))

        attachment_ids = []
        Document = self.env.get("documents.document")
        if Document and self.document_ids:
            for doc in self.document_ids:
                attachment = doc.attachment_id if hasattr(doc, "attachment_id") else False
                if attachment:
                    attachment_ids.append(attachment.id)

        ctx = {
            "default_model": "engine.dossier",
            "default_res_ids": [self.id],
            "default_partner_ids": [self.partner_id.id],
            "default_composition_mode": "comment",
            "default_use_template": False,
            "default_attachment_ids": [(6, 0, attachment_ids)] if attachment_ids else False,
            "mail_post_autofollow": True,
        }
        return {
            "type": "ir.actions.act_window",
            "name": _("Envoyer par email"),
            "res_model": "mail.compose.message",
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "new",
            "context": ctx,
        }

