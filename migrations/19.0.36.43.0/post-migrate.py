"""v19.0.36.43.0 (2026-05-30) — Refonte multi-OF MATCHING, Phase A (données).

Migration live-DB idempotente, company engine (engine_workshop_enabled). Pose
la couche DONNÉES de la bascule multi-OF native (revue_process_augustin.md §8,
décisions D1→D6 + plan giggly-sniffing-wigderson). Le CODE multi-OF (filtre WO
par rôle, MO blanches, kit→chariot) est posé en Phase B.

1. Routing BOM moteur ROOT : retire les ops RECTIF (Bloc/Vilo/Culasse) — elles
   sont déportées sur les sous-BOM. GARDE Démontage / Sablage / Fabrication et
   leur pose engine_op_role (sert au filtre WO par rôle de la Phase B). Les
   flags opération-level (engine_trigger_unbuild, engine_chariot_dest_*,
   engine_require_qc_to_finish) sont LUS sur operation_id par les helpers WO →
   ces 3 ops moteur DOIVENT rester sur la BOM ROOT (preuve : mrp_workorder.py
   _engine_trigger_unbuild_at_start / _engine_move_chariot / button_finish).
2. Ops RECTIF sur sous-BOM : Culasse B1 + B2 reçoivent chacune 1 op rectif
   culasse ; Bloc reçoit 1 op rectif bloc (copie explicite des ops ROOT).
3. Kit Vilebrequin : BOM normal → phantom (D4 : le vilo est une feuille loose
   réparée en place, le kit n'est jamais produit) + retrait route Manufacture.
4. Chemises : retirées de la BOM Short bloc (D3 : ajout ad-hoc move_raw sur
   l'OF Rectif Bloc). Bague de bielle CONSERVÉE.
5. Tracking : applique engine.product.tracking.policy (déjà seedée). Le natif
   Odoo 19 n'a PAS de contrainte dure sur le changement de tracking avec stock
   (seulement un onchange UI) → write programmatique autorisé.
   auto_print_lot_labels coupé sur les picking_types OF/MAT (pièces none).
6. Fixes data : engine.control.type (mal seedés sur company 1 Flat Experts)
   recibles sur la company atelier (même classe de bug que engine.report.color).

Tout idempotent : ré-exécutable sans doublon ni erreur.
"""
import logging

_logger = logging.getLogger(__name__)

# Codes BOM (robuste aux IDs, scope company).
_ROOT_BOM_CODE = "BOM-M97.01-EVO2"
_SHORT_BLOC_BOM_CODE = "BOM-SB-M97.01"
_VILO_BOM_CODE = "BOM-VILEBREQUIN-V1-M97"
# (code sous-BOM rectif, sous-ensemble) → op rectif à poser.
_RECTIF_SUBBOM_TARGETS = (
    ("BOM-CULASSE-B1-M97.01", "culasse"),
    ("BOM-CULASSE-B2-M97.01", "culasse"),
    ("BOM-BLOC-M97", "bloc"),
)


def migrate(cr, version):
    if not version:
        return
    env = _get_env(cr)
    companies = env["res.company"].search([("engine_workshop_enabled", "=", True)])
    if not companies:
        _logger.warning("[v43 migration] Aucune company engine → skip.")
        return
    for company in companies:
        _logger.info("[v43] === Company %s ===", company.name)
        _refactor_motor_routing(env, company)
        _flip_vilo_phantom(env, company)
        _remove_chemises_from_bom(env, company)
        _apply_tracking_policy(env, company)
        _fix_control_type_company(env, company)
    _logger.info("[v43 migration] Terminé.")


# --------------------------------------------------------------------------
# 1+2. Routing : ROOT réduit (ops moteur taggées) + rectifs déportées sous-BOM
# --------------------------------------------------------------------------
def _refactor_motor_routing(env, company):
    Bom = env["mrp.bom"]
    root = Bom.search([
        ("company_id", "=", company.id), ("code", "=", _ROOT_BOM_CODE),
    ], limit=1)
    if not root:
        _logger.warning("[v43] BOM ROOT %s introuvable → skip routing.",
                        _ROOT_BOM_CODE)
        return

    # (a) Source des ops rectif (sur la ROOT) AVANT suppression — sert de
    # modèle pour les copies sous-BOM. Sur re-run, déjà vide (idempotent).
    src_rectif_ops = root.operation_ids.filtered(lambda o: o.engine_is_rectif_op)
    src_by_sub = {o.engine_rectif_subassembly: o for o in src_rectif_ops}

    # (b) Créer les ops rectif sur les sous-BOM AVANT de retirer celles de la
    # ROOT (sinon plus de modèle à copier).
    _ensure_subbom_rectif_ops(env, company, src_by_sub)

    # (c) Retirer les ops rectif de la ROOT (déportées).
    if src_rectif_ops:
        names = ", ".join(src_rectif_ops.mapped("name"))
        src_rectif_ops.unlink()
        _logger.info("[v43] BOM ROOT : %s op(s) rectif retirées (%s).",
                     len(src_rectif_ops), names)

    # (d) Tagger engine_op_role sur les 3 ops moteur restantes (filtre WO
    # par rôle en Phase B). Discriminants stables :
    #   démontage  = engine_trigger_unbuild
    #   sablage    = control_type.code == 'cq_post_sablage'
    #   fab_moteur = control_type.code == 'cq_final'
    # Garde v73 : engine_op_role + engine_trigger_unbuild retirés du modèle →
    # ce bloc est historique, on le saute si les champs n'existent plus.
    _ops_to_tag = (
        root.operation_ids
        if "engine_op_role" in env["mrp.routing.workcenter"]._fields
        else env["mrp.routing.workcenter"]
    )
    for op in _ops_to_tag:
        ct_code = op.engine_control_type_id.code or ""
        if op.engine_trigger_unbuild:
            role = "demontage"
        elif ct_code == "cq_post_sablage":
            role = "sablage"
        elif ct_code == "cq_final":
            role = "fab_moteur"
        else:
            role = False
        if role and op.engine_op_role != role:
            op.engine_op_role = role
            _logger.info("[v43] op %s (%s) → engine_op_role=%s",
                         op.id, op.name, role)


def _ensure_subbom_rectif_ops(env, company, src_by_sub):
    """Pose 1 op rectif sur chaque sous-BOM cible (idempotent). Copie
    explicite (pas copy_data, pour ne pas hériter blocked_by cross-BOM)."""
    Bom = env["mrp.bom"]
    Op = env["mrp.routing.workcenter"]
    # Fallback workcenter/control-type par sous-ensemble si la source ROOT a
    # déjà disparu (re-run sans op sous-BOM — improbable mais robuste).
    Workcenter = env["mrp.workcenter"]
    CT = env["engine.control.type"]
    fallback_wc = {
        "culasse": ("Rectification Culasse", "rectif_culasse"),
        "bloc": ("Rectification", "rectif_bloc"),
    }
    for code, sub in _RECTIF_SUBBOM_TARGETS:
        bom = Bom.search([
            ("company_id", "=", company.id), ("code", "=", code),
        ], limit=1)
        if not bom:
            _logger.warning("[v43] sous-BOM %s introuvable → skip op rectif.",
                            code)
            continue
        already = bom.operation_ids.filtered(
            lambda o: o.engine_is_rectif_op and o.engine_rectif_subassembly == sub
        )
        if already:
            continue  # idempotent
        src = src_by_sub.get(sub)
        if src:
            vals = {
                "bom_id": bom.id,
                "name": src.name,
                "workcenter_id": src.workcenter_id.id,
                "sequence": 100,
                "time_cycle_manual": src.time_cycle_manual,
                "engine_is_rectif_op": True,
                "engine_rectif_subassembly": sub,
                "engine_chariot_dest_at_start": src.engine_chariot_dest_at_start.id,
                "engine_chariot_dest_at_finish": src.engine_chariot_dest_at_finish.id,
                "engine_require_manual_validation_at_finish":
                    src.engine_require_manual_validation_at_finish,
                "engine_require_qc_to_finish": src.engine_require_qc_to_finish,
                "engine_control_type_id": src.engine_control_type_id.id,
                "applicable_to_matching": True,
                "applicable_to_es": False,
                "applicable_to_garantie": True,
            }
        else:
            wc_name, ct_code = fallback_wc.get(sub, (None, None))
            wc = Workcenter.search([
                ("name", "=", wc_name), ("company_id", "=", company.id),
            ], limit=1) if wc_name else Workcenter.browse()
            ct = CT.search([
                ("code", "=", ct_code), ("company_id", "=", company.id),
            ], limit=1) if ct_code else CT.browse()
            if not wc:
                _logger.warning("[v43] pas de workcenter rectif %s → skip %s.",
                                sub, code)
                continue
            vals = {
                "bom_id": bom.id,
                "name": "Rectif %s" % sub,
                "workcenter_id": wc.id,
                "sequence": 100,
                "engine_is_rectif_op": True,
                "engine_rectif_subassembly": sub,
                "engine_require_qc_to_finish": True,
                "engine_control_type_id": ct.id if ct else False,
                "applicable_to_matching": True,
                "applicable_to_es": False,
                "applicable_to_garantie": True,
            }
        Op.create(vals)
        _logger.info("[v43] op rectif %s posée sur sous-BOM %s.", sub, code)


# --------------------------------------------------------------------------
# 3. Kit Vilebrequin : normal → phantom + retrait route Manufacture (D4)
# --------------------------------------------------------------------------
def _flip_vilo_phantom(env, company):
    Bom = env["mrp.bom"]
    bom = Bom.search([
        ("company_id", "=", company.id), ("code", "=", _VILO_BOM_CODE),
    ], limit=1)
    if not bom:
        _logger.warning("[v43] BOM Vilebrequin %s introuvable → skip.",
                        _VILO_BOM_CODE)
        return
    if bom.type != "phantom":
        bom.type = "phantom"
        _logger.info("[v43] BOM %s : %s → phantom (D4).", bom.code, "normal")
    # Retirer la route Manufacture (le kit n'est jamais produit comme tel).
    manuf = env.ref("mrp.route_warehouse0_manufacture", raise_if_not_found=False)
    if manuf:
        for variant in bom.product_tmpl_id.product_variant_ids:
            if manuf in variant.route_ids:
                variant.route_ids = [(3, manuf.id)]
                _logger.info("[v43] route Manufacture retirée de %s.",
                             variant.display_name)


# --------------------------------------------------------------------------
# 4. Chemises hors BOM Short bloc (D3) — bague de bielle conservée
# --------------------------------------------------------------------------
def _remove_chemises_from_bom(env, company):
    Bom = env["mrp.bom"]
    sb = Bom.search([
        ("company_id", "=", company.id), ("code", "=", _SHORT_BLOC_BOM_CODE),
    ], limit=1)
    if not sb:
        _logger.warning("[v43] BOM Short bloc %s introuvable → skip chemises.",
                        _SHORT_BLOC_BOM_CODE)
        return
    chemises = sb.bom_line_ids.filtered(
        lambda l: (l.product_id.default_code or "") == "L3420"
        or "chemise" in (l.product_id.name or "").lower()
    )
    if chemises:
        names = ", ".join(chemises.mapped("product_id.display_name"))
        chemises.unlink()
        _logger.info("[v43] %s ligne(s) chemises retirées de %s (%s). Bague "
                     "de bielle conservée.", len(chemises), sb.code, names)


# --------------------------------------------------------------------------
# 5. Tracking : applique engine.product.tracking.policy + coupe labels lot
# --------------------------------------------------------------------------
def _apply_tracking_policy(env, company):
    Policy = env["engine.product.tracking.policy"]
    policies = Policy.search([("company_id", "in", (company.id, False))])
    flipped = 0
    failed = []
    for pol in policies:
        tmpl = pol.product_template_id
        if not tmpl or not pol.tracking_target:
            continue
        if tmpl.tracking == pol.tracking_target:
            continue
        try:
            tmpl.tracking = pol.tracking_target
            flipped += 1
        except Exception as exc:  # noqa: BLE001
            failed.append("%s (%s)" % (tmpl.display_name, exc))
    _logger.info("[v43] tracking : %s produit(s) flippé(s) selon policy.",
                 flipped)
    if failed:
        _logger.warning("[v43] tracking : %s flip(s) refusé(s) : %s",
                        len(failed), " | ".join(failed))

    # auto_print_lot_labels coupé sur les picking_types OF/MAT (les pièces
    # none n'ont pas de lot → label moot, mais belt-and-suspenders).
    pts = env["stock.picking.type"].search([
        ("company_id", "=", company.id),
        ("sequence_code", "like", "OF/MAT"),
    ])
    n = 0
    for pt in pts:
        if getattr(pt, "auto_print_lot_labels", False):
            pt.auto_print_lot_labels = False
            n += 1
    if n:
        _logger.info("[v43] auto_print_lot_labels coupé sur %s picking_type(s) "
                     "OF/MAT.", n)


# --------------------------------------------------------------------------
# 6. Fix data : engine.control.type mal seedés company 1 → company atelier
# --------------------------------------------------------------------------
def _fix_control_type_company(env, company):
    CT = env["engine.control.type"]
    # Le modèle engine.control.type est spécifique à l'atelier CHECK ENGINE ;
    # tout type hors company atelier est un seed mal ciblé (même bug que
    # engine.report.color §S8). On recible sur la company atelier.
    wrong = CT.search([("company_id", "!=", company.id)])
    if wrong:
        wrong.write({"company_id": company.id})
        _logger.info("[v43] %s engine.control.type recibles sur %s : %s",
                     len(wrong), company.name,
                     ", ".join(wrong.mapped("code")))


def _get_env(cr):
    from odoo.api import Environment
    from odoo import SUPERUSER_ID

    return Environment(cr, SUPERUSER_ID, {})
