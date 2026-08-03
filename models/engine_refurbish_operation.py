# Part of Octavize CHECK ENGINE.
"""v19.0.38.0.0 (INC-1) — Opération de reconditionnement `engine.refurbish.operation`.

Une opération = une étape du cycle atelier custom (parallèle au flux mrp). INC-1
implémente la première : `decompose` (décomposition du moteur en pièces sur le
chariot via stock.move natifs, PAS de mrp.unbuild).

button_start (decompose) :
  1. passe l'opération en `progress` (+ date_start) ;
  2. appelle `engine.stock.flow.decompose_engine(order)` (consume moteur /
     produce feuilles) ;
  3. ouvre la session CQ « valorisation » (engine.control.session) liée à
     l'opération.

Les autres operation_type (sablage / rectif / assembly) sont déclarés ici pour
les incréments suivants mais NON câblés en INC-1 (button_start ne fait alors que
passer en progress).
"""
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class EngineRefurbishOperation(models.Model):
    _name = "engine.refurbish.operation"
    # v19.0.38.26.0 — timer.mixin (module natif `timer`) : chrono par utilisateur
    # (timer_start / timer_pause / is_timer_running + actions start/pause/stop)
    # + widget timer_start_field. Remplace le timer mrp.workorder (parti au drop).
    _inherit = ["timer.mixin"]
    _description = "Opération de reconditionnement moteur"
    _order = "refurbish_order_id, sequence, id"

    refurbish_order_id = fields.Many2one(
        "engine.refurbish.order",
        string="OF reconditionnement",
        required=True,
        ondelete="cascade",
        index=True,
    )
    name = fields.Char(string="Nom", required=True)
    sequence = fields.Integer(default=10)
    operation_type = fields.Selection(
        selection=[
            ("decompose", "Diagnostique"),
            ("sablage", "Sablage"),
            ("rectif", "Rectification"),
            ("assembly", "Fabrication"),
        ],
        string="Type d'étape",
        required=True,
        default="decompose",
    )
    state = fields.Selection(
        selection=[
            ("pending", "En attente"),
            ("ready", "Prête"),
            ("progress", "En cours"),
            ("done", "Terminée"),
            ("cancel", "Annulée"),
        ],
        string="État",
        default="ready",
        required=True,
        copy=False,
    )
    # v19.0.38.123.0 (Augustin) — état mémorisé AVANT annulation de l'OF, pour
    # rouvrir l'OF et reprendre chaque opération exactement là où elle en était
    # (les opérations déjà terminées/sautées avant l'annulation ne sont pas
    # touchées ; seules celles annulées PAR l'annulation de l'OF sont restaurées).
    state_before_cancel = fields.Selection(
        selection=[
            ("pending", "En attente"),
            ("ready", "Prête"),
            ("progress", "En cours"),
            ("done", "Terminée"),
            ("cancel", "Annulée"),
        ],
        string="État avant annulation",
        copy=False,
    )
    date_start = fields.Datetime(string="Démarré le", copy=False, readonly=True)
    date_finished = fields.Datetime(string="Terminé le", copy=False, readonly=True)
    control_session_id = fields.Many2one(
        "engine.control.session",
        string="Contrôle qualité",
        copy=False,
    )
    # v19.0.38.101.0 — état de la session CQ (related) : pilote la visibilité du
    # bouton « CQ » de re-consultation, qui ne s'affiche qu'une fois le contrôle
    # VALIDÉ (avant, le CQ se saisit dans l'onglet, pas via ce bouton).
    control_session_state = fields.Selection(
        related="control_session_id.state",
        string="État du contrôle",
    )
    move_ids = fields.One2many(
        "stock.move",
        "engine_refurbish_operation_id",
        string="Mouvements de stock",
    )
    # Raccourcis lecture (depuis l'OF parent).
    company_id = fields.Many2one(
        related="refurbish_order_id.company_id", store=True, index=True,
    )
    dossier_id = fields.Many2one(related="refurbish_order_id.dossier_id", store=True)
    workcenter_id = fields.Many2one(
        "engine.workcenter",
        string="Poste de travail",
        help="Poste de l'atelier où s'exécute cette opération.",
    )
    # Alias compat mrp.workorder.user_id : opérateur assigné à l'opération
    # (dashboard « Mon poste » filtre user_id=uid ; la planif l'assigne par
    # opération). Champ RÉEL (pas related) → writable par opération ; défaut =
    # créateur de l'OF (réception).
    user_id = fields.Many2one(
        "res.users", string="Opérateur / responsable",
        default=lambda self: self.env.user,
        help="Opérateur assigné à l'opération (dashboard / planning).",
    )
    # Alias compat mrp.workorder pour les gates chariot (stock.package) :
    is_rectif_workorder = fields.Boolean(
        compute="_compute_is_rectif_workorder", store=True,
        string="Op rectif",
    )

    # Alias compat mrp.workorder pour le costing (engine.dossier) : durée réelle
    # + coûts horaires (machine/employé) lus depuis le poste engine.workcenter.
    duration = fields.Float(
        "Durée réelle (min)", default=0.0,
        help="Temps réel passé sur l'opération (minutes). Alimente le coût du moteur.",
    )
    costs_hour = fields.Float(
        compute="_compute_workcenter_costs",
        string="Coût horaire machine",
    )
    employee_costs_hour = fields.Float(
        compute="_compute_workcenter_costs",
        string="Coût horaire employé",
    )

    @api.depends("operation_type")
    def _compute_is_rectif_workorder(self):
        for op in self:
            op.is_rectif_workorder = op.operation_type == "rectif"

    @api.depends("workcenter_id.costs_hour", "workcenter_id.employee_costs_hour")
    def _compute_workcenter_costs(self):
        for op in self:
            op.costs_hour = op.workcenter_id.costs_hour
            op.employee_costs_hour = op.workcenter_id.employee_costs_hour

    # v19.0.38.116.0 — Coût main d'œuvre de l'opération = durée réelle (min)
    # convertie en heures × taux horaire (priorité employé, fallback machine
    # / poste). Mémes règles que engine.dossier._compute_engine_dossier_costs
    # pour que le détail "Main d'œuvre" de la valorisation moteur réconcilie
    # exactement avec production_labor_cost / production_real_cost (smart button).
    valuation_labor_cost = fields.Float(
        compute="_compute_valuation_labor_cost",
        string="Coût main d'œuvre",
        digits="Product Price",
        help="Temps réel passé sur l'opération valorisé au coût horaire "
             "(employé si défini, sinon machine / poste).",
    )

    @api.depends(
        "duration", "state",
        "employee_costs_hour", "costs_hour", "workcenter_id.costs_hour",
    )
    def _compute_valuation_labor_cost(self):
        for op in self:
            if op.state == "cancel":
                op.valuation_labor_cost = 0.0
                continue
            rate = op.employee_costs_hour or op.costs_hour or 0.0
            if not rate and op.workcenter_id:
                rate = op.workcenter_id.costs_hour or 0.0
            op.valuation_labor_cost = (op.duration or 0.0) / 60.0 * rate

    # ── Rectification (INC-2) : dispatch des verdicts CQ valorisation ──
    subassembly = fields.Selection(
        selection=[
            ("bloc", "Bloc"),
            ("culasse", "Culasse"),
            ("vilebrequin", "Vilebrequin"),
        ],
        string="Sous-ensemble",
        help="Sous-ensemble rectifié par cette opération (opérations de rectif).",
    )
    kit_product_id = fields.Many2one(
        "product.product",
        string="Kit reconditionné",
        help="Kit reconditionné par cette opération de rectif (ex. Culasse "
             "Banc 1/2, Bloc, Vilebrequin). Les pièces verdict « à réparer » de "
             "ce kit sont dispatchées ici.",
    )
    is_optional = fields.Boolean(
        string="Optionnelle",
        default=False,
        help="Si coché, l'opération est annulée quand aucune pièce de son kit "
             "n'a le verdict « à réparer ». Décoché : elle tourne toujours "
             "(ex. pré-assemblage culasse systématique).",
    )
    # v19.0.38.86.0 — champ `source` (inline/stock) RETIRÉ : la provenance d'un
    # sous-ensemble (rectifié dans l'OF vs pris fini au stock) est déterminée par
    # CE QUE LE MAGASIN CHARGE sur le chariot (wizard « Remplir le chariot »), pas
    # par un champ d'opération. La rectif tourne sur les cores présents ; si un
    # sous-ensemble fini est sur le chariot, il n'y a pas de core → rien à rectifier.
    repair_lot_ids = fields.Many2many(
        "stock.lot",
        "engine_refurbish_operation_repair_lot_rel",
        "operation_id", "lot_id",
        string="Pièces à rectifier",
        help="Pièces (lots) verdict « à réparer » affectées à cette opération "
             "à la validation du contrôle qualité de valorisation.",
    )
    repair_lot_count = fields.Integer(compute="_compute_repair_lot_count")
    is_kit_empty = fields.Boolean(compute="_compute_repair_lot_count")

    @api.depends("repair_lot_ids")
    def _compute_repair_lot_count(self):
        for op in self:
            op.repair_lot_count = len(op.repair_lot_ids)
            op.is_kit_empty = not op.repair_lot_ids

    @api.onchange("workcenter_id")
    def _onchange_workcenter_id(self):
        """v19.0.38.92.0 — Op ajoutée à la main sur un OF (souplesse expert) : le
        poste porte le type d'étape → l'op en hérite, et on auto-nomme (comme la
        nomenclature). Les ops instanciées depuis la BOM ont déjà type+nom posés."""
        if not self.workcenter_id:
            return
        if self.workcenter_id.operation_type:
            self.operation_type = self.workcenter_id.operation_type
        labels = dict(
            self.env["engine.workcenter"]._fields["operation_type"]
            ._description_selection(self.env)
        )
        if self.operation_type == "rectif" and self.kit_product_id:
            self.name = _("Rectification — %s") % self.kit_product_id.display_name
        else:
            self.name = labels.get(self.operation_type) or _("Opération")

    def action_skip_operation(self):
        """v19.0.38.92.0 — Souplesse OF : l'opérateur saute (annule) une opération
        qui ne s'applique pas à ce cas particulier. Refusé si déjà terminée. Les
        états DAG des opérations restantes sont recalculés (successeurs
        éventuellement débloqués)."""
        for op in self:
            if op.state == "done":
                raise UserError(_(
                    "Impossible de sauter « %s » : elle est déjà terminée.",
                    op.name,
                ))
            op.state = "cancel"
        self.mapped(
            "refurbish_order_id"
        ).operation_ids._engine_refresh_ready_states()
        return True

    # ------------------------------------------------------------------
    # Zone de stock de l'opération (Inc A — refonte zones)
    # ------------------------------------------------------------------

    def _engine_zone(self):
        """Zone de stock (emplacement) de CETTE opération = source de vérité du
        cloisonnement par étape : l'op réserve/produit ses pièces depuis cette
        zone (child_of). = workcenter_id.location_id.

        Fallbacks défensifs (config incomplète) : (1) self-provision de la zone du
        poste selon operation_type ; (2) mapping operation_type → emplacement
        société ; (3) ultime repli = Atelier (zone WIP historique). Ne renvoie pas
        un emplacement vide quand la config société est saine.
        """
        self.ensure_one()
        wc = self.workcenter_id
        zone = wc.location_id if wc else False
        if not zone and wc:
            zone = wc._engine_default_zone_location()
        if not zone:
            company = self.refurbish_order_id.company_id or self.env.company
            if hasattr(company, "_get_engine_atelier_location"):
                zone = company._get_engine_atelier_location()
        return zone or self.env["stock.location"].browse()

    # ------------------------------------------------------------------
    # Machine d'état — gate de démarrage (v19.0.38.37.0)
    # ------------------------------------------------------------------

    def _engine_start_blocking_reason(self):
        """Raison (str) qui interdit de DÉMARRER cette opération, ou False si OK.

        Remplace le DAG natif mrp.workorder (parti au drop mrp) : sans ça,
        button_start laissait démarrer n'importe quelle opération (y compris hors
        séquence, avant CQ ou avant accord client). Gate DYNAMIQUE sur les
        conditions réelles (pas sur le seul label pending/ready, non fiable) :

          - OF non annulé / refusé ;
          - toute opération de séquence inférieure (non annulée) terminée ;
          - décompose : moteur (lot/VIN) réceptionné ;
          - sablage : accord client (Go) obtenu (dossier sorti d'« attente GO ») ;
          - assembly : chariot présent et non vide.
        """
        self.ensure_one()
        order = self.refurbish_order_id
        if order.state in ("cancel", "refused"):
            return _("L'OF de reconditionnement est « %s ».") % dict(
                order._fields["state"].selection
            ).get(order.state, order.state)
        predecessors = order.operation_ids.filtered(
            lambda o: o.id != self.id and o.state != "cancel"
            and (o.sequence, o.id) < (self.sequence, self.id)
        )
        not_done = predecessors.filtered(lambda o: o.state != "done")
        if not_done:
            return _("Opération(s) précédente(s) non terminée(s) : %s.") % (
                ", ".join(not_done.mapped("name"))
            )
        dossier = order.dossier_id
        if self.operation_type == "decompose":
            # v19.0.38.201.0 (Inc L) — USINAGE : pas de moteur à démonter ni de BOM
            # (la pièce est diagnostiquée puis rectifiée telle quelle, même lot). Le
            # seul prérequis = prédécesseurs done (déjà vérifié ci-dessus). On
            # court-circuite les checks BOM/moteur ci-dessous.
            if order.dossier_id and order.dossier_id.type_OF == "USINAGE":
                return False
            # v19.0.38.93.0 (Augustin) — le démontage ne peut PAS commencer tant
            # que la nomenclature (BOM) de la variante moteur n'existe pas : sans
            # recette, rien à décomposer ni à reconditionner. La réception, elle,
            # reste autorisée (le moteur est physiquement là). Cohérent avec le
            # bandeau dossier `engine_missing_bom_alert` (any-line de la variante).
            if not order.bom_id or not order.bom_id.bom_line_ids:
                return _(
                    "Nomenclature (BOM) manquante pour « %s » : créez-la sur le "
                    "modèle moteur (Magasin & Achats ▸ Nomenclatures) avant de "
                    "démarrer le démontage."
                ) % order.refurbished_product_id.display_name
            if not order.lot_id and order.workflow_type != "magasin_batch":
                return _("Moteur (lot/VIN) non réceptionné sur l'OF.")
            # v19.0.38.149.0 (Augustin, Inc 2 drop chariots) — PLUS d'exigence de
            # chariot au démontage : les pièces décomposées atterrissent à
            # l'emplacement WIP avec owner=client (isolation par owner, pas par
            # colis). Le chariot physique reste sur le terrain, sans existence
            # Odoo. (Ancien gate « chariot de destination non affecté » supprimé.)
        elif self.operation_type == "sablage":
            if dossier and dossier.state == "attente_client":
                return _(
                    "Accord client (Go) non obtenu : dossier en attente GO client."
                )
        elif self.operation_type == "rectif":
            # v19.0.38.190.0 (Inc F — refonte zones) — VERROU MAGASIN + fix du bug
            # « rectif démarrable sans pièce ». La rectif ne démarre QUE si ses
            # pièces sont PRÉSENTES dans la zone Rectif du poste : le magasin doit
            # les y avoir fournies (bouton « Fournir la zone »). Zone vide pour ce
            # propriétaire = « en attente de fourniture magasin ». Présence réelle
            # en zone = déblocage (modèle natif-friendly, pas d'état forcé ; pas de
            # scan obligatoire). Cf [[project_refonte_owner_subof_2026_06_08]].
            zone = self._engine_zone()
            if zone:
                dom = [
                    ("location_id", "child_of", zone.id),
                    ("quantity", ">", 0),
                ]
                owner = order.owner_id
                if owner:
                    dom.append(("owner_id", "=", owner.id))
                if not self.env["stock.quant"].search_count(dom):
                    return _(
                        "En attente de fourniture magasin : aucune pièce dans la "
                        "zone « %s ». Le magasin doit fournir les pièces à "
                        "rectifier (bouton « Fournir la zone »)."
                    ) % zone.display_name
                # v19.0.38.276.0 (architecture BOM définitive — décision Augustin) —
                # le gate « KIT COMPLET en zone » ne vaut QUE pour un sous-ensemble
                # qui ASSEMBLE un produit fini DISTINCT (la CULASSE : sa rectif
                # matérialise une culasse assemblée à partir du core nu + soupapes +
                # AAC… ; tout doit être présent sinon culasse incomplète). Pour le
                # BLOC et le VILO (pièces rectifiées EN PLACE, même n° de série), on
                # n'exige QUE leur présence (déjà couverte par le check « aucune pièce
                # en zone » ci-dessus) : leurs chemises sont posées à la main par le
                # rectifieur via le wizard, pas pré-exigées. C'EST le fix du bug
                # « le système transférait tout le kit bloc/vilo en rectif ».
                if order.parent_refurbish_order_id and order.bom_id:
                    assembles_distinct = any(
                        (not bl.optional)
                        and bl.product_id != order.refurbished_product_id
                        and bl.product_id.tracking == "serial"
                        for bl in order.bom_id.bom_line_ids
                    )
                    if assembles_distinct:
                        missing = self._engine_missing_kit_parts_in_zone(
                            order.refurbished_product_id, zone,
                        )
                        if missing:
                            names = ", ".join(
                                "%s (manque %g)" % (p.display_name, qty)
                                for p, qty in missing[:8]
                            )
                            return _(
                                "Kit incomplet en zone « %(zone)s » : %(names)s. Le "
                                "magasin doit fournir les pièces manquantes (neuves "
                                "comprises) via « Fournir la zone » ; commandez celles "
                                "sans stock (onglet Achats)."
                            ) % {"zone": zone.display_name, "names": names}
        elif self.operation_type == "assembly":
            # v19.0.38.156.0 (Inc 3/9) — FABRICATION MAGASIN (make-to-stock) : les
            # composants sont réservés au stock à la production (produce_from_stock,
            # qui lève si un composant manque) → pas de pré-chargement à vérifier.
            if order.workflow_type == "magasin_batch":
                return False
            # v19.0.38.165.0 (Inc 3B core) — SOUS-OF CULASSE : son assemblage
            # MATÉRIALISE la culasse assemblée (386/387) en consommant les feuilles
            # de SA culasse (BOM 59/60) au WIP owner. On refuse de démarrer si TOUTES
            # les pièces du kit ne sont pas présentes dans les bonnes quantités
            # (sinon culasse incomplète : les pièces « à remplacer » scrappées au
            # sablage doivent avoir été reposées NEUVES par le magasin). Message =
            # liste du manque → le magasin fait le picking. (Ancien gate « rectif
            # culasse inline » déplacé ici : la matérialisation a migré RECT→ASSY.)
            if order.parent_refurbish_order_id:
                culasse = order.refurbished_product_id
                missing = self._engine_missing_kit_parts_on_chariot(culasse)
                if missing:
                    names = ", ".join(
                        "%s (manque %g)" % (p.display_name, qty)
                        for p, qty in missing[:8]
                    )
                    return _(
                        "Pièces incomplètes pour l'assemblage de « %(kit)s » : "
                        "%(names)s. Le magasin doit poser les pièces nécessaires "
                        "(neuves pour celles parties au rebut) avant l'assemblage "
                        "de la culasse."
                    ) % {"kit": culasse.display_name, "names": names}
                return False
            # v19.0.38.165.0 (Inc 3B core) — GATE CASCADE de la FAB CARRIER : le
            # moteur ne peut être re-fabriqué tant que ses SOUS-OF culasse ne sont
            # pas terminés (les culasses assemblées doivent être présentes au WIP
            # owner pour que reassemble_engine les consomme). Bloque la fab tant
            # qu'un sous-OF n'est pas done/cancel.
            pending_subs = order.child_refurbish_order_ids.filtered(
                lambda c: c.state not in ("done", "cancel")
            )
            if pending_subs:
                return _(
                    "Sous-OF culasse non terminés : %s. L'assemblage final du "
                    "moteur attend que toutes les culasses soient reconditionnées "
                    "et assemblées."
                ) % ", ".join(
                    "%s (%s)" % (
                        s.refurbished_product_id.display_name,
                        dict(s._fields["state"].selection).get(s.state, s.state),
                    )
                    for s in pending_subs
                )
            # v19.0.38.149.0 (Augustin, Inc 2 drop chariots) — le montage final
            # vérifie la PRÉSENCE des pièces par OWNER (client) à un emplacement
            # interne, plus par chariot. Les prédécesseurs done (check ci-dessus)
            # garantissent que les rectifs sont terminées. La complétude fine du
            # kit est portée par le gate du sous-OF rectif (Inc 3).
            # v19.0.38.159.0 (Inc 3a drop chariots) — repli colis de transition
            # SUPPRIMÉ : sans owner (cas fab magasin déjà court-circuité plus haut),
            # rien à vérifier ici.
            owner = order.owner_id
            if owner:
                has_pieces = self.env["stock.quant"].search_count([
                    ("owner_id", "=", owner.id),
                    ("location_id.usage", "=", "internal"),
                    ("quantity", ">", 0),
                    ("product_id", "!=", order.refurbished_product_id.id),
                ])
                if not has_pieces:
                    return _(
                        "Aucune pièce du client présente en stock interne : rien "
                        "à assembler (le démontage a-t-il bien produit les pièces ?)."
                    )
            # v19.0.38.224.0 (Augustin — « on ne consomme que ce qui a été AMENÉ ») —
            # MONTAGE FINAL : les pièces always_replace NIVEAU MOTEUR (joint de
            # culasse, bougies, visserie — lignes directes de la BOM moteur, scrappées
            # au sablage) doivent être AMENÉES par le magasin en zone Fab avant le
            # montage, sinon le moteur serait remonté sans elles. Le magasin les
            # fournit via « Fournir la zone » (owner CHKEN) ; reassemble_engine les
            # consomme depuis la zone. Bloque tant qu'absentes (à commander si pas de
            # stock CHKEN, onglet Achats).
            if order.bom_id:
                fab_zone = self._engine_zone()
                missing_new = self._engine_moteur_new_parts_to_supply(fab_zone)
                if missing_new:
                    names = ", ".join(
                        "%s (manque %g)" % (p.display_name, qty)
                        for p, qty in list(missing_new.items())[:8]
                    )
                    return _(
                        "Pièces neuves niveau moteur manquantes en zone « %(zone)s » : "
                        "%(names)s. Le magasin doit les fournir (« Fournir la zone ») ; "
                        "commandez celles sans stock (onglet Achats)."
                    ) % {"zone": fab_zone.display_name, "names": names}
        return False

    def _engine_missing_kit_parts_on_chariot(self, kit_product):
        """v19.0.38.143.0 — Pièces du kit (sous-ensemble) MANQUANTES au WIP.

        Compare les feuilles de la BOM du kit (qté requise pour 1 sous-ensemble)
        à ce qui est réellement présent au WIP (quants owner=client à un emplacement
        interne). Renvoie une liste [(product.product, manque_float)] — vide si
        tout est présent.

        Sert au gate de démarrage de la rectif culasse : on refuse de matérialiser
        un sous-ensemble incomplet. Mêmes feuilles que reassemble_subassembly
        consommera (incl. pièces toujours-remplacées : si une pièce a été scrappée
        au sablage et pas reposée neuve, elle manque ici → blocage).

        v19.0.38.159.0 (Inc 3a drop chariots) — complétude par OWNER (WIP) seul ;
        repli chariot supprimé. (Nom conservé pour ne pas toucher les appelants.)
        """
        self.ensure_one()
        order = self.refurbish_order_id
        owner = order.owner_id
        if not kit_product or not owner:
            return []
        company = order.company_id or self.env.company
        bom = self.env["engine.bom"]._engine_bom_find(
            kit_product, company_id=company.id,
        )
        if not bom:
            return []
        needed = bom._engine_explode_leaves(kit_product, 1.0)
        if not needed:
            return []
        on_cart = {}
        present = self.env["stock.quant"].search([
            ("owner_id", "=", owner.id),
            ("location_id.usage", "=", "internal"),
            ("quantity", ">", 0),
        ])
        for q in present:
            on_cart[q.product_id.id] = on_cart.get(q.product_id.id, 0.0) + q.quantity
        missing = []
        for leaf, qty_needed in needed.items():
            shortfall = qty_needed - on_cart.get(leaf.id, 0.0)
            if shortfall > 1e-6:
                missing.append((leaf, shortfall))
        return missing

    def _engine_missing_kit_parts_in_zone(self, kit_product, zone):
        """v19.0.38.217.0 (B8 — le magasin fournit aussi le neuf) — feuilles du kit
        MANQUANTES dans la ZONE (tous propriétaires confondus).

        Différence avec _engine_missing_kit_parts_on_chariot (owner=client, tout
        l'interne) : on compte ce qui est PHYSIQUEMENT dans la zone du poste —
        cores du client (owner=client) ET pièces neuves (owner=CHKEN) — car
        l'assemblage du sous-ensemble (à la rectif fusionnée) consomme les deux.
        Sert au GATE de complétude au démarrage de la rectif : tant que le kit
        complet n'est pas dans la zone, on ne démarre pas (le magasin doit fournir
        cores + neuf via « Fournir la zone »). Renvoie [(product, manque)]."""
        self.ensure_one()
        order = self.refurbish_order_id
        company = order.company_id or self.env.company
        if not kit_product or not zone:
            return []
        bom = self.env["engine.bom"]._engine_bom_find(
            kit_product, company_id=company.id,
        )
        if not bom:
            return []
        needed = bom._engine_explode_leaves(kit_product, 1.0)
        if not needed:
            return []
        in_zone = {}
        for q in self.env["stock.quant"].search([
            ("location_id", "child_of", zone.id),
            ("quantity", ">", 0),
        ]):
            in_zone[q.product_id.id] = in_zone.get(q.product_id.id, 0.0) + q.quantity
        missing = []
        for leaf, qty_needed in needed.items():
            if leaf.id == kit_product.id:
                continue
            shortfall = qty_needed - in_zone.get(leaf.id, 0.0)
            if shortfall > 1e-6:
                missing.append((leaf, shortfall))
        return missing

    def _engine_refresh_ready_states(self):
        """Resynchronise le label pending↔ready des opérations non démarrées avec
        la gate réelle (`_engine_start_blocking_reason`). Appelé au finish d'une
        opération et au Go client. Source de vérité unique = la gate."""
        for op in self:
            if op.state not in ("pending", "ready"):
                continue
            op.state = "pending" if op._engine_start_blocking_reason() else "ready"

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------

    def button_start(self):
        """Démarre (ou reprend) l'opération + le chrono.

        PREMIER démarrage : gate `_engine_start_blocking_reason` (séquence + CQ +
        accord client), puis passe en progress et, pour la décompose : décompose le
        moteur (engine.stock.flow) + ouvre le CQ valorisation. REPRISE (déjà en
        progress, chrono en pause) : relance juste le chrono (pas de ré-exécution
        des effets métier ni de re-gate).

        Le temps est suivi par le module natif `timer` (par utilisateur) ; cumulé
        sur `duration` au Terminer (button_finish).
        """
        for op in self:
            if op.state in ("done", "cancel"):
                continue
            first_start = op.state != "progress"
            if first_start:
                # v19.0.38.149.0 (Augustin, Inc 2 drop chariots) — PLUS de wizard
                # d'affectation chariot au démarrage du démontage : les pièces
                # décomposées atterrissent à l'emplacement WIP avec owner=client
                # (isolation par owner). Le gate (_engine_start_blocking_reason)
                # vérifie BOM + moteur réceptionné.
                reason = op._engine_start_blocking_reason()
                if reason:
                    raise UserError(_(
                        "Impossible de démarrer « %(op)s » : %(why)s",
                    ) % {"op": op.name, "why": reason})
                op.write({
                    "state": "progress",
                    "date_start": fields.Datetime.now(),
                })
                if op.refurbish_order_id.state == "confirmed":
                    op.refurbish_order_id.state = "in_progress"
                # v19.0.38.261.0 — avancement de l'état DOSSIER aux jalons
                # atelier. Sans ces transitions, le dossier restait « sablage »
                # du Go jusqu'à pret_livrer : l'onglet Fabrication (filtre par
                # défaut prep_assemblage/assemblage/cq_final) restait VIDE pour
                # le monteur, et le bandeau « prochaine action » mentait sur
                # les sous-OF rectif (vécu E2E nuit, dossier 0267).
                _dossier = op.refurbish_order_id.dossier_id
                if _dossier:
                    if (op.operation_type == "rectif"
                            and _dossier.state == "sablage"):
                        _dossier.sudo().write({"state": "rectification"})
                    elif (op.operation_type == "assembly"
                          and not op.refurbish_order_id.parent_refurbish_order_id
                          and _dossier.state in (
                              "sablage", "magasin", "magasin_reception_validee",
                              "rectification", "prep_assemblage")):
                        _dossier.sudo().write({"state": "assemblage"})
                # v19.0.38.159.0 (Inc 3a drop chariots) — _engine_route_chariot_to_
                # workcenter SUPPRIMÉ : plus de transfert de chariot vers le poste
                # (le chariot physique n'a plus d'existence Odoo, les pièces restent
                # au WIP owner=client). De même _engine_pull_chariot_cores (fab
                # magasin) supprimé.
                if op.operation_type == "decompose":
                    order = op.refurbish_order_id
                    if order.dossier_id and order.dossier_id.type_OF == "USINAGE":
                        # v19.0.38.201.0 (Inc L) — USINAGE : pas de décomposition.
                        # On relocalise LA pièce (même lot, owner=client) vers la
                        # zone Diagnostic/Valorisation du poste ; diag + CQ s'y font.
                        self.env["engine.stock.flow"].route_usinage_piece_to_zone(
                            order, op._engine_zone(),
                        )
                    else:
                        # Décompose le moteur (consume VIN / produce feuilles).
                        self.env["engine.stock.flow"].decompose_engine(order)
                elif op.operation_type == "sablage":
                    # v19.0.38.189.0 (Inc C/M3 — refonte zones) — transition AUTO
                    # Valorisation→Sablage : amène les pièces démontées (owner) dans
                    # la zone Sablage du poste, là où le sablage les traite. Opérée
                    # par l'opérateur valo (interne), pas le magasin. No-op pour la
                    # fab magasin (pas de démontage). Évolutif (zones = poste.location_id).
                    order = op.refurbish_order_id
                    Flow = self.env["engine.stock.flow"]
                    if order.dossier_id and order.dossier_id.type_OF == "USINAGE":
                        # v19.0.38.201.0 (Inc L) — USINAGE : transition lot-scopée de
                        # LA pièce (Valorisation→Sablage), pas de tous les quants
                        # owner du dossier. Court-circuite la branche ES/owner.
                        Flow.route_usinage_piece_to_zone(order, op._engine_zone())
                        src_zone = dest_zone = False
                    else:
                        dem_op = order.operation_ids.filtered(
                            lambda o: o.operation_type == "decompose"
                        )[:1]
                        src_zone = dem_op._engine_zone() if dem_op else False
                        dest_zone = op._engine_zone()
                    if src_zone and dest_zone:
                        if order.workflow_type == "es" and order.bom_id:
                            # v19.0.38.191.0 (Inc G) — ES sablage PARTIEL : seules les
                            # pièces SABLABLES vont au sablage ; les NON-sablables
                            # partent en transfert EN ATTENTE vers le magasin
                            # (validé par le magasinier = rangement étagère). owner
                            # bascule CHKEN au Go (switch_es_owner_to_company).
                            non_sablable = order.bom_id\
                                ._engine_non_sablable_leaf_product_ids(
                                    order.refurbished_product_id,
                                )
                            Flow.route_owner_quants_between_zones(
                                order, src_zone, dest_zone,
                                exclude_product_ids=non_sablable,
                            )
                            if non_sablable:
                                # v19.0.38.273.3 (RÈGLE OWNER) — destination selon
                                # l'owner : ES après Go = owner société CHKEN → racine
                                # MAGASIN (rangement étagère par putaway natif) ; si
                                # l'owner est encore le client (avant bascule) → zone
                                # CHARIOTS isolée. Cohérent avec le sablage finish.
                                company_partner = order.company_id.partner_id
                                if order.owner_id and order.owner_id == company_partner:
                                    magasin = (
                                        order.company_id.engine_location_magasin_id
                                        or dest_zone
                                    )
                                else:
                                    magasin = (
                                        order.company_id
                                        ._get_engine_magasin_chariot_location()
                                        or dest_zone
                                    )
                                Flow.route_owner_quants_between_zones(
                                    order, src_zone, magasin,
                                    product_ids=non_sablable, validate=False,
                                )
                        else:
                            Flow.route_owner_quants_between_zones(
                                order, src_zone, dest_zone,
                            )
                # Inc 2 (v19.0.38.84.0) — ouvre le CQ mappé à l'étape (règle métier
                # fixe _for_operation : démontage→valo, sablage→post-sablage,
                # rectif→rectif bloc/culasse/vilo, fabrication→final). Avant : seule
                # la décompose ouvrait un CQ ; les étapes aval n'en ouvraient aucun.
                ctype = self.env["engine.control.type"]._for_operation(op)
                if ctype:
                    op._engine_open_control(ctype)
            # Chrono natif (timer.mixin) : démarre, ou reprend après une pause.
            op.action_timer_start()
        return True

    # v19.0.38.157.0 (Inc 2b drop chariots) — `_engine_open_chariot_assign_wizard`
    # et `_engine_open_magasin_reassign_wizard` SUPPRIMÉS (code mort) : plus aucun
    # appelant depuis le passage owner+emplacement (démontage sans chariot, sablage
    # sans réassignation chariot). Les wizards correspondants sont retirés en Inc 2b.

    def action_magasin_supply_zone(self):
        """v19.0.38.190.0 (Inc E) / v19.0.38.213.0 (B5 — le magasin valide) — LE
        VERROU côté magasinier, en VRAI PICKING.

        Le magasin FOURNIT la zone de cette opération : crée un transfert interne
        (pièces de l'OF présentes au MAGASIN — CHARIOTS + étagères, child_of magasin
        — vers la zone du poste) laissé EN ATTENTE. Le magasinier le VALIDE (il sort
        physiquement la pièce, ajuste si besoin, confirme) → ce clic dépose les
        pièces dans la zone → le gate présence-en-zone passe.

        Avant (≤ v38.212) : déplacement auto-validé d'un clic → le logiciel devançait
        le geste (Augustin, symptôme 3). Désormais : picking `assigned` validé par
        le magasinier. cf [[feedback_logiciel_ne_devance_pas_humain]].

        Returns: action ouvrant le picking créé (le magasinier le valide), ou une
        notification si rien à fournir.
        """
        self.ensure_one()
        zone = self._engine_zone()
        company = self.refurbish_order_id.company_id or self.env.company
        magasin = company.engine_location_magasin_id
        if not zone or not magasin:
            raise UserError(_(
                "Zone du poste ou emplacement Magasin introuvable : configuration "
                "incomplète (poste sans zone ?)."
            ))
        # v19.0.38.241.0 (Augustin) — IDEMPOTENT : si un transfert d'appro ouvert
        # existe déjà pour CET OF vers cette zone, on le ROUVRE au lieu d'en créer
        # un nouveau (le bouton « Fournir depuis magasin » re-cliqué ne doit pas
        # dupliquer le transfert). Même clé que l'auto-création dashboard.
        existing = self.env["stock.picking"].search([
            ("state", "in", ["draft", "confirmed", "assigned"]),
            ("location_dest_id", "=", zone.id),
            ("move_ids.engine_refurbish_order_id", "=", self.refurbish_order_id.id),
        ])
        pickings = existing or self._engine_build_supply_pickings()
        if not pickings:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "type": "warning",
                    "title": _("Rien à fournir"),
                    "message": _(
                        "Aucune pièce de ce dossier au magasin à transférer vers "
                        "« %s ». Les pièces y sont-elles bien arrivées (après "
                        "sablage) ? Les pièces neuves sont-elles en stock (sinon "
                        "à commander, onglet Achats) ?"
                    ) % zone.display_name,
                    "sticky": False,
                },
            }
        # Le magasinier valide le(s) picking(s) (sortie physique + confirmation) →
        # c'est SA validation qui dépose les pièces dans la zone et débloque l'op.
        if len(pickings) == 1:
            return {
                "type": "ir.actions.act_window",
                "name": _("Fournir la zone « %s » — valider le transfert") % zone.display_name,
                "res_model": "stock.picking",
                "res_id": pickings.id,
                "view_mode": "form",
                "target": "current",
            }
        return {
            "type": "ir.actions.act_window",
            "name": _("Fournir la zone « %s » — transferts à valider") % zone.display_name,
            "res_model": "stock.picking",
            "domain": [("id", "in", pickings.ids)],
            "view_mode": "list,form",
            "target": "current",
        }

    def _engine_build_supply_pickings(self):
        """v19.0.38.224.0 — Construit (SANS valider) le(s) transfert(s) interne(s)
        magasin→zone qui fournissent cette opération : cores owner de l'OF présents
        au MAGASIN + (sous-OF assemblable) pièces NEUVES CHKEN manquantes pour
        compléter le kit. Source STRICTEMENT le magasin (`route_*` part de
        `magasin`, `supply_new_parts_to_zone` borne `child_of magasin`) → on ne tire
        JAMAIS de stock CHKEN situé ailleurs, on ne décrémente que le magasin (cf
        avertissement Augustin sur la fab). Returns: stock.picking (vide si rien à
        fournir — pièces pas encore au magasin / pas de stock neuf)."""
        self.ensure_one()
        order = self.refurbish_order_id
        company = order.company_id or self.env.company
        zone = self._engine_zone()
        magasin = company.engine_location_magasin_id
        Picking = self.env["stock.picking"]
        if not zone or not magasin:
            return Picking.browse()
        Flow = self.env["engine.stock.flow"]
        # v19.0.38.239.0 (Augustin) — un SOUS-OF (culasse/bloc/vilo) ne tire du
        # magasin QUE les pièces de SON kit (pas tout le chariot) : on scope le
        # transfert owner aux feuilles éclatées de sa BOM. « En physique on envoie
        # la culasse et ses pièces, pas le chariot complet. » Le montage final
        # (carrier) reste non scopé (il assemble tout le reste, une fois les
        # sous-ensembles faits).
        picking = Picking.browse()
        if order.dossier_id and order.dossier_id.type_OF == "USINAGE":
            # v19.0.38.252.0 (audit pré-démo) — USINAGE : fourniture LOT-SCOPÉE
            # (LA pièce du dossier), pas owner-scopée. Avant : product_ids=None
            # → le transfert embarquait TOUT ce que ce client possède au magasin
            # (drain multi-dossiers du même client).
            picking = Flow.route_usinage_piece_to_zone(order, zone, validate=False)
        elif order.owner_id:
            owner_product_ids = None
            qty_cap = None
            if order.parent_refurbish_order_id and order.bom_id:
                leaves = order.bom_id._engine_explode_leaves(
                    order.refurbished_product_id, 1.0,
                )
                owner_product_ids = [p.id for p in leaves]
                # v19.0.38.260.0 — cap au BESOIN RESTANT du kit : sans borne,
                # chaque sous-OF tirait le stock TOTAL du client pour les
                # produits partagés (soupapes des 2 culasses) → le 1er transfert
                # validé drainait tout, le suivant restait insatisfiable.
                qty_cap = self._engine_core_qty_cap(leaves, zone)
            picking = Flow.route_owner_quants_between_zones(
                order, magasin, zone, product_ids=owner_product_ids,
                validate=False, product_qty_cap=qty_cap,
            )
        # v19.0.38.252.0 — pas d'owner (FAB MAGASIN) : pas de cores client à
        # tirer ; tout le kit vient du stock CHKEN via `want` ci-dessous (un
        # route owner-less sans filtre produit aurait embarqué tout le magasin).
        # v19.0.38.247.0 (Augustin) — UN SEUL transfert avec TOUTES les pièces du kit :
        # les pièces NEUVES (owner CHKEN, en DEMANDE même sans stock) sont AJOUTÉES au
        # MÊME transfert que les cores (plus de 2e transfert). Le manquant reste « à
        # recevoir » → le transfert n'est validable QUE lorsque tout est présent (garde
        # button_validate via engine_is_zone_supply) → pas d'écart de stock inutile.
        want = {}
        if order.bom_id and (
            order.parent_refurbish_order_id
            or (order.workflow_type == "magasin_batch"
                and self.operation_type == "rectif")
        ):
            # Sous-OF assemblable : feuilles du kit (explode) non couvertes.
            # v19.0.38.252.0 — FAB MAGASIN d'un sous-ensemble : MÊME besoin (tout
            # le kit depuis le stock CHKEN ; _engine_new_parts_to_supply est
            # owner-less-safe : client_mag vide sans owner, demande complète).
            want = self._engine_new_parts_to_supply(order.refurbished_product_id, zone)
        elif (not order.parent_refurbish_order_id and order.bom_id
              and self.operation_type == "assembly"):
            # CARRIER (montage final) : pièces always_replace NIVEAU MOTEUR.
            want = self._engine_moteur_new_parts_to_supply(zone)
        if want:
            picking = Flow.supply_new_parts_to_zone(
                order, zone, want, picking=picking or None,
            )
        if picking:
            picking.engine_is_zone_supply = True
            picking.sudo().action_assign()  # réserve cores + neuf dispo ; manquant=à recevoir
        return picking or Picking.browse()

    def _engine_ensure_zone_supply(self):
        """v19.0.38.224.0 (Augustin — UN SEUL geste) — DÈS qu'une op rectif/assembly
        a un besoin RÉEL de fourniture (pièces présentes au magasin, zone pas encore
        approvisionnée), matérialise DIRECTEMENT le transfert magasin→zone EN ATTENTE
        — au lieu d'attendre un clic « Fournir la zone » qui le créait à la demande.
        Le transfert apparaît tout de suite dans « Transferts à valider » : le
        magasinier l'OUVRE, saisit/scanne les quantités prises et valide à la fin
        (flux natif Odoo). Un seul aller-retour, pas deux.

        Idempotent : ne recrée pas si un transfert d'appro ouvert (dest = cette zone)
        existe déjà pour le dossier. Naturellement borné : `_engine_build_supply_
        pickings` ne déplace QUE ce qui est au magasin → si les pièces n'y sont pas
        encore (amont pas fait), il renvoie vide → aucun picking créé (le logiciel ne
        devance pas le geste). cf [[feedback_logiciel_ne_devance_pas_humain]]."""
        Picking = self.env["stock.picking"]
        for op in self:
            if op.operation_type not in ("rectif", "assembly"):
                continue
            if op.state not in ("pending", "ready"):
                continue
            order = op.refurbish_order_id
            if order.state not in ("confirmed", "in_progress"):
                continue
            dossier = order.dossier_id
            # v19.0.38.252.0 (Augustin — audit pré-démo) — FAB MAGASIN : un OF
            # magasin_batch n'a PAS de dossier client mais sa RECTIF a le même
            # besoin de fourniture (kit complet depuis le stock magasin CHKEN).
            # Avant : skip systématique → la rectif fab magasin restait bloquée
            # « zone vide » sans qu'aucun transfert n'apparaisse au magasinier.
            # L'op assembly magasin_batch reste exclue (produce_from_stock
            # réserve nativement au stock, pas de pré-chargement de zone).
            if not dossier and not (
                order.workflow_type == "magasin_batch"
                and op.operation_type == "rectif"
            ):
                continue
            zone = op._engine_zone()
            if not zone:
                continue
            # v19.0.38.258.0 — cores ENCORE EN ROUTE vers le magasin (ex. retour
            # sablage→CHARIOTS en attente de validation magasinier) : on ATTEND
            # leur arrivée avant de matérialiser l'appro de zone. Sinon l'ensure
            # (déclenché à l'ouverture du dashboard magasin) voit « rien au
            # magasin » et demande le kit ENTIER en pièces NEUVES, en doublon
            # des cores to_keep du client (vécu E2E nuit, dossier 0267). Le
            # transfert d'appro fusionné (cores + delta neuf) se crée au passage
            # suivant, une fois le retour validé — un seul geste, pas de doublon.
            magasin_loc = (
                order.company_id or self.env.company
            ).engine_location_magasin_id
            if dossier and order.owner_id and magasin_loc and Picking.search_count([
                ("state", "in", ["draft", "waiting", "confirmed", "assigned"]),
                ("dossier_id", "=", dossier.id),
                ("location_dest_id", "child_of", magasin_loc.id),
            ]):
                continue
            # v19.0.38.239.0 (Augustin) — NE PAS fournir la zone Fab du montage
            # final tant que les sous-OF rectif (culasse/bloc/vilo) ne sont pas
            # terminés. Sinon les mêmes pièces partent vers Rectif ET Fab en même
            # temps (impossible physiquement : on ne peut pas envoyer la même pièce
            # deux fois). La fab ne se fournit qu'une fois les sous-ensembles
            # assemblés (les cores rectifiés y sont déjà arrivés via la rectif).
            if op.operation_type == "assembly" and not order.parent_refurbish_order_id:
                children = order.child_refurbish_order_ids
                if children and any(
                    c.state not in ("done", "cancel") for c in children
                ):
                    continue
            # Idempotence PAR OF SOURCE : chaque sous-OF rectif a SON propre transfert
            # vers la zone Rectif (la culasse, puis le bloc, puis le vilo), au lieu
            # d'un seul transfert global qui embarquait tout. On clé sur les moves de
            # CET OF (owner + pièces neuves portent engine_refurbish_order_id=order).
            if Picking.search_count([
                ("state", "in", ["draft", "confirmed", "assigned"]),
                ("location_dest_id", "=", zone.id),
                ("move_ids.engine_refurbish_order_id", "=", order.id),
            ]):
                continue
            op._engine_build_supply_pickings()

    def _engine_core_qty_cap(self, needed, zone):
        """v19.0.38.260.0 — {product_id: qté restant à amener en zone} pour CE
        kit = besoin kit − déjà en zone − déjà demandé par un transfert ouvert
        du dossier vers cette zone. Règle sérié : seul un lot DE CE DOSSIER
        couvre le besoin (un sérié « neuf » sans dossier ne remplace pas le
        core client à rectifier)."""
        self.ensure_one()
        order = self.refurbish_order_id
        dossier = order.dossier_id
        pids = [p.id for p in needed]
        in_zone = {}
        for q in self.env["stock.quant"].search([
            ("product_id", "in", pids),
            ("location_id", "child_of", zone.id),
            ("quantity", ">", 0),
        ]):
            if q.product_id.tracking == "serial" and dossier:
                lot_dossier = q.lot_id.engine_dossier_id if q.lot_id else False
                if lot_dossier != dossier:
                    continue
            in_zone[q.product_id.id] = in_zone.get(q.product_id.id, 0.0) + q.quantity
        requested = {}
        dom = [
            ("product_id", "in", pids),
            ("state", "not in", ("done", "cancel")),
            ("location_dest_id", "child_of", zone.id),
        ]
        if dossier:
            dom.append(("picking_id.dossier_id", "=", dossier.id))
        else:
            dom.append(("engine_refurbish_order_id", "=", order.id))
        for mv in self.env["stock.move"].search(dom):
            requested[mv.product_id.id] = (
                requested.get(mv.product_id.id, 0.0) + mv.product_uom_qty
            )
        return {
            p.id: max(0.0, qty - in_zone.get(p.id, 0.0) - requested.get(p.id, 0.0))
            for p, qty in needed.items()
        }

    def _engine_new_parts_to_supply(self, kit_product, zone):
        """v19.0.38.217.0 (B8) — {product: qté} de PIÈCES NEUVES (CHKEN) à fournir
        en zone pour compléter le kit, = feuilles du kit non couvertes par ce qui est
        DÉJÀ en zone + ce que le client possède au magasin (apporté par le picking
        owner). Le reste vient du stock CHKEN. Borné ≥ 0."""
        self.ensure_one()
        order = self.refurbish_order_id
        company = order.company_id or self.env.company
        owner = order.owner_id
        Quant = self.env["stock.quant"]
        bom = self.env["engine.bom"]._engine_bom_find(kit_product, company_id=company.id)
        if not bom:
            return {}
        needed = bom._engine_explode_leaves(kit_product, 1.0)
        if not needed:
            return {}
        magasin = company.engine_location_magasin_id
        # v19.0.38.223.0 — NE PAS demander de neuf pour un core « à réparer » : il
        # est rectifié et réutilisé (jamais remplacé). Sans ce filtre, tant que le
        # core to_repair n'est pas physiquement revenu en zone, il comptait comme
        # « manquant » → on commandait/posait une pièce neuve EN DOUBLON du core en
        # cours de rectif. (Mêmes feuilles que reassemble_subassembly, même règle.)
        dossier = order.dossier_id
        to_repair_pids = set()
        if dossier:
            to_repair_pids = set(self.env["stock.lot"].search([
                ("engine_dossier_id", "=", dossier.id),
                ("repair_state", "=", "to_repair"),
            ]).mapped("product_id").ids)

        def _grouped(domain):
            res = {}
            for q in Quant.search(domain):
                res[q.product_id.id] = res.get(q.product_id.id, 0.0) + q.quantity
            return res

        in_zone = _grouped([("location_id", "child_of", zone.id), ("quantity", ">", 0)])
        client_mag = {}
        if owner:
            # v19.0.38.258.0 — la couverture client compte les pièces du client
            # PARTOUT en interne (zone sablage, tampon CHARIOTS, transit…), plus
            # seulement `child_of magasin`. Vécu E2E nuit (dossier 0267) : l'ensure
            # a tourné pendant que les cores étaient encore en zone Sablage
            # (retour magasin non validé) → kit ENTIER demandé en pièces NEUVES,
            # doublant les AAC/vilo/soupapes to_keep du client. Une pièce que le
            # client POSSÈDE (keep/repair, où qu'elle soit dans l'atelier) n'a
            # jamais besoin d'un double neuf. Pièces tracées scopées au dossier
            # (un core d'un AUTRE dossier du même client ne couvre pas ce kit,
            # cf [[feedback_owner_isolation_per_client_not_per_engine]]).
            dossier_for_scope = dossier
            for q in Quant.search([
                ("owner_id", "=", owner.id),
                ("location_id.usage", "=", "internal"),
                ("quantity", ">", 0),
            ]):
                lot_dossier = q.lot_id.engine_dossier_id if q.lot_id else False
                if lot_dossier and dossier_for_scope and lot_dossier != dossier_for_scope:
                    continue
                client_mag[q.product_id.id] = (
                    client_mag.get(q.product_id.id, 0.0) + q.quantity
                )
        want = {}
        for leaf, qty in needed.items():
            if leaf.id == kit_product.id or leaf.id in to_repair_pids:
                continue
            covered = in_zone.get(leaf.id, 0.0) + client_mag.get(leaf.id, 0.0)
            short = qty - covered
            if short > 1e-6:
                want[leaf] = short
        return want

    def _engine_moteur_new_parts_to_supply(self, zone):
        """v19.0.38.224.0 (Augustin) — {product: qté} de pièces NEUVES NIVEAU MOTEUR
        à fournir en zone Fab pour le montage final = lignes DIRECTES `always_replace`
        de la BOM moteur (joint de culasse, bougies, visserie — TOUJOURS remplacées,
        scrappées au sablage), moins ce qui est déjà en zone. PAS l'explode : les
        sous-ensembles (culasse/bloc/vilo) sont assemblés et leurs pièces à remplacer
        sont gérées par LEUR sous-OF (B8) ; ici on ne traite que le niveau moteur.
        Borné ≥ 0."""
        self.ensure_one()
        order = self.refurbish_order_id
        bom = order.bom_id
        if not bom or not zone:
            return {}
        Quant = self.env["stock.quant"]
        in_zone = {}
        for q in Quant.search([
            ("location_id", "child_of", zone.id), ("quantity", ">", 0),
        ]):
            in_zone[q.product_id.id] = in_zone.get(q.product_id.id, 0.0) + q.quantity
        want = {}
        for line in bom.bom_line_ids.filtered(lambda l: l.always_replace):
            product = line.product_id
            short = (line.product_qty or 0.0) - in_zone.get(product.id, 0.0)
            if short > 1e-6:
                want[product] = short
        return want

    def button_pause(self):
        """Met le CHRONO en pause — l'opération reste « en cours » (l'opérateur
        s'arrête temporairement). Reprise via button_start / Reprendre."""
        for op in self:
            if op.state == "progress" and op.is_timer_running:
                op.action_timer_pause()
        return True

    def action_add_optional_parts(self):
        """v19.0.38.85.0 — Ouvre le wizard d'ajout de pièces optionnelles (ex.
        chemises) au poste. Le rectifieur saisit les quantités réellement posées ;
        la validation consomme depuis le magasin + ajoute au devis."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Ajouter des pièces optionnelles"),
            "res_model": "engine.refurbish.add.optional.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_operation_id": self.id},
        }

    # v19.0.38.159.0 (Inc 3a drop chariots) — méthodes chariot SUPPRIMÉES (mortes) :
    #   - _engine_pull_chariot_cores (fab magasin : piochait les cores to_repair sur
    #     le chariot pour repair_lot_ids ; sans chariot → mort)
    #   - _engine_route_chariot_to_workcenter (transfert induit chariot → poste)
    #   - _engine_route_chariot_to_magasin (retour chariot → magasin)
    # L'isolation des pièces se fait par OWNER au WIP, sans déplacement de colis.

    def button_finish(self):
        """Termine l'opération + applique les effets métier par type :
        - rectif   : marque les pièces dispatchées (repair_lot_ids) « rectifié »
          (repair_state to_repair → repaired).
        - assembly : RÉASSEMBLE le moteur (consomme les pièces owner=client au WIP
          → re-produit le VIN, invariant 1→0→1 + garde série) via engine.stock.flow.
        - decompose / sablage / transfer : pas d'effet stock supplémentaire ici.

        v19.0.38.159.0 (Inc 3a drop chariots) — tous les déplacements / libérations
        de CHARIOT retirés (retour magasin par rectif/sablage, release au montage) :
        l'isolation des pièces est portée par l'owner au WIP, sans colis.
        """
        Flow = self.env["engine.stock.flow"]
        for op in self:
            if op.state in ("done", "cancel"):
                continue
            # Inc 2 (v19.0.38.84.0) — gate CQ : une étape qui a ouvert un contrôle
            # qualité ne peut être terminée tant qu'il n'est pas validé (verdict
            # saisi). Ferme le trou « on termine l'étape sans contrôler ».
            if op.control_session_id and op.control_session_id.state != "validated":
                raise UserError(_(
                    "Terminez d'abord le contrôle qualité de « %(op)s » : "
                    "il doit être validé.",
                ) % {"op": op.name})
            # Chrono natif (timer.mixin) : arrête le timer de l'utilisateur (s'il
            # tourne ou est en pause) et CUMULE le temps passé (minutes) sur
            # `duration` (= coût main d'œuvre × costs_hour pour le costing).
            if op.user_timer_id:
                minutes = op.action_timer_stop()
                op.duration = (op.duration or 0.0) + (minutes or 0.0)
            if op.operation_type == "rectif":
                # v19.0.38.208.0 (Inc L) — USINAGE : le diag usinage = mesures
                # métrologiques (pas de verdict keep/repair) → repair_lot_ids reste
                # VIDE. On marque donc la PIÈCE elle-même (lot de l'OF) « repaired »
                # à la fin de la rectif, pour cohérence avec la worklist « pièces »
                # du dashboard (filtre repair_state) et la spec §4.3-É6 (« finish :
                # pièce repaired, même lot »). Scopé USINAGE (0 impact moteur).
                _uop = op.refurbish_order_id
                if _uop.dossier_id and _uop.dossier_id.type_OF == "USINAGE":
                    if _uop.lot_id and _uop.lot_id.repair_state != "repaired":
                        _uop.lot_id.repair_state = "repaired"
                    # v19.0.38.252.0 (audit pré-démo) — même maillon manquant que
                    # v38.250, côté USINAGE : la pièce rectifiée RETOURNE AU
                    # MAGASIN (picking EN ATTENTE → CHARIOTS, lot-scopé, validé
                    # par le magasinier). Sans ça elle restait en zone Rectif et
                    # la livraison/le rangement partait du banc de rectif.
                    _chariots_u = (_uop.company_id or self.env.company
                                   )._get_engine_magasin_chariot_location()
                    if _chariots_u:
                        Flow.route_usinage_piece_to_zone(
                            _uop, _chariots_u, validate=False,
                        )
                lots = op.repair_lot_ids.filtered(
                    lambda l: l.repair_state == "to_repair"
                )
                if lots:
                    lots.write({"repair_state": "repaired"})
                # v19.0.38.152.0 (Inc 6 costing — Augustin) — la MAIN D'ŒUVRE de
                # rectif se reporte sur le coût des pièces rectifiées : on répartit
                # le coût main d'œuvre de l'opération (durée × taux poste) sur ses
                # lots à réparer. Alimente engine.dossier.engine_rectif_cost_total
                # (jusque-là toujours 0 : rectif_cost jamais écrit). Idempotence :
                # on ne ré-impute pas une op déjà done (button_finish skip done).
                labor = op.valuation_labor_cost or 0.0
                if labor and op.repair_lot_ids:
                    per_lot = labor / len(op.repair_lot_ids)
                    for lot in op.repair_lot_ids:
                        lot.rectif_cost = (lot.rectif_cost or 0.0) + per_lot
                # v19.0.38.276.0 (architecture BOM définitive — décision Augustin
                # 2026-06-10) — DEUX gestes seulement, selon la NATURE du sous-OF :
                #   • CULASSE = sous-ensemble ASSEMBLÉ : produit fini DISTINCT de son
                #     core (culasse assemblée 386/387 ≠ culasse nue). Sa BOM (59/60)
                #     décrit l'assemblage → reassemble_subassembly MATÉRIALISE un
                #     nouveau lot culasse. Discriminant : la BOM du produit fini porte
                #     une ligne NON-optionnelle dont le produit est un AUTRE produit
                #     sérié (le core nu).
                #   • BLOC / VILO = PIÈCES du moteur rectifiées EN PLACE (même n° de
                #     série). Pas de produit à fabriquer, pas de matérialisation. Le
                #     bloc reçoit ses chemises pendant la rectif via le WIZARD pièces
                #     optionnelles (engine_add_optional_parts : conso magasin + coût
                #     moteur, pas de refacturation) — PAS ici automatiquement. Le lot
                #     du core est marqué `repaired` (ci-dessus via repair_lot_ids ;
                #     filet all-keep ci-dessous). Le core voyage ensuite vers le
                #     magasin (route ci-dessous) pour le montage final.
                # Le carrier ne porte aucune op rectif (DEM/SABL/Montage) → jamais ici.
                _ro = op.refurbish_order_id
                if _ro.parent_refurbish_order_id:
                    prod = _ro.refurbished_product_id
                    sub_bom = self.env["engine.bom"]._engine_bom_find(
                        prod, company_id=(_ro.company_id or self.env.company).id,
                    )
                    assembles_distinct = bool(sub_bom) and any(
                        (not bl.optional) and bl.product_id != prod
                        and bl.product_id.tracking == "serial"
                        for bl in sub_bom.bom_line_ids
                    )
                    if assembles_distinct:
                        # CULASSE — matérialise le produit assemblé distinct (nouveau lot).
                        Flow.reassemble_subassembly(
                            _ro, prod, link_operation=op,
                        )
                    else:
                        # BLOC / VILO — rectif en place : rien à matérialiser. Filet
                        # all-keep : si aucun core dispatché (repair_lot_ids vide), on
                        # marque quand même le lot du core repaired pour vider la
                        # worklist. prod est le core sérié lui-même ; les chemises du
                        # bloc ont été posées par le wizard pendant la rectif.
                        core_lot = _ro.lot_id or op.repair_lot_ids[:1]
                        if core_lot and core_lot.repair_state != "repaired":
                            core_lot.repair_state = "repaired"
                    # v19.0.38.250.0 (Augustin — E2E) — le produit fini RETOURNE AU
                    # MAGASIN : picking EN ATTENTE Zone Rectif → CHARIOTS, validé par
                    # le magasinier. Pour culasse = le lot produit ; pour bloc/vilo =
                    # le CORE lui-même (il doit voyager pour le montage). On route donc
                    # systématiquement par le product_id cible (le core/culasse fini),
                    # quel que soit le geste ci-dessus. Scopé au seul produit fini : la
                    # zone Rectif est partagée par les autres sous-OF du dossier.
                    rectif_zone = op._engine_zone()
                    chariots = (_ro.company_id or self.env.company
                                )._get_engine_magasin_chariot_location()
                    if rectif_zone and chariots:
                        Flow.route_owner_quants_between_zones(
                            _ro, rectif_zone, chariots,
                            product_ids=prod.ids,
                            validate=False,
                        )
                elif (_ro.workflow_type == "magasin_batch" and _ro.bom_id
                        and not _ro.parent_refurbish_order_id):
                    # v19.0.38.250.0 — FAB MAGASIN d'un sous-ensemble (culasse/
                    # bloc/vilo make-to-stock) : depuis la fusion 1-op (38.210,
                    # op ASSY retirée des BOM sous-ensembles), PLUS RIEN ne
                    # produisait le sous-ensemble au finish (la branche fusion
                    # ci-dessus exige un parent ; produce_from_stock n'était
                    # appelé que par l'op assembly disparue). On produit ici
                    # (stock CHKEN, UserError listant la matière manquante) puis
                    # picking de RANGEMENT EN ATTENTE → Magasin : le magasinier
                    # le valide et range sur l'étagère (putaway/choix manuel).
                    produce = Flow.produce_from_stock(_ro)
                    Flow.route_produced_to_storage(_ro, produce)
            elif op.operation_type == "assembly":
                order = op.refurbish_order_id
                # v19.0.38.156.0 (Inc 3/9) — FABRICATION MAGASIN (make-to-stock,
                # moteur ou pièce) : produce depuis le STOCK (composants réservés),
                # SANS chariot. Flux client (matching/garantie/es, owner) :
                # réassemblage des pièces du client.
                # v19.0.38.210.0 — l'op ASSY ne porte plus que le CARRIER (le
                # sous-OF assemble à sa rectif, cf branche rectif ci-dessus). Donc
                # ici order n'a jamais de parent : reassemble_engine ou fab magasin.
                if order.workflow_type == "magasin_batch":
                    _produce = Flow.produce_from_stock(order)
                    # v19.0.38.252.0 (audit pré-démo) — le produit fini (moteur
                    # fab magasin, chemise) stagnait au stock racine : picking de
                    # RANGEMENT EN ATTENTE vers le stockage cible (moteur → Stock
                    # reconditionné ; pièce → Magasin, putaway étagère).
                    Flow.route_produced_to_storage(order, _produce)
                else:
                    Flow.reassemble_engine(order)
                # v19.0.38.135.0 (spec Augustin) — RANGEMENT moteur fini pour
                # MATCHING / GARANTIE : transfert interne EN ATTENTE Fabrication →
                # Stock moteurs reconditionnés, validé par le MAGASIN (mise en
                # étagère). La livraison commerciale part ensuite de l'emplacement
                # réel du moteur (court-circuit si le magasin n'a pas encore validé).
                # Fab magasin : produce_from_stock l'a déjà mis au stock. ES : chemin
                # propre.
                # v19.0.38.159.0 (Inc 3a drop chariots) — LIBÉRATION du chariot
                # SUPPRIMÉE (plus de chariot ni de pointeur dossier→chariot).
                # v19.0.38.165.0 — un SOUS-OF (culasse) n'est PAS rangé (pas de moteur).
                if (not order.parent_refurbish_order_id
                        and order.workflow_type in ("matching", "garantie")):
                    Flow.route_finished_engine_to_reconditioned(order)
            elif op.operation_type == "sablage":
                # v19.0.38.98.0 — les pièces TOUJOURS REMPLACÉES (joints, visserie,
                # consommables) quittent le WIP au sablage (scrap auto → qté 0) pour
                # que le magasin pioche ensuite les pièces NEUVES. cf help
                # engine.bom.line.always_replace.
                # v19.0.38.159.0 (Inc 3a drop chariots) — envoi du chariot au magasin
                # SUPPRIMÉ (plus de chariot). Les pièces restent owner=client au WIP.
                Flow.scrap_always_replace_parts(op.refurbish_order_id)
                # v19.0.38.190.0 (Inc D — refonte zones) — APRÈS sablage, les pièces
                # (owner client) partent au MAGASIN : transfert Zone Sablage →
                # CHARIOTS (tampon sans putaway, pièces groupées). Matching/garantie/
                # usinage (ES = sablage partiel Inc G ; fab magasin = pas de
                # démontage). Le magasin les ressortira pour fournir la rectif
                # (verrou « Fournir la zone »). Phantom-safe (helper filtre qty>0).
                # v19.0.38.213.0 (B3 — le magasin valide) — le transfert est laissé
                # EN ATTENTE (validate=False) : c'est le MAGASINIER qui le valide
                # d'un clic (carte « Transferts à valider ») = réception physique du
                # chariot au magasin. Le logiciel ne devance plus le geste (avant :
                # auto-validé → le clic magasinier ne déplaçait plus rien). cf
                # [[feedback_logiciel_ne_devance_pas_humain]].
                order = op.refurbish_order_id
                chariots = order.company_id._get_engine_magasin_chariot_location()
                if order.dossier_id and order.dossier_id.type_OF == "USINAGE":
                    # v19.0.38.201.0 (Inc L) — USINAGE : la pièce (lot, owner=client)
                    # part au MAGASIN/CHARIOTS (zone ISOLÉE owner, sans putaway,
                    # transition lot-scopée) ; le magasin la ressortira pour fournir
                    # la rectif (verrou).
                    if chariots:
                        Flow.route_usinage_piece_to_zone(
                            order, chariots, validate=False,
                        )
                elif order.workflow_type in ("matching", "garantie", "es"):
                    # v19.0.38.273.3 (RÈGLE OWNER — Augustin) — la DESTINATION dépend
                    # de l'OWNER, pas du flux :
                    #  - owner = CLIENT (matching/garantie ; ES avant bascule) → zone
                    #    CHARIOTS ISOLÉE (jamais mélangé au stock CHKEN fongible).
                    #  - owner = SOCIÉTÉ CHKEN (ES après switch_es_owner_to_company au
                    #    Go) → racine MAGASIN → rangement étagère par putaway natif
                    #    (cf _engine_build_zone_picking : putaway gaté owner=société).
                    # Le helper route vers `chariots` OU la racine magasin selon ce
                    # même critère owner ; _apply_putaway_strategy ne s'active que pour
                    # le stock société.
                    sablage_zone = op._engine_zone()
                    company_partner = order.company_id.partner_id
                    is_company_stock = (
                        order.owner_id and order.owner_id == company_partner
                    )
                    dest = (order.company_id.engine_location_magasin_id
                            if is_company_stock else chariots)
                    if sablage_zone and dest:
                        Flow.route_owner_quants_between_zones(
                            order, sablage_zone, dest, validate=False,
                        )
            op.write({
                "state": "done",
                "date_finished": fields.Datetime.now(),
            })
            # Promotion : les opérations suivantes dont les prédécesseurs sont
            # désormais tous terminés passent pending→ready (label ↔ gate réelle).
            op.refurbish_order_id.operation_ids._engine_refresh_ready_states()
            # Si toutes les opérations sont done/annulées, l'OF est terminé.
            order = op.refurbish_order_id
            if order.operation_ids and all(
                o.state in ("done", "cancel") for o in order.operation_ids
            ):
                order.state = "done"
                # v19.0.38.165.0 (Inc 3B core) — un SOUS-OF culasse qui se termine
                # ne touche PAS l'état du dossier (le moteur n'est pas livrable :
                # le carrier doit encore faire sa fab finale). Il DÉBLOQUE en
                # revanche la fab carrier : on rafraîchit les états du parent pour
                # que le gate cascade (assembly carrier) ré-évalue (sous-OF done →
                # fab démarrable).
                if order.parent_refurbish_order_id:
                    order.parent_refurbish_order_id.operation_ids\
                        ._engine_refresh_ready_states()
                    # v19.0.38.261.0 — toutes les rectifs sous-OF terminées →
                    # le dossier passe « Préparation fabrication » (le monteur
                    # voit le moteur arriver dans son onglet par défaut).
                    parent = order.parent_refurbish_order_id
                    dossier = parent.dossier_id
                    if (dossier and dossier.state == "rectification"
                            and all(
                                c.state in ("done", "cancel")
                                for c in parent.child_refurbish_order_ids
                            )):
                        dossier.sudo().write({"state": "prep_assemblage"})
                else:
                    # R2 (drop mrp) : OF carrier terminé (moteur réassemblé) → le
                    # dossier passe en 'pret_livrer' pour ouvrir la livraison custom
                    # (remplace le mapping d'état piloté par la MO/WO mrp).
                    dossier = order.dossier_id
                    if dossier and dossier.state not in (
                        "pret_livrer", "livre", "archive", "refuse", "cq_final",
                    ):
                        dossier.sudo().write({"state": "pret_livrer"})
        return True

    def action_cancel_if_empty(self):
        """v19.0.38.1.0 (INC-2) — Annule les opérations rectif OPTIONNELLES sans
        pièce à rectifier (kit vide après dispatch des verdicts). Les opérations
        non-optionnelles (ex. Culasse = pré-assemblage systématique) tournent
        toujours, même vides. Jumeau refurbish de
        mrp.workorder.action_cancel_if_kit_empty (auto-skip par verdict).

        Returns:
            engine.refurbish.operation — les opérations annulées.
        """
        cancelled = self.browse()
        for op in self:
            if op.operation_type != "rectif" or not op.is_optional:
                continue
            if not op.is_kit_empty or op.state in ("done", "cancel"):
                continue
            op.write({"state": "cancel"})
            cancelled |= op
        return cancelled

    # ------------------------------------------------------------------
    # CQ valorisation
    # ------------------------------------------------------------------

    def _engine_open_valorisation_control(self):
        """Compat — ouvre le CQ de valorisation (démontage). Délègue à
        `_engine_open_control` ; conservé pour les appelants historiques."""
        self.ensure_one()
        ctype = self.env.ref(
            "octavize_check_engine.control_type_valorisation",
            raise_if_not_found=False,
        )
        return self._engine_open_control(ctype)

    def _engine_open_control(self, control_type):
        """Inc 2 (v19.0.38.84.0) — Crée (idempotent) la session CQ du
        `control_type` donné, liée à cette opération, et la retourne.

        Le type est résolu en amont par la règle métier FIXE
        engine.control.type._for_operation (mapping étape→contrôle :
        démontage→valorisation, sablage→post-sablage, rectif→rectif
        bloc/culasse/vilebrequin, fabrication→final). Généralise l'ancien
        _engine_open_valorisation_control à TOUTES les étapes (avant : seule la
        décompose ouvrait un CQ).

        Réutilise la mécanique CQ (engine.control.template +
        _create_session_lines_from_template) sans WO : la session est portée par
        engine_refurbish_operation_id.

        No-op (warning) si pas de type, ou si l'OF n'a pas le dossier + lot moteur
        exigés par la contrainte engine.control.session.
        """
        self.ensure_one()
        if self.control_session_id:
            return self.control_session_id
        if not control_type:
            return self.env["engine.control.session"]
        order = self.refurbish_order_id
        dossier = order.dossier_id
        motor_lot = order.lot_id or (dossier.lot_id if dossier else False)
        if not dossier or not motor_lot:
            _logger.warning(
                "[engine.refurbish] CQ %s NON ouvert pour l'OF %s : "
                "engine.control.session exige un dossier + un lot moteur "
                "(contrainte legacy). dossier=%s lot=%s.",
                control_type.code, order.name, dossier.id if dossier else False,
                motor_lot.name if motor_lot else False,
            )
            return self.env["engine.control.session"]

        Template = self.env["engine.control.template"]
        bom = order.bom_id
        # Template le plus spécifique : même BOM moteur, sinon universel.
        template = Template.search([
            ("state", "=", "active"),
            ("is_standard", "=", False),
            ("control_type_id", "=", control_type.id),
            ("bom_id", "=", bom.id if bom else False),
        ], order="id desc", limit=1) or Template.search([
            ("state", "=", "active"),
            ("is_standard", "=", False),
            ("control_type_id", "=", control_type.id),
            ("bom_id", "=", False),
        ], order="id desc", limit=1)
        if not template:
            _logger.warning(
                "[engine.refurbish] Aucun template CQ %s actif (BOM=%s) "
                "— session non créée (OF %s).",
                control_type.code, bom.display_name if bom else "?", order.name,
            )
            return self.env["engine.control.session"]

        motor_model = (
            motor_lot.motor_model_id or motor_lot.product_id
            or order.refurbished_product_id
        )
        motor_serie = motor_model.product_tmpl_id if motor_model else False
        Session = self.env["engine.control.session"]
        # v19.0.38.159.0 (Inc 3a drop chariots) — plus de "package_id" (chariot de
        # l'OF supprimé) sur la session CQ.
        session = Session.create({
            "template_id": template.id,
            "dossier_id": dossier.id,
            "motor_lot_id": motor_lot.id,
            "bom_id": bom.id if bom else False,
            "engine_refurbish_order_id": order.id,
            "engine_refurbish_operation_id": self.id,
            "state": "in_progress",
        })
        try:
            template._create_session_lines_from_template(
                session,
                motor_model=motor_model,
                motor_serie=motor_serie,
                motor_bom=bom,
            )
        except Exception:  # noqa: BLE001
            _logger.exception(
                "[engine.refurbish] Échec création des lignes CQ %s "
                "(session %s, OF %s).", control_type.code, session.id, order.name,
            )
        self.control_session_id = session.id
        return session

    def action_open_control_session(self):
        """Ouvre la session CQ liée (bouton form)."""
        self.ensure_one()
        if not self.control_session_id:
            return False
        return {
            "type": "ir.actions.act_window",
            "name": _("Contrôle qualité"),
            "res_model": "engine.control.session",
            "res_id": self.control_session_id.id,
            "view_mode": "form",
            "target": "current",
        }
