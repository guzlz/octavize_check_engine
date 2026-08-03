# -*- coding: utf-8 -*-
"""v19.0.36.9.0 (2026-05-29) — Sprint 5 : costing analytique par dossier (A7/§3.8).

Aligné natif Odoo 19 (pas de couche custom engine.cost.line). Chaque
engine.dossier porte un `account.analytic.account` dédié, créé automatiquement
à la création du dossier. Les sale.order.line / purchase.order.line / WO du
dossier poseront `analytic_distribution = {analytic_account_id: 100}` (étapes
suivantes), permettant l'agrégation coût par dossier via les account.analytic.line
natives.

Additif pur (nouveau champ + hook create léger ; aucune logique existante
modifiée). Si aucun plan analytique n'est disponible, la création est skippée
sans erreur (le champ reste vide, à compléter par l'admin).
"""
import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class EngineDossierCosting(models.Model):
    _inherit = "engine.dossier"

    analytic_account_id = fields.Many2one(
        "account.analytic.account",
        string="Compte analytique (dossier)",
        copy=False,
        index="btree_not_null",
        help="Compte analytique dédié, créé automatiquement, où s'agrègent "
             "tous les coûts et ventes du dossier pour le suivi de rentabilité.",
    )

    def _engine_ensure_analytic_account(self):
        """Crée (si absent) le compte analytique du dossier. Idempotent.

        v19.0.38.162.0 (Inc 6b) — sudo() : le compte analytique est un artefact
        de costing INTERNE. La création tourne dans le hook create du dossier,
        donc sous l'utilisateur courant (souvent un opérateur SANS le groupe
        « Comptabilité analytique ») → AccessError sur account.analytic.plan qui
        privait le dossier de son compte (et donc tout le costing). On lit le
        plan et on crée le compte en sudo (même logique que _run_refurbish).
        """
        AA = self.env["account.analytic.account"].sudo()
        Plan = self.env["account.analytic.plan"].sudo()
        for dossier in self:
            if dossier.analytic_account_id:
                continue
            company = dossier.company_id or self.env.company
            # v19.0.37.0.12 — account.analytic.plan n'a PAS de champ company_id
            # en Odoo 19 (les plans sont company-agnostiques ; le scoping company
            # est porté par account.analytic.account.company_id). L'ancien domaine
            # ('company_id', '=', ...) levait ValueError « Invalid field
            # account.analytic.plan.company_id » → bloquait toute mark_done qui
            # déclenche le costing (dont la build-MO kit). On prend le 1er plan
            # racine (sans parent) ; fallback 1er plan.
            plan = Plan.search([("parent_id", "=", False)], limit=1) \
                or Plan.search([], limit=1)
            if not plan:
                _logger.info(
                    "[costing] aucun plan analytique pour company %s — "
                    "compte dossier %s non créé.", company.name, dossier.id,
                )
                continue
            dossier.analytic_account_id = AA.create({
                "name": "[%s] %s" % (
                    dossier.ref or dossier.id,
                    dossier.partner_id.name or "",
                ),
                "plan_id": plan.id,
                "partner_id": dossier.partner_id.id if dossier.partner_id else False,
                "company_id": company.id,
            }).id

    @api.model_create_multi
    def create(self, vals_list):
        dossiers = super().create(vals_list)
        try:
            dossiers._engine_ensure_analytic_account()
        except Exception:  # noqa: BLE001
            _logger.exception(
                "[costing] échec création compte analytique au create dossier",
            )
        return dossiers

    def action_open_analytic_account(self):
        """Smart button : ouvre les lignes analytiques du dossier."""
        self.ensure_one()
        self._engine_ensure_analytic_account()
        return {
            "type": "ir.actions.act_window",
            "name": "Coûts analytiques",
            "res_model": "account.analytic.line",
            "view_mode": "list,form",
            "domain": [("account_id", "=", self.analytic_account_id.id)],
            "context": {"default_account_id": self.analytic_account_id.id},
        }


class SaleOrderLineAnalytic(models.Model):
    _inherit = "sale.order.line"

    def _compute_analytic_distribution(self):
        """v19.0.36.9.3 (Sprint 5) — injecte le compte analytique du dossier.

        Extension additive : on laisse d'abord le natif calculer la
        distribution (règles analytic.distribution.model), puis si la ligne
        appartient à un devis lié à un engine.dossier qui a un compte
        analytique ET qu'aucune distribution n'a été posée, on injecte
        {analytic_account_id: 100}. Ainsi le coût/CA de la ligne s'agrège
        au dossier pour le reporting rentabilité, sans écraser une règle
        analytique native explicite.
        """
        super()._compute_analytic_distribution()
        for line in self:
            order = line.order_id
            dossier = order.dossier_id if order else False
            account = dossier.analytic_account_id if dossier else False
            if account and not line.analytic_distribution:
                line.analytic_distribution = {str(account.id): 100.0}


class PurchaseOrderLineAnalytic(models.Model):
    _inherit = "purchase.order.line"

    def _compute_analytic_distribution(self):
        """v19.0.36.9.4 (Sprint 5) — miroir achat de l'injection analytique
        dossier (cf SaleOrderLineAnalytic). Les achats spécifiques au dossier
        (pièces neuves) s'agrègent au compte analytique du dossier pour le
        coût réel par moteur. N'écrase jamais une distribution native posée.
        v19.0.38.96.0 — purchase.order porte `dossier_id` (et NON engine_dossier_id,
        qui n'existe que sur account.move) → l'ancien nom levait AttributeError au
        recompute (RPC_ERROR sur engine.dossier)."""
        super()._compute_analytic_distribution()
        for line in self:
            order = line.order_id
            dossier = order.dossier_id if order else False
            account = dossier.analytic_account_id if dossier else False
            if account and not line.analytic_distribution:
                line.analytic_distribution = {str(account.id): 100.0}
