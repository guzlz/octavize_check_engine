# Part of Octavize CHECK ENGINE.
"""v19.0.38.0.0 (INC-1) — Ordre de reconditionnement `engine.refurbish.order`.

NOUVEAU sous-système atelier qui tourne EN PARALLÈLE du flux mrp legacy (MO
carrier + WO + unbuild). Objectif refonte : porter le cycle de reconditionnement
(décomposition / sablage / rectif / assemblage) sur un modèle custom mince qui
manipule directement des stock.move/stock.quant natifs, SANS mrp.production /
mrp.workorder / mrp.unbuild.

INC-1 = première brique : créer un OF, le confirmer, et DÉCOMPOSER le moteur
(consommer le VIN, produire toutes les pièces feuilles de la BOM sur le chariot)
via `engine.stock.flow.decompose_engine`, puis ouvrir le CQ « valorisation ».

L'OF ne touche RIEN du flux mrp : il lit la recette custom `engine.bom` (INC-2b)
et ne crée aucun ordre de fabrication. Les incréments suivants (sablage, rectif,
assemblage, livraison) viennent se greffer sur ce même modèle.
"""
import logging
from collections import Counter

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class EngineRefurbishOrder(models.Model):
    _name = "engine.refurbish.order"
    _description = "Ordre de reconditionnement moteur (parallèle mrp)"
    _order = "id desc"

    name = fields.Char(
        string="Référence",
        required=True,
        copy=False,
        readonly=True,
        index=True,
        default=lambda self: _("Nouveau"),
    )
    refurbished_product_id = fields.Many2one(
        "product.product",
        string="Moteur (variant)",
        required=True,
        help="Variant moteur reçu et à reconditionner (= produit porté par la "
             "BOM racine).",
    )
    bom_id = fields.Many2one(
        "engine.bom",
        string="Nomenclature",
        help="Nomenclature (engine.bom) qui pilote la décomposition du moteur "
             "et le dispatch des pièces vers les opérations de rectif.",
    )
    picking_type_id = fields.Many2one(
        "stock.picking.type",
        string="Type d'opération",
        domain="[('code', '=', 'refurbish')]",
        help="Type d'opération (Inventaire ▸ Types d'opérations) qui ancre l'OF "
             "de reconditionnement. Résolu automatiquement à la création.",
    )
    product_qty = fields.Float(
        string="Quantité",
        default=1.0,
        required=True,
        digits="Product Unit of Measure",
    )
    workflow_type = fields.Selection(
        selection=[
            ("matching", "Matching"),
            ("garantie", "Garantie"),
            ("es", "Échange standard"),
            ("usinage", "Usinage"),
            ("magasin_batch", "Fabrication magasin"),
        ],
        string="Type de flux",
        default="matching",
        required=True,
    )
    dossier_id = fields.Many2one(
        "engine.dossier",
        string="Dossier moteur",
        index=True,
        ondelete="set null",
        help="Dossier moteur associé. Si renseigné, chariot, propriétaire et "
             "lots produits y sont rattachés.",
    )
    # USINAGE : pièce-source. v19.0.38.14.0 (drop mrp) — reprend le rôle de
    # mrp.production.engine_dossier_piece_id (inverse de
    # engine.dossier.piece.production_ids), pour que le flux USINAGE custom
    # (rebuild F) tienne sur engine.refurbish.order.
    engine_dossier_piece_id = fields.Many2one(
        "engine.dossier.piece", string="Pièce usinage", index=True,
        ondelete="set null",
        help="Pièce reconditionnée par cet OF (flux USINAGE).",
    )
    # v19.0.38.159.0 (Inc 3a drop chariots) — CHAMPS CHARIOT SUPPRIMÉS :
    #   - package_id ("Chariot" de l'OF)
    #   - magasin_package_id (chariot magasin pièces extraites)
    # L'isolation des pièces se fait désormais par OWNER natif
    # (restrict_partner_id / quant.owner_id) au WIP, sans colis chariot. Le décompose
    # produit les pièces owner=client à l'emplacement WIP. Branches chariot dormantes
    # retirées (Lots 1 & 2 : wizards + dashboard ; Lot 3a : flux). Le modèle
    # stock.package (champs chariot) est purgé au Lot 3b.
    owner_id = fields.Many2one(
        "res.partner",
        string="Propriétaire du moteur",
        help="Propriétaire reporté sur toutes les pièces produites "
             "(traçabilité de la valeur en stock).",
    )
    lot_id = fields.Many2one(
        "stock.lot",
        string="Lot moteur (VIN)",
        help="Numéro de série moteur (VIN) consommé à la décomposition.",
    )
    # v19.0.38.162.0 (Inc 3B) — hiérarchie OF parent ↔ sous-OF. Un sous-OF de
    # rectification d'un sous-ensemble (culasse/bloc/vilo) est tiré par le
    # procurement du moteur au Go client (MTO, owner+workflow hérités du parent)
    # et rattaché ici à l'OF carrier ; un OF magasin (MTS orderpoint) reste sans
    # parent. Sert au gate de clôture cascade (la fab mère attend ses sous-OF
    # done) + à la traçabilité parent↔enfant.
    parent_refurbish_order_id = fields.Many2one(
        "engine.refurbish.order",
        string="OF parent",
        ondelete="set null",
        index=True,
        copy=False,
        help="OF carrier (moteur) dont cet OF est un sous-OF de rectification. "
             "Vide pour un OF carrier ou un OF de fabrication magasin autonome.",
    )
    child_refurbish_order_ids = fields.One2many(
        "engine.refurbish.order",
        "parent_refurbish_order_id",
        string="Sous-OF de rectification",
        help="Sous-OF de rectification des sous-ensembles tirés par cet OF "
             "(culasse / bloc / vilebrequin).",
    )
    # v19.0.38.178.0 — guidage novice « quoi faire maintenant » remonté du dossier
    # (engine.dossier._ENGINE_NEXT_ACTION), affiché en bandeau sur la fiche OF.
    engine_next_action_hint = fields.Char(
        related="dossier_id.engine_next_action_hint", string="Prochaine action",
    )
    engine_next_action_tone = fields.Char(related="dossier_id.engine_next_action_tone")

    company_id = fields.Many2one(
        "res.company",
        string="Société",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    state = fields.Selection(
        selection=[
            ("draft", "Brouillon"),
            ("confirmed", "Confirmé"),
            ("in_progress", "En cours"),
            ("done", "Terminé"),
            ("cancel", "Annulé"),
            # v19.0.38.37.0 — état terminal NoGo client : le flux réel a été
            # arrêté APRÈS retour client (pièces/moteur), distinct de 'cancel'
            # (= jamais démarré / erreur administrative). Voir action_reject_pre_of.
            ("refused", "Refusé (NoGo client)"),
        ],
        string="État",
        default="draft",
        required=True,
        copy=False,
    )
    operation_ids = fields.One2many(
        "engine.refurbish.operation",
        "refurbish_order_id",
        string="Opérations",
    )
    move_ids = fields.One2many(
        "stock.move",
        "engine_refurbish_order_id",
        string="Mouvements de stock",
    )
    # v19.0.38.37.0 — Vues de mouvements PAR PHASE (traçabilité propre, remplace
    # la lecture brute de move_ids qui mélange tout). Discriminées par
    # (sens vs emplacement production) × (produit == moteur cible ?), donc sans
    # dépendre d'un tag d'opération sur le move :
    #   - décompose : pièces PRODUITES depuis la production (src=prod, ≠ moteur)
    #   - conso assemblage : pièces CONSOMMÉES vers la production (dest=prod, ≠ moteur)
    #   - produit assemblage : le MOTEUR re-produit (src=prod, == moteur cible)
    decompose_move_ids = fields.One2many(
        "stock.move", compute="_compute_phase_move_ids",
        string="Mouvements décomposition",
    )
    assembly_consume_move_ids = fields.One2many(
        "stock.move", compute="_compute_phase_move_ids",
        string="Mouvements conso assemblage",
    )
    assembly_produce_move_ids = fields.One2many(
        "stock.move", compute="_compute_phase_move_ids",
        string="Mouvement moteur (assemblage)",
    )
    # Alias compat mrp.production : responsable + flag dépendances DAG.
    user_id = fields.Many2one(
        "res.users", string="Responsable",
        default=lambda self: self.env.user,
    )
    allow_workorder_dependencies = fields.Boolean(
        string="Dépendances opérations", default=True,
    )
    # Dates / origine : alias mrp.production (planning atelier rebâti en F).
    date_start = fields.Datetime(string="Date début", copy=False)
    date_finished = fields.Datetime(string="Date fin", copy=False)
    origin = fields.Char(string="Origine")
    move_count = fields.Integer(compute="_compute_counts")
    operation_count = fields.Integer(compute="_compute_counts")
    # v19.0.38.252.0 (Augustin) — navigation parent↔sous-OF par smart buttons.
    child_order_count = fields.Integer(compute="_compute_counts")
    # v19.0.38.159.0 (Inc 3a drop chariots) — chariot_quant_ids SUPPRIMÉ (ne lisait
    # que package_id.quant_ids, parti). Les composants présents se voient via
    # component_ids (statut live par owner/WIP), onglet « Composants ».
    # v19.0.38.93.0 — Composants ATTENDUS par la BOM (matérialisés à la
    # confirmation) : visibles dès le départ, avant même que le chariot soit
    # rempli, avec la qté réellement présente sur le chariot + statut en regard.
    component_ids = fields.One2many(
        "engine.refurbish.component", "refurbish_order_id", "Composants",
    )
    # v19.0.38.127.0 — données arbre (JSON) pour le widget repliable multiniveau
    # de l'onglet Composants (façon worktree BOM) : liste plate avec node_key /
    # parent_node_key / level reconstruite depuis l'ordre depth-first + le niveau.
    component_tree_data = fields.Json(
        compute="_compute_component_tree_data",
        string="Arbre composants",
    )

    @api.depends(
        "component_ids", "component_ids.level", "component_ids.sequence",
        "component_ids.qty_on_chariot", "component_ids.status",
        "component_ids.status_detail", "component_ids.expected_qty",
        "component_ids.is_subassembly", "component_ids.lot_names",
    )
    def _compute_component_tree_data(self):
        for order in self:
            rows = []
            stack = {}  # level -> node_key du dernier nœud vu à ce niveau
            status_labels = dict(
                self.env["engine.refurbish.component"]._fields["status"].selection
            )
            for comp in order.component_ids.sorted(key=lambda c: (c.sequence, c.id)):
                level = comp.level or 0
                node_key = "c%s" % comp.id
                parent_key = stack.get(level - 1, "") if level > 0 else ""
                stack[level] = node_key
                for deeper in [l for l in stack if l > level]:
                    stack.pop(deeper, None)
                rows.append({
                    "id": comp.id,
                    "product_id": comp.product_id.id,
                    "display_name": comp.product_id.display_name or "",
                    "level": level,
                    "node_key": node_key,
                    "parent_node_key": parent_key,
                    "sequence": comp.sequence,
                    "is_subassembly": bool(comp.is_subassembly),
                    "expected_qty": comp.expected_qty or 0.0,
                    "qty_on_chariot": comp.qty_on_chariot or 0.0,
                    "lot_names": comp.lot_names or "",
                    "status": comp.status or "",
                    "status_label": status_labels.get(comp.status, ""),
                    "status_detail": comp.status_detail or "",
                })
            order.component_tree_data = rows
    # v19.0.38.100.0 — session CQ « en cours » à afficher dans l'onglet Contrôle
    # qualité de l'OF (widget engine_control_session_structure, sans clic). La
    # session est créée au button_start de chaque opération ; ce champ pointe sur
    # celle de l'opération active. Même montage que sur les anciens OF mrp.
    active_control_session_id = fields.Many2one(
        "engine.control.session",
        string="Contrôle qualité en cours",
        compute="_compute_active_control_session_id",
    )
    # v19.0.38.104.0 — tous les contrôles qualité rattachés à l'OF (validés ou
    # non) : alimente le smart button de re-consultation.
    control_session_ids = fields.One2many(
        "engine.control.session", "engine_refurbish_order_id",
        string="Contrôles qualité",
    )
    control_session_count = fields.Integer(
        compute="_compute_control_session_count",
    )

    @api.depends("control_session_ids")
    def _compute_control_session_count(self):
        for order in self:
            order.control_session_count = len(order.control_session_ids)

    def action_view_control_sessions(self):
        """Smart button : ouvre tous les contrôles qualité du dossier moteur
        (toutes les sessions liées à l'OF). Re-consultation après validation."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Contrôles qualité — %s") % self.name,
            "res_model": "engine.control.session",
            "domain": [("engine_refurbish_order_id", "=", self.id)],
            "view_mode": "list,form",
            "context": {"create": False},
        }

    def action_view_child_orders(self):
        """v19.0.38.252.0 (Augustin) — smart button : les sous-OF de rectification
        (culasse/bloc/vilo) tirés par cet OF carrier. Ouvre directement le form si
        un seul sous-OF."""
        self.ensure_one()
        children = self.child_refurbish_order_ids
        if len(children) == 1:
            return {
                "type": "ir.actions.act_window",
                "res_model": "engine.refurbish.order",
                "res_id": children.id,
                "view_mode": "form",
            }
        return {
            "type": "ir.actions.act_window",
            "name": _("Sous-OF — %s") % self.name,
            "res_model": "engine.refurbish.order",
            "domain": [("parent_refurbish_order_id", "=", self.id)],
            "view_mode": "list,form",
            "context": {"create": False},
        }

    def action_view_parent_order(self):
        """v19.0.38.252.0 (Augustin) — smart button inverse : depuis un sous-OF,
        remonter à l'OF carrier (moteur) parent."""
        self.ensure_one()
        if not self.parent_refurbish_order_id:
            return False
        return {
            "type": "ir.actions.act_window",
            "res_model": "engine.refurbish.order",
            "res_id": self.parent_refurbish_order_id.id,
            "view_mode": "form",
        }

    def action_open_barcode_client_action(self):
        """v19.0.38.178.0 (Inc 4 scan) — ouvre la FICHE OF de l'opérateur.

        Cible de navigation du scan : appelée par stock.lot._get_active_
        operation_action (scan moteur) et par engine.dashboard.resolve_barcode
        (popup scan dashboard). Avant : méthode appelée mais JAMAIS définie →
        AttributeError dès qu'un moteur en démontage/sablage/rectif était scanné
        (bug latent, seul le canal tablette gelé l'atteignait). On amène l'opérateur
        sur l'OF (où il démarre/termine avec le CQ guidé) ; le scan ne déclenche
        aucun effet métier (décompose/finish) à l'aveugle."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.name or _("Ordre de fabrication"),
            "res_model": "engine.refurbish.order",
            "res_id": self.id,
            "view_mode": "form",
            "views": [[False, "form"]],
            "target": "current",
        }

    def _engine_lot_label_recordset(self):
        """v19.0.38.230.0 — Lots À ÉTIQUETER au démontage : les cores SÉRIÉS du
        dossier (bloc/vilo/culasses nues/AAC/IMS/pistons…), créés à la décompose
        (engine_dossier_id posé), HORS le moteur lui-même (motor_model_id set, qui
        a sa propre étiquette QR). Le n° de lot = l'identifiant scannable de chaque
        pièce (suivi, transferts, inventaire). Vide si pas de dossier."""
        self.ensure_one()
        dossier = self.dossier_id
        if not dossier:
            return self.env["stock.lot"].browse()
        return self.env["stock.lot"].search([
            ("engine_dossier_id", "=", dossier.id),
            ("motor_model_id", "=", False),
        ], order="name")

    def action_print_lot_labels(self):
        """v19.0.38.281.0 (Augustin) — Imprime les étiquettes ZPL des pièces
        sériées du dossier (Zebra 50×30 mm, ^XA…^XZ) EN UN CLIC via Zebra Browser
        Print. On rend le ZPL serveur (rapport qweb-text) et on retourne une
        action client 'engine_zebra_print' qui l'envoie à l'imprimante par défaut
        (https://127.0.0.1:9101). Si Browser Print est injoignable, le JS bascule
        en secours sur le téléchargement du .zpl (l'opérateur n'est jamais bloqué).

        Historique : v38.280 tentait un PDF via le driver Windows (sortait des A4
        minuscules, format Zebra non respecté) → retour au ZPL + Browser Print une
        fois ce dernier installé et joignable sur le poste. Réimprimable (bouton,
        pas auto)."""
        self.ensure_one()
        lots = self._engine_lot_label_recordset()
        if not lots:
            raise UserError(_(
                "Aucune pièce sériée à étiqueter pour %s — le démontage "
                "a-t-il été effectué ? (Les n° de lot sont créés à la "
                "décomposition.)", self.name,
            ))
        report = self.env.ref(
            "octavize_check_engine.action_subassembly_label_zebra"
        )
        # qweb-text : le contenu rendu EST le flux ZPL brut.
        zpl, _rtype = report._render_qweb_text(report.report_name, lots.ids)
        if isinstance(zpl, bytes):
            zpl = zpl.decode("utf-8")
        # Filename du secours : la réf OF contient des « / » invalides en nom de
        # fichier (REF/2026/0217) → on les remplace.
        safe_name = (self.name or str(self.id)).replace("/", "-")
        return {
            "type": "ir.actions.client",
            "tag": "engine_zebra_print",
            "params": {
                "zpl": zpl,
                "filename": "Etiquettes-%s.zpl" % safe_name,
                "label_count": len(lots),
            },
        }

    @api.depends(
        "operation_ids.state",
        "operation_ids.control_session_id",
        "operation_ids.control_session_id.state",
    )
    def _compute_active_control_session_id(self):
        """Session CQ à présenter dans l'onglet : UNIQUEMENT un contrôle non
        clôturé (en cours de saisie). Priorité à l'opération EN COURS, sinon le
        1ᵉʳ contrôle non validé. Une fois TOUS les contrôles validés, plus de
        session active → l'onglet disparaît (v19.0.38.104.0). On les retrouve via
        le bouton « Voir le CQ » de la ligne ou le smart button « Contrôles »."""
        for order in self:
            ops = order.operation_ids
            in_progress = ops.filtered(
                lambda o: o.state == "progress" and o.control_session_id
                and o.control_session_id.state not in ("validated", "cancelled")
            )
            if in_progress:
                order.active_control_session_id = in_progress[0].control_session_id
                continue
            pending = ops.filtered(
                lambda o: o.control_session_id
                and o.control_session_id.state not in ("validated", "cancelled")
            )
            order.active_control_session_id = (
                pending[0].control_session_id if pending else False
            )

    @api.depends("move_ids", "operation_ids", "child_refurbish_order_ids")
    def _compute_counts(self):
        for order in self:
            order.move_count = len(order.move_ids)
            order.operation_count = len(order.operation_ids)
            order.child_order_count = len(order.child_refurbish_order_ids)

    @api.depends(
        "move_ids.state", "move_ids.location_id", "move_ids.location_dest_id",
        "move_ids.product_id", "refurbished_product_id",
    )
    def _compute_phase_move_ids(self):
        for order in self:
            target = order.refurbished_product_id
            done = order.move_ids.filtered(lambda m: m.state == "done")
            order.decompose_move_ids = done.filtered(
                lambda m: m.location_id.usage == "production"
                and m.product_id != target
            )
            order.assembly_consume_move_ids = done.filtered(
                lambda m: m.location_dest_id.usage == "production"
                and m.product_id != target
            )
            order.assembly_produce_move_ids = done.filtered(
                lambda m: m.location_id.usage == "production"
                and m.product_id == target
            )

    # Alias compat mrp.production.is_usinage — lu par le scan handler + le
    # dossier (production_ids.filtered(lambda p: not p.is_usinage)). True = flux
    # USINAGE (pièces seules, pas de moteur démonté).
    is_usinage = fields.Boolean(
        compute="_compute_is_usinage", store=True,
        string="Flux usinage",
    )

    @api.depends("workflow_type")
    def _compute_is_usinage(self):
        for order in self:
            order.is_usinage = order.workflow_type == "usinage"

    # Alias compat mrp.production.is_reconstruction — lu par le dashboard
    # ES / constructibilité (recherche des MO de reconstruction make-to-stock,
    # ex. engine_dashboard `[("is_reconstruction", "=", True)]`). True =
    # fabrication magasin (moteur reconstruit POUR LE STOCK, workflow
    # 'magasin_batch'), par opposition aux OF carrier client (matching/es/
    # garantie/usinage). v19.0.38.35.4 — drop mrp : le champ existait sur
    # mrp.production, non porté au drop → crash dashboard ES. Recâblé ici.
    is_reconstruction = fields.Boolean(
        compute="_compute_is_reconstruction", store=True,
        string="Fabrication magasin",
    )

    @api.depends("workflow_type")
    def _compute_is_reconstruction(self):
        for order in self:
            order.is_reconstruction = order.workflow_type == "magasin_batch"

    # ------------------------------------------------------------------
    # Création / séquence
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("name") or vals.get("name") == _("Nouveau"):
                seq = self.env["ir.sequence"].next_by_code(
                    "engine.refurbish.order"
                )
                vals["name"] = seq or _("Nouveau")
        orders = super().create(vals_list)
        # Ancre du type d'opération natif (Inventaire), scopée à la société de
        # l'OF. Résolu ICI et pas en default= : un default s'exécute à l'init de
        # colonne avec une société env potentiellement fausse (Flat Experts) →
        # crossover multi-société au create du picking type.
        for order in orders:
            if not order.picking_type_id and order.company_id:
                pt = order.company_id._get_engine_refurbish_picking_type()
                if pt:
                    order.picking_type_id = pt.id
        return orders

    def write(self, vals):
        """v19.0.38.94.0 — Quand la BOM est (re)posée sur un OF déjà confirmé
        (cas matching : la variante exacte + sa recette sont parfois résolues APRÈS
        la confirmation → bom_id passe de vide/devinée à la bonne), on (re)matérialise
        les composants attendus pour que l'onglet « Composants » soit rempli AVANT
        le démontage, sans attendre que le chariot se remplisse."""
        bom_changed = []
        if "bom_id" in vals:
            bom_changed = self.filtered(
                lambda o: o.bom_id.id != vals.get("bom_id")
            )
        res = super().write(vals)
        for order in bom_changed:
            if order.bom_id and order.state in ("confirmed", "in_progress"):
                order._engine_ensure_components(force=True)
        return res

    # ------------------------------------------------------------------
    # Helpers résolution dossier
    # ------------------------------------------------------------------

    @api.onchange("refurbished_product_id")
    def _onchange_refurbished_product_id(self):
        """Pré-remplit la BOM moteur depuis le variant cible (recette lue)."""
        for order in self:
            if order.refurbished_product_id and not order.bom_id:
                order.bom_id = self.env["engine.bom"]._engine_bom_find(
                    order.refurbished_product_id,
                    company_id=(order.company_id or self.env.company).id,
                )

    @api.onchange("dossier_id")
    def _onchange_dossier_id(self):
        """Résout propriétaire / lot moteur depuis le dossier.

        v19.0.38.159.0 (Inc 3a drop chariots) — plus de résolution chariot
        (package_id supprimé) : l'isolation des pièces est portée par l'owner."""
        for order in self:
            dossier = order.dossier_id
            if not dossier:
                continue
            if not order.owner_id:
                order.owner_id = dossier.owner_id
            if not order.lot_id and dossier.lot_id:
                order.lot_id = dossier.lot_id
            if not order.workflow_type and dossier.type_OF:
                order.workflow_type = (dossier.type_OF or "").lower() or "matching"

    def _engine_resolve_from_dossier(self):
        """Idempotent (sans onchange) — complète owner/lot depuis le dossier au
        moment de la confirmation, si non saisis manuellement.

        v19.0.38.159.0 (Inc 3a drop chariots) — plus de résolution chariot."""
        self.ensure_one()
        dossier = self.dossier_id
        if not dossier:
            return
        vals = {}
        if not self.owner_id and dossier.owner_id:
            vals["owner_id"] = dossier.owner_id.id
        if not self.lot_id and dossier.lot_id:
            vals["lot_id"] = dossier.lot_id.id
        if vals:
            self.write(vals)

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------

    def action_confirm(self):
        """Confirme l'OF + crée les opérations.

        INC-1 : une seule opération de décomposition (operation_type='decompose').
        Les incréments suivants ajouteront sablage / rectif / assemblage.
        """
        for order in self:
            if order.state != "draft":
                continue
            if not order.refurbished_product_id:
                raise UserError(_("Renseigne le moteur cible avant de confirmer."))
            # Résolution BOM si absente (recette custom engine.bom).
            # v19.0.38.201.0 (Inc L) — JAMAIS pour l'usinage : la pièce usinée est
            # livrée TELLE QUELLE (pas de décomposition ni de nomenclature). Un
            # bom_id auto-résolu y générerait des composants attendus parasites.
            if not order.bom_id and order.workflow_type != "usinage":
                bom = self.env["engine.bom"]._engine_bom_find(
                    order.refurbished_product_id, company_id=order.company_id.id,
                )
                if bom:
                    order.bom_id = bom.id
            order._engine_resolve_from_dossier()
            order.state = "confirmed"
            order._engine_ensure_operations()
            order._engine_ensure_components()
            # v19.0.38.159.0 (Inc 3a drop chariots) — _engine_ensure_fabrication_chariot
            # SUPPRIMÉ : la fab magasin (make-to-stock) réserve les composants au stock
            # société à la production (produce_from_stock), sans chariot.
        return True

    # v19.0.38.157.0 — action_fill_chariot RETIRÉE : ouvrait le wizard
    # engine.refurbish.fill.chariot.wizard (fab magasin), supprimé avec les 7
    # wizards chariot dormants (refonte lot 1). Le complétage réel du chariot
    # passe par action_complete_chariot_missing.

    def _engine_assembled_leaf_coverage(self):
        """v19.0.38.125.0 — Quantité de chaque feuille déjà INTÉGRÉE dans un
        sous-ensemble ASSEMBLÉ présent au WIP (ex. culasse assemblée matérialisée à
        la rectif). Un produit présent qui a une sous-BOM est un assemblage : ses
        feuilles (explosées × qté présente) sont « couvertes » et ne doivent pas
        compter comme manquantes ni absentes.

        v19.0.38.159.0 (Inc 3a drop chariots) — lit les quants par OWNER (WIP) au
        lieu du chariot (package_id supprimé). Owner absent (fab magasin) : pas de
        couverture (rien à intégrer côté chariot).

        Returns: dict {product_id: qty_couverte}."""
        self.ensure_one()
        coverage = {}
        owner = self.owner_id
        if not owner:
            return coverage
        Bom = self.env["engine.bom"]
        company_id = self.company_id.id
        present = self.env["stock.quant"].search([
            ("owner_id", "=", owner.id),
            ("location_id.usage", "=", "internal"),
            ("quantity", ">", 0),
        ])
        for q in present:
            sub_bom = Bom._engine_bom_find(q.product_id, company_id=company_id)
            if not sub_bom or not sub_bom.bom_line_ids:
                continue  # vraie feuille, pas un nœud d'assemblage
            for leaf, qty in sub_bom._engine_explode_leaves(
                q.product_id, q.quantity,
            ).items():
                coverage[leaf.id] = coverage.get(leaf.id, 0.0) + qty
        return coverage

    def action_complete_chariot_missing(self):
        """v19.0.38.96.0 (Augustin) — Magasinier : COMPLÉTER avec les pièces
        MANQUANTES avant la fabrication. Manquant = quantité attendue (BOM, onglet
        Composants) − quantité présente, par produit (hors pièces toujours
        remplacées). Les pièces étant FONGIBLES, on récupère la QUANTITÉ au stock
        société. Génère un transfert interne stock → atelier (WIP) à scanner/valider
        par le magasin.

        v19.0.38.159.0 (Inc 3a drop chariots) — plus de chariot : le transfert de
        complétage dépose les pièces à l'emplacement atelier (WIP) ; l'isolation
        reste portée par l'owner. La présence se lit via component_ids (qty_on_chariot
        = quantité au WIP par owner) et la couverture par sous-ensembles assemblés."""
        self.ensure_one()
        # v19.0.38.125.0 — feuilles déjà INTÉGRÉES dans un sous-ensemble assemblé
        # présent au WIP (ex. culasse assemblée matérialisée à la rectif) → elles ne
        # sont PAS manquantes (sinon « Compléter » les re-poserait alors qu'elles
        # sont dans l'assemblé).
        coverage = self._engine_assembled_leaf_coverage()
        missing = []
        for comp in self.component_ids:
            if comp.always_replace or comp.is_subassembly or not comp.product_id:
                # v19.0.38.126.0 — un nœud sous-ensemble n'est pas une pièce brute
                # à reposer (il s'assemble à partir de ses feuilles).
                continue
            covered = coverage.get(comp.product_id.id, 0.0)
            need = (
                (comp.expected_qty or 0.0)
                - (comp.qty_on_chariot or 0.0)
                - covered
            )
            if need > 0:
                missing.append((comp.product_id, need))
        if not missing:
            raise UserError(_(
                "Aucune pièce manquante à reposer : tout est déjà présent."
            ))
        picking = self.env["engine.stock.flow"].create_fill_chariot_picking(
            self, missing,
        )
        return {
            "type": "ir.actions.act_window",
            "name": _("Compléter les pièces — à scanner"),
            "res_model": "stock.picking",
            "res_id": picking.id,
            "view_mode": "form",
            "target": "current",
        }

    def _engine_resolve_bom_and_operations(self):
        """v19.0.38.25.2 — (Ré)résout la BOM depuis refurbished_product_id et régénère
        le routing si la BOM n'avait pas pu être résolue à la création. Cas : l'OF
        est créé à la PLANIF réception, AVANT que le variant moteur exact (ex.
        EVO 2 / 422) soit connu → product = 1ʳᵉ variante du template → BOM
        introuvable → chemin dégradé (1 op « Décomposition »). À la réception
        PHYSIQUE, le variant scanné est connu (refurbished_product_id resynchronisé) →
        on résout la BOM et on régénère les opérations depuis le routing.

        No-op si la BOM résolue est déjà celle de l'OF. Ne régénère que les
        opérations encore en attente (préserve celles déjà démarrées/terminées).

        v19.0.38.93.0 — PURGE de la BOM périmée. Avant : `if not bom: return`
        laissait l'OF porter la BOM d'une variante DEVINÉE (1ʳᵉ variante du type,
        ex. EVO 2) quand la variante réelle reçue (ex. EVO 1) n'a PAS de recette
        propre. Résultat : `bom_id` truthy mais incohérent → réception passait avec
        des ops EVO 2 sur un moteur EVO 1. Désormais, si la résolution sur la
        variante réelle ne ramène rien, on REMET `bom_id` à False et on retire les
        ops non démarrées → l'OF reste sans recette (démontage bloqué par
        `_engine_start_blocking_reason`) jusqu'à création de la BOM de la variante.
        """
        self.ensure_one()
        bom = self.env["engine.bom"]._engine_bom_find(
            self.refurbished_product_id, company_id=self.company_id.id,
        )
        if self.bom_id == bom:
            # Déjà la bonne BOM, ou déjà sans BOM ET toujours introuvable.
            return
        self.bom_id = bom.id if bom else False
        # Retire les opérations non démarrées (chemin dégradé / BOM périmée) puis
        # ré-instancie depuis la BOM résolue (filtré par flux). Idempotent.
        # Préserve les opérations déjà démarrées/terminées.
        self.operation_ids.filtered(
            lambda o: o.state in ("ready", "pending")
        ).unlink()
        if not self.operation_ids:
            self._engine_ensure_operations()
        # BOM résolue tardivement (réception) : (re)matérialise les composants.
        # Sans BOM (variante sans recette), rien à matérialiser.
        if self.bom_id:
            self._engine_ensure_components(force=True)

    def _engine_ensure_components(self, force=False):
        """v19.0.38.93.0 — Matérialise les composants ATTENDUS de l'OF depuis sa
        nomenclature (feuilles checklist explosées, agrégées par produit). Donne la
        vue « attendu BOM » dès la confirmation, avant que le chariot soit rempli ;
        la qté présente sur le chariot + le statut sont calculés en regard (live).
        Idempotent : ne recrée pas si déjà présents (sauf force=True après
        résolution tardive de la BOM).

        Args:
            force (bool): True = wipe + recrée (BOM résolue/changée).

        Returns:
            engine.refurbish.component — les composants (créés ou existants).
        """
        self.ensure_one()
        Component = self.env["engine.refurbish.component"]
        if self.component_ids and not force:
            return self.component_ids
        bom = self.bom_id
        if not bom:
            return Component
        if force and self.component_ids:
            self.component_ids.unlink()
        # v19.0.38.126.0 — onglet Composants = ARBRE de la nomenclature (worktree
        # BOM) : 1 ligne par nœud (sous-ensembles normaux + kits phantom +
        # feuilles + toujours-remplacées), avec niveau d'indentation. La qté
        # réellement sur le chariot est calculée en regard → on voit le
        # sous-ensemble assemblé passer de 0 à 1 et ses feuilles de N à 0.
        nodes = bom._engine_structure_for_components()
        vals = []
        seq = 0
        for node in nodes:
            if node["optional"]:
                continue  # composant optionnel (chemises) — ajouté au besoin
            seq += 10
            vals.append({
                "refurbish_order_id": self.id,
                "sequence": seq,
                "product_id": node["product"].id,
                "expected_qty": node["qty"],
                "level": node["level"],
                "is_subassembly": node["is_subassembly"],
                "always_replace": node["always_replace"],
            })
        return Component.create(vals)

    def _engine_ensure_operations(self):
        """Instancie les opérations de l'OF DEPUIS le routing de sa nomenclature
        (engine.bom.operation : décompose → sablage → rectif/kit → assemblage).
        Si la BOM n'a pas encore de routing, on le seede. Postes = engine.workcenter
        (jamais mrp.workcenter). Idempotent (rien si l'OF a déjà ses opérations).
        """
        self.ensure_one()
        # Filet : matérialise aussi les composants attendus partout où les
        # opérations le sont (idempotent ; no-op si déjà faits ou sans BOM).
        self._engine_ensure_components()
        if self.operation_ids:
            return
        Operation = self.env["engine.refurbish.operation"]
        bom = self.bom_id
        if not bom:
            # v19.0.38.25.3 — PAS de nomenclature résolue : on NE crée PLUS d'op
            # « Décomposition » factice. Elle masquait le vrai problème (BOM non
            # résolue) et apparaissait alors que l'utilisateur n'a jamais
            # configuré de « décomposition ». On logue un warning clair ; l'OF
            # reste SANS opération tant que la BOM n'est pas résolue. La réception
            # physique la résout (variant moteur connu) via
            # _engine_resolve_bom_and_operations → le routing complet est généré.
            _logger.warning(
                "[refurbish] OF %s : aucune nomenclature engine.bom résolue pour "
                "%s — opérations NON générées (résolue à la réception physique).",
                self.name, self.refurbished_product_id.display_name,
            )
            return
        bom_ops = bom.operation_ids or bom._engine_seed_operations()
        # v19.0.38.138.0 — Routing CONDITIONNÉ PAR FLUX, porté par le POSTE
        # (engine.workcenter.serves_*) : on n'instancie une opération que si son
        # poste dessert le flux (workflow_type) de cet OF. Remplace les anciens
        # filtres hardcodés en Python (« fab magasin saute le démontage » v38.87 ;
        # « ES s'arrête au sablage » introduit puis retiré le 2026-06-08) par UN
        # SEUL mécanisme uniforme, paramétrable en UI sur le poste et hérité par
        # toutes les BOM (toute nouvelle BOM réutilisant ces postes a le bon
        # routing sans config par BOM — reproductible). Défauts (modifiables) :
        #   - démontage (decompose) : tous SAUF fab magasin (pas de moteur client
        #     à démonter ; le chariot est rempli depuis le stock).
        #   - rectif / fabrication (assembly) : tous SAUF ES — le dossier ES
        #     s'arrête à l'entrée magasin (spec §3 Phases D→H) ; la rectif + la
        #     refab sont reprises par la FABRICATION MAGASIN, déconnectée du
        #     dossier ES (§3.bis). Sans ce filtre l'OF ES héritait du routing
        #     matching complet (7 ops au lieu de 2).
        # Les sauts FINS par verdict (rectif optionnelle vide) restent gérés par
        # is_optional ; l'expert peut moduler les opérations d'un OF à la main.
        bom_ops = bom_ops.filtered(
            lambda o: o.workcenter_id._serves_workflow(self.workflow_type)
        )
        for bom_op in bom_ops:
            Operation.create(bom_op._engine_operation_vals(self))

    def _engine_subassemblies_to_refurbish(self):
        """v19.0.38.164.0 (Lot 3B-2 — fondation sous-OF de rectification, PURE
        LECTURE).

        Regroupe les lots verdict=repair (repair_state='to_repair') du dossier
        PAR sous-ensemble NORMAL sérialisé qui les porte (Culasse-asm B1 386 /
        B2 387 / Short-bloc 983), via le nouvel index BOM
        `_build_leaf_to_serial_subassembly_index`. C'est la cartographie qui
        permettra (LOT SUIVANT) de tirer un sous-OF de rectification par
        sous-ensemble. Ici on se contente de la CALCULER — aucun sous-OF n'est
        créé, l'inline rectif du carrier reste 100% actif.

        AUCUN effet de bord : ne crée rien, ne réserve rien, ne touche aux ops
        ni aux moves.

        Returns:
            dict {product.product (sous-ensemble sérialisé) : stock.lot
            recordset (lots to_repair lui appartenant)}. {} si pas de dossier /
            pas de BOM.
        """
        self.ensure_one()
        bom = self.bom_id
        dossier = self.dossier_id
        if not bom or not dossier:
            return {}
        leaf_to_sub = bom._build_leaf_to_serial_subassembly_index()
        if not leaf_to_sub:
            return {}
        Lot = self.env["stock.lot"]
        lots = Lot.search([
            ("engine_dossier_id", "=", dossier.id),
            ("repair_state", "=", "to_repair"),
        ])
        result = {}
        for lot in lots:
            sub = leaf_to_sub.get(lot.product_id.id)
            if not sub:
                continue
            result.setdefault(sub, Lot.browse())
            result[sub] |= lot
        return result

    # ------------------------------------------------------------------
    # Sous-OF de rectification (Inc 3B core v19.0.38.165.0 ; généralisé
    # tout sous-ensemble rectifiable v19.0.38.172.0)
    # ------------------------------------------------------------------

    def _engine_rectif_subassemblies(self):
        """Sous-ensembles RECTIFIABLES (NORMAL, `tracking='serial'`, porteur
        d'un `engine_rectif_mode`) présents dans la BOM du carrier — cibles des
        sous-OF de rectification.

        v19.0.38.172.0 — GÉNÉRALISÉ depuis _engine_culasse_subassemblies :
        modèle UNIFORME (décision Augustin) = TOUT sous-ensemble normal sérialisé
        portant un mode rectif (culasse / bloc / vilebrequin) part dans son propre
        sous-OF. Le carrier ne porte AUCUNE rectif inline (que Démontage → Sablage
        → Montage final).

        Source = `_build_leaf_to_serial_subassembly_index` (mapping feuille →
        sous-ensemble sérialisé ancêtre), dont on retient les VALEURS dont le
        `engine_rectif_mode` est TRUTHY. PLUS DE HARDCODE 'culasse' : la sélection
        se fait par mode rectif présent + nœud normal sérialisé.

        RÉTRO-COMPAT : tant que bloc/vilo sont encore des kits `phantom` en base
        (bascule data ultérieure via MCP), l'index ne retient JAMAIS un nœud
        phantom (cf _build_leaf_to_serial_subassembly_index, filtre
        `type == 'normal'` + `tracking == 'serial'`) → seule la culasse (déjà
        normal série) ressort → comportement IDENTIQUE à aujourd'hui. Quand
        bloc/vilo deviendront normal+série, ils seront pris automatiquement.

        Returns:
            product.product recordset (sous-ensembles distincts), trié id.
        """
        self.ensure_one()
        bom = self.bom_id
        if not bom:
            return self.env["product.product"]
        index = bom._build_leaf_to_serial_subassembly_index()
        subs = self.env["product.product"]
        for sub in index.values():
            # Mode rectif truthy = culasse / bloc / vilebrequin. Le nœud est déjà
            # garanti NORMAL + série par l'index (les phantom non sérialisés sont
            # exclus en amont) → rétro-compat phantom bloc/vilo sans test ici.
            if (sub.product_tmpl_id.engine_rectif_mode
                    and sub not in subs):
                subs |= sub
        # v19.0.39.0.0 (ré-étagement BOM — décision Augustin 2026-06-10) — un CORE
        # sérialisé porteur d'un engine_rectif_mode posé DIRECTEMENT en feuille du
        # carrier est aussi une cible de sous-OF. L'index ci-dessus ne le capte que
        # s'il a une sous-BOM (cas du bloc core : sa BOM « pose chemises » le rend
        # nœud-ancêtre). Le VILO core, lui, n'a AUCUNE sous-BOM d'assemblage (rectif
        # pure) → il reste une feuille nue, jamais valeur de l'index : on le récupère
        # ici en scannant les lignes directes. Non-optionnel uniquement (une pièce
        # « posée à la main » optionnelle n'est pas un sous-ensemble à rectifier).
        for line in bom.bom_line_ids:
            prod = line.product_id
            if (not line.optional and prod
                    and prod.tracking == "serial"
                    and prod.product_tmpl_id.engine_rectif_mode
                    and prod not in subs):
                subs |= prod
        return subs.sorted("id")

    def _engine_create_rectif_subofs(self):
        """v19.0.38.165.0 (Inc 3B core) / v19.0.38.172.0 (généralisé tout
        sous-ensemble) — Crée (idempotent) UN sous-OF de reconditionnement par
        SOUS-ENSEMBLE rectifiable (culasse 386/387, et — après bascule data —
        bloc / vilebrequin) de la BOM du carrier.

        Appelé au Go client (engine.process.orchestrator.activate_after_go) pour
        les flux qui démontent le moteur client (matching / garantie). Chaque
        sous-OF :
          - cible le sous-ensemble assemblé (refurbished_product_id),
          - porte la BOM de CE sous-ensemble (feuilles core + visserie…),
          - hérite owner_id / dossier_id / company_id / workflow_type du carrier,
          - est rattaché au carrier (parent_refurbish_order_id),
          - est confirmé → seede RECT → ASSY (branche `sub_mode` du routing ;
            v19.0.38.172.0 : SANS Sablage — le sablage est fait UNE FOIS au
            carrier, décision A Augustin).

        Le sous-OF tourne TOUJOURS pour matching/garantie : l'assemblage du
        sous-ensemble a lieu quel que soit le verdict keep/repair (le verdict
        n'affecte QUE si le core est rectifié au RECT du sous-OF — comportement
        conservé de l'inline). C'est l'ASSY du sous-OF qui matérialise le
        sous-ensemble assemblé (engine.refurbish.operation.button_finish →
        reassemble_subassembly).

        `lot_id` du sous-OF : LAISSÉ VIDE. Le sous-ensemble assemblé n'a pas de
        VIN moteur ; son lot de série est créé à la matérialisation (reassemble_
        subassembly). Le sous-OF n'en a pas besoin : son CQ rectif résout le lot
        moteur depuis le dossier (cf engine_refurbish_operation._engine_open_control,
        `motor_lot = order.lot_id or dossier.lot_id`). Le core décomposé (lot
        série au WIP owner) est consommé par le RECT/ASSY via la BOM, sans avoir
        à le pointer ici (les feuilles de CE sous-ensemble sont bank/sous-ensemble
        distinctes).

        RÉTRO-COMPAT : avec bloc/vilo encore phantom en base,
        _engine_rectif_subassemblies ne ramène que la culasse → un seul sous-OF
        (culasse), comme aujourd'hui. Aucun sous-OF n'est jamais créé pour un
        phantom.

        Idempotent : skip si un sous-OF non-annulé existe déjà pour ce
        sous-ensemble.

        Returns:
            engine.refurbish.order — les sous-OF (créés + déjà existants actifs).
        """
        self.ensure_one()
        Order = self.env["engine.refurbish.order"]
        Bom = self.env["engine.bom"]
        # Garde-fou : un sous-OF ne crée pas de sous-OF (pas de récursion).
        if self.parent_refurbish_order_id:
            return Order
        company = self.company_id or self.env.company
        subs = self._engine_rectif_subassemblies()
        if not subs:
            return Order
        # v19.0.38.279.0 (décision Augustin 2026-06-10 — B1 E2E) — un sous-OF rectif
        # n'est créé QUE si l'un des deux est vrai :
        #   (a) le sous-ensemble est un PRODUIT ASSEMBLÉ DISTINCT de son core
        #       (culasse nue → culasse assemblée 386/387) : son sous-OF doit tourner
        #       MÊME en all-keep car il MATÉRIALISE le composant attendu par la BOM
        #       moteur (sans lui, le montage final ne trouve pas la culasse) ;
        #   (b) au moins un core de ce sous-ensemble a verdict=réparer
        #       (lot repair_state='to_repair' du dossier mappé à ce sous-ensemble).
        # Sinon (rectif EN PLACE — bloc/vilo — ET tout keep), AUCUN sous-OF : il ne
        # ferait rien (rien à rectifier, rien à assembler) et resterait bloqué
        # `confirmed`/op `cancel`, gelant le gate fab (bug B1, vilo all-keep). Le
        # core keep voyage tel quel et est consommé directement au montage final.
        repair_modes = self._engine_repair_modes_in_dossier()
        created = Order
        for sub_product in subs:
            existing = self.child_refurbish_order_ids.filtered(
                lambda o, c=sub_product: o.refurbished_product_id == c
                and o.state != "cancel"
            )
            if existing:
                created |= existing[:1]
                continue
            sub_bom = Bom._engine_bom_find(sub_product, company_id=company.id)
            # Critère (a) : la BOM du sous-ensemble assemble un produit fini distinct
            # (ligne non-optionnelle, produit sérié ≠ le sous-ensemble lui-même).
            assembles_distinct = bool(sub_bom) and any(
                (not bl.optional) and bl.product_id != sub_product
                and bl.product_id.tracking == "serial"
                for bl in sub_bom.bom_line_ids
            )
            # Critère (b) : un core verdict=réparer couvre ce sous-ensemble (par
            # mode rectif : culasse/bloc/vilebrequin).
            sub_mode = sub_product.product_tmpl_id.engine_rectif_mode
            needs_repair = bool(sub_mode and sub_mode in repair_modes)
            if not (assembles_distinct or needs_repair):
                _logger.info(
                    "[refurbish] Sous-OF rectif SKIP %s (%s) — ni assemblage "
                    "distinct ni verdict réparer (all-keep, rectif en place). "
                    "Le core voyage tel quel au montage. Parent %s.",
                    sub_product.display_name, sub_mode or "—", self.name,
                )
                continue
            sub = Order.create({
                "refurbished_product_id": sub_product.id,
                "bom_id": sub_bom.id if sub_bom else False,
                "workflow_type": self.workflow_type,
                "owner_id": self.owner_id.id or False,
                "dossier_id": self.dossier_id.id or False,
                "parent_refurbish_order_id": self.id,
                "company_id": company.id,
            })
            sub.action_confirm()
            # v19.0.38.165.0 (Inc 3B core) — DISPATCH des verdicts CQ propres à CE
            # sous-ensemble vers la RECT du sous-OF (préserve le comportement de
            # l'inline : les cores verdict=repair sont marqués `repaired` à la
            # rectif du sous-OF). Le dispatch lit les lots to_repair du dossier
            # mappés par le leaf_to_kit de la BOM du sous-OF → seules les feuilles
            # de CE sous-ensemble atterrissent ici (isolation B1↔B2, bloc↔vilo).
            # No-op sans dossier (E2E autonome) ou sans lot to_repair (verdict
            # all-keep : le sous-ensemble s'assemble quand même, comme l'inline).
            if sub.dossier_id:
                sub._engine_dispatch_repair_verdicts()
            created |= sub
            _logger.info(
                "[refurbish] Sous-OF rectif %s créé (%s, mode %s) — parent "
                "carrier %s, owner %s.",
                sub.name, sub_product.display_name,
                sub_product.product_tmpl_id.engine_rectif_mode or "—", self.name,
                self.owner_id.display_name if self.owner_id else "—",
            )
        return created

    # v19.0.38.172.0 — ALIAS de compat rétro : l'ancien nom 'culasse' reste
    # appelable (sécurité si un appelant externe / test n'a pas été recâblé). Le
    # comportement est identique (généralisé tout sous-ensemble rectifiable).
    _engine_create_culasse_subofs = _engine_create_rectif_subofs

    def _engine_repair_modes_in_dossier(self):
        """v19.0.38.279.0 (B1) — Ensemble des MODES rectif (culasse / bloc /
        vilebrequin) qui ont au moins un core verdict=réparer dans le dossier.

        Sert au filtre de création des sous-OF rectif : un sous-ensemble dont
        AUCUN core n'est à réparer (et qui n'assemble pas un produit distinct) ne
        reçoit pas de sous-OF (cf _engine_create_rectif_subofs critère b).

        Le mode d'un lot to_repair est résolu via le mapping feuille → kit ancêtre
        (`_build_leaf_to_kit_index`, le MÊME que le dispatch des verdicts), dont on
        lit l'`engine_rectif_mode`. Filet : si la feuille n'est pas mappée (core
        posé directement, ex. vilo nu), on lit son mode propre.

        Returns:
            set[str] — modes rectif ('culasse','bloc','vilebrequin') à réparer.
        """
        self.ensure_one()
        dossier = self.dossier_id
        bom = self.bom_id
        if not dossier or not bom:
            return set()
        Lot = self.env["stock.lot"]
        Product = self.env["product.product"]
        lots = Lot.search([
            ("engine_dossier_id", "=", dossier.id),
            ("repair_state", "=", "to_repair"),
        ])
        if not lots:
            return set()
        try:
            leaf_to_kit = bom._build_leaf_to_kit_index()
        except Exception:  # noqa: BLE001
            leaf_to_kit = {}
        modes = set()
        for lot in lots:
            kit_pid = leaf_to_kit.get(lot.product_id.id)
            mode = (
                Product.browse(kit_pid).product_tmpl_id.engine_rectif_mode
                if kit_pid else False
            )
            # Filet : core posé directement en feuille (vilo nu) → mode propre.
            if not mode:
                mode = lot.product_id.product_tmpl_id.engine_rectif_mode
            if mode:
                modes.add(mode)
        return modes

    def _engine_dispatch_repair_verdicts(self):
        """v19.0.38.3.0 (INC-2c) — Après validation du CQ valorisation : dispatch
        les lots verdict=repair (repair_state='to_repair', posé par
        engine.control.session._create_serial_lots_for_diag_parts) dans les
        `repair_lot_ids` des opérations rectif, via le MÊME index leaf_to_kit que
        la création des ops (kit_product_id). Puis auto-cancel des ops rectif
        optionnelles vides + passage des survivantes en `ready`.

        Jumeau refurbish de
        engine_control_session._dispatch_repair_verdicts_to_workorders.
        Idempotent (M2M (4, id)).

        Returns:
            int — nombre de pièces dispatchées.
        """
        self.ensure_one()
        bom = self.bom_id
        dossier = self.dossier_id
        if not bom or not dossier:
            return 0
        rectif_ops = self.operation_ids.filtered(
            lambda o: o.operation_type == "rectif" and o.state != "cancel"
        )
        if not rectif_ops:
            return 0
        ops_by_kit = {
            o.kit_product_id.id: o for o in rectif_ops if o.kit_product_id
        }
        ops_by_sub = {}
        for o in rectif_ops:
            ops_by_sub.setdefault(o.subassembly, []).append(o)
        try:
            leaf_to_kit = bom._build_leaf_to_kit_index()
        except Exception:  # noqa: BLE001
            _logger.exception(
                "[refurbish] leaf_to_kit dispatch échoué (OF %s).", self.name,
            )
            return 0
        Lot = self.env["stock.lot"]
        Product = self.env["product.product"]
        lots = Lot.search([
            ("engine_dossier_id", "=", dossier.id),
            ("repair_state", "=", "to_repair"),
        ])
        dispatched = 0
        for lot in lots:
            kit_pid = leaf_to_kit.get(lot.product_id.id)
            op = ops_by_kit.get(kit_pid) if kit_pid else False
            if op:
                op.write({"repair_lot_ids": [(4, lot.id)]})
                dispatched += 1
                continue
            # Fallback par sous-ensemble (vilo / feuille non mappée précisément).
            mode = (
                Product.browse(kit_pid).product_tmpl_id.engine_rectif_mode
                if kit_pid else False
            )
            ops = ops_by_sub.get(mode) if mode else False
            if ops:
                ops[0].write({"repair_lot_ids": [(4, lot.id)]})
                dispatched += 1
            else:
                # v19.0.38.166.0 (A2) — core orphelin : verdict « à rectifier »
                # mais aucun sous-ensemble rectifiable (engine_rectif_mode sur
                # un template ancêtre) ne le couvre. L'ancien code passait au lot
                # suivant en SILENCE → la pièce n'était jamais dispatchée vers une
                # op rectif et le trou n'était découvert qu'au montage. On trace
                # désormais nominativement (lot + produit + dossier) pour que la
                # nomenclature soit corrigée. Flux inchangé (pas de raise).
                _logger.warning(
                    "[dispatch] Lot %s (produit %s) du dossier %s : verdict "
                    "'à rectifier' mais AUCUN sous-ensemble rectifiable "
                    "(engine_rectif_mode) ne le couvre — core orphelin non "
                    "dispatché. Vérifier la nomenclature.",
                    lot.display_name,
                    lot.product_id.display_name,
                    dossier.display_name,
                )
        # Auto-skip des rectif optionnelles vides ; survivantes → ready.
        rectif_ops.action_cancel_if_empty()
        rectif_ops.filtered(lambda o: o.state == "pending").write(
            {"state": "ready"},
        )
        _logger.info(
            "[refurbish] OF %s : %s pièce(s) repair dispatchée(s), %s op(s) "
            "rectif active(s).",
            self.name, dispatched,
            len(rectif_ops.filtered(lambda o: o.state != "cancel")),
        )
        return dispatched

    def engine_add_optional_parts(self, parts):
        """v19.0.38.131.0 — Consomme des pièces OPTIONNELLES (ex. chemises) décidées
        au poste par l'opérateur (le rectifieur pour le bloc).

        Pour chaque (produit, qté) : consomme depuis le MAGASIN
        (engine.stock.flow.consume_optional_part — hors chariot) et matérialise la
        pièce dans l'onglet Composants (statut « Posée »). PAS de facturation : les
        chemises sont TOUJOURS incluses dans le forfait service du dossier (décision
        Augustin 2026-06-07). Elles entrent en revanche dans le COÛT moteur (coût
        catalogue de la pièce consommée), via le marqueur engine_is_optional_part
        posé sur le move.

        Args:
            parts (list[tuple[product.product, float]]): pièces + quantités (>0).

        Returns:
            stock.move recordset — les consommations réalisées (done).
        """
        self.ensure_one()
        Flow = self.env["engine.stock.flow"]
        moves = self.env["stock.move"]
        consumed = []
        for product, qty in parts:
            if not product or qty <= 0:
                continue
            moves |= Flow.consume_optional_part(self, product, qty)
            consumed.append((product, qty))
        # v19.0.38.131.0 — matérialise les pièces posées dans l'onglet Composants
        # (statut « Posée », hors BOM checklist) → visibles en regard de la
        # nomenclature, en plus de la consommation stock.
        self._engine_record_optional_components(consumed)
        dossier = self.dossier_id
        if consumed and dossier and hasattr(dossier, "message_post"):
            dossier.message_post(body=_(
                "Pièces optionnelles consommées sur %(of)s (incluses au "
                "service) : %(parts)s.",
                of=self.name,
                parts=", ".join(
                    "%g × %s" % (q, p.display_name) for p, q in consumed
                ),
            ))
        return moves

    def _engine_record_optional_components(self, parts):
        """v19.0.38.131.0 — Matérialise les pièces OPTIONNELLES posées (chemises)
        dans l'onglet Composants de l'OF. Une ligne engine.refurbish.component par
        produit, marquée is_optional_posed (statut « Posée », hors BOM checklist),
        avec la quantité posée portée par expected_qty. Idempotent par produit :
        repose la même pièce = cumule la quantité.

        Args:
            parts (list[tuple[product.product, float]]): pièces posées + quantités.
        """
        self.ensure_one()
        if not parts:
            return
        Component = self.env["engine.refurbish.component"]
        max_seq = max(self.component_ids.mapped("sequence") or [0])
        for product, qty in parts:
            if not product or qty <= 0:
                continue
            existing = self.component_ids.filtered(
                lambda c: c.is_optional_posed and c.product_id == product
            )[:1]
            if existing:
                existing.expected_qty += qty
                continue
            max_seq += 10
            Component.create({
                "refurbish_order_id": self.id,
                "product_id": product.id,
                "expected_qty": qty,
                "is_optional_posed": True,
                "level": 0,
                "sequence": max_seq,
            })

    def action_cancel(self):
        """Annule l'OF. v19.0.38.123.0 — MÉMORISE l'état de chaque opération avant
        de l'annuler (state_before_cancel) → l'OF est RÉOUVRABLE via action_reopen,
        qui reprend chaque opération là où elle en était. Sécurité anti-erreur :
        l'annulation n'est jamais un one-shot irréversible."""
        for order in self:
            to_cancel = order.operation_ids.filtered(
                lambda o: o.state not in ("done", "cancel")
            )
            for op in to_cancel:
                op.state_before_cancel = op.state
            to_cancel.write({"state": "cancel"})
            order.state = "cancel"
        return True

    def action_reopen(self):
        """v19.0.38.123.0 (Augustin) — Rouvre un OF annulé et reprend là où il en
        était : restaure l'état mémorisé des opérations annulées PAR l'annulation
        (state_before_cancel), laisse intactes celles déjà terminées/sautées avant,
        puis resynchronise pending↔ready via la gate. L'état de l'OF est redérivé :
        « en cours » si une opération a déjà tourné, sinon « confirmé »."""
        for order in self:
            if order.state != "cancel":
                continue
            restored = order.operation_ids.filtered(lambda o: o.state_before_cancel)
            for op in restored:
                op.state = op.state_before_cancel
                op.state_before_cancel = False
            ops = order.operation_ids
            started = any(o.state in ("progress", "done") for o in ops)
            order.state = "in_progress" if started else "confirmed"
            ops._engine_refresh_ready_states()
        return True

    # ------------------------------------------------------------------
    # Compat mrp.production (drop-in) — helpers/proxys lus par les consommateurs
    # ------------------------------------------------------------------

    def _engine_root_motor_bom(self):
        """BOM moteur racine de l'OF. Alias compat mrp.production
        (control_template / orchestrateur legacy). Renvoie la BOM de l'OF, sinon
        la racine résolue depuis le produit cible."""
        self.ensure_one()
        if self.bom_id:
            return self.bom_id
        if self.refurbished_product_id:
            return self.env["engine.bom"]._get_motor_root_bom(
                self.refurbished_product_id.product_tmpl_id,
            )
        return self.env["engine.bom"]

    def action_validate_pre_of(self):
        """Go client depuis le devis (sale_order.pre_of_id) — délègue au dossier
        (engine.dossier.action_validate_pre_of) qui porte la logique Go."""
        self.ensure_one()
        if self.dossier_id:
            return self.dossier_id.action_validate_pre_of()
        return False

    def action_reject_pre_of(self):
        """NoGo client (refus diagnostic) — v19.0.38.36.0.

        Port du défunt `engine.reject.pre.of.wizard` (basé mrp.production, source
        supprimée au drop mrp) sur le modèle propriétaire. Appelé par
        `engine.dossier.action_reject_pre_of` et `sale.order.action_reject_pre_of`.

        Logique (spec revue_process §2-E / §3 ES / §7-H4) :
        1. Gate annulation tardive : refus impossible une fois la fabrication
           engagée (dossier.can_cancel=False) → exception manuelle (compta).
        2. Retour client : si le moteur est démonté (pièces sur le chariot),
           retour des pièces EN VRAC ; sinon retour du moteur entier.
        3. Annule cet OF + les devis ; passe le dossier en 'refuse' (le write
           dossier annule en cascade les OF non commencés).
        """
        self.ensure_one()
        dossier = self.dossier_id
        if not dossier:
            raise UserError(_(
                "Cet OF de reconditionnement n'est rattaché à aucun dossier : "
                "refus impossible."
            ))
        if not dossier.can_cancel:
            raise UserError(_(
                "Refus impossible : le dossier %(d)s est à l'étape « %(s)s ». "
                "La fabrication est engagée — le NoGo client (retour pièces) "
                "n'est plus applicable directement. Traiter en exception manuelle "
                "(avoir / reprise compta).",
            ) % {
                "d": dossier.display_name,
                "s": dict(dossier._fields["state"].selection).get(
                    dossier.state, dossier.state,
                ),
            })
        Flow = self.env["engine.stock.flow"]
        origin = _("NoGo dossier %s") % (dossier.ref or dossier.name or dossier.id)
        # 1. Retour client : pièces démontées (chariot non vide, always_replace
        #    INCLUS — on est avant le sablage qui les scrappe) sinon moteur entier.
        #    v19.0.38.109.0 — picking laissé À VALIDER (validate=False) : la
        #    LOGISTIQUE le récupère et le valide une fois l'envoi réalisé (≠
        #    auto-validation). Estampillé dossier_id pour le retrouver.
        picking = Flow.return_dossier_parts_to_customer(
            dossier, origin=origin, validate=False,
        )
        if not picking:
            picking = Flow.return_motor_to_customer(
                dossier, origin=origin, validate=False,
            )
        if picking and "dossier_id" in picking._fields:
            picking.dossier_id = dossier.id
        # 2. Annule les devis encore annulables.
        for so in dossier.sale_order_ids.filtered(
            lambda s: s.state not in ("cancel", "done")
        ):
            so._action_cancel()
        # 3. État terminal NoGo de cet OF : 'refused' (≠ 'cancel' : le flux a
        #    réellement tourné puis a été arrêté après retour client). Annule les
        #    opérations non terminées.
        self.operation_ids.filtered(
            lambda o: o.state not in ("done", "cancel")
        ).write({"state": "cancel"})
        self.state = "refused"
        # 4. Dossier → 'refuse' : annule en cascade les AUTRES OF non commencés
        #    (write dossier → _cancel_pending_ops_on_no_go). Cet OF (refused) est
        #    hors filtre (draft/confirmed) donc préservé.
        dossier.write({"state": "refuse"})
        dossier.message_post(
            body=_(
                "Diagnostic refusé (NoGo client). Retour client : %s."
            ) % (picking.name if picking else _("aucun mouvement de retour")),
            subtype_xmlid="mail.mt_note",
        )
        return {"type": "ir.actions.act_window_close"}

    def action_view_moves(self):
        """Smart button : mouvements de stock de l'OF, racontés en langage simple
        (vue dédiée engine_refurbish_move_list_view, colonne « Que s'est-il passé ? »)
        plutôt que la liste technique native avec emplacements virtuels."""
        self.ensure_one()
        list_view = self.env.ref(
            "octavize_check_engine.engine_refurbish_move_list_view",
            raise_if_not_found=False,
        )
        form_view = self.env.ref(
            "octavize_check_engine.engine_refurbish_move_form_view",
            raise_if_not_found=False,
        )
        return {
            "type": "ir.actions.act_window",
            "name": _("Mouvements — %s") % self.name,
            "res_model": "stock.move",
            "view_mode": "list,form",
            "views": [
                (list_view.id if list_view else False, "list"),
                (form_view.id if form_view else False, "form"),
            ],
            "domain": [("engine_refurbish_order_id", "=", self.id)],
            "context": {"create": False},
        }


class EngineRefurbishComponent(models.Model):
    """v19.0.38.93.0 — Composant ATTENDU d'un OF (vue « pièces », façon natif mrp).

    Une ligne par produit feuille de la nomenclature, matérialisée à la
    confirmation (donc visible AVANT que le chariot soit rempli). En regard, la
    quantité réellement présente sur le chariot + le statut (à garder/réparer/
    réparé/remplacer) sont calculés en live depuis les quants du chariot.
    """
    _name = "engine.refurbish.component"
    _description = "Composant attendu d'un OF de reconditionnement"
    _order = "sequence, id"

    refurbish_order_id = fields.Many2one(
        "engine.refurbish.order", "Ordre de reconditionnement",
        required=True, ondelete="cascade", index=True,
    )
    sequence = fields.Integer("Séquence", default=10)
    product_id = fields.Many2one("product.product", "Composant", required=True)
    product_tracking = fields.Selection(
        related="product_id.tracking", string="Suivi",
    )
    expected_qty = fields.Float(
        "Quantité attendue", default=1.0, digits="Product Unit of Measure",
    )
    # v19.0.38.98.0 — pièce toujours remplacée (joint/visserie/consommable) :
    # pas de core sur le chariot, pas de verdict CQ → statut figé « À remplacer ».
    always_replace = fields.Boolean("Toujours remplacé", default=False)
    # v19.0.38.131.0 — pièce OPTIONNELLE posée au poste (ex. chemises) : hors BOM
    # checklist (pas matérialisée à la confirmation), ajoutée après coup par le
    # wizard quand l'opérateur la pose. Consommée depuis le MAGASIN, donc jamais
    # sur le chariot → statut figé « Posée », qté = quantité réellement posée
    # (stockée dans expected_qty). Visible dans l'onglet Composants en regard du
    # reste de la nomenclature.
    is_optional_posed = fields.Boolean("Pièce optionnelle posée", default=False)
    # v19.0.38.126.0 — arbre BOM : niveau d'indentation (0 = racine) + flag
    # sous-ensemble (a une sous-BOM). Permet d'afficher l'onglet Composants comme
    # le worktree de la nomenclature (sous-ensembles assemblés + leurs feuilles),
    # avec la qté réellement sur le chariot en regard.
    level = fields.Integer("Niveau", default=0)
    is_subassembly = fields.Boolean("Sous-ensemble", default=False)
    tree_label = fields.Char("Composant", compute="_compute_tree_label")

    @api.depends("product_id", "level", "is_subassembly")
    def _compute_tree_label(self):
        for comp in self:
            indent = "    " * (comp.level or 0)
            marker = "▸ " if comp.is_subassembly else ""
            comp.tree_label = "%s%s%s" % (
                indent, marker, comp.product_id.display_name or "",
            )

    qty_on_chariot = fields.Float(
        "Quantité sur chariot", compute="_compute_chariot_state",
        digits="Product Unit of Measure",
    )
    lot_names = fields.Char("Lot / N° série", compute="_compute_chariot_state")
    status = fields.Selection(
        selection=[
            ("to_keep", "À garder"),
            ("to_repair", "À réparer"),
            ("repaired", "Réparé"),
            ("to_scrap", "À remplacer"),
            ("posed", "Posée"),
        ],
        string="Statut", compute="_compute_chariot_state",
    )
    status_detail = fields.Char("Détail", compute="_compute_chariot_state")
    company_id = fields.Many2one(
        related="refurbish_order_id.company_id", store=True, index=True,
    )

    @api.depends(
        "product_id",
        "is_optional_posed",
        "expected_qty",
        "refurbish_order_id.owner_id",
        "refurbish_order_id.operation_ids.state",
    )
    def _compute_chariot_state(self):
        """Quantité présente au WIP (par owner) + lots + statut, en regard de
        l'attendu. Non stocké : recalculé à l'ouverture (le statut d'une petite
        pièce dépend aussi du CQ, hors triggers stricts — recompute à la lecture
        suffit).

        v19.0.38.159.0 (Inc 3a drop chariots) — la présence des pièces se lit sur
        les quants OWNER=client à un emplacement interne (WIP), au lieu du chariot
        (package_id supprimé). Owner absent (fab magasin) : aucune pièce présente."""
        # Sévérité décroissante pour le statut agrégé quand plusieurs exemplaires.
        severity = ["to_scrap", "to_repair", "repaired", "to_keep"]
        labels = dict(self._fields["status"].selection)
        # v19.0.38.125.0 — couverture par sous-ensembles assemblés (par OF, cache).
        coverage_cache = {}
        # v19.0.38.159.0 — quants WIP par owner (par OF, cache) : une seule recherche
        # par owner, puis filtrage par produit en mémoire.
        wip_quants_cache = {}
        # v19.0.38.230.0 — état du démontage par OF (cache) : « Démonté » ne vaut
        # qu'APRÈS le démontage. Le decompose tourne au button_start (op passe
        # 'progress'), donc démonté = decompose 'progress' ou 'done'.
        decompose_cache = {}
        Quant = self.env["stock.quant"]
        for comp in self:
            # v19.0.38.131.0 — pièce optionnelle posée (chemise) : consommée du
            # magasin, jamais au WIP. Statut figé « Posée », qté = qté réellement
            # posée (portée par expected_qty). Pas de lot, pas de CQ.
            if comp.is_optional_posed:
                comp.qty_on_chariot = comp.expected_qty
                comp.lot_names = ""
                comp.status = "posed"
                comp.status_detail = _("Posée — consommée du magasin")
                continue
            order = comp.refurbish_order_id
            owner = order.owner_id
            if order.id not in wip_quants_cache:
                if not owner:
                    wip_quants_cache[order.id] = Quant.browse()
                else:
                    base_dom = [("owner_id", "=", owner.id), ("quantity", ">", 0)]
                    # v19.0.38.242.0 (Augustin) — pour un SOUS-OF (rectif culasse/
                    # bloc/vilo), la « Qté disponible » = ce qui est RÉELLEMENT à la
                    # ZONE DU POSTE (le banc de l'opérateur), pas dans tout le stock.
                    # Tant que le magasin n'a pas fourni la zone, dispo = 0 → l'écart
                    # avec la qté BOM montre clairement ce qui manque au banc. Le
                    # carrier (composants répartis sur plusieurs zones) reste sur tout
                    # l'interne. Aligne l'affichage sur le gate _engine_missing_kit_
                    # parts_in_zone (déjà scopé zone).
                    zone_locs = (
                        order.operation_ids.mapped("workcenter_id.location_id")
                        if order.parent_refurbish_order_id else False
                    )
                    if zone_locs:
                        wip_quants_cache[order.id] = Quant.search(
                            base_dom + [("location_id", "child_of", zone_locs.ids)]
                        )
                    else:
                        wip_quants_cache[order.id] = Quant.search(
                            base_dom + [("location_id.usage", "=", "internal")]
                        )
            quants = wip_quants_cache[order.id].filtered(
                lambda q: q.product_id == comp.product_id and q.quantity > 0
            )
            # v19.0.38.202.0 — l'owner (client) n'isole qu'ENTRE clients, pas
            # entre deux moteurs du MÊME client. Les lots de décomposition portent
            # engine_dossier_id → on restreint les cores TRACÉS au dossier courant
            # (sinon le core d'un autre OF du même client remonte : plusieurs n° de
            # série affichés + qté doublée, cf bug REF/2026/0194 où le bloc d'un
            # run précédent du même client apparaissait). Lot non tagué = gardé
            # (ne jamais MASQUER un core réellement présent). Les pièces non tracées
            # (fongibles) restent owner-only : leur doublon est purement cosmétique.
            if comp.product_id.tracking in ("serial", "lot") and order.dossier_id:
                quants = quants.filtered(
                    lambda q: (not q.lot_id.engine_dossier_id)
                    or q.lot_id.engine_dossier_id == order.dossier_id
                )
            comp.qty_on_chariot = sum(quants.mapped("quantity"))
            lots = quants.mapped("lot_id")
            comp.lot_names = ", ".join(lots.mapped("name")) if lots else ""
            # v19.0.38.98.0 — pièce toujours remplacée : statut figé « À remplacer »
            # (pas de core au WIP, donc pas de verdict CQ à lire).
            if comp.always_replace:
                comp.status = "to_scrap"
                comp.status_detail = _("Toujours remplacé")
                continue
            # v19.0.38.126.0 — nœud SOUS-ENSEMBLE (a une sous-BOM) : statut neutre.
            # Présent (qté>0) = assemblé au WIP ; absent (qté 0) = encore démonté
            # en pièces (ses feuilles sont listées en dessous).
            if comp.is_subassembly:
                if comp.qty_on_chariot > 0:
                    comp.status = "repaired"
                    comp.status_detail = _("Assemblé")
                else:
                    comp.status = False
                    # v19.0.38.230.0 — « Démonté » seulement si le moteur a
                    # réellement été démonté. Avant (OF confirmé, moteur pas
                    # encore reçu/démonté) = « À démonter » ; fab magasin (pas
                    # de decompose) = « À assembler ».
                    if order.id not in decompose_cache:
                        dops = order.operation_ids.filtered(
                            lambda o: o.operation_type == "decompose"
                        )
                        if not dops:
                            decompose_cache[order.id] = "none"
                        elif any(o.state in ("progress", "done") for o in dops):
                            decompose_cache[order.id] = "dismantled"
                        else:
                            decompose_cache[order.id] = "pending"
                    dc = decompose_cache[order.id]
                    if dc == "dismantled":
                        comp.status_detail = _("Démonté")
                    elif dc == "pending":
                        comp.status_detail = _("À démonter")
                    else:
                        comp.status_detail = _("À assembler")
                continue
            # v19.0.38.125.0 — feuille INTÉGRÉE dans un sous-ensemble assemblé
            # présent au WIP (ex. culasse assemblée matérialisée à la rectif) :
            # ce n'est PAS « manquant », c'est consommé dans l'assemblé.
            # Statut clair « réparé » + détail, au lieu d'un vide alarmant.
            if order.id not in coverage_cache:
                coverage_cache[order.id] = order._engine_assembled_leaf_coverage()
            if (comp.qty_on_chariot <= 0
                    and coverage_cache[order.id].get(comp.product_id.id, 0.0) > 0):
                comp.status = "repaired"
                comp.status_detail = _("Intégré dans le sous-ensemble assemblé")
                continue
            statuses = [s for s in quants.mapped("engine_piece_status") if s]
            if not statuses:
                comp.status = False
                comp.status_detail = ""
            elif len(set(statuses)) == 1:
                comp.status = statuses[0]
                comp.status_detail = ""
            else:
                comp.status = next(
                    (s for s in severity if s in statuses), statuses[0]
                )
                counts = Counter(statuses)
                comp.status_detail = " · ".join(
                    "%d %s" % (n, labels.get(s, s)) for s, n in counts.items()
                )
