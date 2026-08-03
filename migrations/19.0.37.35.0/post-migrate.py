# -*- coding: utf-8 -*-
"""v19.0.37.35.0 (go-live, costing interne) — analytic_distribution sur les postes.

Coût interne par opérations (stats direction) : le natif mrp_account génère une
account.analytic.line par WO (durée × coût horaire du poste) UNIQUEMENT si le
workcenter porte un analytic_distribution. Les 6 postes CHKEN avaient costs_hour
renseigné mais analytic_distribution vide → aucune ligne analytique générée.

On crée un compte analytique GÉNÉRIQUE « Opérations atelier » (pas par dossier :
un poste est partagé entre dossiers) et on le pose sur les postes engine. Les
stats direction se lisent ensuite en read_group sur account.analytic.line.

Défensif : toute erreur de création analytique est loggée sans bloquer l'upgrade
(le costing est une donnée de pilotage, pas un bloquant go-live).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    WC = env["mrp.workcenter"]
    if "analytic_distribution" not in WC._fields:
        _logger.info("[37.35.0] mrp.workcenter sans analytic_distribution — skip.")
        return

    companies = env["res.company"].search([("engine_workshop_enabled", "=", True)])
    for company in companies:
        try:
            comp = company.with_company(company)
            Plan = comp.env["account.analytic.plan"]
            Account = comp.env["account.analytic.account"]
            plan = Plan.search([("name", "=", "Atelier moteur")], limit=1)
            if not plan:
                plan = Plan.create({"name": "Atelier moteur"})
            acc = Account.search([
                ("name", "=", "Opérations atelier"), ("plan_id", "=", plan.id),
            ], limit=1)
            if not acc:
                acc = Account.create({
                    "name": "Opérations atelier",
                    "plan_id": plan.id,
                    "company_id": company.id,
                })
            dist = {str(acc.id): 100.0}
            posed = 0
            for wc in WC.with_context(active_test=False).search([]):
                # Postes engine = ceux qui portent une zone de travail engine.
                if wc.engine_location_id and not wc.analytic_distribution:
                    wc.analytic_distribution = dist
                    posed += 1
            _logger.info(
                "[37.35.0] %s : analytic_distribution posé sur %s poste(s) "
                "(compte « Opérations atelier » #%s).", company.name, posed, acc.id,
            )
        except Exception as e:  # noqa: BLE001
            _logger.error(
                "[37.35.0] %s : costing analytique KO (non bloquant) : %s",
                company.name, e,
            )
