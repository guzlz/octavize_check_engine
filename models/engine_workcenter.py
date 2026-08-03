# Part of Octavize CHECK ENGINE.
"""v19.0.38.1.0 (INC-2 refonte) — Poste de travail atelier `engine.workcenter`.

Modèle PROPRIÉTAIRE qui reproduit fidèlement les capacités utiles de
`mrp.workcenter` (cf directive Augustin : « fonctionner exactement comme celui de
mrp ; reprendre tout ce qui est intéressant »), pour que `mrp` soit dégagé à 100%
en fin de refonte (cf [[feedback_refonte_zero_mrp_build_own]]).

Reprend de mrp.workcenter :
  - `resource.mixin` (module `resource`, PAS mrp) → calendrier de travail
    (resource_calendar_id), efficience (time_efficiency), fuseau, et tout le
    moteur de disponibilité/scheduling natif.
  - **Costing double** : coût horaire MACHINE (`costs_hour`) ET coût horaire
    EMPLOYÉ (`employee_costs_hour`, comme mrp_workorder enterprise) + `cost_mode`
    (machine / employé / les deux) pour le « ou » demandé.
  - Temps de setup/cleanup, capacité (par produit), suivi du temps
    (engine.workcenter.productivity), OEE / temps bloqué / performance, tags.

Les opérations de reconditionnement (engine.refurbish.operation) référencent un
poste via `workcenter_id`. Aucune dépendance mrp.
"""
from collections import defaultdict
from datetime import datetime
from random import randint

from dateutil import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.float_utils import float_round


class EngineWorkcenter(models.Model):
    _name = "engine.workcenter"
    _description = "Poste de travail atelier (reconditionnement)"
    _order = "sequence, id"
    _inherit = ["mail.thread", "resource.mixin"]
    _check_company_auto = True

    # ── Resource (calendrier / efficience / actif) ──
    name = fields.Char(
        "Poste de travail", related="resource_id.name", store=True,
        readonly=False,
    )
    time_efficiency = fields.Float(
        "Efficience", related="resource_id.time_efficiency", default=100,
        store=True, readonly=False,
        help="Rendement du poste : 100 % = nominal. Ajuste la durée prévue des opérations.",
    )
    active = fields.Boolean(
        "Actif", related="resource_id.active", default=True, store=True,
        readonly=False,
    )
    resource_calendar_id = fields.Many2one(check_company=True)

    # ── Identité / présentation ──
    code = fields.Char("Code", copy=False, index=True)
    note = fields.Html("Description")
    sequence = fields.Integer("Séquence", default=10, required=True)
    color = fields.Integer("Couleur")
    tag_ids = fields.Many2many("engine.workcenter.tag", string="Étiquettes")
    # v19.0.38.161.0 (Inc 2c) — `location_id` avait été SUPPRIMÉ (poste = RESSOURCE).
    # v19.0.38.187.0 (Inc A — refonte zones) — RE-AJOUTÉ : le couplage poste↔zone
    # redevient la SOURCE DE VÉRITÉ du cloisonnement par étape. Une opération qui
    # pointe ce poste réserve et dépose ses pièces depuis CETTE zone (child_of),
    # via engine.refurbish.operation._engine_zone(). Le poste reste une ressource
    # (coût/calendrier/planning) ET porte sa zone de stock. 1 type d'étape = 1
    # poste = 1 emplacement (directive Augustin). Self-provisionné au create selon
    # operation_type (_engine_default_zone_location) + backfill migration 38.187.
    location_id = fields.Many2one(
        "stock.location",
        string="Zone de stock du poste",
        domain="[('usage', '=', 'internal')]",
        ondelete="restrict",
        check_company=True,
        help="Emplacement interne où ce poste réserve et dépose ses pièces. Une "
             "opération qui pointe ce poste consomme/produit depuis cette zone : "
             "zone vide pour le propriétaire concerné = opération non démarrable "
             "(le magasin doit fournir). 1 type d'étape = 1 poste = 1 emplacement.",
    )
    # v19.0.38.92.0 — Type d'étape réalisé par CE poste (1 type d'étape = 1 poste
    # = 1 emplacement, demande Augustin). La correspondance type↔poste vit ICI
    # (donnée éditable par l'admin), pas en dur : les opérations d'une nomenclature
    # ne choisissent qu'un poste, leur type d'étape en découle. Si l'atelier évolue
    # (un poste change de rôle), on l'édite ici sans toucher aux nomenclatures.
    operation_type = fields.Selection(
        selection=[
            ("decompose", "Diagnostique"),
            ("sablage", "Sablage"),
            ("rectif", "Rectification"),
            ("assembly", "Fabrication"),
        ],
        string="Type d'étape",
        help="Étape du routing reconditionnement réalisée sur ce poste. Les "
             "opérations qui pointent ce poste héritent automatiquement de ce "
             "type d'étape (1 type = 1 poste = 1 emplacement).",
    )
    require_magasin_validation = fields.Boolean(
        "Validation magasin à l'arrivée", default=False,
        help="Si coché, le transfert d'approvisionnement vers cette zone reste « À valider » et attend la confirmation du magasinier (au lieu d'être validé automatiquement).",
    )

    # ── Flux desservis par ce poste (routing par flux, paramétrable) ──
    # v19.0.38.138.0 — réintroduit le conditionnement du routing PAR FLUX (retiré
    # en v38.92 « 1 routing pour tous »), mais porté par le POSTE et non plus par
    # chaque opération de BOM (« 1 type = 1 poste = 1 flux-applicabilité »). Un OF
    # n'instancie une opération que si son poste dessert le flux de l'OF (cf
    # engine.refurbish.order._engine_ensure_operations). Avantage : toute nouvelle
    # BOM qui réutilise ces postes hérite AUTOMATIQUEMENT du bon routing — zéro
    # paramétrage par BOM, reproductible. Défauts posés à la création du poste
    # selon le type d'étape (_engine_default_flow_flags), éditables ici ensuite.
    # Ex. attendu : ES = démontage + sablage uniquement (la rectif/fab est reprise
    # par la fabrication magasin, déconnectée du dossier ES — spec §3 / §3.bis).
    serves_matching = fields.Boolean("Sert au Matching", default=True)
    serves_es = fields.Boolean("Sert à l'Échange standard", default=True)
    serves_garantie = fields.Boolean("Sert à la Garantie", default=True)
    serves_usinage = fields.Boolean("Sert à l'Usinage", default=True)
    serves_magasin_batch = fields.Boolean(
        "Sert à la Fabrication magasin", default=True,
    )

    def _serves_workflow(self, workflow_type):
        """True si ce poste dessert le flux donné (workflow_type de l'OF).

        Flux inconnu ou absent → True (filet : on n'écarte jamais une opération
        par erreur si le flux n'est pas reconnu)."""
        self.ensure_one()
        field = "serves_%s" % (workflow_type or "")
        if field in self._fields:
            return bool(self[field])
        return True

    @api.model
    def _engine_default_flow_flags(self, operation_type):
        """Défauts « flux desservis » dérivés du type d'étape (routing standard).

        Pré-configure un poste à sa création + sert au backfill migration ;
        l'admin peut surcharger ensuite dans l'UI du poste.
          - decompose : tous SAUF fab magasin (pas de moteur client à démonter,
            le chariot est rempli depuis le stock).
          - rectif / assembly : tous SAUF ES (le dossier ES s'arrête au sablage ;
            la rectif + la refab sont reprises par la fab magasin déconnectée).
          - sablage (et tout autre) : tous les flux.
        """
        flags = {
            "serves_matching": True, "serves_es": True,
            "serves_garantie": True, "serves_usinage": True,
            "serves_magasin_batch": True,
        }
        if operation_type == "decompose":
            flags["serves_magasin_batch"] = False
        elif operation_type in ("rectif", "assembly"):
            flags["serves_es"] = False
        return flags

    # ── Zone de stock (Inc A — refonte zones) ──
    # v19.0.38.187.0 — Découverte staging : les zones « granulaires » avaient été
    # REPLIÉES+ARCHIVÉES sur un Atelier unique (loc 173) à l'ère WIP-unique (cf
    # CLAUDE.md §4) ; les 4 champs zone de res.company pointent TOUS sur 173. La
    # refonte recrée des zones DISTINCTES, mais comme ENFANTS de l'Atelier (pour
    # garder child_of(Atelier) cohérent + ne pas re-pointer les 4 champs société
    # lus par 13 fichiers). Le cloisonnement vit sur le POSTE (location_id), pas
    # sur les champs société (laissés = Atelier).
    _ENGINE_ZONE_NAME_BY_TYPE = {
        "decompose": "Zone Valorisation",
        "sablage": "Zone Sablage",
        "rectif": "Zone Rectification",
        "assembly": "Zone Fabrication",
    }

    def _engine_default_zone_location(self):
        """Inc A — zone de stock distincte du poste, dérivée de operation_type.

        Get-or-create idempotent d'un emplacement interne ENFANT de l'Atelier
        (company._get_engine_atelier_location), nommé selon le type d'étape
        (_ENGINE_ZONE_NAME_BY_TYPE). Pose self.location_id si VIDE et renvoie la
        zone. N'écrase JAMAIS une zone déjà choisie. Appelé au create du poste
        (res.company._get_engine_workcenter) + en fallback par
        engine.refurbish.operation._engine_zone() + au backfill migration 38.187.
        """
        self.ensure_one()
        company = self.company_id or self.env.company
        name = self._ENGINE_ZONE_NAME_BY_TYPE.get(self.operation_type)
        if not name:
            return self.location_id
        atelier = (
            company._get_engine_atelier_location()
            if hasattr(company, "_get_engine_atelier_location") else False
        )
        if not atelier:
            return self.location_id
        Location = self.env["stock.location"]
        zone = Location.search([
            ("company_id", "=", company.id),
            ("location_id", "=", atelier.id),
            ("usage", "=", "internal"),
            ("name", "=", name),
        ], limit=1)
        if not zone:
            zone = Location.sudo().create({
                "name": name,
                "usage": "internal",
                "location_id": atelier.id,
                "company_id": company.id,
                "active": True,
            })
        if zone and not self.location_id:
            self.location_id = zone.id
        return self.location_id or zone

    # ── Costing (machine + employé) ──
    currency_id = fields.Many2one(
        "res.currency", related="company_id.currency_id", readonly=True,
    )
    cost_mode = fields.Selection(
        selection=[
            ("machine", "Tarif horaire machine"),
            ("employee", "Tarif horaire employé"),
            ("both", "Machine + employé"),
        ],
        string="Mode de coût",
        default="machine",
        required=True,
        help="Choisit la base du coût horaire du poste : machine seule, employé seul, ou les deux additionnés.",
    )
    costs_hour = fields.Monetary(
        "Coût horaire machine", default=0.0, tracking=True,
        help="Coût horaire fixe du poste (machine / occupation).",
    )
    employee_costs_hour = fields.Monetary(
        "Coût horaire employé", default=0.0, tracking=True,
        help="Coût horaire d'un employé travaillant sur ce poste. Utilisé quand le mode de coût inclut l'employé.",
    )
    employee_ids = fields.Many2many(
        "hr.employee", string="Employés autorisés",
        help="Employés pouvant travailler sur ce poste (suivi du temps / coût).",
    )

    # ── Temps de réglage / capacité ──
    time_start = fields.Float("Temps de réglage", help="Minutes de setup.")
    time_stop = fields.Float("Temps de nettoyage", help="Minutes de cleanup.")
    default_capacity = fields.Float(
        "Capacité par défaut", default=1.0,
        help="Nombre de pièces traitées en parallèle par défaut.",
    )
    capacity_ids = fields.One2many(
        "engine.workcenter.capacity", "workcenter_id",
        string="Capacités par produit", copy=True,
    )

    # ── Suivi du temps / OEE ──
    time_ids = fields.One2many(
        "engine.workcenter.productivity", "workcenter_id", "Relevés de temps",
    )
    working_state = fields.Selection(
        selection=[
            ("normal", "Disponible"),
            ("blocked", "Bloqué"),
            ("done", "En cours"),
        ],
        string="État du poste", compute="_compute_working_state", store=True,
    )
    blocked_time = fields.Float(
        "Temps bloqué", compute="_compute_oee_times", digits=(16, 2),
        help="Heures bloquées sur le dernier mois.",
    )
    productive_time = fields.Float(
        "Temps productif", compute="_compute_oee_times", digits=(16, 2),
        help="Heures productives sur le dernier mois.",
    )
    oee = fields.Float(compute="_compute_oee_times", help="OEE sur le dernier mois.")
    oee_target = fields.Float("Cible OEE", default=90.0)

    # ── Opérations ──
    operation_ids = fields.One2many(
        "engine.refurbish.operation", "workcenter_id", "Opérations",
    )
    operation_count = fields.Integer(
        compute="_compute_operation_count", string="Opérations",
    )

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------

    def _compute_operation_count(self):
        Operation = self.env["engine.refurbish.operation"]
        if not self.ids:
            for wc in self:
                wc.operation_count = 0
            return
        data = Operation._read_group(
            [("workcenter_id", "in", self.ids)],
            groupby=["workcenter_id"], aggregates=["__count"],
        )
        counts = {wc.id: cnt for wc, cnt in data}
        for wc in self:
            wc.operation_count = counts.get(wc.id, 0)

    @api.depends("time_ids", "time_ids.date_end", "time_ids.is_blocking")
    def _compute_working_state(self):
        open_by_wc = {}
        for log in self.env["engine.workcenter.productivity"].search([
            ("workcenter_id", "in", self.ids), ("date_end", "=", False),
        ]):
            open_by_wc.setdefault(log.workcenter_id._origin, log)
        for wc in self:
            log = open_by_wc.get(wc._origin)
            if not log:
                wc.working_state = "normal"
            elif log.is_blocking:
                wc.working_state = "blocked"
            else:
                wc.working_state = "done"

    def _compute_oee_times(self):
        Prod = self.env["engine.workcenter.productivity"]
        since = fields.Datetime.to_string(
            datetime.now() - relativedelta.relativedelta(months=1)
        )
        if not self.ids:
            for wc in self:
                wc.blocked_time = wc.productive_time = wc.oee = 0.0
            return
        data = Prod._read_group(
            [("date_start", ">=", since), ("workcenter_id", "in", self.ids),
             ("date_end", "!=", False)],
            groupby=["workcenter_id", "is_blocking"], aggregates=["duration:sum"],
        )
        agg = defaultdict(lambda: {"prod": 0.0, "block": 0.0})
        for wc, is_blocking, duration in data:
            agg[wc.id]["block" if is_blocking else "prod"] += duration or 0.0
        for wc in self:
            prod_min = agg[wc.id]["prod"]
            block_min = agg[wc.id]["block"]
            wc.productive_time = prod_min / 60.0
            wc.blocked_time = block_min / 60.0
            total = prod_min + block_min
            wc.oee = float_round(
                prod_min * 100.0 / total, precision_digits=2,
            ) if total else 0.0

    # ------------------------------------------------------------------
    # Création (resource.resource matériel comme mrp) + costing
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        # Poste = ressource 'material' (comme mrp.workcenter), pas 'human'.
        return super(
            EngineWorkcenter,
            self.with_context(default_resource_type="material"),
        ).create(vals_list)

    def write(self, vals):
        if "company_id" in vals:
            self.resource_id.company_id = vals["company_id"]
        return super().write(vals)

    def _get_hourly_cost(self):
        """Coût horaire effectif du poste selon `cost_mode`.

        Returns:
            float — coût horaire (machine, employé, ou somme).
        """
        self.ensure_one()
        if self.cost_mode == "employee":
            return self.employee_costs_hour
        if self.cost_mode == "both":
            return self.costs_hour + self.employee_costs_hour
        return self.costs_hour

    def _get_capacity(self, product, default_capacity=None):
        """Capacité parallèle pour un produit (capacity_ids puis défaut)."""
        self.ensure_one()
        default = self.default_capacity if default_capacity is None else default_capacity
        cap = self.capacity_ids.filtered(lambda c: c.product_id == product)[:1]
        if cap and cap.capacity:
            return cap.capacity
        return default or 1.0

    def unblock(self):
        self.ensure_one()
        if self.working_state != "blocked":
            raise UserError(_("Ce poste n'est pas bloqué."))
        self.env["engine.workcenter.productivity"].search([
            ("workcenter_id", "=", self.id), ("date_end", "=", False),
        ]).write({"date_end": fields.Datetime.now()})
        return True

    def action_view_operations(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.display_name,
            "res_model": "engine.refurbish.operation",
            "view_mode": "list,form",
            "domain": [("workcenter_id", "=", self.id)],
            "context": {"create": False},
        }


class EngineWorkcenterTag(models.Model):
    _name = "engine.workcenter.tag"
    _description = "Étiquette de poste de travail"
    _order = "name"

    def _get_default_color(self):
        return randint(1, 11)

    name = fields.Char("Nom", required=True)
    color = fields.Integer("Couleur", default=_get_default_color)

    _tag_name_unique = models.Constraint(
        "unique(name)", "Le nom de l'étiquette doit être unique.",
    )


class EngineWorkcenterProductivity(models.Model):
    _name = "engine.workcenter.productivity"
    _description = "Relevé de temps poste de travail"
    _order = "id desc"
    _check_company_auto = True

    workcenter_id = fields.Many2one(
        "engine.workcenter", "Poste de travail", required=True,
        check_company=True, index=True, ondelete="cascade",
    )
    operation_id = fields.Many2one(
        "engine.refurbish.operation", "Opération", index=True,
        check_company=True, ondelete="cascade",
    )
    company_id = fields.Many2one(
        "res.company", required=True, index=True,
        default=lambda self: self.env.company,
    )
    employee_id = fields.Many2one("hr.employee", "Employé")
    user_id = fields.Many2one(
        "res.users", "Utilisateur", default=lambda self: self.env.uid,
    )
    is_blocking = fields.Boolean(
        "Temps d'arrêt", default=False,
        help="Coché = temps bloqué (panne / attente), décompté hors productif "
             "dans l'OEE. Décoché = temps productif.",
    )
    description = fields.Text("Description")
    date_start = fields.Datetime(
        "Début", default=fields.Datetime.now, required=True,
    )
    date_end = fields.Datetime("Fin")
    duration = fields.Float(
        "Durée (min)", compute="_compute_duration", store=True,
    )
    cost = fields.Monetary(
        "Coût", compute="_compute_cost", store=True,
        help="Durée × coût horaire effectif du poste (selon son mode de coût).",
    )
    currency_id = fields.Many2one(
        related="workcenter_id.currency_id", readonly=True,
    )

    @api.depends("date_start", "date_end")
    def _compute_duration(self):
        for log in self:
            if log.date_start and log.date_end:
                delta = log.date_end - log.date_start
                log.duration = round(delta.total_seconds() / 60.0, 2)
            else:
                log.duration = 0.0

    @api.depends("duration", "workcenter_id.cost_mode",
                 "workcenter_id.costs_hour", "workcenter_id.employee_costs_hour")
    def _compute_cost(self):
        for log in self:
            rate = log.workcenter_id._get_hourly_cost() if log.workcenter_id else 0.0
            log.cost = (log.duration / 60.0) * rate


class EngineWorkcenterCapacity(models.Model):
    _name = "engine.workcenter.capacity"
    _description = "Capacité poste de travail par produit"

    workcenter_id = fields.Many2one(
        "engine.workcenter", "Poste de travail", required=True, index=True,
        ondelete="cascade",
    )
    product_id = fields.Many2one("product.product", "Produit", required=True)
    capacity = fields.Float(
        "Capacité", default=1.0,
        help="Nombre de pièces traitées en parallèle pour ce produit.",
    )
    time_start = fields.Float("Temps de réglage (min)")
    time_stop = fields.Float("Temps de nettoyage (min)")

    _positive_capacity = models.Constraint(
        "CHECK(capacity >= 0)", "La capacité doit être positive ou nulle.",
    )
    _workcenter_product_unique = models.UniqueIndex(
        "(workcenter_id, product_id)",
        "Une seule capacité par produit et par poste.",
    )
