"""Pont planning.slot <-> engine.refurbish.operation.

But : afficher les operations de reconditionnement (decompose / sablage / rectif
/ assemblage) dans la vue Gantt native du module planning Enterprise, groupees
par poste de travail (engine.workcenter) et dossier moteur. Drag & drop natif :
- glisser horizontalement = changer start_datetime / end_datetime (creneau) ;
- glisser verticalement = changer la resource (employe assigne).

v19.0.38.20.0 (2026-06-03) — RECABLAGE post-drop mrp. L'ancien pont
planning.slot <-> mrp.workorder (+ repair.order) est recable sur
engine.refurbish.operation :
- workorder_id -> refurbish_operation_id (engine.refurbish.operation) ;
- bridge repair.order DROPPE (la rectif est une operation type='rectif') ;
- engine_workcenter_id derive DIRECTEMENT de operation.workcenter_id (l'operation
  porte deja son poste engine.workcenter) — plus de resolution par xmlid ;
- le slot porte le creneau PLANIFIE ; operation.date_start reste l'EXECUTION
  (readonly) -> pas de sync date slot->operation (l'ancien sync vers
  wo.date_start n'a plus de cible planifiable).
"""

import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


def _build_planning_slot_name(op):
    """Nom riche pour la cellule Gantt -> '[REF] Client - Modele - Operation'."""
    order = op.refurbish_order_id
    dossier = order.dossier_id if order else False
    parts = []
    if dossier:
        parts.append("[%s]" % dossier.name)
    if dossier and dossier.partner_id:
        parts.append(dossier.partner_id.display_name)
    motor_tmpl = (
        order.refurbished_product_id.product_tmpl_id
        if order and order.refurbished_product_id else False
    )
    if motor_tmpl:
        parts.append("- %s" % motor_tmpl.name)
    if op.name:
        parts.append("• %s" % op.name)
    return " ".join(parts) or op.display_name


class PlanningSlot(models.Model):
    _inherit = "planning.slot"

    # engine_employee_id : Many2one hr.employee (operateurs atelier), affiche
    # dans le popup Gantt a la place du resource_id natif (qui melange employes
    # et ressources materielles). Inverse : pose la resource_id correspondante.
    # Inchange au recablage (aucun lien mrp).
    engine_employee_id = fields.Many2one(
        "hr.employee", string="Operateur",
        compute="_compute_engine_employee_id",
        inverse="_inverse_engine_employee_id",
        store=True, index=True,
    )

    @api.depends("resource_id")
    def _compute_engine_employee_id(self):
        for slot in self:
            if slot.resource_id and slot.resource_id.resource_type == "user":
                emp = self.env["hr.employee"].search(
                    [("resource_id", "=", slot.resource_id.id)], limit=1,
                )
                slot.engine_employee_id = emp or False
            else:
                slot.engine_employee_id = False

    def _inverse_engine_employee_id(self):
        for slot in self:
            if slot.engine_employee_id and slot.engine_employee_id.resource_id:
                slot.resource_id = slot.engine_employee_id.resource_id
            elif not slot.engine_employee_id:
                slot.resource_id = False

    # Isolation stricte multi-company sur conflicting_slot_ids : CHECK ENGINE
    # (company 3) ne doit JAMAIS dependre des slots Flat Experts (company 1).
    # sudo pour executer le compute natif (bypass ACL deny) puis filtre strict
    # par company. Inchange au recablage.
    def _compute_conflicting_slot_ids(self):
        result = super(PlanningSlot, self.sudo())._compute_conflicting_slot_ids()
        for slot_sudo, slot in zip(self.sudo(), self):
            slot_company_id = slot_sudo.company_id.id if slot_sudo.company_id else False
            conflicts = slot_sudo.conflicting_slot_ids.filtered(
                lambda s: (not s.company_id and not slot_company_id)
                or (s.company_id and s.company_id.id == slot_company_id)
            )
            slot.conflicting_slot_ids = conflicts
        return result

    # ---- Pont vers l'operation de reconditionnement (remplace workorder_id) ----
    refurbish_operation_id = fields.Many2one(
        "engine.refurbish.operation",
        string="Operation",
        # v19.0.38.142.0 — CASCADE (ex set null) : supprimer une opération
        # supprime son créneau. En flux normal le hook done/cancel retire déjà
        # le slot (write engine.refurbish.operation), mais une SUPPRESSION d'OF/
        # opération (wipe de test, re-seed) contournait ce hook et laissait des
        # slots orphelins qui s'accumulaient sans nettoyage (19 résidus constatés
        # 2026-06-08). Le cascade ferme cette fuite à la source. Les slots créés
        # À LA MAIN depuis le dossier (refurbish_operation_id vide, en attente
        # d'op) ne sont pas concernés (pas de lien FK).
        ondelete="cascade", index=True,
        help="Operation de reconditionnement reliee a ce creneau planifie. "
             "Slot cree automatiquement a la creation de l'operation.",
    )
    refurbish_order_id = fields.Many2one(
        related="refurbish_operation_id.refurbish_order_id",
        string="OF reconditionnement", store=True,
    )
    operation_workcenter_id = fields.Many2one(
        related="refurbish_operation_id.workcenter_id",
        string="Poste (operation)", store=True,
    )
    operation_state = fields.Selection(
        related="refurbish_operation_id.state",
        string="Etat operation", store=True,
    )

    # Champs visibles sur les cartes Gantt (dossier / client / modele) +
    # groupage. Compute (pas related store) pour tolerer les operations
    # orphelines (ondelete=set null) sans crash a l'upgrade.
    engine_dossier_id = fields.Many2one(
        "engine.dossier", string="Dossier moteur",
        compute="_compute_engine_dossier_info", store=True,
        readonly=False, index=True,
    )
    # Etape atelier representee par ce slot : permet de creer des slots depuis
    # engine.dossier (sans operation encore) et de les lier a l'operation quand
    # elle est creee plus tard.
    engine_dossier_step = fields.Selection(
        [
            ("valorisation", "Valorisation"),
            ("sablage", "Sablage"),
            ("rectif_bloc", "Rectif Bloc"),
            ("rectif_culasse", "Rectif Culasse"),
            ("rectif_vilo", "Rectif Vilo"),
            ("fabrication", "Fabrication"),
            ("cq_final", "CQ Final"),
            ("livraison", "Livraison"),
        ],
        string="Etape dossier", index=True,
    )
    # Poste de travail du slot : groupage du Gantt par atelier. Derive
    # directement de operation.workcenter_id (engine.workcenter), fallback
    # step->code pour les slots orphelins (sans operation).
    engine_workcenter_id = fields.Many2one(
        "engine.workcenter", string="Atelier",
        compute="_compute_engine_workcenter_id", store=True, index=True,
    )

    # Flag "slot du dossier en cours" pour highlight CSS du Gantt embarque de la
    # page "Planifier le dossier". Lit focus_dossier_id depuis le context.
    engine_is_focus_dossier = fields.Boolean(
        string="Slot dossier focalise",
        compute="_compute_engine_is_focus_dossier",
        search="_search_engine_is_focus_dossier",
    )

    @api.depends("engine_dossier_id")
    @api.depends_context("focus_dossier_id")
    def _compute_engine_is_focus_dossier(self):
        focus = self.env.context.get("focus_dossier_id")
        focus_id = int(focus) if focus else False
        for slot in self:
            slot.engine_is_focus_dossier = bool(
                focus_id and slot.engine_dossier_id
                and slot.engine_dossier_id.id == focus_id
            )

    def _search_engine_is_focus_dossier(self, operator, value):
        focus = self.env.context.get("focus_dossier_id")
        if not focus:
            return [("id", "=", 0)] if value else []
        if (operator == "=" and value) or (operator == "!=" and not value):
            return [("engine_dossier_id", "=", int(focus))]
        return [("engine_dossier_id", "!=", int(focus))]

    # Map etape dossier -> code engine.workcenter (fallback slots orphelins).
    _STEP_TO_WC_CODE = {
        "valorisation": "DEM",
        "sablage": "SABL",
        "rectif_bloc": "RECT",
        "rectif_culasse": "RECT",
        "rectif_vilo": "RECT",
        "fabrication": "ASSY",
        "cq_final": "ASSY",
        "livraison": False,
    }

    @api.depends("refurbish_operation_id", "refurbish_operation_id.workcenter_id",
                 "engine_dossier_step")
    def _compute_engine_workcenter_id(self):
        Wc = self.env["engine.workcenter"]
        code_cache = {}

        def _by_code(code):
            if not code:
                return Wc.browse()
            if code not in code_cache:
                code_cache[code] = Wc.search([("code", "=", code)], limit=1)
            return code_cache[code]

        for slot in self:
            op = slot.refurbish_operation_id.exists() if slot.refurbish_operation_id else False
            if op and op.workcenter_id:
                slot.engine_workcenter_id = op.workcenter_id
            elif slot.engine_dossier_step:
                wc = _by_code(self._STEP_TO_WC_CODE.get(slot.engine_dossier_step))
                slot.engine_workcenter_id = wc.id if wc else False
            else:
                slot.engine_workcenter_id = False

    engine_dossier_name = fields.Char(
        string="Ref. dossier", compute="_compute_engine_dossier_info", store=True)
    engine_partner_id = fields.Many2one(
        "res.partner", string="Client", compute="_compute_engine_dossier_info",
        store=True, index=True)
    engine_partner_name = fields.Char(
        string="Nom client", compute="_compute_engine_dossier_info", store=True)
    engine_motor_template_id = fields.Many2one(
        "product.template", string="Modele moteur",
        compute="_compute_engine_dossier_info", store=True, index=True)
    engine_motor_name = fields.Char(
        string="Nom modele", compute="_compute_engine_dossier_info", store=True)

    # depends limite a refurbish_operation_id (pas la cascade dossier/partner)
    # pour ne pas invalider TOUS les slots a chaque write operation/dossier.
    # Trade-off assume : si on renomme un dossier, le cache du slot reste
    # peri me (le popover affiche le name au moment de la creation du slot).
    @api.depends("refurbish_operation_id")
    def _compute_engine_dossier_info(self):
        for slot in self:
            op = slot.refurbish_operation_id.exists() if slot.refurbish_operation_id else False
            if op:
                order = op.refurbish_order_id
                dossier = order.dossier_id if order else False
                partner = dossier.partner_id if dossier else False
                tmpl = (order.refurbished_product_id.product_tmpl_id
                        if order and order.refurbished_product_id else False)
                slot.engine_dossier_id = dossier or False
                slot.engine_dossier_name = dossier.name if dossier else False
                slot.engine_partner_id = partner or False
                slot.engine_partner_name = partner.display_name if partner else False
                slot.engine_motor_template_id = tmpl or False
                slot.engine_motor_name = tmpl.name if tmpl else False
            else:
                # Slot sans operation : derive depuis engine_dossier_id (pose
                # manuellement depuis le dossier).
                d = slot.engine_dossier_id
                slot.engine_dossier_name = d.name if d else False
                slot.engine_partner_id = d.partner_id.id if d and d.partner_id else False
                slot.engine_partner_name = d.partner_id.display_name if d and d.partner_id else False
                slot.engine_motor_template_id = d.motor_model_id.id if d and d.motor_model_id else False
                slot.engine_motor_name = d.motor_model_id.name if d and d.motor_model_id else False


class EngineRefurbishOperationPlanning(models.Model):
    _inherit = "engine.refurbish.operation"

    planning_slot_ids = fields.One2many(
        "planning.slot", "refurbish_operation_id", string="Creneaux planning",
    )
    planning_slot_id = fields.Many2one(
        "planning.slot", compute="_compute_planning_slot_id", store=True,
        string="Creneau planning principal",
    )

    @api.depends("planning_slot_ids")
    def _compute_planning_slot_id(self):
        for op in self:
            op.planning_slot_id = op.planning_slot_ids[:1]

    _TYPE_TO_STEP = {
        "decompose": "valorisation",
        "sablage": "sablage",
        "assembly": "fabrication",
    }
    _RECTIF_SUBASSEMBLY_TO_STEP = {
        "bloc": "rectif_bloc",
        "culasse": "rectif_culasse",
        "vilebrequin": "rectif_vilo",
    }

    def _infer_engine_dossier_step(self):
        """Etape dossier deduite du type d'operation (decompose/sablage/rectif/
        assembly) — directement, sans parser le nom (l'operation_type est fiable)."""
        self.ensure_one()
        if self.operation_type == "rectif":
            return self._RECTIF_SUBASSEMBLY_TO_STEP.get(self.subassembly, "rectif_bloc")
        return self._TYPE_TO_STEP.get(self.operation_type, False)

    def _ensure_planning_slot(self):
        """Cree (idempotent) le creneau planning d'une operation planifiable.

        Si un slot ORPHELIN matche le dossier + l'etape (cree en amont depuis le
        dossier avant l'operation), on le LIE a l'operation au lieu d'en creer
        un nouveau (preserve start/end/resource deja saisis par le dir prod).
        """
        from datetime import datetime, time, timedelta as _td
        Slot = self.env["planning.slot"].sudo()
        now = fields.Datetime.now()
        default_start = datetime.combine(now.date(), time(9, 0))
        for op in self:
            if op.planning_slot_id:
                continue
            if op.state in ("cancel", "done"):
                continue
            order = op.refurbish_order_id
            dossier = order.dossier_id if order else False
            step_key = op._infer_engine_dossier_step()
            orphan = False
            if dossier and step_key:
                orphan = Slot.search([
                    ("engine_dossier_id", "=", dossier.id),
                    ("engine_dossier_step", "=", step_key),
                    ("refurbish_operation_id", "=", False),
                ], limit=1)
            if orphan:
                orphan.with_context(_skip_planning_sync=True).write({
                    "refurbish_operation_id": op.id,
                    "name": _build_planning_slot_name(op),
                })
                continue
            start = op.date_start or default_start
            end = start + _td(hours=1)
            Slot.create({
                "refurbish_operation_id": op.id,
                "engine_dossier_id": dossier.id if dossier else False,
                "engine_dossier_step": step_key or False,
                "name": _build_planning_slot_name(op),
                "start_datetime": start,
                "end_datetime": end,
                "company_id": op.company_id.id,
            })

    @api.model_create_multi
    def create(self, vals_list):
        operations = super().create(vals_list)
        operations._ensure_planning_slot()
        return operations

    def write(self, vals):
        res = super().write(vals)
        if self.env.context.get("_skip_planning_sync"):
            return res
        # Operation devenue planifiable (ready) sans creneau -> on en cree un.
        if vals.get("state") == "ready":
            self._ensure_planning_slot()
        # Operation terminee/annulee -> on retire le creneau du planning.
        if vals.get("state") in ("cancel", "done"):
            for op in self:
                if op.planning_slot_id:
                    op.planning_slot_id.with_context(_skip_planning_sync=True).unlink()
        return res
