"""v19.0.35.0.40 (Augustin 2026-05-27) — Renommage Valorisation→Diagnostique,
Sablage→Réparation/sablage sur :
1. Workcenters (mrp.workcenter id workcenter_diagnostic_moteur / motor_sanding)
2. Ops routing (mrp.routing.workcenter de workcenter Diagnostique / sablage)
3. Locations stock (engine_location_disassembly_bench_id /
   engine_location_sandblasting_id de la company CHKEN)

Idempotent : skip si déjà renommé.
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})

    renamed = []

    # 1. Workcenters
    diag_wc = env.ref(
        "octavize_check_engine.workcenter_diagnostic_moteur",
        raise_if_not_found=False,
    )
    sand_wc = env.ref(
        "octavize_check_engine.workcenter_motor_sanding",
        raise_if_not_found=False,
    )
    if diag_wc and diag_wc.name != "1. Diagnostique":
        diag_wc.name = "1. Diagnostique"
        renamed.append("WC diagnostic_moteur")
    if sand_wc and sand_wc.name != "2. Réparation/sablage":
        sand_wc.name = "2. Réparation/sablage"
        renamed.append("WC motor_sanding")

    # 2. Ops routing — name suit workcenter.
    if diag_wc:
        ops = env["mrp.routing.workcenter"].search([
            ("workcenter_id", "=", diag_wc.id),
            ("name", "in", ("Valorisation", "1. Valorisation")),
        ])
        if ops:
            ops.write({"name": "Diagnostique"})
            renamed.append(f"{len(ops)} op(s) Diagnostique")
    if sand_wc:
        ops = env["mrp.routing.workcenter"].search([
            ("workcenter_id", "=", sand_wc.id),
            ("name", "in", ("Sablage", "2. Sablage")),
        ])
        if ops:
            ops.write({"name": "Réparation/sablage"})
            renamed.append(f"{len(ops)} op(s) Réparation/sablage")

    # 3. Locations stock.
    engine_companies = env["res.company"].search([
        ("engine_workshop_enabled", "=", True),
    ])
    for company in engine_companies:
        bench = company.engine_location_disassembly_bench_id
        if bench and bench.name in ("Zone de valorisation", "Valorisation"):
            bench.name = "Diagnostique"
            renamed.append(f"Location bench {company.name}")
        sand = company.engine_location_sandblasting_id
        if sand and sand.name in ("Zone sablage", "sablage", "Sablage"):
            sand.name = "Réparation/sablage"
            renamed.append(f"Location sablage {company.name}")

    if renamed:
        _logger.info(
            "[v35.0.40] Renommages : %s",
            ", ".join(renamed),
        )
    else:
        _logger.info("[v35.0.40] Tous renommages déjà appliqués — skip.")
