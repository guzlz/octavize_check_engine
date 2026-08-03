"""v19.0.38.210.0 — Fusion 1-op du sous-OF de rectif (décision Augustin).

Un OF de rectif d'un sous-ensemble assemblable (culasse / bloc / vilo, BOM
NORMALE) ne porte plus DEUX opérations (Rectif + Assemblage) mais UNE SEULE :
sa rectif marque les cores rectifiés ET assemble le sous-ensemble — dans la zone
Rectif (cf engine_bom._engine_seed_operations + engine_refurbish_operation.
button_finish). « Normalement on n'a pas deux opérations dans l'OF de rectif. »

On nettoie l'existant :

1. Routing des BOM sous-ensembles (engine.bom dont le produit porte un
   engine_rectif_mode) : on retire l'op ASSY (le seed n'en crée plus). Sans ça,
   les NOUVEAUX sous-OF copieraient encore 2 ops depuis le template.
2. Sous-OF actifs (parent set, non done/cancel) dont la RECTIF n'est PAS encore
   terminée : on retire leur op ASSY pending (la rectif l'absorbera à son finish).
   On NE TOUCHE PAS un sous-OF dont la rectif est déjà done — on laisse son ASSY
   finir l'assemblage à l'ancienne (pas de matérialisation perdue).

Idempotent (re-jouable : skip si plus d'op ASSY).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # 1. Routing des BOM sous-ensembles : drop op ASSY (garder la rectif).
    n_bom = 0
    for bom in env["engine.bom"].search([]):
        tmpl = bom.product_id.product_tmpl_id if bom.product_id else False
        if not tmpl or not tmpl.engine_rectif_mode:
            continue
        assy = bom.operation_ids.filtered(lambda o: o.operation_type == "assembly")
        rectif = bom.operation_ids.filtered(lambda o: o.operation_type == "rectif")
        if assy and rectif:
            try:
                assy.unlink()
                n_bom += 1
            except Exception:  # noqa: BLE001 — un routing bancal ne bloque pas l'upgrade
                _logger.exception(
                    "[38.210] drop op ASSY échoué pour BOM %s.", bom.display_name,
                )
    _logger.info(
        "[38.210] %s routing(s) BOM sous-ensemble nettoyé(s) (op ASSY retirée).",
        n_bom,
    )

    # 2. Sous-OF actifs : drop op ASSY pending si la rectif n'est pas terminée.
    subs = env["engine.refurbish.order"].search([
        ("parent_refurbish_order_id", "!=", False),
        ("state", "not in", ("done", "cancel")),
    ])
    n_of = 0
    for sub in subs:
        rectif = sub.operation_ids.filtered(lambda o: o.operation_type == "rectif")
        assy = sub.operation_ids.filtered(
            lambda o: o.operation_type == "assembly"
            and o.state not in ("done", "cancel")
        )
        if not assy:
            continue
        # Rectif déjà done → laisser l'ASSY matérialiser à l'ancienne.
        if rectif and all(r.state == "done" for r in rectif):
            continue
        try:
            assy.unlink()
            n_of += 1
        except Exception:  # noqa: BLE001
            _logger.exception(
                "[38.210] drop op ASSY échoué pour sous-OF %s.", sub.name,
            )
    _logger.info("[38.210] %s sous-OF actif(s) : op ASSY pending retirée.", n_of)
