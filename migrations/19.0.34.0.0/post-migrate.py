"""v19.0.34.0.0 (Augustin 2026-05-26) — Refactor inter-WO → location_id chariot.

Seed des 3 nouveaux fields sur les ops routing existantes du M97.01 (et
toutes les BOM CHKEN active) :
  - engine_chariot_dest_at_start
  - engine_chariot_dest_at_finish
  - engine_require_manual_validation_at_finish

Mapping par workcenter (xmlid Odoo) :
  - workcenter_diagnostic_moteur (Valorisation) : start=Zone démontage,
    finish=Zone sablage (auto)
  - workcenter_motor_sanding (Sablage)         : finish=Magasin/CHARIOTS (auto)
  - workcenter_rectification_moteur (Rectif)   : start=Zone Rectif,
    finish=Magasin/CHARIOTS (validation manuelle)
  - workcenter_montage_moteur (Fabrication)    : start=Banc d'assemblage
    (pas de finish_dest : à la fin de la fab, moteur recond consommé via
     move_raw natif, chariot reste sur place avec quants vidés)

PAS de drop des anciens fields (engine_has_picking_*, etc.) à ce stade :
ils sont neutralisés (n'agissent plus) mais conservés pour migration soft.
Drop défini en migration v34.0.x ultérieure.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return

    env = _get_env(cr)

    # Locations cibles via xmlids (CHKEN company).
    loc_demontage = _safe_ref(env, "octavize_check_engine.location_zone_valo_demontage")
    loc_sablage = _safe_ref(env, "octavize_check_engine.location_zone_sablage")
    loc_rectif = _safe_ref(env, "octavize_check_engine.location_zone_rectification")
    loc_banc = _safe_ref(env, "octavize_check_engine.location_banc_assemblage")

    # Magasin/CHARIOTS : pas de xmlid → résolution par parent + name.
    magasin_root = False
    for company in env["res.company"].search([("engine_workshop_enabled", "=", True)]):
        if company.engine_location_magasin_id:
            magasin_root = company.engine_location_magasin_id
            break
    loc_magasin_chariots = False
    if magasin_root:
        loc_magasin_chariots = env["stock.location"].search([
            ("location_id", "=", magasin_root.id),
            ("name", "=", "CHARIOTS"),
        ], limit=1)
    if not loc_magasin_chariots and magasin_root:
        loc_magasin_chariots = magasin_root  # fallback parent

    # Workcenters cibles via xmlids.
    wc_valo = _safe_ref(env, "octavize_check_engine.workcenter_diagnostic_moteur")
    wc_sablage = _safe_ref(env, "octavize_check_engine.workcenter_motor_sanding")
    wc_montage = _safe_ref(env, "octavize_check_engine.workcenter_montage_moteur")
    # Rectif : pas 1 mais N workcenters (Culasse, Bloc, Vilebrequin, etc.)
    # Détection par flag is_rectif_workcenter (related store).
    Workcenter = env["mrp.workcenter"]
    rectif_wcs = Workcenter.search([("is_rectif_workcenter", "=", True)])

    # Mapping workcenter → vals à écrire sur les ops routing concernées.
    mapping = []
    if wc_valo:
        mapping.append((wc_valo, {
            "engine_chariot_dest_at_start": loc_demontage.id if loc_demontage else False,
            "engine_chariot_dest_at_finish": loc_sablage.id if loc_sablage else False,
            "engine_require_manual_validation_at_finish": False,
        }))
    if wc_sablage:
        mapping.append((wc_sablage, {
            "engine_chariot_dest_at_finish": loc_magasin_chariots.id if loc_magasin_chariots else False,
            "engine_require_manual_validation_at_finish": False,
        }))
    # Rectif : tous les workcenters is_rectif_workcenter=True.
    # v19.0.34.0.0 (Augustin 2026-05-26) — désactivé : plus d'étape de
    # validation magasin manuelle. À la fin du WO Rectif, le chariot bouge
    # auto vers Magasin/CHARIOTS et l'opérateur rectif a pour ordre de le
    # ramener physiquement.
    for wc_rectif in rectif_wcs:
        mapping.append((wc_rectif, {
            "engine_chariot_dest_at_start": loc_rectif.id if loc_rectif else False,
            "engine_chariot_dest_at_finish": loc_magasin_chariots.id if loc_magasin_chariots else False,
            "engine_require_manual_validation_at_finish": False,
        }))
    if wc_montage:
        mapping.append((wc_montage, {
            "engine_chariot_dest_at_start": loc_banc.id if loc_banc else False,
        }))

    Routing = env["mrp.routing.workcenter"]
    total_updated = 0
    # Fields Many2one : on filtre les False (pour ne pas écraser une valeur
    # admin par False par défaut). Fields Boolean : on autorise False
    # explicite (= valeur métier voulue : "pas de validation manuelle").
    BOOLEAN_FIELDS = {"engine_require_manual_validation_at_finish"}
    for wc, vals in mapping:
        ops = Routing.search([("workcenter_id", "=", wc.id)])
        if ops:
            clean_vals = {
                k: v for k, v in vals.items()
                if v or k in BOOLEAN_FIELDS
            }
            if clean_vals:
                ops.write(clean_vals)
                total_updated += len(ops)
                _logger.info(
                    "[v34.0.0] %s ops routing du workcenter %s seedées : %s",
                    len(ops), wc.name, clean_vals,
                )

    # v19.0.34.0.0 (Augustin 2026-05-26) — Option A : réception directe en
    # Zone démontage. Picking type REC-MOT pointe vers Zone démontage (162)
    # au lieu de Zone réception (167). La Zone réception devient inutile
    # → archivée. Avec ça : pas besoin d'engine_chariot_dest_at_start sur
    # l'op Valorisation (chariot naît déjà au bon endroit via unbuild).
    loc_demo = _safe_ref(env, "octavize_check_engine.location_zone_valo_demontage")
    if loc_demo:
        # Renomme la location (avant: "démontage" → après: "réception/démontage")
        if loc_demo.name == "démontage":
            loc_demo.write({"name": "réception/démontage"})
        # Picking type REC-MOT : dest = Zone démontage
        # (cherche par dest historique 167 OU par xmlid si dispo)
        loc_reception = env["stock.location"].search([
            ("name", "=", "réception"),
            ("location_id", "=", loc_demo.location_id.id),
        ], limit=1)
        Pt = env["stock.picking.type"]
        rec_mot_types = Pt.search([("code", "=", "incoming")])
        for pt in rec_mot_types:
            if loc_reception and pt.default_location_dest_id == loc_reception:
                pt.write({"default_location_dest_id": loc_demo.id})
                _logger.info(
                    "[v34.0.0] Picking type %s : dest %s → %s",
                    pt.name, loc_reception.complete_name, loc_demo.complete_name,
                )
        # Repointe company.engine_location_repair_id : 167 (Zone réception
        # archivée) → 162 (Zone démontage). Cette location_id est utilisée
        # par engine.plan.reception.wizard comme location_dest du picking
        # REC-MOT (cf res_company._get_engine_repair_location).
        if loc_reception:
            companies_to_fix = env["res.company"].search([
                ("engine_location_repair_id", "=", loc_reception.id),
            ])
            if companies_to_fix:
                companies_to_fix.write({"engine_location_repair_id": loc_demo.id})
                _logger.info(
                    "[v34.0.0] %s company(ies) : engine_location_repair_id "
                    "%s → %s",
                    len(companies_to_fix), loc_reception.complete_name,
                    loc_demo.complete_name,
                )
        # Archive l'ancienne Zone réception si elle existe et est vide
        if loc_reception and loc_reception.active:
            quants = env["stock.quant"].search_count([
                ("location_id", "=", loc_reception.id),
                ("quantity", ">", 0),
            ])
            if quants == 0:
                loc_reception.write({"active": False})
                _logger.info(
                    "[v34.0.0] Zone réception archivée : %s",
                    loc_reception.complete_name,
                )
        # Reset engine_chariot_dest_at_start sur ops Valorisation
        # (devient inutile : le chariot naît déjà en Zone démontage à
        # l'unbuild puisque le moteur y est déjà depuis la réception).
        if wc_valo:
            valo_ops = Routing.search([
                ("workcenter_id", "=", wc_valo.id),
                ("engine_chariot_dest_at_start", "=", loc_demo.id),
            ])
            if valo_ops:
                valo_ops.write({"engine_chariot_dest_at_start": False})
                _logger.info(
                    "[v34.0.0] Reset engine_chariot_dest_at_start sur %s ops Valorisation",
                    len(valo_ops),
                )

    _logger.info(
        "[v34.0.0] Refactor inter-WO → location_id : %s ops routing seedées",
        total_updated,
    )

    # Anciens pickings inter-WO en cours (legacy v33) : on les force en
    # cancel pour clean state. Détecté par name 'INTER-WO' ou heuristique.
    cr.execute("""
        UPDATE stock_picking SET state = 'cancel'
        WHERE state IN ('draft', 'confirmed', 'assigned')
          AND (
              name ILIKE '%inter-wo%'
              OR (origin IS NOT NULL AND origin ILIKE '%inter-wo%')
          )
    """)
    cancelled = cr.rowcount
    if cancelled:
        _logger.info(
            "[v34.0.0] %s pickings inter-WO legacy v33 forcés en state=cancel",
            cancelled,
        )


def _safe_ref(env, xmlid):
    """Wrapper env.ref qui ne raise pas."""
    try:
        return env.ref(xmlid, raise_if_not_found=False)
    except Exception:  # noqa: BLE001
        return False


def _get_env(cr):
    """Construit un env Odoo à partir d'un cursor SQL."""
    from odoo.api import Environment
    from odoo import SUPERUSER_ID
    return Environment(cr, SUPERUSER_ID, {})
