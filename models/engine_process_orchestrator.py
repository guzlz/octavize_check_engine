# -*- coding: utf-8 -*-
"""v19.0.37.0.0 (2026-06-01, single-OF) — Service `engine.process.orchestrator`.

Retour au TRUE single-OF : 1 `mrp.production` carrier par dossier (BOM racine
moteur), qui porte TOUS les WO du process (Démontage / Sablage / Rectif×N / Fab)
créés depuis les steps du plan (`engine.process.template.step`) dès la réception
(cf engine.dossier._engine_create_carrier_workorders).

Cet orchestrateur ne crée plus de MO par rôle (le multi-OF — N MO, DAG inter-MO,
MO blanches, kit produit→chariot — est DROPPÉ). Il ne fait plus que l'ACTIVATION
post-Go sur le carrier existant (`activate_after_go`) :
  - annule les WO Rectif optionnels non requis (verdict CQ + signaux opérations) ;
  - assigne `move.workorder_id` aux feuilles rectif (mapping feuille→sous-ensemble
    via `_build_leaf_to_rectif_index`), requis par la reloc racine action_confirm
    et les gates culasse ;
  - peuple `repair_lot_ids` des WO Rectif restants depuis les verdicts CQ.

Conserve la résolution du plan (`_resolve_template`) et la logique
d'optionnalité (verdicts + signaux) commune au métier.
"""
import logging

from odoo import models

_logger = logging.getLogger(__name__)

# Rôles de step qui portent un WO Rectif sur le carrier.
_RECTIF_STEP_ROLES = (
    "rectif_culasse_b1",
    "rectif_culasse_b2",
    "rectif_bloc",
    "rectif_vilo",
    "rectif_autre",
)

# Sous-ensemble (product_target de l'étape) → mode rectif porté par le
# product.template ancêtre (engine_rectif_mode). Sert au mode d'activation
# 'verdict_rectif' : l'étape est créée si une pièce de ce sous-ensemble a
# reçu le verdict « à réparer » au CQ valorisation.
_PRODUCT_TARGET_TO_MODE = {
    "subassembly_kit_bloc": "bloc",
    "subassembly_kit_culasse_b1": "culasse",
    "subassembly_kit_culasse_b2": "culasse",
    "subassembly_kit_vilo": "vilebrequin",
}

# step_role rectif → engine_rectif_mode (porté par le product.template ancêtre).
# Sert au mapping move.workorder_id (feuille → sous-ensemble) au Go.
_RECTIF_ROLE_TO_MODE = {
    "rectif_bloc": "bloc",
    "rectif_culasse_b1": "culasse",
    "rectif_culasse_b2": "culasse",
    "rectif_vilo": "vilebrequin",
}

# v19.0.37.0.23 (design kits NORMAL, MULTI-SÉRIE) — step_role rectif →
# (engine_rectif_mode, xmlid valeur d'attribut « Banc Culasse »). PLUS de code
# BOM string hardcodé M97.01 : on distingue Banc 1 ↔ Banc 2 par l'attribut
# variante « Banc Culasse » (attr id 22), ce que le mode 'culasse' seul (partagé
# B1/B2) ne permet pas. Bloc = pas de banc (None). Le KIT précis est résolu en
# croisant le mode + le banc sur les move_raw du carrier (= kits du moteur RÉEL
# du dossier, toute série), au lieu d'un code BOM figé sur M97.01.
_RECTIF_ROLE_TO_KIT_MODE_BANK = {
    "rectif_bloc": ("bloc", None),
    "rectif_culasse_b1": ("culasse", "octavize_check_engine.pav_position_gauche"),
    "rectif_culasse_b2": ("culasse", "octavize_check_engine.pav_position_droite"),
}


class EngineProcessOrchestrator(models.AbstractModel):
    _name = "engine.process.orchestrator"
    _description = "Orchestrateur du cycle atelier (activation post-Go single-OF)"

    # ─────────────────────── Mapping kit produit → WO Rectif ────────────────────

    def _engine_kit_product_by_wo(self, rectif_wos):
        """v19.0.37.0.23 (MULTI-SÉRIE) — retourne {kit product.id → mrp.workorder}
        pour les WO Rectif Culasse B1/B2 / Bloc, en résolvant le KIT précis de
        chaque WO via son step_role → (mode, banc) croisé avec les move_raw du
        CARRIER (= les kits du moteur RÉEL du dossier, toute série).

        Distingue Banc 1 (kit 386 sur M97.01) / Banc 2 (387) / Bloc (954) par
        l'attribut variante « Banc Culasse » (xmlid), au lieu d'un code BOM string
        figé M97.01. Résultat identique sur M97.01, mais fonctionne pour toute
        série dont la BOM porte des kits engine_rectif_mode + attribut banc.
        """
        Product = self.env["product.product"]

        def _bank_pav(xmlid):
            return (
                self.env.ref(xmlid, raise_if_not_found=False) if xmlid else False
            )

        def _has_bank(product, bank_pav):
            # Robuste : pas de banc attendu (Bloc) → match d'office.
            if not bank_pav:
                return True
            return bank_pav in product.product_template_attribute_value_ids.product_attribute_value_id

        result = {}
        for wo in rectif_wos:
            if not wo.is_rectif_workorder:
                continue
            # v19.0.37.11.0 (cluster refonte) — spec kit op-aware (op routing
            # d'abord via _engine_rectif_kit_spec, fallback step). Sans ça, les WO
            # générés nativement du routing (operation_id, sans step) ne mappaient
            # pas leur kit → repair_lots jamais assignés → rectif non démarrable.
            spec = wo._engine_rectif_kit_spec()
            if not spec:
                continue
            mode, bank_xmlid = spec
            bank_pav = _bank_pav(bank_xmlid)
            kit = Product

            # 1. Kit RÉEL du dossier : move_raw du carrier (mode + banc).
            carrier = wo.refurbish_order_id
            if carrier:
                kit_moves = carrier.move_ids.filtered(
                    lambda m: m.state not in ("cancel",)
                    and m.product_id.product_tmpl_id.engine_rectif_mode == mode
                    and _has_bank(m.product_id, bank_pav)
                )
                kit = kit_moves[:1].product_id

            # 2. Fallback (carrier sans move kit) : variant par mode + banc.
            if not kit:
                candidates = Product.search([("engine_rectif_mode", "=", mode)])
                for product in candidates:
                    if _has_bank(product, bank_pav):
                        kit = product
                        break

            if kit:
                result[kit.id] = wo
        return result

    # ──────────────────────────────── Entrée publique ──────────────────────────

    def activate_after_go(self, dossier):
        """v19.0.37.0.0 (single-OF) — Active le process sur le carrier au Go client.

        a. résout le plan, les modes rectif requis (verdicts) et les signaux
           opérations cochés.
        b. récupère le carrier (MO active) + sa BOM moteur racine.
        c. annule les WO Rectif OPTIONNELS dont le step est désactivé (signal ou
           absence de verdict) — sans annuler le carrier (skip_mo_check).
        d. assigne move.workorder_id aux feuilles rectif des WO restants.
        e. peuple repair_lot_ids des WO Rectif restants.

        Idempotent. Ne crée plus aucune MO.

        Returns:
            engine.refurbish.order: le carrier (ou recordset vide si aucun).
        """
        Production = self.env["engine.refurbish.order"]
        if not dossier:
            return Production
        # Carrier = OF refurbish actif du dossier.
        # v19.0.38.256.0 — via _engine_carrier_ofs : production_ids id desc →
        # un [:1] brut pouvait retourner un SOUS-OF rectif comme « carrier ».
        carrier = dossier._engine_carrier_ofs().filtered(
            lambda p: p.state not in ("done", "cancel")
        )[:1]
        if not carrier:
            _logger.info(
                "[orchestrator] activate_after_go : aucun carrier actif pour "
                "le dossier %s — skip.", dossier.ref or dossier.id,
            )
            return Production
        # v19.0.38.24.0 (drop mrp) — le dispatch des verdicts rectif (annulation
        # des opérations rectif OPTIONNELLES vides + peuplement repair_lot_ids +
        # survivantes → ready) est porté par l'OF refurbish lui-même
        # (_engine_dispatch_repair_verdicts), exécuté à la validation du CQ
        # valorisation. On le re-déclenche ici au Go par sécurité (idempotent).
        # Plus aucun accès mrp.workorder (operation_id / engine_* /
        # move.workorder_id) : les helpers legacy ci-dessus ne sont plus appelés
        # sur le chemin refurbish.
        carrier._engine_dispatch_repair_verdicts()
        # v19.0.38.165.0 (Inc 3B core) / v19.0.38.172.0 (généralisé) — La RECTIF/
        # ASSEMBLAGE de TOUT sous-ensemble rectifiable (culasse 386/387 ; après
        # bascule data : bloc / vilebrequin) sort de l'inline carrier vers des
        # SOUS-OF dédiés (1 par sous-ensemble), tirés ICI au Go pour les flux qui
        # démontent le moteur client. Owner + dossier + flux hérités du carrier.
        # Idempotent (skip si déjà créés). La fab carrier est gatée tant que ces
        # sous-OF ne sont pas `done` (gate cascade dans
        # engine_refurbish_operation._engine_start_blocking_reason). ES s'arrête au
        # sablage (rectif reprise par la fab magasin) et usinage n'a pas de
        # sous-ensemble assemblé → on ne crée des sous-OF que pour matching /
        # garantie. magasin_batch (make-to-stock) ne passe pas par le Go dossier.
        # RÉTRO-COMPAT : tant que bloc/vilo sont phantom, seule la culasse (normal
        # série) génère un sous-OF → comportement inchangé.
        if carrier.workflow_type in ("matching", "garantie"):
            carrier._engine_create_rectif_subofs()
        elif carrier.workflow_type == "es":
            # ÉCHANGE STANDARD : au Go, CHKEN acquiert le moteur du client (reprise)
            # → bascule owner client → CHKEN sur les pièces du dossier (entrée stock
            # ES au coût de recond). Re-greffe de l'ancien engine_es_owner_switch
            # (cf règle Augustin 2026-06-09 : owner=client seulement matching/garantie/
            # usinage). ES ne crée pas de sous-OF rectif (rectif reprise par la fab
            # magasin depuis le stock recond).
            self.env["engine.stock.flow"].switch_es_owner_to_company(carrier)
        return carrier
