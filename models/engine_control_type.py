# -*- coding: utf-8 -*-
"""v3.23-z (2026-05-15) — modèle engine.control.type (Type de contrôle).

Remplace la Selection `phase` sur engine.control.template (qui ne permettait
pas de sequence pour ordonner les colonnes kanban). Char code + Char name +
Integer sequence (admin éditable).

v3.24-n (2026-05-15) : devient AUSSI le porteur du service de facturation
Rectif via repair_service_product_id (cf v3.24-m), et la cible du snapshot
sur engine.control.template.product_group.rectif_control_type_id (rename de
l'ancien rectif_operation_id qui pointait vers engine.workorder.operation).
Le catalogue Flat (engine.workorder.operation) est complètement supprimé.

Les 7 types standard sont seedés via data XML
(data/engine_control_type_data.xml). L'admin peut en ajouter, archiver,
ou réordonner via UI Configuration.
"""
from odoo import _, api, fields, models


class EngineControlType(models.Model):
    _name = "engine.control.type"
    _description = "Type de contrôle (catégorie de modèle de contrôle)"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    code = fields.Char(
        required=True,
        index=True,
        help="Code technique unique (utilisé dans le code Python pour "
             "différencier les comportements métier par type de contrôle).",
    )
    sequence = fields.Integer(
        default=10,
        help="Ordre d'affichage dans les vues kanban + listes.",
    )
    description = fields.Text(
        translate=True,
        help="Description fonctionnelle du type de contrôle, affichée dans "
             "la form template pour rappeler à l'admin le rôle de ce type.",
    )
    # v19.0.38.30.0 — Modèle standard (squelette) porté par le TYPE. Créer un
    # nouveau modèle de ce type recopie automatiquement la structure du standard
    # (cf engine.control.template.create / _populate_from_type_standard).
    standard_template_id = fields.Many2one(
        "engine.control.template",
        string="Modèle standard",
        domain="[('is_standard', '=', True)]",
        help="Squelette recopié automatiquement à la création de tout "
             "nouveau modèle de ce type. Éditable via « Configurer le modèle "
             "standard ».",
    )
    # v3.24-b (2026-05-15) : drive le comportement métier du contrôle.
    verdict_on_lines = fields.Boolean(
        string="Verdict produits sur les lignes",
        default=False,
        help=(
            "Coché (diagnostic) : on rend un verdict keep/repair/replace par "
            "pièce, qui pilote stock et devis (replace = ligne produit, "
            "repair = service rectif, keep = rien + annule la rectif). "
            "Décoché (rapport rectif) : contrôles visuels/mesures sans verdict "
            "ni impact devis."
        ),
    )
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company",
        string="Société",
        default=lambda self: self.env.company,
        index=True,
    )

    # ──────────────────────────────────────────────────────────────────
    # DÉCLENCHEMENT — v19.0.38.68.0 : règle HARDCODÉE (non configurable).
    # Le mapping étape→type de contrôle est FIXE pour le métier Check Engine
    # (il ne changera pas) → inutile et piégeux de l'exposer en config. La
    # règle vit en dur dans `_for_operation` (par `code`). Aucun champ
    # trigger/flux sur le type : un type = sa checklist + son mode + (valo)
    # son service de facturation.
    # ──────────────────────────────────────────────────────────────────
    # v3.24-m (2026-05-15) : service produit facturé sur le devis quand un
    # produit verdict=repair tombe sur ce type de contrôle.
    # v3.24-n (2026-05-15) : devient l'unique source de vérité (catalogue
    # engine.workorder.operation.service_product_id supprimé).
    repair_service_product_id = fields.Many2one(
        "product.product",
        string="Service réparation",
        # v19.0.38.71.0 — ondelete=restrict : on ne peut PAS supprimer le produit
        # service « rectif pièce » tant qu'un type de contrôle s'en sert pour
        # facturer les verdicts=repair (garde-fou DB + message clair via
        # product.product.unlink). Avant : set null silencieux = facturation cassée.
        ondelete="restrict",
        domain="[('sale_ok', '=', True), ('type', '=', 'service')]",
        help="Service ajouté au devis (1 ligne par pièce) pour chaque verdict "
             "« à réparer » à la validation de la session. Utilisé par le type "
             "Valorisation, qui alimente le devis.",
    )

    # v3.24-o (2026-05-15) : protection des 7 types seedés via XML data.
    # Les types créés par l'admin (sans xmlid octavize_check_engine) restent
    # éditables/supprimables librement. Drive readonly sur code + invisible
    # sur boutons archiver/supprimer.
    is_seeded = fields.Boolean(
        compute="_compute_is_seeded",
        store=True,
        help="True pour les 7 types standard seedés via data XML. Code "
             "verrouillé et suppression bloquée pour ces records.",
    )

    @api.depends("code")
    def _compute_is_seeded(self):
        # v19.0.38.41.0 — type "garantie" droppé (cf data XML + migration
        # 19.0.38.41.0).
        # v19.0.38.43.0 — "cq_valo_usinage" ajouté : c'est bien un type standard
        # seedé via data XML (ribbon "Type standard" + protection code/unlink).
        seeded_codes = {
            "valorisation", "cq_post_sablage",
            "rectif_bloc", "rectif_culasse", "rectif_vilebrequin",
            "cq_final", "cq_valo_usinage",
        }
        for t in self:
            t.is_seeded = t.code in seeded_codes

    def unlink(self):
        seeded = self.filtered("is_seeded")
        if seeded:
            from odoo.exceptions import UserError
            raise UserError(_(
                "Impossible de supprimer un type de contrôle standard : "
                "%(names)s. Vous pouvez l'archiver à la place via le menu "
                "Action > Archiver.",
                names=", ".join(seeded.mapped("name")),
            ))
        return super().unlink()

    def write(self, vals):
        # v3.24-o : protection code des types standard. Ne raise QUE si la
        # valeur change réellement (sinon le data XML qui re-écrit la même
        # valeur au load module ferait planter l'upgrade).
        if "code" in vals:
            seeded_changed = self.filtered(
                lambda t: t.is_seeded and t.code != vals["code"]
            )
            if seeded_changed:
                from odoo.exceptions import UserError
                raise UserError(_(
                    "Impossible de modifier le code d'un type de contrôle "
                    "standard : %(names)s.",
                    names=", ".join(seeded_changed.mapped("name")),
                ))
        return super().write(vals)

    _code_uniq = models.Constraint(
        "unique(code)",
        "Le code de type de contrôle doit être unique.",
    )

    @api.model
    def _code_for_operation(self, operation):
        """v19.0.38.68.0 — RÈGLE HARDCODÉE étape→type de contrôle (métier Check
        Engine, non configurable). Retourne le `code` du type à ouvrir au
        démarrage de cette opération, ou False si l'étape n'a pas de contrôle.

          • Démontage  → CQ Valorisation Usinage si flux usinage, sinon Valorisation
          • Sablage    → CQ Post-Sablage
          • Rectif     → CQ Rectif Bloc / Culasse / Vilebrequin (selon sous-ensemble)
          • Fabrication→ CQ Final
        """
        op_type = operation.operation_type
        if op_type == "decompose":
            workflow = operation.refurbish_order_id.workflow_type
            return "cq_valo_usinage" if workflow == "usinage" else "valorisation"
        if op_type == "sablage":
            return "cq_post_sablage"
        if op_type == "rectif":
            return {
                "bloc": "rectif_bloc",
                "culasse": "rectif_culasse",
                "vilebrequin": "rectif_vilebrequin",
            }.get(operation.subassembly)
        if op_type == "assembly":
            # v19.0.38.165.0 (Inc 3B core) — l'assemblage d'un SOUS-OF (culasse)
            # n'est PAS l'assemblage final du moteur : il MATÉRIALISE un sous-
            # ensemble. Le CQ Final (cq_final) est réservé à la fab CARRIER (moteur
            # complet). Le CQ qualité de la culasse est porté par son RECT
            # (rectif_culasse). Un sous-OF ne déclenche donc PAS cq_final à son ASSY.
            if operation.refurbish_order_id.parent_refurbish_order_id:
                return False
            return "cq_final"
        return False

    @api.model
    def _for_operation(self, operation):
        """Type de contrôle à ouvrir au démarrage d'une opération (règle fixe
        `_code_for_operation`). Recordset (0..1). Consommé par
        engine.refurbish.operation.button_start (Inc 2)."""
        code = self._code_for_operation(operation)
        if not code:
            return self.browse()
        return self.search(
            [("code", "=", code), ("active", "=", True)], limit=1,
        )

    def _ensure_standard_template(self):
        """v19.0.38.31.0 — Garantit qu'un modèle standard (squelette is_standard)
        existe et est lié à ce type. La structure (sections / contrôles /
        tolérances) s'édite DIRECTEMENT sur la fiche du type (widget de structure
        ciblant ce standard) ; elle redescend ensuite automatiquement sur tout
        nouveau modèle de ce type (cf engine.control.template._populate_from_type_standard)."""
        Template = self.env["engine.control.template"].with_context(
            skip_standard_autofill=True,
        )
        for ctype in self:
            if ctype.standard_template_id:
                continue
            ctype.standard_template_id = Template.create({
                "name": _("STANDARD — %s") % (ctype.name or ""),
                "control_type_id": ctype.id,
                "company_id": ctype.env.company.id,
                "is_standard": True,
                "state": "draft",
            }).id
        return True

    @api.model_create_multi
    def create(self, vals_list):
        types = super().create(vals_list)
        types._ensure_standard_template()
        return types
