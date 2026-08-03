# -*- coding: utf-8 -*-
"""Post-migrate v19.0.33.0.109 — Seed CQ Valo Usinage + Process Usinage config.

Phase C du plan giggly-kindling-wreath.md.

1. Seed 4 templates `engine.control.template` minimal (Bloc / Culasse /
   Vilebrequin / Général) tous reliés au type `control_type_cq_valo_usinage`.
   Idempotent via search par name. State=draft : l'admin métier remplira
   les sections/lignes de mesures en UI puis activera.

2. Seed 1 config `engine.usinage.process.config` pour Moteur M97.01 avec
   4 lignes (bloc / culasse / vilebrequin / other) chaque ligne pointant
   vers le template CQ + workcenter rectif approprié. Idempotent : skip
   si déjà seedée (lookup par motor_serie_id + company).
"""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


SUBASSEMBLY_DEFS = [
    {
        "key": "bloc",
        "template_name": "CQ Valo Usinage — Bloc moteur",
        "workcenter_code": "RECT-B",
        "category_names": ["Bloc moteur"],
        "name_keywords": "bloc moteur,bloc-moteur,engine block",
        "description": "Rectif Bloc Usinage",
    },
    {
        "key": "culasse",
        "template_name": "CQ Valo Usinage — Culasse",
        "workcenter_code": "RECT-C",
        "category_names": ["Culasse"],
        "name_keywords": "culasse,cylinder head",
        "description": "Rectif Culasse Usinage",
    },
    {
        "key": "vilebrequin",
        "template_name": "CQ Valo Usinage — Vilebrequin",
        "workcenter_code": "RECT-V",
        "category_names": ["Vilebrequin"],
        "name_keywords": "vilebrequin,vilo,crankshaft",
        "description": "Rectif Vilebrequin Usinage",
    },
    {
        "key": "other",
        "template_name": "CQ Valo Usinage — Général",
        "workcenter_code": "RECT-C",  # fallback : Culasse (workcenter par défaut)
        "category_names": [],
        "name_keywords": "",
        "description": "Rectif Générique Usinage",
    },
]


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    # ─── 1. Récupère le type CQ Valo Usinage ───
    cq_type = env.ref(
        "octavize_check_engine.control_type_cq_valo_usinage",
        raise_if_not_found=False,
    )
    if not cq_type:
        _logger.error(
            "[v33.0.109 post] control_type_cq_valo_usinage introuvable. "
            "Le data file XML n'a pas été chargé."
        )
        return

    # ─── 2. Seed les 4 templates CQ minimal (en draft) ───
    Template = env["engine.control.template"]
    templates_by_key = {}
    # Toutes les companies engine-enabled (en pratique 1 = CHKEN).
    engine_companies = env["res.company"].search([
        ("engine_workshop_enabled", "=", True),
    ])
    if not engine_companies:
        _logger.warning(
            "[v33.0.109 post] Aucune company engine_workshop_enabled. "
            "Seed CQ Valo Usinage skippé."
        )
        return

    for company in engine_companies:
        templates_by_key[company.id] = {}
        for sub_def in SUBASSEMBLY_DEFS:
            existing = Template.search([
                ("name", "=", sub_def["template_name"]),
                ("company_id", "=", company.id),
            ], limit=1)
            if existing:
                templates_by_key[company.id][sub_def["key"]] = existing
                continue
            tpl = Template.create({
                "name": sub_def["template_name"],
                "control_type_id": cq_type.id,
                "company_id": company.id,
                "state": "draft",
            })
            templates_by_key[company.id][sub_def["key"]] = tpl
            _logger.info(
                "[v33.0.109 post] Template CQ seedé : %s (id=%s, company=%s).",
                tpl.name, tpl.id, company.name,
            )

    # ─── 3. Seed la config Process Usinage M97.01 ───
    Workcenter = env["mrp.workcenter"]
    ProductCategory = env["product.category"]
    Config = env["engine.usinage.process.config"]
    ConfigLine = env["engine.usinage.process.config.line"]

    # Cherche le motor template M97.01 (par xmlid s'il existe, sinon par nom).
    motor_tmpl = env.ref(
        "octavize_check_engine.product_template_moteur_m97_01",
        raise_if_not_found=False,
    )
    if not motor_tmpl:
        motor_tmpl = env["product.template"].search([
            ("name", "ilike", "M97.01"),
            ("name", "not ilike", "Kit"),
            ("name", "not ilike", "Short"),
        ], limit=1)
    if not motor_tmpl:
        _logger.warning(
            "[v33.0.109 post] Moteur M97.01 introuvable. Seed config "
            "Process Usinage skippé."
        )
        return

    for company in engine_companies:
        # Workcenters de la company.
        wc_by_code = {
            wc.code: wc
            for wc in Workcenter.search([("company_id", "=", company.id)])
        }
        existing_config = Config.search([
            ("motor_serie_id", "=", motor_tmpl.id),
            ("company_id", "=", company.id),
        ], limit=1)
        if existing_config:
            _logger.info(
                "[v33.0.109 post] Config Process Usinage existe déjà pour "
                "%s (company %s).", motor_tmpl.name, company.name,
            )
            continue

        config = Config.create({
            "name": f"Process Usinage {motor_tmpl.name}",
            "motor_serie_id": motor_tmpl.id,
            "company_id": company.id,
        })

        for sub_def in SUBASSEMBLY_DEFS:
            tpl = templates_by_key[company.id].get(sub_def["key"])
            wc = wc_by_code.get(sub_def["workcenter_code"])
            if not tpl or not wc:
                _logger.warning(
                    "[v33.0.109 post] Sub-assembly %s : template ou "
                    "workcenter (%s) introuvable pour company %s. Skip "
                    "cette ligne.",
                    sub_def["key"], sub_def["workcenter_code"], company.name,
                )
                continue
            category_ids = []
            for categ_name in sub_def["category_names"]:
                categ = ProductCategory.search([
                    ("name", "=", categ_name),
                ], limit=1)
                if categ:
                    category_ids.append(categ.id)
            ConfigLine.create({
                "config_id": config.id,
                "sub_assembly": sub_def["key"],
                "category_ids": [(6, 0, category_ids)],
                "name_keywords": sub_def["name_keywords"],
                "cq_template_id": tpl.id,
                "rectif_workcenter_id": wc.id,
                "description": sub_def["description"],
            })

        _logger.info(
            "[v33.0.109 post] Config Process Usinage créée pour %s "
            "(company %s, %s lignes).",
            motor_tmpl.name, company.name, len(config.line_ids),
        )
