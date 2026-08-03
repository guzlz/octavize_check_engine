# -*- coding: utf-8 -*-
"""Post-migrate v19.0.38.41.0 — purge 2 types de contrôle parasites.

1. `garantie` (id seedé) : aucun vrai modèle, aucune référence runtime. La
   garantie est portée par engine.warranty.tier + certificat M9 ; le CQ du
   flux GARANTIE réutilise valorisation/rectif/cq_final (= MATCHING). Retiré
   du seed XML + de seeded_codes dans le même commit → is_seeded recalculé à
   False, unlink autorisé.
2. `usinage_diag` (« Diagnostic pièce USINAGE ») : doublon mort de
   `cq_valo_usinage`. Créé par la migration v33.0.64, retiré du seed quand le
   workflow USINAGE a basculé sur cq_valo_usinage (v33.0.109). Plus aucune
   référence. Jamais protégé (is_seeded=False).

Ordre par type : détacher standard_template_id → unlink les modèles rattachés
(control_type_id en ondelete='restrict') → recompute is_seeded → unlink le type.

Le seed des modèles standard de chaque type vit dans la migration 19.0.38.42.0
(séparée pour qu'elle se rejoue sur les bases déjà passées en 38.41.0)."""

import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    ControlType = env["engine.control.type"]
    Template = env["engine.control.template"].with_context(active_test=False)

    for code in ("garantie", "usinage_diag"):
        ctype = ControlType.with_context(active_test=False).search(
            [("code", "=", code)], limit=1,
        )
        if not ctype:
            _logger.info(
                "[v38.41.0] type de contrôle '%s' absent → rien à faire.", code,
            )
            continue

        # 1. Détache le squelette standard (M2o type→template) pour éviter
        #    toute ambiguïté avant unlink des modèles.
        ctype.standard_template_id = False

        # 2. Unlink tous les modèles rattachés (squelette STANDARD + éventuels
        #    vrais modèles). control_type_id est en ondelete='restrict' : sans
        #    ça, l'unlink du type échouerait. Les sections/lignes/options
        #    cascadent au niveau DB (ondelete='cascade').
        tmpls = Template.search([("control_type_id", "=", ctype.id)])
        n_tmpl = len(tmpls)
        if tmpls:
            tmpls.unlink()

        # 3. Recompute is_seeded (garantie n'est plus dans seeded_codes) pour
        #    que la protection unlink() ne raise pas sur valeur stockée stale.
        ctype.invalidate_recordset(["is_seeded"])
        ctype._compute_is_seeded()

        # 4. Unlink le type (retire aussi son ir.model.data xmlid s'il existe).
        ctype.unlink()
        _logger.info(
            "[v38.41.0] type de contrôle '%s' supprimé (+ %s modèle(s) "
            "rattaché(s)).", code, n_tmpl,
        )
