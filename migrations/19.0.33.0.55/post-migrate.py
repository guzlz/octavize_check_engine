# -*- coding: utf-8 -*-
"""Post-migrate v19.0.33.0.55 — Force company_id = CHKEN sur tous les
chariots (stock.package) et produits (product.template) existants
sans company.

Décision Augustin 2026-05-25 : l'app CHECK ENGINE est exclusivement
sur la company CHKEN ; tous les chariots du pool atelier et tous les
produits du catalogue doivent y être rattachés. Évite le bruit
multi-company (visibilité accidentelle sur Flat Experts SAS / GmbH)
et les MultiCompanyAccessError au cross-company.

Inventaire avant migration (introspection MCP 2026-05-25) :
- stock.package : 6 records avec company_id=False (chariots vides du
  pool sans quants).
- product.template : 159 records avec company_id=False (catalogue
  entier).

Approche SQL directe (pas ORM) pour :
- éviter les triggers compute lourds sur product.template,
- bypass les ACL multi-company qui empêcheraient l'UPDATE depuis env.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    # 1. Trouve la company engine (CHKEN).
    cr.execute(
        """
        SELECT id FROM res_company
        WHERE engine_workshop_enabled = TRUE
        ORDER BY id ASC
        LIMIT 1
        """
    )
    row = cr.fetchone()
    if not row:
        _logger.warning(
            "[v33.0.55] Aucune res.company avec engine_workshop_enabled=True "
            "trouvée — skip migration company_id.",
        )
        return
    chken_id = row[0]
    _logger.info(
        "[v33.0.55] Engine company détectée : id=%s — migration en cours.",
        chken_id,
    )

    # 2. stock.package : force company_id = CHKEN sur tous les chariots
    # custom (chariot_type IS NOT NULL) sans company.
    cr.execute(
        """
        UPDATE stock_package
        SET company_id = %s
        WHERE company_id IS NULL
          AND chariot_type IS NOT NULL
        RETURNING id, name
        """,
        (chken_id,),
    )
    pkgs = cr.fetchall()
    _logger.info(
        "[v33.0.55] stock.package : %s chariot(s) repointé(s) sur CHKEN : %s",
        len(pkgs), [f"#{i} {n}" for i, n in pkgs],
    )

    # 3. product.template : force company_id = CHKEN sur tous les
    # produits orphelins (company_id IS NULL = produit partagé multi-co).
    # On rattache TOUS les products à CHKEN (décision Augustin :
    # "tous les produits aussi").
    cr.execute(
        """
        UPDATE product_template
        SET company_id = %s
        WHERE company_id IS NULL
        """,
        (chken_id,),
    )
    n_tmpl = cr.rowcount
    _logger.info(
        "[v33.0.55] product.template : %s template(s) repointé(s) sur CHKEN.",
        n_tmpl,
    )

    # Note v19 : product.product.company_id n'est PAS une colonne stockée
    # (c'est un related dynamique vers product_tmpl_id.company_id). Le
    # repointage du template suffit donc pour les variants.
