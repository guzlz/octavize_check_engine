"""v19.0.36.0.0 (2026-05-29) — Refactor Phase 3, Sprint 0 (Phase B).

Migration live-DB idempotente. Pose les fondations du refactor aligné natif
Odoo sur l'état réel staging (cf total-seed-par-moteur §0/§3.12/§3.13/§3.18) :

1. Locations : split Réception/Démontage, renommage sablage, drop zones
   "rectifiée" obsolètes (C/E), ajout "Prêt à livrer".
2. Picking types refactorés (OF/MAT/VALO … + REC-GAR-RET) + sequences +
   return_picking_type_id sur DLV-MOT.
3. Seed mrp.bom.line.included_in_es (ES-D1 : culasses=True).
4. Routes manufacture sur les Kits rectifiables (filet MTO, R2).
5. Conversion BOM Kit Culasse B1/B2 / Bloc / Vilo phantom → normal (§3.2).
6. Seed engine.product.tracking.policy (§3.18, audit ~produits M97.01).
7. Seed engine.process.template (5 plans : MATCHING/ES/USINAGE/GARANTIE/Fab ES).

Détection company : engine_workshop_enabled=True (les anciennes migrations qui
cherchaient name="CHKEN" étaient des no-op silencieux — le name est "CHECK
ENGINE"). Tout est idempotent : ré-exécutable sans doublon.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = _get_env(cr)
    companies = env["res.company"].search([("engine_workshop_enabled", "=", True)])
    if not companies:
        _logger.warning("[v36 migration] Aucune company engine → skip.")
        return
    for company in companies:
        warehouse = env["stock.warehouse"].search(
            [("company_id", "=", company.id)], limit=1
        )
        if not warehouse:
            _logger.warning("[v36] %s : pas de warehouse → skip.", company.name)
            continue
        _logger.info("[v36] === Company %s (wh %s) ===", company.name, warehouse.code)
        locs = _ensure_locations(env, company, warehouse)
        _ensure_picking_types(env, company, warehouse, locs)
        _seed_included_in_es(env, company)
        _seed_manufacture_routes(env, company)
        _convert_kit_boms_to_normal(env, company)
        _seed_tracking_policy(env, company)
        _seed_process_templates(env, company)
    _logger.info("[v36 migration] Terminé.")


# --------------------------------------------------------------------------
# 1. Locations
# --------------------------------------------------------------------------
def _ensure_locations(env, company, warehouse):
    """Split/renomme/drop/ajoute les locations (§3.13). Retourne un dict de
    locations clés pour les picking types."""
    Location = env["stock.location"]
    out = {}

    # Zone parente "Diagnostique" (view).
    diag = Location.search([
        ("company_id", "=", company.id), ("name", "=", "Diagnostique"),
        ("usage", "=", "view"),
    ], limit=1)

    # REC-MOT dest = ex "Réception/Démontage" (fusion) → renommer "Démontage".
    rec_mot = env["stock.picking.type"].search([
        ("warehouse_id", "=", warehouse.id), ("sequence_code", "=", "REC-MOT"),
    ], limit=1)
    demontage = rec_mot.default_location_dest_id if rec_mot else Location.search([
        ("company_id", "=", company.id), ("name", "=", "Réception/Démontage"),
    ], limit=1)
    if demontage and demontage.name != "Démontage":
        demontage.write({"name": "Démontage"})
        _logger.info("[v36] Location %s renommée 'Démontage'.", demontage.id)
    out["demontage"] = demontage
    parent_diag = diag or (demontage.location_id if demontage else False)

    # Nouvelle location "Réception" sous Diagnostique.
    reception = Location.search([
        ("company_id", "=", company.id), ("name", "=", "Réception"),
        ("location_id", "=", parent_diag.id if parent_diag else False),
    ], limit=1)
    if not reception and parent_diag:
        reception = Location.create({
            "name": "Réception",
            "usage": "internal",
            "location_id": parent_diag.id,
            "company_id": company.id,
        })
        _logger.info("[v36] Location 'Réception' créée (id %s).", reception.id)
    out["reception"] = reception

    # Renommer "Réparation/sablage" → "Sablage".
    sablage = Location.search([
        ("company_id", "=", company.id), ("name", "=", "Réparation/sablage"),
    ], limit=1)
    if sablage:
        sablage.write({"name": "Sablage"})
        _logger.info("[v36] Location %s renommée 'Sablage'.", sablage.id)
    else:
        sablage = Location.search([
            ("company_id", "=", company.id), ("name", "=", "Sablage"),
        ], limit=1)
    out["sablage"] = sablage

    # Drop (archive) zones "rectifiée" obsolètes C / E — seulement si vides.
    Quant = env["stock.quant"]
    for loc_name in ("C - CULASSE RECTIFIEE", "E - BLOC RECTIFIE"):
        loc = Location.search([
            ("company_id", "=", company.id), ("name", "=", loc_name),
        ], limit=1)
        if not loc or not loc.active:
            continue
        qty = sum(Quant.search([
            ("location_id", "=", loc.id), ("quantity", ">", 0),
        ]).mapped("quantity"))
        if qty:
            _logger.warning(
                "[v36] Location '%s' (id %s) a du stock (%s) → archive reportée.",
                loc_name, loc.id, qty,
            )
            continue
        loc.write({"active": False})
        _logger.info("[v36] Location '%s' (id %s) archivée.", loc_name, loc.id)

    # Pool magasin par catégorie (résolution par préfixe nom).
    def _pool(prefix):
        return Location.search([
            ("company_id", "=", company.id),
            ("name", "=like", prefix + "%"),
            ("location_id.name", "=", "Magasin moteur"),
        ], limit=1)
    out["pool_culasse"] = _pool("B ")
    out["pool_bloc"] = _pool("D ")
    out["pool_vilo"] = _pool("F ")
    out["chariots"] = Location.search([
        ("company_id", "=", company.id), ("name", "=", "CHARIOTS"),
        ("location_id.name", "=", "Magasin moteur"),
    ], limit=1)

    # Zones existantes.
    out["zone_fab"] = Location.search([
        ("company_id", "=", company.id), ("name", "=", "Zone Fabrication"),
    ], limit=1)
    out["zone_expedition"] = Location.search([
        ("company_id", "=", company.id), ("name", "=", "Zone expédition"),
    ], limit=1)

    # "Stock moteurs reconditionnés/Prêt à livrer" (MAT-15).
    recond = Location.search([
        ("company_id", "=", company.id),
        ("name", "=", "Stock moteurs reconditionnés"),
    ], limit=1)
    ready = False
    if recond:
        ready = Location.search([
            ("company_id", "=", company.id), ("name", "=", "Prêt à livrer"),
            ("location_id", "=", recond.id),
        ], limit=1)
        if not ready:
            ready = Location.create({
                "name": "Prêt à livrer",
                "usage": "internal",
                "location_id": recond.id,
                "company_id": company.id,
            })
            _logger.info("[v36] Location 'Prêt à livrer' créée (id %s).", ready.id)
    out["ready_to_deliver"] = ready or recond
    return out


# --------------------------------------------------------------------------
# 2. Picking types
# --------------------------------------------------------------------------
def _ensure_picking_types(env, company, warehouse, locs):
    """Crée les picking types refactorés + REC-GAR-RET + return config.
    Idempotent : search par (warehouse, sequence_code) avant create."""
    PT = env["stock.picking.type"]
    Seq = env["ir.sequence"]

    def loc_id(key):
        loc = locs.get(key)
        return loc.id if loc else False

    # Spec : (sequence_code, name, code, src_key, dest_key)
    specs = [
        # MATCHING
        ("OF/MAT/VALO", "OF Matching — Valorisation", "mrp_operation", "reception", "demontage"),
        ("OF/MAT/SABL", "OF Matching — Sablage", "mrp_operation", "demontage", "sablage"),
        ("OF/MAT/RECT-CUL-B1", "OF Matching — Rectif Culasse B1", "mrp_operation", "pool_culasse", "chariots"),
        ("OF/MAT/RECT-CUL-B2", "OF Matching — Rectif Culasse B2", "mrp_operation", "pool_culasse", "chariots"),
        ("OF/MAT/RECT-BLO", "OF Matching — Rectif Bloc", "mrp_operation", "pool_bloc", "chariots"),
        ("OF/MAT/RECT-VIL", "OF Matching — Rectif Vilebrequin", "mrp_operation", "pool_vilo", "chariots"),
        ("OF/MAT/FAB", "OF Matching — Fabrication Moteur", "mrp_operation", "zone_fab", "ready_to_deliver"),
        # GARANTIE (workflow proche MATCHING)
        ("OF/GAR/VALO", "OF Garantie — Valorisation", "mrp_operation", "reception", "demontage"),
        ("OF/GAR/SABL", "OF Garantie — Sablage", "mrp_operation", "demontage", "sablage"),
        ("OF/GAR/FAB", "OF Garantie — Fabrication Moteur", "mrp_operation", "zone_fab", "ready_to_deliver"),
        # ES (Démontage + Sablage uniquement)
        ("OF/ES/VALO", "OF Échange Standard — Valorisation", "mrp_operation", "reception", "demontage"),
        ("OF/ES/SABL", "OF Échange Standard — Sablage", "mrp_operation", "demontage", "sablage"),
        # USINAGE
        ("OF/USI/VALO", "OF Usinage — Valorisation", "mrp_operation", "reception", "demontage"),
        # Fab ES (séries autonomes)
        ("OF/FAB-ES/FAB", "OF Fabrication ES — Moteur", "mrp_operation", "zone_fab", "ready_to_deliver"),
        # Transferts internes chariot
        ("INT/CHARIOT", "Transferts internes chariot", "internal", "chariots", "chariots"),
        # Retour garantie (GAR-B1)
        ("REC-GAR-RET", "Retour Garantie", "incoming", None, "reception"),
    ]

    created = 0
    for sequence_code, name, code, src_key, dest_key in specs:
        existing = PT.search([
            ("warehouse_id", "=", warehouse.id),
            ("sequence_code", "=", sequence_code),
        ], limit=1)
        if existing:
            continue
        # Séquence dédiée (prefix {wh.code}/{sequence_code}/, padding 5).
        seq = Seq.create({
            "name": "%s %s" % (warehouse.code, sequence_code),
            "prefix": "%s/%s/" % (warehouse.code, sequence_code),
            "padding": 5,
            "company_id": company.id,
        })
        vals = {
            "name": name,
            "sequence_code": sequence_code,
            "code": code,
            "warehouse_id": warehouse.id,
            "company_id": company.id,
            "sequence_id": seq.id,
        }
        # src : Customers pour REC-GAR-RET (incoming), sinon location interne.
        if code == "incoming":
            customers = env.ref("stock.stock_location_customers")
            vals["default_location_src_id"] = customers.id
        elif src_key and loc_id(src_key):
            vals["default_location_src_id"] = loc_id(src_key)
        if dest_key and loc_id(dest_key):
            vals["default_location_dest_id"] = loc_id(dest_key)
        PT.create(vals)
        created += 1
        _logger.info("[v36] Picking type %s créé.", sequence_code)
    _logger.info("[v36] Picking types : %s créé(s).", created)

    # Repoint REC-MOT / REC-PIE-USI dest → nouvelle "Réception" (§3.13) :
    # le moteur arrive en Réception, la MO Démontage le déplace Réception→Démontage.
    reception = locs.get("reception")
    if reception:
        for code in ("REC-MOT", "REC-PIE-USI"):
            rec = PT.search([
                ("warehouse_id", "=", warehouse.id), ("sequence_code", "=", code),
            ], limit=1)
            if rec and rec.default_location_dest_id != reception:
                rec.default_location_dest_id = reception.id
                _logger.info("[v36] %s dest → Réception (id %s).", code, reception.id)

    # return_picking_type_id sur DLV-MOT = REC-GAR-RET (GAR-B1).
    dlv = PT.search([
        ("warehouse_id", "=", warehouse.id), ("sequence_code", "=", "DLV-MOT"),
    ], limit=1)
    rec_gar = PT.search([
        ("warehouse_id", "=", warehouse.id), ("sequence_code", "=", "REC-GAR-RET"),
    ], limit=1)
    if dlv and rec_gar and dlv.return_picking_type_id != rec_gar:
        dlv.return_picking_type_id = rec_gar.id
        _logger.info("[v36] DLV-MOT.return_picking_type_id = REC-GAR-RET.")


# --------------------------------------------------------------------------
# 3. included_in_es (ES-D1)
# --------------------------------------------------------------------------
def _seed_included_in_es(env, company):
    """Culasses prises en charge CHKEN en ES → included_in_es=True. Règle :
    ligne dont le produit OU le BOM parent appartient au template Kit Culasse.
    Tout le reste reste False (défaut)."""
    culasse_tmpl = env["product.template"].search([
        ("name", "=", "Kit Culasse Porsche"),
    ], limit=1)
    if not culasse_tmpl:
        _logger.warning("[v36] Template 'Kit Culasse Porsche' introuvable → skip included_in_es.")
        return
    Bom = env["mrp.bom"]
    engine_boms = Bom.search([("company_id", "=", company.id)])
    lines = engine_boms.mapped("bom_line_ids")
    n_true = 0
    for line in lines:
        is_culasse = (
            line.bom_id.product_tmpl_id == culasse_tmpl
            or line.product_id.product_tmpl_id == culasse_tmpl
        )
        if line.included_in_es != is_culasse:
            line.included_in_es = is_culasse
        if is_culasse:
            n_true += 1
    _logger.info("[v36] included_in_es : %s lignes culasse=True sur %s.", n_true, len(lines))


# --------------------------------------------------------------------------
# 4. Routes manufacture sur Kits rectifiables (R2 — filet MTO)
# --------------------------------------------------------------------------
def _seed_manufacture_routes(env, company):
    # Route manufacture : xmlid standard (= "Fabriquer" en FR, id global) en
    # priorité, fallback recherche par nom FR/EN.
    manuf_route = env.ref("mrp.route_warehouse0_manufacture", raise_if_not_found=False)
    if not manuf_route:
        manuf_route = env["stock.route"].search([
            ("name", "in", ("Fabriquer", "Manufacture", "Fabrication")),
        ], limit=1)
    if not manuf_route:
        _logger.warning("[v36] Route Manufacture introuvable → skip routes.")
        return
    # Kits rectifiables : Culasse B1/B2 (386/387), Bloc (954).
    # v19.0.36.43.0 (D4) — Kit Vilebrequin RETIRÉ : il devient phantom (jamais
    # produit comme kit, le vilo est une feuille loose réparée en place), donc
    # pas de route Manufacture. Cf migration 19.0.36.43.0/_flip_vilo_phantom.
    tmpls = env["product.template"].search([
        ("name", "in", [
            "Kit Culasse Porsche", "Kit Bloc moteur Porsche",
        ]),
    ])
    variants = tmpls.mapped("product_variant_ids")
    n = 0
    for product in variants:
        if manuf_route not in product.route_ids:
            product.route_ids = [(4, manuf_route.id)]
            n += 1
    _logger.info("[v36] Route Manufacture ajoutée sur %s variantes Kit.", n)


# --------------------------------------------------------------------------
# 5. BOM Kit phantom → normal (§3.2)
# --------------------------------------------------------------------------
def _convert_kit_boms_to_normal(env, company):
    """Culasse B1/B2 / Bloc / Vilo : phantom → normal (sous-ensembles
    rectifiables produits par leur propre MO). IMS/Pompe/Distrib/Joints/
    Obturation/Short bloc restent phantom.

    NB : les ops routing rectif sur ces BOMs sont posées en Sprint 1
    (multi-MO) une fois les workcenters rectif câblés. Ici on ne change que
    le type."""
    Bom = env["mrp.bom"]
    # v19.0.36.43.0 (D4) — BOM-VILEBREQUIN-V1-M97 RETIRÉ de la liste : le Kit
    # Vilebrequin reste/redevient phantom (cf migration 43.0/_flip_vilo_phantom).
    codes = [
        "BOM-CULASSE-B1-M97.01", "BOM-CULASSE-B2-M97.01",
        "BOM-BLOC-M97",
    ]
    boms = Bom.search([
        ("company_id", "=", company.id), ("code", "in", codes),
        ("type", "=", "phantom"),
    ])
    for bom in boms:
        bom.type = "normal"
        _logger.info("[v36] BOM %s : phantom → normal.", bom.code)
    if boms:
        _logger.info("[v36] %s BOM Kit converties phantom→normal.", len(boms))


# --------------------------------------------------------------------------
# 6. Politique tracking produits (§3.18)
# --------------------------------------------------------------------------
def _seed_tracking_policy(env, company):
    """Audit/seed engine.product.tracking.policy pour les produits des BOMs
    moteur. Heuristique : grosses pièces (moteur, kits, bloc/culasse/vilo nus,
    carter, pompe) → serial/lot + label ; petites pièces → none. L'admin
    ajuste ensuite via Réglages > Politique tracking produits."""
    Policy = env["engine.product.tracking.policy"]
    Bom = env["mrp.bom"]
    engine_boms = Bom.search([("company_id", "=", company.id)])
    # Produits cibles = produits finis des BOMs + tous les composants.
    tmpls = (
        engine_boms.mapped("product_tmpl_id")
        | engine_boms.mapped("bom_line_ids.product_id.product_tmpl_id")
    )
    big_keywords = (
        "moteur", "kit culasse", "kit bloc", "kit vilebrequin", "kit short bloc",
        "culasse porsche", "bloc moteur", "vilebrequin", "carter palier",
        "pompe huile principale", "arbre", "aac",
    )
    n = 0
    for tmpl in tmpls:
        if Policy.search([
            ("product_template_id", "=", tmpl.id),
            ("company_id", "=", company.id),
        ], limit=1):
            continue
        low = (tmpl.name or "").lower()
        is_big = any(kw in low for kw in big_keywords)
        if "moteur m97" in low or low.startswith("moteur"):
            target, label = "serial", True
            reason = "Moteur entier — VIN client"
        elif low.startswith("kit ") or "kit culasse" in low or "kit bloc" in low or "kit vilebrequin" in low:
            target, label = "lot", True
            reason = "Sous-ensemble assemblé rectifiable — lot interne"
        elif is_big:
            target, label = "serial", True
            reason = "Grosse pièce unitaire"
        else:
            target, label = "none", False
            reason = "Petite pièce — qty + chariot, pas de SN"
        Policy.create({
            "product_template_id": tmpl.id,
            "tracking_target": target,
            "label_printed": label,
            "reason": reason,
            "company_id": company.id,
        })
        n += 1
    _logger.info("[v36] engine.product.tracking.policy : %s records seedés.", n)


# --------------------------------------------------------------------------
# 7. Plans de process (engine.process.template)
# --------------------------------------------------------------------------
def _seed_process_templates(env, company):
    """Seed 5 plans Moteur Porsche. Idempotent (skip si name existe)."""
    Tmpl = env["engine.process.template"]
    PT = env["stock.picking.type"]
    warehouse = env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)

    def pt(code):
        rec = PT.search([
            ("warehouse_id", "=", warehouse.id), ("sequence_code", "=", code),
        ], limit=1)
        return rec.id if rec else False

    # (name, type_OF, [ (seq, name, role, pt_code, product_target, auto_create_at, is_optional, signal, warranty) ])
    plans = [
        ("MATCHING Moteur Porsche", "MATCHING", [
            (10, "Démontage", "demontage", "OF/MAT/VALO", "motor_product", "reception_planned", False, "", "always"),
            (20, "Sablage", "sablage", "OF/MAT/SABL", "motor_product", "go_client", False, "", "always"),
            (30, "Rectif Culasse B1", "rectif_culasse_b1", "OF/MAT/RECT-CUL-B1", "subassembly_kit_culasse_b1", "go_client", False, "", "always"),
            (40, "Rectif Culasse B2", "rectif_culasse_b2", "OF/MAT/RECT-CUL-B2", "subassembly_kit_culasse_b2", "go_client", False, "", "always"),
            (50, "Rectif Bloc", "rectif_bloc", "OF/MAT/RECT-BLO", "subassembly_kit_bloc", "go_client", True, "skip_rectif_bloc_me", "always"),
            (60, "Rectif Vilebrequin", "rectif_vilo", "OF/MAT/RECT-VIL", "subassembly_kit_vilo", "go_client", True, "rectif_vilo", "always"),
            (70, "Fabrication Moteur", "fab_moteur", "OF/MAT/FAB", "motor_product", "go_client", False, "", "always"),
        ]),
        ("ES Moteur Porsche", "ES", [
            (10, "Démontage", "demontage", "OF/ES/VALO", "motor_product", "reception_planned", False, "", "always"),
            (20, "Sablage", "sablage", "OF/ES/SABL", "motor_product", "go_client", False, "", "always"),
        ]),
        ("GARANTIE Moteur Porsche", "GARANTIE", [
            (10, "Démontage", "demontage", "OF/GAR/VALO", "motor_product", "reception_planned", False, "", "always"),
            (20, "Sablage", "sablage", "OF/GAR/SABL", "motor_product", "go_client", True, "sablage", "always"),
            (30, "Rectif Culasse B1", "rectif_culasse_b1", "OF/MAT/RECT-CUL-B1", "subassembly_kit_culasse_b1", "go_client", True, "rectif_culasse", "always"),
            (40, "Rectif Bloc", "rectif_bloc", "OF/MAT/RECT-BLO", "subassembly_kit_bloc", "go_client", True, "rectif_bloc", "always"),
            (50, "Rectif Vilebrequin", "rectif_vilo", "OF/MAT/RECT-VIL", "subassembly_kit_vilo", "go_client", True, "rectif_vilo", "always"),
            (60, "Fabrication Moteur", "fab_moteur", "OF/GAR/FAB", "motor_product", "go_client", False, "", "always"),
        ]),
        ("USINAGE pièces Porsche", "USINAGE", [
            (10, "Valorisation", "demontage", "OF/USI/VALO", "other", "reception_planned", False, "", "always"),
        ]),
        ("Fab ES Moteur Porsche", "FAB_ES", [
            (10, "Fabrication Moteur ES", "fab_moteur", "OF/FAB-ES/FAB", "motor_product", "manual", False, "", "always"),
        ]),
    ]

    for name, type_of, steps in plans:
        if Tmpl.search([("name", "=", name), ("company_id", "=", company.id)], limit=1):
            continue
        tmpl = Tmpl.create({
            "name": name,
            "type_OF": type_of,
            "product_kind": "moteur",
            "company_id": company.id,
        })
        for seq, sname, role, pt_code, ptarget, auto, opt, signal, warranty in steps:
            env["engine.process.template.step"].create({
                "template_id": tmpl.id,
                "sequence": seq,
                "name": sname,
                "step_role": role,
                "picking_type_id": pt(pt_code),
                "product_target": ptarget,
                "auto_create_at": auto,
                "is_optional": opt,
                "optional_signal_code": signal or False,
                "applicable_to_warranty": warranty,
            })
        _logger.info("[v36] Plan de process '%s' seedé (%s étapes).", name, len(steps))


def _get_env(cr):
    from odoo.api import Environment
    from odoo import SUPERUSER_ID

    return Environment(cr, SUPERUSER_ID, {})
