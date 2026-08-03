# Part of Octavize CHECK ENGINE.
"""v19.0.33.0.0 — Refonte stock.move.

DROP (vs v32) :
- Guards `is_engine_inter_wo` sur create/write/unlink (le field est dropé
  de stock.picking en v33, plus de pickings système pré-créés)
- Classe StockMoveLine entière (les guards is_engine_inter_wo n'ont
  plus lieu d'être)
- Helper _engine_inter_wo_system_ctx (plus de context system)

GARDE :
- Field oct_product_categ_id (related catégorie produit, importé bjet LGPL-3)
- Hook léger owner_id propagation depuis picking → restrict_partner_id sur
  move + owner_id sur move_line. C'est le "hook léger" du plan v33 qui
  remplace le hook lourd action_confirm de mrp.production.
"""

from odoo import _, api, fields, models


class StockMove(models.Model):
    _inherit = "stock.move"

    # Importé depuis bjet_mrp_bom_structure (LGPL-3) — rebrand oct_.
    oct_product_categ_id = fields.Many2one(
        related="product_id.categ_id",
        readonly=True,
        store=True,
        string="Product Category",
    )

    # v19.0.38.159.0 (Inc 3a drop chariots) — engine_restrict_package_id SUPPRIMÉ :
    # la réservation restreinte par CHARIOT (package) est remplacée par l'ISOLATION
    # PAR OWNER natif (restrict_partner_id, cf _update_reserved_quantity_vals).
    # engine_qty_on_chariot (+compute) supprimé avec.

    # v19.0.38.0.0 (INC-1 refonte reconditionnement parallèle) — Liens directs
    # vers le sous-système engine.refurbish.* (flux atelier custom qui tourne EN
    # PARALLÈLE du flux mrp legacy). Ces moves n'ont PAS de picking : le modèle
    # engine.refurbish.order/operation possède directement ses stock.move via ces
    # FK (le décompose génère consume/produce sans mrp.production/mrp.unbuild).
    # ondelete='set null' : on ne casse jamais l'historique stock si l'OF de
    # reconditionnement est supprimé (les quants/moves done restent traçables).
    engine_refurbish_order_id = fields.Many2one(
        "engine.refurbish.order",
        string="OF reconditionnement",
        index="btree_not_null",
        ondelete="set null",
        help="Ordre de reconditionnement propriétaire de ce mouvement. Le move est rattaché directement à l'OF, sans transfert (picking).",
    )
    engine_refurbish_operation_id = fields.Many2one(
        "engine.refurbish.operation",
        string="Opération reconditionnement",
        index="btree_not_null",
        ondelete="set null",
        help="Opération de reconditionnement ayant généré ce mouvement (ex. décomposition du moteur).",
    )

    def _get_analytic_distribution(self):
        """v19.0.38.162.0 (Inc 6b) — analytique des MOUVEMENTS de production.

        Le natif renvoie {} : la valorisation des moves de reconditionnement
        n'était PAS rattachée au compte analytique du dossier (seules les lignes
        SO/PO l'étaient). On rattache donc les écritures de valorisation de
        chaque move au compte analytique du dossier moteur (`{compte: 100}`) →
        le coût matières + sous-ensembles s'agrège par dossier, comme le coût
        main d'œuvre et le CA. Sans dossier (OF magasin make-to-stock), on laisse
        le comportement natif (pas de rattachement dossier).
        """
        dist = super()._get_analytic_distribution()
        if dist or len(self) != 1:
            return dist
        order = self.engine_refurbish_order_id
        dossier = order.dossier_id if order else False
        account = dossier.analytic_account_id if dossier else False
        if account:
            return {str(account.id): 100.0}
        return dist

    # v19.0.38.131.0 — pièce OPTIONNELLE posée au poste (ex. chemises), consommée
    # depuis le MAGASIN par engine.stock.flow.consume_optional_part. Marqueur lu
    # par engine.dossier._compute_engine_dossier_costs : ces moves SONT une dépense
    # réelle (≠ moves d'unbuild mis à price_unit=0) → valorisés au coût catalogue
    # dans le coût matières du moteur. Aussi le seul moyen de les retrouver pour le
    # costing (pas de bom_line_id, pas de verdict CQ).
    engine_is_optional_part = fields.Boolean(
        string="Pièce optionnelle posée",
        help="Mouvement de consommation d'une pièce optionnelle (ex. chemise) "
             "ajoutée à la main au poste. Compté dans le coût matières du moteur.",
    )
    engine_optional_part_cost = fields.Float(
        string="Coût pièce optionnelle",
        compute="_compute_engine_optional_part_cost",
        digits="Product Price",
        help="Quantité consommée × coût catalogue (standard_price). Base de la "
             "valorisation des pièces optionnelles posées.",
    )

    @api.depends("engine_is_optional_part", "quantity", "product_id.standard_price")
    def _compute_engine_optional_part_cost(self):
        for move in self:
            if move.engine_is_optional_part:
                move.engine_optional_part_cost = (
                    (move.product_id.standard_price or 0.0) * (move.quantity or 0.0)
                )
            else:
                move.engine_optional_part_cost = 0.0

    # v19.0.38.132.0 — Récit HUMAIN d'un mouvement d'OF reconditionnement, pour la
    # page « Mouvements » (smart button). Le but : qu'un non-technicien comprenne
    # ce qui s'est passé sans lire des emplacements virtuels (« Production »,
    # « WH/Stock »…). On dérive la phrase du type d'opération qui a généré le move
    # (decompose/rectif/sablage/assembly) + du sens (le moteur est-il produit ou
    # consommé ?). Champ non stocké : calculé à l'affichage de la liste.
    engine_move_sens = fields.Selection(
        [
            ("out", "Sortie"),
            ("in", "Entrée"),
            ("scrap", "Rebut"),
            ("done", "Terminé"),
        ],
        string="Sens",
        compute="_compute_engine_move_story",
        help="Sens du mouvement vu de l'atelier : pièce qui sort du moteur, "
             "pièce qui entre dans le moteur, pièce jetée, ou moteur terminé.",
    )
    engine_move_story = fields.Char(
        string="Que s'est-il passé ?",
        compute="_compute_engine_move_story",
        help="Explication en langage simple de ce que ce mouvement représente.",
    )

    @api.depends(
        "engine_refurbish_order_id",
        "engine_refurbish_operation_id.operation_type",
        "engine_is_optional_part",
        "location_id.usage", "location_dest_id.usage",
        "location_dest_id.is_engine_scrap_location",
        "product_id", "engine_refurbish_order_id.refurbished_product_id",
    )
    def _compute_engine_move_story(self):
        for move in self:
            order = move.engine_refurbish_order_id
            if not order:
                move.engine_move_sens = False
                move.engine_move_story = ""
                continue
            target = order.refurbished_product_id
            product = move.product_id
            is_target = bool(target) and product == target
            is_produce = move.location_id.usage == "production"
            is_consume = move.location_dest_id.usage == "production"
            # v19 : pas de champ booléen scrap_location natif. Deux emplacements
            # ont usage='inventory' (Scrap + Ajustement d'inventaire) → on cible
            # NOTRE rebut via le flag custom is_engine_scrap_location (posé par
            # company._get_engine_scrap_location), pas l'usage générique.
            is_scrap = bool(move.location_dest_id.is_engine_scrap_location)
            op_type = move.engine_refurbish_operation_id.operation_type

            # Pièce optionnelle ajoutée à la main (ex. chemise) prise au magasin.
            if move.engine_is_optional_part:
                move.engine_move_sens = "in"
                move.engine_move_story = _(
                    "Pièce ajoutée à la main et prise au magasin, montée dans le moteur"
                )
                continue

            if is_scrap:
                move.engine_move_sens = "scrap"
                move.engine_move_story = _(
                    "Pièce systématiquement remplacée : retirée du chariot et jetée au rebut"
                )
                continue

            if op_type == "decompose":
                if is_consume and is_target:
                    move.engine_move_sens = "out"
                    move.engine_move_story = _(
                        "Démontage : le moteur reçu a été décomposé en pièces"
                    )
                else:
                    move.engine_move_sens = "out"
                    move.engine_move_story = _(
                        "Démontage : pièce retirée du moteur et posée sur le chariot"
                    )
                continue

            if op_type == "rectif":
                if is_produce:
                    move.engine_move_sens = "in"
                    move.engine_move_story = _(
                        "Rectification : sous-ensemble assemblé (ex. culasse) posé sur le chariot"
                    )
                else:
                    move.engine_move_sens = "out"
                    move.engine_move_story = _(
                        "Rectification : pièces regroupées dans le sous-ensemble assemblé"
                    )
                continue

            if op_type == "assembly":
                if is_produce and is_target:
                    move.engine_move_sens = "done"
                    move.engine_move_story = _(
                        "Fabrication : moteur reconditionné assemblé et terminé"
                    )
                else:
                    move.engine_move_sens = "in"
                    move.engine_move_story = _(
                        "Fabrication : pièce montée dans le moteur"
                    )
                continue

            # Fallback générique par sens.
            if is_produce and is_target:
                move.engine_move_sens = "done"
                move.engine_move_story = _("Moteur reconditionné assemblé")
            elif is_produce:
                move.engine_move_sens = "in"
                move.engine_move_story = _("Pièce posée sur le chariot")
            elif is_consume:
                move.engine_move_sens = "out"
                move.engine_move_story = _("Pièce retirée du chariot")
            else:
                move.engine_move_sens = "out"
                move.engine_move_story = _("Déplacement de pièce")

    # v19.0.38.159.0 (Inc 3a drop chariots) — engine_qty_on_chariot (+compute
    # _compute_engine_qty_on_chariot) SUPPRIMÉ : il lisait engine_restrict_package_id
    # (chariot), retiré. La disponibilité se lit sur les quants par owner au WIP.

    def _update_reserved_quantity_vals(
        self, need, location_id,
        lot_id=None, package_id=None, owner_id=None, strict=True,
    ):
        """v19.0.38.148.0 (Augustin, refonte 2026-06-08) — ISOLATION PAR OWNER
        (remplace la réservation par chariot/package).

        Si le move porte restrict_partner_id (= owner client, posé à la
        réception/décompose), on force le filtre owner_id NATIF dans le call :
        action_assign ne réserve QUE les quants de ce client → deux moteurs de
        deux clients au même emplacement ne se mélangent jamais, SANS chariot.
        Le natif _action_assign ne consomme pas restrict_partner_id à la
        réservation (seulement au prévisionnel/done) → c'est cet override qui
        l'injecte comme owner_id.

        v19.0.38.159.0 (Inc 3a drop chariots) — branche legacy « repli chariot »
        (engine_restrict_package_id → package_id) SUPPRIMÉE : l'isolation est
        désormais EXCLUSIVEMENT par owner.
        """
        self.ensure_one()
        if self.restrict_partner_id and not owner_id:
            owner_id = self.restrict_partner_id
        return super()._update_reserved_quantity_vals(
            need, location_id,
            lot_id=lot_id, package_id=package_id, owner_id=owner_id,
            strict=strict,
        )

    def _compute_location_id(self):
        return super()._compute_location_id()

    @api.model_create_multi
    def create(self, vals_list):
        """v33.0.0 — Hook léger owner_id propagation.

        Si le picking parent a owner_id (= picking d'une MO engine avec
        dossier client), propage sur stock.move.restrict_partner_id pour
        que action_assign natif réserve les bons quants.

        Remplace le hook lourd action_confirm sur mrp.production qui
        posait restrict_partner_id sur tous les moves de toutes les MO.
        """
        for vals in vals_list:
            picking_id = vals.get("picking_id")
            if picking_id and not vals.get("restrict_partner_id"):
                picking = self.env["stock.picking"].browse(picking_id)
                if picking.exists() and picking.owner_id:
                    vals["restrict_partner_id"] = picking.owner_id.id
        return super().create(vals_list)

    def _prepare_move_line_vals(self, quantity=None, reserved_quant=None):
        """Injecte owner_id depuis picking.owner_id quand on crée une move_line.

        Sans ça, les opérations dans l'onglet "Opérations" du picking n'ont
        pas le owner pré-rempli automatiquement à la réservation
        (_action_assign).
        """
        vals = super()._prepare_move_line_vals(quantity=quantity, reserved_quant=reserved_quant)
        if not vals.get("owner_id"):
            picking = self.picking_id
            if picking and picking.owner_id:
                vals["owner_id"] = picking.owner_id.id
        return vals

    # v19.0.38.159.0 (Inc 3a drop chariots) — override `_action_done` SUPPRIMÉ :
    # il ne portait que le cleanup des quants fantômes (qty<=0) RATTACHÉS À UN
    # CHARIOT (package_id.chariot_type) + la resync du WO Fab par chariot
    # (is_ready_for_assembly / _engine_sync_fab_wo_state). Plus de chariot →
    # plus rien à nettoyer ici. Les flux owner/WIP (engine.stock.flow
    # decompose/reassemble/produce) appellent déjà `_unlink_zero_quants()`.
