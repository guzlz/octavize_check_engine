# -*- coding: utf-8 -*-
"""v19.0.36.60.0 (2026-05-31) — Forfaits variantés par code moteur (natif).

Bascule la tarification MATCHING/ES vers le 100% natif Odoo (décision Augustin
2026-05-31, architecture A) :

  1. Ajoute l'attribut natif "Code Moteur Porsche" (134 valeurs) aux templates
     forfait Reconditionnement (MATCHING) et Échange Standard (ES) + au nouveau
     produit Montage → Odoo génère 1 variante de forfait par code moteur.
  2. Migre les prix de l'ancienne matrice inerte `engine.tariff` vers des items
     `product.pricelist.item` AU NIVEAU VARIANTE dans les pricelists natives
     BtoB / BtoC (prix B2B / B2C séparés, HT).
  3. Re-route les lignes de devis par défaut (`engine.quotation.default.line`)
     vers la résolution dynamique `forfait_motor_code` (la variante de forfait
     dont le code = le moteur du dossier).

Ce pass est CONSTRUCTIF. Le drop d'`engine.tariff` + `engine_partner_segment`
se fait dans un pass ultérieur, APRÈS vérification que les prix sont bien passés
dans les pricelists (Règle B : ne pas détruire la source avant de confirmer la
cible).

Hypothèse explicite (à valider par Augustin) : le prix recond b2b/b2c de la
matrice s'applique à l'identique au Forfait MATCHING et au Forfait ES. Le
montage est porté en TTC dans la matrice (colonne unique, pas de split B2B/B2C)
→ reporté tel quel dans les deux pricelists, à ajuster côté taxes si besoin.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

ATTR_NAME = "Code Moteur Porsche"


def _motor_code_from_variant(variant):
    """Code moteur normalisé depuis une variante moteur (= valeur d'attribut).

    Priorité au default_code (ex 'M48.50') ; fallback sur le nom du
    template sans le préfixe 'Moteur ' (ex 'Moteur M97.01' -> 'M97.01',
    'Moteur 930.20 - 3,2L' -> '930.20 - 3,2L').
    """
    if not variant:
        return False
    if variant.default_code:
        return variant.default_code.strip()
    name = (variant.name or variant.product_tmpl_id.name or "").strip()
    if name.lower().startswith("moteur "):
        name = name[len("moteur "):].strip()
    return name or False


def _ensure_attribute_line(env, tmpl, attribute):
    """Garantit que `tmpl` porte l'attribut (toutes ses valeurs) + régénère."""
    value_ids = attribute.value_ids.ids
    line = tmpl.attribute_line_ids.filtered(lambda l: l.attribute_id == attribute)
    if line:
        line.write({"value_ids": [(6, 0, value_ids)]})
    else:
        env["product.template.attribute.line"].create({
            "product_tmpl_id": tmpl.id,
            "attribute_id": attribute.id,
            "value_ids": [(6, 0, value_ids)],
        })
    # En migration (pas d'onchange) : forcer la création des variantes.
    tmpl._create_variant_ids()


def _forfait_variant(tmpl, code):
    """Variante active du forfait dont la valeur d'attribut == code."""
    if not tmpl or not code:
        return None
    match = tmpl.product_variant_ids.filtered(
        lambda v: code in v.product_template_attribute_value_ids.mapped("name")
    )
    return match[:1]


def _set_price(pricelist, variant, price):
    """Upsert d'un item pricelist prix fixe au niveau variante."""
    if not pricelist or not variant or not price:
        return
    Item = variant.env["product.pricelist.item"]
    item = Item.search([
        ("pricelist_id", "=", pricelist.id),
        ("applied_on", "=", "0_product_variant"),
        ("product_id", "=", variant.id),
    ], limit=1)
    vals = {"compute_price": "fixed", "fixed_price": price}
    if item:
        item.write(vals)
    else:
        Item.create(dict(
            vals,
            pricelist_id=pricelist.id,
            applied_on="0_product_variant",
            product_id=variant.id,
        ))


def _ensure_montage(env, company):
    """Crée le produit service Montage (xmlid stable) si absent."""
    data = env.ref(
        "octavize_check_engine.product_service_montage_product_template",
        raise_if_not_found=False,
    )
    if data:
        return data
    categ = env.ref(
        "octavize_check_engine.category_engine_services",
        raise_if_not_found=False,
    )
    tmpl = env["product.template"].create({
        "name": "Montage moteur",
        "default_code": "SVC-MONTAGE",
        "type": "service",
        "list_price": 0.0,
        "invoice_policy": "order",
        "sale_ok": True,
        "purchase_ok": False,
        "company_id": company.id if company else False,
        "categ_id": categ.id if categ else False,
    })
    env["ir.model.data"].create({
        "module": "octavize_check_engine",
        "name": "product_service_montage_product_template",
        "model": "product.template",
        "res_id": tmpl.id,
        "noupdate": True,
    })
    return tmpl


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})

    attribute = env["product.attribute"].search([("name", "=", ATTR_NAME)], limit=1)
    if not attribute:
        _logger.warning("[60.0] attribut '%s' introuvable — skip migration prix.", ATTR_NAME)
        return

    f_match = env.ref(
        "octavize_check_engine.product_service_reconditionnement_product_template",
        raise_if_not_found=False,
    )
    f_es = env.ref(
        "octavize_check_engine.product_service_reprise_moteur_product_template",
        raise_if_not_found=False,
    )

    company = env["res.company"].search([("engine_workshop_enabled", "=", True)], limit=1)
    if not company and f_match:
        company = f_match.company_id

    montage = _ensure_montage(env, company)

    # 1. Forfaits variantés par code moteur ----------------------------------
    for tmpl in [t for t in (f_match, f_es, montage) if t]:
        _ensure_attribute_line(env, tmpl, attribute)
        _logger.info("[60.0] %s : %s variantes.", tmpl.name, len(tmpl.product_variant_ids))

    # 2. Prix B2B / B2C par variante (depuis engine.tariff) ------------------
    plc = env["product.pricelist"].search(
        [("name", "=", "BtoC"), ("company_id", "=", company.id if company else False)], limit=1)
    plb = env["product.pricelist"].search(
        [("name", "=", "BtoB"), ("company_id", "=", company.id if company else False)], limit=1)

    # Purge des anciens items niveau template sur les forfaits (remplacés par
    # des items niveau variante).
    tmpl_ids = [t.id for t in (f_match, f_es) if t]
    if tmpl_ids:
        env["product.pricelist.item"].search([
            ("applied_on", "=", "1_product"),
            ("product_tmpl_id", "in", tmpl_ids),
        ]).unlink()

    Tariff = env["engine.tariff"] if "engine.tariff" in env else None
    migrated = 0
    if Tariff is not None:
        for tariff in Tariff.search([]):
            code = _motor_code_from_variant(tariff.engine_variant_id)
            if not code:
                continue
            v_match = _forfait_variant(f_match, code)
            v_es = _forfait_variant(f_es, code)
            v_mont = _forfait_variant(montage, code)
            if v_match:
                _set_price(plc, v_match, tariff.b2c_price_excl_tax)
                _set_price(plb, v_match, tariff.b2b_price_excl_tax)
            if v_es:
                _set_price(plc, v_es, tariff.b2c_price_excl_tax)
                _set_price(plb, v_es, tariff.b2b_price_excl_tax)
            if v_mont and tariff.montage_price_incl_tax:
                _set_price(plc, v_mont, tariff.montage_price_incl_tax)
                _set_price(plb, v_mont, tariff.montage_price_incl_tax)
            migrated += 1

    # 3. Re-route des lignes de devis par défaut ----------------------------
    QLine = env["engine.quotation.default.line"]
    if f_match:
        for line in QLine.search([("type_OF", "=", "MATCHING")]):
            line.write({
                "product_source": "forfait_motor_code",
                "product_id": f_match.product_variant_ids[:1].id,
            })
    if f_es:
        for line in QLine.search([("type_OF", "=", "ES"), ("product_source", "=", "fixed")]):
            line.write({
                "product_source": "forfait_motor_code",
                "product_id": f_es.product_variant_ids[:1].id,
            })

    _logger.info(
        "[60.0] forfaits variantés + %s tarifs migrés vers pricelists BtoB/BtoC.",
        migrated,
    )
