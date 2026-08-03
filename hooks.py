# Part of Odoo. See LICENSE file for full copyright and licensing details.

import logging

_logger = logging.getLogger(__name__)

# Module name for xml_ids
MODULE = "octavize_check_engine"


def _post_init_engine_stock(env):
    """Post-init hook: générer la configuration stock moteur pour toutes les compagnies.

    - Crée/complète les emplacements moteurs (réparation / reconditionné) par compagnie.
    - Crée/complète les types de picking moteurs par entrepôt principal de chaque compagnie.
    """
    companies = env["res.company"].search([])
    if not companies:
        _logger.info("No company found for engine stock configuration.")
        return

    companies._create_engine_stock_config()
    # v19.0.38.143.0 (Augustin, refonte 2026-06-08) — la réception 2-étapes
    # (v38.116) est ABANDONNÉE : elle basculait l'entrepôt en two_steps, ce qui
    # attrapait aussi la réception MOTEUR (REC-MOT) et bloquait le moteur en
    # « Réception » (démontage impossible). On reste en ONE_STEP (décision
    # verrouillée chariot-immobile → owner). L'appel à
    # _engine_ensure_two_step_reception() est donc retiré. Voir migration
    # 19.0.38.143.0 (repasse les entrepôts moteur restés en two_steps→one_step).
    _logger.info(
        "Engine stock post_init: engine stock configuration generated/updated for %s companies.",
        len(companies),
    )


def _post_init_rename_workcenter(env):
    """Rename workcenter 'Diagnostique moteur' to 'Démontage'.

    The XML data has noupdate=1 so the rename must be done programmatically.
    The XML ID stays workcenter_diagnostic_moteur for backward compatibility.
    """
    workcenter = env.ref(
        "octavize_check_engine.workcenter_diagnostic_moteur",
        raise_if_not_found=False,
    )
    if workcenter and workcenter.code != "DEMO":
        workcenter.write({
            "name": "Disassembly",
            "code": "DEMO",
        })
        _logger.info("Workcenter renamed: 'Diagnostique moteur' -> 'Disassembly' (code: DEMO)")


def _post_init_update_document_triggers(env):
    """v3.11.17 (2026-05-09) : no-op après drop engine.statut.metier.

    Les triggers vivent désormais sur engine.document.template.trigger_dossier_state
    (Char) et sont seedés directement par data/engine_document_templates_data.xml
    avec les codes engine.dossier.state. Plus besoin de back-fill ici.
    """
    return


def _post_init_enable_packages_group(env):
    """Active "Packages" (stock.group_tracking_lot) sur tous les internal users.

    Plan 01 Matching §3.3 : les chariots matching reposent sur
    stock.quant.package. Le réglage "Packages" doit donc être activé pour
    que la fonctionnalité Odoo soit disponible (visible dans Inventory).
    Idempotent : (4, id) ajoute l'utilisateur sans doublon si déjà présent.
    """
    group = env.ref("stock.group_tracking_lot", raise_if_not_found=False)
    if not group:
        _logger.warning("stock.group_tracking_lot not found, skipping.")
        return
    internal_users = env["res.users"].search([("share", "=", False)])
    if not internal_users:
        return
    # Odoo 19 a renommé les champs M2M users/groups. group_ids = champ
    # writable (ce qui nous intéresse) ; all_group_ids = readonly computed.
    User = env["res.users"]
    if "group_ids" in User._fields:
        user_groups_field = "group_ids"
    else:
        user_groups_field = None
        for fname, f in User._fields.items():
            if f.type == "many2many" and f.comodel_name == "res.groups" and not f.readonly:
                user_groups_field = fname
                break
    if not user_groups_field:
        _logger.warning("No writable M2M field on res.users -> res.groups, skipping.")
        return
    for user in internal_users:
        user.sudo().write({user_groups_field: [(4, group.id)]})
    _logger.info(
        "Packages (stock.group_tracking_lot) enabled for %s internal users.",
        len(internal_users),
    )


def _post_init_fix_montf_code(env):
    """v3.11.17 (2026-05-09) : no-op après drop engine.statut.metier."""
    return


def _post_init_engine_magasin(env):
    """Plan 06 Magasin - Job 1 : configuration magasin par societe.

    Cree l'emplacement 'Pieces neuves a controler' (flag
    is_engine_reception_check_location) pour chaque societe. Idempotent.
    """
    companies = env["res.company"].search([])
    if not companies:
        return
    companies._create_engine_magasin_config()
    _logger.info(
        "Engine magasin post_init: configuration applied for %s companies.",
        len(companies),
    )


# =====================================================================
# Sprint 14 P0 J5 (Augustin 2026-04-29) — Catalogue M97 sous-ensembles
# =====================================================================
# Décision Augustin : Option 1 simple — variants moteur (M97.01, M97.02…)
# + sous-ensembles physiques BL/CU/VL/IM/PI variantés sur le même
# attribute "Engine Code" + 1 BOM principale par moteur (variante-aware
# via bom_product_template_attribute_value_ids sur les bom_lines).
#
# Pour M97.01 (J5), on seed :
#   - attributes Position (gauche/droite) + Cylindre (1..8)
#   - 5 product.template sous-ensembles (Bloc, Culasse, Vilebrequin,
#     IMS, Piston) avec leurs attribute_lines + variantes M97.01
#   - 11 nouvelles bom_lines sur la BOM-M97-ENGINE existante
#     (bom_m97_engine xmlid) ciblant la variante M97.01 via
#     bom_product_template_attribute_value_ids.
#
# Idempotent : tout passe par xmlids ir.model.data.
# =====================================================================


def _ensure_imd(env, xmlid_suffix, model, vals=None, search_domain=None):
    """Crée (ou récupère) un record + son ir.model.data idempotent via xmlid.

    :param env: odoo Environment
    :param xmlid_suffix: suffix xmlid (sans le module)
    :param model: nom du modèle Odoo
    :param vals: dict de valeurs pour la création si record non existant.
                 None = ne pas créer, juste lookup.
    :param search_domain: domain de fallback pour récupérer un record déjà
                          présent en base mais sans xmlid (cas BOM existante
                          sur staging). Si trouvé, on attache l'ir.model.data
                          au record existant.
    :return: (record, created_bool)
    """
    Imd = env["ir.model.data"]
    existing = Imd.search([
        ("module", "=", "octavize_check_engine"),
        ("name", "=", xmlid_suffix),
        ("model", "=", model),
    ], limit=1)
    if existing:
        rec = env[model].browse(existing.res_id)
        if rec.exists():
            return rec, False
        # IMD orpheline -> on la supprime, on retombera sur la suite
        existing.unlink()
    # Fallback : récupérer un record existant via search_domain et y
    # attacher l'xmlid (cas BOM-M97-ENGINE déjà en base)
    if search_domain:
        rec = env[model].search(search_domain, limit=1)
        if rec:
            Imd.create({
                "module": "octavize_check_engine",
                "name": xmlid_suffix,
                "model": model,
                "res_id": rec.id,
                "noupdate": True,
            })
            return rec, False
    if vals is None:
        return env[model].browse(), False
    rec = env[model].create(vals)
    Imd.create({
        "module": "octavize_check_engine",
        "name": xmlid_suffix,
        "model": model,
        "res_id": rec.id,
        "noupdate": True,
    })
    return rec, True


def _post_init_engine_manual(env):
    """v3.18.10 (2026-05-11) — création du singleton engine.manual.

    Le PDF lui-même N'EST PAS pré-généré ici car wkhtmltopdf essaie de
    fetcher des assets HTTP (CSS/JS) et le serveur Odoo est down pendant
    le post_init / post-migrate → deadlock 5+ min. La génération PDF est
    paresseuse : déclenchée au premier accès UI via
    `_get_or_create_singleton`, quand le serveur HTTP répond.
    """
    try:
        env["engine.manual"].search([], limit=1) or env["engine.manual"].create({})
    except Exception as e:
        _logger.warning(
            "engine.manual : échec création singleton au post_init : %s.", e,
        )


def _post_init_pin_first_in_apps(env):
    """v19.0.29.0.0 — force sequence=1 pour apparaître en haut de la liste Apps.

    Le menu "Apps" trie par (sequence ASC, name ASC). La valeur par défaut
    est 100 ; on met 1 pour passer devant toutes les autres apps natives.
    """
    module = env.ref(
        "base.module_octavize_check_engine", raise_if_not_found=False,
    )
    if module:
        module.sequence = 1
        _logger.info(
            "Module octavize_check_engine épinglé en tête de la liste Apps (sequence=1)."
        )


# v19.0.38.41.0 — mapping xmlid type de contrôle -> payload JSON figé (structure
# + tolérances, PIÈCES VIDES) pour seeder le modèle standard de CHAQUE type, à
# l'image de ce qui existait pour Valorisation. Réutilisé par les migrations de
# backfill (38.42.0 : les 6 premiers ; 38.44.0 : usinage).
# v19.0.38.44.0 — cq_valo_usinage ajouté : standard simple = commentaires libres
# non rattachés à des produits (État de la pièce / Réparation à faire / Temps).
STANDARD_CONTROL_PAYLOADS = {
    "control_type_valorisation": "standard_valorisation_payload.json",
    "control_type_cq_post_sablage": "standard_cq_post_sablage_payload.json",
    "control_type_rectif_vilebrequin": "standard_rectif_vilebrequin_payload.json",
    "control_type_rectif_culasse": "standard_rectif_culasse_payload.json",
    "control_type_rectif_bloc": "standard_rectif_bloc_payload.json",
    "control_type_cq_final": "standard_cq_final_payload.json",
    "control_type_cq_valo_usinage": "standard_cq_valo_usinage_payload.json",
}


def _seed_standard_control(env, type_xmlid, payload_filename):
    """v19.0.38.41.0 — Restaure la structure figée (PIÈCES VIDES) dans le modèle
    standard du type de contrôle `type_xmlid`, SI ce standard est encore vide.

    Idempotent + comportement « noupdate » : si le standard a déjà des sections
    (réinstall / upgrade / client ayant déjà édité), on ne touche à RIEN — les
    modifications du client survivent aux mises à jour. Les pièces restent à
    renseigner par l'admin (le standard porte la structure, pas les produits).

    Retourne True si une structure a été restaurée."""
    import json
    from odoo.tools import file_open

    ctype = env.ref(
        "octavize_check_engine.%s" % type_xmlid, raise_if_not_found=False,
    )
    if not ctype:
        return False
    ctype._ensure_standard_template()
    std = ctype.standard_template_id
    if not std or std.section_ids:
        return False
    try:
        with file_open(
            "octavize_check_engine/data/%s" % payload_filename, "r",
        ) as f:
            payload = json.load(f)
    except Exception:
        _logger.exception(
            "Seed standard '%s' : lecture du payload JSON échouée.", type_xmlid,
        )
        return False
    for root in payload:
        std.restore_subtree(root)
    _logger.info(
        "Seed standard '%s' : structure restaurée (%s section(s) racine, "
        "pièces vides).", type_xmlid, len(payload),
    )
    return True


def _post_init_seed_standard_controls(env):
    """v19.0.38.41.0 — Seed du modèle standard de CHAQUE type de contrôle
    (structure figée JSON, pièces vides) si vide. Cf STANDARD_CONTROL_PAYLOADS."""
    for type_xmlid, payload_filename in STANDARD_CONTROL_PAYLOADS.items():
        _seed_standard_control(env, type_xmlid, payload_filename)


def _post_init_engine_core(env):
    """Hook post-init agrégé pour le module octavize_check_engine.

    Porsche engines + variants are no longer seeded here (business data).
    Use tools/import_scripts/ after install.
    """
    _post_init_engine_stock(env)
    _post_init_engine_magasin(env)
    _post_init_rename_workcenter(env)
    _post_init_fix_montf_code(env)
    _post_init_update_document_triggers(env)
    _post_init_enable_packages_group(env)
    # Nomenclatures (BOM) moteur : PLUS seedées par le code (décision Augustin
    # 2026-06-06). Go-live = transfert de base de données ; ensuite le client
    # remplit ses BOM en autonomie via le MCP, guidé par le `help` des champs
    # engine.bom / engine.bom.line / engine.bom.operation (cf MODELS). Le module
    # ne fournit que les MODÈLES + le guidage, pas les données.
    # v3.18.9 (2026-05-11) — pré-génération PDF manuel (cache ir.attachment).
    _post_init_engine_manual(env)
    # v19.0.29.0.0 — Octavize CHECK ENGINE pinned first in Apps list.
    _post_init_pin_first_in_apps(env)
    # v19.0.38.32.0 — seed du standard Valorisation (structure figée JSON,
    # pièces vides) dans le standard du type, si vide. Après les types.
    _post_init_seed_standard_controls(env)
    # v3.18.4 (2026-05-11) — toutes les fonctions de seed quality.point /
    # quality.check / worksheet.template / BOMs Usinage liées au moteur
    # Quality natif ont été supprimées (cf paliers v3.18.0→v3.18.4). Le
    # futur moteur custom engine.control.* reprendra ces seeds dans des
    # hooks dédiés.
